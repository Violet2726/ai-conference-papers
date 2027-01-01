//! A navigation hint in a synced plain-text note. It cannot grant access or
//! identify a file by itself. Only consider files the host has verified and
//! associated with this paper and account. Never look up a file from a note.
use crate::error::{Result, fail};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fmt::Write;

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Kind {
    Original,
    Monolingual,
    Bilingual,
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct File {
    sha256: String,
    task: Option<String>,
    kind: Kind,
    first: u32,
    last: u32,
}

#[derive(Deserialize, Serialize, Clone, Copy, PartialEq)]
#[serde(rename_all = "lowercase")]
enum Side {
    Source,
    Translation,
    Both,
}

/// Centre of the selection in one printed half, with the top left at (0,0).
/// Coordinates are deliberately coarse. They disambiguate repeated strings,
/// never override the text or select the nearest unrelated result.
#[derive(Deserialize, Serialize, Clone, Copy)]
#[serde(deny_unknown_fields)]
struct Point {
    x: f64,
    y: f64,
}

impl Point {
    fn valid(self) -> bool {
        (0.0..=1.0).contains(&self.x) && (0.0..=1.0).contains(&self.y)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Candidates {
    point: Option<Point>,
    matches: Vec<Point>,
}

pub fn choose(body: &[u8]) -> Result<i32> {
    let Candidates { point, matches } =
        serde_json::from_slice(body).map_err(|_| fail("INVALID_ARGUMENT"))?;
    if point.is_some_and(|p| !p.valid()) || !matches.iter().all(|p| p.valid()) {
        return Err(fail("INVALID_ARGUMENT"));
    }
    let mut possible = matches.iter().enumerate().filter(|(_, m)| {
        point.is_none_or(|p| (m.x - p.x).abs().max((m.y - p.y).abs()) <= 1.0 / 64.0)
    });
    Ok(match (possible.next(), possible.next()) {
        (Some((index, _)), None) => index as i32,
        _ => -1,
    })
}

impl File {
    fn accepts(&self, side: Side, page: u32) -> bool {
        self.first > 0
            && (self.first..=self.last).contains(&page)
            && page <= i32::MAX as u32
            && match side {
                Side::Source => self.kind != Kind::Monolingual,
                Side::Translation => self.kind != Kind::Original,
                Side::Both => self.kind == Kind::Bilingual,
            }
    }

    // The original inside a spread belongs to the same source. A translation
    // belongs to one task across both outputs, including partial retranslation.
    fn stamp(&self, side: Side, page: u32, text: &str, point: Option<Point>) -> Option<String> {
        if !self.accepts(side, page)
            || !rx!(r"^[a-f0-9]{64}$").is_match(&self.sha256)
            || self.sha256.bytes().all(|b| b == b'0')
        {
            return None;
        }
        let (mark, task) = match side {
            Side::Source => ("S", ""),
            Side::Translation => ("T", self.task.as_deref()?),
            Side::Both => ("B", self.task.as_deref()?),
        };
        if side != Side::Source && (task.trim().is_empty() || task.len() > 256) {
            return None;
        }
        let mut tag = mark.to_owned();
        if let Some(p) = point {
            if !p.valid() || side == Side::Both {
                return None;
            }
            write!(
                tag,
                "{:02x}{:02x}",
                (p.x * 255.0).round() as u8,
                (p.y * 255.0).round() as u8
            )
            .unwrap();
        }
        let hash = Sha256::new()
            .chain_update(b"papers-passage\0")
            .chain_update(tag.as_bytes())
            .chain_update(self.sha256.as_bytes())
            .chain_update(page.to_be_bytes())
            .chain_update((task.len() as u32).to_be_bytes())
            .chain_update(task)
            .chain_update(text)
            .finalize();
        for byte in &hash[..10] {
            write!(tag, "{byte:02x}").unwrap();
        }
        Some(tag)
    }
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Passage {
    file: File,
    side: Side,
    page: u32,
    point: Option<Point>,
    text: String,
    #[serde(default)]
    english: bool,
    #[serde(default)]
    edition: String,
}

pub fn passage(body: &[u8]) -> Result<String> {
    let invalid = || fail("INVALID_ARGUMENT");
    let Passage {
        file,
        side,
        page,
        point,
        text,
        english,
        edition,
    } = serde_json::from_slice(body).map_err(|_| invalid())?;
    let text = text.trim().replace("\r\n", "\n").replace('\r', "\n");
    if text.is_empty()
        || text.encode_utf16().count() > 64_000
        || edition.len() > 512
        || edition.contains(['【', '】'])
        || edition.chars().any(char::is_control)
    {
        return Err(invalid());
    }
    let mut tag = file.stamp(side, page, &text, point).ok_or_else(invalid)?;
    // Count lines only for multiline quotations. Even blank lines, closing
    // quotes and quoted notes inside the selection stay part of the passage.
    let lines = text.lines().count();
    if lines > 1 {
        write!(tag, "/{lines}").unwrap();
    }
    let label = match (side, english) {
        (Side::Source, _) => "",
        (Side::Translation, true) => "Machine translation",
        (Side::Translation, false) => "机器译文",
        (Side::Both, true) => "Bilingual PDF with machine translation",
        (Side::Both, false) => "双语 PDF，含机译",
    };
    let at = if english {
        format!("Source p. {page}")
    } else {
        format!("原文第 {page} 页")
    };
    let caption = [label, edition.trim(), &format!("#{tag}"), &at]
        .into_iter()
        .filter(|s| !s.is_empty())
        .collect::<Vec<_>>()
        .join(" · ");
    Ok(format!("【{caption}】\n“{text}”"))
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Library {
    note: String,
    files: Vec<File>,
}

#[derive(Serialize)]
pub struct Excerpt {
    id: usize,
    page: u32,
    side: Side,
    point: Option<Point>,
    text: String,
    files: Vec<usize>,
}

struct Marked<'a> {
    prefix: &'a str,
    location: &'a str,
    page: u32,
    side: Side,
    tag: &'a str,
    count: usize,
    text: String,
}

fn marked<'a>(heading: &'a str, rest: &[&str]) -> Option<Marked<'a>> {
    let (prefix, stamp) = heading.strip_suffix('】')?.rsplit_once('#')?;
    if !prefix.starts_with('【') || (prefix != "【" && !prefix.ends_with(" · ")) {
        return None;
    }
    let (tag, location) = stamp.split_once(" · ")?;
    let page = location
        .strip_prefix("Source p. ")
        .or_else(|| location.strip_prefix("原文第 ")?.strip_suffix(" 页"))?
        .parse()
        .ok()?;
    let (tag, count) = match tag.split_once('/') {
        Some((tag, n)) => (tag, n.parse::<usize>().ok()?),
        None => (tag, 1),
    };
    if !matches!(tag.len(), 21 | 25)
        || !tag
            .bytes()
            .skip(1)
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
        || count == 0
    {
        return None;
    }
    let side = match tag.as_bytes()[0] {
        b'S' => Side::Source,
        b'T' => Side::Translation,
        b'B' => Side::Both,
        _ => return None,
    };
    let lines = rest.get(..count)?;
    if !lines.first()?.starts_with('“') || !lines.last()?.ends_with('”') {
        return None;
    }
    let block = lines.join("\n");
    let text = block.strip_prefix('“')?.strip_suffix('”')?;
    Some(Marked {
        prefix,
        location,
        page,
        side,
        tag,
        count,
        text: text.to_owned(),
    })
}

/// For reading and sharing only. No file access or identity is implied.
/// Keep the original for editing, navigation, synchronization and backup.
pub fn preview(body: &[u8]) -> Result<String> {
    let note: String = serde_json::from_slice(body).map_err(|_| fail("INVALID_ARGUMENT"))?;
    if note.encode_utf16().count() > 64_000 {
        return Err(fail("INVALID_ARGUMENT"));
    }
    let normalized = note.replace("\r\n", "\n").replace('\r', "\n");
    let lines: Vec<_> = normalized.split('\n').collect();
    let mut out = String::with_capacity(note.len());
    let mut i = 0;
    while i < lines.len() {
        if i > 0 {
            out.push('\n');
        }
        let line = lines[i];
        i += 1;
        if let Some(item) = marked(line, &lines[i..]) {
            // A selection can itself contain stamped notes. Its contents
            // must be copied literally, including leading and empty lines.
            write!(out, "{}{}】\n“{}”", item.prefix, item.location, item.text).unwrap();
            i += item.count;
        } else {
            out.push_str(line);
        }
    }
    Ok(out)
}

pub fn read(body: &[u8]) -> Result<Vec<Excerpt>> {
    let Library { note, files } =
        serde_json::from_slice(body).map_err(|_| fail("INVALID_ARGUMENT"))?;
    if note.encode_utf16().count() > 64_000 || files.len() > 1024 {
        return Err(fail("INVALID_ARGUMENT"));
    }
    let normalized = note.replace("\r\n", "\n").replace('\r', "\n");
    let lines: Vec<_> = normalized.split('\n').collect();
    let mut found = Vec::new();
    let mut i = 0;
    while i < lines.len() {
        let head = lines[i];
        i += 1;
        let id = i;
        let (page, side, tag, text) = if let Some(item) = marked(head, &lines[i..]) {
            i += item.count;
            (item.page, item.side, Some(item.tag), item.text)
        } else {
            // Already saved iOS notes contain only a language and source
            // page. Never downgrade a damaged stamped citation to this path.
            let Some(caps) = rx!(r"^〔(原文|译文)第 ([0-9]+) 页〕$").captures(head) else {
                continue;
            };
            let Ok(page) = caps[2].parse::<u32>() else {
                continue;
            };
            let side = if &caps[1] == "原文" {
                Side::Source
            } else {
                Side::Translation
            };
            let start = i;
            while i < lines.len()
                && !lines[i].is_empty()
                && !(lines[i].starts_with(['〔', '【']) && lines[i].ends_with(['〕', '】']))
            {
                i += 1;
            }
            (
                page,
                side,
                None,
                lines[start..i].join("\n").trim().to_owned(),
            )
        };
        if text.is_empty() {
            continue;
        }
        let point = if let Some(code) = tag.filter(|t| t.len() == 25) {
            let Ok(pair) = u16::from_str_radix(&code[1..5], 16) else {
                continue;
            };
            Some(Point {
                x: (pair >> 8) as f64 / 255.0,
                y: (pair & 255) as f64 / 255.0,
            })
        } else {
            None
        };
        let files: Vec<_> = files
            .iter()
            .enumerate()
            .filter_map(|(i, f)| {
                let eligible = match tag {
                    None => f.accepts(side, page),
                    Some(t) => f.stamp(side, page, &text, point).as_deref() == Some(t),
                };
                eligible.then_some(i)
            })
            .collect();
        if !files.is_empty() {
            found.push(Excerpt {
                id,
                page,
                side,
                point,
                text,
                files,
            });
        }
    }
    Ok(found)
}
