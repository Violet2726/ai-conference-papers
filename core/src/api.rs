use crate::catalog::{Catalog, PAGE};
use crate::error::{Failure, Result, fail, invalid};
use crate::evidence::{self, Record};
use crate::identity;
use crate::positions::Lists;
use crate::query::{Expression, Lexicon, Query, title_query};
use crate::rank::{self, Ranked};
use crate::reading::titles::{Suggestion, candidates};
use crate::score::Scores;
use crate::text::{self, RULES};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};

pub const ABI: u32 = 2;
pub const MAX_COMMAND: usize = 2 << 20;
pub const MAX_PAYLOAD: usize = 64 << 20;

#[derive(Deserialize)]
#[serde(tag = "op", rename_all = "snake_case", deny_unknown_fields)]
enum Command {
    Version,
    Rules,
    MathSpans {
        text: String,
    },
    ReadingSpans {
        text: String,
    },
    FilterAuthors {
        text: String,
        names: Vec<String>,
    },
    FindText {
        text: String,
        limit: usize,
        #[serde(default)]
        previews: bool,
    },
    SyncPage,
    SyncFields,
    Reconcile,
    ResolveConflict,
    PdfPassage,
    PdfExcerpts,
    PdfNotePreview,
    PdfExcerptHit,
    PdfObject {
        owner: String,
        path: String,
        kind: String,
        id: Option<String>,
    },
    Landmarks {
        page: usize,
        page_height: f64,
        side: Option<crate::reading::Side>,
    },
    Suggest {
        text: Option<String>,
        #[serde(default)]
        editions: Vec<String>,
    },
    EquationCrop {
        width: usize,
        height: usize,
    },
    PaperId {
        text: String,
    },
    ReviewIds {
        ids: Vec<String>,
    },
    CiteKey {
        text: String,
    },
    Format {
        format: crate::citation::Format,
        #[serde(default)]
        offset: usize,
        start: bool,
        end: bool,
    },
    Review {
        query: Value,
        ids: Option<Vec<String>>,
    },
    Words {
        text: String,
    },
    Normalize {
        text: String,
    },
    Spans {
        text: String,
    },
    Identify {
        text: String,
    },
    Title {
        text: String,
    },
    Query {
        query: Value,
    },
    CanExplore {
        query: Value,
    },
    Parse {
        query: Value,
    },
    Open {
        snapshot: String,
        #[serde(default)]
        synthetic: bool,
    },
    Feed {
        path: String,
    },
    Plan,
    Directory {
        role: String,
    },
    Records {
        role: String,
        ordinals: Vec<usize>,
    },
    Prime {
        roles: Vec<String>,
    },
    Blocks {
        role: String,
        pages: Vec<usize>,
    },
    Lookup {
        keys: Vec<String>,
    },
    Rank {
        query: Value,
        #[serde(default)]
        input: String,
        #[serde(default)]
        offset: usize,
        limit: Option<usize>,
        #[serde(default)]
        keys: bool,
        #[serde(default)]
        window: crate::page::Window,
    },
    Hits {
        query: Value,
        role: String,
        ordinals: Vec<usize>,
        #[serde(default)]
        card: bool,
        #[serde(default)]
        marks: bool,
    },
}

fn query(value: Value) -> Result<Query> {
    serde_json::from_value::<Query>(value)
        .map_err(|_| invalid("invalid_option"))?
        .checked()
}

#[derive(Default)]
pub struct Session {
    engine: Option<Engine>,
}

struct Engine {
    catalog: Catalog,
    ids: crate::records::PaperIds,
    lists: Lists,
    pages: crate::records::Pages,
    scores: Scores,
    last: Option<Ranked>,
}

fn response(value: impl Serialize) -> Result<Vec<u8>> {
    #[derive(Serialize)]
    struct Reply<T: Serialize> {
        result: T,
    }
    serde_json::to_vec(&Reply { result: value }).map_err(|_| fail("UNEXPECTED"))
}

impl Session {
    /// Exactly one command per call and an optional, separate binary payload.
    /// A "need" reply describes immutable inputs for a replay of the command.
    pub fn run(&mut self, cmd: &[u8], body: &[u8]) -> Vec<u8> {
        let output = self.dispatch(cmd, body);
        if let Err(Failure::Error { .. }) = &output
            && let Some(e) = &mut self.engine
        {
            e.catalog.trim();
        }
        if let Some(e) = &mut self.engine {
            e.pages.trim()
        }
        output.unwrap_or_else(|e| serde_json::to_vec(&e).expect("serializable error"))
    }

