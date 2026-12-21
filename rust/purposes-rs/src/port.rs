//! The Rust port of `src/meshpipeline/engines/purposes.py`: purpose lookups and the input kinds a
//! geometry satisfies. `PURPOSES` is generated into `port/tables.rs` by
//! `rust/tools/gen_engine_specs.py`. The functions that read an `EngineSpec` stay in Python.
//!
//! Values arrive in the recording encoding: plain JSON plus `$int`, `$num`, `$tuple`, `$set` and
//! `$object` (a dict whose one key reads as a marker).

#![forbid(unsafe_code)]

mod tables;

use serde_json::{Map, Value, json};
use tables::{FLUID_BOUNDARY_KINDS, PURPOSES};
use unicode_general_category::{GeneralCategory as G, get_general_category as category};

/// `repr(s)` for a `str` given as code points (a lone surrogate is one too); `str.isprintable`
/// decides what is escaped.
fn repr_str(points: &[u32]) -> String {
    use G::{Control, Format, LineSeparator, ParagraphSeparator, PrivateUse, SpaceSeparator};
    use G::{Surrogate, Unassigned};
    let has = |c: char| points.contains(&(c as u32));
    let q = ['\'', '"'][usize::from(has('\'') && !has('"'))];
    let mut out = String::from(q);
    for &u in points {
        let Some(c) = char::from_u32(u) else {
            out.push_str(&format!("\\u{u:04x}"));
            continue;
        };
        let cat = category(c);
        let hidden = matches!(cat, Control | Format | Surrogate | PrivateUse | Unassigned)
            || matches!(cat, LineSeparator | ParagraphSeparator | SpaceSeparator) && c != ' ';
        match c {
            '\\' | '\n' | '\r' | '\t' => out.extend(c.escape_default()),
            _ if c == q => out.extend(['\\', c]),
            _ if !hidden => out.push(c),
            _ if u < 0x100 => out.push_str(&format!("\\x{u:02x}")),
            _ if u < 0x10000 => out.push_str(&format!("\\u{u:04x}")),
            _ => out.push_str(&format!("\\U{u:08x}")),
        }
    }
    out.push(q);
    out
}

/// `repr(s)` for a Rust `str`.
fn repr_text(s: &str) -> String {
    repr_str(&s.chars().map(u32::from).collect::<Vec<_>>())
}

/// `repr(b)` for `bytes`.
fn repr_bytes(b: &[u8]) -> String {
    let q = if b.contains(&b'\'') && !b.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let body: String = b
        .iter()
        .map(|&x| match char::from(x) {
            c @ ('\\' | '\n' | '\r' | '\t') => c.escape_default().to_string(),
            c if c == q => format!("\\{c}"),
            c @ ' '..='~' => c.to_string(),
            _ => format!("\\x{x:02x}"),
        })
        .collect();
    format!("b{q}{body}{q}")
}

/// `repr(x)` for a finite `float`: shortest round-trip digits, fixed notation for decimal
/// exponents -4..16.
fn repr_float(x: f64) -> String {
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{x:.n$e}");
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    if !(-4..16).contains(&exp) {
        return format!("{mant}e{}{:02}", if exp < 0 { '-' } else { '+' }, exp.abs());
    }
    let sign = if x.is_sign_negative() { "-" } else { "" };
    let digits = mant.replace(['-', '.'], "");
    let point = usize::try_from(exp + 1).unwrap_or(0);
    let body = match usize::try_from(-exp - 1) {
        Ok(zeros) => format!("0.{}{digits}", "0".repeat(zeros)),
        Err(_) if digits.len() <= point => format!("{digits:0<point$}.0"),
        Err(_) => format!("{}.{}", &digits[..point], &digits[point..]),
    };
    format!("{sign}{body}")
}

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

/// `type(v).__name__`.
fn type_name(v: &Value) -> &'static str {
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

