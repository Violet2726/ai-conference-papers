//! Literal search in a single extracted page. Keep the source immutable:
//! PDFKit and the browser both select in UTF-16, including the line ends.
use crate::error::{Result, fail};
use crate::text::fold;
use serde::Serialize;
use unicode_normalization::{
    UnicodeNormalization,
    char::{decompose_canonical, is_combining_mark},
};

mod preview;

#[derive(Serialize)]
pub struct Hit {
    start_utf16: u32,
    end_utf16: u32,
    /// Gaps to elide in a reading preview only. The selection is continuous.
    #[serde(skip_serializing_if = "Vec::is_empty")]
    omit_utf16: Vec<[u32; 2]>,
    #[serde(skip_serializing_if = "Option::is_none")]
    snippet: Option<preview::Snippet>,
}

struct Unit {
    ch: char,
    start: u32,
    end: u32,
    discretionary: bool,
}

fn ideographic(c: char) -> bool {
    matches!(c as u32, 0x3040..=0x30ff | 0x3400..=0x9fff | 0xf900..=0xfaff | 0x20000..=0x323af)
}

// Full case folds include the Latin printing ligatures. Avoid compatibility
// normalization here: x², H₂ and mathematical alphabets carry information.
fn letter(c: char) -> char {
    match c {
        '\u{2010}' | '\u{2011}' => '-',
        '‘'..='‛' => '\'',
        '“'..='‟' => '"',
        '！'..='～' => char::from_u32(c as u32 - 0xfee0).unwrap(),
        'À'..='ɏ' | 'Ḁ'..='ỿ' => {
            let mut base = c;
            decompose_canonical(c, |part| {
                if part.is_ascii_alphabetic() {
                    base = part;
                }
            });
            base
        }
        _ => c,
    }
}

fn units(raw: &str) -> Vec<Unit> {
    let mut input = raw.char_indices().peekable();
    let mut units = Vec::<Unit>::with_capacity(raw.len());
    let mut offset = 0u32;
    let mut folded = String::new();
    while let Some((byte, c)) = input.next() {
        let start = offset;
        offset += c.len_utf16() as u32;
        if c == '\u{ad}' {
            continue;
        }
        if c.is_whitespace() {
            let hard = |c| matches!(c, '\n' | '\r' | '\u{2028}' | '\u{2029}');
            let mut newline = hard(c);
            while let Some((_, space)) = input.next_if(|(_, c)| c.is_whitespace()) {
                offset += space.len_utf16() as u32;
                newline |= hard(space);
            }
            if newline && let Some(&(_, next)) = input.peek() {
                if raw[..byte].ends_with('\u{ad}') {
                    continue;
                }
                match units.as_mut_slice() {
                    [.., prev, dash]
                        if dash.ch == '-'
                            && prev.ch.is_alphanumeric()
                            && next.is_alphanumeric() =>
                    {
                        // A wrapped model/version number keeps its separator.
                        dash.discretionary = prev.ch.is_alphabetic() && next.is_alphabetic();
                        continue;
                    }
                    [.., prev] if ideographic(prev.ch) && ideographic(next) => continue,
                    _ => {}
                }
            }
            units.push(Unit {
                ch: ' ',
                start,
                end: offset,
                discretionary: false,
            });
            continue;
        }

        // Keep every accent with its base, including when encoded separately.
        // Compose before folding so e.g. "=" with an overlay remains "≠".
        while let Some((_, mark)) = input.next_if(|&(_, c)| !c.is_ascii() && is_combining_mark(c)) {
            offset += mark.len_utf16() as u32;
        }
        folded.clear();
        let end_byte = input.peek().map_or(raw.len(), |pair| pair.0);
        if end_byte == byte + c.len_utf8() {
            fold(letter(c), &mut folded);
        } else {
            for part in raw[byte..end_byte].nfc() {
                fold(letter(part), &mut folded);
            }
        }
        units.extend(folded.chars().map(|ch| Unit {
            ch,
            start,
            end: offset,
            discretionary: false,
        }));
    }
    units
}

