//! Public bibliographies. Never serialize a whole client object, even for JSON Lines.
//! File authorship, batching and delivery stay with the host.
use crate::error::{Result, fail};
use serde::{Deserialize, Serialize};
use serde_json::{Value, json};
use std::fmt::Write;

#[derive(Deserialize, Clone, Copy)]
#[serde(rename_all = "kebab-case")]
pub enum Format {
    Bibtex,
    Ris,
    CslJson,
    Csv,
    Jsonl,
    Plain,
}

#[derive(Deserialize, Serialize)]
struct Paper {
    id: String,
    venue: String,
    year: u16,
    title: String,
    authors: Vec<String>,
    #[serde(rename = "abstract")]
    summary: Option<String>,
    track: Option<String>,
    topic: Option<String>,
    presentation: Option<String>,
    url: String,
    pdf_url: Option<String>,
    doi: Option<String>,
    openreview_id: Option<String>,
    status: String,
    relations: Option<Value>,
    evidence: Option<Value>,
}

pub fn key(id: &str) -> String {
    let mut out = String::with_capacity(id.len() * 2 + 1);
    out.push('p');
    for b in id.as_bytes() {
        write!(out, "{b:02x}").unwrap();
    }
    out
}

fn tex(s: &str) -> String {
    let mut out = String::new();
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\textbackslash{}"),
            '~' => out.push_str("\\textasciitilde{}"),
            '^' => out.push_str("\\textasciicircum{}"),
            '{' | '}' | '&' | '%' | '#' | '_' | '$' => {
                out.push('\\');
                out.push(c);
            }
            _ => out.push(c),
        }
    }
    out
}

fn cell(out: &mut String, value: &str) {
    let quote = value.contains(['"', ',', '\r', '\n']);
    if quote {
        out.push('"');
    }
    if value
        .trim_start_matches(|c: char| c.is_whitespace() || c == '\u{feff}')
        .starts_with(['=', '+', '-', '@', '＝', '＋', '－', '＠'])
    {
        out.push('\'');
    }
    for c in value.chars() {
        if c == '"' {
            out.push('"');
        }
        out.push(c);
    }
    if quote {
        out.push('"');
    }
}

impl Paper {
    fn note(&self) -> &str {
        if matches!(self.status.as_str(), "withdrawn" | "retracted") {
            &self.status
        } else {
            ""
        }
    }

    fn bibtex(&self, out: &mut String) {
        let authors = self
            .authors
            .iter()
            .map(|n| format!("{{{}}}", tex(n)))
            .collect::<Vec<_>>()
            .join(" and ");
        let fields = [
            ("title", format!("{{{}}}", tex(&self.title))),
            ("author", authors),
            ("booktitle", tex(&self.venue)),
            ("year", self.year.to_string()),
            ("doi", tex(self.doi.as_deref().unwrap_or_default())),
            ("url", tex(&self.url)),
            ("note", self.note().into()),
        ];
        write!(out, "@inproceedings{{{}", key(&self.id)).unwrap();
        for (name, value) in fields {
            if !value.is_empty() {
                write!(out, ",\n  {name} = {{{value}}}").unwrap();
            }
        }
        out.push_str("\n}\n\n");
    }

    fn ris(&self, out: &mut String) {
        let mut field = |name: &str, value: &str| {
            if !value.is_empty() {
                let value = rx!(r"[\r\n]+").replace_all(value, " ");
                write!(out, "{name}  - {value}\r\n").unwrap();
            }
        };
        field("TY", "CONF");
        field("ID", &key(&self.id));
        field("TI", &self.title);
        for name in &self.authors {
            field("AU", name);
        }
        field("T2", &self.venue);
        field("PY", &self.year.to_string());
        field("DO", self.doi.as_deref().unwrap_or_default());
        field("UR", &self.url);
        field("N1", self.note());
        out.push_str("ER  - \r\n\r\n");
    }

    fn csl(&self) -> Value {
        let mut entry = json!({
            "id":key(&self.id),"type":"paper-conference",
            "title":self.title,"author":self.authors.iter().map(|literal|json!({"literal":literal})).collect::<Vec<_>>(),
            "container-title":self.venue,"issued":{"date-parts":[[self.year]]},"URL":self.url
        });
        if let Some(doi) = self.doi.as_ref().filter(|s| !s.is_empty()) {
            entry["DOI"] = json!(doi);
        }
        if !self.note().is_empty() {
            entry["note"] = json!(self.note());
        }
        entry
    }

    fn csv(&self, out: &mut String) {
        cell(out, &self.id);
        for value in [
            &self.title,
            &self.authors.join("; "),
            &self.venue,
            &self.year.to_string(),
            self.track.as_deref().unwrap_or_default(),
            &self.status,
            self.doi.as_deref().unwrap_or_default(),
            &self.url,
            self.pdf_url.as_deref().unwrap_or_default(),
        ] {
            out.push(',');
            cell(out, value);
        }
        out.push_str("\r\n");
    }