/// `repr(v)`.
fn repr(v: &Value) -> String {
    let join = |a: &[Value]| a.iter().map(repr).collect::<Vec<_>>().join(", ");
    if let Some(points) = text(v) {
        return repr_str(&points);
    }
    if let Some(b) = bytes(v) {
        return repr_bytes(&b);
    }
    match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) if a.len() == 1 => format!("({},)", repr(&a[0])),
        (Some(("$tuple", Value::Array(a))), _) => format!("({})", join(a)),
        (Some(("$set", Value::Array(a))), _) if a.is_empty() => "set()".into(),
        (Some(("$set", Value::Array(a))), _) => format!("{{{}}}", join(a)),
        (Some(("$int", Value::String(digits))), _) => digits.clone(),
        (Some(("$num", Value::String(n))), _) => match n.as_str() {
            "NaN" => "nan".into(),
            "-0" => "-0.0".into(),
            _ => n.replace("Infinity", "inf"),
        },
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        (_, Value::Number(n)) if n.is_f64() => repr_float(n.as_f64().unwrap_or(f64::NAN)),
        (_, Value::Number(n)) => n.to_string(),
        (_, Value::Array(a)) => format!("[{}]", join(a)),
        _ => {
            let pairs = dict(v).unwrap_or_default();
            let shown: Vec<String> = pairs
                .iter()
                .map(|(k, x)| format!("{}: {}", repr(k), repr(x)))
                .collect();
            format!("{{{}}}", shown.join(", "))
        }
    }
}

/// One code point of a `str` as a one-character `str` value.
fn point_value(u: u32) -> Value {
    char::from_u32(u).map_or_else(|| json!({ "$utf16": [u] }), |c| Value::String(c.into()))
}

/// `iter(v)`: list, tuple and set items, dict keys, the characters of a `str`, the ints of `bytes`.
fn iterate(v: &Value) -> Result<Vec<Value>, String> {
    if let Some(a) = items(v) {
        return Ok(a.clone());
    }
    if let Some(points) = text(v) {
        return Ok(points.into_iter().map(point_value).collect());
    }
    if let Some(b) = bytes(v) {
        return Ok(b.into_iter().map(Value::from).collect());
    }
    match dict(v) {
        Some(pairs) => Ok(pairs.into_iter().map(|(k, _)| k).collect()),
        None => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(v)
        )),
    }
}

/// Why `k` cannot be a dict key (`unhashable type: 'list'`), if it cannot. (A `frozenset` crosses
/// as a set too, and is refused here as one.)
fn unhashable(k: &Value) -> Option<&'static str> {
    match (marker(k).map(|m| m.0), k) {
        (Some("$tuple"), _) => items(k)?.iter().find_map(unhashable),
        (Some("$set"), _) => Some("set"),
        (None, Value::Array(_)) => Some("list"),
        _ => dict(k).map(|_| "dict"),
    }
}

type Purpose = (
    &'static str,
    &'static [&'static str],
    &'static str,
    &'static str,
);

/// `PURPOSES[key]` for a key of any type: `KeyError` for one it does not hold, `TypeError` for
/// one that cannot be a dict key.
fn purpose(key: &Value) -> Result<&'static Purpose, String> {
    if let Some(kind) = unhashable(key) {
        return Err(format!("TypeError: unhashable type: '{kind}'"));
    }
    let found = PURPOSES.iter().find(|p| key.as_str() == Some(p.0));
    found.ok_or_else(|| format!("KeyError: {}", repr(key)))
}

fn known(key: &str) -> Option<&'static Purpose> {
    PURPOSES.iter().find(|p| p.0 == key)
}

/// Port of `purpose_label` (`src/meshpipeline/engines/purposes.py:113`).
pub fn purpose_label(key: String) -> Result<String, String> {
    display_names_rs::port::display_name("purpose".into(), key)
}

