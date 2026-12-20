//! The Rust port of `src/meshpipeline/application/version_service.py`.
//!
//! Values arrive in rust-anything's recording encoding (`serde_json::Value` plus `$` markers) and
//! are read into [`P`], a small model of the Python objects they stand for, so every helper can
//! answer what CPython 3.12 answers: truthiness, `str`/`repr`, `int()`, `dict()`, comparisons,
//! `float ** int`, `format(x, "g")`, `json.dumps(..., sort_keys=True, default=str)`.

#![forbid(unsafe_code)]

use num_bigint::BigInt;
use num_traits::{FromPrimitive, Signed, ToPrimitive, Zero};
use regex::Regex;
use serde_json::{Map, Value, json};
use std::cmp::Ordering;
use std::sync::LazyLock;

const VERSION_ERROR: &str = "meshpipeline.application.version_service.VersionError";
const OVERFLOW_34: &str = r#"{"$error":{"type":"OverflowError","message":"(34, 'Numerical result out of range')","args":[34,"Numerical result out of range"]}}"#;
const NEGATIVE_POWER: &str = "ZeroDivisionError: 0.0 cannot be raised to a negative power";
const FLOAT_DIV_ZERO: &str = "ZeroDivisionError: float division by zero";

/// `FIELDS`: the contract's fact keys with their label, unit and kind.
const FIELDS: [(&str, &str, &str); 15] = [
    ("base_size_mm", "Base size", "mm"),
    ("growth", "Growth", ""),
    ("layers", "Layers", ""),
    ("first_layer_mm", "First layer", "mm"),
    ("cells", "Cells", ""),
    ("nodes", "Nodes", ""),
    ("worst_shape", "Worst shape", ""),
    ("under_floor", "Under the floor", ""),
    ("size_min_mm", "Smallest size", "mm"),
    ("size_median_mm", "Median size", "mm"),
    ("size_max_mm", "Largest size", "mm"),
    ("layer_cover_pct", "Layer cover", "%"),
    ("y_plus_est_max", "y+ estimate, highest", ""),
    ("cad_gap_max_mm", "CAD gap, largest", "mm"),
    ("cells_across_min", "Cells across, fewest", ""),
];
const VOLUME_KEYS: [&str; 3] = ["mesh_volume_mm3", "domain_volume_mm3", "volume_mm3"];
const COUNT_KEYS: [&str; 5] = [
    "cells",
    "nodes",
    "under_floor",
    "layers",
    "cells_across_min",
];
const ROLES: [&str; 3] = ["coarse", "medium", "fine"];
const NOT_SHARED: [&str; 3] = ["count_target", "engine", "rework"];
const PLACES: [&str; 4] = ["where", "faces", "parts", "edges"];
const FIX_CARD: [(&str, &str, &str); 6] = [
    ("mesh_faces_as_one", "faces meshed as one", "places"),
    ("optimise", "a shape pass", ""),
    ("size", "a finer size", "places"),
    ("growth", "growth", ""),
    ("graded_size", "a graded size", "places"),
    ("small_features", "small features merged", ""),
];
/// The keys the recorder writes as markers: a dict with one of them as its only key crosses
/// under `$object`.
const MARKERS: [&str; 24] = [
    "$bytes",
    "$codepoints",
    "$complex",
    "$cycle",
    "$date",
    "$datetime",
    "$decimal",
    "$dict",
    "$float",
    "$fraction",
    "$int",
    "$num",
    "$numpy",
    "$object",
    "$path",
    "$range",
    "$repr",
    "$set",
    "$time",
    "$timedelta",
    "$tuple",
    "$undefined",
    "$utf16",
    "$uuid",
];

fn size_keys(op: &str) -> &'static [&'static str] {
    match op {
        "size" => &["size_mm"],
        "graded_size" => &["near_mm", "far_mm"],
        "domain" => &["far_cell_mm"],
        _ => &[],
    }
}

// ------------------------------------------------------------------------------- Python values

/// A Python object as the recording encodes it.
#[derive(Clone, Debug)]
enum P {
    Nil,
    Bool(bool),
    Int(BigInt),
    Float(f64),
    Str(String),
    List(Vec<P>),
    Tuple(Vec<P>),
    Set(Vec<P>),
    Dict(Vec<(P, P)>),
    /// An instance (a pydantic model, a namespace): its class name and attributes.
    Obj(String, Vec<(P, P)>),
    Other(Value),
}

static NIL: P = P::Nil;

/// A dict's items, in order.
type Pairs = Vec<(P, P)>;

fn s(text: &str) -> P {
    P::Str(text.to_string())
}

fn from_value(v: Value) -> P {
    match v {
        Value::Null => P::Nil,
        Value::Bool(b) => P::Bool(b),
        Value::Number(n) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => P::Int(i.into()),
            (_, Some(u)) => P::Int(u.into()),
            _ => P::Float(n.as_f64().unwrap_or(f64::NAN)),
        },
        Value::String(text) => P::Str(text),
        Value::Array(a) => P::List(a.into_iter().map(from_value).collect()),
        Value::Object(m) => from_object(m),
    }
}

fn from_object(mut m: Map<String, Value>) -> P {
    if m.len() == 2 && m.contains_key("$object") && m.contains_key("attrs") {
        let name = m["$object"].as_str().unwrap_or("object").to_string();
        return match from_value(m.remove("attrs").unwrap_or(Value::Null)) {
            P::Dict(attrs) => P::Obj(name, attrs),
            _ => P::Other(Value::Object(m)),
        };
    }
    if m.len() == 2 && m.contains_key("$repr") && m.contains_key("text") {
        return P::Other(Value::Object(m));
    }
    // pyconv sends a dict as a marker only when it is shaped like one: other `$` keys are data.
    let only = (m.len() == 1).then(|| m.keys().next().cloned()).flatten();
    let Some(key) = only.filter(|k| MARKERS.contains(&k.as_str())) else {
        return P::Dict(
            m.into_iter()
                .map(|(k, x)| (P::Str(k), from_value(x)))
                .collect(),
        );
    };
    let inner = m.remove(&key).unwrap_or(Value::Null);
    let items = |inner: Value| match inner {
        Value::Array(a) => a.into_iter().map(from_value).collect(),
        _ => Vec::new(),
    };
    match (key.as_str(), inner) {
        ("$tuple", inner) => P::Tuple(items(inner)),
        ("$set", inner) => P::Set(items(inner)),
        ("$object", Value::Object(o)) => P::Dict(
            o.into_iter()
                .map(|(k, x)| (P::Str(k), from_value(x)))
                .collect(),
        ),
        ("$dict", inner) => P::Dict(
            items(inner)
                .into_iter()
                .filter_map(|kv| match kv {
                    P::List(pair) => <[P; 2]>::try_from(pair).ok().map(|[k, x]| (k, x)),
                    _ => None,
                })
                .collect(),
        ),
        ("$int", Value::String(d)) => d
            .parse::<BigInt>()
            .map_or_else(|_| P::Other(json!({"$int": d})), P::Int),
        ("$num", Value::String(n)) => P::Float(match n.as_str() {
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            "-0" => -0.0,
            _ => f64::NAN,
        }),
        (_, inner) => P::Other(Value::Object(Map::from_iter([(key, inner)]))),
    }
}

fn float_value(x: f64) -> Value {
    if x.is_nan() {
        json!({"$num": "NaN"})
    } else if x.is_infinite() {
        json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }})
    } else if x == 0.0 && x.is_sign_negative() {
        json!({"$num": "-0"})
    } else {
        json!(x)
    }
}

fn int_value(i: &BigInt) -> Value {
    i.to_i64()
        .map_or_else(|| json!({"$int": i.to_string()}), Value::from)
}

fn to_value(p: &P) -> Value {
    let list = |a: &[P]| Value::Array(a.iter().map(to_value).collect());
    match p {
        P::Nil => Value::Null,
        P::Bool(b) => Value::Bool(*b),
        P::Int(i) => int_value(i),
        P::Float(x) => float_value(*x),
        P::Str(t) => Value::String(t.clone()),
        P::List(a) => list(a),
        P::Tuple(a) => json!({"$tuple": list(a)}),
        P::Set(a) => json!({"$set": list(a)}),
        P::Dict(d) if d.iter().all(|(k, _)| matches!(k, P::Str(_))) => {
            let m: Map<String, Value> = d
                .iter()
                .filter_map(|(k, x)| match k {
                    P::Str(k) => Some((k.clone(), to_value(x))),
                    _ => None,
                })
                .collect();
            let marker_shaped = match m.len() {
                1 => m.keys().all(|k| MARKERS.contains(&k.as_str())),
                2 => {
                    (m.contains_key("$object") && m.contains_key("attrs"))
                        || (m.contains_key("$repr") && m.contains_key("text"))
                }
                _ => false,
            };
            if marker_shaped {
                json!({"$object": m})
            } else {
                Value::Object(m)
            }
        }
        P::Dict(d) => {
            json!({"$dict": d.iter().map(|(k, x)| json!([to_value(k), to_value(x)])).collect::<Vec<_>>()})
        }
        P::Obj(name, attrs) => json!({"$object": name, "attrs": to_value(&P::Dict(attrs.clone()))}),
        P::Other(v) => v.clone(),
    }
}

