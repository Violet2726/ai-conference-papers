use crate::catalog::{Block, Catalog};
use crate::error::{Failure, Result, damaged, require};
use crate::query::{Atom, Expression, Lexicon};
use serde_json::{json, value::RawValue};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet, HashMap};
use std::hash::Hash;
use std::sync::Arc;

/// Byte and entry limits bound both dense scores and long tails of rare words.
pub struct Cache<K, V> {
    entries: HashMap<K, (u64, usize, V)>,
    bytes: usize,
    budget: usize,
    tick: u64,
}

impl<K: Eq + Hash + Clone, V: Clone> Cache<K, V> {
    pub fn new(budget: usize) -> Self {
        Self {
            entries: HashMap::new(),
            bytes: 0,
            budget,
            tick: 0,
        }
    }
    pub fn get(&mut self, key: &K) -> Option<V> {
        let hit = self.entries.get_mut(key)?;
        self.tick += 1;
        hit.0 = self.tick;
        Some(hit.2.clone())
    }
    pub fn insert(&mut self, key: K, value: V, bytes: usize) {
        if bytes > self.budget {
            return;
        }
        if let Some((_, size, _)) = self.entries.remove(&key) {
            self.bytes -= size;
        }
        while self.bytes + bytes > self.budget || self.entries.len() >= 256 {
            let Some((victim, _)) = self.entries.iter().min_by_key(|(_, e)| e.0) else {
                break;
            };
            self.bytes -= self.entries.remove(&victim.clone()).unwrap().1;
        }
        self.bytes += bytes;
        self.tick += 1;
        self.entries.insert(key, (self.tick, bytes, value));
    }
}

/// Expand only the lists needed for this expression. JSON values for other
/// keys, including adjacent hot terms, are passed over without allocating them.
fn entries<'a>(data: &'a [u8], block: &Block) -> Result<BTreeMap<String, &'a RawValue>> {
    let obj: BTreeMap<String, &RawValue> =
        serde_json::from_slice(data).map_err(|_| damaged(&block.role))?;
    if obj.len() != block.records {
        return Err(damaged(&block.role));
    }
    Ok(obj)
}

impl Catalog {
    pub fn lookup(&mut self, keys: &[String]) -> Result<Vec<Vec<u32>>> {
        if keys.is_empty() {
            return Ok(vec![]);
        }
        self.request(&["identifiers"])?;
        let mut wanted = BTreeMap::<u8, Vec<usize>>::new();
        for (i, k) in keys.iter().enumerate() {
            let bucket = Sha256::digest(k.as_bytes())[0];
            if self.buckets.contains_key(&bucket) {
                wanted.entry(bucket).or_default().push(i);
            }
        }
        require(
            wanted
                .keys()
                .map(|b| &self.buckets[b])
                .filter(|entry| !self.has(entry))
                .cloned()
                .collect(),
        )?;
        let mut result = vec![Vec::new(); keys.len()];
        for (b, indices) in wanted {
            let entry = self.buckets[&b].clone();
            let data = self.decoded(&entry)?;
            let table = entries(&data, &entry)?;
            for i in indices {
                let Some(raw) = table.get(&keys[i]) else {
                    continue;
                };
                let value = raw.get();
                let ids: Vec<u32> = if value.starts_with('[') {
                    serde_json::from_str(value).map_err(|_| damaged("identifiers"))?
                } else {
                    vec![serde_json::from_str(value).map_err(|_| damaged("identifiers"))?]
                };
                if ids.is_empty() || ids.iter().any(|&n| n as usize >= self.size) {
                    return Err(damaged("identifiers"));
                }
                result[i] = ids;
            }
        }
        Ok(result)
    }
}

pub type Lists = Cache<String, Arc<[u64]>>;
pub type Prefixes = BTreeMap<String, Vec<String>>;

#[derive(Default)]
pub struct Positions {
    pub lists: BTreeMap<String, Arc<[u64]>>,
    pub prefixes: Prefixes,
}

