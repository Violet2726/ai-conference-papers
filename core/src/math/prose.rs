//! Separate typographic markup from mathematical operations.
use super::Formula;
use serde::Serialize;

#[derive(Default, Serialize)]
pub struct Reading<'a> {
    formulas: Vec<Formula<'a>>,
    prose: Vec<Group>,
}

#[derive(Serialize)]
struct Group {
    start_utf16: usize,
    end_utf16: usize,
    pieces: Vec<Piece>,
}

#[derive(Serialize)]
struct Piece {
    start_utf16: usize,
    end_utf16: usize,
    styles: Vec<&'static str>,
}

// Only copyable slices can become prose. There are no synthetic characters:
// even a printed percent sign points to the percent in the original escape.
struct Parser<'a> {
    rest: &'a str,
    units: usize,
    limit: usize,
    styles: Vec<&'static str>,
    pieces: Vec<Piece>,
    phrase: bool,
}

impl<'a> Parser<'a> {
    fn new(rest: &'a str, units: usize) -> Self {
        Self {
            rest,
            units,
            limit: units + 900,
            styles: vec![],
            pieces: vec![],
            phrase: false,
        }
    }

    fn skip(&mut self, bytes: usize) -> Option<()> {
        self.units += self.rest[..bytes].encode_utf16().count();
        self.rest = &self.rest[bytes..];
        (self.units <= self.limit).then_some(())
    }

    fn piece(&mut self, bytes: usize) -> Option<()> {
        if bytes == 0 || self.pieces.len() >= 128 || self.rest[..bytes].contains("://") {
            return None;
        }
        let start_utf16 = self.units;
        // Multiple text atoms separated by punctuation are also common
        // in function calls and numeric lists. Require a word boundary
        // inside the leading styled text before reflowing a compound.
        self.phrase |= self.rest[..bytes]
            .split_whitespace()
            .filter(|word| word.chars().any(char::is_alphabetic))
            .nth(1)
            .is_some();
        self.skip(bytes)?;
        self.pieces.push(Piece {
            start_utf16,
            end_utf16: self.units,
            styles: self.styles.clone(),
        });
        Some(())
    }

    fn group(&mut self) -> Option<()> {
        let head = rx!(r"^(?:\\([a-z]+)[ \t]*\{|\{\\([a-z]+)[ \t]+)").captures(self.rest)?;
        let style = match (
            head.get(1).map(|m| m.as_str()),
            head.get(2).map(|m| m.as_str()),
        ) {
            (Some("emph"), _) | (_, Some("em")) => "emph",
            (Some("textbf"), _) | (_, Some("bf")) => "textbf",
            (Some("textit"), _) | (_, Some("it")) => "textit",
            (Some("texttt"), _) | (_, Some("tt")) => "texttt",
            (Some("textsf"), _) | (_, Some("sf")) => "textsf",
            (Some("textrm"), _) | (_, Some("rm")) => "textrm",
            (Some("textsc"), _) | (_, Some("sc")) => "textsc",
            (Some("text"), _) => "text",
            (Some("mbox"), _) => "mbox",
            (Some("underline"), _) => "underline",
            _ => return None,
        };
        if self.styles.len() >= 12 {
            return None;
        }
        self.skip(head[0].len())?;
        let before = self.pieces.len();
        self.styles.push(style);
        loop {
            match self.rest.as_bytes().first()? {
                b'}' => {
                    self.styles.pop();
                    self.skip(1)?;
                    return (self.pieces.len() > before).then_some(());
                }
                b'$' => {
                    // Text mode may briefly switch back to math mode for
                    // another *styled* run. Bare operands stay mathematical.
                    self.skip(1)?;
                    self.group()?;
                    if !self.rest.starts_with('$') {
                        return None;
                    }
                    self.skip(1)?;
                }
                b'\\'
                    if self
                        .rest
                        .as_bytes()
                        .get(1)
                        .is_some_and(|c| b"%&#_{}".contains(c)) =>
                {
                    self.skip(1)?;
                    self.piece(1)?;
                }
                b'\\' | b'{' => self.group()?,
                _ => {
                    let plain = self.rest.find([
                        '{', '}', '$', '\\', '^', '_', '~', '%', '&', '#', '\n', '\r',
                    ])?;
                    self.piece(plain)?;
                }
            }
        }
    }

