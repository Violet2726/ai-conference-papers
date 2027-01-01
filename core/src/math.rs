//! Locate inline TeX without changing the source. These offsets are for
//! TextKit and the DOM (UTF-16), never catalog search evidence (scalars).
use serde::Serialize;
use std::borrow::Cow;
mod prose;
pub use prose::reading;

#[derive(Debug, Serialize)]
pub struct Formula<'a> {
    #[serde(skip)]
    bytes: std::ops::Range<usize>,
    start_utf16: usize,
    end_utf16: usize,
    display: bool,
    latex: Cow<'a, str>,
}

// Double escapes in imported inline commands should not become line breaks.
// Leave ambiguous pairs, explicit rows and environments exactly as printed.
fn presentation(body: &str, display: bool) -> Cow<'_, str> {
    let text = if display
        || !body.contains(r"\\")
        || rx!(r"&|\\(?:begin|end)\b|\\\\(?:[^a-zA-Z{}|%#,!]|$)").is_match(body)
    {
        Cow::Borrowed(body)
    } else {
        Cow::Owned(body.replace(r"\\", "\\"))
    };

    // A raw % in a one-line percentage is a TeX comment marker. Escape
    // only unambiguous numeric suffixes (including both ends of a range)
    // or a literal unit. Do not strip comments or change escaped tokens.
    if !text.contains('%') || display {
        return text;
    }
    let mut output = String::new();
    let mut from = 0;
    for (index, _) in text.match_indices('%') {
        let before = &text[..index];
        if before.ends_with('\\') {
            continue;
        }
        let rest = text[index + 1..].trim_start();
        if text.trim() != "%"
            && (!before.trim_end().ends_with(|c: char| c.is_ascii_digit())
                || !rx!(r"^(?:\}*\s*$|(?:[-–−]|\\sim|\\text\{[-–−]\})\s*\d)").is_match(rest))
        {
            return text;
        }
        output.push_str(&text[from..index]);
        output.push_str(r"\%");
        from = index + 1;
    }
    if from == 0 {
        return text;
    }
    output.push_str(&text[from..]);
    Cow::Owned(output)
}

fn plausible_dollars(plain: &str, body: &str, tail: &str) -> bool {
    let surface = rx!(r"\\(?:[a-zA-Z]+|.)").replace_all(plain, "#");
    if rx!(r"\b[a-zA-Z]{2,}(\s+[a-z]{2,}){2}\b").is_match(&surface) {
        return false;
    }
    if rx!(r"^\s*\d").is_match(&surface)
        && (rx!(r"\s+[a-zA-Z]{2,}\b").is_match(&surface)
            || (!plain.contains(['\\', '^', '_', '{', '}'])
                && tail.starts_with(|c: char| c.is_ascii_digit())))
    {
        return false;
    }
    !body.ends_with(char::is_whitespace) || !rx!(r"^\\[a-zA-Z]").is_match(tail)
}

fn close<'a>(input: &'a str, right: &str, max: usize, budget: &mut usize) -> Option<&'a str> {
    let mut chars = input.char_indices();
    let mut depth = 0;
    let mut plain = String::new();
    let mut units = 0;
    while let Some((offset, c)) = chars.next() {
        if units > max || *budget == 0 || c == '\n' {
            return None;
        }
        *budget -= 1;
        if depth == 0
            && let Some(tail) = input[offset..].strip_prefix(right)
        {
            let body = &input[..offset];
            if body.trim().is_empty()
                || body.bytes().all(|b| b == b'\\')
                || (right == "$" && !plausible_dollars(&plain, body, tail))
            {
                return None;
            }
            return Some(body);
        }
        units += c.len_utf16();
        match c {
            '\\' => {
                let (_, next) = chars.next()?;
                if next == '\n' {
                    return None;
                }
                units += next.len_utf16();
                if depth == 0 {
                    plain.push(c);
                    plain.push(next);
                }
            }
            '{' => depth += 1,
            '}' => {
                if depth == 0 {
                    return None;
                }
                depth -= 1;
                if depth == 0 {
                    plain.push_str("{}");
                }
            }
            _ if depth == 0 => plain.push(if c.is_whitespace() { ' ' } else { c }),
            _ => {}
        }
    }
    None
}

pub fn spans(text: &str) -> Vec<Formula<'_>> {
    scan(text).unwrap_or_default()
}

fn scan(text: &str) -> Option<Vec<Formula<'_>>> {
    if !text.contains(['$', '\\']) || text.encode_utf16().count() > 100_000 {
        return None;
    }
    // An untrusted text can contain thousands of overlapping, unmatched
    // opening delimiters. Bound rescans and fall back to the literal field.
    let mut budget = 400_000;
    let mut spans = Vec::new();
    let (mut next, mut head, mut units) = (0, 0, 0);
    while let Some(offset) = text[next..].find(['$', '\\']) {
        let start = next + offset;
        next = start + 1;
        if start > 0 && text.as_bytes()[start - 1] == b'\\' {
            continue;
        }
        let rest = &text[start..];
        let (right, display) = if rest.starts_with("$$") {
            ("$$", true)
        } else if rest.starts_with('$') {
            ("$", false)
        } else if rest.starts_with(r"\(") {
            (r"\)", false)
        } else if rest.starts_with(r"\[") {
            (r"\]", true)
        } else {
            continue;
        };
        next = start + right.len();
        let max = if display { 1800 } else { 900 };
        if let Some(body) = close(&text[next..], right, max, &mut budget) {
            let start_utf16 = units + text[head..start].encode_utf16().count();
            next += body.len() + right.len();
            units = start_utf16 + text[start..next].encode_utf16().count();
            head = next;
            spans.push(Formula {
                bytes: start..next,
                start_utf16,
                end_utf16: units,
                display,
                latex: presentation(body, display),
            });
        }
        if budget == 0 || spans.len() > 1024 {
            return None;
        }
    }
    Some(spans)
}