    fn dispatch(&mut self, cmd: &[u8], body: &[u8]) -> Result<Vec<u8>> {
        if cmd.len() > MAX_COMMAND || body.len() > MAX_PAYLOAD {
            return Err(fail("INVALID_ARGUMENT"));
        }
        let request =
            serde_json::from_slice::<Command>(cmd).map_err(|_| fail("INVALID_ARGUMENT"))?;
        match request {
            Command::Version => response(
                json!({"abi":ABI,"contract":crate::catalog::CONTRACT,"packs":crate::publication::PACK_VERSION,"version":env!("CARGO_PKG_VERSION"),"unicode":RULES.unicode,"withdrawn":&*crate::catalog::WITHDRAWN}),
            ),
            // Preserve the compiler's canonical lexical mapping order.
            Command::Rules => response(
                serde_json::from_str::<&serde_json::value::RawValue>(include_str!("../rules.json"))
                    .expect("embedded lexical rules"),
            ),
            Command::Landmarks {
                page,
                page_height,
                side,
            } => response(crate::reading::locate(page, page_height, side, body)?),
            Command::EquationCrop { width, height } => {
                response(crate::equation::crop(width, height, body)?)
            }
            Command::MathSpans { text } => response(crate::math::spans(&text)),
            Command::ReadingSpans { text } => response(crate::math::reading(&text)),
            Command::FilterAuthors { text, names } => {
                response(crate::reading::authors::filter(&names, &text))
            }
            Command::FindText {
                text,
                limit,
                previews,
            } => response(crate::reading::find::search(&text, limit, body, previews)?),
            Command::SyncPage => response(crate::sync::page(body)?),
            Command::SyncFields => response(crate::sync::fields(body)?),
            Command::Reconcile => response(crate::sync::merge(body)?),
            Command::ResolveConflict => response(crate::sync::resolve(body)?),
            Command::PdfPassage => response(crate::reading::excerpts::passage(body)?),
            Command::PdfExcerpts => response(crate::reading::excerpts::read(body)?),
            Command::PdfNotePreview => response(crate::reading::excerpts::preview(body)?),
            Command::PdfExcerptHit => response(crate::reading::excerpts::choose(body)?),
            Command::PdfObject {
                owner,
                path,
                kind,
                id,
            } => response(identity::pdf_object(&owner, &path, &kind, id.as_deref())),
            Command::PaperId { text } => response(identity::paper_id(&text)),
            Command::ReviewIds { ids } => response(identity::review_ids(ids)?),
            Command::CiteKey { text } => response(crate::citation::key(&text)),
            Command::Format {
                format,
                offset,
                start,
                end,
            } => response(crate::citation::render(format, offset, start, end, body)?),
            Command::Normalize { text } => response(text::normalize(&text)),
            Command::Words { text } => response(text::words(&text)),
            Command::Spans { text } => response(text::spans(&text)),
            Command::Identify { text } => response(identity::identify(&text)?),
            Command::Title { text } => response(title_query(&text)?),
            Command::Query { query: q } => response(query(q)?),
            Command::CanExplore { query: q } => response(query(q)?.can_explore()),
            Command::Parse { query: q } => response(Expression::parse(
                &query(q)?,
                &Lexicon::default(),
                false,
                None,
            )?),
            Command::Open {
                snapshot,
                synthetic,
            } => {
                let catalog = Catalog::open(body, &snapshot, synthetic)?;
                self.engine = Some(Engine {
                    catalog,
                    ids: crate::records::PaperIds::default(),
                    pages: crate::records::Pages::default(),
                    lists: Lists::new(16 << 20),
                    scores: Scores::new(12 << 20),
                    last: None,
                });
                response(ABI)
            }
            _ => self
                .engine
                .as_mut()
                .ok_or_else(|| fail("SNAPSHOT_MISSING"))?
                .execute(request, body),
        }
    }
}

impl Engine {
    fn rank(&mut self, query: Query, input: &str) -> Result<Ranked> {
        rank::execute(
            &mut self.catalog,
            &mut self.lists,
            &mut self.scores,
            query,
            input,
        )
    }

    fn titles(&mut self, ids: &[usize]) -> Result<Vec<String>> {
        #[derive(Deserialize)]
        struct RecordTitle {
            title: String,
        }
        self.pages
            .select(&mut self.catalog, "details", ids)?
            .into_iter()
            .map(|row| {
                serde_json::from_str::<RecordTitle>(row.get())
                    .map(|t| t.title)
                    .map_err(|_| crate::error::damaged("details"))
            })
            .collect()
    }

