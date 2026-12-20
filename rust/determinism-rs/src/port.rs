//! The Rust port of `src/meshpipeline/engines/determinism.py`'s `comparable`: what differs between
//! two reproducibility stamps. The rest of the module reads the environment, the container's
//! cgroup files, the attempt's workspace or this process's run record, and stays in Python.
//!
//! Values arrive in the recording encoding: plain JSON plus `$int`, `$num`, `$tuple`, `$set`,
//! `$bytes`, `$dict`, `$utf16`/`$codepoints` and `$object`.

#![forbid(unsafe_code)]

use serde_json::{Map, Value};

/// The marker name and payload of a one-key marker object this module reads.
fn marker(v: &Value) -> Option<(&str, &Value)> {
    const NAMES: [&str; 9] = [
        "$bytes",
        "$codepoints",
        "$dict",
        "$int",
        "$num",
        "$object",
        "$set",
        "$tuple",
        "$utf16",
    ];
    let (k, inner) = v.as_object().filter(|m| m.len() == 1)?.iter().next()?;
    NAMES.contains(&k.as_str()).then_some((k.as_str(), inner))
}

/// The ints of a marker's array payload (`$bytes`, `$utf16`, `$codepoints`).
fn ints(inner: &Value) -> Vec<u32> {
    let all = inner.as_array().into_iter().flatten();
    all.filter_map(|x| u32::try_from(x.as_u64()?).ok())
        .collect()
}

/// A `str` as code points: a plain string, or a `$utf16` / `$codepoints` one holding a lone
/// surrogate.
fn text(v: &Value) -> Option<Vec<u32>> {
    match (marker(v), v) {
        (Some(("$utf16", inner)), _) => {
            let units: Vec<u16> = ints(inner)
                .into_iter()
                .filter_map(|u| u16::try_from(u).ok())
                .collect();
            let decoded = char::decode_utf16(units);
            Some(
                decoded
                    .map(|c| c.map_or_else(|e| u32::from(e.unpaired_surrogate()), u32::from))
                    .collect(),
            )
        }
        (Some(("$codepoints", inner)), _) => Some(ints(inner)),
        (None, Value::String(s)) => Some(s.chars().map(u32::from).collect()),
        _ => None,
    }
}

/// A `bytes` value's bytes.
fn bytes(v: &Value) -> Option<Vec<u8>> {
    let (_, inner) = marker(v).filter(|m| m.0 == "$bytes")?;
    Some(
        ints(inner)
            .into_iter()
            .filter_map(|x| u8::try_from(x).ok())
            .collect(),
    )
}

/// A `dict`'s items: a plain object, the one an `$object` marker holds, or `$dict` pairs.
fn dict<'a>(v: &'a Value) -> Option<Vec<(Value, &'a Value)>> {
    if opaque(v).is_some() {
        return None;
    }
    let plain = |m: &'a Map<String, Value>| {
        m.iter()
            .map(|(k, x)| (Value::String(k.clone()), x))
            .collect()
    };
    match (marker(v), v) {
        (Some(("$object", Value::Object(m))), _) | (None, Value::Object(m)) => Some(plain(m)),
        (Some(("$dict", Value::Array(pairs))), _) => Some(
            pairs
                .iter()
                .filter_map(|kv| match kv.as_array()?.as_slice() {
                    [k, x] => Some((k.clone(), x)),
                    _ => None,
                })
                .collect(),
        ),
        _ => None,
    }
}

/// The items of a list, tuple or set.
fn items(v: &Value) -> Option<&Vec<Value>> {
    match (marker(v), v) {
        (Some(("$tuple" | "$set", Value::Array(a))), _) | (None, Value::Array(a)) => Some(a),
        _ => None,
    }
}

