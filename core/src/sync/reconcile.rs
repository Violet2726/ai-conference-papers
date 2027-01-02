//! Three-way reconciliation runs only for a pending local edit whose
//! server revision changed. The current server record owns untouched fields.
use super::{SAFE, Table, invalid};
use crate::error::Result;
use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::{BTreeMap, BTreeSet};

type Record = Map<String, Value>;
type Fields = BTreeSet<String>;

#[derive(Deserialize)]
struct Edit {
    table: Table,
    #[serde(default)]
    unconfirmed: bool,
    #[serde(default)]
    attempted: Fields,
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

fn changed(field: &str, base: &Record, local: &Record) -> bool {
    match field {
        "read" | "pinned" => {
            let flag = |r: &Record| r.get(field) == Some(&Value::Bool(true));
            flag(base) != flag(local)
        }
        _ => number(base, field) != number(local, field),
    }
}

fn tag_key(label: &str) -> String {
    format!("tag:{}", crate::hash(label.as_bytes()))
}

/// A response can be lost and its mutation superseded by another device.
/// Remember which independently mergeable fields could have reached that
/// base. Never keep old notes or a second copy of a removed tag in this set.
pub fn fields(input: &[u8]) -> Result<Fields> {
    let Edit {
        table,
        base,
        local,
        mut attempted,
        ..
    } = serde_json::from_slice(input).map_err(|_| invalid())?;
    let Some(local) = local else {
        attempted.insert("delete".into());
        return Ok(attempted);
    };
    let base = base.unwrap_or_default();
    let keys: &[&str] = match table {
        Table::Papers => &["saved", "read", "opened"],
        Table::Queries => &["pinned"],
        Table::Translations => &[],
    };
    for &field in keys {
        if changed(field, &base, &local) {
            attempted.insert(field.into());
        }
    }
    if table == Table::Papers {
        let initial: BTreeSet<_> = labels(&base).collect();
        let here: BTreeSet<_> = labels(&local).collect();
        attempted.extend(
            initial
                .symmetric_difference(&here)
                .map(|label| tag_key(label)),
        );
    }
    Ok(attempted)
}

fn tags(base: &Record, local: &Record, result: &mut Record, attempted: &Fields) {
    let initial: BTreeSet<_> = labels(base).collect();
    let here: BTreeSet<_> = labels(local).collect();
    let pending = attempted.iter().any(|key| key.starts_with("tag:"));
    if initial == here && !pending {
        return;
    }
    let touched = |label: &str| pending && attempted.contains(&tag_key(label));
    let mut seen = BTreeSet::new();
    let merged: Vec<Value> = labels(result)
        .filter(|t| here.contains(t) || (!initial.contains(t) && !touched(t)))
        .chain(labels(local).filter(|t| !initial.contains(t) || touched(t)))
        .filter(|t| seen.insert(*t))
        .map(Value::from)
        .collect();
    if merged.is_empty() {
        result.remove("tags");
    } else {
        result.insert("tags".into(), Value::Array(merged));
    }
}

fn visits(position: Option<&Value>) -> Result<BTreeMap<String, Record>> {
    let mut rows = BTreeMap::new();
    let Some(position) = position else {
        return Ok(rows);
    };
    let Value::Object(mut head) = position.clone() else {
        return Err(invalid());
    };
    let others = match head.remove("others") {
        Some(Value::Array(rows)) => rows,
        None => Vec::new(),
        _ => return Err(invalid()),
    };
    for row in std::iter::once(Value::Object(head)).chain(others) {
        let Value::Object(obj) = row else {
            return Err(invalid());
        };
        let hash = obj
            .get("sha256")
            .and_then(Value::as_str)
            .ok_or_else(invalid)?;
        let key = format!("{hash}/{}-{}", number(&obj, "first"), number(&obj, "last"));
        if obj.contains_key("others") || rows.insert(key, obj).is_some() {
            return Err(invalid());
        }
    }
    Ok(rows)
}

fn positions(base: Option<&Value>, local: &Value, remote: Option<&Value>) -> Result<Option<Value>> {
    // Moving one bookmark to the front also moves the previous head into
    // others. Neither that reordering nor untouched scopes are edits. An
    // older device must not restore them after a remote history clear.
    let before = visits(base)?;
    let mut newest = visits(remote)?;
    for (key, row) in visits(Some(local))? {
        if before.get(&key) != Some(&row)
            && newest
                .get(&key)
                .is_none_or(|other| number(&row, "at") > number(other, "at"))
        {
            newest.insert(key, row);
        }
    }
    let mut rows: Vec<_> = newest.into_iter().collect();
    // Latest timestamp, then descending ASCII scope key, server wins a tie
    // within one scope. Device insertion order never picks a different PDF.
    rows.sort_unstable_by(|(a, left), (b, right)| {
        (number(right, "at"), b).cmp(&(number(left, "at"), a))
    });
    let mut ordered = rows.into_iter().map(|(_, row)| row);
    let Some(mut head) = ordered.next() else {
        return Ok(None);
    };
    let others: Vec<_> = ordered.map(Value::Object).collect();
    if !others.is_empty() {
        head.insert("others".into(), Value::Array(others));
    }
    Ok(Some(Value::Object(head)))
}

fn paper(
    base: &Record,
    local: &Record,
    next: &mut Record,
    unconfirmed: bool,
    attempted: &Fields,
) -> Result<bool> {
    let mut conflict = false;
    if changed("saved", base, local) || attempted.contains("saved") {
        copy(local, next, "saved");
    }
    if changed("read", base, local) || attempted.contains("read") {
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
    tags(base, local, next, attempted);
    let opened = number(local, "opened");
    if (changed("opened", base, local) || attempted.contains("opened"))
        && (opened == 0 || opened > number(next, "opened"))
    {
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
            && let Some(merged) = positions(base.get("pdfPosition"), pdf, next.get("pdfPosition"))?
        {
            next.insert("pdfPosition".into(), merged);
        }
    }
    Ok(conflict)
}

pub fn merge(input: &[u8]) -> Result<Decision> {
    let Edit {
        table,
        unconfirmed,
        mut attempted,
        base,
        local,
        remote,
    } = serde_json::from_slice(input).map_err(|_| invalid())?;
    if !unconfirmed {
        attempted.clear();
    }
    let mut value = remote.clone();
    let conflict = match (local.as_ref(), value.as_mut()) {
        (None, None) => false,
        // A tombstone may cross a real edit, but not a new revision with
        // unchanged content. Preserve the edit as a dispute in the former case.
        (None, Some(_)) if base == remote => {
            value = None;
            false
        }
        (Some(_), None) => base != local || attempted.contains("delete"),
        (None, Some(_)) => true,
        (Some(here), Some(next)) => {
            let base = base.unwrap_or_default();
            match table {
                Table::Papers => paper(&base, here, next, unconfirmed, &attempted)?,
                Table::Queries => {
                    if changed("pinned", &base, here) || attempted.contains("pinned") {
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