    fn suggest(
        &mut self,
        text: Option<String>,
        editions: Vec<String>,
        body: &[u8],
    ) -> Result<Vec<Suggestion>> {
        let scope = Query {
            editions,
            include_inactive: true,
            ..Default::default()
        }
        .checked()?;
        let mut matches: Vec<Suggestion> = Vec::new();
        for title in candidates(body, text)? {
            let Ok(q) = title_query(&title.text) else {
                continue;
            };
            let ranked = match self.rank(Query { q, ..scope.clone() }, "") {
                Err(Failure::Error {
                    code: "INVALID_QUERY",
                    ..
                }) => continue,
                result => result?,
            };
            let ids: Vec<_> = if ranked.order.is_empty()
                && let Some(q) = title.probe()
            {
                self.rank(Query { q, ..scope.clone() }, "")?
                    .order
                    .into_iter()
                    .take(6)
                    .map(|n| n as usize)
                    .collect()
            } else {
                ranked
                    .order
                    .into_iter()
                    .take(PAGE)
                    .map(|n| n as usize)
                    .collect()
            };
            for (id, actual) in ids.iter().copied().zip(self.titles(&ids)?) {
                if title.matches(&actual) && !matches.iter().any(|s| s.ordinal == id) {
                    matches.push(Suggestion {
                        ordinal: id,
                        printed: title.printed,
                    });
                }
            }
        }
        Ok(matches)
    }

    fn printed_name(&mut self, input: &Query) -> Result<Option<Ranked>> {
        let Some(name) = crate::scripted::Scripted::parse(input) else {
            return Ok(None);
        };
        let probe = self.rank(name.probe.clone(), "")?;
        if probe.order.is_empty() || probe.order.len() > PAGE {
            return Ok(None);
        }
        // Complete records also exist in a partial offline installation.
        let ids: Vec<_> = probe.order.iter().map(|&n| n as usize).collect();
        let rows = self.titles(&ids)?;
        let mut form = None;
        let mut verified = std::collections::BTreeSet::new();
        for (ordinal, row) in probe.order.into_iter().zip(rows) {
            let Some(text) = name.spelling(&row) else {
                continue;
            };
            verified.insert(ordinal);
            if form.as_deref().is_some_and(|f| f != text) {
                return Ok(None);
            }
            form = Some(text.to_owned());
        }
        let Some(form) = form else {
            return Ok(None);
        };
        let mut resolved = input.clone();
        resolved.q = title_query(&form)?;
        let result = self.rank(resolved, "")?;
        // A shared link must retrieve exactly the attested set, including
        // when the punctuation of another title yields identical tokens.
        Ok((result.order.len() == verified.len()
            && result.order.iter().all(|id| verified.contains(id)))
        .then_some(result))
    }

    fn prepare(&mut self, q: Value, input: &str) -> Result<()> {
        let query = query(q)?;
        if !input.is_empty() || self.last.as_ref().is_none_or(|r| r.query != query) {
            let mut ranked = self.rank(query, input)?;
            if matches!(input, "text" | "paste")
                && ranked.order.is_empty()
                && !ranked.exact
                && let Some(resolved) = self.printed_name(&ranked.query)?
            {
                ranked = resolved;
            }
            self.last = Some(ranked);
            self.catalog.trim();
        }
        Ok(())
    }

