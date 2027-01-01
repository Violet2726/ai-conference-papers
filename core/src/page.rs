//! A private view can restrict an order without changing public scores,
//! disjunctive facets or the scope of a reproducible review.
use crate::catalog::Catalog;
use crate::error::{Result, damaged, fail};
use crate::identity::review_ids;
use crate::rank::Ranked;
use serde::{Deserialize, Serialize};
use std::borrow::Cow;
use std::collections::{BTreeSet, HashSet};

/// Verify an ordered public selection against the query in this session.
/// Keep full result orders inside the core, including for an all-results
/// review. Hosts only need ordinals to read explicitly selected records.
#[derive(Default, Serialize)]
pub struct Review {
    count: usize,
    pub(crate) matched: Vec<String>,
    pub(crate) ordinals: Vec<u32>,
    duplicate: Vec<String>,
    missing: Vec<String>,
    outside: Vec<String>,
    sources: BTreeSet<String>,
    inactive: Vec<u32>,
    warnings: Vec<&'static str>,
}

impl Catalog {
    pub fn review(&mut self, ranked: &Ranked, ids: Option<Vec<String>>) -> Result<Review> {
        let mut report = Review {
            count: ranked.order.len(),
            warnings: ranked.warnings.clone(),
            ..Review::default()
        };
        let ordinals = if let Some(ids) = ids {
            let ids = review_ids(ids)?;
            let mut keys = Vec::with_capacity(ids.len());
            let mut selected = Vec::with_capacity(ids.len());
            let mut seen = HashSet::new();
            for name in ids {
                if !seen.insert(name.clone()) {
                    report.duplicate.push(name);
                    continue;
                }
                keys.push(format!("id:{name}"));
                selected.push(name);
            }
            let routes = self.lookup(&keys)?;
            let mut allowed = vec![false; self.size];
            for &n in &ranked.order {
                allowed[n as usize] = true;
            }
            for (name, row) in selected.into_iter().zip(routes) {
                match row.as_slice() {
                    [] => report.missing.push(name),
                    &[n] if !allowed[n as usize] => report.outside.push(name),
                    &[n] => {
                        report.matched.push(name);
                        report.ordinals.push(n);
                    }
                    // Unlike a title, a catalog ID has exactly one owner.
                    _ => return Err(damaged("identifiers")),
                }
            }
            &report.ordinals
        } else {
            &ranked.order
        };
        let facets = self.facets.as_ref().unwrap();
        let mut editions = BTreeSet::new();
        for &id in ordinals {
            let n = id as usize;
            if facets.inactive(n) {
                report.inactive.push(id);
            }
            editions.insert(facets.columns.edition[n]);
        }
        report.sources = editions
            .into_iter()
            .map(|e| self.editions[e as usize].key.clone())
            .collect();
        Ok(report)
    }
}

#[derive(Default, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Window {
    only: Option<Vec<u32>>,
    omit: Vec<u32>,
    ordinal: Option<u32>,
    position: Option<usize>,
    clamp: bool,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
pub struct Slice<'a> {
    pub order: &'a [u32],
    pub offset: usize,
    total: usize,
    public_total: usize,
    position: Option<usize>,
    multiple_years: bool,
    #[serde(skip_serializing_if = "Option::is_none")]
    keys: Option<Vec<(i64, i32, u32)>>,
}

impl Window {
    pub fn filter<'a>(&self, order: &'a [u32], count: usize) -> Result<Cow<'a, [u32]>> {
        if self.only.is_none() && self.omit.is_empty() {
            return Ok(Cow::Borrowed(order));
        }
        let mut admitted = vec![self.only.is_none(); count];
        for (list, allow) in [
            (self.only.as_deref().unwrap_or_default(), true),
            (self.omit.as_slice(), false),
        ] {
            for &n in list {
                *admitted
                    .get_mut(n as usize)
                    .ok_or_else(|| fail("INVALID_ARGUMENT"))? = allow;
            }
        }
        Ok(Cow::Owned(
            order
                .iter()
                .copied()
                .filter(|&id| admitted[id as usize])
                .collect(),
        ))
    }

    fn bounds(
        &self,
        order: &[u32],
        offset: usize,
        limit: Option<usize>,
    ) -> Result<(usize, usize, Option<usize>)> {
        if self.position.is_some_and(|i| i >= order.len())
            || self.ordinal.is_some() && self.position.is_some()
        {
            return Err(fail("INVALID_ARGUMENT"));
        }
        let at = self.position.or_else(|| {
            self.ordinal
                .and_then(|id| order.iter().position(|&n| id == n))
        });
        let start = match (at, limit.filter(|&n| n > 0)) {
            (Some(i), Some(k)) => i / k * k,
            (None, Some(k)) if self.clamp => offset.min(order.len().saturating_sub(1) / k * k),
            _ => offset.min(order.len()),
        };
        let end = limit.map_or(order.len(), |n| start.saturating_add(n).min(order.len()));
        Ok((start, end, at))
    }

    pub fn page<'a>(
        &self,
        ranked: &Ranked,
        catalog: &Catalog,
        order: &'a [u32],
        offset: usize,
        limit: Option<usize>,
        keys: bool,
    ) -> Result<Slice<'a>> {
        let (start, end, position) = self.bounds(order, offset, limit)?;
        let multiple_years = if order.len() == ranked.order.len() {
            ranked.multiple_years
        } else {
            let editions = &catalog.facets.as_ref().unwrap().columns.edition;
            let year = |n: u32| catalog.editions[editions[n as usize] as usize].year;
            order
                .first()
                .is_some_and(|&first| order.iter().any(|&n| year(n) != year(first)))
        };
        if keys && end - start > 5000 {
            return Err(fail("INVALID_ARGUMENT"));
        }
        let keys = keys.then(|| {
            order[start.saturating_sub(1)..end]
                .iter()
                .map(|&n| ranked.key(catalog, n))
                .collect()
        });
        Ok(Slice {
            order: &order[start..end],
            offset: start,
            total: order.len(),
            public_total: ranked.order.len(),
            position,
            multiple_years,
            keys,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn selection_preserves_rank_and_anchor_zero() {
        let w = Window {
            only: Some(vec![1, 3, 4, 4, 0]),
            omit: vec![4],
            ordinal: Some(3),
            clamp: true,
            ..Default::default()
        };
        let ranked = [4, 2, 3, 0, 1];
        let filtered = w.filter(&ranked, 5).unwrap();
        assert_eq!(&filtered[..], [3, 0, 1]);
        assert_eq!(w.bounds(&filtered, 100, Some(2)).unwrap(), (0, 2, Some(0)));
        let missing = Window {
            ordinal: Some(4),
            ..w
        };
        assert_eq!(
            missing.bounds(&filtered, 100, Some(2)).unwrap(),
            (2, 3, None)
        );
        let none = Window {
            only: Some(vec![]),
            ..Default::default()
        };
        assert!(none.filter(&ranked, 5).unwrap().is_empty());
        assert!(
            Window {
                position: Some(3),
                ..Default::default()
            }
            .bounds(&filtered, 0, Some(2))
            .is_err()
        );
    }
}