#[derive(PartialEq, Eq, PartialOrd, Ord)]
struct Wanted {
    key: String,
    prefix: bool,
}

fn requested(expr: &Expression, lex: &Lexicon, unique: bool) -> BTreeSet<Wanted> {
    let mut keys = BTreeSet::new();
    let mut add = |w: &str, prefix| {
        keys.insert(Wanted {
            key: w.to_owned(),
            prefix,
        });
    };
    let positive = expr.groups.iter().flatten().filter(|_| !unique);
    for atom in positive
        .chain(&expr.excluded)
        .chain(expr.support.values().flatten())
    {
        for w in &atom.terms {
            add(w, atom.prefix);
        }
        for w in &atom.alias {
            add(w, false);
        }
        if !atom.inflection.is_empty() {
            add(&atom.inflection, false);
        }
    }
    for w in &expr.author {
        for name in lex.spellings(w) {
            add(name, false);
        }
    }
    keys
}

#[cfg(any(test, feature = "python"))]
pub mod audit;

// The query reader and the complete release audit must reject the same
// malformed deltas, including a repeated position at a block boundary.
fn absolutize(deltas: &mut [u64], mut previous: Option<u64>, limit: u64) -> Result<()> {
    if deltas.is_empty() {
        return Err(damaged("postings"));
    }
    // A physical continuation restarts its delta base, not its order.
    let mut p = 0_u64;
    for delta in deltas {
        p = p.checked_add(*delta).ok_or_else(|| damaged("postings"))?;
        if p >= limit || previous.is_some_and(|prev| prev >= p) {
            return Err(damaged("postings"));
        }
        *delta = p;
        previous = Some(p);
    }
    Ok(())
}

fn extend(dest: &mut Vec<u64>, raw: &RawValue, limit: u64) -> Result<()> {
    let mut deltas: Vec<u64> = serde_json::from_str(raw.get()).map_err(|_| damaged("postings"))?;
    absolutize(&mut deltas, dest.last().copied(), limit)?;
    if dest.is_empty() {
        *dest = deltas;
    } else {
        dest.append(&mut deltas);
    }
    Ok(())
}

impl Positions {
    pub fn load(
        catalog: &mut Catalog,
        cache: &mut Lists,
        expr: &Expression,
        unique: bool,
    ) -> Result<Self> {
        let mut current = Self::default();
        let empty = Lexicon::default();
        let wanted = requested(expr, catalog.lexicon.as_ref().unwrap_or(&empty), unique);
        if wanted.is_empty() {
            return Ok(current);
        }
        catalog.request(&["postings"])?;
        let shards = &catalog.directories["postings"];
        let mut blocks = BTreeSet::new();
        let mut pending = BTreeMap::<String, Vec<u64>>::new();
        let mut prefixes = BTreeMap::<String, BTreeSet<String>>::new();
        for Wanted { key, prefix } in wanted {
            if !prefix && let Some(hit) = cache.get(&key) {
                current.lists.insert(key, hit);
                continue;
            }
            let start = shards.partition_point(|b| b.last.as_ref().unwrap() < &key);
            for (i, b) in shards.iter().enumerate().skip(start) {
                let first = b.first.as_ref().unwrap();
                if first > &key && !(prefix && first.starts_with(&key)) {
                    break;
                }
                blocks.insert(i);
            }
            if prefix {
                prefixes.insert(key, BTreeSet::new());
            } else {
                pending.insert(key, vec![]);
            }
        }
        require(
            blocks
                .iter()
                .map(|&i| &shards[i])
                .filter(|entry| !catalog.has(entry))
                .cloned()
                .collect(),
        )?;
        for i in blocks {
            let entry = catalog.directories["postings"][i].clone();
            let data = catalog.decoded(&entry)?;
            let table = entries(&data, &entry)?;
            if table.keys().next() != entry.first.as_ref()
                || table.keys().last() != entry.last.as_ref()
            {
                return Err(damaged("postings"));
            }
            for (prefix, words) in &mut prefixes {
                for (w, _) in table
                    .range(prefix.clone()..)
                    .take_while(|(w, _)| w.starts_with(prefix.as_str()))
                {
                    words.insert(w.clone());
                    if words.len() > 32 {
                        return Err(Failure::Error {
                            code: "INVALID_QUERY",
                            details: json!({"reason":"too_many_prefix_terms","limit":32}),
                        });
                    }
                    if !current.lists.contains_key(w) {
                        pending.entry(w.clone()).or_default();
                    }
                }
            }
            for (word, positions) in &mut pending {
                if let Some(deltas) = table.get(word) {
                    extend(positions, deltas, (catalog.size as u64) << 16)?;
                }
            }
        }
        for (word, positions) in pending {
            let values: Arc<[u64]> = positions.into();
            cache.insert(word.clone(), values.clone(), values.len() * 8);
            current.lists.insert(word, values);
        }
        current.prefixes = prefixes
            .into_iter()
            .map(|(k, v)| (k, v.into_iter().collect()))
            .collect();
        Ok(current)
    }

