//! A title is a local suggestion for association, never proof of provenance.
use super::{Line, parse};
use crate::error::Result;
use crate::text::{alnum, normalize};

fn compact(text: &str) -> String {
    normalize(text)
        .chars()
        .filter(|&c| alnum(c) || "+#=<>≤≥".contains(c))
        .collect()
}

#[derive(serde::Serialize)]
pub struct Suggestion {
    pub ordinal: usize,
    pub printed: bool,
}

pub struct Title {
    pub text: String,
    pub printed: bool,
    key: String,
}

impl Title {
    pub fn matches(&self, text: &str) -> bool {
        self.key == compact(text)
    }

    /// Broken ligatures, run-in words and line-end hyphens can change
    /// token boundaries. Use pairs of long words to find candidates, never
    /// to certify a match. Do not interpret PDF text as query syntax.
    pub fn probe(&self) -> Option<String> {
        let text = normalize(&self.text);
        let mut terms: Vec<_> = text
            .split(|c| !alnum(c))
            .filter(|word| (3..=32).contains(&word.chars().count()))
            .collect();
        terms.sort_unstable_by_key(|s| (std::cmp::Reverse(s.chars().count()), *s));
        terms.dedup();
        terms.truncate(4);
        let mut pairs = vec![];
        for (i, a) in terms.iter().enumerate() {
            for b in &terms[..i] {
                pairs.push(format!("title:{a} title:{b}"));
            }
        }
        (!pairs.is_empty()).then(|| pairs.join(" OR "))
    }
}

pub fn candidates(body: &[u8], metadata: Option<String>) -> Result<Vec<Title>> {
    let mut lines = parse(body, None)?;
    lines.retain(|l| l.y < 0.44);
    let mut titles: Vec<Title> = Vec::new();
    for (printed, text) in [(true, printed(lines)), (false, metadata)] {
        let Some(text) = text else { continue };
        if text.chars().count() > 504 || text.chars().any(|c| c.is_control() && !c.is_whitespace())
        {
            continue;
        }
        let key = compact(&text);
        if key.chars().count() >= 8 && !titles.iter().any(|t| t.key == key) {
            titles.push(Title { text, key, printed });
        }
    }
    Ok(titles)
}

fn printed(mut lines: Vec<Line>) -> Option<String> {
    // The first letter of a word can have its own font, or a different
    // size from the rest of the word (small caps). Group geometric rows
    // before applying title-length and width criteria.
    let large = lines
        .iter()
        .filter(|l| l.y < 0.32 && l.text.chars().any(char::is_alphabetic))
        .map(|l| l.size)
        .max_by(f64::total_cmp)?;
    lines.retain(|l| l.size >= large * 0.76);
    lines.sort_by(|a, b| a.y.total_cmp(&b.y));
    let mut rest = lines.as_mut_slice();
    let mut top = None;
    let mut title = String::new();
    let mut rows = 0;
    while let Some(start) = rest.first() {
        let y = start.y;
        let n = rest.partition_point(|l| l.y - y < 0.006);
        let (row, tail) = rest.split_at_mut(n);
        rest = tail;
        if !row.iter().any(|l| l.size >= large * 0.92) {
            continue;
        }
        row.sort_by(|a, b| a.x.total_cmp(&b.x));
        if (rows == 0 && row.last()?.right() - row.first()?.x < 0.08)
            || !row.iter().any(|l| l.text.chars().any(char::is_alphabetic))
        {
            continue;
        }
        if y - *top.get_or_insert(y) > 0.1 || rows == 5 {
            break;
        }
        rows += 1;
        let mut right = None;
        for run in row {
            if !title.is_empty() && right.is_none_or(|end| run.x - end > 0.003) {
                title.push(' ');
            }
            title.push_str(&run.text);
            right = Some(run.right());
        }
    }
    (!title.is_empty()).then_some(title)
}
