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
    }
    .into()
}

/// The bytes of a `bytes` value.
fn bytes_of(v: &P) -> Option<Vec<u8>> {
    match v {
        P::Other(o) => match o.get("$bytes") {
            Some(Value::Array(b)) => Some(
                b.iter()
                    .filter_map(|x| u8::try_from(x.as_u64()?).ok())
                    .collect(),
            ),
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
        P::List(_) | P::Dict(_) | P::Set(_) | P::Obj(..) => {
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
        P::Obj(name, attrs) => {
            let fields: Vec<String> = attrs
                .iter()
                .map(|(k, x)| format!("{}={}", to_str(k), repr(x)))
                .collect();
            format!("{name}({})", fields.join(", "))
        }
    }
}

/// The code points Unicode 15.0 (CPython 3.12's `unicodedata`) leaves unassigned, as inclusive
/// first/last pairs: Python gives them no case, no digit value, and `repr` escapes them.
const UNASSIGNED: [u32; 1414] = [
    0x378, 0x379, 0x380, 0x383, 0x38b, 0x38b, 0x38d, 0x38d, 0x3a2, 0x3a2, 0x530, 0x530, 0x557,
    0x558, 0x58b, 0x58c, 0x590, 0x590, 0x5c8, 0x5cf, 0x5eb, 0x5ee, 0x5f5, 0x5ff, 0x70e, 0x70e,
    0x74b, 0x74c, 0x7b2, 0x7bf, 0x7fb, 0x7fc, 0x82e, 0x82f, 0x83f, 0x83f, 0x85c, 0x85d, 0x85f,
    0x85f, 0x86b, 0x86f, 0x88f, 0x88f, 0x892, 0x897, 0x984, 0x984, 0x98d, 0x98e, 0x991, 0x992,
    0x9a9, 0x9a9, 0x9b1, 0x9b1, 0x9b3, 0x9b5, 0x9ba, 0x9bb, 0x9c5, 0x9c6, 0x9c9, 0x9ca, 0x9cf,
    0x9d6, 0x9d8, 0x9db, 0x9de, 0x9de, 0x9e4, 0x9e5, 0x9ff, 0xa00, 0xa04, 0xa04, 0xa0b, 0xa0e,
    0xa11, 0xa12, 0xa29, 0xa29, 0xa31, 0xa31, 0xa34, 0xa34, 0xa37, 0xa37, 0xa3a, 0xa3b, 0xa3d,
    0xa3d, 0xa43, 0xa46, 0xa49, 0xa4a, 0xa4e, 0xa50, 0xa52, 0xa58, 0xa5d, 0xa5d, 0xa5f, 0xa65,
    0xa77, 0xa80, 0xa84, 0xa84, 0xa8e, 0xa8e, 0xa92, 0xa92, 0xaa9, 0xaa9, 0xab1, 0xab1, 0xab4,
    0xab4, 0xaba, 0xabb, 0xac6, 0xac6, 0xaca, 0xaca, 0xace, 0xacf, 0xad1, 0xadf, 0xae4, 0xae5,
    0xaf2, 0xaf8, 0xb00, 0xb00, 0xb04, 0xb04, 0xb0d, 0xb0e, 0xb11, 0xb12, 0xb29, 0xb29, 0xb31,
    0xb31, 0xb34, 0xb34, 0xb3a, 0xb3b, 0xb45, 0xb46, 0xb49, 0xb4a, 0xb4e, 0xb54, 0xb58, 0xb5b,
    0xb5e, 0xb5e, 0xb64, 0xb65, 0xb78, 0xb81, 0xb84, 0xb84, 0xb8b, 0xb8d, 0xb91, 0xb91, 0xb96,
    0xb98, 0xb9b, 0xb9b, 0xb9d, 0xb9d, 0xba0, 0xba2, 0xba5, 0xba7, 0xbab, 0xbad, 0xbba, 0xbbd,
    0xbc3, 0xbc5, 0xbc9, 0xbc9, 0xbce, 0xbcf, 0xbd1, 0xbd6, 0xbd8, 0xbe5, 0xbfb, 0xbff, 0xc0d,
    0xc0d, 0xc11, 0xc11, 0xc29, 0xc29, 0xc3a, 0xc3b, 0xc45, 0xc45, 0xc49, 0xc49, 0xc4e, 0xc54,
    0xc57, 0xc57, 0xc5b, 0xc5c, 0xc5e, 0xc5f, 0xc64, 0xc65, 0xc70, 0xc76, 0xc8d, 0xc8d, 0xc91,
    0xc91, 0xca9, 0xca9, 0xcb4, 0xcb4, 0xcba, 0xcbb, 0xcc5, 0xcc5, 0xcc9, 0xcc9, 0xcce, 0xcd4,
    0xcd7, 0xcdc, 0xcdf, 0xcdf, 0xce4, 0xce5, 0xcf0, 0xcf0, 0xcf4, 0xcff, 0xd0d, 0xd0d, 0xd11,
    0xd11, 0xd45, 0xd45, 0xd49, 0xd49, 0xd50, 0xd53, 0xd64, 0xd65, 0xd80, 0xd80, 0xd84, 0xd84,
    0xd97, 0xd99, 0xdb2, 0xdb2, 0xdbc, 0xdbc, 0xdbe, 0xdbf, 0xdc7, 0xdc9, 0xdcb, 0xdce, 0xdd5,
    0xdd5, 0xdd7, 0xdd7, 0xde0, 0xde5, 0xdf0, 0xdf1, 0xdf5, 0xe00, 0xe3b, 0xe3e, 0xe5c, 0xe80,
    0xe83, 0xe83, 0xe85, 0xe85, 0xe8b, 0xe8b, 0xea4, 0xea4, 0xea6, 0xea6, 0xebe, 0xebf, 0xec5,
    0xec5, 0xec7, 0xec7, 0xecf, 0xecf, 0xeda, 0xedb, 0xee0, 0xeff, 0xf48, 0xf48, 0xf6d, 0xf70,
    0xf98, 0xf98, 0xfbd, 0xfbd, 0xfcd, 0xfcd, 0xfdb, 0xfff, 0x10c6, 0x10c6, 0x10c8, 0x10cc, 0x10ce,
    0x10cf, 0x1249, 0x1249, 0x124e, 0x124f, 0x1257, 0x1257, 0x1259, 0x1259, 0x125e, 0x125f, 0x1289,
    0x1289, 0x128e, 0x128f, 0x12b1, 0x12b1, 0x12b6, 0x12b7, 0x12bf, 0x12bf, 0x12c1, 0x12c1, 0x12c6,
    0x12c7, 0x12d7, 0x12d7, 0x1311, 0x1311, 0x1316, 0x1317, 0x135b, 0x135c, 0x137d, 0x137f, 0x139a,
    0x139f, 0x13f6, 0x13f7, 0x13fe, 0x13ff, 0x169d, 0x169f, 0x16f9, 0x16ff, 0x1716, 0x171e, 0x1737,
    0x173f, 0x1754, 0x175f, 0x176d, 0x176d, 0x1771, 0x1771, 0x1774, 0x177f, 0x17de, 0x17df, 0x17ea,
    0x17ef, 0x17fa, 0x17ff, 0x181a, 0x181f, 0x1879, 0x187f, 0x18ab, 0x18af, 0x18f6, 0x18ff, 0x191f,
    0x191f, 0x192c, 0x192f, 0x193c, 0x193f, 0x1941, 0x1943, 0x196e, 0x196f, 0x1975, 0x197f, 0x19ac,
    0x19af, 0x19ca, 0x19cf, 0x19db, 0x19dd, 0x1a1c, 0x1a1d, 0x1a5f, 0x1a5f, 0x1a7d, 0x1a7e, 0x1a8a,
    0x1a8f, 0x1a9a, 0x1a9f, 0x1aae, 0x1aaf, 0x1acf, 0x1aff, 0x1b4d, 0x1b4f, 0x1b7f, 0x1b7f, 0x1bf4,
    0x1bfb, 0x1c38, 0x1c3a, 0x1c4a, 0x1c4c, 0x1c89, 0x1c8f, 0x1cbb, 0x1cbc, 0x1cc8, 0x1ccf, 0x1cfb,
    0x1cff, 0x1f16, 0x1f17, 0x1f1e, 0x1f1f, 0x1f46, 0x1f47, 0x1f4e, 0x1f4f, 0x1f58, 0x1f58, 0x1f5a,
    0x1f5a, 0x1f5c, 0x1f5c, 0x1f5e, 0x1f5e, 0x1f7e, 0x1f7f, 0x1fb5, 0x1fb5, 0x1fc5, 0x1fc5, 0x1fd4,
    0x1fd5, 0x1fdc, 0x1fdc, 0x1ff0, 0x1ff1, 0x1ff5, 0x1ff5, 0x1fff, 0x1fff, 0x2065, 0x2065, 0x2072,
    0x2073, 0x208f, 0x208f, 0x209d, 0x209f, 0x20c1, 0x20cf, 0x20f1, 0x20ff, 0x218c, 0x218f, 0x2427,
    0x243f, 0x244b, 0x245f, 0x2b74, 0x2b75, 0x2b96, 0x2b96, 0x2cf4, 0x2cf8, 0x2d26, 0x2d26, 0x2d28,
    0x2d2c, 0x2d2e, 0x2d2f, 0x2d68, 0x2d6e, 0x2d71, 0x2d7e, 0x2d97, 0x2d9f, 0x2da7, 0x2da7, 0x2daf,
    0x2daf, 0x2db7, 0x2db7, 0x2dbf, 0x2dbf, 0x2dc7, 0x2dc7, 0x2dcf, 0x2dcf, 0x2dd7, 0x2dd7, 0x2ddf,
    0x2ddf, 0x2e5e, 0x2e7f, 0x2e9a, 0x2e9a, 0x2ef4, 0x2eff, 0x2fd6, 0x2fef, 0x2ffc, 0x2fff, 0x3040,
    0x3040, 0x3097, 0x3098, 0x3100, 0x3104, 0x3130, 0x3130, 0x318f, 0x318f, 0x31e4, 0x31ef, 0x321f,
    0x321f, 0xa48d, 0xa48f, 0xa4c7, 0xa4cf, 0xa62c, 0xa63f, 0xa6f8, 0xa6ff, 0xa7cb, 0xa7cf, 0xa7d2,
    0xa7d2, 0xa7d4, 0xa7d4, 0xa7da, 0xa7f1, 0xa82d, 0xa82f, 0xa83a, 0xa83f, 0xa878, 0xa87f, 0xa8c6,
    0xa8cd, 0xa8da, 0xa8df, 0xa954, 0xa95e, 0xa97d, 0xa97f, 0xa9ce, 0xa9ce, 0xa9da, 0xa9dd, 0xa9ff,
    0xa9ff, 0xaa37, 0xaa3f, 0xaa4e, 0xaa4f, 0xaa5a, 0xaa5b, 0xaac3, 0xaada, 0xaaf7, 0xab00, 0xab07,
    0xab08, 0xab0f, 0xab10, 0xab17, 0xab1f, 0xab27, 0xab27, 0xab2f, 0xab2f, 0xab6c, 0xab6f, 0xabee,
    0xabef, 0xabfa, 0xabff, 0xd7a4, 0xd7af, 0xd7c7, 0xd7ca, 0xd7fc, 0xd7ff, 0xfa6e, 0xfa6f, 0xfada,
    0xfaff, 0xfb07, 0xfb12, 0xfb18, 0xfb1c, 0xfb37, 0xfb37, 0xfb3d, 0xfb3d, 0xfb3f, 0xfb3f, 0xfb42,
    0xfb42, 0xfb45, 0xfb45, 0xfbc3, 0xfbd2, 0xfd90, 0xfd91, 0xfdc8, 0xfdce, 0xfdd0, 0xfdef, 0xfe1a,
    0xfe1f, 0xfe53, 0xfe53, 0xfe67, 0xfe67, 0xfe6c, 0xfe6f, 0xfe75, 0xfe75, 0xfefd, 0xfefe, 0xff00,
    0xff00, 0xffbf, 0xffc1, 0xffc8, 0xffc9, 0xffd0, 0xffd1, 0xffd8, 0xffd9, 0xffdd, 0xffdf, 0xffe7,
    0xffe7, 0xffef, 0xfff8, 0xfffe, 0xffff, 0x1000c, 0x1000c, 0x10027, 0x10027, 0x1003b, 0x1003b,
    0x1003e, 0x1003e, 0x1004e, 0x1004f, 0x1005e, 0x1007f, 0x100fb, 0x100ff, 0x10103, 0x10106,
    0x10134, 0x10136, 0x1018f, 0x1018f, 0x1019d, 0x1019f, 0x101a1, 0x101cf, 0x101fe, 0x1027f,
    0x1029d, 0x1029f, 0x102d1, 0x102df, 0x102fc, 0x102ff, 0x10324, 0x1032c, 0x1034b, 0x1034f,
    0x1037b, 0x1037f, 0x1039e, 0x1039e, 0x103c4, 0x103c7, 0x103d6, 0x103ff, 0x1049e, 0x1049f,
    0x104aa, 0x104af, 0x104d4, 0x104d7, 0x104fc, 0x104ff, 0x10528, 0x1052f, 0x10564, 0x1056e,
    0x1057b, 0x1057b, 0x1058b, 0x1058b, 0x10593, 0x10593, 0x10596, 0x10596, 0x105a2, 0x105a2,
    0x105b2, 0x105b2, 0x105ba, 0x105ba, 0x105bd, 0x105ff, 0x10737, 0x1073f, 0x10756, 0x1075f,
    0x10768, 0x1077f, 0x10786, 0x10786, 0x107b1, 0x107b1, 0x107bb, 0x107ff, 0x10806, 0x10807,
    0x10809, 0x10809, 0x10836, 0x10836, 0x10839, 0x1083b, 0x1083d, 0x1083e, 0x10856, 0x10856,
    0x1089f, 0x108a6, 0x108b0, 0x108df, 0x108f3, 0x108f3, 0x108f6, 0x108fa, 0x1091c, 0x1091e,
    0x1093a, 0x1093e, 0x10940, 0x1097f, 0x109b8, 0x109bb, 0x109d0, 0x109d1, 0x10a04, 0x10a04,
    0x10a07, 0x10a0b, 0x10a14, 0x10a14, 0x10a18, 0x10a18, 0x10a36, 0x10a37, 0x10a3b, 0x10a3e,
    0x10a49, 0x10a4f, 0x10a59, 0x10a5f, 0x10aa0, 0x10abf, 0x10ae7, 0x10aea, 0x10af7, 0x10aff,
    0x10b36, 0x10b38, 0x10b56, 0x10b57, 0x10b73, 0x10b77, 0x10b92, 0x10b98, 0x10b9d, 0x10ba8,
    0x10bb0, 0x10bff, 0x10c49, 0x10c7f, 0x10cb3, 0x10cbf, 0x10cf3, 0x10cf9, 0x10d28, 0x10d2f,
    0x10d3a, 0x10e5f, 0x10e7f, 0x10e7f, 0x10eaa, 0x10eaa, 0x10eae, 0x10eaf, 0x10eb2, 0x10efc,
    0x10f28, 0x10f2f, 0x10f5a, 0x10f6f, 0x10f8a, 0x10faf, 0x10fcc, 0x10fdf, 0x10ff7, 0x10fff,
    0x1104e, 0x11051, 0x11076, 0x1107e, 0x110c3, 0x110cc, 0x110ce, 0x110cf, 0x110e9, 0x110ef,
    0x110fa, 0x110ff, 0x11135, 0x11135, 0x11148, 0x1114f, 0x11177, 0x1117f, 0x111e0, 0x111e0,
    0x111f5, 0x111ff, 0x11212, 0x11212, 0x11242, 0x1127f, 0x11287, 0x11287, 0x11289, 0x11289,
    0x1128e, 0x1128e, 0x1129e, 0x1129e, 0x112aa, 0x112af, 0x112eb, 0x112ef, 0x112fa, 0x112ff,
    0x11304, 0x11304, 0x1130d, 0x1130e, 0x11311, 0x11312, 0x11329, 0x11329, 0x11331, 0x11331,
    0x11334, 0x11334, 0x1133a, 0x1133a, 0x11345, 0x11346, 0x11349, 0x1134a, 0x1134e, 0x1134f,
    0x11351, 0x11356, 0x11358, 0x1135c, 0x11364, 0x11365, 0x1136d, 0x1136f, 0x11375, 0x113ff,
    0x1145c, 0x1145c, 0x11462, 0x1147f, 0x114c8, 0x114cf, 0x114da, 0x1157f, 0x115b6, 0x115b7,
    0x115de, 0x115ff, 0x11645, 0x1164f, 0x1165a, 0x1165f, 0x1166d, 0x1167f, 0x116ba, 0x116bf,
    0x116ca, 0x116ff, 0x1171b, 0x1171c, 0x1172c, 0x1172f, 0x11747, 0x117ff, 0x1183c, 0x1189f,
    0x118f3, 0x118fe, 0x11907, 0x11908, 0x1190a, 0x1190b, 0x11914, 0x11914, 0x11917, 0x11917,
    0x11936, 0x11936, 0x11939, 0x1193a, 0x11947, 0x1194f, 0x1195a, 0x1199f, 0x119a8, 0x119a9,
    0x119d8, 0x119d9, 0x119e5, 0x119ff, 0x11a48, 0x11a4f, 0x11aa3, 0x11aaf, 0x11af9, 0x11aff,
    0x11b0a, 0x11bff, 0x11c09, 0x11c09, 0x11c37, 0x11c37, 0x11c46, 0x11c4f, 0x11c6d, 0x11c6f,
    0x11c90, 0x11c91, 0x11ca8, 0x11ca8, 0x11cb7, 0x11cff, 0x11d07, 0x11d07, 0x11d0a, 0x11d0a,
    0x11d37, 0x11d39, 0x11d3b, 0x11d3b, 0x11d3e, 0x11d3e, 0x11d48, 0x11d4f, 0x11d5a, 0x11d5f,
    0x11d66, 0x11d66, 0x11d69, 0x11d69, 0x11d8f, 0x11d8f, 0x11d92, 0x11d92, 0x11d99, 0x11d9f,
    0x11daa, 0x11edf, 0x11ef9, 0x11eff, 0x11f11, 0x11f11, 0x11f3b, 0x11f3d, 0x11f5a, 0x11faf,
    0x11fb1, 0x11fbf, 0x11ff2, 0x11ffe, 0x1239a, 0x123ff, 0x1246f, 0x1246f, 0x12475, 0x1247f,
    0x12544, 0x12f8f, 0x12ff3, 0x12fff, 0x13456, 0x143ff, 0x14647, 0x167ff, 0x16a39, 0x16a3f,
    0x16a5f, 0x16a5f, 0x16a6a, 0x16a6d, 0x16abf, 0x16abf, 0x16aca, 0x16acf, 0x16aee, 0x16aef,
    0x16af6, 0x16aff, 0x16b46, 0x16b4f, 0x16b5a, 0x16b5a, 0x16b62, 0x16b62, 0x16b78, 0x16b7c,
    0x16b90, 0x16e3f, 0x16e9b, 0x16eff, 0x16f4b, 0x16f4e, 0x16f88, 0x16f8e, 0x16fa0, 0x16fdf,
    0x16fe5, 0x16fef, 0x16ff2, 0x16fff, 0x187f8, 0x187ff, 0x18cd6, 0x18cff, 0x18d09, 0x1afef,
    0x1aff4, 0x1aff4, 0x1affc, 0x1affc, 0x1afff, 0x1afff, 0x1b123, 0x1b131, 0x1b133, 0x1b14f,
    0x1b153, 0x1b154, 0x1b156, 0x1b163, 0x1b168, 0x1b16f, 0x1b2fc, 0x1bbff, 0x1bc6b, 0x1bc6f,
    0x1bc7d, 0x1bc7f, 0x1bc89, 0x1bc8f, 0x1bc9a, 0x1bc9b, 0x1bca4, 0x1ceff, 0x1cf2e, 0x1cf2f,
    0x1cf47, 0x1cf4f, 0x1cfc4, 0x1cfff, 0x1d0f6, 0x1d0ff, 0x1d127, 0x1d128, 0x1d1eb, 0x1d1ff,
    0x1d246, 0x1d2bf, 0x1d2d4, 0x1d2df, 0x1d2f4, 0x1d2ff, 0x1d357, 0x1d35f, 0x1d379, 0x1d3ff,
    0x1d455, 0x1d455, 0x1d49d, 0x1d49d, 0x1d4a0, 0x1d4a1, 0x1d4a3, 0x1d4a4, 0x1d4a7, 0x1d4a8,
    0x1d4ad, 0x1d4ad, 0x1d4ba, 0x1d4ba, 0x1d4bc, 0x1d4bc, 0x1d4c4, 0x1d4c4, 0x1d506, 0x1d506,
    0x1d50b, 0x1d50c, 0x1d515, 0x1d515, 0x1d51d, 0x1d51d, 0x1d53a, 0x1d53a, 0x1d53f, 0x1d53f,
    0x1d545, 0x1d545, 0x1d547, 0x1d549, 0x1d551, 0x1d551, 0x1d6a6, 0x1d6a7, 0x1d7cc, 0x1d7cd,
    0x1da8c, 0x1da9a, 0x1daa0, 0x1daa0, 0x1dab0, 0x1deff, 0x1df1f, 0x1df24, 0x1df2b, 0x1dfff,
    0x1e007, 0x1e007, 0x1e019, 0x1e01a, 0x1e022, 0x1e022, 0x1e025, 0x1e025, 0x1e02b, 0x1e02f,
    0x1e06e, 0x1e08e, 0x1e090, 0x1e0ff, 0x1e12d, 0x1e12f, 0x1e13e, 0x1e13f, 0x1e14a, 0x1e14d,
    0x1e150, 0x1e28f, 0x1e2af, 0x1e2bf, 0x1e2fa, 0x1e2fe, 0x1e300, 0x1e4cf, 0x1e4fa, 0x1e7df,
    0x1e7e7, 0x1e7e7, 0x1e7ec, 0x1e7ec, 0x1e7ef, 0x1e7ef, 0x1e7ff, 0x1e7ff, 0x1e8c5, 0x1e8c6,
    0x1e8d7, 0x1e8ff, 0x1e94c, 0x1e94f, 0x1e95a, 0x1e95d, 0x1e960, 0x1ec70, 0x1ecb5, 0x1ed00,
    0x1ed3e, 0x1edff, 0x1ee04, 0x1ee04, 0x1ee20, 0x1ee20, 0x1ee23, 0x1ee23, 0x1ee25, 0x1ee26,
    0x1ee28, 0x1ee28, 0x1ee33, 0x1ee33, 0x1ee38, 0x1ee38, 0x1ee3a, 0x1ee3a, 0x1ee3c, 0x1ee41,
    0x1ee43, 0x1ee46, 0x1ee48, 0x1ee48, 0x1ee4a, 0x1ee4a, 0x1ee4c, 0x1ee4c, 0x1ee50, 0x1ee50,
    0x1ee53, 0x1ee53, 0x1ee55, 0x1ee56, 0x1ee58, 0x1ee58, 0x1ee5a, 0x1ee5a, 0x1ee5c, 0x1ee5c,
    0x1ee5e, 0x1ee5e, 0x1ee60, 0x1ee60, 0x1ee63, 0x1ee63, 0x1ee65, 0x1ee66, 0x1ee6b, 0x1ee6b,
    0x1ee73, 0x1ee73, 0x1ee78, 0x1ee78, 0x1ee7d, 0x1ee7d, 0x1ee7f, 0x1ee7f, 0x1ee8a, 0x1ee8a,
    0x1ee9c, 0x1eea0, 0x1eea4, 0x1eea4, 0x1eeaa, 0x1eeaa, 0x1eebc, 0x1eeef, 0x1eef2, 0x1efff,
    0x1f02c, 0x1f02f, 0x1f094, 0x1f09f, 0x1f0af, 0x1f0b0, 0x1f0c0, 0x1f0c0, 0x1f0d0, 0x1f0d0,
    0x1f0f6, 0x1f0ff, 0x1f1ae, 0x1f1e5, 0x1f203, 0x1f20f, 0x1f23c, 0x1f23f, 0x1f249, 0x1f24f,
    0x1f252, 0x1f25f, 0x1f266, 0x1f2ff, 0x1f6d8, 0x1f6db, 0x1f6ed, 0x1f6ef, 0x1f6fd, 0x1f6ff,
    0x1f777, 0x1f77a, 0x1f7da, 0x1f7df, 0x1f7ec, 0x1f7ef, 0x1f7f1, 0x1f7ff, 0x1f80c, 0x1f80f,
    0x1f848, 0x1f84f, 0x1f85a, 0x1f85f, 0x1f888, 0x1f88f, 0x1f8ae, 0x1f8af, 0x1f8b2, 0x1f8ff,
    0x1fa54, 0x1fa5f, 0x1fa6e, 0x1fa6f, 0x1fa7d, 0x1fa7f, 0x1fa89, 0x1fa8f, 0x1fabe, 0x1fabe,
    0x1fac6, 0x1facd, 0x1fadc, 0x1fadf, 0x1fae9, 0x1faef, 0x1faf9, 0x1faff, 0x1fb93, 0x1fb93,
    0x1fbcb, 0x1fbef, 0x1fbfa, 0x1ffff, 0x2a6e0, 0x2a6ff, 0x2b73a, 0x2b73f, 0x2b81e, 0x2b81f,
    0x2cea2, 0x2ceaf, 0x2ebe1, 0x2f7ff, 0x2fa1e, 0x2ffff, 0x3134b, 0x3134f, 0x323b0, 0xe0000,
    0xe0002, 0xe001f, 0xe0080, 0xe00ff, 0xe01f0, 0xeffff, 0xffffe, 0xfffff, 0x10fffe, 0x10ffff,
];

/// Whether Python's Unicode 15 has no character at this code point.
fn unassigned(c: char) -> bool {
    let u = c as u32;
    let at = UNASSIGNED.chunks(2).position(|r| r[1] >= u);
    at.is_some_and(|i| UNASSIGNED[2 * i] <= u)
}

/// `str.isprintable` for one character, as `repr` uses it.
fn is_printable(c: char) -> bool {
    let u = c as u32;
    !unassigned(c)
        && !matches!(u,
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
    // the shortest digits, a tie between two spellings rounded to even as Python does (Rust rounds it up)
    let shortest = format!("{:e}", x.abs());
    let n = shortest.find('e').map_or(0, |e| e.saturating_sub(2));
    let sci = format!("{x:.n$e}");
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

pub fn strip(t: &str) -> &str {
    t.trim_matches(is_space)
}

/// `str.casefold()`: a character's full case folding.
pub fn casefold(t: &str) -> String {
    t.chars()
        .map(|c| match c as u32 {
            _ if unassigned(c) => c.to_string(),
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
        _ if unassigned(c) => c.to_string(),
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
    // `to_lowercase` of the whole string keeps the final-sigma context; each character's share of
    // it is as long as its own lowercase, and a code point Unicode 15 lacks stays as it is.
    let mut lowered = t.to_lowercase().chars().collect::<Vec<_>>().into_iter();
    let mut rest = String::new();
    for (i, c) in t.chars().enumerate() {
        let share: String = lowered.by_ref().take(c.to_lowercase().count()).collect();
        match i {
            0 => {}
            _ if unassigned(c) => rest.push(c),
            _ => rest.push_str(&share),
        }
    }
    title(first) + &rest
}

/// `label(key)`.
pub fn label(key: &str) -> String {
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
    !unassigned(c)
        && DIGIT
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

/// `int(text)` for a `str` (`unicode`: Python whitespace and `Nd` digits) or for `bytes` (ASCII
/// only): a sign, digits with single `_` between them. `Ok(None)` for an invalid literal; Python's
/// 4300-digit limit is checked after the literal is read.
fn parse_int(text: &str, unicode: bool) -> Result<Option<BigInt>, String> {
    let ascii_space = |c: char| matches!(c, ' ' | '\t' | '\n' | '\u{b}' | '\u{c}' | '\r');
    let t = if unicode {
        text.trim()
    } else {
        text.trim_matches(ascii_space)
    };
    let (negative, body) = match t.chars().next() {
        Some('-') => (true, &t[1..]),
        Some('+') => (false, &t[1..]),
        _ => (false, t),
    };
    let mut digits = Vec::new();
    let mut last_digit = false;
    for c in body.chars() {
        if c == '_' && last_digit {
            last_digit = false;
        } else if if unicode {
            is_digit(c)
        } else {
            c.is_ascii_digit()
        } {
            digits.push(digit_value(c));
            last_digit = true;
        } else {
            return Ok(None);
        }
    }
    if !last_digit {
        return Ok(None);
    }
    if digits.len() > 4300 {
        return Err(format!(
            "ValueError: Exceeds the limit (4300 digits) for integer string conversion: value has {} digits; use sys.set_int_max_str_digits() to increase the limit",
            digits.len()
        ));
    }
    let value = digits.into_iter().fold(BigInt::zero(), |n, d| n * 10 + d);
    Ok(Some(if negative { -value } else { value }))
}

/// `int(v)`.
fn int_of(v: &P) -> Result<BigInt, String> {
    let invalid = |shown: String| {
        let shown: String = shown.chars().take(200).collect();
        format!("ValueError: invalid literal for int() with base 10: {shown}")
    };
    match v {
        P::Bool(b) => Ok(BigInt::from(u8::from(*b))),
        P::Int(i) => Ok(i.clone()),
        P::Float(x) => float_int(x.trunc()),
        P::Str(t) => parse_int(t, true)?.ok_or_else(|| invalid(repr_str(t))),
        _ => match bytes_of(v) {
            Some(b) => {
                let text: String = b.iter().map(|&x| char::from(x)).collect();
                let read = if b.is_ascii() {
                    parse_int(&text, false)?
                } else {
                    None
                };
                read.ok_or_else(|| invalid(repr_bytes(&b)))
            }
            None => Err(format!(
                "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
                type_name(v)
            )),
        },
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
///
/// An exact power too large to hold is refused: as `OverflowError` when a float multiplies it next
/// (`float(int)` would overflow), else as `MemoryError`.
fn pow_n(base: &N, e: i128, float_next: bool) -> Result<N, String> {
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
                .ok_or_else(|| {
                    if float_next {
                        "OverflowError: int too large to convert to float".to_string()
                    } else {
                        "MemoryError: ".to_string()
                    }
                })?;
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
    py_order(a, b, ">")
}

/// `a > b` (`op` ">") or `a < b` (`op` "<").
fn py_order(a: &P, b: &P, op: &str) -> Result<bool, String> {
    let want = if op == ">" {
        Ordering::Greater
    } else {
        Ordering::Less
    };
    match (a, b) {
        (P::Str(x), P::Str(y)) => Ok(x.cmp(y) == want),
        (P::List(x), P::List(y)) | (P::Tuple(x), P::Tuple(y)) => {
            match x.iter().zip(y).find(|(p, q)| !py_eq(p, q)) {
                Some((p, q)) => py_order(p, q, op),
                None => Ok(x.len().cmp(&y.len()) == want),
            }
        }
        _ if is_number(a) || matches!(a, P::Bool(_)) => match num_cmp(a, b) {
            Some(o) => Ok(o == want),
            None if matches!(b, P::Int(_) | P::Float(_) | P::Bool(_)) => Ok(false),
            None => Err(not_supported(op, a, b)),
        },
        _ => Err(not_supported(op, a, b)),
    }
}

/// `list.sort()` as CPython 3.12 runs it on a short list (under 64 items: the first natural run,
/// then binary insertion), so a comparison that raises raises between the same two items.
fn py_sort<T>(v: &mut Vec<T>, lt: impl Fn(&T, &T) -> Result<bool, String>) -> Result<(), String> {
    let n = v.len();
    if n < 2 {
        return Ok(());
    }
    let mut run = 2;
    if lt(&v[1], &v[0])? {
        while run < n && lt(&v[run], &v[run - 1])? {
            run += 1;
        }
        v[..run].reverse();
    } else {
        while run < n && !lt(&v[run], &v[run - 1])? {
            run += 1;
        }
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + (r - l) / 2;
            if lt(&v[start], &v[p])? {
                r = p;
            } else {
                l = p + 1;
            }
        }
        let x = v.remove(start);
        v.insert(l, x);
    }
    Ok(())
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
            py_sort(&mut items, |a, b| py_order(&a.0, &b.0, "<"))?;
            let body = items
                .iter()
                .map(|(k, x)| {
                    let key = match k {
                        P::Str(t) => t.clone(),
                        P::Float(f) => json_float(*f),
                        P::Bool(_) | P::Nil | P::Int(_) => dumps(k)?,
                        other => {
                            return Err(format!(
                                "TypeError: keys must be str, int, float, bool or None, not {}",
                                type_name(other)
                            ));
                        }
                    };
                    Ok(format!("{}: {}", json_str(&key), dumps(x)?))
                })
                .collect::<Result<Vec<_>, String>>()?;
            Ok(format!("{{{}}}", body.join(", ")))
        }
        P::Set(_) | P::Obj(..) | P::Other(_) => Ok(json_str(&to_str(v))),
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
            .try_fold(BigInt::zero(), |n, c| {
                (!unassigned(c)).then(|| n * 10 + digit_value(c))
            })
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
pub fn version_card(
    pid: String,
    payload: Value,
    prev: Option<Value>,
    names: Option<Value>,
) -> Result<Value, String> {
    let names = names.filter(|n| truthy(&from_value(n.clone())));
    let names = names.unwrap_or_else(|| json!({}));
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
            P::Str(build_slots_rs::port::said(
                names,
                to_value(item(&payload, "build")?),
                true,
            )?),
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
    let (cells, ratio) = (from_value(cells), from_value(ratio));
    let int_zero = matches!(&cells, P::Int(i) if i.is_zero()) || matches!(cells, P::Bool(false));
    ROLES
        .iter()
        .enumerate()
        .map(|(i, role)| {
            let steps = i as i128 - at as i128;
            let ratio = as_n(&ratio)?;
            let scale = pow_n(&ratio, -steps, false)?;
            let float_cells = matches!(cells, P::Float(_));
            let k = match pow_n(&ratio, i128::from(dims) * steps, float_cells) {
                Err(e) if int_zero && e.starts_with("MemoryError") => N::I(BigInt::zero()),
                k => k?,
            };
            let n = round_n(times(&cells, &k)?)?;
            Ok(json!({"role": role, "scale": n_value(&scale), "cells": int_value(&n)}))
        })
        .collect()
}

/// `cells * k`: a number's product, or the error Python gives for another operand (a sequence
/// times an `int` repeats, and `round` then refuses it).
fn times(cells: &P, k: &N) -> Result<N, String> {
    let t = type_name(cells);
    let seq = matches!(cells, P::Str(_) | P::List(_) | P::Tuple(_)) || bytes_of(cells).is_some();
    match (cells, k) {
        (P::Bool(_) | P::Int(_) | P::Float(_), _) => mul_n(&as_n(cells)?, k),
        (_, N::F(_)) if seq => {
            Err("TypeError: can't multiply sequence by non-int of type 'float'".into())
        }
        (_, N::I(i)) if seq && i.to_i64().is_some() => Err(format!(
            "TypeError: type {t} doesn't define __round__ method"
        )),
        (_, N::I(_)) if seq => {
            Err("OverflowError: cannot fit 'int' into an index-sized integer".into())
        }
        (_, k) => Err(format!(
            "TypeError: unsupported operand type(s) for *: '{t}' and '{}'",
            if matches!(k, N::I(_)) { "int" } else { "float" }
        )),
    }
}

/// Port of `level_band` (`src/meshpipeline/application/version_service.py:1046`).
pub fn level_band(ratio: f64) -> Result<f64, String> {
    let den = 2.0 * ratio;
    if den == 0.0 {
        return Err(FLOAT_DIV_ZERO.into());
    }
    Ok(3.0 * 0.05 / den)
}

/// `REBUILDS_ONLY`: what the spare builds are for.
const REBUILDS_ONLY: &str = "only if a mesh breaks the fair-set rules";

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
        return Ok(format!("{head}; up to {fixes} rebuilds, {REBUILDS_ONLY}"));
    }
    Ok(format!(
        "{head}, each looked at and its bad spots fixed; up to {fixes} rebuilds, {REBUILDS_ONLY}"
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
    let engine = engine.map_or(P::Nil, P::Str);
    Ok(
        match scaled_level(
            &from_value(commands.clone()),
            scale,
            &how,
            dims == 3,
            &engine,
        )? {
            Some(out) => to_value(&out),
            None => commands,
        },
    )
}

/// `level_scaled` on Python values: the commands with the level's automatic-refinement command first, or `None`
/// when they stay as they are. `builds_fea_solid(engine)` holds for `gmsh` alone (`str(engine)`).
fn scaled_level(
    commands: &P,
    scale: f64,
    how: &str,
    dims3: bool,
    engine: &P,
) -> Result<Option<P>, String> {
    if (scale - 1.0).abs() <= 1e-9 || !dims3 || (truthy(engine) && to_str(engine) != "gmsh") {
        return Ok(None);
    }
    let items = iterate(commands)?;
    for c in &items {
        if truthy(get(c, "level_scale")?) {
            return Ok(None);
        }
    }
    let head = from_value(
        json!({"op": "auto_refinement", "on": true, "where": ["all"],
        "level_scale": float_value(round6(scale)),
        "sources": {"level_scale": {"from": "derived", "how": how}}}),
    );
    Ok(Some(P::List(std::iter::once(head).chain(items).collect())))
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
    let facts = attr(build, "facts");
    let mut out = Vec::new();
    for (k, v) in dict_of(&or(facts, P::Dict(Vec::new())))? {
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
        let status = to_str(&or(attr(&build, "status"), s("")));
        let delivered = !matches!(build, P::Nil)
            && ["passed", "notes", "concerns", "not_reviewed"].contains(&status.as_str());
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

// ------------------------------------------------------------------ a family's members started

/// `FAMILY_FIX_RULE`: what a family worker is told about fixing.
const FAMILY_FIX_RULE: &str = "This is one level of a mesh family: every level gets the SAME fix, so the levels \
    stay comparable. Look at your mesh and fix its bad spots, but only with commands that rebuild from the CAD and \
    can go on every level: a local size at a face, edge or spot (set as this level's own size), set_optimise, \
    set_growth, set_graded_size, set_mesh_faces_as_one. Never rework_region here: it changes only this level's own \
    mesh. Use the simplest fix that lifts the elements over the floor, and say in your report which commands you \
    added and what is left.";

/// `float(v)`, Python's parse of a `str` included.
fn float_of(v: &P) -> Result<f64, String> {
    turn_rs::port::number(&to_value(v))
}

/// `len(v)`.
fn len_of(v: &P) -> Result<usize, String> {
    match v {
        P::List(a) | P::Tuple(a) | P::Set(a) => Ok(a.len()),
        P::Dict(d) => Ok(d.len()),
        P::Str(t) => Ok(t.chars().count()),
        _ => Err(format!(
            "TypeError: object of type '{}' has no len()",
            type_name(v)
        )),
    }
}

/// `sep.join(items)`: every item a `str`.
fn joined(sep: &str, items: &[P]) -> Result<String, String> {
    let mut out = Vec::with_capacity(items.len());
    for (i, x) in items.iter().enumerate() {
        match x {
            P::Str(t) => out.push(t.as_str()),
            other => {
                return Err(format!(
                    "TypeError: sequence item {i}: expected str instance, {} found",
                    type_name(other)
                ));
            }
        }
    }
    Ok(out.join(sep))
}

/// `round(x, n)` of a float.
fn rounded_to(x: f64, n: usize) -> f64 {
    if x.is_finite() {
        format!("{x:.n$}").parse().unwrap_or(x)
    } else {
        x
    }
}

/// `count_words(n)` of an `int` (`float(n)` first).
fn count_int(n: &BigInt) -> Result<String, String> {
    count_words(int_float(n)?)
}

/// `f"{v:.2f}"`.
fn fixed2(v: &P) -> Result<String, String> {
    match v {
        P::Float(x) => Ok(fmt_f(*x, 2)),
        P::Bool(_) | P::Int(_) => Ok(fmt_f(int_float(&int_of(v)?)?, 2)),
        P::Str(_) => Err("ValueError: Unknown format code 'f' for object of type 'str'".into()),
        other => Err(format!(
            "TypeError: unsupported format string passed to {}.__format__",
            type_name(other)
        )),
    }
}

/// `level_band(ratio)` of any value (`float(ratio)` first).
fn band_of(ratio: &P) -> Result<f64, String> {
    level_band(float_of(ratio)?)
}

/// `_with_engine(commands, engine)`.
fn with_engine(mut commands: Vec<P>, engine: &P) -> Result<Vec<P>, String> {
    if truthy(engine) {
        for c in &commands {
            if py_eq(get(c, "op")?, &s("engine")) && truthy(get(c, "engine")?) {
                return Ok(commands);
            }
        }
        commands.push(dict_p([
            ("op", s("engine")),
            ("engine", P::Str(to_str(engine))),
        ]));
    }
    Ok(commands)
}

/// `{"from": "derived", "how": how}`.
fn derived(how: &str) -> P {
    dict_p([("from", s("derived")), ("how", s(how))])
}

/// `member_commands` on Python values.
fn members_of(commands: &P, cells: &BigInt, how: &str, engine: &P) -> Result<Vec<P>, String> {
    let mut kept = Vec::new();
    for c in iterate(&or(commands, P::List(Vec::new())))? {
        if let P::Dict(d) = &c
            && !py_eq(dget(d, "op").unwrap_or(&NIL), &s("count_target"))
        {
            kept.push(P::Dict(d.clone()));
        }
    }
    let mut out = with_engine(kept, engine)?;
    out.push(dict_p([
        ("op", s("count_target")),
        ("elements", P::Int(cells.clone())),
        ("sources", dict_p([("elements", derived(how))])),
    ]));
    Ok(out)
}

/// Port of `member_commands` (`src/meshpipeline/application/version_service.py:1122`).
pub fn member_commands(
    commands: Value,
    cells: i64,
    how: String,
    engine: Option<String>,
) -> Result<Vec<Value>, String> {
    let engine = engine.map_or(P::Nil, P::Str);
    let out = members_of(&from_value(commands), &BigInt::from(cells), &how, &engine)?;
    Ok(out.iter().map(to_value).collect())
}

/// Port of `has_size` (`src/meshpipeline/application/version_service.py:1132`).
pub fn has_size(commands: Value) -> Result<bool, String> {
    sized_p(&from_value(commands))
}

fn sized_p(commands: &P) -> Result<bool, String> {
    Ok(iterate(&or(commands, P::List(Vec::new())))?
        .iter()
        .any(|c| {
            op_is(
                c,
                &["size", "graded_size", "expression_size", "count_target"],
            )
        }))
}

/// `scaled_commands` on Python values (`dims` as `int(...)` gave it).
fn scaled_of(
    commands: &P,
    scale: f64,
    how: &str,
    dims: &BigInt,
    engine: &P,
) -> Result<Vec<P>, String> {
    let moved = (scale - 1.0).abs() > 1e-9;
    let mut out = Vec::new();
    for c in iterate(&or(commands, P::List(Vec::new())))? {
        let P::Dict(mut d) = c else { continue };
        let op = dget(&d, "op").cloned().unwrap_or(P::Nil);
        if !truthy(&op) {
            continue;
        }
        let mut told = dict_of(&or(
            dget(&d, "sources").unwrap_or(&NIL),
            P::Dict(Vec::new()),
        ))?;
        for k in size_keys(&to_str(&op)) {
            if let Some(v) = num(dget(&d, k).unwrap_or(&NIL))?
                && v != 0.0
                && moved
            {
                dset(&mut d, s(k), P::Float(round6(v * scale)));
                dset(&mut told, s(k), derived(how));
            }
        }
        if py_eq(&op, &s("expression_size"))
            && moved
            && let Some(e) = dget(&d, "expression").filter(|e| truthy(e))
        {
            let e = format!("{}*({})", fmt_g(scale, 6), to_str(e));
            dset(&mut d, s("expression"), P::Str(e));
            dset(&mut told, s("expression"), derived(how));
        }
        if py_eq(&op, &s("count_target")) {
            let elements = dget(&d, "elements").unwrap_or(&NIL);
            if let Some(n) = num(elements)?.filter(|n| *n != 0.0 && moved) {
                let k = n * fpow(scale, -int_float(dims)?)?;
                dset(
                    &mut d,
                    s("elements"),
                    P::Int(float_int(k.round_ties_even())?),
                );
                dset(&mut told, s("elements"), derived(how));
            }
        }
        if !told.is_empty() {
            dset(&mut d, s("sources"), P::Dict(told));
        }
        out.push(P::Dict(d));
    }
    with_engine(out, engine)
}

/// Port of `scaled_commands` (`src/meshpipeline/application/version_service.py:1138`).
pub fn scaled_commands(
    commands: Value,
    scale: f64,
    how: String,
    dims: i64,
    engine: Option<String>,
) -> Result<Vec<Value>, String> {
    let engine = engine.map_or(P::Nil, P::Str);
    let out = scaled_of(
        &from_value(commands),
        scale,
        &how,
        &BigInt::from(dims),
        &engine,
    )?;
    Ok(out.iter().map(to_value).collect())
}

/// `int(pay.get("dims") or 3)`.
fn dims_of(pay: &P) -> Result<BigInt, String> {
    int_of(&or(get(pay, "dims")?, P::Int(BigInt::from(3))))
}

/// `_family_brief(pay, m, scale, cells, why)`: one member's brief.
fn family_brief(pay: &P, m: &P, scale: f64, cells: &BigInt, why: &str) -> Result<P, String> {
    let mut fix = Vec::new();
    for c in iterate(&or(get(pay, "shared_fix")?, P::List(Vec::new())))? {
        fix.push(P::Dict(dict_of(&c)?));
    }
    let as_set = py_eq(get(pay, "mode")?, &s("as_set"));
    let role = to_str(item(m, "role")?);
    let said = if why.is_empty() {
        format!("every size x {}", fmt_f(scale, 4))
    } else {
        why.to_string()
    };
    let mut note = format!(
        "Mesh family, {role}: {said} (about {} cells).",
        count_int(cells)?
    );
    if truthy(get(pay, "keep_words")?) {
        let words = iterate(item(pay, "keep_words")?)
            .map_err(|_| "TypeError: can only join an iterable".to_string())?;
        note += &format!(" Keep fixed: {}.", joined(", ", &words)?);
    }
    if as_set {
        note += " Change nothing else.";
    } else {
        if !fix.is_empty() {
            note += &format!(
                " The family's shared fix is already in your commands ({}): every level has it. Fix more only \
                 where a bad spot is still left, and the same way: what you add goes on the other levels too.",
                fix_words(to_value(&P::List(fix.clone())))?
            );
        }
        note += " ";
        note += FAMILY_FIX_RULE;
    }
    let fix_v = to_value(&P::List(fix));
    let engine = get(pay, "engine")?.clone();
    let base = get(pay, "base_build")?;
    let (how, commands) = if truthy(base) {
        let had = int_of(item(pay, "base_cells")?)?;
        let how = format!(
            "mesh family, {role}: build #{} had {had} cells; every size \u{d7} {} gives about {cells}",
            to_str(base),
            fmt_f(scale, 4)
        );
        let fixed = P::List(
            with_fix(to_value(item(pay, "commands")?), fix_v)?
                .into_iter()
                .map(from_value)
                .collect(),
        );
        let out = members_of(&fixed, cells, &how, &engine)?;
        (how, out)
    } else {
        let how = format!(
            "mesh family, {role}: the {} mesh's size x {}",
            to_str(item(pay, "base_as")?),
            fmt_f(scale, 4)
        );
        let fixed = P::List(
            with_fix(to_value(item(pay, "commands")?), fix_v)?
                .into_iter()
                .map(from_value)
                .collect(),
        );
        let out = scaled_of(&fixed, scale, &how, &dims_of(pay)?, &engine)?;
        (how, out)
    };
    let commands = P::List(commands);
    let dims3 = dims_of(pay)? == BigInt::from(3);
    let commands = scaled_level(&commands, scale, &how, dims3, &engine)?.unwrap_or(commands);
    let banded = !as_set && !truthy(get(m, "kept")?);
    if banded {
        note += &format!(
            " This level's count sets the family's step: keep it within {}% of about {} cells. A fix that needs \
             more cells than that is not kept here: say it in your report, and the lead puts it on every level.",
            fmt_f(band_of(item(pay, "ratio")?)? * 100.0, 1),
            count_int(cells)?
        );
    }
    let mut out = vec![
        (s("commands"), commands),
        (s("mode"), s(if as_set { "as_set" } else { "fix" })),
        (s("report"), item(pay, "card_numbers")?.clone()),
        (s("parent"), get(pay, "base_build")?.clone()),
        (s("rework_of"), P::Nil),
        (s("note"), P::Str(note)),
    ];
    if banded {
        out.push((s("family_cells"), P::Int(cells.clone())));
        let band = rounded_to(band_of(item(pay, "ratio")?)?, 4);
        out.push((s("family_band"), P::Float(band)));
    }
    Ok(P::Dict(out))
}

/// Port of `family_round` (`src/meshpipeline/application/version_service.py:1546`).
pub fn family_round(pay: Value) -> Result<Value, String> {
    let pay = from_value(pay);
    let mut todo = Vec::new();
    for m in iterate(item(&pay, "plan")?)? {
        if !truthy(get(&m, "kept")?) {
            todo.push(m);
        }
    }
    let mut briefs = Vec::with_capacity(todo.len());
    for m in &todo {
        let scale = float_of(item(m, "scale")?)?;
        let cells = int_of(item(m, "cells")?)?;
        briefs.push(family_brief(&pay, m, scale, &cells, "")?);
    }
    Ok(to_value(&P::Tuple(vec![P::List(todo), P::List(briefs)])))
}

/// `" and ".join(x["role"] for x in items).capitalize()`.
fn roles_said(items: &P) -> Result<String, String> {
    let mut roles = Vec::new();
    for x in iterate(items)? {
        roles.push(item(&x, "role")?.clone());
    }
    Ok(capitalize(&joined(" and ", &roles)?))
}

/// Port of `family_why` (`src/meshpipeline/application/version_service.py:1553`).
pub fn family_why(pay: Value, todo: Value, names: Option<Value>) -> Result<String, String> {
    let (pay, todo) = (from_value(pay), from_value(todo));
    let head = if len_of(&todo)? == 3 {
        "Coarse, medium and fine, ".to_string()
    } else {
        let names = names
            .filter(|n| truthy(&from_value(n.clone())))
            .unwrap_or_else(|| json!({}));
        let base = to_value(item(&pay, "base_build")?);
        let around = format!(
            " around {}, ",
            build_slots_rs::port::said(names, base, false)?
        );
        roles_said(&todo)? + &around
    };
    Ok(format!(
        "{head}ratio {} per direction.",
        fixed2(item(&pay, "ratio")?)?
    ))
}

/// `_added_brief(pay, a)`: an added mesh's brief.
fn added_brief(pay: &P, a: &P) -> Result<P, String> {
    let all = item(pay, "commands")?;
    let mut sized = Vec::new();
    for c in iterate(all)? {
        if !py_eq(get(&c, "op")?, &s("count_target")) {
            sized.push(c);
        }
    }
    let sized = P::List(sized);
    let base = if sized_p(&sized)? {
        sized
    } else {
        P::List(iterate(all)?)
    };
    let why = if truthy(get(a, "size_mm")?) {
        format!(
            "added to the family at the size asked, {} mm",
            fmt_g(float_of(item(a, "size_mm")?)?, 6)
        )
    } else {
        format!(
            "added to the family, every size x {}",
            fmt_f(float_of(item(a, "scale")?)?, 4)
        )
    };
    let P::Dict(mut asked) = pay.clone() else {
        return Err(no_attr(pay, "get"));
    };
    dset(&mut asked, s("base_build"), P::Nil);
    dset(&mut asked, s("commands"), base);
    let scale = float_of(item(a, "scale")?)?;
    let cells = int_of(item(a, "cells")?)?;
    let P::Dict(mut brief) = family_brief(&P::Dict(asked), a, scale, &cells, &why)? else {
        return Err("a brief that is no dict".into());
    };
    dset(&mut brief, s("parent"), get(pay, "base_build")?.clone());
    Ok(P::Dict(brief))
}

/// Port of `added_round` (`src/meshpipeline/application/version_service.py:2014`).
pub fn added_round(pay: Value) -> Result<Value, String> {
    let pay = from_value(pay);
    let mut adds = Vec::new();
    for a in iterate(item(item(&pay, "extend")?, "members")?)? {
        adds.push(P::Dict(dict_of(&a)?));
    }
    let mut briefs = Vec::with_capacity(adds.len());
    for a in &adds {
        briefs.push(added_brief(&pay, a)?);
    }
    let mut most: Option<BigInt> = None;
    for a in &adds {
        let n = int_of(item(a, "cells")?)?;
        if most.as_ref().is_none_or(|m| n > *m) {
            most = Some(n);
        }
    }
    let most = most.ok_or("ValueError: max() iterable argument is empty")?;
    Ok(to_value(&P::Tuple(vec![
        P::List(adds),
        P::List(briefs),
        P::Int(most),
    ])))
}

/// Port of `added_why` (`src/meshpipeline/application/version_service.py:2022`).
pub fn added_why(adds: Value) -> Result<String, String> {
    Ok(roles_said(&from_value(adds))? + " mesh, added to the family.")
}

/// Port of `extended` (`src/meshpipeline/application/version_service.py:2027`).
pub fn extended(pay: Value, adds: Value) -> Result<Value, String> {
    let mut pay = dict_of(&from_value(pay))?;
    let plan = dget(&pay, "plan").ok_or("KeyError: 'plan'")?;
    // (`[*plan, *adds]`)
    let unpacked = |v: &P| {
        iterate(v).map_err(|_| {
            format!(
                "TypeError: Value after * must be an iterable, not {}",
                type_name(v)
            )
        })
    };
    let mut all = unpacked(plan)?;
    all.extend(unpacked(&from_value(adds))?);
    let mut keyed = Vec::with_capacity(all.len());
    for m in all {
        keyed.push((-float_of(item(&m, "scale")?)?, m));
    }
    py_sort(&mut keyed, |a, b| Ok(a.0 < b.0))?;
    dset(
        &mut pay,
        s("plan"),
        P::List(keyed.into_iter().map(|(_, m)| m).collect()),
    );
    dpop(&mut pay, "extend");
    Ok(to_value(&P::Dict(pay)))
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
        assert!(
            matches!(pow_n(&N::I(BigInt::from(10)), 2, false), Ok(N::I(i)) if i == BigInt::from(100))
        );
    }

    #[test]
    fn int_parses_like_python() {
        assert_eq!(parse_int(" -1_000 ", true), Ok(Some(BigInt::from(-1000))));
        assert_eq!(parse_int("1__0", true), Ok(None));
        assert_eq!(parse_int("١٢", true), Ok(Some(BigInt::from(12))));
        assert_eq!(parse_int("١٢", false), Ok(None));
        assert!(parse_int(&"1".repeat(4301), true).is_err());
        assert!(unassigned('\u{378}') && !unassigned('a') && unassigned('\u{10ffff}'));
        assert!(parse_number(json!("v1.2")).is_ok());
    }
}
