//! Three-way reconciliation runs only for a pending local edit whose
//! server revision changed. The current server record owns untouched fields.
use super::{SAFE, Table, invalid};
use crate::error::Result;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::{BTreeMap, BTreeSet};

type Record = Map<String, Value>;

#[derive(Deserialize)]
struct Edit {
    table: Table,
    #[serde(default)]
    unconfirmed: bool,
    base: Option<Record>,
    local: Option<Record>,
    remote: Option<Record>,
}

#[derive(Serialize)]
pub struct Decision {
    value: Option<Record>,
    conflict: bool,
    changed: bool,
}

#[derive(Deserialize, PartialEq)]
#[serde(rename_all = "snake_case")]
enum Choice {
    UseLocal,
    CombineNotes,
}

#[derive(Deserialize)]
struct Resolution {
    table: Table,
    choice: Choice,
    at: u64,
    // A missing field must never become an instruction to delete an edit.
    #[serde(deserialize_with = "Option::deserialize")]
    local: Option<Record>,
    #[serde(deserialize_with = "Option::deserialize")]
    remote: Option<Record>,
    #[serde(deserialize_with = "Option::deserialize")]
    current: Option<Record>,
}

fn note(record: &Record) -> Result<&str> {
    record
        .get("note")
        .and_then(Value::as_str)
        .ok_or_else(invalid)
}

/// Call with the original dispute and the current row inside one host transaction.
/// A text conflict owns just the note. Restores and deletes own the entire record.
pub fn resolve(input: &[u8]) -> Result<Decision> {
    let Resolution {
        table,
        choice,
        at,
        local,
        remote,
        mut current,
    } = serde_json::from_slice(input).map_err(|_| invalid())?;
    if at > SAFE || (local.is_none() && remote.is_none()) {
        return Err(invalid());
    }
    let stale = |value| Decision {
        value,
        conflict: true,
        changed: false,
    };
    if let (Table::Papers, Some(here), Some(then), Some(now)) =
        (table, &local, &remote, &mut current)
    {
        let before = note(now)?;
        if note(then)? != before {
            return Ok(stale(current));
        }
        let mine = note(here)?;
        let text = match choice {
            Choice::UseLocal => mine.to_owned(),
            Choice::CombineNotes if !mine.is_empty() && !before.is_empty() && mine != before => {
                format!("{before}\n\n{mine}")
            }
            _ => return Err(invalid()),
        };
        let version = |r: &Record| r.get("version").and_then(Value::as_u64).ok_or_else(invalid);
        let revision = version(here)?.max(version(now)?);
        if revision >= SAFE || text.encode_utf16().count() > 64000 {
            return Err(invalid());
        }
        now.insert("note".into(), text.into());
        now.insert("version".into(), (revision + 1).into());
        now.insert("modified".into(), at.into());
        return Ok(Decision {
            value: current,
            conflict: false,
            changed: true,
        });
    }
    if current != remote {
        return Ok(stale(current));
    }
    if choice != Choice::UseLocal {
        return Err(invalid());
    }
    Ok(Decision {
        changed: current != local,
        value: local,
        conflict: false,
    })
}

fn number(r: &Record, name: &str) -> u64 {
    r.get(name).and_then(Value::as_u64).unwrap_or_default()
}

fn copy(from: &Record, to: &mut Record, field: &str) {
    if let Some(value) = from.get(field) {
        to.insert(field.into(), value.clone());
    } else {
        to.remove(field);
    }
}

fn labels(r: &Record) -> impl Iterator<Item = &str> {
    r.get("tags")
        .and_then(Value::as_array)
        .into_iter()
        .flatten()
        .filter_map(Value::as_str)
}

fn tags(base: &Record, local: &Record, result: &mut Record) {
    let initial: BTreeSet<_> = labels(base).collect();
    let here: BTreeSet<_> = labels(local).collect();
    if initial == here {
        return;
    }
    let mut seen = BTreeSet::new();
    let merged: Vec<Value> = labels(result)
        .filter(|t| !initial.contains(t) || here.contains(t))
        .chain(labels(local).filter(|t| !initial.contains(t)))
        .filter(|t| seen.insert(*t))
        .map(Value::from)
        .collect();
    if merged.is_empty() {
        result.remove("tags");
    } else {
        result.insert("tags".into(), Value::Array(merged));
    }
}

