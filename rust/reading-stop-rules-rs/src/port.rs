//! The Rust port of `src/meshpipeline/application/reading_stop_rules.py`: what stopping a part's reading writes,
//! decided from what was read - the failed check's fields with the way on, the reading's closed marker - and how many
//! tasks the geometry workers' answers say they ended. Values arrive as the bindings carry them (turn-rs): a dict that
//! reads like a marker as `{"$object": ...}`, a text holding half of a surrogate pair as `$utf16` / `$codepoints`; the
//! values a record keeps are carried through as they came.

#![forbid(unsafe_code)]

use ground_plane_rs::port::type_name;
use serde_json::{Value, json};
use turn_rs::port::dicts::{dict_value, items_of, iterate};
use turn_rs::port::{at, at_or, lone};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// geometry_check's statuses, the retry steps and the preview's running state.
const STATUS_PENDING: &str = "pending";
const STATUS_SCOUTED: &str = "scouted";
const RETRY_SCOUT: &str = "scout";
const RETRY_NAMING: &str = "naming";
const PREVIEW_RUNNING: &str = "running";
/// What `write_status` stamps on every record, and what a failure adds: left out of a record stored again.
const STAMPED_KEYS: [&str; 4] = ["status", "written_at", "seconds", "session_id"];
const FAILURE_KEYS: [&str; 4] = ["reason", "retry", "step", "timed_out"];
/// reading_stop.STOPPED.
const STOPPED: &str = "You stopped reading this part.";
/// The marker states of a reading on its way.
const GOING: [&str; 3] = ["queued", "reading", "waits_check"];

/// Python's type name; a text holding half of a surrogate pair is a `str`.
fn kind(v: &Value) -> &'static str {
    if lone(v).is_some() {
        "str"
    } else {
        type_name(v)
    }
}

/// `v.get(key)`, with Python's AttributeError for what is no dict.
fn get(v: &Value, key: &str) -> R<Value> {
    if lone(v).is_some() {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            kind(v)
        ));
    }
    at(v, key)
}

/// `v == text` of a value and a str.
fn is(v: &Value, text: &str) -> bool {
    v.as_str() == Some(text)
}

/// `is_preview(stored)`.
fn is_preview(stored: &Value) -> R<bool> {
    Ok(truthy(stored) && is(&at_or(stored, "preview")?, PREVIEW_RUNNING))
}

/// `naming_pending(requested)`.
fn naming_pending(requested: &Option<Value>) -> R<bool> {
    match requested {
        None | Some(Value::Null) => Ok(false),
        Some(r) => Ok(!truthy(&get(r, "withdrawn")?)),
    }
}

/// `dict[key] = value` on a dict's items: in its place when the key is there, else last.
fn put(items: &mut Vec<(Value, Value)>, key: &str, value: Value) {
    match items.iter_mut().find(|(k, _)| is(k, key)) {
        Some(slot) => slot.1 = value,
        None => items.push((json!(key), value)),
    }
}

/// `_failed_record(reason, step, current)`.
fn failed_record(reason: &str, step: &str, current: &Value) -> R<Value> {
    let retry = if step == RETRY_NAMING {
        RETRY_NAMING
    } else {
        RETRY_SCOUT
    };
    let record = [
        ("reason", json!(reason)),
        ("named", json!(false)),
        ("step", json!(step)),
        ("retry", json!(retry)),
    ];
    let mut items: Vec<(Value, Value)> = Vec::new();
    if step == RETRY_NAMING && !current.is_null() && is(&get(current, "status")?, STATUS_SCOUTED) {
        let left_out = |k: &Value| {
            STAMPED_KEYS
                .iter()
                .chain(FAILURE_KEYS.iter())
                .any(|s| is(k, s))
        };
        items = items_of(current)
            .unwrap_or_default()
            .into_iter()
            .filter(|(k, _)| !left_out(k))
            .collect();
    }
    for (k, v) in record {
        put(&mut items, k, v);
    }
    Ok(dict_value(items))
}

/// Port of `reads_naming` (`src/meshpipeline/application/reading_stop_rules.py:46`).
pub fn reads_naming(stored: serde_json::Value) -> Result<bool, String> {
    if is(&get(&stored, "status")?, STATUS_PENDING) || is_preview(&stored)? {
        return Ok(false);
    }
    Ok(is(&get(&stored, "status")?, STATUS_SCOUTED))
}

/// Port of `stopped_check` (`src/meshpipeline/application/reading_stop_rules.py:52`).
pub fn stopped_check(
    stored: serde_json::Value,
    requested: Option<serde_json::Value>,
) -> Result<Option<serde_json::Value>, String> {
    if is(&get(&stored, "status")?, STATUS_PENDING) || is_preview(&stored)? {
        return failed_record(STOPPED, RETRY_SCOUT, &stored).map(Some);
    }
    if is(&get(&stored, "status")?, STATUS_SCOUTED) && naming_pending(&requested)? {
        return failed_record(STOPPED, RETRY_NAMING, &stored).map(Some);
    }
    Ok(None)
}

/// Port of `stopped_marker` (`src/meshpipeline/application/reading_stop_rules.py:62`).
pub fn stopped_marker(m: serde_json::Value) -> Result<Option<serde_json::Value>, String> {
    let state = get(&m, "state")?;
    if !GOING.iter().any(|s| is(&state, s)) {
        return Ok(None);
    }
    let mut items = items_of(&m).unwrap_or_default();
    put(&mut items, "state", json!("failed"));
    put(&mut items, "why", json!(STOPPED));
    put(&mut items, "stopped", json!(true));
    Ok(Some(dict_value(items)))
}

/// `len(v)`, with Python's TypeError for what has none.
fn py_len(v: &Value) -> R<i64> {
    let n = match lone(v) {
        Some(points) => points.len(),
        None => iterate(v)
            .ok_or_else(|| format!("TypeError: object of type '{}' has no len()", kind(v)))?
            .len(),
    };
    i64::try_from(n).map_err(|e| e.to_string())
}

/// Port of `ended_count` (`src/meshpipeline/application/reading_stop_rules.py:69`).
pub fn ended_count(got: serde_json::Value) -> Result<i64, String> {
    let got = match lone(&got) {
        // (a str's characters, each a str)
        Some(points) => points.iter().map(|_| json!("")).collect(),
        None => iterate(&got)
            .ok_or_else(|| format!("TypeError: '{}' object is not iterable", kind(&got)))?,
    };
    let mut n = 0;
    for node in &got {
        let answers = items_of(node).ok_or_else(|| {
            format!(
                "AttributeError: '{}' object has no attribute 'values'",
                kind(node)
            )
        })?;
        for (_, r) in answers {
            if items_of(&r).is_none() {
                continue; // (not a dict)
            }
            let ended = at_or(&r, "ended")?;
            if truthy(&ended) {
                n += py_len(&ended)?;
            }
        }
    }
    Ok(n)
}
