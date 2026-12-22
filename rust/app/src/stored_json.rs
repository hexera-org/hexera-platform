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
    // nineteen digits in a row may be an integer serde would round; `-0` serde reads as the float -0.0
    let long = serde_misreads(raw);
    if !long && let Ok(v) = serde_json::from_slice(raw) {
        return Some(v);
    }
    py_json::held(raw).map(value)
}

/// `json.loads(raw)` as the ported units' bindings hand it over: a dict of the document's own that reads like one of
/// the bindings' markers (`{"$int": ...}`, `{"$utf16": [...]}`, ...) is wrapped as `{"$object": dict}`, so a port never
/// takes it for a marker (the bindings' own rule, turn-rs `dicts::dict_value`). Use it for values a port reads.
pub fn loads_for_ports(raw: &[u8]) -> Option<Value> {
    let long = serde_misreads(raw);
    if !long && let Ok(v) = serde_json::from_slice::<Value>(raw) {
        return Some(wrapped(v));
    }
    py_json::held(raw).map(ported)
}

/// A document serde would read otherwise than `json.loads`: nineteen digits in a row (an integer serde would round),
/// or `-0` that is no float (serde reads the int as -0.0). Either may sit inside a string: then `py_json` reads it, the
/// same.
fn serde_misreads(raw: &[u8]) -> bool {
    raw.split(|b| !b.is_ascii_digit()).any(|run| run.len() >= 19)
        || raw.windows(2).enumerate().any(|(i, w)| {
            w == b"-0" && !matches!(raw.get(i + 2), Some(b'.' | b'e' | b'E' | b'0'..=b'9'))
        })
}

/// A document's dicts that read like markers, wrapped (`loads_for_ports`, serde's reading: it makes no marker itself).
fn wrapped(v: Value) -> Value {
    match v {
        Value::Object(m) => {
            let m: serde_json::Map<String, Value> = m.into_iter().map(|(k, x)| (k, wrapped(x))).collect();
            let plain = Value::Object(m);
            if turn_rs::port::dicts::marker(&plain).is_some() {
                json!({ "$object": plain })
            } else {
                plain
            }
        }
        Value::Array(items) => Value::Array(items.into_iter().map(wrapped).collect()),
        other => other,
    }
}

/// `value`, a dict of the document's own that reads like a marker wrapped (`loads_for_ports`).
fn ported(v: Py) -> Value {
    match v {
        Py::List(items) => items.into_iter().map(ported).collect(),
        Py::Dict(pairs) => {
            let plain = Value::Object(pairs.into_iter().map(|(k, v)| (k, ported(v))).collect());
            if turn_rs::port::dicts::marker(&plain).is_some() {
                json!({ "$object": plain })
            } else {
                plain
            }
        }
        other => value(other),
    }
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
        // a dict of the document's own that reads like a marker (`loads_for_ports`): its values are what is sent
        (None, Value::Object(m)) if m.len() == 1 && m.contains_key("$object") => match &m["$object"] {
            Value::Object(inner) => inner.values().any(|x| unsendable(x, nan_is_null)),
            other => unsendable(other, nan_is_null),
        },
        (None, Value::Array(a)) => a.iter().any(|x| unsendable(x, nan_is_null)),
        (None, Value::Object(m)) => m.values().any(|x| unsendable(x, nan_is_null)),
        (None, _) => false,
    }
}

/// `json.dumps(v)` with its defaults: `", "` and `": "` between, every character outside ASCII escaped.
pub fn dumps(v: &Value) -> String {
    written(v, ", ", ": ")
}

/// A port's `$codepoints` text (a string holding half of a surrogate pair, as the ported units return it) as the store's
/// `$utf16`, anywhere in a value, so `dumps` writes it as `json.dumps` does.
pub fn from_port(v: Value) -> Value {
    match v {
        Value::Object(m) if m.len() == 1 && m.contains_key("$codepoints") => {
            let mut units: Vec<u32> = Vec::new();
            for cp in m["$codepoints"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_u64)
            {
                match u32::try_from(cp) {
                    Ok(c) if c > 0xFFFF => {
                        let c = c - 0x1_0000;
                        units.extend([0xD800 + (c >> 10), 0xDC00 + (c & 0x3FF)]);
                    }
                    Ok(c) => units.push(c),
                    Err(_) => {}
                }
            }
            json!({ "$utf16": units })
        }
        // a dict of the document's own that reads like a marker: its values are converted, never the dict itself
        Value::Object(m) if m.len() == 1 && m.contains_key("$object") => {
            let inner = match m.into_iter().next() {
                Some((_, Value::Object(inner))) => {
                    Value::Object(inner.into_iter().map(|(k, v)| (k, from_port(v))).collect())
                }
                Some((_, other)) => from_port(other),
                None => Value::Null,
            };
            json!({ "$object": inner })
        }
        Value::Object(m) => Value::Object(m.into_iter().map(|(k, v)| (k, from_port(v))).collect()),
        Value::Array(items) => Value::Array(items.into_iter().map(from_port).collect()),
        other => other,
    }
}

