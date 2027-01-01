//! Shared local index reader. Platform code owns I/O, credentials, lifetimes
//! and presentation. The same pure computation runs in WASM and native builds.

macro_rules! rx {
    ($pattern:literal) => {{
        static REGEX: std::sync::OnceLock<regex_lite::Regex> = std::sync::OnceLock::new();
        REGEX.get_or_init(|| regex_lite::Regex::new($pattern).expect("constant pattern"))
    }};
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
