use crate::error::{Result, fail, invalid};
use serde::Serialize;

/// A match is an index key, never a URL to fetch. In particular, do not let a
/// browser URL parser normalize a dot segment to a different published paper.
#[derive(Debug, PartialEq, Eq, Serialize)]
pub struct Route {
    pub key: String,
    pub optional: bool,
}

fn direct(key: String) -> Result<Option<Route>> {
    Ok(Some(Route {
        key,
        optional: false,
    }))
}

pub fn paper_id(value: &str) -> bool {
    rx!(r"^[A-Za-z][A-Za-z0-9]{1,15}-[0-9]{4}-[A-Za-z0-9_-][A-Za-z0-9_.-]*\z").is_match(value)
}

/// Check a private object name, never a signed URL. The adapters validate
/// the transport and check the actual bytes. A publisher original may be
/// leased from another job by the same owner, using the exact source hash.
/// Translated editions belong to the one job that generated them.
pub fn pdf_object(owner: &str, path: &str, kind: &str, id: Option<&str>) -> bool {
    let uuid = |s: &str| {
        rx!(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\z").is_match(s)
    };
    let Some((account, tail)) = path.strip_prefix("papers/").and_then(|s| s.split_once('/')) else {
        return false;
    };
    if account != owner || !uuid(account) {
        return false;
    }
    if kind == "upload" {
        return id.is_some_and(|key| {
            uuid(key)
                && tail
                    .strip_prefix("uploads/")
                    .and_then(|s| s.strip_suffix(".pdf"))
                    == Some(key)
        });
    }
    let Some((job, rest)) = tail.split_once('/') else {
        return false;
    };
    let Some((attempt, file)) = rest.split_once('/') else {
        return false;
    };
    uuid(job)
        && uuid(attempt)
        && match (kind, file) {
            ("original", "original.pdf") => id.is_none(),
            ("monolingual", "monolingual.pdf") | ("bilingual", "bilingual.pdf") => id == Some(job),
            _ => false,
        }
}

/// Only the venue is case-insensitive. The publication can use a
/// case-sensitive external identifier after the year.
fn canonical_id(mut value: String) -> Option<String> {
    if !paper_id(&value) {
        return None;
    }
    let end = value.find('-')?;
    value[..end].make_ascii_lowercase();
    Some(value)
}

/// An exact catalog key never trims pasted text or accepts URL aliases.
pub fn paper_key(value: String) -> Option<String> {
    canonical_id(value).map(|id| format!("id:{id}"))
}

/// Parse a public review or link without opening a catalog. Preserve
/// duplicates so the recipient can explain them in the original order.
pub fn review_ids(ids: Vec<String>) -> Result<Vec<String>> {
    if !(1..=5000).contains(&ids.len()) {
        return Err(fail("INVALID_ARGUMENT"));
    }
    ids.into_iter()
        .map(|id| canonical_id(id).ok_or_else(|| fail("INVALID_ARGUMENT")))
        .collect()
}

fn forum(value: &str) -> bool {
    (8..=14).contains(&value.len())
        && value
            .bytes()
            .all(|c| c.is_ascii_alphanumeric() || c == b'-' || c == b'_')
}

/// A forum discussion can select a comment or carry a navigation referrer.
/// Neither selects a different paper. Reject unknown or repeated parameters.
fn forum_query(query: &str, discussion: bool) -> Result<String> {
    let mut paper = None;
    let (mut note, mut referrer) = (false, false);
    for pair in query.split('&') {
        let (name, raw) = pair
            .split_once('=')
            .ok_or_else(|| invalid("invalid_link"))?;
        let value = decode(raw)?;
        match name {
            "id" if paper.is_none() && forum(&value) => paper = Some(value),
            "noteId" if discussion && !note && forum(&value) => note = true,
            "referrer"
                if discussion
                    && !referrer
                    && !value.trim().is_empty()
                    && !value.chars().any(char::is_control) =>
            {
                referrer = true
            }
            _ => return Err(invalid("invalid_link")),
        }
    }
    paper.ok_or_else(|| invalid("invalid_link"))
}

fn arxiv(value: &str) -> bool {
    rx!(r"^[0-9]{2}(?:0[1-9]|1[0-2])\.[0-9]{4,5}(?:v[1-9][0-9]*)?\z").is_match(value)
}

fn forbidden(c: char) -> bool {
    c.is_whitespace() || c.is_control() || c == '\u{feff}'
}

fn doi(value: &str) -> bool {
    rx!(r"^10\.[0-9]{4,9}/").is_match(value)
        && value
            .split_once('/')
            .is_some_and(|(_, suffix)| !suffix.is_empty())
        && !value
            .chars()
            .any(|c| forbidden(c) || matches!(c, '<' | '>'))
}

fn decode(value: &str) -> Result<String> {
    let mut input = value.bytes();
    let mut bytes = Vec::with_capacity(value.len());
    while let Some(c) = input.next() {
        if c == b'%' {
            let mut digit = || {
                input
                    .next()
                    .and_then(|c| (c as char).to_digit(16))
                    .ok_or_else(|| invalid("invalid_link"))
            };
            bytes.push((digit()? * 16 + digit()?) as u8);
        } else {
            bytes.push(c);
        }
    }
    String::from_utf8(bytes).map_err(|_| invalid("invalid_link"))
}

pub fn identify(text: &str) -> Result<Option<Route>> {
    let text = text.trim_matches(|c: char| c.is_whitespace() || c == '\u{feff}');
    if rx!(r"^[a-zA-Z][a-zA-Z0-9]{1,15}-[0-9]{4}-").is_match(text) {
        return direct(paper_key(text.to_owned()).ok_or_else(|| invalid("invalid_identifier"))?);
    }
    let labeled = text.split_once(':');
    let doi_text = labeled.filter(|(label, _)| label.trim_end().eq_ignore_ascii_case("doi"));
    if doi_text.is_some() || rx!(r"^10\.[0-9]{4,}").is_match(text) {
        let value = doi_text.map_or(text, |(_, value)| value.trim_start());
        if doi(value) {
            return direct(format!("doi:{}", value.to_lowercase()));
        }
        return Err(invalid("invalid_doi"));
    }
    if let Some((label, value)) = labeled {
        let value = value.trim();
        if label.eq_ignore_ascii_case("arxiv") {
            if arxiv(value) {
                return direct(format!("arxiv:{value}"));
            }
            return Err(invalid("invalid_identifier"));
        }
        if label.eq_ignore_ascii_case("openreview") {
            if forum(value) {
                return direct(format!("or:{value}"));
            }
            return Err(invalid("invalid_identifier"));
        }
    }
    if rx!(r"(?i)^(?:[a-z]+://|(?:dx\.)?doi\.org/|openreview\.net/|arxiv\.org/)").is_match(text) {
        return link(text);
    }
    Ok(forum(text).then(|| Route {
        key: format!("or:{text}"),
        optional: true,
    }))
}

fn link(text: &str) -> Result<Option<Route>> {
    let bad = || invalid("invalid_link");
    let clean = if text.contains("://") {
        text.to_owned()
    } else {
        format!("https://{text}")
    };
    let m = rx!(r"(?i)^https?://([a-z0-9.-]+)(/[^?#]*)(?:\?([^#]+))?\z")
        .captures(&clean)
        .ok_or_else(bad)?;
    let host = m[1].to_ascii_lowercase();
    let path = decode(&m[2])?;
    let query = m.get(3).map_or("", |v| v.as_str());
    if path.chars().any(|c| forbidden(c) || c == '\\')
        || path.split('/').any(|s| matches!(s, "." | ".."))
    {
        return Err(bad());
    }
    if host == "openreview.net" && matches!(path.as_str(), "/forum" | "/pdf") {
        let code = forum_query(query, path == "/forum")?;
        return direct(format!("or:{code}"));
    }
    if !query.is_empty() || host == "openreview.net" {
        return Err(bad());
    }
    if matches!(host.as_str(), "doi.org" | "dx.doi.org") {
        if doi(&path[1..]) {
            return direct(format!("doi:{}", path[1..].to_lowercase()));
        }
        return Err(bad());
    }
    if host == "arxiv.org" {
        let parts = rx!(r"^/(abs|pdf)/([^/]+)/?\z")
            .captures(&path)
            .ok_or_else(bad)?;
        let mut value = &parts[2];
        if &parts[1] == "pdf" {
            value = value.strip_suffix(".pdf").unwrap_or(value);
        }
        if arxiv(value) {
            return direct(format!("arxiv:{value}"));
        }
        return Err(bad());
    }
    let path = if host == "dblp.org" && path.starts_with("/rec/") {
        path.strip_suffix(".html").unwrap_or(&path)
    } else {
        &path
    };
    if host.len() <= 253
        && !path.trim_matches('/').is_empty()
        && rx!(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}[a-z0-9]\z")
            .is_match(&host)
    {
        return direct(format!("url:{host}{}", path.trim_end_matches('/')));
    }
    Err(bad())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn private_copies_have_distinct_owners_purposes_and_lease_rules() {
        let owner = "6aa85292-1df9-4a49-a237-3d33410967be";
        let job = "c2890202-56f2-4fc2-8009-1b910c630349";
        let attempt = "cbd7277f-74ce-41de-bb84-90cb9b3478e1";
        let root = format!("papers/{owner}/{job}/{attempt}");
        let check = |key: &str, kind, id| pdf_object(owner, key, kind, id);
        let upload = format!("papers/{owner}/uploads/{job}.pdf");
        assert!(check(&upload, "upload", Some(job)));
        assert!(!check(&upload, "upload", Some(attempt)));
        assert!(!check(&upload, "original", None));
        let original = format!("{root}/original.pdf");
        assert!(check(&original, "original", None));
        assert!(!check(&original, "original", Some(job)));
        for kind in ["monolingual", "bilingual"] {
            let file = format!("{root}/{kind}.pdf");
            assert!(check(&file, kind, Some(job)));
            assert!(!check(&file, kind, Some(attempt)));
            assert!(!check(&file, "original", None));
            assert!(!pdf_object(attempt, &file, kind, Some(job)));
            assert!(!check(&original, kind, Some(job)));
            for bad in [
                file.replace(attempt, "unknown"),
                format!("{file}/other.pdf"),
                format!("{file}?query"),
                file.replace(job, ".."),
            ] {
                assert!(!check(&bad, kind, Some(job)));
            }
        }
    }

    #[test]
    fn public_selection_has_strict_ids_even_when_query_input_accepts_links() {
        let id = "iClR-2025-Ab_cd7";
        let selected = review_ids(vec![id.to_owned(), id.to_owned()]).unwrap();
        assert_eq!(selected, ["iclr-2025-Ab_cd7"; 2]);
        assert_eq!(
            paper_key(id.to_owned()),
            Some(format!("id:{}", selected[0]))
        );
        assert_eq!(
            identify(id).unwrap().unwrap().key,
            format!("id:{}", selected[0])
        );
        for invalid in [
            "",
            " acl-2023-p",
            "ACL-2025-p\n",
            "https://openreview.net/forum?id=a5lAwubXro",
        ] {
            assert!(review_ids(vec![invalid.to_string()]).is_err());
            assert!(paper_key(invalid.to_owned()).is_none());
        }
        assert!(review_ids(vec![]).is_err());
        assert!(review_ids(vec![id.to_owned(); 5001]).is_err());
    }

    #[test]
    fn forum_context_never_supplies_or_overrides_the_paper_id() {
        for query in [
            "id=a5lAwubXro&noteId=ixsTv5ktOY",
            "id=a5lAwubXro&referrer=%5BAuthor%20Console%5D",
            "noteId=ixsTv5ktOY&referrer=somewhere&id=a5lAwubXro",
        ] {
            let link = format!("https://openreview.net/forum?{query}");
            assert_eq!(identify(&link).unwrap().unwrap().key, "or:a5lAwubXro");
            let checked = crate::query::Query {
                q: link,
                ..Default::default()
            }
            .checked()
            .unwrap();
            assert_eq!(checked.q, "https://openreview.net/forum?id=a5lAwubXro");
        }
        for query in [
            "noteId=ixsTv5ktOY",
            "id=abcdefgh&id=abcdefgh",
            "id=abcdefgh&referrer=x&id=ijklmnop",
            "id=abcdefgh&noteId=123",
            "id=abcdefgh&noteId=ixsTv5ktOY&noteId=abcde123",
            "id=abcdefgh&referrer=x&referrer=y",
            "id=abcdefgh&referrer=%00",
            "id=abcdefgh&referrer=%gg",
            "id=abcdefgh&referrer=",
            "id=abcdefgh&",
            "id=abcdefgh&%69d=ijklmnop",
            "id=abcdefgh%26noteId%3Dijklmnop",
            "id=abcdefgh&redirect=https://example.com",
        ] {
            assert!(
                identify(&format!("https://openreview.net/forum?{query}")).is_err(),
                "{query}"
            );
        }
        assert!(identify("https://openreview.net/pdf?id=abcdefgh&noteId=ixsTv5ktOY").is_err());
    }

    #[test]
    fn preserves_publisher_path_and_rejects_nondeterministic_inputs() {
        for url in [
            "https://foo.com/a/../b",
            "https://foo.com/%2e%2E/b",
            "https://foo.com/A%tt",
            "https://doi.org/10.1000/%ff",
            "https://openreview.net/pdf?id=abcdefgh&x=3",
            "https://arxiv.org/abs/2313.12121",
            "https://user:pass@foo.com/paper",
        ] {
            assert!(identify(url).is_err(), "{url}");
        }
        assert_eq!(
            identify("https://DBLP.org/rec/conf/acl/X.html")
                .unwrap()
                .unwrap()
                .key,
            "url:dblp.org/rec/conf/acl/X"
        );
        assert_eq!(
            identify("https://doi.org/10.9999%2Fx%2Fy")
                .unwrap()
                .unwrap()
                .key,
            "doi:10.9999/x/y"
        );
    }
}