/// `held_payload.Held.pieces`' text: `json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":"))`
/// as UTF-8. Err where Python raises: a NaN or an infinity (ValueError), half of a surrogate pair (the UTF-8 encode).
pub fn held_json(v: &Value) -> Result<Vec<u8>, String> {
    if unsendable(v, false) {
        return Err("ValueError: Out of range float values are not JSON compliant".into());
    }
    // the ASCII form, its `\uXXXX` escapes from U+007F up written as the characters (as ensure_ascii=False writes
    // them: only `"`, `\\` and the control characters stay escaped)
    let ascii = compact(v);
    let mut out = String::with_capacity(ascii.len());
    let mut chars = ascii.chars().peekable();
    let hex = |it: &mut std::iter::Peekable<std::str::Chars<'_>>| -> Option<u32> {
        let digits: String = (0..4).filter_map(|_| it.next()).collect();
        u32::from_str_radix(&digits, 16).ok()
    };
    while let Some(c) = chars.next() {
        if c != '\\' {
            out.push(c);
            continue;
        }
        match chars.next() {
            Some('u') => {
                let Some(unit) = hex(&mut chars) else {
                    return Err("an escape compact() never writes".into());
                };
                if unit < 0x7f {
                    out.push_str(&format!("\\u{unit:04x}"));
                } else if (0xD800..0xDC00).contains(&unit) {
                    // (a pair: the half after it follows as its own escape)
                    let (Some('\\'), Some('u')) = (chars.next(), chars.next()) else {
                        return Err("half of a surrogate pair".into());
                    };
                    let low = hex(&mut chars).ok_or("half of a surrogate pair")?;
                    let code = 0x10000 + ((unit - 0xD800) << 10) + (low - 0xDC00);
                    out.push(char::from_u32(code).ok_or("half of a surrogate pair")?);
                } else {
                    out.push(char::from_u32(unit).ok_or("half of a surrogate pair")?);
                }
            }
            Some(other) => {
                out.push('\\');
                out.push(other);
            }
            None => out.push('\\'),
        }
    }
    Ok(out.into_bytes())
}

/// `held_payload.LONG`: a text this long is left in the stored bytes.
const LONG: usize = 4096;

/// `held_payload.Held`: a stored JSON document held once - each text longer than `LONG` (between its quotes, as
/// stored) a stand-in in `data`, its bytes left where they are and put back as they are by `pieces`.
pub struct Held {
    raw: Vec<u8>,
    spans: Vec<(usize, usize)>,
    mark: String,
    /// The document as `json.loads` reads it, each long text a stand-in the routes may move or drop.
    pub data: Value,
}

/// `held_payload._escaped`: whether the quote at `i` is written with a backslash (an odd run of them before it).
fn escaped(raw: &[u8], i: usize) -> bool {
    raw[..i].iter().rev().take_while(|&&b| b == b'\\').count() % 2 == 1
}

impl Held {
    /// `Held(raw)`; Err where `json.loads` raises on what is left.
    pub fn new(raw: Vec<u8>) -> Result<Held, String> {
        let mark = format!("held-{}-", &uuid::Uuid::new_v4().simple().to_string()[..16]);
        let quote = |from: usize| raw.get(from..)?.iter().position(|&b| b == b'"').map(|p| p + from);
        let (mut out, mut spans, mut done) = (Vec::new(), Vec::new(), 0usize);
        let mut at = quote(0);
        while let Some(i) = at {
            let mut end = quote(i + 1);
            while let Some(e) = end.filter(|&e| escaped(&raw, e)) {
                end = quote(e + 1);
            }
            let Some(end) = end else {
                break; // (not JSON: json.loads says so below)
            };
            if end - i > LONG {
                out.extend_from_slice(&raw[done..i]);
                out.extend_from_slice(format!("\"{mark}{}\"", spans.len()).as_bytes());
                spans.push((i + 1, end));
                done = end + 1;
            }
            at = quote(end + 1);
        }
        out.extend_from_slice(&raw[done..]);
        let data = loads(&out).ok_or("JSONDecodeError: the stored payload is not JSON")?;
        Ok(Held {
            raw,
            spans,
            mark,
            data,
        })
    }