    fn execute(&mut self, command: Command, body: &[u8]) -> Result<Vec<u8>> {
        match command {
            Command::Feed { path } => {
                self.catalog.feed(&path, body)?;
                response(true)
            }
            Command::Suggest { text, editions } => response(self.suggest(text, editions, body)?),
            Command::Directory { role } => {
                if !matches!(
                    role.as_str(),
                    "cards" | "details" | "postings" | "identifiers"
                ) {
                    return Err(fail("INVALID_ARGUMENT"));
                }
                self.catalog.request(&[&role])?;
                response(&self.catalog.directories[&role])
            }
            Command::Records { role, ordinals } => {
                let rows = self.pages.select(&mut self.catalog, &role, &ordinals)?;
                self.catalog.trim();
                #[derive(Deserialize)]
                struct Identity {
                    id: String,
                }
                for (row, n) in rows.iter().zip(ordinals) {
                    let identity: Identity = serde_json::from_str(row.get())
                        .map_err(|_| crate::error::damaged(&role))?;
                    self.ids.remember(&identity.id, n as u32)?;
                }
                response(rows)
            }
            Command::Blocks { role, pages } => {
                if !matches!(role.as_str(), "cards" | "details") || pages.len() > 5000 {
                    return Err(fail("INVALID_ARGUMENT"));
                }
                self.catalog.request(&[&role])?;
                let list = &self.catalog.directories[&role];
                let items = pages
                    .iter()
                    .map(|&i| list.get(i).ok_or_else(|| fail("INVALID_ARGUMENT")))
                    .collect::<Result<Vec<_>>>()?;
                response(items)
            }
            Command::Prime { roles } => {
                self.catalog
                    .request(&roles.iter().map(String::as_str).collect::<Vec<_>>())?;
                response(true)
            }
            Command::Plan => {
                // The positional lists and identifier buckets are global. The
                // facet column (not an assumption of contiguous ordinals)
                // identifies every edition touching each 32-record page.
                let c = &self.catalog;
                c.request(&["facets", "details", "postings", "identifiers"])?;
                let members: Vec<_> = c
                    .facets
                    .as_ref()
                    .unwrap()
                    .columns
                    .edition
                    .chunks(PAGE)
                    .map(|chunk| {
                        let mut values = chunk.to_vec();
                        values.sort_unstable();
                        values.dedup();
                        values
                    })
                    .collect();
                let common: Vec<_> = c
                    .roots
                    .values()
                    .filter(|b| b.role != "cards")
                    .chain(&c.directories["postings"])
                    .chain(&c.directories["identifiers"])
                    .collect();
                #[derive(Serialize)]
                struct Plan<'a> {
                    shared: Vec<&'a crate::catalog::Block>,
                    pages: &'a [crate::catalog::Block],
                    editions: Vec<Vec<u16>>,
                }
                response(Plan {
                    shared: common,
                    pages: &c.directories["details"],
                    editions: members,
                })
            }
            Command::Lookup { keys } => {
                if keys.len() > 5000 || keys.iter().any(|k| k.len() > 16384) {
                    return Err(fail("INVALID_ARGUMENT"));
                }
                let hits = self.ids.lookup(&mut self.catalog, keys)?;
                self.catalog.trim();
                response(hits)
            }
            Command::Review { query, ids } => {
                self.prepare(query, "")?;
                let review = self.catalog.review(self.last.as_ref().unwrap(), ids)?;
                self.catalog.trim();
                for (id, &ordinal) in review.matched.iter().zip(&review.ordinals) {
                    self.ids.remember(id, ordinal)?;
                }
                response(review)
            }
            Command::Rank {
                query,
                input,
                offset,
                limit,
                keys,
                window,
            } => {
                self.prepare(query, &input)?;
                let r = self.last.as_ref().unwrap();
                let order = window.filter(&r.order, self.catalog.size)?;
                let page = window.page(r, &self.catalog, &order, offset, limit, keys)?;
                let meta = json!({
                    "query":r.query,"scope":r.scope,"warnings":r.warnings,
                    "facets":r.facets,"terms":r.terms,"unmatched":r.unmatched,"expansions":r.expansions,
                    "rankable":r.rankable,"exact":r.exact,
                    "requiresAbstract":r.expr.groups.iter().flatten().any(|a|a.fields&2!=0)
                });
                #[derive(Serialize)]
                struct Page<'a> {
                    #[serde(flatten)]
                    meta: Value,
                    #[serde(flatten)]
                    slice: crate::page::Slice<'a>,
                }
                response(Page { meta, slice: page })
            }
            Command::Hits {
                query,
                role,
                ordinals,
                card,
                marks,
            } => {
                // Evidence must come from exactly the verified page we
                // return. Never round-trip client-supplied text or trust
                // the caller to associate an abstract with its ordinal.
                if !body.is_empty() {
                    return Err(fail("INVALID_ARGUMENT"));
                }
                self.prepare(query, "")?;
                let rows = self.pages.select(&mut self.catalog, &role, &ordinals)?;
                self.catalog.trim();
                let lex = Lexicon::default();
                let lex = self.catalog.lexicon.as_ref().unwrap_or(&lex);
                let result = self.last.as_ref().unwrap();
                let columns = &self.catalog.facets.as_ref().unwrap().columns;
                #[derive(Serialize)]
                struct Hit<'a> {
                    paper: &'a serde_json::value::RawValue,
                    #[serde(rename = "hasAbstract")]
                    has_abstract: bool,
                    #[serde(flatten)]
                    data: evidence::Evidence,
                }
                let matches = rows
                    .into_iter()
                    .zip(ordinals)
                    .map(|(paper, id)| {
                        let record: Record = serde_json::from_str(paper.get())
                            .map_err(|_| crate::error::damaged(&role))?;
                        self.ids.remember(&record.id, id as u32)?;
                        Ok(Hit {
                            paper,
                            has_abstract: columns.abstract_words[id] > 0,
                            data: evidence::explain(result, &record, id as u32, lex, card, marks),
                        })
                    })
                    .collect::<Result<Vec<_>>>()?;
                response(matches)
            }
            _ => Err(fail("INVALID_ARGUMENT")),
        }
    }
}