// A KMP pass finds candidate starts in linear time even for a long pasted
// excerpt with a repetitive prefix. Ignore interior hyphens for this pass
// only. The original positions below decide which ones are optional.
fn candidates<'a>(page: &'a [Unit], term: &[Unit]) -> impl Iterator<Item = usize> + 'a {
    let first = term.iter().position(|x| x.ch != '-');
    let include = move |c| c != '-' || first.is_none();
    let key: Vec<_> = term.iter().map(|u| u.ch).filter(|&c| include(c)).collect();
    let mut prefix = vec![0; key.len()];
    for i in 1..key.len() {
        let mut n = prefix[i - 1];
        while n > 0 && key[i] != key[n] {
            n = prefix[n - 1];
        }
        prefix[i] = n + usize::from(key[i] == key[n]);
    }
    let mut positions = vec![0; key.len()];
    let (mut next, mut matched) = (0, 0);
    page.iter().enumerate().filter_map(move |(i, u)| {
        if !include(u.ch) {
            return None;
        }
        positions[next] = i;
        next = (next + 1) % key.len();
        while matched > 0 && u.ch != key[matched] {
            matched = prefix[matched - 1];
        }
        matched += usize::from(u.ch == key[matched]);
        if matched < key.len() {
            return None;
        }
        matched = prefix[matched - 1];
        positions[next].checked_sub(first.unwrap_or(0))
    })
}

pub fn search(query: &str, limit: usize, body: &[u8], previews: bool) -> Result<Vec<Hit>> {
    if body.len() > 1 << 20 || limit > 65536 {
        return Err(fail("INVALID_ARGUMENT"));
    }
    let text = str::from_utf8(body).map_err(|_| fail("INVALID_ARGUMENT"))?;
    let term = units(query.trim());
    let mut hits = Vec::new();
    if limit == 0 || term.is_empty() || text.is_empty() {
        return Ok(hits);
    }
    let page = units(text);
    let mut gaps = Vec::new();
    let mut previous = 0;
    // Charge the limit once per selectable grapheme even if a single
    // cluster contains the query twice. Stop scanning at the last match.
    let align = previews && !text.is_ascii();
    let mut boundaries = unicode_segmentation::UnicodeSegmentation::graphemes(text, true).scan(
        0u32,
        |offset, glyph| {
            *offset += glyph.encode_utf16().count() as u32;
            Some(*offset)
        },
    );
    // Bound even adversarial runs differing only in hyphenation. Never return a
    // partial result as though all occurrences had been examined.
    let mut work = (1 << 22) + 64 * page.len();
    for cursor in candidates(&page, &term) {
        let start = page[cursor].start;
        let (mut i, mut j) = (cursor, 0);
        if start < previous || page[i].ch != term[0].ch {
            continue;
        }
        gaps.clear();
        let mut end = start;
        // Only a hyphen flanked by letters at an actual line break may
        // disappear. Both alternatives meet again at the very next letter.
        // Decide locally on either side, without generating 2^n spellings.
        while i < page.len() && j < term.len() {
            if work == 0 {
                return Err(fail("INVALID_ARGUMENT"));
            }
            work -= 1;
            let p = &page[i];
            let q = &term[j];
            if p.ch == q.ch {
                if end < p.start {
                    gaps.push([end, p.start]);
                }
                end = p.end;
                i += 1;
                j += 1;
            } else if p.discretionary {
                i += 1;
            } else if q.discretionary {
                j += 1;
            } else {
                break;
            }
        }
        if j == term.len() {
            hits.push(Hit {
                start_utf16: start,
                end_utf16: end,
                omit_utf16: std::mem::take(&mut gaps),
                snippet: None,
            });
            // A single printed glyph may have expanded to several letters.
            previous = if align {
                boundaries.find(|&edge| edge >= end).unwrap_or(end)
            } else {
                end
            };
            if hits.len() == limit {
                break;
            }
        }
    }
    if previews && !hits.is_empty() {
        preview::attach(text, &page, &mut hits);
    }
    Ok(hits)
}
