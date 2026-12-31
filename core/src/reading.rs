//! On-demand navigation over one page of positioned text. Never synthesize
//! a reading order or replace the PDF's mathematical content with OCR.
use crate::equation::{ANCHOR_EM, WINDOW_EM};
use crate::error::{Result, fail};
use serde::{Deserialize, Serialize};
use std::collections::BTreeMap;

#[derive(Deserialize, Copy, Clone)]
#[serde(rename_all = "lowercase")]
pub enum Side {
    Left,
    Right,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Line {
    text: String,
    #[serde(default)]
    font: String,
    bold: bool,
    size: f64,
    x: f64,
    y: f64,
    width: f64,
}

impl Line {
    fn right(&self) -> f64 {
        self.x + self.width
    }
    fn center(&self) -> f64 {
        self.x + self.width / 2.
    }
    fn accepts(&mut self, side: Option<Side>) -> bool {
        if !(0.025..0.96).contains(&self.y)
            || self.width <= 0.
            || self.width > 1.1
            || self.x < -0.1
            || self.right() > 1.1
            || self.size <= 0.
            || self.size > 1024.
        {
            return false;
        }
        if let Some(side) = side {
            let left = matches!(side, Side::Left);
            if (self.center() < 0.5) != left || self.width > 0.52 {
                return false;
            }
            self.x = self.x * 2. - if left { 0. } else { 1. };
            self.width *= 2.;
        }
        self.text = self.text.split_whitespace().collect::<Vec<_>>().join(" ");
        !self.text.is_empty()
            && !self.text.chars().any(|c| {
                c.is_control() || matches!(c,'\u{202a}'..='\u{202e}' | '\u{2066}'..='\u{2069}')
            })
    }
}

#[derive(Serialize, PartialEq, Copy, Clone, Debug)]
#[serde(rename_all = "lowercase")]
enum Kind {
    Section,
    Figure,
    Table,
    Algorithm,
    Equation,
}

#[derive(Serialize, Copy, Clone, Debug, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Placement {
    Upper,
    Middle,
    Lower,
}

#[derive(Serialize)]
struct Point {
    x: f64,
    y: f64,
}

#[derive(Serialize)]
pub struct Mark {
    kind: Kind,
    page: usize,
    level: usize,
    title: String,
    point: Point,
    placement: Placement,
    #[serde(skip_serializing_if = "Option::is_none")]
    window: Option<Window>,
}

/// Twelve em centred on the printed label. Render page margins white
/// even when part of this window lies above or below the crop box.
#[derive(Serialize)]
struct Window {
    x: f64,
    y: f64,
    width: f64,
    height: f64,
}

struct Page<'a> {
    lines: &'a [Line],
    body: f64,
    font: &'a str,
}

impl<'a> Page<'a> {
    fn new(lines: &'a [Line]) -> Self {
        // Ignore table cells, note superscripts and formula runs when
        // estimating body type. PDF.js supplies a stable font ID but
        // frequently exposes no weight, even for bold faces.
        let mut sizes = Vec::new();
        let mut fonts = BTreeMap::<&str, usize>::new();
        for line in lines {
            let letters = line.text.chars().filter(|c| c.is_alphabetic()).count();
            if letters >= 12 {
                sizes.push(line.size);
                *fonts.entry(&line.font).or_default() += letters;
            }
        }
        let font = fonts
            .into_iter()
            .max_by_key(|(_, n)| *n)
            .map_or("", |(f, _)| f);
        let body = if sizes.len() < 3 {
            0.
        } else {
            let mid = sizes.len() / 2;
            *sizes.select_nth_unstable_by(mid, f64::total_cmp).1
        };
        Self { lines, body, font }
    }

