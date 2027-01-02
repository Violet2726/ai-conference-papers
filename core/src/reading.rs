//! On-demand navigation over one page of positioned text. Never synthesize
//! a reading order or replace the PDF's mathematical content with OCR.
pub mod authors;
mod displays;
pub mod excerpts;
pub mod find;
mod sections;
pub mod titles;

use crate::error::{Result, fail};
use sections::level;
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

/// Render margins outside the crop box as white. Leave space above
/// the label for preceding rows in a multiline derivation.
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
    clear_gutter: bool,
}

impl<'a> Page<'a> {
    fn new(lines: &'a [Line]) -> Self {
        // Ignore table cells, note superscripts and formula runs when
        // estimating body type. PDF.js supplies a stable font ID but
        // frequently exposes no weight, even for bold faces.
        let mut sizes = Vec::new();
        let mut paragraphs = Vec::new();
        let mut fonts = BTreeMap::<&str, usize>::new();
        for line in lines {
            let letters = line.text.chars().filter(|c| c.is_alphabetic()).count();
            if letters >= 12 {
                sizes.push(line.size);
                if line.width > 0.2 && !line.bold {
                    paragraphs.push(line.size);
                }
                *fonts.entry(&line.font).or_default() += letters;
            }
        }
        let font = fonts
            .into_iter()
            .max_by_key(|(_, n)| *n)
            .map_or("", |(f, _)| f);
        if paragraphs.len() >= 4 {
            sizes = paragraphs;
        }
        let body = if sizes.len() < 3 {
            0.
        } else {
            let mid = sizes.len() / 2;
            *sizes.select_nth_unstable_by(mid, f64::total_cmp).1
        };
        Self {
            lines,
            body,
            font,
            clear_gutter: Self::clear_gutter(lines),
        }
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
            let script = gap.abs() < 0.005
                && other.text.chars().count() <= 2
                && (other.y - first.y).abs() < 0.008
                && (0.58..0.76).contains(&(other.size / first.size));
            if !(-0.004..=max).contains(&gap)
                || (!script
                    && ((other.y - first.y).abs() >= 0.0058
                        || !(0.76..=1.26).contains(&(other.size / first.size))))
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
}

fn parse(body: &[u8], side: Option<Side>) -> Result<Vec<Line>> {
    let invalid = || fail("INVALID_ARGUMENT");
    if body.len() > 4 << 20 {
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
    Ok(lines)
}

pub fn locate(page: usize, height: f64, side: Option<Side>, body: &[u8]) -> Result<Vec<Mark>> {
    if !(1..=1_000_000).contains(&page) || !(1.0..=100_000.0).contains(&height) {
        return Err(fail("INVALID_ARGUMENT"));
    }
    let lines = parse(body, side)?;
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
    // A two-column PDF can enumerate lines by drawing order or by
    // baseline. Read down the left column first only when there is a
    // continuous gutter throughout this set of destinations.
    if marks.len() > 1 {
        let min = marks.iter().map(|m| m.point.y).fold(1., f64::min);
        let max = marks.iter().map(|m| m.point.y).fold(0., f64::max);
        let (left, right, _) = Page::margins(lines.iter());
        if left >= 3
            && right >= 3
            && !lines.iter().any(|line| {
                (min - 0.005..=max + 0.005).contains(&line.y)
                    && line.x < 0.495
                    && line.right() > 0.505
            })
        {
            let middle = match side {
                Some(Side::Left) => 0.25,
                Some(Side::Right) => 0.75,
                None => 0.5,
            };
            marks.sort_by(|a, b| {
                (a.point.x >= middle)
                    .cmp(&(b.point.x >= middle))
                    .then_with(|| a.point.y.total_cmp(&b.point.y))
            });
        }
    }
    Ok(marks)
}
