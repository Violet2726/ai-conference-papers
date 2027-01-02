//! Shared local index reader. Platform code owns I/O, credentials, lifetimes
//! and presentation. The same pure computation runs in WASM and native builds.

macro_rules! rx {
    ($pattern:literal) => {{
        static REGEX: std::sync::OnceLock<regex_lite::Regex> = std::sync::OnceLock::new();
        REGEX.get_or_init(|| regex_lite::Regex::new($pattern).expect("constant pattern"))
    }};
}

fn hash(raw: &[u8]) -> String {
    use sha2::{Digest, Sha256};
    use std::fmt::Write;
    let mut out = String::with_capacity(64);
    for byte in Sha256::digest(raw) {
        write!(&mut out, "{byte:02x}").unwrap();
    }
    out
}

mod catalog;
mod citation;
mod equation;
mod error;
mod identity;
mod math;
mod page;
mod positions;
mod publication;
mod query;
mod rank;
mod reading;
mod records;
mod score;
mod scripted;
mod sync;
mod text;

mod api;
mod evidence;
#[cfg(not(feature = "python"))]
mod ffi;
#[cfg(feature = "python")]
mod python;

pub use api::Session;
