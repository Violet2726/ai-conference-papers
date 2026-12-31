//! A streaming check of a complete inverted index at publication and install
//! time. Keep two field lengths per document and just one decoded term list.
use super::absolutize;
use serde::de::{Deserializer, Error, MapAccess, Visitor};
use std::fmt;

pub struct PostingCheck {
    lengths: [Vec<usize>; 2],
    tail: Option<(String, u64)>,
}

impl PostingCheck {
    pub fn new(titles: Vec<usize>, abstracts: Vec<usize>) -> Self {
        Self {
            lengths: [titles, abstracts],
            tail: None,
        }
    }

    pub fn accept(&mut self, raw: &[u8], records: usize, first: &str, last: &str) -> bool {
        if self.lengths[0].len() != self.lengths[1].len()
            || records == 0
            || first.is_empty()
            || self
                .tail
                .as_ref()
                .is_some_and(|(key, _)| key.as_str() > first)
        {
            return false;
        }
        let mut input = serde_json::Deserializer::from_slice(raw);
        let block = Block {
            check: self,
            records,
            first,
            last,
        };
        let Ok(tail) = input.deserialize_map(block) else {
            return false;
        };
        if input.end().is_err() {
            return false;
        }
        self.tail = Some((last.to_owned(), tail));
        true
    }
}

struct Block<'a> {
    check: &'a PostingCheck,
    records: usize,
    first: &'a str,
    last: &'a str,
}

impl<'de> Visitor<'de> for Block<'_> {
    type Value = u64;

    fn expecting(&self, w: &mut fmt::Formatter<'_>) -> fmt::Result {
        w.write_str("ascending terms with ordered document positions")
    }

    fn visit_map<M: MapAccess<'de>>(self, mut map: M) -> Result<u64, M::Error> {
        let limit = (self.check.lengths[0].len() as u64) << 16;
        let invalid = || M::Error::custom("invalid postings");
        // Decode in wire order. Deserializing to a sorted map would hide
        // duplicate and unordered keys.
        let mut previous = String::new();
        let mut tail = 0;
        for index in 0..self.records {
            let (name, mut deltas) = map.next_entry::<String, Vec<u64>>()?.ok_or_else(invalid)?;
            if name <= previous || (index == 0 && name != self.first) {
                return Err(invalid());
            }
            let after = self
                .check
                .tail
                .as_ref()
                .and_then(|(key, p)| (*key == name).then_some(*p));
            absolutize(&mut deltas, after, limit).map_err(|_| invalid())?;
            for p in deltas {
                let field = ((p >> 14) & 3) as usize;
                if field < 2
                    && (p as usize & 0x3fff) >= self.check.lengths[field][(p >> 16) as usize]
                {
                    return Err(invalid());
                }
                tail = p;
            }
            previous = name;
        }
        if previous != self.last || map.next_key::<String>()?.is_some() {
            return Err(invalid());
        }
        Ok(tail)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn checks_physical_order_and_continuations_without_advancing_on_error() {
        let mut check = PostingCheck::new(vec![2, 1], vec![3, 0]);
        assert!(check.accept(br#"{"a":[0,1],"b":[1,16383]}"#, 2, "a", "b"));
        for raw in [
            r#"{"b":[0]}"#, // absolute order cannot restart
            r#"{"b":[16384]}"#,
            r#"{"b":[16385,0]}"#,
            r#"{"b":[16385,18446744073709551615]}"#,
            r#"{"b":[16387]}"#, // past the last abstract token
            r#"{"b":[65537]}"#, // past the last title token
            r#"{"b":[81920]}"#, // missing abstract
            r#"{"b":[131072]}"#,
            r#"{"b":[-1]}"#,
            r#"{"b":[true]}"#,
            r#"{"b":[1.1]}"#,
            r#"{"b":[]}"#,
            r#"{"b":[16385],"b":[16386]}"#,
            r#"{"b":[16385]}{}"#,
            r#"{"a":[16385]}"#,
        ] {
            assert!(!check.accept(raw.as_bytes(), 1, "b", "b"), "{raw}");
        }
        assert!(check.accept(br#"{"b":[16385,1],"c":[0]}"#, 2, "b", "c"));
        assert!(!check.accept(br#"{"d":[0],"f":[0],"e":[0]}"#, 3, "d", "e"));
        assert!(!check.accept(br#"{"d":[0]}"#, 2, "d", "e"));
        assert!(!check.accept(br#"{"d":[0]}"#, 1, "d", "e"));
    }
}