    // A printed label can be split between runs (small capitals, a
    // separate number or mixed font caption). Join on its baseline,
    // stopping at the gutter. Never join an arbitrary pair of rows.
    fn line(&self, index: usize) -> (String, usize) {
        let first = &self.lines[index];
        let mut text = first.text.clone();
        let mut end = index + 1;
        let mut right = first.right();
        for other in self.lines[end..].iter().take(24) {
            let gap = other.x - right;
            let max = if end == index + 1 && level(&first.text, true).is_some() {
                0.065
            } else {
                0.027
            };
            if !(-0.004..=max).contains(&gap)
                || (other.y - first.y).abs() >= 0.0047
                || !(0.76..=1.26).contains(&(other.size / first.size))
                || text.len() + other.text.len() > 768
            {
                break;
            }
            if gap > 0.0018
                || (end == index + 1
                    && first.text.ends_with(|c: char| c.is_ascii_digit())
                    && other.text.starts_with(char::is_alphabetic))
            {
                text.push(' ')
            }
            text.push_str(&other.text);
            right = other.right();
            end += 1;
        }
        (text, end)
    }

    fn follows_body(&self, start: &Line) -> bool {
        self.lines.iter().any(|p| {
            (0.006..0.019).contains(&(start.y - p.y))
                && p.x < start.x + 0.045
                && p.right() > start.x + 0.05
                && p.text
                    .chars()
                    .filter(|c| c.is_alphabetic())
                    .take(12)
                    .count()
                    == 12
                && (p.size / start.size - 1.).abs() < 0.13
        })
    }

    fn section(&self, i: usize) -> Option<(String, usize, usize)> {
        let start = &self.lines[i];
        if self.body == 0.
            || !(0.92..=1.7).contains(&(start.size / self.body))
            || !(start.bold
                || start.size > self.body * 1.065
                || (!self.font.is_empty() && !start.font.is_empty() && start.font != self.font))
        {
            return None;
        }
        let (mut title, mut next) = self.line(i);
        if title.chars().count() > 160
            || title.chars().filter(|c| c.is_alphabetic()).take(2).count() < 2
            || title.ends_with(['.', '。', ':', '：', ';', '；', ',', '，'])
        {
            return None;
        }
        let tier = if familiar(&title)
            || rx!(r"^(第[一二三四五六七八九十百0-9]{1,4}[章节]|[一二三四五六七八九十]{1,3}、)")
                .is_match(&title)
        {
            0
        } else {
            let (label, rest) = title.split_once(' ')?;
            if !rest.starts_with(|c: char| c.is_alphabetic() || matches!(c, '“' | '"' | '(')) {
                return None;
            }
            let separate = next > i + 1 && label == start.text;
            if !start.bold {
                if (rest.starts_with(char::is_lowercase) && !label.contains('.'))
                    || rest.starts_with('(')
                    || self.follows_body(start)
                    || self.lines.iter().any(|p| {
                        (p.y - start.y).abs() < 0.005
                            && (0.0..0.025).contains(&(start.x - p.right()))
                    })
                {
                    return None;
                }
                if separate {
                    let run = &self.lines[i + 1];
                    let cjk = rest.contains(|c: char| matches!(c, '\u{3400}'..='\u{9fff}'));
                    // Math variables, footnotes and checkboxes often look like
                    // a separate heading number, but change fonts immediately.
                    let capitals = rest.chars().any(|c| c.is_uppercase())
                        && !rest.chars().any(|c| c.is_lowercase());
                    if ((start.size - run.size).abs() > 0.55 && !capitals)
                        || (start.font != run.font && !cjk)
                        || run.x - start.right() < 0.008
                    {
                        return None;
                    }
                }
            }
            level(label, separate)?
        };
        // Wrapped headings use the title's indentation, not its label's.
        let title_run = &self.lines[if next > i + 1 && level(&start.text, true).is_some() {
            i + 1
        } else {
            i
        }];
        if let Some(tail) = self.lines.get(next)
            && self.lines[next - 1].right() - title_run.x > 0.25
            && ((tail.bold && title_run.bold)
                || (!tail.font.is_empty() && tail.font == title_run.font && tail.font != self.font))
            && (tail.size - title_run.size).abs() < 0.35
            && (tail.x - title_run.x).abs() < 0.008
            && (0.009..=0.024).contains(&(tail.y - title_run.y))
            && tail.text.starts_with(char::is_alphabetic)
            && !tail.text.contains([':', '：'])
            && !familiar(&tail.text)
            && title.chars().count() + tail.text.chars().count() < 160
        {
            title.push(' ');
            title.push_str(&tail.text);
            next += 1;
        }
        Some((title, tier, next))
    }

