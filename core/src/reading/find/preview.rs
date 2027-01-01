//! Compose one reading surface per page. Selection coordinates always refer to
//! the unmodified document, including line endings and discretionary breaks.
use super::{Hit, Unit};
use serde::Serialize;
use std::collections::HashSet;
use unicode_segmentation::UnicodeSegmentation;

#[derive(Serialize)]
pub(super) struct Snippet {
    before: String,
    hit: String,
    after: String,
}

fn separator(c: char) -> bool {
    !c.is_alphanumeric() && c != '-'
}

// Outside a match, require a whole, independently printed word and no
// conflicting compound. Keep names, symbols and single-letter operands.
fn joined(raw: &str, dash: usize, words: &HashSet<&str>) -> bool {
    let a = raw[..dash].rsplit(separator).next().unwrap();
    let b = raw[dash + 1..]
        .trim_start()
        .split(separator)
        .next()
        .unwrap();
    a.len() > 1
        && b.len() > 1
        && a.bytes().chain(b.bytes()).all(|c| c.is_ascii_lowercase())
        && words.contains(format!("{a}{b}").as_str())
        && !words.contains(format!("{a}-{b}").as_str())
}

struct Glyph {
    start: u32,
    end: u32,
    byte: u32,
}

pub(super) fn attach(raw: &str, page: &[Unit], hits: &mut Vec<Hit>) {
    let mut words = None;
    let mut text = String::with_capacity(raw.len());
    let mut glyphs = Vec::with_capacity(page.len());
    let mut units = page.iter().peekable();
    let mut matches = hits.iter().peekable();
    let mut offset = 0;
    for (index, glyph) in raw.grapheme_indices(true) {
        let start = offset;
        offset += glyph.encode_utf16().count() as u32;
        while units.next_if(|unit| unit.start < start).is_some() {}
        // Follow exactly the same soft hyphens, CJK joins and spaces
        // as the matcher. Emit each physical ligature only once.
        let Some(unit) = units.next_if(|unit| unit.start == start) else {
            continue;
        };
        if unit.discretionary {
            while matches.next_if(|m| m.end_utf16 <= start).is_some() {}
            let omit = match matches.peek() {
                Some(m) if m.start_utf16 <= start => {
                    let i = m.omit_utf16.partition_point(|gap| gap[1] <= start);
                    m.omit_utf16.get(i).is_some_and(|gap| gap[0] <= start)
                }
                _ => {
                    glyph == "-"
                        && joined(
                            raw,
                            index,
                            words.get_or_insert_with(|| {
                                raw.split(separator).filter(|s| !s.is_empty()).collect()
                            }),
                        )
                }
            };
            if omit {
                continue;
            }
        }
        glyphs.push(Glyph {
            start,
            end: offset,
            byte: text.len() as u32,
        });
        text.push_str(if unit.ch == ' ' { " " } else { glyph });
    }

    let n = glyphs.len();
    let at = |i: usize| glyphs.get(i).map_or(text.len(), |g| g.byte as usize);
    hits.retain_mut(|m| {
        let first = glyphs.partition_point(|g| g.end <= m.start_utf16);
        let end = glyphs.partition_point(|g| g.start < m.end_utf16);
        if first >= end {
            return false;
        }
        m.start_utf16 = glyphs[first].start;
        m.end_utf16 = glyphs[end - 1].end;

        // Also bound bytes: an arbitrarily long combining sequence is one glyph.
        let mut a = first.saturating_sub(42);
        let mut b = n.min(end + 66);
        while at(first) - at(a) > 4 * 42 {
            a += 1;
        }
        while at(b) - at(end) > 4 * 66 {
            b -= 1;
        }
        if a > 0
            && let Some(i) = (a..first.min(a + 18)).find(|&i| text.as_bytes()[at(i)] == b' ')
        {
            a = i + 1;
        }
        if b < n
            && let Some(i) = (end.max(b.saturating_sub(18))..b)
                .rev()
                .find(|&i| text.as_bytes()[at(i)] == b' ')
        {
            b = i;
        }
        let before = text[at(a)..at(first)].trim_start();
        let after = text[at(end)..at(b)].trim_end();
        m.snippet = Some(Snippet {
            before: if a > 0 {
                format!("…{before}")
            } else {
                before.to_owned()
            },
            hit: text[at(first)..at(end)].to_owned(),
            after: if b < n {
                format!("{after}…")
            } else {
                after.to_owned()
            },
        });
        true
    });
}