fn dict_p<const N: usize>(pairs: [(&str, P); N]) -> P {
    P::Dict(pairs.into_iter().map(|(k, v)| (s(k), v)).collect())
}

fn marker(v: &Value) -> Option<&str> {
    v.as_object()
        .and_then(|m| m.keys().next())
        .map(String::as_str)
}

/// `type(v).__name__`.
fn type_name(v: &P) -> String {
    match v {
        P::Obj(name, _) => return name.clone(),
        P::Nil => "NoneType",
        P::Bool(_) => "bool",
        P::Int(_) => "int",
        P::Float(_) => "float",
        P::Str(_) => "str",
        P::List(_) => "list",
        P::Tuple(_) => "tuple",
        P::Set(_) => "set",
        P::Dict(_) => "dict",
        P::Other(o) => match marker(o) {
            Some("$bytes") => "bytes",
            Some("$path") => "PosixPath",
            Some("$utf16" | "$codepoints") => "str",
            Some("$int") => "int",
            _ => "object",
        },
        P::Obj(..) => "object",
    }
    .into()
}

/// The bytes of a `bytes` value.
fn bytes_of(v: &P) -> Option<Vec<u8>> {
    match v {
        P::Other(o) => match o.get("$bytes") {
            Some(Value::Array(b)) => Some(b.iter().filter_map(|x| u8::try_from(x.as_u64()?).ok()).collect()),
            _ => None,
        },
        _ => None,
    }
}

/// `_g(obj, key)`: a mapping's item or an object's attribute, `None` when it has neither.
fn attr<'a>(v: &'a P, key: &str) -> &'a P {
    match v {
        P::Dict(d) | P::Obj(_, d) => dget(d, key).unwrap_or(&NIL),
        _ => &NIL,
    }
}

/// `bool(v)`.
fn truthy(v: &P) -> bool {
    match v {
        P::Nil => false,
        P::Bool(b) => *b,
        P::Int(i) => !i.is_zero(),
        P::Float(x) => *x != 0.0,
        P::Str(t) => !t.is_empty(),
        P::List(a) | P::Tuple(a) | P::Set(a) => !a.is_empty(),
        P::Dict(d) => !d.is_empty(),
        P::Obj(..) => true,
        P::Other(o) => !matches!(o.get("$bytes"), Some(Value::Array(b)) if b.is_empty()),
    }
}

/// `v or default`.
fn or(v: &P, default: P) -> P {
    if truthy(v) { v.clone() } else { default }
}

fn no_attr(v: &P, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        type_name(v)
    )
}

fn dget<'a>(d: &'a [(P, P)], key: &str) -> Option<&'a P> {
    d.iter()
        .find(|(k, _)| matches!(k, P::Str(t) if t == key))
        .map(|(_, v)| v)
}

/// `d[key] = value`: a key equal to one already there keeps its place.
fn dset(d: &mut Vec<(P, P)>, key: P, value: P) {
    match d.iter_mut().find(|(k, _)| py_eq(k, &key)) {
        Some(slot) => slot.1 = value,
        None => d.push((key, value)),
    }
}

fn dpop(d: &mut Vec<(P, P)>, key: &str) -> Option<P> {
    let at = d
        .iter()
        .position(|(k, _)| matches!(k, P::Str(t) if t == key))?;
    Some(d.remove(at).1)
}

/// `v.get(key)`.
fn get<'a>(v: &'a P, key: &str) -> Result<&'a P, String> {
    match v {
        P::Dict(d) => Ok(dget(d, key).unwrap_or(&NIL)),
        _ => Err(no_attr(v, "get")),
    }
}

/// `v[key]` for a `str` key.
fn item<'a>(v: &'a P, key: &str) -> Result<&'a P, String> {
    match v {
        P::Dict(d) => dget(d, key).ok_or_else(|| format!("KeyError: {}", repr_str(key))),
        P::List(_) | P::Tuple(_) => Err(format!(
            "TypeError: {} indices must be integers or slices, not str",
            type_name(v)
        )),
        P::Str(_) => Err("TypeError: string indices must be integers, not 'str'".into()),
        _ => Err(format!(
            "TypeError: '{}' object is not subscriptable",
            type_name(v)
        )),
    }
}

/// `list(v)`.
fn iterate(v: &P) -> Result<Vec<P>, String> {
    match v {
        P::List(a) | P::Tuple(a) | P::Set(a) => Ok(a.clone()),
        P::Dict(d) => Ok(d.iter().map(|(k, _)| k.clone()).collect()),
        P::Str(t) => Ok(t.chars().map(|c| P::Str(c.to_string())).collect()),
        _ if bytes_of(v).is_some() => Ok(bytes_of(v)
            .unwrap_or_default()
            .into_iter()
            .map(|b| P::Int(b.into()))
            .collect()),
        _ => Err(format!(
            "TypeError: '{}' object is not iterable",
            type_name(v)
        )),
    }
}

fn hashable(v: &P) -> Result<(), String> {
    match v {
        P::List(_) | P::Dict(_) | P::Set(_) => {
            Err(format!("TypeError: unhashable type: '{}'", type_name(v)))
        }
        P::Tuple(a) => a.iter().try_for_each(hashable),
        _ => Ok(()),
    }
}

/// `text or "none"`.
fn or_none(text: String) -> String {
    if text.is_empty() { "none".into() } else { text }
}

/// `v or []`, iterated.
fn items_or_none(v: Value) -> Result<Vec<P>, String> {
    iterate(&or(&from_value(v), P::List(Vec::new())))
}

/// `dict(v)`.
fn dict_of(v: &P) -> Result<Vec<(P, P)>, String> {
    if let P::Dict(d) = v {
        return Ok(d.clone());
    }
    let mut out = Vec::new();
    for (i, element) in iterate(v)?.iter().enumerate() {
        let pair = iterate(element).map_err(|_| {
            format!(
                "TypeError: cannot convert dictionary update sequence element #{i} to a sequence"
            )
        })?;
        let [k, x] = <[P; 2]>::try_from(pair).map_err(|p| {
            format!(
                "ValueError: dictionary update sequence element #{i} has length {}; 2 is required",
                p.len()
            )
        })?;
        hashable(&k)?;
        dset(&mut out, k, x);
    }
    Ok(out)
}

/// `str(v)` (and `format(v, "")`).
fn to_str(v: &P) -> String {
    match v {
        P::Str(t) => t.clone(),
        P::Other(o) if marker(o) == Some("$path") => o["$path"].as_str().unwrap_or("").into(),
        _ => repr(v),
    }
}

/// `repr(v)`.
fn repr(v: &P) -> String {
    let seq = |a: &[P]| a.iter().map(repr).collect::<Vec<_>>().join(", ");
    match v {
        P::Nil => "None".into(),
        P::Bool(b) => if *b { "True" } else { "False" }.into(),
        P::Int(i) => i.to_string(),
        P::Float(x) => repr_float(*x),
        P::Str(t) => repr_str(t),
        P::List(a) => format!("[{}]", seq(a)),
        P::Tuple(a) if a.len() == 1 => format!("({},)", repr(&a[0])),
        P::Tuple(a) => format!("({})", seq(a)),
        P::Set(a) if a.is_empty() => "set()".into(),
        P::Set(a) => format!("{{{}}}", seq(a)),
        P::Dict(d) => {
            let body: Vec<String> = d
                .iter()
                .map(|(k, x)| format!("{}: {}", repr(k), repr(x)))
                .collect();
            format!("{{{}}}", body.join(", "))
        }
        P::Other(o) => match (marker(o), o.as_object().and_then(|m| m.values().next())) {
            (Some("$bytes"), Some(Value::Array(b))) => repr_bytes(
                &b.iter()
                    .filter_map(|x| u8::try_from(x.as_u64()?).ok())
                    .collect::<Vec<_>>(),
            ),
            (Some("$path"), Some(Value::String(p))) => format!("PosixPath({})", repr_str(p)),
            (Some("$int"), Some(Value::String(d))) => d.clone(),
            _ => o.to_string(),
        },
    }
}

/// `str.isprintable` for one character, as `repr` uses it.
fn is_printable(c: char) -> bool {
    let u = c as u32;
    !matches!(u,
        0x00..=0x1f | 0x7f..=0xa0 | 0xad | 0x600..=0x605 | 0x61c | 0x6dd | 0x70f | 0x890..=0x891
        | 0x8e2 | 0x1680 | 0x180e | 0x2000..=0x200f | 0x2028..=0x202f | 0x205f..=0x2064
        | 0x2066..=0x206f | 0x3000 | 0xe000..=0xf8ff | 0xfeff | 0xfff9..=0xfffb | 0x110bd | 0x110cd
        | 0x13430..=0x1343f | 0x1bca0..=0x1bca3 | 0x1d173..=0x1d17a | 0xe0001 | 0xe0020..=0xe007f
        | 0xf0000..=0x10ffff)
}

