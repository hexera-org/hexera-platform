//! The Rust port of `src/meshpipeline/application/dispatch_notes.py`: the notes a dispatched run carries - those
//! approved with the submission, then the session's since (none for the engineer's card).

#![forbid(unsafe_code)]

use serde_json::Value;
use turn_rs::port::dicts::{get_in, items_of, py_dict, py_type};
use turn_rs::port::equal;

/// `approval.ENGINEER_TOKEN`: what stands as the admission token of a record made from Opus's card.
const ENGINEER_TOKEN: &str = "engineer";

/// `v.get(key)`: Python's AttributeError for what is no dict.
fn get(v: &Value, key: &str) -> Result<Value, String> {
    if items_of(v).is_none() {
        let kind = py_type(v);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute 'get'"
        ));
    }
    get_in(v, key)
}

/// Port of `dispatch_notes`: the notes the run approved as `snapshot` carries.
pub fn dispatch_notes(snapshot: Value, session_notes: Value) -> Result<Vec<Value>, String> {
    let approved = py_dict(&Some(get(&snapshot, "payload")?))?;
    let approved_notes = approved
        .iter()
        .find(|(k, _)| k.as_str() == Some("user_notes"))
        .map_or(Value::Null, |(_, v)| v.clone());
    let engineer = equal(&get(&snapshot, "token_id")?, &Value::from(ENGINEER_TOKEN));
    let session = if engineer { Value::Null } else { session_notes };
    user_notes_rs::port::merge(approved_notes, session)
}
