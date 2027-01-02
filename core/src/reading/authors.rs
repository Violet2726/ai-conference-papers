//! Live filtering inside one paper. Partial names can overlap, unlike the
//! catalog's whole-word postings. Keep the indices of the original credits.
use crate::text::{alnum, latin_base, normalized_with};
use unicode_normalization::char::is_combining_mark;

fn key(s: &str) -> String {
    normalized_with(s, latin_base)
}

fn words(s: &str) -> impl Iterator<Item = &str> {
    s.split(|c| !alnum(c) && !is_combining_mark(c))
        .filter(|part| !part.is_empty())
}

fn matches(name: &str, parts: &[&str]) -> bool {
    if let [fragment] = parts {
        return name.contains(fragment);
    }
    let mut available = words(name).collect::<Vec<_>>();
    for part in parts {
        let Some(i) = available.iter().position(|word| word.starts_with(part)) else {
            return false;
        };
        available.swap_remove(i);
    }
    true
}

pub fn filter(names: &[String], text: &str) -> Vec<usize> {
    let text = key(text);
    if text.trim().is_empty() {
        return (0..names.len()).collect();
    }
    // Like the index, one credit can supply at most 32 word positions.
    let mut parts = words(&text).take(33).collect::<Vec<_>>();
    if !(1..=32).contains(&parts.len()) {
        return vec![];
    }
    // Longer prefixes have first choice. All remaining prefixes that
    // could use the same word can use any word with that longer prefix.
    parts.sort_unstable_by_key(|p| std::cmp::Reverse(p.len()));
    names
        .iter()
        .enumerate()
        .filter_map(|(i, name)| matches(&key(name), &parts).then_some(i))
        .collect()
}

#[cfg(test)]
mod tests {
    use super::filter;

    #[test]
    fn match_fragments_without_reusing_or_reordering_credits() {
        let names = [
            "Li",
            "Li Li",
            "Jia-Li",
            "Li Li",
            "Lili",
            "John Jones",
            "John",
            "李 夏",
        ]
        .map(String::from);
        assert_eq!(filter(&names, " Li Li "), [1, 3]);
        assert_eq!(filter(&names, "L JIA"), [2]);
        assert_eq!(filter(&names, "jo, joh"), [5]);
        assert_eq!(filter(&names, "joh JO"), [5]);
        assert_eq!(filter(&names, "hn"), [5, 6]);
        assert!(filter(&names, "jo hn").is_empty());
        assert!(filter(&["Cecilia Liu".into()], "li li").is_empty());
        assert_eq!(filter(&names, "夏 李"), [7]);
        assert_eq!(filter(&names, "  ").len(), names.len());
        assert!(filter(&names, "-").is_empty());
        assert!(filter(&["a ".repeat(32)], &"a ".repeat(33)).is_empty());
    }

    #[test]
    fn keep_original_scripts_while_folding_latin_print_variants() {
        let names = [
            "Zoë D’Ávila",
            "Zoe D-A\u{301}vila",
            "शिव",
            "शव",
            "Groß",
            "ﬂorian",
        ]
        .map(String::from);
        assert_eq!(filter(&names, "avİl zo"), [0, 1]);
        assert_eq!(filter(&names, "Zoe D'Áv"), [0, 1]);
        assert_eq!(filter(&names, "शव"), [3]);
        assert_eq!(filter(&names, "ross"), [4]);
        assert_eq!(filter(&names, "Flo"), [5]);
    }
}
