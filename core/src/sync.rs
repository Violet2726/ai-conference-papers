//! A response may acknowledge a prefix, include an already acknowledged row
//! in its change feed, or return a later revision. Validate the whole page
//! before either client advances its durable cursor. Payloads stay opaque.
use crate::error::{Failure, Result, fail};
use serde::{Deserialize, Serialize};
use serde_json::value::RawValue;
use std::collections::{BTreeMap, BTreeSet};

mod reconcile;
pub use reconcile::merge;

const SAFE: u64 = (1 << 53) - 1;
fn invalid() -> Failure {
    fail("INVALID_SYNC")
}

#[derive(Deserialize, Serialize, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
#[serde(rename_all = "lowercase")]
enum Table {
    Papers,
    Queries,
    Translations,
}

#[derive(Deserialize)]
struct Exchange<'a> {
    #[serde(borrow)]
    sent: Batch<'a>,
    #[serde(borrow)]
    reply: Reply<'a>,
}

#[derive(Deserialize)]
struct Batch<'a> {
    cursor: u64,
    #[serde(borrow)]
    edits: Vec<Edit<'a>>,
}

#[derive(Deserialize)]
struct Edit<'a> {
    table: Table,
    key: &'a str,
    mutation: &'a str,
    base: u64,
    value: &'a RawValue,
}

#[derive(Deserialize)]
struct Reply<'a> {
    cursor: u64,
    more: bool,
    #[serde(borrow)]
    accepted: Vec<Receipt<'a>>,
    #[serde(borrow)]
    conflicts: Vec<Row<'a>>,
    #[serde(borrow)]
    changes: Vec<Row<'a>>,
}

#[derive(Deserialize)]
struct Receipt<'a> {
    mutation: &'a str,
    revision: u64,
}

#[derive(Deserialize, Serialize, Copy, Clone)]
pub struct Row<'a> {
    table: Table,
    key: &'a str,
    mutation: &'a str,
    revision: u64,
    // A missing field is a damaged response. Only an explicit null deletes.
    value: &'a RawValue,
}

impl Row<'_> {
    fn valid(&self) -> bool {
        let key = self.key;
        let valid_id = match self.table {
            Table::Papers => {
                key.len() <= 160
                    && crate::identity::paper_id(key)
                    && !key
                        .split('-')
                        .next()
                        .unwrap_or("")
                        .bytes()
                        .any(|c| c.is_ascii_uppercase())
            }
            _ => {
                key.len() == 64
                    && key
                        .bytes()
                        .all(|c| c.is_ascii_hexdigit() && !c.is_ascii_uppercase())
            }
        };
        valid_id
            && (1..=SAFE).contains(&self.revision)
            && rx!(r"^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}\z")
                .is_match(self.mutation)
            && (self.value.get() == "null" || self.value.get().starts_with('{'))
    }
}

/// Both the request and the server response use the normal wire format.
/// The payload is borrowed from the input, including the exact numeric
/// representation of PDF coordinates. No library data enters the catalog.
pub fn page(input: &[u8]) -> Result<Vec<Row<'_>>> {
    let Exchange { sent, reply } = serde_json::from_slice(input).map_err(|_| invalid())?;
    if sent.cursor > SAFE
        || sent.edits.len() > 100
        || reply.changes.len() > 100
        || reply.accepted.len() + reply.conflicts.len() > sent.edits.len()
        || (reply.more && reply.changes.is_empty())
    {
        return Err(invalid());
    }
    let mut answered = BTreeSet::new();
    let mut rows = Vec::new();
    for ack in reply.accepted {
        let edit = sent
            .edits
            .iter()
            .find(|e| e.mutation == ack.mutation)
            .ok_or_else(invalid)?;
        if !answered.insert(edit.mutation) || ack.revision <= edit.base {
            return Err(invalid());
        }
        rows.push(Row {
            key: edit.key,
            table: edit.table,
            value: edit.value,
            mutation: edit.mutation,
            revision: ack.revision,
        });
    }
    for row in &reply.conflicts {
        let edit = sent
            .edits
            .iter()
            .find(|e| e.table == row.table && e.key == row.key)
            .ok_or_else(invalid)?;
        if !answered.insert(edit.mutation)
            || row.revision <= edit.base
            || row.mutation == edit.mutation
        {
            return Err(invalid());
        }
    }
    // The byte budget can cut the batch short only at a conflict.
    if (answered.len() != sent.edits.len() && reply.conflicts.is_empty())
        || sent
            .edits
            .iter()
            .take(answered.len())
            .any(|e| !answered.contains(e.mutation))
    {
        return Err(invalid());
    }
    let mut cursor = sent.cursor;
    for row in &reply.changes {
        if row.revision <= cursor {
            return Err(invalid());
        }
        cursor = row.revision;
    }
    if cursor != reply.cursor {
        return Err(invalid());
    }
    let mut revisions = BTreeMap::new();
    let mut newest = BTreeMap::new();
    for row in rows.into_iter().chain(reply.conflicts).chain(reply.changes) {
        let id = (row.table, row.key);
        let event = (id, row.mutation, row.value.get() == "null");
        if !row.valid()
            || revisions
                .insert(row.revision, event)
                .is_some_and(|old| old != event)
        {
            return Err(invalid());
        }
        let prior = newest.entry(id).or_insert(row);
        if row.revision >= prior.revision {
            *prior = row;
        }
    }
    Ok(newest.into_values().collect())
}
