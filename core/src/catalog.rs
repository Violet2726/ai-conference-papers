use crate::error::{Failure, Result, damaged, fail, require};
use crate::query::Lexicon;
use flate2::bufread::GzDecoder;
use serde::{Deserialize, Serialize, de::DeserializeOwned};
use sha2::{Digest, Sha256};
use std::collections::{BTreeMap, BTreeSet};
use std::io::Read;

pub const CONTRACT: u32 = 5;
pub const PAGE: usize = 32;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Block {
    pub path: String,
    pub role: String,
    pub bytes: usize,
    pub max_decoded_bytes: usize,
    pub records: usize,
    pub sha256: String,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub first: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub last: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub bucket: Option<u8>,
    #[serde(skip_deserializing, skip_serializing_if = "Option::is_none")]
    pub pack: Option<crate::publication::Pack>,
}

impl Block {
    fn check(&self) -> Result<()> {
        if self.path.len() > 215
            || !rx!(r"^(?:[a-z0-9][a-z0-9_-]*/)*[a-z0-9][a-z0-9_-]*\.json\.gz\z")
                .is_match(&self.path)
            || !rx!(r"^[0-9a-f]{64}\z").is_match(&self.sha256)
            || [self.bytes, self.max_decoded_bytes, self.records]
                .into_iter()
                .any(|n| !(1..=64 << 20).contains(&n))
        {
            return Err(damaged(&self.role));
        }
        Ok(())
    }

    pub fn expand(&self, raw: &[u8]) -> Result<Vec<u8>> {
        let mut src = GzDecoder::new(raw);
        let mut output = Vec::with_capacity(self.max_decoded_bytes);
        (&mut src)
            .take((self.max_decoded_bytes + 1) as u64)
            .read_to_end(&mut output)
            .map_err(|_| damaged(&self.role))?;
        if output.len() != self.max_decoded_bytes || !src.into_inner().is_empty() {
            return Err(damaged(&self.role));
        }
        Ok(output)
    }
}

#[derive(Deserialize)]
pub struct Edition {
    pub key: String,
    pub year: u16,
    pub records: usize,
    pub coverage: Coverage,
}

impl Edition {
    pub fn venue(&self) -> &str {
        self.key.split_once('/').unwrap().0
    }
}

#[derive(Deserialize)]
pub struct Coverage {
    #[serde(rename = "abstract")]
    pub abstracts: usize,
}

#[derive(Deserialize)]
struct Manifest {
    contract: u32,
    page_size: usize,
    records: usize,
    synthetic: bool,
    editions: Vec<Edition>,
    files: Vec<Block>,
    release: String,
}

#[derive(Deserialize)]
pub struct Columns {
    pub edition: Vec<u16>,
    pub status: Vec<u16>,
    pub track: Vec<u16>,
    pub topic: Vec<u16>,
    pub presentation: Vec<u16>,
    pub title_words: Vec<u16>,
    pub abstract_words: Vec<u16>,
}
#[derive(Deserialize)]
pub struct Labels {
    pub edition: Vec<String>,
    pub status: Vec<String>,
    pub track: Vec<Option<String>>,
    pub topic: Vec<Option<String>>,
    pub presentation: Vec<Option<String>>,
}

#[derive(Deserialize)]
pub struct Facets {
    pub columns: Columns,
    pub values: Labels,
    #[serde(skip)]
    pub title_norm: Vec<f64>,
    #[serde(skip)]
    pub abstract_norm: Vec<f64>,
}

impl Facets {
    fn new(data: &[u8], catalog: &Catalog) -> Result<Self> {
        let mut f: Self = parse(data, "facets")?;
        let (v, c) = (&f.values, &f.columns);
        if v.edition.iter().ne(catalog.editions.iter().map(|e| &e.key)) {
            return Err(damaged("facets"));
        }
        for (col, limit) in [
            (&c.edition, v.edition.len()),
            (&c.status, v.status.len()),
            (&c.track, v.track.len()),
            (&c.topic, v.topic.len()),
            (&c.presentation, v.presentation.len()),
            (&c.title_words, 16385),
            (&c.abstract_words, 16385),
        ] {
            if col.len() != catalog.size || col.iter().any(|&code| code as usize >= limit) {
                return Err(damaged("facets"));
            }
        }
        let mut count = vec![(0, 0); v.edition.len()];
        for (&code, &words) in c.edition.iter().zip(&c.abstract_words) {
            let pair = &mut count[code as usize];
            pair.0 += 1;
            pair.1 += usize::from(words > 0);
        }
        if count
            .iter()
            .zip(&catalog.editions)
            .any(|(&(n, a), e)| n != e.records || a != e.coverage.abstracts)
        {
            return Err(damaged("facets"));
        }
        fn norms(sizes: &[u16], weight: f64, b: f64) -> Vec<f64> {
            let sum: u64 = sizes.iter().map(|&w| w as u64).sum();
            let mean = if sum == 0 {
                1.0
            } else {
                sum as f64 / sizes.len() as f64
            };
            (0..=*sizes.iter().max().unwrap_or(&0))
                .map(|n| weight / (1.0 - b + b * f64::from(n) / mean))
                .collect()
        }
        f.title_norm = norms(&c.title_words, 4.0, 0.3);
        f.abstract_norm = norms(&c.abstract_words, 1.0, 0.7);
        Ok(f)
    }

