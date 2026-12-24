//! The ports as the app calls them, with its values as they are (no bindings' carry: the caller holds it).

use notes_rules_rs::port::rules::R;
use serde_json::Value;

/// `MS.understood(text, reading)`: the settings page's lines.
pub fn understood(text: &str, reading: &Value) -> R<Vec<String>> {
    super::understood_of(text, reading)
}
