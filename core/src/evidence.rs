use crate::positions::variants;
use crate::query::{FIELDS, Lexicon, MAX_AUTHOR_WORDS};
use crate::rank::Ranked;
use crate::score::Byline;
use crate::text::{Token, spans};
use serde::{Deserialize, Serialize};

#[derive(Deserialize)]
pub struct Record {
    pub id: String,
    title: String,
    #[serde(rename = "abstract")]
    summary: Option<String>,
    topic: Option<String>,
    authors: Vec<String>,
}

#[derive(Clone, Serialize, PartialEq, Eq, Debug)]
pub struct Match {
    field: &'static str,
    term: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    expanded: Option<bool>,
    #[serde(skip_serializing_if = "Option::is_none")]
    start: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    end: Option<usize>,
    #[serde(skip_serializing_if = "Option::is_none")]
    text: Option<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    author_index: Option<usize>,
}

#[derive(Serialize, Default)]
#[serde(rename_all = "camelCase")]
pub struct Evidence {
    matches: Vec<Match>,
    title_hits: Vec<Match>,
    author_hits: Vec<Match>,
    topic_hits: Vec<Match>,
    abstract_hits: Vec<Match>,
}

struct Source<'a> {
    field: usize,
    value: &'a str,
    words: Vec<Token>,
    author: Option<usize>,
}

impl<'a> Source<'a> {
    fn new(field: usize, value: &'a str, author: Option<usize>) -> Self {
        Self {
            field,
            value,
            words: spans(value),
            author,
        }
    }

    fn hit(&self, start: usize, end: usize, term: String, original: bool) -> Match {
        Match {
            field: FIELDS[self.field],
            term,
            expanded: Some(!original),
            start: Some(start),
            end: Some(end),
            text: Some(self.value.chars().skip(start).take(end - start).collect()),
            author_index: self.author,
        }
    }

    fn occurrences(&self, terms: &[String], original: bool) -> impl Iterator<Item = Match> {
        self.words
            .windows(terms.len())
            .filter(move |range| range.iter().map(|t| &t.0).eq(terms))
            .map(move |range| {
                let start = range[0].1;
                let end = range[range.len() - 1].2;
                self.hit(start, end, terms.join(" "), original)
            })
    }

    fn name(&self, requested: &[String], lex: &Lexicon) -> Option<(u8, Vec<Match>)> {
        if requested.len() > self.words.len() {
            return None;
        }
        let mut matched = Byline::default();
        let mut positions = [0; MAX_AUTHOR_WORDS];
        for (index, word) in Byline::terms(requested) {
            (matched, positions[index]) = lex
                .spellings(word)
                .flat_map(|form| {
                    self.words.iter().enumerate().filter_map(move |(i, token)| {
                        if token.0 != form {
                            return None;
                        }
                        matched.take(i, form == word).map(|next| (next, i))
                    })
                })
                .min()?;
        }
        let hits = positions
            .into_iter()
            .zip(requested)
            .map(|(offset, word)| {
                let token = &self.words[offset];
                self.hit(token.1, token.2, token.0.clone(), &token.0 == word)
            })
            .collect();
        Some((matched.quality(), hits))
    }
}

fn distinct(target: &mut Vec<Match>, items: impl IntoIterator<Item = Match>) {
    for hit in items {
        if !target.contains(&hit) {
            target.push(hit);
        }
    }
}

/// Full records carry the first piece of evidence in each matching field.
/// Compact cards highlight every visible occurrence, but only for OR groups
/// already proved by the global index, including hidden abstract conditions.
pub fn explain(
    result: &Ranked,
    paper: &Record,
    id: u32,
    lex: &Lexicon,
    card: bool,
    marks: bool,
) -> Evidence {
    let mut out = Evidence::default();
    if result.exact {
        if !result.order.contains(&id) {
            return out;
        }
        out.matches.push(Match {
            field: "identifier",
            term: paper.id.clone(),
            expanded: None,
            start: None,
            end: None,
            text: None,
            author_index: None,
        });
        return out;
    }
    if !result.rankable {
        return out;
    }
    let expr = &result.expr;
    let mut sources = Vec::new();
    let mask = expr
        .groups
        .iter()
        .flatten()
        .fold(0, |fields, a| fields | a.fields);
    if mask & 1 != 0 {
        sources.push(Source::new(0, &paper.title, None));
    }
    if !card
        && mask & 2 != 0
        && let Some(text) = paper.summary.as_deref()
    {
        sources.push(Source::new(1, text, None));
    }
    if mask & 4 != 0
        && let Some(topic) = paper.topic.as_deref()
    {
        sources.push(Source::new(2, topic, None));
    }
    if mask & 8 != 0 || !expr.author.is_empty() {
        sources.extend(
            paper
                .authors
                .iter()
                .enumerate()
                .map(|(i, name)| Source::new(3, name, Some(i))),
        );
    }
    'groups: for (group_number, group) in expr.groups.iter().enumerate() {
        if card
            && result
                .groups
                .get(id as usize)
                .is_some_and(|bits| bits & (1 << group_number) == 0)
        {
            continue;
        }
        let mut matches = Vec::new();
        let mut repeated = Vec::new();
        for (i, atom) in group.iter().enumerate() {
            if group[..i].contains(atom) {
                continue;
            }
            let start = matches.len();
            let mut alternatives = variants(atom, &result.prefixes);
            if let Some(family) = expr.support.get(&atom.terms[0]) {
                for alt in family {
                    alternatives.extend(
                        variants(alt, &result.prefixes)
                            .into_iter()
                            .map(|(words, _)| (words, false)),
                    );
                }
            }
            for (terms, original) in alternatives {
                let mut author_found = false;
                for source in &sources {
                    if atom.fields & (1 << source.field) == 0 {
                        continue;
                    }
                    if author_found && source.field == 3 && !marks {
                        break;
                    }
                    let mut hits = source.occurrences(terms, original);
                    if let Some(first) = hits.next() {
                        if !(author_found && source.field == 3) {
                            matches.push(first.clone());
                        }
                        author_found |= source.field == 3;
                        if marks {
                            let all = std::iter::once(first).chain(hits);
                            match source.field {
                                0 => distinct(&mut out.title_hits, all),
                                1 => repeated.extend(all),
                                2 => distinct(&mut out.topic_hits, all),
                                _ => distinct(&mut out.author_hits, all),
                            }
                        }
                    }
                }
            }
            if !card && start == matches.len() && expr.exploration.is_empty() {
                continue 'groups;
            }
        }
        distinct(&mut out.matches, matches);
        distinct(&mut out.abstract_hits, repeated);
    }
    if !expr.author.is_empty() {
        let mut best = None;
        for source in sources.iter().filter(|s| s.author.is_some()) {
            if let Some((score, hits)) = source.name(&expr.author, lex) {
                if marks {
                    distinct(&mut out.author_hits, hits.iter().cloned());
                }
                if best.as_ref().is_none_or(|(quality, _)| score > *quality) {
                    best = Some((score, hits));
                }
            }
        }
        if let Some((_, hits)) = best {
            distinct(&mut out.matches, hits);
        }
    }
    out
}
