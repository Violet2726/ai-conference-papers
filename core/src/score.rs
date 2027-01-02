use crate::catalog::Facets;
use crate::positions::{Cache, Positions, variants};
use crate::query::{Atom, Expression, Lexicon};
use std::collections::HashMap;
use std::sync::Arc;

/// The public order is integer-valued. Keep calculations in thousandths, with
/// wider intermediates for the product of a score and a document frequency.
#[derive(Clone)]
pub struct Hits {
    pub ids: Vec<u32>,
    pub values: Vec<u32>,
    idf: u32,
}

impl Hits {
    fn empty(count: usize) -> Self {
        Self {
            ids: vec![],
            values: vec![0; count],
            idf: 0,
        }
    }
    fn add(&mut self, n: usize, value: u32) {
        if self.values[n] == 0 {
            self.ids.push(n as u32);
        }
        self.values[n] += value;
    }
    fn best(&mut self, n: usize, value: u32) {
        if self.values[n] == 0 {
            self.ids.push(n as u32);
        }
        self.values[n] = self.values[n].max(value);
    }
    fn frequency(&mut self) {
        if !self.ids.is_empty() {
            let ratio = (self.values.len() + 1) as f64 / (self.ids.len() as f64 + 0.5);
            self.idf = ((1000.0 * ratio.ln() + 0.5) as u32).max(1);
        }
    }
}

pub type Scores = Cache<Atom, Arc<Hits>>;

pub struct Scorer<'a> {
    pub facets: &'a Facets,
    pub posts: &'a Positions,
    pub lex: &'a Lexicon,
    pub scores: &'a mut Scores,
}

pub struct Lexical {
    pub hits: Option<Hits>,
    pub groups: Vec<u8>,
    pub unmatched: Vec<String>,
}

/// Each byline has 32 physical word positions. Both posting lists and
/// displayed evidence choose the fewest substitutions, then earliest slots.
#[derive(Clone, Copy, Default, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) struct Byline {
    substitutions: u8,
    occupied: u32,
}

impl Byline {
    pub fn terms(words: &[String]) -> impl Iterator<Item = (usize, &String)> {
        // Only ASCII queries can use accent variants. Assign the fixed
        // spellings first, leaving disjoint families of alternatives.
        let terms = words.iter().enumerate();
        terms
            .clone()
            .filter(|(_, w)| !w.is_ascii())
            .chain(terms.filter(|(_, w)| w.is_ascii()))
    }

    pub fn take(self, offset: usize, exact: bool) -> Option<Self> {
        let slot = 1u32.checked_shl(offset.try_into().ok()?)?;
        (self.occupied & slot == 0).then_some(Self {
            substitutions: self.substitutions + u8::from(!exact),
            occupied: self.occupied | slot,
        })
    }

    pub fn quality(self) -> u8 {
        let prefix = self.occupied.trailing_ones() == self.occupied.count_ones();
        2 * u8::from(self.substitutions == 0) + u8::from(prefix)
    }
}