    fn caption(&self, i: usize) -> Option<(Kind, String, Placement, usize)> {
        let start = &self.lines[i];
        if !rx!(r"(?i)^(?:fig|tab|alg|图|表|算法)").is_match(&start.text) {
            return None;
        }
        let (title, next) = self.line(i);
        let cap = rx!(
            r"(?i)^(figure|fig\.?|table|algorithm|图|表格?|算法)\s*([a-z]?[1-9][0-9]{0,2}(?:\.[0-9]{1,3})?[a-z]?)\s*([:：.．。]|\s|$)"
        ).captures(&title)?;
        let label = &cap[1];
        let kind = match label.to_ascii_lowercase().as_str() {
            "table" | "表" | "表格" => Kind::Table,
            "algorithm" | "算法" => Kind::Algorithm,
            _ => Kind::Figure,
        };
        let punctuation = &cap[3];
        if !matches!(punctuation, ":" | "：") {
            if self.follows_body(start) {
                return None;
            }
            if punctuation.trim().is_empty() {
                let algorithm = kind == Kind::Algorithm
                    && self.lines.iter().any(|l| {
                        (0.006..0.052).contains(&(l.y - start.y))
                            && (l.x - start.x).abs() < 0.08
                            && rx!(r"(?i)^(?:[0-9]{1,2}[:：.]\s*)?(?:require|ensure|inputs?|outputs?|parameters?|输入|输出|参数)\s*[:：]")
                                .is_match(&l.text)
                    });
                if !algorithm && (label.is_ascii() || !start.bold) {
                    return None;
                }
            }
        }
        let placement = match kind {
            Kind::Figure => Placement::Lower,
            Kind::Table => self.table_side(start, self.lines[next - 1].right()),
            _ => Placement::Upper,
        };
        let mut title: String = title.chars().take(160).collect();
        // A label printed alone belongs to the caption directly below it.
        if title == cap[0]
            && let Some(tail) = self.lines.get(next)
            && (0.007..=0.023).contains(&(tail.y - start.y))
            && (tail.x - start.x).abs() < 0.025
            && tail.text.starts_with(char::is_alphabetic)
            && tail.text.chars().count() < 135
        {
            title.push(' ');
            title.push_str(&tail.text);
        }
        Some((kind, title, placement, next))
    }

    fn table_side(&self, start: &Line, right: f64) -> Placement {
        // Estimate which side of the caption contains tabular data.
        // Ignore adjacent text columns and long prose.
        let mut before = 0;
        let mut after = 0;
        for l in self.lines {
            let gap = l.y - start.y;
            if !(0.008..=0.092).contains(&gap.abs())
                || l.center() < start.x - 0.028
                || l.center() > right + 0.028
                || l.text.len() > 34
                || !l.text.contains(|x: char| x.is_ascii_digit())
            {
                continue;
            }
            if gap < 0. { before += 1 } else { after += 1 }
        }
        if before > after && before >= 3 {
            Placement::Lower
        } else if after > before && after >= 3 {
            Placement::Upper
        } else {
            Placement::Middle
        }
    }