    pub fn list(&self, w: &str) -> &[u64] {
        self.lists.get(w).map_or(&[], AsRef::as_ref)
    }

    /// Align rarer anchors first. Binary search is cheaper for very sparse
    /// probes. A forward merge avoids repeated searches in similarly dense lists.
    fn starts(&self, terms: &[String], mut visit: impl FnMut(u64)) {
        if terms.len() == 1 {
            self.list(&terms[0]).iter().copied().for_each(visit);
            return;
        }
        let mut lists: Vec<_> = terms
            .iter()
            .enumerate()
            .map(|(i, t)| (i, self.list(t)))
            .collect();
        lists.sort_unstable_by_key(|(_, v)| v.len());
        let Some(&(anchor, first)) = lists.first() else {
            return;
        };
        let mut aligned = first.to_vec();
        for &(offset, other) in &lists[1..] {
            if aligned.is_empty() {
                return;
            }
            let sparse = aligned.len() * 10 < other.len();
            let mut cursor = 0;
            aligned.retain(|&p| {
                let Some(target) = p.checked_add_signed(offset as i64 - anchor as i64) else {
                    return false;
                };
                if sparse {
                    return other.binary_search(&target).is_ok();
                }
                while cursor < other.len() && other[cursor] < target {
                    cursor += 1;
                }
                other.get(cursor) == Some(&target)
            });
        }
        for p in aligned {
            if let Some(start) = p.checked_sub(anchor as u64) {
                visit(start);
            }
        }
    }

    pub fn phrase(&self, terms: &[String], fields: u8, mut visit: impl FnMut(usize, u32, u32, u8)) {
        let width = terms.len();
        let mut last = None;
        let (mut title, mut summary, mut flags) = (0, 0, 0);
        self.starts(terms, |p| {
            let local = (p & 65535) as usize;
            let field = local >> 14;
            if fields & (1 << field) == 0
                || (local & 16383) + width > 16384
                || (field == 3 && local % 32 + width > 32)
            {
                return;
            }
            let n = (p >> 16) as usize;
            if last != Some(n) {
                if let Some(prev) = last {
                    visit(prev, title, summary, flags);
                }
                last = Some(n);
                title = 0;
                summary = 0;
                flags = 0;
            }
            match field {
                0 => title += 1,
                1 => summary += 1,
                _ => flags |= 1 << field,
            }
        });
        if let Some(prev) = last {
            visit(prev, title, summary, flags);
        }
    }
}

