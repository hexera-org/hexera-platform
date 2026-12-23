//! The Rust port of `src/meshpipeline/contracts/chat_push_frame.py`: the frame the page's chat socket sends for one
//! message read off a conversation's push channel - the message as `json.dumps` writes it again when `json.loads` reads
//! a dict of the page's fields only (`chat_push_payloads.FIELDS`), else nothing. `json.loads` is held-payload-rs's (the
//! C scanner word for word, its int digit limit and its recursion limit); what it raises other than a decode error is
//! the caller's, as in Python. A document may nest some ten thousand deep: `dumps` recurses once per level, so a caller
//! on a small stack gives it a thread of its own.

#![forbid(unsafe_code)]

use chat_push_payloads_rs::port::{EVENT_FIELDS as EVENT, LIVE_FIELDS as LIVE};
use serde_json::Value;
use turn_rs::port::dicts::{marker, py_type};
use turn_rs::port::{lone, py_str};

/// `k in chat_push_payloads.FIELDS`: the reply's own fields, the live ones and the workspace events'.
fn is_field(k: &str) -> bool {
    matches!(k, "key" | "status" | "doing" | "unasked") || LIVE.contains(&k) || EVENT.contains(&k)
}

/// `json.loads(got)` of a `str`: None where it raises `JSONDecodeError`. held-payload-rs reads bytes as
/// `json.loads(bytes)` does, and the two readings part only where a `str` starts with U+FEFF (`Unexpected UTF-8 BOM`
/// for a `str`, the BOM dropped for bytes) or holds NUL first or second (bytes are then read as UTF-16 or UTF-32; as a
/// `str` such a document is refused, NUL being neither a value nor blank).
fn loads(got: &str) -> Result<Option<Value>, String> {
    let b = got.as_bytes();
    if got.starts_with('\u{feff}') || b.first() == Some(&0) || b.get(1) == Some(&0) {
        return Ok(None);
    }
    match held_payload_rs::port::loads(b) {
        Err(e) if e.starts_with("json.decoder.JSONDecodeError: ") => Ok(None),
        read => read.map(Some),
    }
}

/// `json.dumps`' refusal of a value JSON has no form for (`json.loads` makes none: kept for the type's sake).
const UNSERIALIZABLE: &str = "is not JSON serializable";

/// How `json.dumps` writes a `str` (as code points): ASCII only (serde escapes it as Python does, DEL aside), the rest
/// `\uXXXX` in UTF-16, half of a surrogate pair a unit of its own.
fn quoted(points: impl Iterator<Item = u32>) -> String {
    let mut out = String::from('"');
    for p in points {
        if let Some(c) = char::from_u32(p).filter(|c| c.is_ascii() && *c != '\x7f') {
            let escaped = Value::from(c.to_string()).to_string();
            out.push_str(&escaped[1..escaped.len() - 1]);
            continue;
        }
        let one = |c: char| c.encode_utf16(&mut [0; 2]).to_vec();
        let units = char::from_u32(p).map_or_else(|| u16::try_from(p).into_iter().collect(), one);
        out.extend(units.iter().map(|u| format!("\\u{u:04x}")));
    }
    out + "\""
}

/// A dict's items as the bindings carry it: a plain object, one shaped like a marker (`$object`), or one with a key
/// that is no plain `str` (`$dict` pairs: a key holding half of a surrogate pair).
fn items(v: &Value) -> Option<Vec<(Value, &Value)>> {
    if let (Some(("$dict", Value::Array(ps))), _) = (marker(v), v) {
        let pairs = ps.iter().map(|p| Some((p.get(0)?.clone(), p.get(1)?)));
        return pairs.collect();
    }
    let ((Some(("$object", Value::Object(m))), _) | (None, Value::Object(m))) = (marker(v), v)
    else {
        return None;
    };
    Some(m.iter().map(|(k, x)| (k.as_str().into(), x)).collect())
}

/// `json.dumps(v)` with its defaults: `", "` and `": "` between, ASCII only, `NaN` and the infinities bare (the app
/// writes the job stream's projected events with it too).
pub fn dumps(v: &Value, out: &mut String) -> Result<(), String> {
    let parts: Vec<(Option<Value>, &Value)> = match (items(v), v) {
        (Some(kv), _) => kv.into_iter().map(|(k, x)| (Some(k), x)).collect(),
        (None, Value::Array(a)) => a.iter().map(|x| (None, x)).collect(),
        _ => return scalar(v).map(|text| out.push_str(&text)),
    };
    out.push(if v.is_array() { '[' } else { '{' });
    for (i, (key, x)) in parts.into_iter().enumerate() {
        out.push_str(if i > 0 { ", " } else { "" });
        if let Some(key) = key {
            out.push_str(&(scalar(&key)? + ": "));
        }
        dumps(x, out)?;
    }
    out.push(if v.is_array() { ']' } else { '}' });
    Ok(())
}

/// `json.dumps` of a value that is no container: a `str`, a number (`$int` and `$num` as their digits), a bool, null.
fn scalar(v: &Value) -> Result<String, String> {
    let t = py_type(v);
    Ok(match (lone(v), marker(v), v) {
        (Some(points), _, _) => quoted(points.into_iter()),
        (_, Some(("$num", n)), _) if n == "-0" => "-0.0".into(),
        (_, Some(("$num" | "$int", Value::String(n))), _) => n.clone(),
        (_, None, Value::String(s)) => quoted(s.chars().map(u32::from)),
        (_, None, Value::Null | Value::Bool(_)) => v.to_string(),
        (_, None, Value::Number(_)) => py_str(v)?,
        _ => return Err(format!("TypeError: Object of type {t} {UNSERIALIZABLE}")),
    })
}

/// Port of `frame_of` (`src/meshpipeline/contracts/chat_push_frame.py:14`).
pub fn frame_of(got: String) -> Result<Option<String>, String> {
    let page = |kv: Vec<(Value, &Value)>| kv.iter().all(|(k, _)| k.as_str().is_some_and(is_field));
    let mut out = String::new();
    match loads(&got)? {
        Some(data) if items(&data).is_some_and(page) => dumps(&data, &mut out).map(|()| Some(out)),
        _ => Ok(None),
    }
}

#[cfg(test)]
mod tests {
    #[test]
    fn writes_what_json_dumps_writes() {
        // python: frame_of of the same message
        let got = r#"{"key":"\u00e9\ud83d","status":[1E5,1e16,-0.0,-0,NaN,-Infinity,12345678901234567890123],"card":{"$int":{"\ud800":"\u007f\n"}}}"#;
        let want = r#"{"key": "\u00e9\ud83d", "status": [100000.0, 1e+16, -0.0, 0, NaN, -Infinity, 12345678901234567890123], "card": {"$int": {"\ud800": "\u007f\n"}}}"#;
        assert_eq!(super::frame_of(got.into()), Ok(Some(want.into())));
    }
}