    // A paper may switch from two columns to one in its appendix.
    // Match operators and frame the thumbnail in the very same column.
    fn column(&self, label: &Line, em: f64) -> (f64, f64) {
        if label.right() < 0.51 {
            return (0., 0.5);
        }
        // Glyph runs may end at the centre of a full-width derivation.
        // Require evidence of a prose margin and look for ink crossing
        // the gutter even when an extractor emits one word at a time.
        let (mut left, mut right, mut bridging) = (0, 0, 0);
        for l in self
            .lines
            .iter()
            .filter(|l| (l.y - label.y).abs() < 8. * em)
        {
            if l.x < 0.35 && l.width > 0.155 && (0.42..=0.50).contains(&l.right()) {
                left += 1;
            }
            if (0.503..0.56).contains(&l.x)
                && l.width > 0.1
                && l.text.chars().filter(|c| c.is_alphabetic()).take(6).count() == 6
            {
                right += 1;
            }
            if l.x < 0.495 && l.right() > 0.505 {
                bridging += 1;
            }
        }
        let margin = left.max(right);
        let paired = left > 0 && (bridging == 0 || (margin >= 3 && margin > bridging));
        if paired && label.right() > 0.84 {
            (0.5, 1.)
        } else {
            (0., 1.)
        }
    }

    fn equation_window(&self, label: &Line, height: f64, side: Option<Side>) -> Option<Window> {
        let em = label.size / height;
        if !(0.004..=0.025).contains(&em) {
            return None;
        }
        let (edge, boundary) = self.column(label, em);
        let split = boundary - edge == 0.5;
        // A long expression can end beyond a detached number. Fit the
        // printed overhang, without sampling the neighbouring column.
        let right = self
            .lines
            .iter()
            .filter(|l| {
                (l.y - label.y).abs() < 2. * em
                    && l.x >= edge
                    && l.right() <= boundary
                    && l.right() <= label.right() + 0.03
            })
            .map(Line::right)
            .fold(label.right(), f64::max);
        let end = (right + 0.015).min(boundary);
        let start = self
            .lines
            .iter()
            .filter(|l| (l.y - label.y).abs() < 8. * em)
            .filter(|l| l.x >= edge - 0.005 && l.right() <= end + 0.005)
            .map(|l| l.x)
            .fold(end - (if split { 0.365 } else { 0.57 }), f64::min);
        let start = (start - 0.018).max(edge);
        let (offset, scale) = match side {
            Some(Side::Left) => (0., 0.5),
            Some(Side::Right) => (0.5, 0.5),
            None => (0., 1.),
        };
        Some(Window {
            x: offset + start * scale,
            y: label.y - (ANCHOR_EM - 0.55) * em,
            width: (end - start) * scale,
            height: WINDOW_EM * em,
        })
    }

    fn equation(&self, i: usize, height: f64) -> Option<(String, f64)> {
        let line = &self.lines[i];
        if !line.text.ends_with([')', '）'])
            || !((0.425..0.507).contains(&line.right()) || (0.77..0.957).contains(&line.right()))
        {
            return None;
        }
        let label = rx!(r"[（(]\s*(?:[A-Z]\.?)?[1-9][0-9]{0,2}(?:\.[0-9]{1,3})?[a-z]?\s*[）)]$")
            .find(&line.text)?;
        let math = |s: &str| {
            s.contains([
                '=', '≈', '∼', '⇔', '≤', '≥', '≪', '≫', '≡', '∝', '≜', '∑', '∈', '∫', '∥', '→',
                '≔', '+', '−',
            ])
        };
        // Exclude superscripts, order notation and indexed variables.
        // An attached "(n)" can be a separate PDF run even with no
        // visible gap between the function name and its argument.
        let em = line.size / height;
        let prefix = &line.text[..label.start()];
        if line.size < self.body * 0.8
            || (!prefix.is_empty() && (!math(prefix) || prefix.ends_with(char::is_alphanumeric)))
            || (prefix.is_empty()
                && self.lines.iter().any(|l| {
                    (l.y - line.y).abs() < 0.4 * em
                        && (-0.003..0.32 * em).contains(&(line.x - l.right()))
                        && l.x < line.x
                }))
        {
            return None;
        }
        let (scope, boundary) = self.column(line, em);
        if !self.lines.iter().any(|l| {
            l.x >= scope
                && l.x < line.x + 0.002
                && l.right() <= boundary.min(line.right() + 0.03)
                && (-0.031..0.016).contains(&(l.y - line.y))
                && math(&l.text)
        }) {
            return None;
        }
        // The right-aligned number disambiguates adjacent equations. The
        // closest operator may be in the opposite column or on a subscript.
        let printed_width = (label.as_str().chars().count() as f64 * 0.007).min(line.width);
        Some((label.as_str().to_owned(), line.right() - printed_width / 2.))
    }
}