pub fn variants<'a>(atom: &'a Atom, prefixes: &'a Prefixes) -> Vec<(&'a [String], bool)> {
    if atom.prefix {
        return prefixes
            .get(&atom.terms[0])
            .into_iter()
            .flatten()
            .map(|w| (std::slice::from_ref(w), true))
            .collect();
    }
    let mut list = vec![(atom.terms.as_slice(), true)];
    if !atom.inflection.is_empty() {
        list.push((std::slice::from_ref(&atom.inflection), false));
    }
    if !atom.alias.is_empty() {
        list.push((&atom.alias, false));
    }
    list
}
#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn phrase_counts_equal_an_independent_field_scanner() {
        let mut state = 7919_u64;
        let mut draw = |n: usize| {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1);
            ((state >> 32) as usize) % n
        };
        let mut fields = Vec::new();
        let mut index = BTreeMap::<String, Vec<u64>>::new();
        let mut positions = Positions::default();
        for n in 0..75 {
            for (field, offset) in [(0, 0), (1, 0), (2, 0), (3, 0), (3, 32)] {
                let mut words = vec![];
                for slot in 0..32 {
                    let word = match draw(100) {
                        0..60 => "a",
                        60..82 => "b",
                        82..99 => "c",
                        _ => "d",
                    };
                    words.push(word.to_string());
                    index
                        .entry(word.to_string())
                        .or_default()
                        .push((n * 65536 + field * 16384 + offset + slot) as u64);
                }
                fields.push((n, field, words));
            }
        }
        positions.lists = index.into_iter().map(|(k, v)| (k, v.into())).collect();
        for _ in 0..150 {
            let terms: Vec<_> = (0..=draw(6))
                .map(|_| ["a", "b", "c", "d", "absent"][draw(5)].to_string())
                .collect();
            let requested = [1u8, 2, 3, 4, 7, 8, 15][draw(7)];
            let mut expected = BTreeMap::<usize, (u32, u32, u8)>::new();
            for (id, field, words) in &fields {
                if requested & (1 << field) == 0 {
                    continue;
                }
                for window in words.windows(terms.len()) {
                    if window == terms {
                        let entry = expected.entry(*id).or_default();
                        match field {
                            0 => entry.0 += 1,
                            1 => entry.1 += 1,
                            _ => entry.2 |= 1 << field,
                        }
                    }
                }
            }
            let mut actual = vec![];
            positions.phrase(&terms, requested, |n, t, a, flags| {
                actual.push((n, (t, a, flags)))
            });
            assert_eq!(
                actual,
                expected.into_iter().collect::<Vec<_>>(),
                "{terms:?}, fields={requested}"
            );
        }
    }

    #[test]
    fn adjacent_slots_must_belong_to_the_same_field_or_author() {
        let mut p = Positions::default();
        p.lists
            .insert("a".into(), Arc::from([16383, 32767, 49151, 49183, 65535]));
        p.lists
            .insert("b".into(), Arc::from([16384, 32768, 49152, 49184, 65536]));
        p.phrase(&["a".into(), "b".into()], 15, |n, _, _, _| {
            panic!("cross-boundary match {n}")
        });
    }

    #[test]
    fn lru_updates_sizes_and_ignores_oversized_entries() {
        let mut cache = Cache::new(9);
        cache.insert("one", 1, 4);
        cache.insert("two", 2, 4);
        assert_eq!(cache.get(&"one"), Some(1));
        cache.insert("three", 3, 5);
        assert!(cache.get(&"two").is_none());
        assert_eq!(cache.bytes, 9);
        cache.insert("three", 4, 1);
        cache.insert("large", 5, 10);
        assert_eq!(cache.bytes, 5);
        assert!(cache.get(&"large").is_none());
        assert_eq!(cache.get(&"three"), Some(4));
        for i in 0..300 {
            cache.insert("one", i, 4);
        }
        assert_eq!(cache.bytes, 5);
        let mut tiny = Cache::new(4096);
        for i in 0..4096 {
            tiny.insert(i, i, 1);
        }
        assert_eq!((tiny.bytes, tiny.entries.len()), (256, 256));
    }
}