    pub fn inactive(&self, n: usize) -> bool {
        matches!(
            self.values.status[self.columns.status[n] as usize].as_str(),
            "withdrawn" | "retracted"
        )
    }
}

pub fn parse<T: DeserializeOwned>(bytes: &[u8], role: &str) -> Result<T> {
    serde_json::from_slice(bytes).map_err(|_| damaged(role))
}

fn hash(raw: &[u8]) -> String {
    use std::fmt::Write;
    let mut out = String::with_capacity(64);
    for byte in Sha256::digest(raw) {
        write!(&mut out, "{byte:02x}").unwrap();
    }
    out
}

const ROOTS: [&str; 7] = [
    "lexicon",
    "facets",
    "titles",
    "identifiers",
    "postings",
    "cards",
    "details",
];

/// Only immutable data lives here. The host chooses where and how to read each
/// requested object. A manifest pins the entire chain of hashes through its
/// directory blocks. There is no ambient filesystem or network access.
pub struct Catalog {
    pub size: usize,
    pub editions: Vec<Edition>,
    pub roots: BTreeMap<String, Block>,
    pub facets: Option<Facets>,
    pub lexicon: Option<Lexicon>,
    pub titles: Vec<u32>,
    pub directories: BTreeMap<String, Vec<Block>>,
    pub buckets: BTreeMap<u8, Block>,
    // Compressed data is retained during a request and released in LRU order.
    blobs: BTreeMap<String, (u64, Vec<u8>)>,
    paths: BTreeMap<String, Block>,
    stamp: u64,
    bytes: usize,
}

impl Catalog {
    pub fn open(data: &[u8], snapshot: &str, allow_synthetic: bool) -> Result<Self> {
        if data.len() > 2 << 20 || hash(data) != snapshot {
            return Err(damaged("manifest"));
        }
        let withdrawn: serde_json::Value =
            serde_json::from_str(include_str!("../../confpapers/withdrawn.json"))
                .expect("withdrawal registry");
        if withdrawn["snapshots"]
            .as_array()
            .is_some_and(|v| v.iter().any(|s| s == snapshot))
        {
            return Err(fail("SNAPSHOT_WITHDRAWN"));
        }
        let m: Manifest = parse(data, "manifest")?;
        if m.contract != CONTRACT || m.page_size != PAGE {
            return Err(fail("CONTRACT_UNSUPPORTED"));
        }
        if !(1..=2_000_000).contains(&m.records)
            || m.synthetic && !allow_synthetic
            || !rx!(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,79}\z").is_match(&m.release)
        {
            return Err(damaged("manifest"));
        }
        let mut names = BTreeSet::new();
        let mut total = 0;
        for e in &m.editions {
            if !names.insert(&e.key)
                || !rx!(r"^[a-z0-9]+/[0-9]{4}\z").is_match(&e.key)
                || !e.key.ends_with(&format!("/{}", e.year))
                || !(1..=m.records).contains(&e.records)
                || e.coverage.abstracts > e.records
                || e.records > m.records - total
            {
                return Err(damaged("manifest"));
            }
            total += e.records;
        }
        if total != m.records {
            return Err(damaged("manifest"));
        }
        let mut paths = BTreeMap::new();
        let mut roots = BTreeMap::new();
        for entry in m.files {
            entry.check()?;
            if paths.insert(entry.path.clone(), entry.clone()).is_some() {
                return Err(damaged("manifest"));
            }
            if ROOTS.contains(&entry.role.as_str())
                && roots.insert(entry.role.clone(), entry).is_some()
            {
                return Err(damaged("manifest"));
            }
        }
        if roots.len() != ROOTS.len() {
            return Err(damaged("manifest"));
        }
        Ok(Self {
            size: m.records,
            editions: m.editions,
            roots,
            facets: None,
            lexicon: None,
            titles: vec![],
            directories: BTreeMap::new(),
            buckets: BTreeMap::new(),
            blobs: BTreeMap::new(),
            paths,
            stamp: 0,
            bytes: 0,
        })
    }