    /// `Held.pieces(body)`: `body` (made from `data`) as JSON bytes, every stand-in the stored text it stands for.
    pub fn pieces(&self, body: &Value) -> Result<Vec<u8>, String> {
        let text = held_json(body)?;
        let mark = format!("\"{}", self.mark);
        let mark = mark.as_bytes();
        let (mut out, mut at) = (Vec::with_capacity(self.raw.len()), 0usize);
        while let Some(i) = text
            .get(at..)
            .and_then(|t| t.windows(mark.len()).position(|w| w == mark))
            .map(|p| p + at)
        {
            let digits_at = i + mark.len();
            let end = text[digits_at..]
                .iter()
                .position(|&b| b == b'"')
                .map(|p| p + digits_at)
                .ok_or("a stand-in with no end")?;
            let n: usize = std::str::from_utf8(&text[digits_at..end])
                .ok()
                .and_then(|d| d.parse().ok())
                .ok_or("a stand-in with no number")?;
            let (a, b) = *self.spans.get(n).ok_or("a stand-in held nowhere")?;
            out.extend_from_slice(&text[at..=i]);
            out.extend_from_slice(&self.raw[a..b]);
            at = end;
        }
        out.extend_from_slice(&text[at..]);
        Ok(out)
    }
}

/// `json.dumps(v, separators=(",", ":"))`.
pub fn compact(v: &Value) -> String {
    written(v, ",", ":")
}

fn written(v: &Value, comma: &str, colon: &str) -> String {
    fn text(units: impl Iterator<Item = u16>, out: &mut String) {
        out.push('"');
        for u in units {
            match u8::try_from(u) {
                Ok(b'"') => out.push_str("\\\""),
                Ok(b'\\') => out.push_str("\\\\"),
                Ok(b'\n') => out.push_str("\\n"),
                Ok(b'\r') => out.push_str("\\r"),
                Ok(b'\t') => out.push_str("\\t"),
                Ok(8) => out.push_str("\\b"),
                Ok(12) => out.push_str("\\f"),
                Ok(c @ b' '..=b'~') => out.push(char::from(c)),
                _ => out.push_str(&format!("\\u{u:04x}")),
            }
        }
        out.push('"');
    }
    fn write(v: &Value, out: &mut String, comma: &str, colon: &str) {
        // a dict of the document's own the bindings wrapped (`loads_for_ports`): written as the dict it is
        if let Some(inner) = v
            .as_object()
            .filter(|m| m.len() == 1)
            .and_then(|m| m.get("$object"))
            .filter(|i| i.is_object())
        {
            let Value::Object(map) = inner else { return };
            out.push('{');
            for (i, (k, item)) in map.iter().enumerate() {
                out.push_str(if i > 0 { comma } else { "" });
                text(k.encode_utf16(), out);
                out.push_str(colon);
                write(item, out, comma, colon);
            }
            out.push('}');
            return;
        }
        match (marked(v), v) {
            (Some(Marked::NonFinite(s) | Marked::Int(s)), _) => out.push_str(s),
            (Some(Marked::HalfPair), _) => {
                let units = v["$utf16"].as_array().into_iter().flatten();
                text(units.filter_map(|u| u16::try_from(u.as_u64()?).ok()), out);
            }
            (None, Value::Array(items)) => {
                out.push('[');
                for (i, item) in items.iter().enumerate() {
                    out.push_str(if i > 0 { comma } else { "" });
                    write(item, out, comma, colon);
                }
                out.push(']');
            }
            (None, Value::Object(map)) => {
                out.push('{');
                for (i, (k, item)) in map.iter().enumerate() {
                    out.push_str(if i > 0 { comma } else { "" });
                    text(k.encode_utf16(), out);
                    out.push_str(colon);
                    write(item, out, comma, colon);
                }
                out.push('}');
            }
            (None, Value::String(s)) => text(s.encode_utf16(), out),
            (None, Value::Number(n)) if n.is_f64() => {
                out.push_str(&py_compat::repr_float(n.as_f64().unwrap_or(f64::NAN)));
            }
            (None, other) => out.push_str(&other.to_string()),
        }
    }
    let mut out = String::new();
    write(v, &mut out, comma, colon);
    out
}