fn repr_str(t: &str) -> String {
    let quote = if t.contains('\'') && !t.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(quote);
    for c in t.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == quote => {
                out.push('\\');
                out.push(c);
            }
            c if is_printable(c) => out.push(c),
            c => out.push_str(&match c as u32 {
                u @ ..0x100 => format!("\\x{u:02x}"),
                u @ ..0x10000 => format!("\\u{u:04x}"),
                u => format!("\\U{u:08x}"),
            }),
        }
    }
    out.push(quote);
    out
}

fn repr_bytes(b: &[u8]) -> String {
    let quote = if b.contains(&b'\'') && !b.contains(&b'"') {
        b'"'
    } else {
        b'\''
    };
    let mut out = format!("b{}", char::from(quote));
    for &c in b {
        match c {
            b'\\' => out.push_str("\\\\"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            b'\t' => out.push_str("\\t"),
            c if c == quote => out.push_str(&format!("\\{}", char::from(c))),
            0x20..=0x7e => out.push(char::from(c)),
            c => out.push_str(&format!("\\x{c:02x}")),
        }
    }
    out.push(char::from(quote));
    out
}

/// `repr(x)` for a `float`.
fn repr_float(x: f64) -> String {
    if !x.is_finite() {
        return nonfinite(x);
    }
    if x == 0.0 {
        return if x.is_sign_negative() { "-0.0" } else { "0.0" }.into();
    }
    let sci = format!("{x:e}");
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let (sign, mant) = mant.strip_prefix('-').map_or(("", mant), |m| ("-", m));
    let digits: String = mant.chars().filter(char::is_ascii_digit).collect();
    if !(-4..16).contains(&exp) {
        let esign = if exp < 0 { '-' } else { '+' };
        return format!("{sign}{mant}e{esign}{:02}", exp.abs());
    }
    let point = usize::try_from(exp + 1).unwrap_or(0);
    let body = if exp < 0 {
        format!("0.{}{digits}", "0".repeat(exp.unsigned_abs() as usize - 1))
    } else if digits.len() <= point {
        format!("{digits}{}.0", "0".repeat(point - digits.len()))
    } else {
        format!("{}.{}", &digits[..point], &digits[point..])
    };
    format!("{sign}{body}")
}

// ---------------------------------------------------------------------------------- strings

/// `str.isspace` for one character.
fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

fn strip(t: &str) -> &str {
    t.trim_matches(is_space)
}

/// `str.casefold()`: a character's full case folding.
fn casefold(t: &str) -> String {
    t.chars()
        .map(|c| match c as u32 {
            0x131 | 0x13a0..=0x13f5 => c.to_string(),
            u @ 0xab70..=0xabbf => {
                char::from_u32(u - 0xab70 + 0x13a0).map_or_else(String::new, String::from)
            }
            u @ 0x13f8..=0x13fd => char::from_u32(u - 8).map_or_else(String::new, String::from),
            _ => {
                let mut folded = c.to_string();
                loop {
                    let next: String = folded
                        .chars()
                        .flat_map(char::to_uppercase)
                        .flat_map(char::to_lowercase)
                        .collect();
                    if next == folded {
                        break folded;
                    }
                    folded = next;
                }
            }
        })
        .collect()
}

/// A character's title case, as `str.capitalize` puts the first one.
fn title(c: char) -> String {
    let one = |u: u32| char::from_u32(u).map_or_else(String::new, String::from);
    let upper: Vec<char> = c.to_uppercase().collect();
    match c as u32 {
        0x149 => "\u{2bc}N".into(),
        u @ (0x1c4..=0x1cc | 0x1f1..=0x1f3) => one(u - (u - 0x1c4) % 3 + 1),
        0x10d0..=0x10ff | 0x1fbc | 0x1fcc | 0x1ffc => c.to_string(),
        u @ 0x1f80..=0x1faf => one(u | 8),
        u @ (0x1fb3 | 0x1fc3 | 0x1ff3) => one(u + 9),
        0x1fb0..=0x1fff if upper.len() > 1 && upper.last() == Some(&'\u{399}') => {
            let mut t: String = upper[..upper.len() - 1].iter().collect();
            t.push('\u{345}');
            t
        }
        _ => upper
            .iter()
            .take(1)
            .copied()
            .chain(upper.iter().skip(1).flat_map(|u| u.to_lowercase()))
            .collect(),
    }
}

/// `str.capitalize()`.
fn capitalize(t: &str) -> String {
    let Some(first) = t.chars().next() else {
        return String::new();
    };
    let rest: String = t
        .to_lowercase()
        .chars()
        .skip(first.to_lowercase().count())
        .collect();
    title(first) + &rest
}

/// `label(key)`.
fn label(key: &str) -> String {
    FIELDS.iter().find(|f| f.0 == key).map_or_else(
        || capitalize(strip(&key.replace('_', " "))),
        |f| f.1.to_string(),
    )
}

// ---------------------------------------------------------------------------------- numbers

fn nonfinite(x: f64) -> String {
    if x.is_nan() {
        "nan".into()
    } else if x > 0.0 {
        "inf".into()
    } else {
        "-inf".into()
    }
}

/// `f"{x:.{p}f}"`.
fn fmt_f(x: f64, p: usize) -> String {
    if x.is_nan() {
        "nan".into()
    } else {
        format!("{x:.p$}")
    }
}

/// `f"{x:,.0f}"` from `f"{x:.0f}"`: thousands separated by commas.
fn grouped(t: &str) -> String {
    let (sign, digits) = t.strip_prefix('-').map_or(("", t), |r| ("-", r));
    if !digits.bytes().all(|b| b.is_ascii_digit()) {
        return t.to_string();
    }
    let mut out = String::from(sign);
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

fn strip_fraction_zeros(t: &str) -> &str {
    if t.contains('.') {
        t.trim_end_matches('0').trim_end_matches('.')
    } else {
        t
    }
}

/// `f"{x:.{p}g}"`.
fn fmt_g(x: f64, p: usize) -> String {
    if !x.is_finite() {
        return nonfinite(x);
    }
    if x == 0.0 {
        return if x.is_sign_negative() { "-0" } else { "0" }.into();
    }
    let p = p.max(1);
    let sci = format!("{:.*e}", p - 1, x);
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i64 = exp.parse().unwrap_or(0);
    if exp < -4 || exp >= p as i64 {
        let esign = if exp < 0 { '-' } else { '+' };
        format!("{}e{esign}{:02}", strip_fraction_zeros(mant), exp.abs())
    } else {
        let decimals = usize::try_from(p as i64 - 1 - exp).unwrap_or(0);
        strip_fraction_zeros(&format!("{x:.decimals$}")).to_string()
    }
}

/// `float(i)` for an `int`.
fn int_float(i: &BigInt) -> Result<f64, String> {
    let x = i.to_i64().map_or_else(
        || i.to_string().parse().unwrap_or(f64::INFINITY),
        |v| v as f64,
    );
    if x.is_finite() {
        Ok(x)
    } else {
        Err("OverflowError: int too large to convert to float".into())
    }
}

/// `float(v)` for an `int`, `bool` or `float`; `None` for anything else.
fn as_float(v: &P) -> Result<Option<f64>, String> {
    Ok(match v {
        P::Bool(b) => Some(f64::from(u8::from(*b))),
        P::Int(i) => Some(int_float(i)?),
        P::Float(x) => Some(*x),
        _ => None,
    })
}

/// `_num(value)`: a finite number as a float, else `None`.
fn num(v: &P) -> Result<Option<f64>, String> {
    match v {
        P::Bool(_) => Ok(None),
        _ => Ok(as_float(v)?.filter(|x| x.is_finite())),
    }
}

fn is_number(v: &P) -> bool {
    matches!(v, P::Int(_) | P::Float(_))
}

/// `int(x)` of an integral float.
fn float_int(x: f64) -> Result<BigInt, String> {
    if x.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".into());
    }
    BigInt::from_f64(x)
        .ok_or_else(|| "OverflowError: cannot convert float infinity to integer".into())
}

static DIGIT: LazyLock<Option<Regex>> = LazyLock::new(|| Regex::new(r"^\d$").ok());
static NUMBER: LazyLock<Option<Regex>> = LazyLock::new(|| {
    Regex::new(r"^[\s\x1c-\x1f]*[vV]?[\s\x1c-\x1f]*(\d{1,4})\.(\d{1,4})[\s\x1c-\x1f]*$").ok()
});

/// Whether `re`'s `\d` (Unicode `Nd`) takes this character.
fn is_digit(c: char) -> bool {
    DIGIT
        .as_ref()
        .is_some_and(|re| re.is_match(c.encode_utf8(&mut [0; 4])))
}

/// The value of an `Nd` digit: they come in runs of ten from zero.
fn digit_value(c: char) -> u32 {
    let mut u = c as u32;
    let mut run = 0;
    while u > 0 && char::from_u32(u - 1).is_some_and(is_digit) {
        u -= 1;
        run += 1;
    }
    run % 10
}

/// `int(text)`: Python whitespace around, a sign, `Nd` digits with single `_` between them.
fn parse_int(text: &str) -> Option<BigInt> {
    let t = strip(text);
    let (negative, body) = match t.chars().next() {
        Some('-') => (true, &t[1..]),
        Some('+') => (false, &t[1..]),
        _ => (false, t),
    };
    let mut value = BigInt::zero();
    let mut last_digit = false;
    for c in body.chars() {
        if c == '_' && last_digit {
            last_digit = false;
        } else if is_digit(c) {
            value = value * 10 + digit_value(c);
            last_digit = true;
        } else {
            return None;
        }
    }
    last_digit.then(|| if negative { -value } else { value })
}

/// `int(v)`.
fn int_of(v: &P) -> Result<BigInt, String> {
    match v {
        P::Bool(b) => Ok(BigInt::from(u8::from(*b))),
        P::Int(i) => Ok(i.clone()),
        P::Float(x) => float_int(x.trunc()),
        P::Str(t) => parse_int(t).ok_or_else(|| {
            format!(
                "ValueError: invalid literal for int() with base 10: {}",
                repr_str(t)
            )
        }),
        _ => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `float ** float` with a real result, as CPython's `float_pow` gives it.
fn fpow(x: f64, y: f64) -> Result<f64, String> {
    let odd = y.abs() % 2.0 == 1.0;
    if y == 0.0 {
        return Ok(1.0);
    }
    if x.is_nan() || y.is_nan() {
        return Ok(if x == 1.0 { 1.0 } else { f64::NAN });
    }
    if y.is_infinite() {
        let ax = x.abs();
        return Ok(if ax == 1.0 {
            1.0
        } else if (y > 0.0) == (ax > 1.0) {
            f64::INFINITY
        } else {
            0.0
        });
    }
    if x.is_infinite() {
        return Ok(match (y > 0.0, odd) {
            (true, true) => x,
            (true, false) => x.abs(),
            (false, true) => 0.0_f64.copysign(x),
            (false, false) => 0.0,
        });
    }
    if x == 0.0 {
        return if y < 0.0 {
            Err(NEGATIVE_POWER.into())
        } else {
            Ok(if odd { x } else { 0.0 })
        };
    }
    let (ax, negate) = if x < 0.0 { (-x, odd) } else { (x, false) };
    if ax == 1.0 {
        return Ok(if negate { -1.0 } else { 1.0 });
    }
    let r = ax.powf(y);
    if r.is_infinite() {
        return Err(OVERFLOW_34.into());
    }
    Ok(if negate { -r } else { r })
}

/// `x ** y` for floats: a negative base and a fractional power give a complex number.
fn float_power(x: f64, y: f64) -> Result<Value, String> {
    if x < 0.0 && x.is_finite() && y.is_finite() && y != y.floor() {
        let len = x.abs().powf(y);
        let phase = 0.0_f64.atan2(x) * y;
        let (re, im) = (len * phase.cos(), len * phase.sin());
        if re.is_infinite() || im.is_infinite() {
            return Err("OverflowError: complex exponentiation".into());
        }
        return Ok(json!({"$complex": [float_value(re), float_value(im)]}));
    }
    fpow(x, y).map(float_value)
}

/// A Python `int` or `float`.
#[derive(Clone, Debug)]
enum N {
    I(BigInt),
    F(f64),
}

fn as_n(v: &P) -> Result<N, String> {
    match v {
        P::Bool(b) => Ok(N::I(BigInt::from(u8::from(*b)))),
        P::Int(i) => Ok(N::I(i.clone())),
        P::Float(x) => Ok(N::F(*x)),
        _ => Err(format!(
            "TypeError: unsupported operand type(s) for ** or pow(): '{}' and 'int'",
            type_name(v)
        )),
    }
}

/// `base ** e` for an `int` power.
fn pow_n(base: &N, e: i128) -> Result<N, String> {
    match base {
        N::I(b) if e >= 0 => {
            if b.abs() <= BigInt::from(1) {
                let odd = e % 2 == 1;
                return Ok(N::I(match () {
                    () if e == 0 => BigInt::from(1),
                    () if b.is_negative() && !odd => BigInt::from(1),
                    () => b.clone(),
                }));
            }
            let e = u32::try_from(e)
                .ok()
                .filter(|&e| u64::from(e) * b.bits() < 1 << 26)
                .ok_or_else(|| "MemoryError: ".to_string())?;
            Ok(N::I(b.pow(e)))
        }
        N::I(b) => fpow(int_float(b)?, e as f64).map(N::F),
        N::F(x) => fpow(*x, e as f64).map(N::F),
    }
}

fn mul_n(a: &N, b: &N) -> Result<N, String> {
    Ok(match (a, b) {
        (N::I(x), N::I(y)) => N::I(x * y),
        (N::I(i), N::F(f)) | (N::F(f), N::I(i)) => N::F(int_float(i)? * f),
        (N::F(x), N::F(y)) => N::F(x * y),
    })
}

/// `round(x)` (half to even), an `int`.
fn round_n(v: N) -> Result<BigInt, String> {
    match v {
        N::I(i) => Ok(i),
        N::F(x) => float_int(x.round_ties_even()),
    }
}

fn n_value(v: &N) -> Value {
    match v {
        N::I(i) => int_value(i),
        N::F(x) => float_value(*x),
    }
}

/// `round(x, 6)`.
fn round6(x: f64) -> f64 {
    if x.is_finite() {
        format!("{x:.6}").parse().unwrap_or(x)
    } else {
        x
    }
}

// ---------------------------------------------------------------------------- comparisons

fn num_cmp(a: &P, b: &P) -> Option<Ordering> {
    let int = |v: &P| match v {
        P::Bool(x) => Some(BigInt::from(u8::from(*x))),
        P::Int(i) => Some(i.clone()),
        _ => None,
    };
    let vs_float = |i: &BigInt, f: f64| -> Option<Ordering> {
        if f.is_infinite() {
            return Some(if f > 0.0 {
                Ordering::Less
            } else {
                Ordering::Greater
            });
        }
        let floor = BigInt::from_f64(f.floor())?;
        Some(i.cmp(&floor).then(if f > f.floor() {
            Ordering::Less
        } else {
            Ordering::Equal
        }))
    };
    match (int(a), int(b), a, b) {
        (Some(x), Some(y), _, _) => Some(x.cmp(&y)),
        (Some(x), None, _, P::Float(f)) => vs_float(&x, *f),
        (None, Some(y), P::Float(f), _) => vs_float(&y, *f).map(Ordering::reverse),
        (None, None, P::Float(x), P::Float(y)) => x.partial_cmp(y),
        _ => None,
    }
}

/// `a == b`.
fn py_eq(a: &P, b: &P) -> bool {
    let seq = |x: &[P], y: &[P]| x.len() == y.len() && x.iter().zip(y).all(|(p, q)| py_eq(p, q));
    match (a, b) {
        (P::Nil, P::Nil) => true,
        (P::Str(x), P::Str(y)) => x == y,
        (P::List(x), P::List(y)) | (P::Tuple(x), P::Tuple(y)) => seq(x, y),
        (P::Set(x), P::Set(y)) => {
            x.len() == y.len() && x.iter().all(|p| y.iter().any(|q| py_eq(p, q)))
        }
        (P::Dict(x), P::Dict(y)) => {
            x.len() == y.len()
                && x.iter()
                    .all(|(k, v)| y.iter().any(|(k2, v2)| py_eq(k, k2) && py_eq(v, v2)))
        }
        (P::Other(x), P::Other(y)) => x == y,
        _ => num_cmp(a, b) == Some(Ordering::Equal),
    }
}

/// `a > b`.
fn py_gt(a: &P, b: &P) -> Result<bool, String> {
    match (a, b) {
        (P::Str(x), P::Str(y)) => Ok(x > y),
        (P::List(x), P::List(y)) | (P::Tuple(x), P::Tuple(y)) => {
            match x.iter().zip(y).find(|(p, q)| !py_eq(p, q)) {
                Some((p, q)) => py_gt(p, q),
                None => Ok(x.len() > y.len()),
            }
        }
        _ if is_number(a) || matches!(a, P::Bool(_)) => match num_cmp(a, b) {
            Some(o) => Ok(o == Ordering::Greater),
            None if matches!(b, P::Int(_) | P::Float(_) | P::Bool(_)) => Ok(false),
            None => Err(not_supported(">", a, b)),
        },
        _ => Err(not_supported(">", a, b)),
    }
}

fn not_supported(op: &str, a: &P, b: &P) -> String {
    format!(
        "TypeError: '{op}' not supported between instances of '{}' and '{}'",
        type_name(a),
        type_name(b)
    )
}

/// `v + 1`.
fn plus_one(v: &P) -> Result<P, String> {
    match v {
        P::Bool(_) | P::Int(_) => Ok(P::Int(int_of(v)? + 1)),
        P::Float(x) => Ok(P::Float(x + 1.0)),
        P::Str(_) | P::List(_) | P::Tuple(_) => Err(format!(
            "TypeError: can only concatenate {0} (not \"int\") to {0}",
            type_name(v)
        )),
        _ => Err(format!(
            "TypeError: unsupported operand type(s) for +: '{}' and 'int'",
            type_name(v)
        )),
    }
}

// ------------------------------------------------------------------------------ json.dumps

fn json_str(t: &str) -> String {
    let mut out = String::from('"');
    for c in t.chars() {
        match c {
            '"' => out.push_str("\\\""),
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            '\u{8}' => out.push_str("\\b"),
            '\u{c}' => out.push_str("\\f"),
            ' '..='~' => out.push(c),
            c => {
                for unit in c.encode_utf16(&mut [0; 2]) {
                    out.push_str(&format!("\\u{unit:04x}"));
                }
            }
        }
    }
    out.push('"');
    out
}

fn json_float(x: f64) -> String {
    match nonfinite(x).as_str() {
        _ if x.is_finite() => repr_float(x),
        "nan" => "NaN".into(),
        "inf" => "Infinity".into(),
        _ => "-Infinity".into(),
    }
}

/// `json.dumps(v, sort_keys=True, default=str)`.
fn dumps(v: &P) -> Result<String, String> {
    let seq = |a: &[P]| -> Result<String, String> {
        Ok(format!(
            "[{}]",
            a.iter()
                .map(dumps)
                .collect::<Result<Vec<_>, _>>()?
                .join(", ")
        ))
    };
    match v {
        P::Nil => Ok("null".into()),
        P::Bool(b) => Ok(if *b { "true" } else { "false" }.into()),
        P::Int(i) => Ok(i.to_string()),
        P::Float(x) => Ok(json_float(*x)),
        P::Str(t) => Ok(json_str(t)),
        P::List(a) | P::Tuple(a) => seq(a),
        P::Dict(d) => {
            let mut items: Vec<&(P, P)> = d.iter().collect();
            let rank = |k: &P| match k {
                P::Str(_) => Some(0),
                P::Bool(_) | P::Int(_) | P::Float(_) => Some(1),
                P::Nil if d.len() == 1 => Some(2),
                _ => None,
            };
            let kinds: Vec<Option<i32>> = items.iter().map(|(k, _)| rank(k)).collect();
            if kinds.iter().any(|r| *r != kinds[0]) || kinds.first().is_some_and(Option::is_none) {
                let other = items
                    .iter()
                    .map(|(k, _)| k)
                    .find(|k| rank(k) != kinds[0])
                    .unwrap_or(&items[0].0);
                return Err(not_supported("<", other, &items[0].0));
            }
            items.sort_by(|(a, _), (b, _)| match (a, b) {
                (P::Str(x), P::Str(y)) => x.cmp(y),
                _ => num_cmp(a, b).unwrap_or(Ordering::Equal),
            });
            let body = items
                .iter()
                .map(|(k, x)| {
                    let key = match k {
                        P::Str(t) => t.clone(),
                        P::Float(f) => json_float(*f),
                        P::Nil => "null".into(),
                        other => dumps(other)?,
                    };
                    Ok(format!("{}: {}", json_str(&key), dumps(x)?))
                })
                .collect::<Result<Vec<_>, String>>()?;
            Ok(format!("{{{}}}", body.join(", ")))
        }
        P::Set(_) | P::Other(_) => Ok(json_str(&to_str(v))),
    }
}

// ------------------------------------------------------------------------ words for numbers

/// Port of `count_words` (`src/meshpipeline/application/version_service.py:351`).
pub fn count_words(n: f64) -> Result<String, String> {
    Ok(if n.abs() >= 1e6 {
        if n.abs() < 1e8 {
            format!("{} M", fmt_f(n / 1e6, 1)).replace(".0 M", " M")
        } else {
            format!("{} M", fmt_f(n / 1e6, 0))
        }
    } else if n.abs() >= 1e5 {
        format!("{} k", fmt_f(n / 1e3, 0))
    } else {
        grouped(&fmt_f(n, 0))
    })
}

fn words_of(key: &str, value: &P) -> Result<String, String> {
    let Some(x) = num(value)? else {
        return Ok(to_str(value));
    };
    if COUNT_KEYS.contains(&key) {
        return count_words(x);
    }
    let unit = FIELDS.iter().find(|f| f.0 == key).map_or("", |f| f.2);
    let mut text = if x.abs() < 1e5 {
        fmt_g(x, 3)
    } else {
        grouped(&fmt_f(x, 0))
    };
    if text.contains('e') {
        text = fmt_f(x, 4)
            .trim_end_matches('0')
            .trim_end_matches('.')
            .to_string();
    }
    Ok(if unit.is_empty() {
        text
    } else {
        strip(&format!("{text} {unit}")).to_string()
    })
}

/// Port of `value_words` (`src/meshpipeline/application/version_service.py:361`).
pub fn value_words(key: String, value: Value) -> Result<String, String> {
    words_of(&key, &from_value(value))
}

// ---------------------------------------------------------------------------------- numbers

/// Port of `parse_number` (`src/meshpipeline/application/version_service.py:379`).
pub fn parse_number(number: Value) -> Result<Value, String> {
    let number = from_value(number);
    let text = if truthy(&number) {
        to_str(&number)
    } else {
        String::new()
    };
    let found = NUMBER.as_ref().and_then(|re| re.captures(&text));
    let part = |i: usize| -> Option<BigInt> {
        found
            .as_ref()?
            .get(i)?
            .as_str()
            .chars()
            .try_fold(BigInt::zero(), |n, c| Some(n * 10 + digit_value(c)))
    };
    match (part(1), part(2)) {
        (Some(major), Some(minor)) => Ok(json!({"$tuple": [int_value(&major), int_value(&minor)]})),
        _ => Err(format!(
            "{VERSION_ERROR}: the version number must look like 1.2 (major.minor); {} does not",
            repr(&number)
        )),
    }
}

fn number_words(major: &P, minor: &P) -> String {
    format!("{}.{}", to_str(major), to_str(minor))
}

/// Port of `next_minor` (`src/meshpipeline/application/version_service.py:395`).
pub fn next_minor(rows: Value, name: String) -> Result<String, String> {
    let key = casefold(strip(&name));
    let mut live = Vec::new();
    for r in iterate(&from_value(rows))? {
        if matches!(get(&r, "deleted_at")?, P::Nil)
            && casefold(strip(&to_str(item(&r, "name")?))) == key
        {
            live.push(r);
        }
    }
    let mut best: Option<Vec<P>> = None;
    for r in &live {
        let t = vec![item(r, "major")?.clone(), item(r, "minor")?.clone()];
        best = match best {
            Some(b) if !py_gt(&P::Tuple(t.clone()), &P::Tuple(b.clone()))? => Some(b),
            _ => Some(t),
        };
    }
    match best.as_deref() {
        Some([major, minor]) => Ok(number_words(major, &plus_one(minor)?)),
        _ => Ok("1.0".into()),
    }
}

/// Port of `shape` (`src/meshpipeline/application/version_service.py:420`).
pub fn shape(row: Value, latest: bool) -> Result<Value, String> {
    let row = from_value(row);
    let bundle = or(get(&row, "bundle")?, P::Dict(Vec::new()));
    let id = item(&row, "id")?.clone();
    let name = item(&row, "name")?.clone();
    let number = number_words(item(&row, "major")?, item(&row, "minor")?);
    let build = int_of(item(&row, "build_number")?)?;
    let follows = get(&row, "follows_id")?.clone();
    let note = or(get(&row, "note")?, s(""));
    let key_numbers = dict_of(&or(get(&row, "key_numbers")?, P::Dict(Vec::new())))?;
    let files = iterate(&or(get(&bundle, "files")?, P::List(Vec::new())))?;
    let bytes = get(&bundle, "bytes")?.clone();
    let family = get(&row, "family")?.clone();
    let created_by = or(get(&row, "created_by")?, s(""));
    let created_at = match get(&row, "created_at")? {
        P::Nil => P::Nil,
        at => P::Str(to_str(at)),
    };
    Ok(to_value(&dict_p([
        ("id", id),
        ("name", name),
        ("number", P::Str(number)),
        ("latest", P::Bool(latest)),
        ("build", P::Int(build)),
        ("follows", follows),
        ("note", note),
        ("key_numbers", P::Dict(key_numbers)),
        (
            "bundle",
            dict_p([("files", P::List(files)), ("bytes", bytes)]),
        ),
        ("family", family),
        ("created_by", created_by),
        ("created_at", created_at),
    ])))
}

/// Port of `version_card` (`src/meshpipeline/application/version_service.py:657`).
pub fn version_card(pid: String, payload: Value, prev: Option<Value>) -> Result<Value, String> {
    let payload = from_value(payload);
    let prev = prev.map_or(P::Nil, from_value);
    let num = number_words(item(&payload, "major")?, item(&payload, "minor")?);
    let name = item(&payload, "name")?.clone();
    let follows = if truthy(&prev) {
        format!(
            " (follows v{})",
            number_words(item(&prev, "major")?, item(&prev, "minor")?)
        )
    } else {
        String::new()
    };
    let mut rows = vec![
        vec![s("Name"), name],
        vec![s("Version"), P::Str(format!("v{num}{follows}"))],
        vec![
            s("From"),
            P::Str(format!("Build #{}", to_str(item(&payload, "build")?))),
        ],
    ];
    if truthy(get(&payload, "note")?) {
        rows.push(vec![s("Note"), item(&payload, "note")?.clone()]);
    }
    let labels = iterate(&or(get(&payload, "labels")?, P::List(Vec::new())))?
        .iter()
        .map(|x| match x {
            P::Str(t) => Ok(strip(t.split(" - ").next().unwrap_or("")).to_string()),
            other => Err(no_attr(other, "split")),
        })
        .collect::<Result<Vec<_>, _>>()?;
    rows.push(vec![s("Bundle"), P::Str(labels.join(" · "))]);
    let kn = or(get(&payload, "key_numbers")?, P::Dict(Vec::new()));
    if truthy(&kn) {
        let P::Dict(pairs) = &kn else {
            return Err(no_attr(&kn, "items"));
        };
        let words = pairs
            .iter()
            .map(|(k, v)| match k {
                P::Str(k) => Ok(format!("{} {}", label(k), words_of(k, v)?)),
                other => Err(no_attr(other, "replace")),
            })
            .collect::<Result<Vec<_>, String>>()?;
        rows.push(vec![s("Key numbers"), P::Str(words.join(" · "))]);
    }
    // card_rule.title("version", rest): KIND_WORDS["version"], then the stripped rest.
    let rest = format!("{} v{num}", to_str(item(&payload, "name")?));
    let title = format!("{} · {}", "Version", strip(&rest));
    Ok(to_value(&dict_p([
        ("kind", s("version")),
        ("ref", P::Str(pid)),
        ("title", P::Str(title)),
        ("rows", P::List(rows.into_iter().map(P::List).collect())),
        ("more", P::Int(BigInt::zero())),
        ("buttons", P::List(vec![s("proceed")])),
    ])))
}

/// Port of `bundle_prefix` (`src/meshpipeline/application/version_service.py:730`).
pub fn bundle_prefix(version_id: String) -> Result<String, String> {
    Ok(format!("versions/{version_id}/"))
}

// -------------------------------------------------------------------------------- the family

/// Port of `family_targets` (`src/meshpipeline/application/version_service.py:929`).
///
/// `cells` and `ratio` keep Python's `int` or `float`: `int ** int` stays an exact `int`.
pub fn family_targets(
    cells: Value,
    ratio: Value,
    base_as: String,
    dims: i64,
) -> Result<Vec<Value>, String> {
    let at = ROLES.iter().position(|r| *r == base_as).ok_or_else(|| {
        format!("{VERSION_ERROR}: the base build's role must be coarse, medium or fine")
    })?;
    let (cells, ratio) = (as_n(&from_value(cells))?, as_n(&from_value(ratio))?);
    ROLES
        .iter()
        .enumerate()
        .map(|(i, role)| {
            let steps = i as i128 - at as i128;
            let scale = pow_n(&ratio, -steps)?;
            let n = round_n(mul_n(&cells, &pow_n(&ratio, i128::from(dims) * steps)?)?)?;
            Ok(json!({"role": role, "scale": n_value(&scale), "cells": int_value(&n)}))
        })
        .collect()
}

/// Port of `probed_plan` (`src/meshpipeline/application/version_service.py:982`).
///
/// The module's count probe is `None` until `use_count_probe` (kept in Python) installs one, and
/// the port has none: the plan is the ratio-only one, said by no words.
pub fn probed_plan(
    session_id: String,
    commands: Value,
    ratio: f64,
    cells: f64,
    base_as: String,
    engine: Option<String>,
) -> Result<Value, String> {
    let _ = (&session_id, &commands, &ratio, &cells, &base_as, &engine);
    Ok(json!({"$tuple": [null, null, ""]}))
}

/// Port of `count_test` (`src/meshpipeline/application/version_service.py:1006`): without a
/// count probe (see [`probed_plan`]) there is no fit, and the reason says so.
pub fn count_test(
    session_id: String,
    commands: Value,
    ratio: f64,
    cells: f64,
    base_as: String,
    engine: Option<String>,
    at: Option<Value>,
) -> Result<Value, String> {
    let _ = (
        &session_id,
        &commands,
        &ratio,
        &cells,
        &base_as,
        &engine,
        &at,
    );
    Ok(json!({"$tuple": [null, "no mesher here to run the test meshes"]}))
}

/// Port of `level_band` (`src/meshpipeline/application/version_service.py:1046`).
pub fn level_band(ratio: f64) -> Result<f64, String> {
    let den = 2.0 * ratio;
    if den == 0.0 {
        return Err(FLOAT_DIV_ZERO.into());
    }
    Ok(3.0 * 0.05 / den)
}

/// Port of `family_budget_words` (`src/meshpipeline/application/version_service.py:1212`).
pub fn family_budget_words(pay: Value) -> Result<String, String> {
    let pay = from_value(pay);
    let mut n = 0;
    for m in iterate(item(&pay, "plan")?)? {
        if !truthy(get(&m, "kept")?) {
            n += 1;
        }
    }
    let head = if n != 1 {
        format!("{n} meshes at once")
    } else {
        "1 mesh".into()
    };
    let fixes = int_of(&or(get(&pay, "fixes")?, P::Int(BigInt::zero())))?;
    if fixes.is_zero() {
        return Ok(head);
    }
    if py_eq(get(&pay, "mode")?, &s("as_set")) {
        return Ok(format!(
            "{head}, plus up to {fixes} more builds if the steps come out uneven"
        ));
    }
    Ok(format!(
        "{head}, each looked at and its bad spots fixed, plus up to {fixes} more builds (one per level) to put {}",
        "the same fix on every level or even out a step"
    ))
}

/// Port of `level_scaled` (`src/meshpipeline/application/version_service.py:1259`).
pub fn level_scaled(
    commands: Value,
    scale: f64,
    how: String,
    dims: i64,
    engine: Option<String>,
) -> Result<Value, String> {
    let engine = engine.filter(|e| !e.is_empty());
    if (scale - 1.0).abs() <= 1e-9 || dims != 3 || engine.as_deref().unwrap_or("gmsh") != "gmsh" {
        return Ok(commands);
    }
    let items = iterate(&from_value(commands.clone()))?;
    for c in &items {
        if truthy(get(c, "level_scale")?) {
            return Ok(commands);
        }
    }
    let head = json!({"op": "auto_refinement", "on": true, "where": ["all"],
        "level_scale": float_value(round6(scale)),
        "sources": {"level_scale": {"from": "derived", "how": how}}});
    Ok(Value::Array(
        std::iter::once(head)
            .chain(items.iter().map(to_value))
            .collect(),
    ))
}

// ------------------------------------------------------------- the same fix on every level

/// `_what(c)`: a command without its id, sources, note and warnings.
fn what(c: &P) -> P {
    match c {
        P::Dict(d) => P::Dict(
            d.iter()
                .filter(|(k, _)| !matches!(k, P::Str(t) if ["id", "sources", "note", "warnings"].contains(&t.as_str())))
                .cloned()
                .collect(),
        ),
        other => other.clone(),
    }
}

/// `_key(c)`: the op and its places, as JSON.
fn key_of(c: &P) -> Result<String, String> {
    let mut parts = Vec::new();
    for k in PLACES {
        parts.push(match get(c, k)? {
            P::List(items) if k != "where" => {
                let mut names: Vec<String> = items.iter().map(to_str).collect();
                names.sort();
                P::List(names.into_iter().map(P::Str).collect())
            }
            v => v.clone(),
        });
    }
    parts.insert(0, get(c, "op")?.clone());
    dumps(&P::List(parts))
}

/// `r(v)` of `_rounded`: every number to four significant digits.
fn round4(v: &P) -> Result<P, String> {
    let four = |x: f64| P::Float(fmt_g(x, 4).parse().unwrap_or(f64::NAN));
    Ok(match v {
        P::Int(i) => four(int_float(i)?),
        P::Float(x) => four(*x),
        P::Dict(d) => P::Dict(
            d.iter()
                .map(|(k, x)| Ok((k.clone(), round4(x)?)))
                .collect::<Result<_, String>>()?,
        ),
        P::List(a) => P::List(a.iter().map(round4).collect::<Result<_, _>>()?),
        other => other.clone(),
    })
}

fn rounded(c: &P) -> Result<String, String> {
    dumps(&round4(&what(c))?)
}

/// A mapping with a truthy `op`.
fn is_command(c: &P) -> bool {
    matches!(c, P::Dict(d) if dget(d, "op").is_some_and(truthy))
}

fn op_is(c: &P, names: &[&str]) -> bool {
    matches!(c, P::Dict(d) if matches!(dget(d, "op"), Some(P::Str(op)) if names.contains(&op.as_str())))
}

fn sorted_by_key(items: Vec<P>) -> Result<Vec<Value>, String> {
    let mut keyed = items
        .into_iter()
        .map(|c| Ok((key_of(&c)?, c)))
        .collect::<Result<Vec<_>, String>>()?;
    keyed.sort_by(|a, b| a.0.cmp(&b.0));
    Ok(keyed.iter().map(|(_, c)| to_value(c)).collect())
}

/// Port of `with_fix` (`src/meshpipeline/application/version_service.py:1339`).
pub fn with_fix(commands: Value, fix: Value) -> Result<Vec<Value>, String> {
    let fix: Vec<P> = items_or_none(fix)?
        .into_iter()
        .filter(is_command)
        .map(|c| what(&c))
        .collect();
    let keys = fix.iter().map(key_of).collect::<Result<Vec<_>, _>>()?;
    let mut out = Vec::new();
    for c in items_or_none(commands)? {
        if matches!(c, P::Dict(_)) && !keys.contains(&key_of(&c)?) {
            out.push(to_value(&c));
        }
    }
    out.extend(fix.iter().map(to_value));
    Ok(out)
}

/// `scaled_commands([c], scale, "")[0]` without its sources: every size of `c` times `scale`.
fn scaled(c: &P, scale: f64) -> Result<P, String> {
    let P::Dict(mut d) = c.clone() else {
        return Ok(c.clone());
    };
    let op = dget(&d, "op").cloned().unwrap_or(P::Nil);
    let moved = (scale - 1.0).abs() > 1e-9;
    for k in size_keys(&to_str(&op)) {
        if let Some(v) = num(dget(&d, k).unwrap_or(&NIL))?.filter(|v| *v != 0.0 && moved) {
            dset(&mut d, s(k), P::Float(round6(v * scale)));
        }
    }
    if py_eq(&op, &s("expression_size"))
        && moved
        && let Some(e) = dget(&d, "expression").filter(|e| truthy(e))
    {
        let e = format!("{}*({})", fmt_g(scale, 6), to_str(e));
        dset(&mut d, s("expression"), P::Str(e));
    }
    dpop(&mut d, "sources");
    Ok(what(&P::Dict(d)))
}

/// Port of `level_fix` (`src/meshpipeline/application/version_service.py:1346`).
pub fn level_fix(brief_commands: Value, delivered: Value, scale: f64) -> Result<Value, String> {
    let mut given: Vec<(String, String)> = Vec::new();
    for c in items_or_none(brief_commands)?
        .into_iter()
        .filter(is_command)
    {
        let (k, r) = (key_of(&c)?, rounded(&c)?);
        match given.iter_mut().find(|g| g.0 == k) {
            Some(g) => g.1 = r,
            None => given.push((k, r)),
        }
    }
    let mut last: Vec<(String, P)> = Vec::new();
    for c in items_or_none(delivered)?.into_iter().filter(is_command) {
        let (k, w) = (key_of(&c)?, what(&c));
        match last.iter_mut().find(|l| l.0 == k) {
            Some(l) => l.1 = w,
            None => last.push((k, w)),
        }
    }
    let (mut fix, mut rework) = (Vec::new(), false);
    for (k, c) in &last {
        if op_is(c, &["rework"]) {
            rework = true;
            continue;
        }
        if op_is(c, &NOT_SHARED) {
            continue;
        }
        let r = rounded(c)?;
        if given.iter().any(|g| &g.0 == k && g.1 == r) || truthy(get(c, "level_scale")?) {
            continue;
        }
        let c = if (scale - 1.0).abs() > 1e-9 {
            if scale == 0.0 {
                return Err(FLOAT_DIV_ZERO.into());
            }
            scaled(c, 1.0 / scale)?
        } else {
            c.clone()
        };
        fix.push(c);
    }
    Ok(json!({"fix": sorted_by_key(fix)?, "own_rework": rework}))
}

/// Port of `shared_fix` (`src/meshpipeline/application/version_service.py:1370`).
///
/// `before` defaults to `()` in the source.
///
/// `dropped` defaults to `()` in the source.
pub fn shared_fix(
    levels: Value,
    before: Option<Value>,
    dropped: Option<Value>,
) -> Result<Vec<Value>, String> {
    let gone = items_or_none(dropped.unwrap_or(Value::Null))?;
    gone.iter().try_for_each(hashable)?;
    let gone_has = |k: &str| gone.iter().any(|g| matches!(g, P::Str(t) if t == k));
    let mut out: Vec<(String, P)> = Vec::new();
    let put = |out: &mut Vec<(String, P)>, k: String, c: P| match out.iter_mut().find(|o| o.0 == k)
    {
        Some(o) => o.1 = c,
        None => out.push((k, c)),
    };
    for c in items_or_none(before.unwrap_or(Value::Null))?
        .into_iter()
        .filter(is_command)
    {
        let k = key_of(&c)?;
        if !gone_has(&k) {
            put(&mut out, k, what(&c));
        }
    }
    for fix in iterate(&from_value(levels))? {
        for c in iterate(&fix)? {
            let k = key_of(&c)?;
            if gone_has(&k) {
                continue;
            }
            let op = to_str(get(&c, "op")?);
            if let Some((_, had)) = out
                .iter()
                .find(|o| o.0 == k)
                .filter(|_| !size_keys(&op).is_empty())
            {
                let mut keep = true;
                for f in size_keys(&op) {
                    let (a, b) = (num(get(had, f)?)?, num(get(&c, f)?)?);
                    keep &= matches!((a, b), (Some(a), Some(b)) if a <= b);
                }
                if keep {
                    continue;
                }
            }
            put(&mut out, k, c);
        }
    }
    sorted_by_key(out.into_iter().map(|(_, c)| c).collect())
}

/// `format(v, "g")`.
fn fmt_gv(v: &P) -> Result<String, String> {
    match (as_float(v)?, v) {
        (Some(x), _) => Ok(fmt_g(x, 6)),
        (None, P::Str(_)) => {
            Err("ValueError: Unknown format code 'g' for object of type 'str'".into())
        }
        (None, other) => Err(format!(
            "TypeError: unsupported format string passed to {}.__format__",
            type_name(other)
        )),
    }
}

fn place_words(w: &P) -> Result<String, String> {
    if let P::Dict(d) = w
        && let Some(P::List(sphere)) = dget(d, "sphere")
        && let [x, y, z, r] = sphere.as_slice()
    {
        return Ok(format!(
            "within {} mm of ({}, {}, {})",
            fmt_gv(r)?,
            fmt_gv(x)?,
            fmt_gv(y)?,
            fmt_gv(z)?
        ));
    }
    Ok(to_str(w))
}

/// Port of `fix_words` (`src/meshpipeline/application/version_service.py:1406`).
pub fn fix_words(fix: Value) -> Result<String, String> {
    let mut out = Vec::new();
    for c in items_or_none(fix)? {
        let mut c = dict_of(&c)?;
        let op = to_str(&or(&dpop(&mut c, "op").unwrap_or(s("")), s("")));
        let w = dpop(&mut c, "where").unwrap_or(P::Nil);
        let place_of = if truthy(&w) {
            w
        } else {
            dpop(&mut c, "faces").unwrap_or(P::Nil)
        };
        let mut nums = Vec::new();
        for (k, v) in c.iter().filter(|(_, v)| is_number(v)) {
            let P::Str(k) = k else {
                return Err(no_attr(k, "removesuffix"));
            };
            let base = k.strip_suffix("_mm").unwrap_or(k);
            let g = fmt_gv(v)?;
            let mm = if k.ends_with("_mm") { " mm" } else { "" };
            nums.push(if base == op {
                format!("{g}{mm}")
            } else {
                format!("{base} {g}{mm}")
            });
        }
        let words: Vec<&str> = c
            .iter()
            .filter_map(|(_, v)| match v {
                P::Str(t) => Some(t.as_str()),
                _ => None,
            })
            .collect();
        let place = match &place_of {
            P::List(ws) => ws
                .iter()
                .map(place_words)
                .collect::<Result<Vec<_>, _>>()?
                .join(", "),
            other => to_str(&or(other, s(""))),
        };
        let at = if place.is_empty() || place == "all" || place == "None" {
            String::new()
        } else {
            format!("at {place}")
        };
        let parts = [op.replace('_', " "), words.join(" "), nums.join(", "), at];
        out.push(
            parts
                .into_iter()
                .filter(|x| !x.is_empty())
                .collect::<Vec<_>>()
                .join(" "),
        );
    }
    Ok(or_none(out.join(" · ")))
}

/// `sorted({...})` of floats: one of each value, smallest first.
fn sorted_set(values: Vec<f64>) -> Vec<f64> {
    let mut out: Vec<f64> = Vec::new();
    for v in values {
        if !out.contains(&v) {
            out.push(v);
        }
    }
    out.sort_by(|a, b| a.partial_cmp(b).unwrap_or(Ordering::Equal));
    out
}

/// Port of `fix_card_words` (`src/meshpipeline/application/version_service.py:1436`).
pub fn fix_card_words(fix: Value) -> Result<String, String> {
    let mut groups: Vec<(String, Vec<Pairs>)> = Vec::new();
    for c in items_or_none(fix)?.into_iter().filter(is_command) {
        let P::Dict(d) = c else { continue };
        let op = to_str(dget(&d, "op").unwrap_or(&NIL));
        match groups.iter_mut().find(|g| g.0 == op) {
            Some(g) => g.1.push(d),
            None => groups.push((op, vec![d])),
        }
    }
    let mut out = Vec::new();
    for (op, cs) in &groups {
        let (name, counted) = FIX_CARD
            .iter()
            .find(|f| f.0 == op)
            .map_or_else(|| (op.replace('_', " "), ""), |f| (f.1.to_string(), f.2));
        let mut sizes = Vec::new();
        for (k, v) in cs.iter().flatten() {
            let P::Str(k) = k else {
                return Err(no_attr(k, "endswith"));
            };
            if k.ends_with("_mm") && is_number(v) {
                sizes.extend(as_float(v)?);
            }
        }
        let mut rates = Vec::new();
        for c in cs {
            if let Some(v) = dget(c, "rate") {
                rates.extend(as_float(v)?);
            }
        }
        let (sizes, rates) = (sorted_set(sizes), sorted_set(rates));
        let mut line = name;
        if !sizes.is_empty() {
            let each: Vec<String> = sizes
                .iter()
                .map(|v| format!("{} mm", fmt_g(*v, 3)))
                .collect();
            line += &format!(" of {}", each.join(" and "));
        } else if !rates.is_empty() {
            let each: Vec<String> = rates.iter().map(|v| fmt_g(*v, 6)).collect();
            line += &format!(" {}", each.join(" and "));
        }
        if !counted.is_empty() {
            let n: usize = if op == "mesh_faces_as_one" {
                cs.len()
            } else {
                cs.iter()
                    .map(|c| match dget(c, "where") {
                        Some(P::List(w)) if !(w.len() == 1 && py_eq(&w[0], &s("all"))) => w.len(),
                        _ => 0,
                    })
                    .sum()
            };
            if n != 0 {
                line += &format!(" at {n} place{}", if n != 1 { "s" } else { "" });
            }
        }
        out.push(line);
    }
    Ok(or_none(out.join(" · ")))
}

/// `_facts_of(build)`: the facts that are not `None`, by `str` key.
fn facts_of(build: &P) -> Result<P, String> {
    let facts = match build {
        P::Dict(d) => dget(d, "facts").cloned().unwrap_or(P::Nil),
        _ => P::Nil,
    };
    let mut out = Vec::new();
    for (k, v) in dict_of(&or(&facts, P::Dict(Vec::new())))? {
        if !matches!(v, P::Nil) {
            dset(&mut out, P::Str(to_str(&k)), v);
        }
    }
    Ok(P::Dict(out))
}

/// `_h(facts, dims)`: the cell size from the meshed volume (or area), `gci.cell_size`.
fn cell_h(facts: &P, dims: i64) -> Result<Option<f64>, String> {
    let cells = num(get(facts, "cells")?)?;
    for k in VOLUME_KEYS {
        let v = num(get(facts, k)?)?;
        if let (Some(v), Some(cells)) = (v.filter(|v| *v != 0.0), cells.filter(|c| *c != 0.0)) {
            if cells <= 0.0 || v <= 0.0 {
                return Ok(None);
            }
            if dims == 0 {
                return Err(FLOAT_DIV_ZERO.into());
            }
            return fpow(v / cells, 1.0 / dims as f64).map(Some);
        }
    }
    Ok(None)
}

/// Port of `family_table` (`src/meshpipeline/application/version_service.py:1980`).
pub fn family_table(members: Value, dims: i64) -> Result<Value, String> {
    let opt = |x: Option<f64>| x.map_or(P::Nil, P::Float);
    let mut rows = Vec::new();
    let mut cells_of = Vec::new();
    for m in iterate(&from_value(members))? {
        let build = get(&m, "build_obj")?.clone();
        let facts = if matches!(build, P::Nil) {
            P::Dict(Vec::new())
        } else {
            facts_of(&build)?
        };
        let role = item(&m, "role")?.clone();
        let cells = num(get(&facts, "cells")?)?;
        let h = cell_h(&facts, dims)?;
        let worst = num(get(&facts, "worst_shape")?)?;
        let under = num(get(&facts, "under_floor")?)?;
        let status = match &build {
            P::Dict(d) => to_str(&or(dget(d, "status").unwrap_or(&NIL), s(""))),
            _ => String::new(),
        };
        let delivered = !matches!(build, P::Nil) && (status == "passed" || status == "notes");
        cells_of.push(cells);
        rows.push(dict_p([
            ("role", role),
            ("build", get(&m, "build")?.clone()),
            ("cells", opt(cells)),
            ("h_mm", opt(h)),
            ("worst_shape", opt(worst)),
            ("under_floor", opt(under)),
            ("delivered", P::Bool(delivered)),
        ]));
    }
    let mut ratios = Vec::new();
    for pair in cells_of.windows(2) {
        ratios.push(
            match (pair[0].filter(|c| *c != 0.0), pair[1].filter(|c| *c != 0.0)) {
                (Some(_), Some(_)) if dims == 0 => return Err(FLOAT_DIV_ZERO.into()),
                (Some(a), Some(b)) => float_power(b / a, 1.0 / dims as f64)?,
                _ => Value::Null,
            },
        );
    }
    Ok(json!({"members": rows.iter().map(to_value).collect::<Vec<_>>(), "ratios": ratios}))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn numbers_read_like_python() {
        assert_eq!(count_words(3_400_000.0).unwrap(), "3.4 M");
        assert_eq!(count_words(812_000.0).unwrap(), "812 k");
        assert_eq!(count_words(4500.0).unwrap(), "4,500");
        assert_eq!(count_words(-1_000_000.0).unwrap(), "-1 M");
        assert_eq!(count_words(f64::NAN).unwrap(), "nan");
        assert_eq!(fmt_g(1234.5, 3), "1.23e+03");
        assert_eq!(fmt_g(0.000_012, 3), "1.2e-05");
        assert_eq!(fmt_g(100.0, 6), "100");
        assert_eq!(repr_float(1e16), "1e+16");
        assert_eq!(repr_float(0.0001), "0.0001");
        assert_eq!(grouped("-1234567"), "-1,234,567");
    }

    #[test]
    fn strings_fold_like_python() {
        assert_eq!(casefold("Straße"), "strasse");
        assert_eq!(casefold("ẞ"), "ss");
        assert_eq!(casefold("ı"), "ı");
        assert_eq!(capitalize("ǆx"), "ǅx");
        assert_eq!(capitalize("ßa"), "Ssa");
        assert_eq!(label("mystery_value"), "Mystery value");
        assert_eq!(label("cells"), "Cells");
    }

    #[test]
    fn dumps_matches_json_module() {
        let v = dict_p([
            ("b", P::Float(1.0)),
            ("a", s("é\n")),
            ("c", P::List(vec![P::Nil, P::Bool(true)])),
        ]);
        assert_eq!(
            dumps(&v).unwrap(),
            r#"{"a": "\u00e9\n", "b": 1.0, "c": [null, true]}"#
        );
    }

    #[test]
    fn power_errors_follow_float_pow() {
        assert_eq!(fpow(0.0, -1.0).unwrap_err(), NEGATIVE_POWER);
        assert_eq!(fpow(1e300, 2.0).unwrap_err(), OVERFLOW_34);
        assert_eq!(fpow(-2.0, 3.0).unwrap(), -8.0);
        assert!(matches!(pow_n(&N::I(BigInt::from(10)), 2), Ok(N::I(i)) if i == BigInt::from(100)));
    }

    #[test]
    fn int_parses_like_python() {
        assert_eq!(parse_int(" -1_000 "), Some(BigInt::from(-1000)));
        assert_eq!(parse_int("1__0"), None);
        assert_eq!(parse_int("١٢"), Some(BigInt::from(12)));
        assert!(parse_number(json!("v1.2")).is_ok());
    }
}
