//! A byte-range publication contains each SDK object exactly once. A pack
//! concatenates the original independent gzip streams, without a new index,
//! archive header, padding or recompression. Offsets are derived only from
//! the authenticated directory. Local SDK users still read canonical files.
use crate::catalog::Block;
use crate::error::{Result, damaged};
use serde::Serialize;

pub const PACK_VERSION: u32 = 1;
const MAX_BYTES: usize = 1 << 20;
const MAX_PARTS: usize = 128;

#[derive(Debug, Clone, Serialize)]
pub struct Pack {
    pub path: String,
    pub offset: usize,
    pub bytes: usize,
}

pub fn locate(blocks: &mut [Block], role: &str) -> Result<()> {
    let dir = match role {
        "cards" => "search/cards",
        "details" => "search/details",
        "postings" => "search/terms",
        "identifiers" => "lookup/keys",
        _ => return Err(damaged(role)),
    };
    let mut start = 0;
    while start < blocks.len() {
        let mut end = start;
        let mut bytes = 0;
        for b in blocks[start..].iter().take(MAX_PARTS) {
            if b.bytes == 0 || b.bytes > MAX_BYTES {
                return Err(damaged(role));
            }
            if bytes + b.bytes > MAX_BYTES {
                break;
            }
            bytes += b.bytes;
            end += 1;
        }
        let path = format!("{dir}/p{PACK_VERSION}-{start}.bin");
        let mut offset = 0;
        for b in &mut blocks[start..end] {
            b.pack = Some(Pack {
                path: path.clone(),
                offset,
                bytes,
            });
            offset += b.bytes;
        }
        start = end;
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    fn block(bytes: usize) -> Block {
        serde_json::from_value(serde_json::json!({
            "bytes": bytes, "records":1, "sha256":"", "max_decoded_bytes":1,
            "path":"", "role":"cards", "pack":{"path":"bad","offset":200,"bytes":1}
        }))
        .unwrap()
    }
    #[test]
    fn directory_is_the_only_authority_for_transport() {
        let mut list: Vec<_> = [MAX_BYTES - 3, 3, 1, 7].into_iter().map(block).collect();
        assert!(list[0].pack.is_none());
        locate(&mut list, "cards").unwrap();
        let loc = |i: usize| list[i].pack.as_ref().unwrap();
        assert_eq!(loc(0).bytes, MAX_BYTES);
        assert_eq!(loc(0).path, loc(1).path);
        assert_eq!(loc(1).offset, MAX_BYTES - 3);
        assert_eq!(loc(2).path, "search/cards/p1-2.bin");
        assert_eq!(loc(3).offset, 1);
        assert_eq!(loc(3).bytes, 8);
        let mut tiny = vec![block(1); 129];
        locate(&mut tiny, "postings").unwrap();
        assert_eq!(tiny[128].pack.as_ref().unwrap().offset, 0);
        assert!(locate(&mut [block(0)], "postings").is_err());
        assert!(locate(&mut [block(MAX_BYTES + 1)], "postings").is_err());
    }
}
