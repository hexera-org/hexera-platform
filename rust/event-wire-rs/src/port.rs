//! The Rust port of `src/meshpipeline/events/wire.py`: the closed set of event types the browser may receive, an event
//! as it goes on the wire (`type`, `stage`, `ts`, then its own fields) and the closing event. The time is the caller's
//! (`UiEvent.wire()` stamps `datetime.now(UTC).isoformat()`). A lone surrogate is carried as turn-rs carries it.

#![forbid(unsafe_code)]

use sanitizer_rs::port::clean::text_of;
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of, py_type};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

pub const CLOSING: &str = "closing";

/// `EVENT_TYPES`: every type a public event may have.
pub const EVENT_TYPES: [&str; 21] = [
    "stage",
    "attempt",
    "note",
    "check",
    "action",
    "search",
    "screenshot",
    "file",
    "reasoning",
    "rationale",
    "tool_call",
    "tool_result",
    "meshing",
    "meshed",
    "plan",
    "mesh_stage",
    "narrate",
    "repair_progress",
    "receipt",
    "verdict",
    CLOSING,
];

/// `kind in EVENT_TYPES`, with Python's TypeError for a kind that cannot be hashed.
pub fn known(kind: &Value) -> R<bool> {
    hashable(kind)?;
    Ok(kind.as_str().is_some_and(|k| EVENT_TYPES.contains(&k)))
}

/// `{"type": type_, "stage": stage, "ts": ts, **data}` of values already carried.
pub fn wire(type_: Value, stage: Value, data: &Value, ts: Value) -> R<Value> {
    let more = items_of(data)
        .ok_or_else(|| format!("TypeError: '{}' object is not a mapping", py_type(data)))?;
    let mut out = vec![
        (json!("type"), type_),
        (json!("stage"), stage),
        (json!("ts"), ts),
    ];
    for (k, v) in more {
        match out
            .iter_mut()
            .find(|(have, _)| have.is_string() && *have == k)
        {
            Some(slot) => slot.1 = v,
            None => out.push((k, v)),
        }
    }
    Ok(dict_value(out))
}

/// `closing_data(text, event_id)` of values already carried.
pub fn closing(text: &Value, event_id: &Value) -> R<Value> {
    let mut data = vec![(json!("text"), json!(text_of(text)?))];
    if truthy(event_id) {
        data.push((json!("event_id"), json!(text_of(event_id)?)));
    }
    Ok(dict_value(data))
}

/// Port of `is_event_type` (`src/meshpipeline/events/wire.py`).
pub fn is_event_type(kind: serde_json::Value) -> Result<bool, String> {
    let _call = call();
    known(&unlone(kind)?)
}

/// Port of `wire_of` (`src/meshpipeline/events/wire.py`).
pub fn wire_of(
    type_: serde_json::Value,
    stage: serde_json::Value,
    data: serde_json::Value,
    ts: serde_json::Value,
) -> Result<serde_json::Value, String> {
    answer((|| {
        wire(unlone(type_)?, unlone(stage)?, &unlone(data)?, unlone(ts)?)
    })())
}

/// Port of `closing_data` (`src/meshpipeline/events/wire.py`).
pub fn closing_data(
    text: serde_json::Value,
    event_id: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    answer((|| {
        closing(&unlone(text)?, &unlone(event_id.unwrap_or(json!("")))?)
    })())
}

/// Port of `closing_wire` (`src/meshpipeline/events/wire.py`).
pub fn closing_wire(
    text: serde_json::Value,
    event_id: serde_json::Value,
    ts: serde_json::Value,
) -> Result<serde_json::Value, String> {
    answer((|| {
        let data = closing(&unlone(text)?, &unlone(event_id)?)?;
        wire(json!(CLOSING), json!(""), &data, unlone(ts)?)
    })())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_closing_goes_on_the_wire_with_its_time() {
        let got = closing_wire(
            json!("Done."),
            json!("ev-1"),
            json!("2026-12-21T10:00:00+00:00"),
        );
        let want = json!({"type": "closing", "stage": "", "ts": "2026-12-21T10:00:00+00:00",
                          "text": "Done.", "event_id": "ev-1"});
        assert_eq!(got, Ok(want));
    }

    #[test]
    fn only_the_closed_set_is_an_event() {
        assert_eq!(is_event_type(json!("note")), Ok(true));
        assert_eq!(is_event_type(json!("log")), Ok(false));
        assert!(is_event_type(json!(["note"])).is_err());
    }

    #[test]
    fn nothing_carried_outlives_the_call() {
        assert_eq!(is_event_type(json!({"$utf16": [0xD83D]})), Ok(false));
        assert!(!turn_rs::port::carry::carrying());
    }
}
