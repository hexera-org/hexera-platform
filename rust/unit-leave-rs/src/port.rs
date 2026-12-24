//! The Rust port of `leaves_unit_to_us` from `src/meshpipeline/agents/intake/unit_clarification.py` (the rest of that
//! module is unit-clarification-rs): whether a reply to the unit question leaves the unit to us. `mentions_unit` is
//! unit-clarification-rs's, `defers_to_default` turn-rs's, `str.lower` display-names-rs's; `_UNIT_UNKNOWN` runs as
//! CPython 3.12's `re` runs it (py-re).

#![forbid(unsafe_code)]

use std::sync::OnceLock;

use fancy_regex::Regex;
use serde_json::Value;

/// `_UNIT_UNKNOWN`: "I don't know the unit" in the words people use for it.
const UNIT_UNKNOWN: &str = concat!(
    r"\b(?:not\s+sure|unsure|no\s+clue|not\s+known|unknown|(?:best|your|a)\s+guess|",
    r"guess\s+(?:it|from|the|one)|can'?t\s+(?:say|tell)|cannot\s+(?:say|tell))\b"
);

fn unit_unknown() -> &'static Regex {
    static R: OnceLock<Regex> = OnceLock::new();
    // no step limit: Python's `re` has none
    R.get_or_init(|| {
        fancy_regex::RegexBuilder::new(&py_re::re_pattern(UNIT_UNKNOWN, false))
            .backtrack_limit(usize::MAX)
            .build()
            .unwrap_or_else(|e| unreachable!("{e}"))
    })
}

/// Port of `leaves_unit_to_us` (`src/meshpipeline/agents/intake/unit_clarification.py:114`).
pub fn leaves_unit_to_us(message: String) -> Result<bool, String> {
    if message.contains('?') || unit_clarification_rs::port::mentions_unit(message.clone())? {
        return Ok(false);
    }
    if turn_rs::port::defers_to_default(Value::String(message.clone()))? {
        return Ok(true);
    }
    let low = display_names_rs::port::lower(&message);
    unit_unknown().is_match(&low).map_err(|e| e.to_string())
}