/// The class name of a value that crosses as an object rather than as data: an instance
/// (`{"$object": name, "attrs": ...}`) or a path (`$path`).
fn opaque(v: &Value) -> Option<String> {
    let m = v.as_object()?;
    match (m.len(), m.get("$object"), m.get("attrs"), m.get("$path")) {
        (2, Some(Value::String(name)), Some(_), _) => {
            Some(name.rsplit('.').next().unwrap_or(name).to_owned())
        }
        (1, .., Some(_)) => Some("PosixPath".to_owned()),
        _ => None,
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> String {
    opaque(v).unwrap_or_else(|| builtin_name(v).to_owned())
}

/// `type(v).__name__` for a built-in value.
fn builtin_name(v: &Value) -> &'static str {
    match (marker(v).map(|m| m.0), v) {
        (Some("$tuple"), _) => "tuple",
        (Some("$set"), _) => "set",
        (Some("$bytes"), _) => "bytes",
        (Some("$int"), _) => "int",
        (Some("$num"), _) => "float",
        (Some("$utf16" | "$codepoints"), _) | (None, Value::String(_)) => "str",
        (None, Value::Number(n)) if n.is_f64() => "float",
        (None, Value::Number(_)) => "int",
        (None, Value::Null) => "NoneType",
        (None, Value::Bool(_)) => "bool",
        (None, Value::Array(_)) => "list",
        _ => "dict",
    }
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
    if opaque(v).is_some() {
        return true;
    }
    if let Some(points) = text(v) {
        return !points.is_empty();
    }
    match (marker(v), v) {
        (Some(("$num", n)), _) => *n != "-0",
        (Some(("$int", _)), _) => true,
        (Some(("$bytes", inner)), _) => !ints(inner).is_empty(),
        (_, Value::Null) => false,
        (_, Value::Bool(b)) => *b,
        (_, Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        _ => items(v).map_or_else(|| dict(v).is_some_and(|d| !d.is_empty()), |a| !a.is_empty()),
    }
}

/// A number's value for `==` and `<` (`bool` counts as an int).
fn number(v: &Value) -> Option<f64> {
    match (marker(v), v) {
        (Some(("$int", Value::String(d))), _) => d.parse().ok(),
        (Some(("$num", Value::String(n))), _) => Some(if n == "-0" {
            -0.0
        } else {
            n.replace("Infinity", "inf").parse().ok()?
        }),
        (None, Value::Bool(b)) => Some(f64::from(u8::from(*b))),
        (None, Value::Number(n)) => n.as_f64(),
        _ => None,
    }
}

/// An int's decimal digits: a JSON integer, a bool, or `$int`.
fn int_digits(v: &Value) -> Option<String> {
    match (marker(v), v) {
        (Some(("$int", Value::String(d))), _) => Some(d.clone()),
        (None, Value::Bool(b)) => Some(u8::from(*b).to_string()),
        (None, Value::Number(n)) if !n.is_f64() => Some(n.to_string()),
        _ => None,
    }
}

/// A float's value: a JSON float or `$num`.
fn float_of(v: &Value) -> Option<f64> {
    match (marker(v), v) {
        (Some(("$num", _)), _) => number(v),
        (None, Value::Number(n)) if n.is_f64() => n.as_f64(),
        _ => None,
    }
}

/// `int == float`, exactly.
fn int_eq_float(digits: &str, f: f64) -> bool {
    f.fract() == 0.0 && (format!("{f:.0}") == digits || f == 0.0 && digits == "0")
}

/// `a == b` with Python's equality: ints and floats compare exactly by value, a list never
/// equals a tuple, dicts and sets compare without order. `nested`: inside a container, where
/// CPython takes an identical object as equal; every NaN that crosses (and every one `json.loads`
/// reads) is the one `float('nan')` object, so a NaN there equals a NaN.
fn py_eq(a: &Value, b: &Value, nested: bool) -> bool {
    // two paths compare by their text; an instance is taken as equal to nothing (the default
    // `__eq__` is identity, and one object cannot cross twice)
    match (opaque(a), opaque(b)) {
        (Some(x), Some(y)) if x == "PosixPath" && y == x => return a == b,
        (Some(_), _) | (_, Some(_)) => return false,
        _ => {}
    }
    match (int_digits(a), int_digits(b), float_of(a), float_of(b)) {
        (Some(x), Some(y), ..) => return x == y,
        (Some(d), _, _, Some(f)) | (_, Some(d), Some(f), _) => return int_eq_float(&d, f),
        (.., Some(x), Some(y)) => return x == y || nested && x.is_nan() && y.is_nan(),
        (Some(_), ..) | (_, Some(_), ..) | (_, _, Some(_), _) | (.., Some(_)) => return false,
        _ => {}
    }
    fn kind(v: &Value) -> Option<&str> {
        marker(v).map(|m| m.0)
    }
    let same_items = |x: &[Value], y: &[Value]| {
        x.len() == y.len() && x.iter().zip(y).all(|(p, q)| py_eq(p, q, true))
    };
    match (kind(a), items(a), kind(b), items(b)) {
        (Some("$set"), Some(x), Some("$set"), Some(y)) => {
            return x.len() == y.len() && x.iter().all(|p| y.iter().any(|q| py_eq(p, q, true)));
        }
        (ka, Some(x), kb, Some(y)) if ka == kb => return same_items(x, y),
        (_, Some(_), _, _) | (_, _, _, Some(_)) => return false,
        _ => {}
    }
    if let (Some(x), Some(y)) = (dict(a), dict(b)) {
        let found = |k: &Value, v: &Value| {
            y.iter()
                .any(|(k2, v2)| py_eq(k, k2, true) && py_eq(v, v2, true))
        };
        return x.len() == y.len() && x.iter().all(|(k, v)| found(k, v));
    }
    match (text(a), text(b), bytes(a), bytes(b)) {
        (Some(x), Some(y), ..) => x == y,
        (.., Some(x), Some(y)) => x == y,
        _ => a.is_null() && b.is_null(),
    }
}

/// `m.get(key)` on a value that must be a dict.
fn get<'a>(m: &'a Value, key: &str, null: &'a Value) -> Result<&'a Value, String> {
    let d = dict(m).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(m)
        )
    })?;
    Ok(d.into_iter()
        .find(|(k, _)| text(k) == Some(key.chars().map(u32::from).collect()))
        .map_or(null, |(_, v)| v))
}

