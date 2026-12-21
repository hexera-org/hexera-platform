//! JSON the service stored itself (a viewer payload, a repair report, a run-log record), read as Python's `json.loads`
//! reads it. A worker writes these with `json.dumps`, which writes `NaN` and `Infinity` bare and an integer of any
//! length; serde refuses the first two and rounds the third. Such a value crosses as the ported units take it
//! (`{"$num": "NaN"}`, `{"$int": "…"}`, `{"$utf16": […]}` for a string holding half of a surrogate pair), and
//! `python_api` writes it as FastAPI does.

use serde_json::{Value, json};

use crate::validation::py_json::{self, Py};

/// `json.loads(raw)`; None where it raises, and for the two documents not read here: one that nests past
/// `py_json`'s depth and a key holding half of a surrogate pair.
pub fn loads(raw: &[u8]) -> Option<Value> {
    // nineteen digits in a row may be an integer serde would round
    let long = raw
        .split(|b| !b.is_ascii_digit())
        .any(|run| run.len() >= 19);
    if !long && let Ok(v) = serde_json::from_slice(raw) {
        return Some(v);
    }
    py_json::held(raw).map(value)
}

fn value(v: Py) -> Value {
    match v {
        Py::None => Value::Null,
        Py::Bool(b) => json!(b),
        Py::Int(digits) => digits
            .parse::<i64>()
            .map_or_else(|_| json!({ "$int": digits }), Value::from),
        Py::Float(x) if x.is_nan() => json!({ "$num": "NaN" }),
        Py::Float(x) if x.is_infinite() => {
            json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } })
        }
        Py::Float(x) => json!(x),
        Py::Str(s) => Value::String(s),
        Py::Wide(units) => json!({ "$utf16": units }),
        Py::List(items) => items.into_iter().map(value).collect(),
        Py::Dict(pairs) => Value::Object(pairs.into_iter().map(|(k, v)| (k, value(v))).collect()),
    }
}

/// What a value crossing as a marker is in a response body.
pub enum Marked<'a> {
    NonFinite(&'a str),
    Int(&'a str),
    HalfPair,
}

pub fn marked(v: &Value) -> Option<Marked<'_>> {
    let map = v.as_object().filter(|m| m.len() == 1)?;
    let (key, held) = map.iter().next()?;
    match (key.as_str(), held) {
        ("$num", Value::String(s)) if matches!(s.as_str(), "NaN" | "Infinity" | "-Infinity") => {
            Some(Marked::NonFinite(s))
        }
        ("$int", Value::String(s)) => Some(Marked::Int(s)),
        ("$utf16", Value::Array(_)) => Some(Marked::HalfPair),
        _ => None,
    }
}

/// The value when it is a dict: a marker is a number or a string.
pub fn dict(v: &Value) -> Option<&serde_json::Map<String, Value>> {
    v.as_object().filter(|_| marked(v).is_none())
}

/// The value with each text holding half of a surrogate pair as a Rust text, the half read as U+FFFD: for a port that
/// takes only plain texts and writes them as `encode("ascii", "replace")` does, where both come out as `?`.
pub fn plain_texts(v: Value) -> Value {
    match (matches!(marked(&v), Some(Marked::HalfPair)), v) {
        (true, v) => {
            let units = v["$utf16"].as_array().into_iter().flatten();
            let units: Vec<u16> = units
                .filter_map(|u| u16::try_from(u.as_u64()?).ok())
                .collect();
            Value::String(String::from_utf16_lossy(&units))
        }
        (_, Value::Array(a)) => a.into_iter().map(plain_texts).collect(),
        (_, Value::Object(m)) => {
            Value::Object(m.into_iter().map(|(k, x)| (k, plain_texts(x))).collect())
        }
        (_, v) => v,
    }
}

/// Whether the body cannot be sent: half of a surrogate pair is no UTF-8, and `json.dumps(allow_nan=False)` refuses a
/// NaN or an infinity (pydantic-core writes null instead).
pub fn unsendable(v: &Value, nan_is_null: bool) -> bool {
    match (marked(v), v) {
        (Some(Marked::NonFinite(_)), _) => !nan_is_null,
        (Some(Marked::HalfPair), _) => true,
        (Some(Marked::Int(_)), _) => false,
        (None, Value::Array(a)) => a.iter().any(|x| unsendable(x, nan_is_null)),
        (None, Value::Object(m)) => m.values().any(|x| unsendable(x, nan_is_null)),
        (None, _) => false,
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::python_api::{Floats, render};

    #[test]
    fn reads_what_python_writes() {
        // python: json.loads of json.dumps output; each body as FastAPI 0.141 sent it
        let read = |s: &str| loads(s.as_bytes()).unwrap_or_default();
        let odd = read(
            r#"{"a": [NaN, -Infinity, 1e400], "n": 10000000000000000000000000, "s": "a\ud800"}"#,
        );
        assert_eq!(
            odd["a"],
            json!([{ "$num": "NaN" }, { "$num": "-Infinity" }, { "$num": "Infinity" }])
        );
        assert_eq!(odd["s"], json!({ "$utf16": [97, 0xd800] }));
        assert_eq!(render(&odd["a"], Floats::Pydantic), "[null,null,null]");
        assert_eq!(
            render(&odd["n"], Floats::Dumps),
            "10000000000000000000000000"
        );
        assert!(unsendable(&odd["a"], false) && !unsendable(&odd["a"], true));
        assert!(unsendable(&odd["s"], true) && !unsendable(&odd["n"], false));
        assert_eq!(
            read(r#"{"k": -0.0, "x": "\ud83d\ude00é"}"#),
            json!({ "k": -0.0, "x": "😀é" })
        );
        assert_eq!(read("9223372036854775807"), json!(i64::MAX));
        for bad in ["", "{", "nan", "[1,]", "{\"a\":1} x"] {
            assert_eq!(loads(bad.as_bytes()), None, "{bad}");
        }
    }
}
