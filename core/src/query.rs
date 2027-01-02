use crate::error::{Result, at, field, invalid, limited};
use crate::text::{RULES, alnum, words};
use serde::{Deserialize, Serialize};
use std::collections::{BTreeMap, BTreeSet};

pub const FIELDS: [&str; 4] = ["title", "abstract", "topic", "author"];
pub const MAX_AUTHOR_WORDS: usize = 24;
pub const FACETS: [&str; 5] = ["venues", "years", "tracks", "topics", "presentations"];

#[derive(Clone, Debug, Default, Eq, PartialEq, Deserialize, Serialize)]
#[serde(default, deny_unknown_fields)]
pub struct Query {
    pub q: String,
    pub editions: Vec<String>,
    pub venues: Vec<String>,
    pub years: Vec<u16>,
    pub tracks: Vec<String>,
    pub topics: Vec<String>,
    pub presentations: Vec<String>,
    pub author: String,
    pub sort: Sort,
    pub expand: bool,
    pub explore: bool,
    pub include_inactive: bool,
    pub with_abstract: bool,
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, Deserialize, Serialize)]
#[serde(rename_all = "lowercase")]
pub enum Sort {
    #[default]
    Relevance,
    Year,
    Oldest,
    Title,
}

pub fn clean_text(value: &str, name: &str, limit: usize) -> Result<String> {
    if value.chars().count() > limit
        || value
            .bytes()
            .any(|b| matches!(b, 0..=8 | 11..=12 | 14..=31))
    {
        return Err(field("invalid_text", name));
    }
    Ok(value.replace(['\u{feff}', '\u{85}'], " ").trim().to_owned())
}

impl Query {
    pub fn checked(mut self) -> Result<Self> {
        self.q = clean_text(&self.q, "q", 512)?;
        // Never copy forum navigation context into saved searches, exports
        // or shared links. Keep ordinary text and bare identifiers verbatim.
        if self.q.contains('&')
            && let Ok(Some(route)) = crate::identity::identify(&self.q)
            && let Some(id) = route.key.strip_prefix("or:")
        {
            self.q = format!("https://openreview.net/forum?id={id}");
        }
        self.author = clean_text(&self.author, "author", 160)?;
        fn strings(k: &str, values: &mut Vec<String>) -> Result<()> {
            if values.len() > 128 {
                return Err(field("invalid_filter", k));
            }
            for item in values.iter_mut() {
                if item.chars().count() > 512 || item.bytes().any(|c| c < 32) {
                    return Err(field("invalid_filter", k));
                }
                if matches!(k, "editions" | "venues") {
                    *item = item.to_lowercase().replace(' ', "");
                }
                if item.is_empty() {
                    return Err(field("invalid_filter", k));
                }
            }
            values.sort();
            values.dedup();
            Ok(())
        }
        strings("editions", &mut self.editions)?;
        strings("venues", &mut self.venues)?;
        if self.years.len() > 128 || self.years.iter().any(|y| !(1900..=2200).contains(y)) {
            return Err(field("invalid_filter", "years"));
        }
        self.years.sort_unstable();
        self.years.dedup();
        strings("tracks", &mut self.tracks)?;
        strings("topics", &mut self.topics)?;
        strings("presentations", &mut self.presentations)?;
        Ok(self)
    }

    /// Only suggest partial matching for plain multiword input. The client
    /// decides when to offer it and must wait for an explicit choice.
    pub fn can_explore(mut self) -> bool {
        if self.explore
            || self.q.contains(['"', ':', '*'])
            || !self.q.contains(char::is_alphabetic)
            || !self.q.contains(char::is_whitespace)
            || self
                .q
                .split_whitespace()
                .any(|part| part == "OR" || part.starts_with('-'))
            || !matches!(crate::identity::identify(&self.q), Ok(None))
        {
            return false;
        }
        // Ask the actual parser to check the topic and author limits. No
        // snapshot lexicon is needed for tokenization or stop-word removal.
        self.explore = true;
        Expression::parse(&self, &Lexicon::default(), false, None)
            .is_ok_and(|expr| unique(expr.exploration).len() > 1)
    }

    pub fn title_candidate(&self, paste: bool) -> Option<&str> {
        if self.q.is_empty() || self.explore {
            return None;
        }
        if let Some(text) = self
            .q
            .strip_prefix("title:\"")
            .and_then(|s| s.strip_suffix('"'))
            && !text.is_empty()
            && !text.contains('"')
        {
            return Some(text);
        }
        if !self.q.contains(char::is_whitespace) {
            return None;
        }
        let mut count = 0;
        let mut unusual = paste || self.q.contains([':', '(', ')', '"', '*']);
        for term in self.q.split_whitespace() {
            let positive = term.strip_prefix('-').unwrap_or(term);
            if let Some((name, _)) = positive.split_once(':')
                && FIELDS.contains(&name)
            {
                return None;
            }
            count += 1;
            unusual |= term.starts_with('-')
                || term == "OR"
                || !term.chars().any(|c| c == '_' || alnum(c));
        }
        (unusual || count > 24).then_some(&self.q)
    }
}