fn positions(remote: Option<&Value>, local: &Value) -> Result<Value> {
    let mut newest = BTreeMap::new();
    for head in remote.into_iter().chain([local]) {
        let others = head.get("others").and_then(Value::as_array);
        for row in std::iter::once(head).chain(others.into_iter().flatten()) {
            let obj = row.as_object().ok_or_else(invalid)?;
            let hash = obj
                .get("sha256")
                .and_then(Value::as_str)
                .ok_or_else(invalid)?;
            let key = format!("{hash}/{}-{}", number(obj, "first"), number(obj, "last"));
            let at = number(obj, "at");
            let entry = newest.entry(key).or_insert((at, obj));
            if entry.0 < at {
                *entry = (at, obj);
            }
        }
    }
    let mut rows: Vec<_> = newest.into_iter().collect();
    // Latest timestamp, then descending ASCII scope key, server wins a tie
    // within one scope. Device insertion order never picks a different PDF.
    rows.sort_unstable_by(|(a, (ta, _)), (b, (tb, _))| (tb, b).cmp(&(ta, a)));
    let mut ordered = rows.into_iter().map(|(_, (_, object))| {
        let mut row = object.clone();
        row.remove("others");
        row
    });
    let mut head = ordered.next().ok_or_else(invalid)?;
    let others: Vec<_> = ordered.map(Value::Object).collect();
    if !others.is_empty() {
        head.insert("others".into(), Value::Array(others));
    }
    Ok(Value::Object(head))
}

fn paper(base: &Record, local: &Record, next: &mut Record, unconfirmed: bool) -> Result<bool> {
    let mut conflict = false;
    if number(local, "saved") != number(base, "saved") {
        copy(local, next, "saved");
    }
    let read = |r: &Record| r.get("read") == Some(&Value::Bool(true));
    if read(local) != read(base) {
        copy(local, next, "read");
    }
    let empty = Value::from("");
    let before = base.get("note").unwrap_or(&empty);
    let note = local.get("note").unwrap_or(&empty);
    let current = next.get("note").unwrap_or(&empty);
    // An earlier upload may have succeeded before another device edited
    // the row. Its mutation ID is gone. Don't discard a local undo just
    // because the text matches the last confirmed version.
    let possible_undo = unconfirmed && number(local, "version") > number(base, "version");
    if (note != before || possible_undo) && note != current {
        if before != current {
            conflict = true;
        } else {
            let version = number(next, "version");
            if version >= SAFE {
                return Err(invalid());
            }
            next.insert(
                "version".into(),
                number(local, "version").max(version + 1).into(),
            );
            copy(local, next, "note");
            copy(local, next, "modified");
        }
    }
    tags(base, local, next);
    let opened = number(local, "opened");
    if opened != number(base, "opened") && (opened == 0 || opened > number(next, "opened")) {
        copy(local, next, "opened");
        copy(local, next, "searchId");
        if opened == 0 {
            next.remove("position");
            next.remove("pdfPosition");
        }
    }
    if number(next, "opened") > 0 {
        let at = |r: &Record| {
            r.get("position")
                .and_then(Value::as_object)
                .map_or(0, |p| number(p, "at"))
        };
        if local.get("position") != base.get("position") && at(local) > at(next) {
            copy(local, next, "position");
        }
        if let Some(pdf) = local.get("pdfPosition")
            && Some(pdf) != base.get("pdfPosition")
        {
            next.insert(
                "pdfPosition".into(),
                positions(next.get("pdfPosition"), pdf)?,
            );
        }
    }
    Ok(conflict)
}

pub fn merge(input: &[u8]) -> Result<Decision> {
    let Edit {
        table,
        unconfirmed,
        base,
        local,
        remote,
    } = serde_json::from_slice(input).map_err(|_| invalid())?;
    let mut value = remote.clone();
    let conflict = match (local.as_ref(), value.as_mut()) {
        (None, None) => false,
        // A tombstone may cross a real edit, but not a new revision with
        // unchanged content. Preserve the edit as a dispute in the former case.
        (None, Some(_)) if base == remote => {
            value = None;
            false
        }
        (None, Some(_)) | (Some(_), None) => base.as_ref() != remote.as_ref().or(local.as_ref()),
        (Some(here), Some(next)) => {
            let base = base.unwrap_or_default();
            match table {
                Table::Papers => paper(&base, here, next, unconfirmed)?,
                Table::Queries => {
                    if here.get("pinned") != base.get("pinned").or(Some(&Value::Bool(false))) {
                        copy(here, next, "pinned");
                    }
                    next.insert(
                        "at".into(),
                        number(here, "at").max(number(next, "at")).into(),
                    );
                    false
                }
                Table::Translations => ["title", "abstract"]
                    .iter()
                    .any(|&k| here.get(k) != next.get(k)),
            }
        }
    };
    Ok(Decision {
        changed: value != remote,
        value,
        conflict,
    })
}