fn level(token: &str, separate: bool) -> Option<usize> {
    let label = token.strip_suffix('.').unwrap_or(token);
    if token.ends_with('.') && rx!(r"^(?:I{1,3}|IV|VI{0,3}|IX|X)$").is_match(label) {
        return Some(0);
    }
    let parts = label.split('.').count();
    if parts > 4 {
        return None;
    }
    for (n, s) in label.split('.').enumerate() {
        if n == 0
            && s.len() == 1
            && s.as_bytes()[0].is_ascii_uppercase()
            && (separate || token.ends_with('.') || parts > 1)
        {
            continue;
        }
        if !(1..=2).contains(&s.len())
            || s.starts_with('0')
            || !s.bytes().all(|x| x.is_ascii_digit())
        {
            return None;
        }
    }
    Some(parts - 1)
}

fn familiar(title: &str) -> bool {
    matches!(
        title.to_ascii_lowercase().as_str(),
        "abstract"
            | "summary"
            | "introduction"
            | "related work"
            | "background"
            | "method"
            | "methods"
            | "experiments"
            | "results"
            | "discussion"
            | "conclusion"
            | "conclusions"
            | "limitations"
            | "acknowledgements"
            | "acknowledgments"
            | "ethics statement"
            | "impact statement"
            | "references"
            | "bibliography"
            | "appendix"
            | "supplementary material"
            | "摘要"
            | "引言"
            | "相关工作"
            | "方法"
            | "实验"
            | "实验结果"
            | "讨论"
            | "结论"
            | "局限性"
            | "参考文献"
            | "致谢"
            | "附录"
    )
}

pub fn locate(page: usize, height: f64, side: Option<Side>, body: &[u8]) -> Result<Vec<Mark>> {
    let invalid = || fail("INVALID_ARGUMENT");
    if !(1..=1_000_000).contains(&page)
        || !(1.0..=100_000.0).contains(&height)
        || body.len() > 4 << 20
    {
        return Err(invalid());
    }
    let mut lines: Vec<Line> = serde_json::from_slice(body).map_err(|_| invalid())?;
    if lines.len() > 2048
        || lines
            .iter()
            .any(|l| l.text.chars().count() > 512 || l.font.len() > 128)
    {
        return Err(invalid());
    }
    lines.retain_mut(|l| l.accepts(side));
    let layout = Page::new(&lines);
    let mut marks = Vec::new();
    let mut i = 0;
    let mut front = page == 1;
    while i < lines.len() {
        let start = &lines[i];
        let (kind, title, level, placement, next, x) =
            if let Some((kind, title, placement, next)) = layout.caption(i) {
                (
                    kind,
                    title,
                    0,
                    placement,
                    next,
                    (start.x + lines[next - 1].right()) / 2.,
                )
            } else if let Some((title, x)) = layout.equation(i, height) {
                (Kind::Equation, title, 0, Placement::Middle, i + 1, x)
            } else if let Some((title, level, next)) = layout.section(i) {
                if front && matches!(title.to_ascii_lowercase().as_str(), "abstract" | "摘要") {
                    marks.retain(|m: &Mark| m.kind != Kind::Section);
                    front = false;
                }
                (
                    Kind::Section,
                    title,
                    level,
                    Placement::Upper,
                    next,
                    start.center(),
                )
            } else {
                i += 1;
                continue;
            };
        let x = x.clamp(0., 1.);
        let x = match side {
            Some(Side::Left) => x / 2.,
            Some(Side::Right) => 0.5 + x / 2.,
            None => x,
        };
        marks.push(Mark {
            kind,
            title,
            level,
            page,
            placement,
            point: Point { x, y: start.y },
            window: if kind == Kind::Equation {
                layout.equation_window(start, height, side)
            } else {
                None
            },
        });
        i = next;
    }
    Ok(marks)
}