pub fn title_query(value: &str) -> Result<String> {
    let input = clean_text(value, "title", 504)?;
    let literal = input
        .replace('"', " ")
        .split_whitespace()
        .collect::<Vec<_>>()
        .join(" ");
    if words(&literal).is_empty() {
        return Err(field("no_tokens", "title"));
    }
    Ok(format!("title:\"{literal}\""))
}

#[derive(Default, Deserialize)]
pub struct Lexicon {
    pub aliases: BTreeMap<String, Vec<String>>,
    pub inflections: BTreeMap<String, String>,
    pub related: BTreeMap<String, Vec<String>>,
    pub author_spellings: BTreeMap<String, Vec<String>>,
}

impl Lexicon {
    pub fn spellings<'a>(&'a self, word: &'a str) -> impl Iterator<Item = &'a str> {
        std::iter::once(word).chain(
            self.author_spellings
                .get(word)
                .into_iter()
                .flatten()
                .map(String::as_str),
        )
    }
}

#[derive(Clone, Debug, Hash, PartialEq, Eq, Default, Serialize)]
pub struct Atom {
    pub terms: Vec<String>,
    pub fields: u8,
    pub prefix: bool,
    pub alias: Vec<String>,
    pub inflection: String,
}

impl Atom {
    pub fn new(terms: Vec<String>, fields: u8) -> Self {
        Self {
            terms,
            fields,
            ..Self::default()
        }
    }
}

#[derive(Clone, Debug, Default, PartialEq, Eq, Serialize)]
pub struct Expression {
    pub groups: Vec<Vec<Atom>>,
    pub excluded: Vec<Atom>,
    pub author: Vec<String>,
    pub exploration: Vec<String>,
    pub support: BTreeMap<String, Vec<Atom>>,
}

fn unique(words: Vec<String>) -> Vec<String> {
    let mut seen = BTreeSet::new();
    words
        .into_iter()
        .filter(|word| seen.insert(word.clone()))
        .collect()
}

impl Expression {
    pub fn parse(q: &Query, lex: &Lexicon, exact: bool, literal: Option<&str>) -> Result<Self> {
        let author = words(&q.author);
        if !q.author.is_empty() && !(1..=MAX_AUTHOR_WORDS).contains(&author.len()) {
            return Err(field("invalid_author", "author"));
        }
        let mut expr = Self {
            groups: vec![Vec::new()],
            author,
            ..Self::default()
        };
        if let Some(value) = literal {
            let terms = words(value);
            if terms.is_empty() {
                return Err(field("no_tokens", "title"));
            }
            expr.groups[0].push(Atom::new(terms, 1));
        } else if !exact && !q.q.is_empty() {
            if q.explore {
                expr.explore(q, lex)?;
            } else {
                expr.strict(q, lex)?;
            }
        }
        Ok(expr)
    }

    fn explore(&mut self, q: &Query, lex: &Lexicon) -> Result<()> {
        self.exploration = words(&q.q);
        let mut terms = unique(self.exploration.clone());
        terms.retain(|w| !RULES.stop.contains(w));
        if terms.is_empty() {
            return Err(field("no_tokens", "q"));
        }
        if terms.len() > 48 {
            return Err(limited(48));
        }
        let atom = |w: &String| {
            let mut a = Atom::new(vec![w.clone()], 7);
            if let Some(other) = lex.inflections.get(w) {
                a.inflection = other.clone();
            }
            a
        };
        for word in &terms {
            let mut a = atom(word);
            if q.expand
                && let Some(aliases) = lex
                    .aliases
                    .get(word)
                    .or_else(|| lex.aliases.get(&a.inflection))
            {
                a.alias = aliases.clone();
            }
            if terms.len() > 1
                && let Some(related) = lex.related.get(word)
            {
                self.support
                    .insert(word.clone(), related.iter().map(atom).collect());
            }
            self.groups[0].push(a);
        }
        Ok(())
    }

