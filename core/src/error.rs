use crate::catalog::Block;
use serde::Serialize;
use serde_json::{Value, json};

/// Data requests are resumable. An error never carries the query, a private
/// library value or any bytes read from a source file.
#[derive(Debug, Serialize)]
#[serde(untagged)]
pub enum Failure {
    Need { need: Vec<Block> },
    Error { code: &'static str, details: Value },
}

pub type Result<T> = std::result::Result<T, Failure>;

pub fn require(need: Vec<Block>) -> Result<()> {
    if need.is_empty() {
        Ok(())
    } else {
        Err(Failure::Need { need })
    }
}

pub fn fail(code: &'static str) -> Failure {
    Failure::Error {
        code,
        details: json!({}),
    }
}

pub fn damaged(role: &str) -> Failure {
    Failure::Error {
        code: "INTEGRITY_FAILED",
        details: json!({ "role":role }),
    }
}

pub fn invalid(reason: &'static str) -> Failure {
    Failure::Error {
        code: "INVALID_QUERY",
        details: json!({"reason":reason}),
    }
}

pub fn field(reason: &'static str, name: &str) -> Failure {
    Failure::Error {
        code: "INVALID_QUERY",
        details: json!({"reason":reason,"field":name}),
    }
}

pub fn at(reason: &'static str, position: usize) -> Failure {
    Failure::Error {
        code: "INVALID_QUERY",
        details: json!({"reason":reason,"position":position}),
    }
}

pub fn limited(limit: usize) -> Failure {
    Failure::Error {
        code: "INVALID_QUERY",
        details: json!({"reason":"too_many_atoms","limit":limit}),
    }
}
