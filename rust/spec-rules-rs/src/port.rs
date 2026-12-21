//! The Rust port of `src/meshpipeline/agents/intake/spec_rules.py`.
//!
//! Replace each `unimplemented!` with the port of the source function. Return `Err` where
//! the source throws or raises: the caller gets an error there too. After changing a
//! signature, run `rust-anything refresh` to regenerate the bindings. `rust-anything diff` checks
//! behavior against what the source recorded.

#![forbid(unsafe_code)]

/// Port of `asks_of` (`src/meshpipeline/agents/intake/spec_rules.py:30`).
pub fn asks_of(text: String) -> Result<Vec<String>, String> {
    let _ = &text;
    unimplemented!("port `asks_of` from src/meshpipeline/agents/intake/spec_rules.py")
}

/// Port of `up_axis` (`src/meshpipeline/agents/intake/spec_rules.py:166`).
///
/// `words` defaults to `""` in the source.
pub fn up_axis(facts: serde_json::Value, words: String) -> Result<String, String> {
    let _ = (&facts, &words);
    unimplemented!("port `up_axis` from src/meshpipeline/agents/intake/spec_rules.py")
}

/// Port of `rules_read` (`src/meshpipeline/agents/intake/spec_rules.py:398`).
pub fn rules_read(
    words: Vec<serde_json::Value>,
    facts: serde_json::Value,
) -> Result<serde_json::Value, String> {
    let _ = (&words, &facts);
    unimplemented!("port `rules_read` from src/meshpipeline/agents/intake/spec_rules.py")
}