/// Port of `input_kind_label` (`src/meshpipeline/engines/purposes.py:118`).
pub fn input_kind_label(key: String) -> Result<String, String> {
    display_names_rs::port::display_name("input_kind".into(), key)
}

/// Port of `purpose_keys` (`src/meshpipeline/engines/purposes.py:123`).
pub fn purpose_keys() -> Result<Value, String> {
    Ok(json!({"$tuple": PURPOSES.iter().map(|p| p.0).collect::<Vec<_>>()}))
}

/// Port of `roles_for_purposes` (`src/meshpipeline/engines/purposes.py:127`).
pub fn roles_for_purposes(keys: Value) -> Result<Value, String> {
    let mut seen: Vec<&str> = Vec::new();
    for k in iterate(&keys)? {
        for r in purpose(&k)?.1 {
            if !seen.contains(r) {
                seen.push(r);
            }
        }
    }
    Ok(json!({ "$tuple": seen }))
}

/// Port of `flow_topology` (`src/meshpipeline/engines/purposes.py:148`).
pub fn flow_topology(purpose_key: String) -> Result<String, String> {
    let p = known(&purpose_key).ok_or_else(|| format!("KeyError: {}", repr_text(&purpose_key)))?;
    Ok(p.2.to_owned())
}

/// Port of `topology_of` (`src/meshpipeline/engines/purposes.py:152`).
pub fn topology_of(purpose_key: String) -> Result<String, String> {
    Ok(known(&purpose_key).map_or("", |p| p.2).to_owned())
}

/// Port of `flow_kind_of` (`src/meshpipeline/engines/purposes.py:156`).
pub fn flow_kind_of(purpose_key: String) -> Result<String, String> {
    Ok(known(&purpose_key).map_or("", |p| p.3).to_owned())
}

/// `item in container` for a `str` item.
fn contains(container: &Value, item: &str) -> Result<bool, String> {
    if let Some(a) = items(container) {
        return Ok(a.iter().any(|x| x.as_str() == Some(item)));
    }
    if let Some(hay) = text(container) {
        let needle: Vec<u32> = item.chars().map(u32::from).collect();
        return Ok(hay
            .windows(needle.len().max(1))
            .any(|w| w == needle.as_slice()));
    }
    if bytes(container).is_some() {
        return Err("TypeError: a bytes-like object is required, not 'str'".into());
    }
    match dict(container) {
        Some(pairs) => Ok(pairs.iter().any(|(k, _)| k.as_str() == Some(item))),
        None => Err(format!(
            "TypeError: argument of type '{}' is not iterable",
            type_name(container)
        )),
    }
}

/// Port of `kinds_admitted_as` (`src/meshpipeline/engines/purposes.py:166`).
pub fn kinds_admitted_as(
    input_kind: Option<String>,
    required_mesh_kinds: Value,
    topology: String,
    form: String,
) -> Result<Value, String> {
    let Some(kind) = input_kind else {
        return Ok(json!({"$tuple": []}));
    };
    let fluid = || contains(&required_mesh_kinds, "fluid-volume");
    if form == "surface"
        && topology == "internal"
        && fluid()?
        && FLUID_BOUNDARY_KINDS.contains(&kind.as_str())
    {
        return Ok(json!({ "$tuple": FLUID_BOUNDARY_KINDS }));
    }
    if kind == "solid-body" && fluid()? {
        return Ok(json!({"$tuple": ["solid-body", "body-surface"]}));
    }
    Ok(json!({ "$tuple": [kind] }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_semantics() {
        assert_eq!(
            repr(&json!([{"$tuple": [1]}, {"$num": "-0"}, 1e16, "it's"])),
            r#"[(1,), -0.0, 1e+16, "it's"]"#
        );
        let err = contains(&json!(3), "x").unwrap_err();
        assert_eq!(err, "TypeError: argument of type 'int' is not iterable");
        assert_eq!(
            purpose(&json!(["a"])).unwrap_err(),
            "TypeError: unhashable type: 'list'"
        );
    }
}
