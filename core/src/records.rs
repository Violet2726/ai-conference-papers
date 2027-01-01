//! Project only requested records across the ABI. A search page often
//! touches 30 different 32-paper blocks. Deserializing all 960 papers in the
//! host wastes most of that work, especially when returning abstracts.
use crate::catalog::{Catalog, PAGE};
use crate::error::{Result, damaged, fail, require};
use serde_json::value::RawValue;
use std::collections::{BTreeMap, BTreeSet, HashMap};

/// A published paper ID has one ordinal for the lifetime of an open snapshot.
/// Only learn from verified rows and exact ID lookups. Title, DOI and URL
/// routes may be ambiguous and must always go through the identifier index.
#[derive(Default)]
pub struct PaperIds {
    seen: HashMap<String, (u32, u64)>,
    clock: u64,
}

impl PaperIds {
    pub fn remember(&mut self, id: &str, n: u32) -> Result<()> {
        // Unusually long IDs still work through the index. Keep a complete
        // 5,000-paper selection between verifying it and turning its pages.
        if id.len() > 128 {
            return Ok(());
        }
        self.clock += 1;
        if let Some((previous, used)) = self.seen.get_mut(id) {
            if *previous != n {
                return Err(damaged("identifiers"));
            }
            *used = self.clock;
            return Ok(());
        }
        if self.seen.len() == 8192 {
            self.seen.retain(|_, (_, used)| self.clock - *used <= 5000);
        }
        self.seen.insert(id.to_owned(), (n, self.clock));
        Ok(())
    }

    pub fn lookup(&mut self, catalog: &mut Catalog, keys: Vec<String>) -> Result<Vec<Vec<u32>>> {
        let mut rows = vec![vec![]; keys.len()];
        let mut missing = Vec::new();
        let mut positions = Vec::new();
        for (i, key) in keys.into_iter().enumerate() {
            if let Some((n, used)) = key.strip_prefix("id:").and_then(|id| self.seen.get_mut(id)) {
                self.clock += 1;
                *used = self.clock;
                rows[i].push(*n);
            } else {
                missing.push(key);
                positions.push(i);
            }
        }
        for ((i, key), hits) in positions
            .into_iter()
            .zip(&missing)
            .zip(catalog.lookup(&missing)?)
        {
            if let (Some(id), &[n]) = (key.strip_prefix("id:"), hits.as_slice()) {
                self.remember(id, n)?;
            }
            rows[i] = hits;
        }
        Ok(rows)
    }
}

#[cfg(test)]
#[test]
fn recently_verified_selection_survives_bounded_id_history() {
    let mut ids = PaperIds::default();
    for i in 0..20_000 {
        ids.remember(&format!("conf-2025-{i}"), i).unwrap();
    }
    assert!(ids.seen.len() <= 8192 && !ids.seen.contains_key("conf-2025-0"));
    for i in 15_000..20_000 {
        assert_eq!(ids.seen[&format!("conf-2025-{i}")].0, i);
    }
    assert!(ids.remember("conf-2025-19999", 1).is_err());
    assert_eq!(ids.seen["conf-2025-19999"].0, 19999);
}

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
