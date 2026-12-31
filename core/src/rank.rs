use crate::catalog::{Catalog, Facets};
use crate::error::{Failure, Result, fail, field, invalid};
use crate::identity::identify;
use crate::positions::{Lists, Positions, Prefixes};
use crate::query::{Expression, FACETS, Lexicon, Query, Sort, title_query};
use crate::score::{Scorer, Scores};
use crate::text::normalize;
use serde::Serialize;
use serde_json::json;
use std::collections::BTreeMap;

#[derive(Serialize)]
pub struct Scope {
    editions: usize,
    records: usize,
    abstracts: usize,
}

struct Axis<'a> {
    codes: &'a [u16],
    labels: Vec<String>,
    accepted: Vec<bool>,
    counts: Vec<usize>,
}

impl<'a> Axis<'a> {
    fn new(name: &str, codes: &'a [u16], labels: Vec<String>, selected: &[String]) -> Result<Self> {
        if selected.iter().any(|v| !labels.contains(v)) {
            return Err(field("unknown_filter", name));
        }
        let accepted = labels
            .iter()
            .map(|v| selected.is_empty() || selected.contains(v))
            .collect();
        let counts = vec![0; labels.len()];
        Ok(Self {
            codes,
            labels,
            accepted,
            counts,
        })
    }

    fn report(self) -> BTreeMap<String, usize> {
        let mut output = BTreeMap::new();
        for (label, count) in self.labels.into_iter().zip(self.counts) {
            if count > 0 {
                *output.entry(label).or_default() += count;
            }
        }
        output
    }
}

struct Selection<'a> {
    axes: [Axis<'a>; 5],
    frozen: Vec<bool>,
}

impl<'a> Selection<'a> {
    fn new(catalog: &Catalog, f: &'a Facets, q: &Query) -> Result<Self> {
        let c = &f.columns;
        let v = &f.values;
        let labels = |list: &[Option<String>]| {
            list.iter()
                .map(|s| s.as_deref().unwrap_or("__unknown__").to_owned())
                .collect()
        };
        let editions = &catalog.editions;
        let frozen = editions
            .iter()
            .map(|e| q.editions.is_empty() || q.editions.contains(&e.key))
            .collect();
        Ok(Self {
            frozen,
            axes: [
                Axis::new(
                    "venues",
                    &c.edition,
                    editions.iter().map(|e| e.venue().to_owned()).collect(),
                    &q.venues,
                )?,
                Axis::new(
                    "years",
                    &c.edition,
                    editions.iter().map(|e| e.year.to_string()).collect(),
                    &q.years.iter().map(ToString::to_string).collect::<Vec<_>>(),
                )?,
                Axis::new("tracks", &c.track, labels(&v.track), &q.tracks)?,
                Axis::new("topics", &c.topic, labels(&v.topic), &q.topics)?,
                Axis::new(
                    "presentations",
                    &c.presentation,
                    labels(&v.presentation),
                    &q.presentations,
                )?,
            ],
        })
    }

    /// Count each disjunctive facet before applying that axis. A specific
    /// edition selection remains frozen even for venue and year counts.
    fn admit(&mut self, n: usize) -> bool {
        let mut failed = None;
        for (i, axis) in self.axes.iter().enumerate() {
            if !axis.accepted[axis.codes[n] as usize] {
                if failed.is_some() {
                    return false;
                }
                failed = Some(i);
            }
        }
        if let Some(i) = failed {
            let axis = &mut self.axes[i];
            axis.counts[axis.codes[n] as usize] += 1;
            return false;
        }
        for axis in &mut self.axes {
            axis.counts[axis.codes[n] as usize] += 1;
        }
        true
    }
}

pub struct Ranked {
    pub query: Query,
    pub order: Vec<u32>,
    pub scope: Scope,
    pub warnings: Vec<&'static str>,
    pub facets: BTreeMap<&'static str, BTreeMap<String, usize>>,
    pub exact: bool,
    pub expr: Expression,
    pub prefixes: Prefixes,
    pub groups: Vec<u8>,
    pub terms: Vec<String>,
    pub unmatched: Vec<String>,
    pub expansions: BTreeMap<String, String>,
    pub rankable: bool,
    pub multiple_years: bool,
    scores: Vec<u32>,
}

