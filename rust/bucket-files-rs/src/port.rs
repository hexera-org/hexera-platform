//! The Rust port of `src/meshpipeline/engines/bucket_files.py`'s `object_key`: where a kept file
//! lives in the bucket. Every other export reads or writes the workspace or the bucket and stays
//! in Python.
//!
//! Arguments arrive in the recording encoding, so a name holding a lone surrogate (a file name
//! that is not UTF-8, read with `surrogateescape`) crosses as `$utf16` and comes back the same.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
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

/// A Python `str` as code points: it may hold a lone surrogate.
type Text = Vec<u32>;

fn points(s: &str) -> Text {
    s.chars().map(u32::from).collect()
}

/// The `str` value of code points: a plain string, or the `$utf16` (`$codepoints` where a high
/// surrogate comes right before a low one) marker for one that holds a lone surrogate.
fn str_value(p: Text) -> Value {
    if let Some(s) = p
        .iter()
        .map(|&u| char::from_u32(u))
        .collect::<Option<String>>()
    {
        return Value::String(s);
    }
    let units = |w: &[u32]| {
        w.iter()
            .map(|&u| u16::try_from(u).unwrap_or_default())
            .collect::<Vec<_>>()
    };
    let high_low = |w: &[u32]| matches!(char::decode_utf16(units(w)).next(), Some(Ok(c)) if c.len_utf16() == 2);
    if p.windows(2).any(high_low) {
        return json!({ "$codepoints": p });
    }
    let mut units: Vec<u16> = Vec::new();
    for u in p {
        match char::from_u32(u) {
            Some(c) => units.extend(c.encode_utf16(&mut [0; 2]).iter()),
            None => units.extend(u16::try_from(u).ok()),
        }
    }
    json!({ "$utf16": units })
}

/// `format(v, "")` inside an f-string, as code points: a `str` as itself, a path as its text,
/// anything else as `str(v)`.
fn formatted(v: &Value) -> Text {
    if let Some(points) = text(v) {
        return points;
    }
    match marker(v) {
        None => match v
            .as_object()
            .and_then(|m| m.get("$path"))
            .filter(|_| v.as_object().is_some_and(|m| m.len() == 1))
        {
            Some(p) => text(p).unwrap_or_else(|| points(&repr(p))),
            None => points(&repr(v)),
        },
        Some(_) => points(&repr(v)),
    }
}

/// Port of `object_key` (`src/meshpipeline/engines/bucket_files.py:140`): beside the run's output
/// archive, under this mesher run's own token, under the file's own name.
pub fn object_key(output_key: Value, rel: Value, run: Value) -> Result<Value, String> {
    let mut key = formatted(&output_key);
    key.extend(points(".kept/"));
    key.extend(formatted(&run));
    key.push(u32::from('/'));
    key.extend(formatted(&rel));
    key.extend(points(".gz"));
    Ok(str_value(key))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn beside_the_output_archive() {
        let key = object_key(json!("jobs/j1/out.tar.gz"), json!("case.inp"), json!("r7"));
        assert_eq!(
            key.unwrap(),
            json!("jobs/j1/out.tar.gz.kept/r7/case.inp.gz")
        );
        let odd = object_key(json!(1), json!(null), json!({"$utf16": [55296]}));
        assert_eq!(
            odd.unwrap(),
            json!({"$utf16": [49, 46, 107, 101, 112, 116, 47, 55296, 47, 78, 111, 110, 101, 46, 103, 122]})
        );
    }
}