    pub fn request(&self, roles: &[&str]) -> Result<()> {
        let mut missing = Vec::new();
        for &role in roles {
            let loaded = match role {
                "facets" => self.facets.is_some(),
                "lexicon" => self.lexicon.is_some(),
                "titles" => !self.titles.is_empty(),
                _ => self.directories.contains_key(role),
            };
            if !loaded {
                missing.push(self.roots.get(role).ok_or_else(|| damaged(role))?.clone());
            }
        }
        require(missing)
    }

    fn directory(&mut self, root: &Block, raw: &[u8]) -> Result<()> {
        let name = root.role.as_str();
        if self.directories.contains_key(name) {
            return Ok(());
        }
        let mut list: Vec<Block> = parse(raw, name)?;
        if list.len() != root.records
            || matches!(name, "cards" | "details") && list.len() != self.size.div_ceil(PAGE)
        {
            return Err(damaged(name));
        }
        crate::publication::locate(&mut list, name)?;
        let mut previous = "";
        let mut ids = BTreeMap::new();
        let mut paths = BTreeMap::new();
        for (i, entry) in list.iter().enumerate() {
            entry.check()?;
            if entry.role != name
                || self.paths.contains_key(&entry.path)
                || paths.insert(entry.path.clone(), entry.clone()).is_some()
            {
                return Err(damaged(name));
            }
            match name {
                "cards" | "details" => {
                    if entry.records != PAGE.min(self.size - i * PAGE)
                        || entry.path != format!("search/{name}/{i}.json.gz")
                    {
                        return Err(damaged(name));
                    }
                }
                "identifiers" => {
                    let n = entry.bucket.ok_or_else(|| damaged(name))?;
                    if ids.insert(n, entry.clone()).is_some()
                        || entry.path != format!("lookup/keys/{n}.json.gz")
                    {
                        return Err(damaged(name));
                    }
                }
                "postings" => {
                    let first = entry.first.as_deref().ok_or_else(|| damaged(name))?;
                    let last = entry.last.as_deref().ok_or_else(|| damaged(name))?;
                    if first.is_empty()
                        || first < previous
                        || first > last
                        || !entry.path.starts_with("search/terms/")
                    {
                        return Err(damaged(name));
                    }
                    previous = last;
                }
                _ => return Err(damaged(name)),
            }
        }
        self.buckets.extend(ids);
        self.paths.extend(paths);
        self.directories.insert(name.to_owned(), list);
        Ok(())
    }

    pub fn feed(&mut self, path: &str, raw: &[u8]) -> Result<()> {
        let block = self.paths.get(path).ok_or_else(|| damaged("path"))?.clone();
        let name = block.role.as_str();
        if raw.len() != block.bytes || hash(raw) != block.sha256 {
            return Err(damaged(name));
        }
        if self.roots.get(name).is_some_and(|e| e.path == path) {
            let data = block.expand(raw)?;
            match name {
                "facets" => self.facets = Some(Facets::new(&data, self)?),
                "lexicon" => self.lexicon = Some(parse(&data, name)?),
                "titles" => {
                    let ranks: Vec<u32> = parse(&data, name)?;
                    if ranks.len() != self.size {
                        return Err(damaged(name));
                    }
                    self.titles = ranks;
                }
                _ => self.directory(&block, &data)?,
            }
        } else if matches!(name, "postings" | "identifiers" | "cards" | "details") {
            if !self.blobs.contains_key(path) {
                if self.bytes + raw.len() > 128 << 20 {
                    return Err(fail("DATA_INCOMPLETE"));
                }
                self.bytes += raw.len();
                self.stamp += 1;
                self.blobs
                    .insert(path.to_owned(), (self.stamp, raw.to_vec()));
            }
        } else {
            return Err(damaged("path"));
        }
        Ok(())
    }

    pub fn trim(&mut self) {
        while self.bytes > 8 << 20 {
            let Some((key, _)) = self.blobs.iter().min_by_key(|(_, v)| v.0) else {
                break;
            };
            self.bytes -= self.blobs.remove(&key.clone()).unwrap().1.len();
        }
    }

    pub fn has(&self, entry: &Block) -> bool {
        self.blobs.contains_key(&entry.path)
    }

    pub fn decoded(&mut self, entry: &Block) -> Result<Vec<u8>> {
        let Some((stamp, raw)) = self.blobs.get_mut(&entry.path) else {
            return Err(Failure::Need {
                need: vec![entry.clone()],
            });
        };
        self.stamp += 1;
        *stamp = self.stamp;
        entry.expand(raw)
    }
}
