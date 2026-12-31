//! Project only requested records across the ABI. A search page often
//! touches 30 different 32-paper blocks. Deserializing all 960 papers in the
//! host wastes most of that work, especially when returning abstracts.
use crate::catalog::{Catalog, PAGE};
use crate::error::{Result, damaged, fail, require};
use serde_json::value::RawValue;
use std::collections::{BTreeMap, BTreeSet};

const CACHE_BYTES: usize = 8 << 20;
const _: () = assert!(PAGE <= u32::BITS as usize);
struct Page {
    accessed: u64,
    bytes: usize,
    records: Vec<Option<Box<RawValue>>>,
    requested: u32,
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
        let indices: BTreeSet<_> = ordinals
            .iter()
            .filter(|&&n| {
                self.data
                    .get(&directory[n / PAGE].path)
                    .is_none_or(|page| page.records[n % PAGE].is_none())
            })
            .map(|n| n / PAGE)
            .collect();
        let mut need = Vec::new();
        let mut decode = Vec::new();
        let mut budget = crate::api::MAX_PAYLOAD;
        for i in indices {
            let b = &directory[i];
            budget = budget
                .checked_sub(b.max_decoded_bytes)
                .ok_or_else(|| damaged(role))?;
            if catalog.has(b) {
                decode.push(b.clone());
            } else {
                need.push(b.clone());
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
            let requested = self.data.remove(&b.path).map_or(0, |old| {
                self.bytes -= old.bytes;
                old.requested
            });
            let size = bytes.len()
                + b.path.len()
                + std::mem::size_of::<Page>()
                + std::mem::size_of_val(records.as_slice());
            self.bytes += size;
            self.stamp += 1;
            self.data.insert(
                b.path,
                Page {
                    accessed: self.stamp,
                    bytes: size,
                    records: records.into_iter().map(Some).collect(),
                    requested,
                },
            );
        }
        let list = &catalog.directories[role];
        for &n in ordinals {
            self.stamp += 1;
            let page = self
                .data
                .get_mut(&list[n / PAGE].path)
                .ok_or_else(|| damaged(role))?;
            page.accessed = self.stamp;
            page.requested |= 1 << (n % PAGE);
        }
        let mut remaining = crate::api::MAX_PAYLOAD;
        ordinals
            .iter()
            .map(|&n| {
                let row = self.data[&list[n / PAGE].path].records[n % PAGE]
                    .as_deref()
                    .ok_or_else(|| damaged(role))?;
                remaining = remaining
                    .checked_sub(row.get().len() + 1)
                    .ok_or_else(|| fail("INVALID_ARGUMENT"))?;
                Ok(row)
            })
            .collect()
    }
    pub fn trim(&mut self) {
        if self.bytes <= CACHE_BYTES {
            return;
        }
        // Scrolls benefit from nearby records. For a relevance ranking,
        // however, most of each inflated block may never be requested.
        // Reclaim those neighbours before evicting an actual search hit.
        for page in self.data.values_mut() {
            for (i, record) in page.records.iter_mut().enumerate() {
                if page.requested & (1 << i) == 0
                    && let Some(value) = record.take()
                {
                    let len = value.get().len();
                    page.bytes -= len;
                    self.bytes -= len;
                }
            }
        }
        if self.bytes <= CACHE_BYTES {
            return;
        }
        // Evict a batch so scrolling through a full catalog doesn't sort
        // the working set for every new page.
        let mut order: Vec<_> = self.data.values().map(|p| (p.accessed, p.bytes)).collect();
        order.sort_unstable();
        let mut cutoff = 0;
        for (stamp, bytes) in order {
            cutoff = stamp;
            self.bytes -= bytes;
            if self.bytes <= CACHE_BYTES * 3 / 4 {
                break;
            }
        }
        self.data.retain(|_, page| page.accessed > cutoff);
    }
}