impl Ranked {
    pub fn key(&self, catalog: &Catalog, id: u32) -> (i64, i32, u32) {
        let n = id as usize;
        if self.query.sort == Sort::Title {
            return (catalog.titles[n] as i64, 0, id);
        }
        let f = catalog.facets.as_ref().unwrap();
        let year = catalog.editions[f.columns.edition[n] as usize].year as i32;
        let score = self.scores.get(n).copied().unwrap_or(0);
        (
            -(score as i64),
            if self.query.sort == Sort::Oldest {
                year
            } else {
                -year
            },
            id,
        )
    }
}

fn scope(catalog: &Catalog, q: &Query) -> Result<Scope> {
    if q.editions
        .iter()
        .any(|key| !catalog.editions.iter().any(|e| &e.key == key))
    {
        return Err(field("unknown_edition", "editions"));
    }
    let mut result = Scope {
        editions: 0,
        records: 0,
        abstracts: 0,
    };
    for e in &catalog.editions {
        if (q.editions.is_empty() || q.editions.contains(&e.key))
            && (q.venues.is_empty() || q.venues.iter().any(|v| v == e.venue()))
            && (q.years.is_empty() || q.years.contains(&e.year))
        {
            result.editions += 1;
            result.records += e.records;
            result.abstracts += e.coverage.abstracts;
        }
    }
    if result.editions == 0 {
        return Err(invalid("empty_scope"));
    }
    Ok(result)
}