    // An inline expression must consist entirely of text groups and
    // intervening punctuation. Never strip a style from part of an equation.
    fn inline(mut self) -> Option<Vec<Piece>> {
        let mut brackets = Vec::new();
        self.group()?;
        if !self.rest.is_empty() && !self.phrase {
            return None;
        }
        while !self.rest.is_empty() {
            let count = self
                .rest
                .bytes()
                .take_while(|c| b" ()[],.;:!?".contains(c))
                .count();
            for c in self.rest[..count].bytes() {
                match c {
                    b'(' => brackets.push(b')'),
                    b'[' => brackets.push(b']'),
                    b')' | b']' if brackets.pop() != Some(c) => return None,
                    _ => {}
                }
            }
            if count > 0 {
                self.piece(count)?;
            }
            if !self.rest.is_empty() {
                self.group()?;
            }
        }
        brackets.is_empty().then_some(self.pieces)
    }
}

fn inline(text: &str, f: &Formula<'_>) -> Option<Vec<Piece>> {
    if f.display {
        return None;
    }
    let raw = &text[f.bytes.clone()];
    let delimiter = if raw.starts_with('$') { 1 } else { 2 };
    let body = &raw[delimiter..raw.len() - delimiter];
    let lead = body.len() - body.trim_start().len();
    let units = f.start_utf16 + delimiter + body[..lead].encode_utf16().count();
    Parser::new(body.trim(), units).inline()
}

// A rejected outer group owns its contents, even if a nested command
// would be readable in isolation. Consume it once to bound rescanning.
fn literal_end(body: &str) -> usize {
    let mut level = 1;
    let mut chars = body.char_indices();
    while let Some((i, c)) = chars.next() {
        match c {
            '\\' => {
                chars.next();
            }
            '{' => level += 1,
            '}' => {
                level -= 1;
                if level == 0 {
                    return i + 1;
                }
            }
            '\n' | '\r' => return i,
            _ => {}
        }
    }
    body.len()
}

fn outside(mut text: &str, mut units: usize, groups: &mut Vec<Group>) -> Option<()> {
    let next =
        rx!(r"https?://[^\s{}]+|\x60[^\x60\r\n]*\x60|\\\\|\{\\[A-Za-z]+[ \t]+|\\[A-Za-z]+[ \t]*\{");
    while let Some(head) = next.find(text) {
        let mut end = head.end();
        let token = head.as_str();
        if token.starts_with('\x60') {
            // Two TeX opening quotes can resemble one Markdown code run.
            let between = &token[1..token.len() - 1];
            if between.ends_with(char::is_whitespace)
                && text[end..].starts_with(|c: char| !c.is_whitespace())
                && rx!(r"'(?:\s|[.,;:!?])").is_match(between)
            {
                end = head.start() + 1;
            }
        } else if token == r"\begin{" {
            let body = &text[end..];
            // Math environments also occur without dollar delimiters.
            // A list, by contrast, still contains ordinary prose.
            if let Some(name) = rx!(r"^((?:math|displaymath|equation|eqnarray|align|alignat|flalign|gather|multline|split|aligned|gathered|cases|[pbBvV]?matrix|array)\*?)\}").captures(body) {
                let close = format!(r"\end{{{}}}", &name[1]);
                end = body
                    .find(&close)
                    .map_or(text.len(), |i| end + i + close.len());
            }
        } else if token.contains('{') {
            let start = head.start();
            let start_utf16 = units + text[..start].encode_utf16().count();
            let mut parser = Parser::new(&text[start..], start_utf16);
            if parser.group().is_some() {
                if groups.len() >= 1024 {
                    return None;
                }
                end = text.len() - parser.rest.len();
                groups.push(Group {
                    start_utf16,
                    end_utf16: parser.units,
                    pieces: parser.pieces,
                });
            } else {
                end += literal_end(&text[end..]);
            }
        }
        units += text[..end].encode_utf16().count();
        text = &text[end..];
    }
    Some(())
}

fn classify(text: &str) -> Option<Reading<'_>> {
    let candidates = super::scan(text)?;
    let mut result = Reading::default();
    let (mut byte, mut units) = (0, 0);
    for f in candidates {
        outside(&text[byte..f.bytes.start], units, &mut result.prose)?;
        byte = f.bytes.end;
        units = f.end_utf16;
        if let Some(pieces) = inline(text, &f) {
            result.prose.push(Group {
                start_utf16: f.start_utf16,
                end_utf16: f.end_utf16,
                pieces,
            });
        } else {
            result.formulas.push(f);
        }
        if result.formulas.len() + result.prose.len() > 1024 {
            return None;
        }
    }
    outside(&text[byte..], units, &mut result.prose)?;
    (result.formulas.len() + result.prose.len() <= 1024).then_some(result)
}

pub fn reading(text: &str) -> Reading<'_> {
    classify(text).unwrap_or_default()
}