/// `x or {}`.
fn or_empty(x: &Value) -> Value {
    if truthy(x) {
        x.clone()
    } else {
        Value::Object(Map::new())
    }
}

/// `{k: (v or {}).get("value") for k, v in (stamp.get("settings") or {}).items()}`.
fn settings(stamp: &Value) -> Result<Vec<(Value, Value)>, String> {
    let null = Value::Null;
    let all = or_empty(get(stamp, "settings", &null)?);
    let pairs = dict(&all).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            type_name(&all)
        )
    })?;
    let mut out: Vec<(Value, Value)> = Vec::new();
    for (k, v) in pairs {
        let value = get(&or_empty(v), "value", &null)?.clone();
        out.push((k, value));
    }
    Ok(out)
}

/// Port of `comparable` (`src/meshpipeline/engines/determinism.py:600`).
pub fn comparable(a: Value, b: Value) -> Result<Vec<String>, String> {
    let null = Value::Null;
    let mut diffs = Vec::new();
    for key in [
        "engine",
        "deterministic",
        "inputs",
        "tools",
        "threads",
        "pinned",
    ] {
        let (x, y) = (
            or_empty(get(&a, key, &null)?),
            or_empty(get(&b, key, &null)?),
        );
        if !py_eq(&x, &y, false) {
            diffs.push(key.to_owned());
        }
    }
    let (sa, sb) = (settings(&a)?, settings(&b)?);
    let as_dict = |pairs: Vec<(Value, Value)>| serde_json::json!({ "$dict": pairs.into_iter().map(|(k, v)| vec![k, v]).collect::<Vec<_>>() });
    if !py_eq(&as_dict(sa), &as_dict(sb), false) {
        diffs.push("settings".to_owned());
    }
    Ok(diffs)
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn python_equality() {
        assert!(py_eq(
            &json!({"a": [1, 2.0]}),
            &json!({"a": [true, 2]}),
            false
        ));
        assert!(!py_eq(&json!([1]), &json!({"$tuple": [1]}), false));
        assert!(!py_eq(
            &json!({"$num": "NaN"}),
            &json!({"$num": "NaN"}),
            false
        ));
        assert!(py_eq(
            &json!([{"$num": "NaN"}]),
            &json!([{"$num": "NaN"}]),
            false
        ));
        assert!(!py_eq(
            &json!(9_007_199_254_740_993_i64),
            &json!(9_007_199_254_740_992.0),
            false
        ));
        assert!(py_eq(
            &json!({"$set": [1, 2]}),
            &json!({"$set": [2, 1]}),
            false
        ));
    }
}