pub fn execute(
    catalog: &mut Catalog,
    lists: &mut Lists,
    scores: &mut Scores,
    mut q: Query,
    input: &str,
) -> Result<Ranked> {
    let scope = scope(catalog, &q)?;
    let in_box = matches!(input, "paste" | "text") && q.q.chars().count() <= 504;
    let candidate = q
        .title_candidate(in_box && input == "paste")
        .map(str::to_owned);
    let route = if candidate.is_none() {
        identify(&q.q)?
    } else {
        None
    };
    // A host can prime facets while we resolve metadata and plan term I/O.
    // When a filter is present, reject invalid values before requesting terms.
    let filtered = !q.venues.is_empty()
        || !q.years.is_empty()
        || !q.tracks.is_empty()
        || !q.topics.is_empty()
        || !q.presentations.is_empty();
    let mut roots = Vec::new();
    if filtered {
        roots.push("facets");
    }
    if q.sort == Sort::Title {
        roots.push("titles");
    }
    if route.is_some() || candidate.is_some() {
        roots.push("identifiers");
    }
    if !q.author.is_empty()
        || (!q.q.is_empty() && candidate.is_none() && route.as_ref().is_none_or(|r| r.optional))
    {
        roots.push("postings");
        if q.explore || q.expand || !q.author.is_empty() {
            roots.push("lexicon");
        }
    }
    catalog.request(&roots)?;
    let mut titles = vec![];
    if let Some(title) = &candidate {
        let key = format!(
            "title:{}",
            normalize(title)
                .split_whitespace()
                .collect::<Vec<_>>()
                .join(" ")
        );
        titles = catalog.lookup(&[key])?.pop().unwrap();
        if in_box && !titles.is_empty() && title == &q.q {
            q.q = title_query(title)?;
        }
    }
    let route = if candidate.is_some() && titles.is_empty() {
        identify(&q.q)?
    } else {
        route
    };
    let mut exact = None;
    if let Some(r) = route {
        let ids = catalog.lookup(&[r.key])?.pop().unwrap();
        if ids.len() > 1 {
            return Err(Failure::Error {
                code: "AMBIGUOUS_ID",
                details: json!({"ordinals":ids}),
            });
        }
        if ids.is_empty() && !r.optional {
            return Err(fail("NOT_FOUND"));
        }
        exact = ids.first().copied();
    }
    let unique = titles.len() == 1;
    if !q.author.is_empty()
        || ((q.explore || q.expand) && titles.is_empty() && exact.is_none() && !q.q.is_empty())
    {
        catalog.request(&["lexicon"])?;
    }
    let empty = Lexicon::default();
    let expr = Expression::parse(
        &q,
        catalog.lexicon.as_ref().unwrap_or(&empty),
        exact.is_some(),
        candidate.as_deref().filter(|_| !titles.is_empty()),
    )?;
    if filtered {
        Selection::new(catalog, catalog.facets.as_ref().unwrap(), &q)?;
    }
    let positions = Positions::load(catalog, lists, &expr, unique)?;
    catalog.request(&["facets"])?;
    let f = catalog.facets.as_ref().unwrap();
    let mut selected = Selection::new(catalog, f, &q)?;
    let mut scorer = Scorer {
        facets: f,
        posts: &positions,
        lex: catalog.lexicon.as_ref().unwrap_or(&empty),
        scores,
    };
    let lexical = scorer.lexical(&expr, unique);
    let authors = scorer.author(&expr.author);
    let mut excluded = vec![
        false;
        if expr.excluded.is_empty() {
            0
        } else {
            catalog.size
        }
    ];
    for atom in &expr.excluded {
        for &id in &scorer.score(atom).ids {
            excluded[id as usize] = true;
        }
    }
    let mut order = Vec::new();
    let mut visit = |id: u32| {
        let n = id as usize;
        if excluded.get(n) == Some(&true)
            || (q.with_abstract && f.columns.abstract_words[n] == 0)
            || authors.as_ref().is_some_and(|a| a.values[n] == 0)
            || !selected.frozen[f.columns.edition[n] as usize]
            || (exact.is_none() && !q.include_inactive && f.inactive(n))
        {
            return;
        }
        if selected.admit(n) {
            order.push(id);
        }
    };
    if let Some(id) = exact {
        visit(id);
    } else if unique {
        visit(titles[0]);
    } else if let Some(candidates) = lexical.hits.as_ref().or(authors.as_ref()) {
        candidates.ids.iter().copied().for_each(visit);
    } else {
        (0..catalog.size as u32).for_each(visit);
    }
    let facets = FACETS
        .into_iter()
        .zip(selected.axes.map(Axis::report))
        .collect();
    let expansions: BTreeMap<_, _> = expr
        .groups
        .iter()
        .flatten()
        .filter(|a| !a.alias.is_empty())
        .map(|a| (a.terms.join(" "), a.alias.join(" ")))
        .collect();
    let mut warnings = vec![];
    if let Some(id) = exact {
        if order.is_empty() {
            warnings.push("OUTSIDE_SCOPE");
        }
        if f.inactive(id as usize) {
            warnings.push("INACTIVE");
        }
    }
    if scope.abstracts < scope.records {
        warnings.push("LIMITED_ABSTRACT_COVERAGE");
    }
    if !expansions.is_empty() {
        warnings.push("EXPANDED");
    }
    let mut values = Vec::new();
    if q.sort == Sort::Relevance {
        if let Some(hits) = lexical.hits.or(authors) {
            values = hits.values;
        }
        if order.len() > 1 {
            for id in scorer.whole_titles(&expr, &order) {
                if values.is_empty() {
                    values.resize(catalog.size, 0);
                }
                values[id as usize] = i32::MAX as u32;
            }
        }
    }
    let rankable = !expr.groups[0].is_empty() || !expr.author.is_empty();
    let terms = if expr.exploration.is_empty() {
        vec![]
    } else {
        expr.groups[0]
            .iter()
            .map(|a| a.terms[0].clone())
            .filter(|t| !lexical.unmatched.contains(t))
            .collect()
    };
    let year = |id: u32| catalog.editions[f.columns.edition[id as usize] as usize].year;
    let multiple_years = order
        .first()
        .is_some_and(|&id| order.iter().any(|&n| year(id) != year(n)));
    let mut result = Ranked {
        query: q,
        order: vec![],
        scope,
        facets,
        warnings,
        expansions,
        terms,
        unmatched: lexical.unmatched,
        groups: lexical.groups,
        expr,
        prefixes: positions.prefixes,
        exact: exact.is_some(),
        scores: values,
        rankable,
        multiple_years,
    };
    order.sort_unstable_by_key(|&id| result.key(catalog, id));
    result.order = order;
    Ok(result)
}
