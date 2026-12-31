//! Project only requested records across the ABI. A search page often
//! touches 30 different 32-paper blocks. Deserializing all 960 papers in the
//! host wastes most of that work, especially when returning abstracts.
use crate::catalog::{Catalog, PAGE};
use crate::error::{Result, damaged, fail, require};
use serde_json::value::RawValue;
use std::collections::{BTreeMap, BTreeSet};

struct Page {
    accessed: u64,
    bytes: usize,
    records: Vec<Box<RawValue>>,
}

#[derive(Default)]
pub struct Pages {
    data: BTreeMap<String, Page>,
    stamp: u64,
    bytes: usize,
}

impl Pages {
    pub fn select<'a>(
        &'a mut self,
        catalog: &mut Catalog,
        role: &str,
        ordinals: &[usize],
    ) -> Result<Vec<&'a RawValue>> {
        if !matches!(role, "cards" | "details")
            || ordinals.len() > 200
            || ordinals.iter().any(|&n| n >= catalog.size)
        {
            return Err(fail("INVALID_ARGUMENT"));
        }
        if ordinals.is_empty() {
            return Ok(Vec::new());
        }
        catalog.request(&[role])?;
        let directory = &catalog.directories[role];
        let indices: BTreeSet<_> = ordinals.iter().map(|n| n / PAGE).collect();
        let mut need = Vec::new();
        let mut decode = Vec::new();
        let mut budget = crate::api::MAX_PAYLOAD;
        for i in indices {
            let b = &directory[i];
            if let Some(page) = self.data.get_mut(&b.path) {
                self.stamp += 1;
                page.accessed = self.stamp;
            } else {
                budget = budget
                    .checked_sub(b.max_decoded_bytes)
                    .ok_or_else(|| damaged(role))?;
                if catalog.has(b) {
                    decode.push(b.clone());
                } else {
                    need.push(b.clone());
                }
            }
        }
        require(need)?;
        for b in decode {
            let bytes = catalog.decoded(&b)?;
            let records: Vec<Box<RawValue>> =
                serde_json::from_slice(&bytes).map_err(|_| damaged(role))?;
            if records.len() != b.records || records.iter().any(|r| !r.get().starts_with('{')) {
                return Err(damaged(role));
            }
            self.stamp += 1;
            self.bytes += bytes.len();
            self.data.insert(
                b.path,
                Page {
                    accessed: self.stamp,
                    bytes: bytes.len(),
                    records,
                },
            );
        }
        let mut remaining = crate::api::MAX_PAYLOAD;
        let list = &catalog.directories[role];
        ordinals
            .iter()
            .map(|&n| {
                let row = self.data[&list[n / PAGE].path].records[n % PAGE].as_ref();
                remaining = remaining
                    .checked_sub(row.get().len() + 1)
                    .ok_or_else(|| fail("INVALID_ARGUMENT"))?;
                Ok(row)
            })
            .collect()
    }
    pub fn trim(&mut self) {
        while self.bytes > 8 << 20 || self.data.len() > 384 {
            let Some((key, _)) = self.data.iter().min_by_key(|(_, page)| page.accessed) else {
                break;
            };
            self.bytes -= self.data.remove(&key.clone()).unwrap().bytes;
        }
    }
}