    /// Walk the UTF-8 slice, reporting syntax positions in Unicode scalars.
    fn strict(&mut self, q: &Query, lex: &Lexicon) -> Result<()> {
        let s = &q.q;
        let mut rest = s.as_str();
        let mut count = 0;
        while !rest.is_empty() {
            let start = s[..s.len() - rest.len()].chars().count();
            let before = rest;
            let negative = rest.starts_with('-')
                && rest.len() > 1
                && !rest[1..].starts_with(char::is_whitespace);
            if negative {
                rest = &rest[1..];
            }
            let label = rest
                .split_once(':')
                .filter(|(name, value)| {
                    !name.is_empty()
                        && name.bytes().all(|b| b.is_ascii_alphabetic())
                        && !value.is_empty()
                        && !value.starts_with(char::is_whitespace)
                })
                .map(|(k, v)| {
                    rest = v;
                    k
                });
            let quoted = rest.starts_with('"');
            let text;
            if quoted {
                let (content, next) = rest[1..]
                    .split_once('"')
                    .ok_or_else(|| at("syntax", start))?;
                if !next.is_empty() && !next.starts_with(char::is_whitespace) {
                    return Err(at("syntax", start));
                }
                text = content;
                rest = next;
            } else {
                let i = rest.find(char::is_whitespace).unwrap_or(rest.len());
                text = &rest[..i];
                if text.contains('"') {
                    return Err(at("syntax", start));
                }
                rest = &rest[i..];
            }
            let token = &before[..before.len() - rest.len()];
            rest = rest.trim_start();
            if token == "OR" {
                if self.groups.last().is_none_or(Vec::is_empty) || self.groups.len() >= 8 {
                    return Err(at("or_group", start));
                }
                self.groups.push(Vec::new());
                continue;
            }
            let fields = if let Some(k) = label {
                1 << FIELDS
                    .iter()
                    .position(|v| v == &k)
                    .ok_or_else(|| at("field", start))?
            } else {
                15
            };
            if !quoted && text.contains(['(', ')', ':']) {
                return Err(at("unsupported_syntax", start));
            }
            let terms = words(text);
            if terms.is_empty() {
                return Err(at("no_tokens", start));
            }
            let stars = text.matches('*').count();
            let prefix = !quoted && stars > terms.iter().filter(|w| w.ends_with('*')).count();
            if prefix
                && (stars != 1
                    || !text.ends_with('*')
                    || terms.len() != 1
                    || terms[0].chars().count() < 3)
            {
                return Err(at("prefix", start));
            }
            count += 1;
            if count > 24 {
                return Err(limited(24));
            }
            let mut atom = Atom::new(terms, fields);
            atom.prefix = prefix;
            if q.expand
                && atom.terms.len() == 1
                && !(negative || prefix || quoted || fields == 8)
                && let Some(other) = lex.aliases.get(&atom.terms[0])
            {
                atom.alias = other.clone();
            }
            if negative {
                self.excluded.push(atom);
            } else {
                self.groups.last_mut().unwrap().push(atom);
            }
        }
        if self.groups.len() > 1 && self.groups.last().is_some_and(Vec::is_empty) {
            return Err(at("or_group", s.chars().count()));
        }
        if !self.excluded.is_empty()
            && self.groups[0].is_empty()
            && q.venues.is_empty()
            && q.years.is_empty()
            && q.editions.is_empty()
        {
            return Err(invalid("exclusion_needs_scope"));
        }
        Ok(())
    }

    pub fn phrases(&self, group: &[Atom]) -> Vec<(Atom, u32)> {
        let sequence: Vec<_> = if self.exploration.is_empty() {
            group.iter().map(Some).collect()
        } else {
            self.exploration
                .iter()
                .map(|w| group.iter().find(|a| a.terms[0] == *w))
                .collect()
        };
        let mut result = Vec::new();
        if sequence.len() < 2 {
            return result;
        }
        let mut seen = Vec::new();
        for pair in sequence.windows(2) {
            if let [Some(left), Some(right)] = pair {
                let fields = left.fields & right.fields & 3;
                if !left.prefix
                    && !right.prefix
                    && fields != 0
                    && left.terms.len() == 1
                    && right.terms.len() == 1
                    && !seen.contains(&(left, right))
                {
                    seen.push((left, right));
                    result.push((
                        Atom::new(vec![left.terms[0].clone(), right.terms[0].clone()], fields),
                        1,
                    ));
                }
            }
        }
        let mut fields = 3;
        let mut terms = Vec::new();
        for atom in sequence {
            let Some(a) = atom else {
                return result;
            };
            if a.prefix {
                return result;
            }
            fields &= a.fields;
            terms.extend_from_slice(&a.terms);
        }
        if fields != 0 {
            result.push((Atom::new(terms, fields), 2));
        }
        result
    }
}