impl Scorer<'_> {
    fn size(&self) -> usize {
        self.facets.columns.edition.len()
    }

    pub fn score(&mut self, atom: &Atom) -> Arc<Hits> {
        if let Some(hit) = self.scores.get(atom) {
            return hit;
        }
        let mut out = Hits::empty(self.size());
        if !atom.alias.is_empty() {
            let mut literal = atom.clone();
            let expanded = Atom::new(std::mem::take(&mut literal.alias), atom.fields);
            for form in [literal, expanded] {
                let part = self.score(&form);
                for &id in &part.ids {
                    let n = id as usize;
                    out.add(n, part.values[n]);
                }
            }
            out.frequency();
        } else {
            let f = self.facets;
            let c = &f.columns;
            for (variant, direct) in variants(atom, &self.posts.prefixes) {
                let scale = if direct { 3000.0 } else { 2550.0 };
                self.posts
                    .phrase(variant, atom.fields, |n, title, summary, flags| {
                        let tf = title as f64 * f.title_norm[c.title_words[n] as usize]
                            + summary as f64 * f.abstract_norm[c.abstract_words[n] as usize]
                            + flags.count_ones() as f64;
                        out.best(n, ((scale * tf / (tf + 2.0) + 0.5) as u32).max(1));
                    });
            }
            out.frequency();
            for &n in &out.ids {
                let value = &mut out.values[n as usize];
                *value = ((*value * out.idf + 500) / 1000).max(1);
            }
        }
        let bytes = (out.values.capacity() + out.ids.capacity()) * 4;
        let result = Arc::new(out);
        self.scores.insert(atom.clone(), result.clone(), bytes);
        result
    }

    /// Match all requested name tokens in one printed byline, preserving
    /// spelling and preference for the first words without requiring order.
    pub fn author(&self, words: &[String]) -> Option<Hits> {
        if words.is_empty() {
            return None;
        }
        let mut hits = Hits::empty(self.size());
        let mut record = |person: u64, matched: Byline| {
            hits.best((person / 2048) as usize, 1 + u32::from(matched.quality()));
        };
        let mut people = HashMap::<u64, Byline>::new();
        for (_, word) in Byline::terms(words) {
            let mut matches = HashMap::new();
            for form in self.lex.spellings(word) {
                for &p in self.posts.list(form) {
                    if p & 65535 < 49152 {
                        continue;
                    }
                    let person = p / 32;
                    let prior = if people.is_empty() {
                        Byline::default()
                    } else if let Some(&prior) = people.get(&person) {
                        prior
                    } else {
                        continue;
                    };
                    let Some(found) = prior.take((p % 32) as usize, form == word) else {
                        continue;
                    };
                    // A single surname needs no per-person intersection.
                    if words.len() == 1 {
                        record(person, found);
                        continue;
                    }
                    matches
                        .entry(person)
                        .and_modify(|best| *best = found.min(*best))
                        .or_insert(found);
                }
            }
            people = matches;
            if people.is_empty() {
                break;
            }
        }
        for (person, matched) in people {
            record(person, matched);
        }
        Some(hits)
    }

    /// Extra forms can strengthen an existing hit but never introduce one.
    fn support(&mut self, branch: &mut Hits, direct: &Hits, related: &[Atom]) {
        if direct.idf == 0 {
            return;
        }
        let mut best = direct.values.clone();
        for other in related {
            let alt = self.score(other);
            if alt.idf == 0 {
                continue;
            }
            let candidates = if alt.ids.len() < branch.ids.len() {
                &alt.ids
            } else {
                &branch.ids
            };
            for &id in candidates {
                let n = id as usize;
                if branch.values[n] == 0 || alt.values[n] == 0 {
                    continue;
                }
                let v = (alt.values[n] as u64 * 13 * direct.idf as u64 + 10 * alt.idf as u64)
                    / (20 * alt.idf as u64);
                let v = v as u32;
                if v > best[n] {
                    branch.values[n] += v - best[n];
                    best[n] = v;
                }
            }
        }
    }

    fn combine(&mut self, group: &[Atom], explore: bool, unmatched: &mut Vec<String>) -> Hits {
        let mut branch = Hits::empty(self.size());
        let mut mass = if explore {
            vec![0; self.size()]
        } else {
            vec![]
        };
        let mut total = 0;
        for (i, atom) in group.iter().enumerate() {
            if group[..i].contains(atom) {
                continue;
            }
            let part = self.score(atom);
            if explore {
                if part.ids.is_empty() {
                    unmatched.push(atom.terms[0].clone());
                }
                total += part.idf;
                for &id in &part.ids {
                    let n = id as usize;
                    mass[n] += part.idf;
                    branch.values[n] += part.values[n];
                }
            } else if i == 0 {
                branch = (*part).clone();
            } else {
                branch.ids.retain(|&id| {
                    let n = id as usize;
                    if part.values[n] == 0 {
                        branch.values[n] = 0;
                        false
                    } else {
                        branch.values[n] += part.values[n];
                        true
                    }
                });
            }
        }
        if explore && total > 0 {
            for (n, weight) in mass.into_iter().enumerate() {
                if weight * 5 >= total {
                    if weight == total {
                        branch.values[n] += total;
                    }
                    branch.ids.push(n as u32);
                } else {
                    branch.values[n] = 0;
                }
            }
        }
        branch
    }

    pub fn lexical(&mut self, expr: &Expression, unique: bool) -> Lexical {
        let mut result = Lexical {
            hits: None,
            groups: vec![],
            unmatched: vec![],
        };
        if unique || expr.groups[0].is_empty() {
            return result;
        }
        let multiple = expr.groups.len() > 1;
        if multiple {
            result.groups = vec![0; self.size()];
            result.hits = Some(Hits::empty(self.size()));
        }
        for (i, group) in expr.groups.iter().enumerate() {
            let mut branch =
                self.combine(group, !expr.exploration.is_empty(), &mut result.unmatched);
            if !branch.ids.is_empty() && (multiple || branch.ids.len() > 1) {
                for atom in group {
                    if let Some(other) = expr.support.get(&atom.terms[0]) {
                        let direct = self.score(atom);
                        self.support(&mut branch, &direct, other);
                    }
                }
                for (phrase, quarters) in expr.phrases(group) {
                    let evidence = self.score(&phrase);
                    for &id in &evidence.ids {
                        let n = id as usize;
                        if branch.values[n] != 0 {
                            branch.values[n] += (quarters * evidence.values[n] + 2) / 4;
                        }
                    }
                }
            }
            if let Some(combined) = &mut result.hits {
                for &id in &branch.ids {
                    let n = id as usize;
                    result.groups[n] |= 1 << i;
                    combined.best(n, branch.values[n]);
                }
            } else {
                result.hits = Some(branch);
            }
        }
        result
    }

    pub fn whole_titles(&self, expr: &Expression, order: &[u32]) -> Vec<u32> {
        if !expr.exploration.is_empty()
            || expr.groups.len() != 1
            || !expr.excluded.is_empty()
            || expr.groups[0].iter().any(|a| a.prefix || a.fields & 1 == 0)
        {
            return vec![];
        }
        let terms: Vec<_> = expr.groups[0].iter().flat_map(|a| &a.terms).collect();
        if terms.is_empty() {
            return vec![];
        }
        let lengths = &self.facets.columns.title_words;
        let mut matches: Vec<u32> = order
            .iter()
            .copied()
            .filter(|&id| lengths[id as usize] as usize == terms.len())
            .collect();
        for (i, t) in terms.into_iter().enumerate() {
            if matches.is_empty() {
                break;
            }
            let positions = self.posts.list(t);
            matches.retain(|&id| {
                positions
                    .binary_search(&((id as u64) << 16 | i as u64))
                    .is_ok()
            });
        }
        matches
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    use crate::query::Query;
    use serde_json::json;

    // Deliberately manufacture scores rather than deriving expectations from
    // the production ranking function. Empty lists have zero phrase support.
    fn run(size: usize, body: impl FnOnce(&mut Scorer<'_>)) {
        let columns = vec![0; size];
        let facets=serde_json::from_value(json!({
            "columns":{"edition":columns,"status":columns,"track":columns,
                "topic":columns,"presentation":columns,"title_words":columns,"abstract_words":columns},
            "values":{"edition":[],"status":[],"track":[],"topic":[],"presentation":[]}
        })).unwrap();
        body(&mut Scorer {
            facets: &facets,
            posts: &Positions::default(),
            lex: &Lexicon::default(),
            scores: &mut Scores::new(1 << 16),
        });
    }
    fn prime(s: &mut Scorer, atom: &Atom, values: &[u32], idf: u32) {
        let mut scores = Hits::empty(values.len());
        for (id, &v) in values.iter().enumerate() {
            if v > 0 {
                scores.add(id, v);
            }
        }
        scores.idf = idf;
        s.scores
            .insert(atom.clone(), Arc::new(scores), values.len() * 8);
    }
    #[test]
    fn maximum_length_exploration_uses_wide_intermediates() {
        run(2, |s| {
            let q = Query {
                q: (0..48)
                    .map(|i| format!("word{i}"))
                    .collect::<Vec<_>>()
                    .join(" "),
                explore: true,
                ..Default::default()
            };
            let e = Expression::parse(&q, s.lex, false, None).unwrap();
            for a in &e.groups[0] {
                prime(s, a, &[45000, 1], 15000);
            }
            for (a, _) in e.phrases(&e.groups[0]) {
                prime(s, &a, &[45000, 1], 15000);
            }
            let hits = s.lexical(&e, false).hits.unwrap();
            assert_eq!(hits.ids, [0, 1]);
            assert_eq!(hits.values[0], (45000 + 15000) * 48 + 47 * 11250 + 22500);
        });
    }
    #[test]
    fn supporting_forms_strengthen_only_existing_matches_and_only_once() {
        run(5, |s| {
            let mut lex = Lexicon::default();
            lex.related.insert(
                "retrieve".into(),
                vec!["retrieval".into(), "retrieving".into()],
            );
            let parse = |q: &str, explore: bool| {
                Expression::parse(
                    &Query {
                        q: q.into(),
                        explore,
                        ..Default::default()
                    },
                    &lex,
                    false,
                    None,
                )
                .unwrap()
            };
            let expr = parse("retrieve evidence", true);
            let atoms = &expr.groups[0];
            let related = &expr.support["retrieve"];
            prime(s, &atoms[0], &[0, 0, 720, 0, 1000], 1000);
            prime(s, &atoms[1], &[0, 900, 0, 900, 0], 1000);
            prime(s, &related[0], &[2500, 2000, 2000, 0, 0], 2000);
            prime(s, &related[1], &[0, 5000, 0, 0, 0], 4000);
            for _ in 0..2 {
                assert_eq!(
                    s.lexical(&expr, false).hits.unwrap().values,
                    [0, 1713, 720, 900, 1000]
                );
            }
            assert!(parse("retrieve", true).support.is_empty());
            assert!(parse("\"retrieve evidence\"", false).support.is_empty());
            assert_eq!(s.score(&atoms[0]).values, [0, 0, 720, 0, 1000]);
        });
    }
    #[test]
    fn overlapping_alternatives_take_maximum_once() {
        run(4, |s| {
            let a = Atom::new(vec!["x".into()], 1);
            let b = Atom::new(vec!["y".into()], 2);
            prime(s, &a, &[0, 70, 0, 70], 1);
            prime(s, &b, &[25, 25, 0, 0], 1);
            let expr = Expression {
                groups: vec![vec![a.clone()], vec![a, b.clone()], vec![b]],
                ..Default::default()
            };
            let lexical = s.lexical(&expr, false);
            assert_eq!(lexical.groups, [4, 7, 0, 1]);
            assert_eq!(lexical.hits.unwrap().values, [25, 95, 0, 70]);
        });
    }
}