#[cfg(test)]
mod tests {
    #[test]
    fn a_held_long_text_goes_out_as_stored() {
        let long = format!("{}\\u00e9\\\"{}", "A".repeat(5000), "B".repeat(10));
        let raw = format!("{{\"s\": \"{long}\", \"short\": \"\\u00e9\", \"n\": 1.5}}").into_bytes();
        let held = super::Held::new(raw).unwrap_or_else(|e| panic!("{e}"));
        let text = held.data["s"].as_str().unwrap_or_default().to_owned();
        assert!(text.starts_with("held-"));
        let body = serde_json::json!({"t": text, "short": held.data["short"], "n": held.data["n"]});
        let out = String::from_utf8(held.pieces(&body).unwrap_or_default()).unwrap_or_default();
        assert_eq!(out, format!("{{\"t\":\"{long}\",\"short\":\"\u{e9}\",\"n\":1.5}}"));
    }

    #[test]
    fn held_json_writes_what_ensure_ascii_false_writes() {
        let v = super::loads("{\"a\": \"\u{e9} \\ud83d\\ude00 \\u007f \\u0001 \\\\u00e9 \\\"\"}".as_bytes()).unwrap_or_default();
        let got = String::from_utf8(super::held_json(&v).unwrap_or_default()).unwrap_or_default();
        assert_eq!(got, "{\"a\":\"\u{e9} \u{1f600} \u{7f} \\u0001 \\\\u00e9 \\\"\"}");
        assert!(super::held_json(&super::loads(b"[NaN]").unwrap_or_default()).is_err());
    }

    #[test]
    fn minus_zero_is_the_int_json_loads_reads() {
        assert_eq!(super::loads(b"[-0, -0.0, -0e1, -01]"), None); // `-01` is no JSON
        let got = super::loads(b"[-0, -0.0, -0e1]").unwrap_or_default();
        assert_eq!(serde_json::to_string(&got).unwrap_or_default(), "[0,-0.0,-0.0]");
    }

    #[test]
    fn a_wrapped_dict_keeps_its_own_marker_shaped_keys() {
        let v = super::loads_for_ports(br#"{"x": {"$codepoints": [104]}}"#).unwrap_or_default();
        assert_eq!(super::dumps(&super::from_port(v)), r#"{"x": {"$codepoints": [104]}}"#);
    }

    #[test]
    fn a_wrapped_dict_is_sent_as_the_dict_it_is() {
        // the user's own `{"$utf16": [55357]}` is a dict of a list of an int: nothing in it stops the send
        let v = super::loads_for_ports(br#"{"a": {"$utf16": [55357]}, "b": {"$num": "NaN"}}"#).unwrap_or_default();
        assert!(!super::unsendable(&v, false));
        let half = super::loads_for_ports(br#"{"a": {"x": "\ud83d"}}"#).unwrap_or_default();
        assert!(super::unsendable(&half, false));
    }

    use super::*;
    use crate::python_api::{Floats, render};

    #[test]
    fn a_document_dict_shaped_like_a_marker_stays_a_dict_for_the_ports() {
        let raw = br#"{"a": {"$int": {"k": "v"}}, "b": {"$utf16": [104]}, "c": 12345678901234567890123}"#;
        let v = loads_for_ports(raw).unwrap();
        assert_eq!(v["a"], json!({ "$object": { "$int": { "k": "v" } } }));
        assert_eq!(v["b"], json!({ "$object": { "$utf16": [104] } }));
        assert_eq!(v["c"], json!({ "$int": "12345678901234567890123" }));
        assert_eq!(
            dumps(&v),
            r#"{"a": {"$int": {"k": "v"}}, "b": {"$utf16": [104]}, "c": 12345678901234567890123}"#
        );
        let fast = loads_for_ports(br#"{"x": {"$num": "NaN"}}"#).unwrap();
        assert_eq!(fast["x"], json!({ "$object": { "$num": "NaN" } }));
        assert_eq!(dumps(&fast), r#"{"x": {"$num": "NaN"}}"#);
    }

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

    #[test]
    fn writes_what_json_dumps_writes() {
        // python: json.dumps of the same document
        let doc = r#"{"é\ud83d": ["\u007f\"\\/\n\b", 1e-05, 1e+16, NaN, -Infinity, 100000000000000000000, -0.0], "x": {"a": null, "b": [true, {}, []]}, "s": "\ud800 😀"}"#;
        let read = loads(doc.replace(r"\ud83d", "").as_bytes()).unwrap_or_default();
        assert_eq!(
            dumps(&read),
            r#"{"\u00e9": ["\u007f\"\\/\n\b", 1e-05, 1e+16, NaN, -Infinity, 100000000000000000000, -0.0], "x": {"a": null, "b": [true, {}, []]}, "s": "\ud800 \ud83d\ude00"}"#
        );
    }
}
