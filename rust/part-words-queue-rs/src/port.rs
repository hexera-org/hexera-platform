//! The Rust port of `src/meshpipeline/application/part_words_queue.py`: the parts checklist's reading as it is queued -
//! the mark kept beside the check while the reading runs, and what the worker task is handed (the notes and the team's
//! standard as `json.loads(json.dumps(..., default=str))` gives them back). Text a user typed may hold a lone surrogate
//! (half an emoji): it is carried as turn-rs carries it.

#![forbid(unsafe_code)]

use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::dicts::{dict_value, get_in, items_of, marker, py_type};
use turn_rs::port::{equal, is_mapping, items, lone, py_str, str_or_empty};

type R<T> = Result<T, String>;

/// Port of `reading_mark` (`src/meshpipeline/application/part_words_queue.py:16`).
///
/// `previous` defaults to `None` in the source.
///
/// `notes_only` defaults to `False` in the source.
pub fn reading_mark(
    key: String,
    at: Value,
    previous: Option<Value>,
    notes_only: bool,
) -> Result<Value, String> {
    let previous = previous.unwrap_or(Value::Null);
    let last = if equal(&get_in(&previous, "status")?, &json!("done")) {
        previous
    } else {
        get_in(&previous, "previous")?
    };
    let mut out = json!({"key": key, "status": "reading", "at": at});
    if notes_only {
        out["notes_only"] = json!(true);
    }
    if is_mapping(&last) {
        // `dict(last)`: the same items
        out["previous"] = dict_value(items_of(&last).unwrap_or_default());
    }
    Ok(out)
}

/// A dict key as `json.dumps` writes it: a str as it is, the other keys it takes as their JSON text (a float's repr).
fn key_text(k: &Value) -> R<Value> {
    let text = match (marker(k), k) {
        _ if k.is_string() || lone(k).is_some() => return Ok(k.clone()),
        (None, Value::Null) => "null".to_owned(),
        // (the bindings send -0.0 as `{"$num": "-0"}`)
        (None, Value::Number(n)) if n.is_f64() => py_str(k)?,
        (None, Value::Bool(_) | Value::Number(_)) => k.to_string(),
        (Some(("$int", Value::String(s))), _) => s.clone(),
        (Some(("$num", Value::String(s))), _) if s == "-0" => "-0.0".to_owned(),
        (Some(("$num", Value::String(s))), _) => s.clone(),
        _ => {
            let kind = py_type(k);
            return Err(format!(
                "TypeError: keys must be str, int, float, bool or None, not {kind}"
            ));
        }
    };
    Ok(json!(text))
}

/// A value as `json.loads(json.dumps(v, default=str))` gives it back.
fn round_trip(v: &Value) -> R<Value> {
    if let Some(points) = lone(v) {
        // the text's code points written as `\uXXXX` and read back: a high half right before a low half is one character
        let unit = |p: &u32| match char::from_u32(*p) {
            Some(c) => c.encode_utf16(&mut [0; 2]).to_vec(),
            None => vec![*p as u16], // (half of a pair: below U+E000)
        };
        return Ok(json!({ "$utf16": points.iter().flat_map(unit).collect::<Vec<u16>>() }));
    }
    if let Some(items) = items_of(v) {
        let mut out: Vec<(Value, Value)> = Vec::new();
        for (k, x) in items {
            let (k, x) = (key_text(&k)?, round_trip(&x)?);
            // a key written twice is read back once: where it came first, with its last value
            match out.iter_mut().find(|(seen, _)| *seen == k) {
                Some(slot) => slot.1 = x,
                None => out.push((k, x)),
            }
        }
        return Ok(dict_value(out));
    }
    Ok(match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Value::Array(a.iter().map(round_trip).collect::<R<_>>()?)
        }
        (Some(("$num" | "$int", _)), _) | (None, _) => v.clone(),
        (Some(("$set", Value::Array(a))), _) => json!(set_text(a)?),
        // `default=str`: what JSON cannot hold is written as its str
        (Some(_), _) => json!(py_str(v)?),
    })
}

/// `str(a_set)`: its items' reprs in the order it holds them, `set()` when empty.
fn set_text(items: &[Value]) -> R<String> {
    if items.is_empty() {
        return Ok("set()".into());
    }
    // (`str([x])` is `[` + `repr(x)` + `]`)
    let list = vocabulary_rs::port::str_or_empty(&Value::Array(items.to_vec()))?;
    let inner = list
        .get(1..list.len().saturating_sub(1))
        .unwrap_or_default();
    Ok(format!("{{{inner}}}"))
}

/// Port of `part_words_kwargs` (`src/meshpipeline/application/part_words_queue.py:26`).
///
/// `standard` defaults to `None` in the source.
pub fn part_words_kwargs(
    session_id: String,
    key: String,
    owner_id: String,
    user_notes: Value,
    request_txt: Value,
    standard: Option<Value>,
) -> Result<Value, String> {
    let _call = call();
    let got = (|| {
        // `list(user_notes or [])`
        let notes = round_trip(&Value::Array(items(&user_notes)?))?;
        let request_txt = str_or_empty(&unlone(request_txt)?)?;
        let mut out = json!({"session_id": session_id, "key": key, "owner_id": owner_id, "user_notes": notes,
                             "request_txt": request_txt});
        if let Some(standard) = standard.filter(is_mapping) {
            out["meshing_standard"] = round_trip(&standard)?;
        }
        Ok(out)
    })();
    answer(got)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_mark_keeps_the_last_reading_done_and_keys_are_written_as_text() {
        let was = json!({"key": "a", "status": "done"});
        let got = reading_mark("b".into(), json!(1.5), Some(was.clone()), true);
        let want = json!({"key": "b", "status": "reading", "at": 1.5, "notes_only": true, "previous": was});
        assert_eq!(got, Ok(want));
        let notes = json!([{"$dict": [[1, "a"], [true, "b"], [null, "c"], [1.5, "d"]]}]);
        let got = part_words_kwargs("s".into(), "k".into(), "o".into(), notes, json!(""), None);
        let want = json!([{"1": "a", "true": "b", "null": "c", "1.5": "d"}]);
        assert_eq!(got.map(|g| g["user_notes"].clone()), Ok(want));
    }
}
