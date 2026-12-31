use std::collections::{BTreeMap, BTreeSet};
use std::sync::LazyLock;

use serde::{Deserialize, Serialize};
use unicode_general_category::{GeneralCategory::*, get_general_category as category};
use unicode_normalization::UnicodeNormalization;

/// The index compiler and the readers share the same Unicode version, full
/// folding exceptions and spelling rules, independent of the host locale.
#[derive(Deserialize, Serialize)]
pub struct Rules {
    pub unicode: String,
    exceptions: BTreeMap<char, String>,
    forms: BTreeMap<String, String>,
    greek: BTreeMap<String, String>,
    pub stop: BTreeSet<String>,
}

pub static RULES: LazyLock<Rules> = LazyLock::new(|| {
    serde_json::from_str(include_str!("../rules.json")).expect("embedded lexical rules")
});

fn fold(c: char, out: &mut String) {
    if c.is_ascii() {
        out.push(c.to_ascii_lowercase());
    } else if let Some(replacement) = RULES.exceptions.get(&c) {
        out.push_str(replacement);
    } else if category(c) == Unassigned {
        out.push(c);
    } else {
        out.extend(c.to_lowercase());
    }
}

pub fn normalize(value: &str) -> String {
    if value.is_ascii() {
        return value.to_ascii_lowercase();
    }
    let mut out = String::with_capacity(value.len());
    for c in value.nfkc() {
        fold(c, &mut out);
    }
    out
}

fn canonical(word: String) -> String {
    RULES
        .forms
        .get(&word)
        .or_else(|| RULES.greek.get(&word))
        .cloned()
        .unwrap_or(word)
}

pub fn alnum(c: char) -> bool {
    if c.is_ascii() {
        return c.is_ascii_alphanumeric();
    }
    matches!(
        category(c),
        UppercaseLetter
            | LowercaseLetter
            | TitlecaseLetter
            | ModifierLetter
            | OtherLetter
            | DecimalNumber
            | LetterNumber
            | OtherNumber
    )
}

/// Offsets are in Unicode scalar values of the original, unnormalized text.
#[derive(Debug, Clone, Serialize, PartialEq, Eq)]
pub struct Token(pub String, pub usize, pub usize);

pub fn spans(source: &str) -> Vec<Token> {
    let mut terms = Vec::new();
    let mut offsets = Vec::new();
    let mut text = String::with_capacity(source.len());
    if source.is_ascii() {
        text = source.to_ascii_lowercase();
    } else {
        // NFKD provides shared coordinates through composition, expansion
        // and combining marks. The second map accounts for full case folds.
        let original: Vec<_> = source
            .chars()
            .enumerate()
            .flat_map(|(i, c)| std::iter::once(c).nfkd().map(move |_| i))
            .collect();
        let mut cursor = 0;
        for c in source.nfkc() {
            let next = cursor + std::iter::once(c).nfkd().count();
            let before = text.len();
            fold(c, &mut text);
            for _ in text[before..].chars() {
                offsets.push((original[cursor], original[next - 1] + 1));
            }
            cursor = next;
        }
    }
    let chars: Vec<_> = text.chars().collect();
    let is_word = |i| chars.get(i).copied().is_some_and(alnum);
    let mut i = 0;
    while i < chars.len() {
        let start = i;
        i += 1;
        if !is_word(start) {
            continue;
        }
        if chars.get(i) == Some(&'*') && !is_word(i + 1) && category(chars[start]) != DecimalNumber
        {
            i += 1;
        } else {
            while i < chars.len() && (is_word(i) || ('\u{300}'..='\u{36f}').contains(&chars[i])) {
                i += 1;
            }
            if chars.get(i..i + 2) == Some(&['+', '+']) && !is_word(i + 2) {
                i += 2;
            } else if chars.get(i) == Some(&'#') && !is_word(i + 1) {
                i += 1;
            }
        }
        let term = canonical(chars[start..i].iter().collect());
        let (a, b) = if offsets.is_empty() {
            (start, i)
        } else {
            (offsets[start].0, offsets[i - 1].1)
        };
        terms.push(Token(term, a, b));
    }
    terms
}

pub fn words(source: &str) -> Vec<String> {
    spans(source).into_iter().map(|v| v.0).collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn scalar_boundaries_survive_compatibility_and_composition() {
        assert_eq!(unicode_normalization::UNICODE_VERSION, (15, 0, 0));
        assert_eq!(unicode_general_category::UNICODE_VERSION, (15, 0, 0));
        assert_eq!(
            spans("🚀 ﬁß e\u{301} 가 β"),
            [
                Token("fiss".into(), 2, 4),
                Token("é".into(), 5, 7),
                Token("가".into(), 8, 10),
                Token("beta".into(), 11, 12)
            ]
        );
        assert_eq!(
            words("C# 𝑨* A*B 3* ScanNet++ LLM++s ＭＯＤＥＬＳ αβ"),
            [
                "c#",
                "a*",
                "a",
                "b",
                "3",
                "scannet++",
                "llm",
                "s",
                "model",
                "αβ"
            ]
        );
    }
}
