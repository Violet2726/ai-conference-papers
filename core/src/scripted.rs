//! Interpret a compact model name only at an interactive input boundary.
//! The saved query contains an attested title phrase, never a guessed alias.
use crate::query::{Query, title_query};
use crate::text::{alnum, normalize};
use std::collections::BTreeSet;

pub struct Scripted {
    pub probe: Query,
    compact: String,
    sign: Option<char>,
    marked: Vec<usize>,
}

impl Scripted {
    pub fn parse(input: &Query) -> Option<Self> {
        if input.explore {
            return None;
        }
        let source = input.title_candidate(false).unwrap_or(&input.q);
        let compact = normalize(source);
        if !rx!(r"^[0-9]*[a-z]+(?:-?[a-z0-9]+)*$").is_match(&compact) {
            return None;
        }
        let mut sign = None;
        let mut marked = Vec::new();
        for (index, c) in source.chars().enumerate() {
            let next = match c {
                '⁰' | '¹' | '²' | '³' | '⁴'..='⁹' => '^',
                '₀'..='₉' => '_',
                _ => continue,
            };
            if sign.replace(next).is_some_and(|s| s != next) {
                return None;
            }
            marked.push(index);
        }
        // An explicit script must identify the same digit in the printed
        // name. Do not guess an offset through a compatibility expansion.
        if !marked.is_empty() && source.chars().count() != compact.len() {
            return None;
        }

        // The existing index splits K$^2$VAE into k/2/vae and K^2VAE
        // into k/2vae. Probe both, including two-index names, but never
        // infer notation from a positional match alone.
        let numbers: Vec<_> = rx!("[0-9]+")
            .find_iter(&compact)
            .filter(|m| m.start() > 0)
            .collect();
        let first = numbers.first()?;
        if numbers.len() > 2 || (first.start() == 1 && first.end() == compact.len()) {
            return None;
        }
        let mut parts = BTreeSet::from([compact.clone()]);
        for (i, number) in numbers.iter().enumerate().rev() {
            let mut options = BTreeSet::new();
            for mut text in parts {
                // A trailing number can also be literal (e.g. S²AM3D).
                if i > 0 {
                    options.insert(text.clone());
                }
                text.insert(number.start(), ' ');
                options.insert(text.clone());
                if number.end() < compact.len() && compact.as_bytes()[number.end()] != b'-' {
                    text.insert(number.end() + 1, ' ');
                    options.insert(text);
                }
            }
            parts = options;
        }
        let mut probe = input.clone();
        probe.q = parts
            .iter()
            .map(|v| title_query(v))
            .collect::<Result<Vec<_>, _>>()
            .ok()?
            .join(" OR ");
        (probe.q.len() <= 512).then_some(Self {
            probe,
            compact,
            sign,
            marked,
        })
    }

    /// Keep publisher case and math delimiters. Never accept a command,
    /// partial word, competing notation or an unmatched delimiter.
    pub fn spelling<'a>(&self, title: &'a str) -> Option<&'a str> {
        let mut attested = None;
        for token in rx!(r"(?:[0-9a-zA-Z^_{}$-]|\\[()])+").find_iter(title) {
            let word = token.as_str();
            if !word.contains(['^', '_'])
                || title[..token.start()]
                    .chars()
                    .next_back()
                    .is_some_and(|c| alnum(c) || c == '\\')
                || title[token.end()..].chars().next().is_some_and(alnum)
                || !self.matches(word)
            {
                continue;
            }
            if attested.is_some_and(|previous| previous != word) {
                return None;
            }
            attested = Some(word);
        }
        attested
    }

    fn matches(&self, mut word: &str) -> bool {
        let mut compact = String::new();
        let mut close = None;
        let mut scripted = false;
        while !word.is_empty() {
            if let Some(rest) = word.strip_prefix('$') {
                close = match close {
                    None => Some("$"),
                    Some("$") => None,
                    _ => return false,
                };
                word = rest;
            } else if let Some(rest) = word.strip_prefix(r"\(") {
                if close.is_some() {
                    return false;
                }
                close = Some(r"\)");
                word = rest;
            } else if let Some(rest) = word.strip_prefix(r"\)") {
                if close != Some(r"\)") {
                    return false;
                }
                close = None;
                word = rest;
            } else if let Some(power) = rx!(r"^\{?([\^_])(\{[0-9]+\}|[0-9])").captures(word) {
                if self.sign.is_some_and(|s| !power[1].starts_with(s)) {
                    return false;
                }
                compact.push_str(power[2].trim_matches(['{', '}']));
                scripted = true;
                word = &word[power[0].len()..];
                if power[0].starts_with('{') {
                    let Some(rest) = word.strip_prefix('}') else {
                        return false;
                    };
                    word = rest;
                }
            } else {
                let c = word.as_bytes()[0] as char;
                if self.marked.contains(&compact.len()) || (!c.is_ascii_alphanumeric() && c != '-')
                {
                    return false;
                }
                compact.push(c.to_ascii_lowercase());
                word = &word[1..];
            }
        }
        scripted && close.is_none() && compact == self.compact
    }
}
#[cfg(test)]
mod tests {
    use super::*;
    fn name(q: &str) -> Option<Scripted> {
        Scripted::parse(&Query {
            q: q.into(),
            ..Default::default()
        })
    }
    #[test]
    fn attest_whole_printed_names() {
        for (text, source) in [
            ("k²vae", "$K^2$VAE"),
            ("l2dgs", "$L^{2}DGS$"),
            ("d₁₀gs", "D$_{10}$GS"),
            ("title:\"3DGS2-TR\"", "3DGS$^2$-TR"),
            ("GM-R²", "GM-R^2"),
            ("ML²RL", "ML${^2}$RL"),
            ("Re³Syn", r"Re\(^{3}\)Syn"),
            ("F3Set", "$F^3Set$"),
            ("P2C2Net", "P$^2$C$^2$Net"),
            ("S2AM3D", "S$^2$AM3D"),
            ("S²AM3D", "S$^2$AM3D"),
            ("C2M3", "$C^2M^3$"),
            ("A₂dept", "$A_2$DEPT"),
            ("A²dept", "A{^2}DEPT"),
        ] {
            let title = format!("研究 {source}: an experiment");
            assert_eq!(name(text).unwrap().spelling(&title), Some(source), "{text}");
        }
    }
    #[test]
    fn no_guess_from_a_token_sequence_or_an_ambiguous_sign() {
        assert_eq!(name("S2AM³D").unwrap().spelling("S$^2$AM3D"), None);
        assert_eq!(name("F²¹Net").unwrap().spelling("F^21Net"), None);
        for title in [
            "K 2 VAE",
            "K-2-VAE",
            "$K_2$VAE",
            "PK$^2$VAE",
            "K$^2$VAEs",
            r"\K^{2}VAE",
            "甲K^2VAE",
            "K$^2$VAE or K^{2}VAE",
        ] {
            assert_eq!(name("K²VAE").unwrap().spelling(title), None, "{title}");
        }
        for text in [
            "D2",
            "title:K2VAE",
            "K2.*",
            "author:K2VAE",
            "k² vae",
            "J²₁P",
        ] {
            assert!(name(text).is_none(), "{text}");
        }
    }
}