    fn plain(&self, out: &mut String) {
        writeln!(out, "{}", self.title).unwrap();
        if !self.authors.is_empty() {
            writeln!(out, "{}", self.authors.join(", ")).unwrap();
        }
        write!(out, "{} {}", self.venue, self.year).unwrap();
        if let Some(track) = self
            .track
            .as_deref()
            .filter(|t| !t.is_empty() && *t != "Main")
        {
            write!(out, " · {track}").unwrap();
        }
        if !self.status.is_empty() && self.status != "published" {
            write!(out, " · {}", self.status).unwrap();
        }
        out.push('\n');
        if let Some(doi) = self.doi.as_ref().filter(|s| !s.is_empty())
            && self
                .evidence
                .as_ref()
                .is_none_or(|v| v["doi_unresolved_on"].is_null())
        {
            out.push_str("https://doi.org/");
            out.push_str(doi);
        } else {
            out.push_str(&self.url);
        }
    }
}

/// The host can pass a single page or a series of non-overlapping pages.
/// Only the first/last calls own headers/trailers, including the empty case.
pub fn render(
    format: Format,
    offset: usize,
    start: bool,
    end: bool,
    body: &[u8],
) -> Result<String> {
    let records: Vec<Paper> = serde_json::from_slice(body).map_err(|_| fail("INVALID_ARGUMENT"))?;
    if records.len() > 512 || start && offset != 0 {
        return Err(fail("INVALID_ARGUMENT"));
    }
    let mut out = String::new();
    if start {
        match format {
            Format::CslJson => out.push('['),
            Format::Csv => {
                out.push_str("id,title,authors,venue,year,track,status,doi,url,pdf_url\r\n")
            }
            _ => {}
        }
    }
    for (i, row) in records.iter().enumerate() {
        match format {
            Format::Bibtex => row.bibtex(&mut out),
            Format::Ris => row.ris(&mut out),
            Format::Csv => row.csv(&mut out),
            Format::CslJson => {
                if offset != 0 || i != 0 {
                    out.push(',');
                }
                out.push_str(&row.csl().to_string());
            }
            Format::Jsonl => {
                out.push_str(&serde_json::to_string(row).map_err(|_| fail("INVALID_ARGUMENT"))?);
                out.push('\n');
            }
            Format::Plain => {
                if offset != 0 || i != 0 {
                    out.push_str("\n\n");
                }
                row.plain(&mut out);
            }
        }
    }
    if end && matches!(format, Format::CslJson) {
        out.push_str("]\n");
    }
    Ok(out)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn plain_reference_preserves_the_title_and_track() {
        let row = json!({"id":"a","venue":"ACL","year":2023,"track":"Short","authors":["Li", "苏"],
                        "status":"published","title":"A* or C++?","url":"https://example.org/","doi":"10.18653/paper"});
        let data = serde_json::to_vec(&[row]).unwrap();
        let text = render(Format::Plain, 0, true, true, &data).unwrap();
        assert_eq!(
            text,
            "A* or C++?\nLi, 苏\nACL 2023 · Short\nhttps://doi.org/10.18653/paper"
        );
    }

    #[test]
    fn public_projection_and_injection_boundaries() {
        let row = json!({"id":"Öé","venue":"Conf","year":2026,"authors":["Wang, 李"],"status":"retracted","title":"  =x%\\end{test}\r\nER  - boom","url":"https://example.org/","doi":"10.1000/abc","evidence":{"doi_unresolved_on":"2026-06-02"},"notes":"private","translation":{"secret":"private"}});
        let data = serde_json::to_vec(&[row]).unwrap();
        let one = |f| render(f, 0, true, true, &data).unwrap();
        assert!(one(Format::Csv).contains("\"'  =x"));
        assert!(one(Format::Bibtex).contains(r"\%\textbackslash{}end\{test\}"));
        assert!(!one(Format::Ris).contains("\nER  - boom"));
        assert!(
            one(Format::Plain).ends_with("\nWang, 李\nConf 2026 · retracted\nhttps://example.org/")
        );
        assert!(!one(Format::Jsonl).contains("private"));
        assert_eq!(key("Öé"), "pc396c3a9");
        let first = render(Format::CslJson, 0, true, false, &data).unwrap();
        let last = render(Format::CslJson, 1, false, true, &data).unwrap();
        let parsed: Vec<Value> = serde_json::from_str(&(first + &last)).unwrap();
        assert_eq!(parsed.len(), 2);
        assert_eq!(parsed[1]["note"], "retracted");
    }
}
