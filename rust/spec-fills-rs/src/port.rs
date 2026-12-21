//! The Rust port of `src/meshpipeline/agents/intake/spec_fills.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

/// Port of `asks_only` (`src/meshpipeline/agents/intake/spec_fills.py:26`).
pub fn asks_only(words: Vec<serde_json::Value>) -> Result<Vec<serde_json::Value>, String> {
    let _ = &words;
    unimplemented!("port `asks_only` from src/meshpipeline/agents/intake/spec_fills.py")
}

/// Port of `not_meshable` (`src/meshpipeline/agents/intake/spec_fills.py:67`).
///
/// `limit` defaults to `None` in the source.
pub fn not_meshable(
    size_mm: f64,
    facts: serde_json::Value,
    limit: Option<i64>,
) -> Result<String, String> {
    let _ = (&size_mm, &facts, &limit);
    unimplemented!("port `not_meshable` from src/meshpipeline/agents/intake/spec_fills.py")
}

/// Port of `with_meshable_sizes` (`src/meshpipeline/agents/intake/spec_fills.py:92`).
///
/// `limit` defaults to `None` in the source.
pub fn with_meshable_sizes(
    spec: serde_json::Value,
    facts: serde_json::Value,
    limit: Option<i64>,
) -> Result<serde_json::Value, String> {
    let _ = (&spec, &facts, &limit);
    unimplemented!("port `with_meshable_sizes` from src/meshpipeline/agents/intake/spec_fills.py")
}

/// Port of `with_missed_treatments` (`src/meshpipeline/agents/intake/spec_fills.py:142`).
pub fn with_missed_treatments(
    spec: serde_json::Value,
    words: Vec<serde_json::Value>,
    facts: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let _ = (&spec, &words, &facts);
    unimplemented!(
        "port `with_missed_treatments` from src/meshpipeline/agents/intake/spec_fills.py"
    )
}
