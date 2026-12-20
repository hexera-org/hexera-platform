//! The Rust port of `src/meshpipeline/application/build_ledger_data.py`: the data behind the
//! workspace's plots and panels, shaped from a part's builds (as `Build.model_dump(mode="json")`
//! gives them). Values arrive in rust-anything's recording encoding (plain JSON plus one-key `$`
//! markers); every helper answers what CPython 3.12 answers for the value the encoding stands for.

#![forbid(unsafe_code)]

use serde_json::{Map, Value, json};
use std::cmp::Ordering::{self, Equal, Greater, Less};
use unicode_general_category::{GeneralCategory, get_general_category};

type R<T> = Result<T, String>;

/// `FIELDS`: key, label, unit, kind, better ("" for None).
const FIELDS: [(&str, &str, &str, &str, &str); 30] = [
    ("base_size_mm", "Base size", "mm", "setting", ""),
    ("growth", "Growth", "", "setting", ""),
    ("layers", "Layers", "", "setting", ""),
    ("first_layer_mm", "First layer", "mm", "setting", ""),
    ("layer_growth", "Layer growth", "", "setting", ""),
    ("layer_total_mm", "Layer total height", "mm", "setting", ""),
    ("count_target", "Count aimed at", "", "setting", ""),
    ("element_kind", "Element kind", "", "setting", ""),
    ("element_order", "Element order", "", "setting", ""),
    ("volume_mesher", "Volume mesher", "", "setting", ""),
    ("local_sizes", "Local sizes", "", "setting", ""),
    ("cells", "Cells", "", "measure", "low"),
    ("nodes", "Nodes", "", "measure", "low"),
    ("worst_shape", "Worst shape", "", "measure", "high"),
    (
        "under_floor",
        "Cells under the shape floor",
        "",
        "measure",
        "low",
    ),
    ("inverted", "Inverted elements", "", "measure", "low"),
    ("size_min_mm", "Smallest size", "mm", "measure", ""),
    ("size_median_mm", "Median size", "mm", "measure", ""),
    ("size_max_mm", "Largest size", "mm", "measure", ""),
    ("growth_max", "Largest growth", "", "measure", "low"),
    ("layers_built", "Layers built", "", "measure", "high"),
    ("layer_cover_pct", "Layer cover", "%", "measure", "high"),
    (
        "first_layer_built_mm",
        "First layer built",
        "mm",
        "measure",
        "",
    ),
    ("y_plus_est_max", "y+ estimate, highest", "", "measure", ""),
    ("y_plus_est_min", "y+ estimate, lowest", "", "measure", ""),
    (
        "cad_gap_max_mm",
        "Distance to CAD, largest",
        "mm",
        "measure",
        "low",
    ),
    (
        "cells_across_min",
        "Fewest cells across a wall",
        "",
        "measure",
        "high",
    ),
    (
        "max_non_ortho",
        "Worst non-orthogonality",
        "°",
        "measure",
        "low",
    ),
    ("max_skewness", "Worst skewness", "", "measure", "low"),
    ("seconds", "Build time", "s", "measure", "low"),
];
const BUILD_FIELD: &str = "build";
const NEAR: f64 = 0.8;
/// 2**127: past it a float's integer value no longer fits an `i128`.
const BIG: f64 = 1.7014118346046923e38;

// ------------------------------------------------------------------------------- Python values
const MARKERS: [&str; 10] = [
    "$tuple",
    "$set",
    "$dict",
    "$object",
    "$bytes",
    "$int",
    "$num",
    "$path",
    "$utf16",
    "$codepoints",
];

fn marker(v: &Value) -> Option<(&str, &Value)> {
    match v {
        Value::Object(m) if m.len() == 1 => m
            .iter()
            .next()
            .filter(|(k, _)| MARKERS.contains(&k.as_str()))
            .map(|(k, x)| (k.as_str(), x)),
        _ => None,
    }
}

/// A Python mapping: a str-keyed dict, or a dict with other keys as pairs.
enum Mapping<'a> {
    S(&'a Map<String, Value>),
    P(&'a [Value]),
}

impl<'a> Mapping<'a> {
    fn items(&self) -> Vec<(Value, &'a Value)> {
        match self {
            Self::S(m) => m
                .iter()
                .map(|(k, v)| (Value::String(k.clone()), v))
                .collect(),
            Self::P(p) => p
                .iter()
                .filter_map(|kv| match kv.as_array()?.as_slice() {
                    [k, v] => Some((k.clone(), v)),
                    _ => None,
                })
                .collect(),
        }
    }

    /// `m.get(key)` for a hashable key, by Python equality.
    fn find(&self, key: &Value) -> Option<&'a Value> {
        match self {
            Self::S(m) => key.as_str().and_then(|k| m.get(k)),
            Self::P(p) => p.iter().find_map(|kv| match kv.as_array()?.as_slice() {
                [k, v] if py_eq(k, key) => Some(v),
                _ => None,
            }),
        }
    }
}

fn mapping(v: &Value) -> Option<Mapping<'_>> {
    match (marker(v), v) {
        (Some(("$object", Value::Object(m))), _) | (None, Value::Object(m)) => Some(Mapping::S(m)),
        (Some(("$dict", Value::Array(p))), _) => Some(Mapping::P(p)),
        _ => None,
    }
}

fn type_name(v: &Value) -> &'static str {
    match (marker(v), v) {
        (Some(("$tuple", _)), _) => "tuple",
        (Some(("$set", _)), _) => "set",
        (Some(("$bytes", _)), _) => "bytes",
        (Some(("$int", _)), _) => "int",
        (Some(("$num", _)), _) => "float",
        (Some(("$path", _)), _) => "PosixPath",
        (Some(("$utf16" | "$codepoints", _)), _) => "str",
        (_, Value::Null) => "NoneType",
        (_, Value::Bool(_)) => "bool",
        (_, Value::Number(n)) if n.is_f64() => "float",
        (_, Value::Number(_)) => "int",
        (_, Value::String(_)) => "str",
        (_, Value::Array(_)) => "list",
        (_, Value::Object(_)) => "dict",
    }
}

fn attr(v: &Value, name: &str) -> String {
    format!(
        "AttributeError: '{}' object has no attribute '{name}'",
        type_name(v)
    )
}

fn truthy(v: &Value) -> bool {
    match (marker(v), v) {
        (Some(("$num", Value::String(s))), _) => s != "-0",
        (Some(("$tuple" | "$set" | "$dict" | "$bytes", Value::Array(a))), _) => !a.is_empty(),
        (Some(("$object", Value::Object(m))), _) => !m.is_empty(),
        (Some(_), _) => true,
        (_, Value::Null) => false,
        (_, Value::Bool(b)) => *b,
        (_, Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        (_, Value::String(s)) => !s.is_empty(),
        (_, Value::Array(a)) => !a.is_empty(),
        (_, Value::Object(m)) => !m.is_empty(),
    }
}

/// `m.get(name)`; `AttributeError` when `m` is no mapping.
fn get<'a>(m: &'a Value, name: &str) -> R<Option<&'a Value>> {
    let map = mapping(m).ok_or_else(|| attr(m, "get"))?;
    Ok(map.find(&Value::String(name.into())))
}

/// `(v or {}).items()`.
fn items(v: Option<&Value>) -> R<Vec<(Value, &Value)>> {
    match v.filter(|v| truthy(v)) {
        None => Ok(vec![]),
        Some(v) => mapping(v)
            .map(|m| m.items())
            .ok_or_else(|| attr(v, "items")),
    }
}

/// `list(v or [])`.
fn list(v: Option<&Value>) -> R<Vec<Value>> {
    match v.filter(|v| truthy(v)) {
        None => Ok(vec![]),
        Some(v) => iter(v),
    }
}

/// `list(v)`.
fn iter(v: &Value) -> R<Vec<Value>> {
    match (marker(v), v) {
        (Some(("$tuple" | "$set" | "$bytes", Value::Array(a))), _) | (None, Value::Array(a)) => {
            Ok(a.clone())
        }
        (None, Value::String(s)) => Ok(s.chars().map(|c| Value::String(c.into())).collect()),
        _ => match mapping(v) {
            Some(m) => Ok(m.items().into_iter().map(|(k, _)| k).collect()),
            None => Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(v)
            )),
        },
    }
}

/// `hash(v)` only for its `TypeError`.
fn hash(v: &Value) -> R<()> {
    fn unhashable(v: &Value) -> Option<&'static str> {
        match (marker(v), v) {
            (Some(("$tuple", Value::Array(a))), _) => a.iter().find_map(unhashable),
            (Some(("$set", _)), _) => Some("set"),
            (Some(("$dict" | "$object", _)), _) | (None, Value::Object(_)) => Some("dict"),
            (None, Value::Array(_)) => Some("list"),
            _ => None,
        }
    }
    unhashable(v).map_or(Ok(()), |t| {
        Err(format!("TypeError: unhashable type: '{t}'"))
    })
}

/// `a == b` for hashable values where Python compares by identity first (dict and set lookups,
/// tuple items). Every NaN the recording (and `json.loads`) gives is the one `float('nan')`
/// object, so a NaN is the same as a NaN there.
fn py_eq(a: &Value, b: &Value) -> bool {
    if let (Some(x), Some(y)) = (num(a, true), num(b, true)) {
        let nan = |n| matches!(n, N::F(f) if f.is_nan());
        return (nan(x) && nan(y)) || num_cmp(x, y) == Some(Equal);
    }
    match (marker(a), marker(b), a, b) {
        (Some(("$tuple", Value::Array(x))), Some(("$tuple", Value::Array(y))), _, _) => {
            x.len() == y.len() && x.iter().zip(y).all(|(p, q)| py_eq(p, q))
        }
        _ => a == b,
    }
}

// ------------------------------------------------------------------------------------- numbers
/// A Python number: an int, an int past `i128` (its float value), or a float.
#[derive(Clone, Copy, Debug)]
enum N {
    I(i128),
    B(f64),
    F(f64),
}

/// `v` when `isinstance(v, (int, float))` (bools only with `bools`).
fn num(v: &Value, bools: bool) -> Option<N> {
    match (marker(v), v) {
        (_, Value::Bool(b)) if bools => Some(N::I(i128::from(*b))),
        (_, Value::Number(n)) => Some(match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => N::I(i.into()),
            (_, Some(u)) => N::I(u.into()),
            _ => N::F(n.as_f64()?),
        }),
        (Some(("$int", Value::String(s))), _) => Some(
            s.parse::<i128>()
                .map_or_else(|_| N::B(s.parse().unwrap_or(f64::NAN)), N::I),
        ),
        (Some(("$num", Value::String(s))), _) => Some(N::F(match s.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        })),
        _ => None,
    }
}

/// `float(n)`.
fn to_f(n: N) -> R<f64> {
    match n {
        N::I(i) => Ok(i as f64),
        N::B(f) if f.is_infinite() => {
            Err("OverflowError: int too large to convert to float".into())
        }
        N::B(f) | N::F(f) => Ok(f),
    }
}

/// A float against an int, exactly, as Python compares them.
fn cmp_fi(x: f64, i: i128) -> Option<Ordering> {
    let t = x.trunc();
    if x.is_nan() {
        None
    } else if t >= BIG {
        Some(Greater)
    } else if t < -BIG {
        Some(Less)
    } else {
        Some((t as i128).cmp(&i).then(x.partial_cmp(&t)?))
    }
}

fn num_cmp(a: N, b: N) -> Option<Ordering> {
    match (a, b) {
        (N::I(x), N::I(y)) => Some(x.cmp(&y)),
        (N::F(x) | N::B(x), N::I(i)) => cmp_fi(x, i),
        (N::I(i), N::F(x) | N::B(x)) => cmp_fi(x, i).map(Ordering::reverse),
        (N::F(x) | N::B(x), N::F(y) | N::B(y)) => x.partial_cmp(&y),
    }
}

/// A float as the recording writes it.
fn fl(x: f64) -> Value {
    match x {
        x if x.is_nan() => json!({"$num": "NaN"}),
        x if x.is_infinite() => json!({"$num": if x > 0.0 { "Infinity" } else { "-Infinity" }}),
        x if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
        x => json!(x),
    }
}

/// An int as the recording writes it.
fn out_int(n: N) -> Value {
    match n {
        N::I(i) => i64::try_from(i).map_or_else(|_| json!({"$int": i.to_string()}), |i| json!(i)),
        N::B(f) | N::F(f) => json!({"$int": format!("{f:.0}")}),
    }
}

/// `int(n)` for a number.
fn int_n(n: N) -> R<N> {
    match n {
        N::F(f) if f.is_nan() => Err("ValueError: cannot convert float NaN to integer".into()),
        N::F(f) if f.is_infinite() => {
            Err("OverflowError: cannot convert float infinity to integer".into())
        }
        N::F(f) if f.trunc().abs() < BIG => Ok(N::I(f.trunc() as i128)),
        N::F(f) => Ok(N::B(f.trunc())),
        n => Ok(n),
    }
}

/// `int(v)`.
fn int_of(v: &Value) -> R<N> {
    if let Some(n) = num(v, true) {
        return int_n(n);
    }
    match v {
        Value::String(s) => parse_int(s).ok_or_else(|| {
            format!(
                "ValueError: invalid literal for int() with base 10: {}",
                repr_str(s)
            )
        }),
        _ => Err(format!(
            "TypeError: int() argument must be a string, a bytes-like object or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `float(v)`.
fn float_of(v: &Value) -> R<f64> {
    if let Some(n) = num(v, true) {
        return to_f(n);
    }
    match v {
        Value::String(s) => parse_float(s).ok_or_else(|| {
            format!(
                "ValueError: could not convert string to float: {}",
                repr_str(s)
            )
        }),
        _ => Err(format!(
            "TypeError: float() argument must be a string or a real number, not '{}'",
            type_name(v)
        )),
    }
}

/// `str.isspace` for one character.
fn is_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `_PyUnicode_TransformDecimalAndSpaceToASCII` and the strip of ASCII whitespace after it: what
/// `int()` and `float()` parse.
fn ascii(s: &str) -> String {
    let digit = |c: char| {
        let nd = |c: char| get_general_category(c) == GeneralCategory::DecimalNumber;
        nd(c).then(|| {
            let back = (1..)
                .take_while(|k| {
                    (c as u32)
                        .checked_sub(*k)
                        .and_then(char::from_u32)
                        .is_some_and(nd)
                })
                .count();
            char::from(b'0' + (back % 10) as u8)
        })
    };
    let t: String = s
        .chars()
        .map(|c| match c {
            c if c < '\u{7f}' => c,
            c if is_space(c) => ' ',
            c => digit(c).unwrap_or('?'),
        })
        .collect();
    t.trim_matches([' ', '\t', '\n', '\x0b', '\x0c', '\r'])
        .to_string()
}

/// Underscores only between two digits, as Python's number parsing allows them.
fn underscores_ok(t: &str) -> bool {
    let b = t.as_bytes();
    let digit = |j: Option<usize>| j.and_then(|j| b.get(j)).is_some_and(u8::is_ascii_digit);
    (0..b.len()).all(|i| b[i] != b'_' || (digit(i.checked_sub(1)) && digit(Some(i + 1))))
}

fn parse_int(s: &str) -> Option<N> {
    let t = ascii(s);
    let body = t.strip_prefix(['+', '-']).unwrap_or(&t);
    let ok = !body.is_empty() && body.bytes().all(|b| b.is_ascii_digit() || b == b'_');
    if !ok || !underscores_ok(body) {
        return None;
    }
    let d = format!(
        "{}{}",
        if t.starts_with('-') { "-" } else { "" },
        body.replace('_', "")
    );
    Some(
        d.parse::<i128>()
            .map_or_else(|_| N::B(d.parse().unwrap_or(f64::NAN)), N::I),
    )
}

fn parse_float(s: &str) -> Option<f64> {
    let t = ascii(s);
    underscores_ok(&t)
        .then(|| t.replace('_', "").parse().ok())
        .flatten()
}

// ----------------------------------------------------------------------------------- str / repr
fn is_printable(c: char) -> bool {
    !matches!(c as u32,
        0x00..=0x1f | 0x7f..=0xa0 | 0xad | 0x600..=0x605 | 0x61c | 0x6dd | 0x70f | 0x890..=0x891
        | 0x8e2 | 0x1680 | 0x180e | 0x2000..=0x200f | 0x2028..=0x202f | 0x205f..=0x2064
        | 0x2066..=0x206f | 0x3000 | 0xe000..=0xf8ff | 0xfeff | 0xfff9..=0xfffb | 0x110bd | 0x110cd
        | 0x13430..=0x1343f | 0x1bca0..=0x1bca3 | 0x1d173..=0x1d17a | 0xe0001 | 0xe0020..=0xe007f
        | 0xf0000..=0x10ffff)
}

fn repr_str(s: &str) -> String {
    let q = if s.contains('\'') && !s.contains('"') {
        '"'
    } else {
        '\''
    };
    let mut out = String::from(q);
    for c in s.chars() {
        match c {
            '\\' => out.push_str("\\\\"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            '\t' => out.push_str("\\t"),
            c if c == q => out.extend(['\\', c]),
            c if is_printable(c) => out.push(c),
            c if (c as u32) < 0x100 => out.push_str(&format!("\\x{:02x}", c as u32)),
            c if (c as u32) < 0x10000 => out.push_str(&format!("\\u{:04x}", c as u32)),
            c => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(q);
    out
}

fn repr_bytes(b: &[Value]) -> String {
    let b: Vec<u8> = b
        .iter()
        .filter_map(|x| u8::try_from(x.as_u64()?).ok())
        .collect();
    let q = if b.contains(&b'\'') && !b.contains(&b'"') {
        b'"'
    } else {
        b'\''
    };
    let body: String = b
        .iter()
        .map(|&c| match c {
            b'\\' => "\\\\".into(),
            b'\n' => "\\n".into(),
            b'\r' => "\\r".into(),
            b'\t' => "\\t".into(),
            c if c == q => format!("\\{}", char::from(c)),
            0x20..=0x7e => char::from(c).to_string(),
            c => format!("\\x{c:02x}"),
        })
        .collect();
    format!("b{q}{body}{q}", q = char::from(q))
}

/// `repr(x)` for a float.
fn repr_float(x: f64) -> String {
    if !x.is_finite() {
        return (if x.is_nan() {
            "nan"
        } else if x > 0.0 {
            "inf"
        } else {
            "-inf"
        })
        .into();
    }
    let sci = format!("{x:e}");
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let (sign, mant) = mant.strip_prefix('-').map_or(("", mant), |m| ("-", m));
    let digits: String = mant.chars().filter(char::is_ascii_digit).collect();
    if !(-4..16).contains(&exp) {
        return format!(
            "{sign}{mant}e{}{:02}",
            if exp < 0 { '-' } else { '+' },
            exp.abs()
        );
    }
    let point = exp + 1;
    let body = if point <= 0 {
        format!("0.{}{digits}", "0".repeat(point.unsigned_abs() as usize))
    } else {
        let p = point as usize;
        if digits.len() <= p {
            format!("{digits}{}.0", "0".repeat(p - digits.len()))
        } else {
            format!("{}.{}", &digits[..p], &digits[p..])
        }
    };
    format!("{sign}{body}")
}

fn repr(v: &Value) -> String {
    let seq = |a: &[Value]| a.iter().map(repr).collect::<Vec<_>>().join(", ");
    match (marker(v), v) {
        (Some(("$tuple", Value::Array(a))), _) if a.len() == 1 => format!("({},)", repr(&a[0])),
        (Some(("$tuple", Value::Array(a))), _) => format!("({})", seq(a)),
        (Some(("$set", Value::Array(a))), _) if a.is_empty() => "set()".into(),
        (Some(("$set", Value::Array(a))), _) => format!("{{{}}}", seq(a)),
        (Some(("$bytes", Value::Array(a))), _) => repr_bytes(a),
        (Some(("$int", Value::String(s))), _) => s.clone(),
        (Some(("$path", Value::String(p))), _) => format!("PosixPath({})", repr_str(p)),
        (Some(("$dict" | "$object", _)), _) | (None, Value::Object(_)) => {
            let m = mapping(v).map(|m| m.items()).unwrap_or_default();
            let body: Vec<String> = m
                .iter()
                .map(|(k, x)| format!("{}: {}", repr(k), repr(x)))
                .collect();
            format!("{{{}}}", body.join(", "))
        }
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => (if *b { "True" } else { "False" }).into(),
        (_, Value::String(s)) => repr_str(s),
        (_, Value::Array(a)) => format!("[{}]", seq(a)),
        _ => match num(v, false) {
            Some(N::F(f)) => repr_float(f),
            _ => v.to_string(),
        },
    }
}

/// `str(v)`.
fn to_str(v: &Value) -> String {
    match (marker(v), v) {
        (Some(("$path", Value::String(p))), _) | (None, Value::String(p)) => p.clone(),
        _ => repr(v),
    }
}

// ---------------------------------------------------------------------------------- formatting
/// `format(x, f".{p}g")`.
fn fmt_g(x: f64, p: usize) -> String {
    if !x.is_finite() {
        return repr_float(x);
    }
    if x == 0.0 {
        return (if x.is_sign_negative() { "-0" } else { "0" }).into();
    }
    let s = format!("{:.*e}", p - 1, x);
    let (m, e) = s.split_once('e').unwrap_or((&s, "0"));
    let e: i32 = e.parse().unwrap_or(0);
    let (sign, m) = m.strip_prefix('-').map_or(("", m), |m| ("-", m));
    let d: String = m.chars().filter(char::is_ascii_digit).collect();
    if (-4..p as i32).contains(&e) {
        let (int, frac) = if e >= 0 {
            let (i, f) = d.split_at(e as usize + 1);
            (i.to_string(), f.to_string())
        } else {
            ("0".into(), format!("{}{d}", "0".repeat((-e - 1) as usize)))
        };
        let frac = frac.trim_end_matches('0');
        return if frac.is_empty() {
            format!("{sign}{int}")
        } else {
            format!("{sign}{int}.{frac}")
        };
    }
    let frac = d[1..].trim_end_matches('0');
    let dot = if frac.is_empty() { "" } else { "." };
    format!(
        "{sign}{}{dot}{frac}e{}{:02}",
        &d[..1],
        if e < 0 { '-' } else { '+' },
        e.abs()
    )
}

/// `f"{i:,}"` for an int's decimal digits.
fn commas(d: &str) -> String {
    let (sign, mag) = d.strip_prefix('-').map_or(("", d), |m| ("-", m));
    let groups: Vec<&str> = mag
        .as_bytes()
        .rchunks(3)
        .rev()
        .filter_map(|c| std::str::from_utf8(c).ok())
        .collect();
    format!("{sign}{}", groups.join(","))
}

/// `_fmt(v)` for a number `v` (`n` is its value).
fn fmt(v: &Value, n: N) -> R<String> {
    let N::F(f) = n else {
        let d = match marker(v) {
            Some((_, Value::String(s))) => s.clone(),
            _ => v.to_string(),
        };
        if d.trim_start_matches('-').len() < 7 {
            return Ok(commas(&d));
        }
        let q: f64 = format!("{d}e-6")
            .parse()
            .map_err(|e| format!("ValueError: {e}"))?;
        if q.is_infinite() {
            return Err("OverflowError: integer division result too large for a float".into());
        }
        return Ok(format!("{} M", fmt_g(q, 3)));
    };
    Ok(if f.abs() >= 1e6 {
        format!("{} M", fmt_g(f / 1e6, 3))
    } else if f.fract() == 0.0 {
        commas(&(f as i64).to_string())
    } else if f.abs() < 1.0 {
        let two = format!("{f:.2}");
        if two.parse::<f64>() == Ok(f) {
            two
        } else {
            fmt_g(f, 3)
        }
    } else {
        fmt_g(f, 4)
    })
}

// -------------------------------------------------------------------------------------- fields
/// The first character in title case, as `str.capitalize` writes it.
fn title(c: char) -> String {
    let u = c as u32;
    let s = match u {
        0x1c4..=0x1c6 => "\u{1c5}",
        0x1c7..=0x1c9 => "\u{1c8}",
        0x1ca..=0x1cc => "\u{1cb}",
        0x1f1..=0x1f3 => "\u{1f2}",
        0xdf => "Ss",
        0xfb00 => "Ff",
        0xfb01 => "Fi",
        0xfb02 => "Fl",
        0xfb03 => "Ffi",
        0xfb04 => "Ffl",
        0xfb05 | 0xfb06 => "St",
        0x587 => "\u{535}\u{582}",
        0xfb13 => "\u{544}\u{576}",
        0xfb14 => "\u{544}\u{565}",
        0xfb15 => "\u{544}\u{56b}",
        0xfb16 => "\u{54e}\u{576}",
        0xfb17 => "\u{544}\u{56d}",
        0x1fb2 => "\u{1fba}\u{345}",
        0x1fb4 => "\u{386}\u{345}",
        0x1fb7 => "\u{391}\u{342}\u{345}",
        0x1fc2 => "\u{1fca}\u{345}",
        0x1fc4 => "\u{389}\u{345}",
        0x1fc7 => "\u{397}\u{342}\u{345}",
        0x1ff2 => "\u{1ffa}\u{345}",
        0x1ff4 => "\u{38f}\u{345}",
        0x1ff7 => "\u{3a9}\u{342}\u{345}",
        0x1fb3 => "\u{1fbc}",
        0x1fc3 => "\u{1fcc}",
        0x1ff3 => "\u{1ffc}",
        0x10d0..=0x10fa
        | 0x10fd..=0x10ff
        | 0x1f88..=0x1f8f
        | 0x1f98..=0x1f9f
        | 0x1fa8..=0x1faf
        | 0x1fbc
        | 0x1fcc
        | 0x1ffc => return c.to_string(),
        0x1f80..=0x1f87 | 0x1f90..=0x1f97 | 0x1fa0..=0x1fa7 => {
            return char::from_u32(u + 8).map_or_else(String::new, String::from);
        }
        _ => return c.to_uppercase().collect(),
    };
    s.into()
}

/// `str.capitalize`: the first character in title case, the rest in lower case (with the whole
/// string as the context of a final sigma).
fn capitalize(s: &str) -> String {
    let Some(first) = s.chars().next() else {
        return String::new();
    };
    let lower = s.to_lowercase();
    let skip: usize = first.to_lowercase().map(char::len_utf8).sum();
    title(first) + &lower[skip..]
}

fn info(key: &str) -> Value {
    let (label, unit, kind, better) = FIELDS.iter().find(|f| f.0 == key).map_or_else(
        || (capitalize(&key.replace('_', " ")), "", "measure", ""),
        |f| (f.1.to_string(), f.2, f.3, f.4),
    );
    let mut out = json!({"key": key, "label": label, "unit": unit, "kind": kind});
    if !better.is_empty() {
        out["better"] = json!(better);
    }
    out
}

/// A fact key as `field_info` takes it: a str, else the `AttributeError` of `key.replace`.
fn str_key(k: &Value) -> R<&str> {
    match k {
        Value::String(s) => Ok(s),
        _ => Err(attr(k, "replace")),
    }
}

/// `(0 if setting else 1, catalogue index or 10_000)`.
fn rank(key: &str) -> (u8, usize) {
    FIELDS
        .iter()
        .position(|f| f.0 == key)
        .map_or((1, 10_000), |i| (u8::from(FIELDS[i].3 != "setting"), i))
}

/// Port of `field_info`.
pub fn field_info(key: String) -> Result<Value, String> {
    Ok(info(&key))
}

/// Port of `fields_of`.
pub fn fields_of(builds: Value) -> Result<Vec<Value>, String> {
    let mut have: Vec<Value> = vec![];
    for b in &iter(&builds)? {
        for (k, v) in items(get(b, "facts")?)? {
            if !v.is_null() && !have.iter().any(|h| py_eq(h, &k)) {
                have.push(k);
            }
        }
    }
    let mut keys = have
        .iter()
        .map(|k| Ok((rank(str_key(k)?), str_key(k)?)))
        .collect::<R<Vec<_>>>()?;
    keys.sort();
    Ok(keys.into_iter().map(|(_, k)| info(k)).collect())
}

// -------------------------------------------------------------------------------------- series
/// `_value(build, key)`.
fn value(b: &Value, key: &Value) -> R<Value> {
    if !truthy(key) {
        return Ok(Value::Null);
    }
    if key.as_str() == Some(BUILD_FIELD) {
        return Ok(get(b, "number")?.cloned().unwrap_or(Value::Null));
    }
    let m = match get(b, "facts")?.filter(|f| truthy(f)) {
        None => None,
        Some(f) => Some(mapping(f).ok_or_else(|| attr(f, "get"))?),
    };
    hash(key)?;
    Ok(m.and_then(|m| m.find(key)).cloned().unwrap_or(Value::Null))
}

/// `int(b.get("number") or 0)`.
fn number(b: &Value) -> R<N> {
    match get(b, "number")?.filter(|n| truthy(n)) {
        None => Ok(N::I(0)),
        Some(n) => int_of(n),
    }
}

/// The names of the checks whose result is one of `results`.
fn names(checks: &[Value], results: &[&str]) -> R<Vec<Value>> {
    let mut out = vec![];
    for c in checks {
        let r = get(c, "result")?;
        if r.and_then(Value::as_str)
            .is_some_and(|r| results.contains(&r))
        {
            out.push(Value::String(to_str(
                get(c, "name")?.unwrap_or(&Value::Null),
            )));
        }
    }
    Ok(out)
}

/// Port of `series_of`.
pub fn series_of(spec: Value, builds: Value) -> Result<Value, String> {
    let sget = |k: &str| get(&spec, k).map(|v| v.cloned().unwrap_or(Value::Null));
    let kind_v = sget("kind")?;
    let kind = if truthy(&kind_v) {
        to_str(&kind_v)
    } else {
        "scatter".into()
    };
    let want: Vec<N> = list(Some(&sget("builds")?))?
        .iter()
        .filter_map(|n| num(n, false).filter(|n| !matches!(n, N::F(_))))
        .collect();
    let builds = iter(&builds)?;
    let mut chosen: Vec<&Value> = vec![];
    for b in &builds {
        if want.is_empty() || {
            let n = number(b)?;
            want.iter().any(|w| num_cmp(*w, n) == Some(Equal))
        } {
            chosen.push(b);
        }
    }
    let (mut x_key, y_key) = (sget("x")?, sget("y")?);
    if kind == "bar" && !truthy(&x_key) {
        x_key = json!(BUILD_FIELD);
    }
    let with_checks = get(&spec, "checks")? != Some(&Value::Bool(false));
    let mut sorted = chosen
        .iter()
        .map(|b| Ok((number(b)?, *b)))
        .collect::<R<Vec<_>>>()?;
    sorted.sort_by(|a, b| num_cmp(a.0, b.0).unwrap_or(Equal));
    let mut points = vec![];
    for (_, b) in sorted {
        let (x, y) = (value(b, &x_key)?, value(b, &y_key)?);
        if x.is_null() || (kind != "histogram" && y.is_null()) {
            continue;
        }
        let checks = if with_checks {
            list(get(b, "checks")?)?
        } else {
            vec![]
        };
        let n = get(b, "number")?.ok_or_else(|| "KeyError: 'number'".to_string())?;
        let mut point = json!({"build": out_int(int_of(n)?), "x": x,
            "y": if kind != "histogram" { y } else { Value::Null },
            "c": value(b, &sget("colour_by")?)?, "line": value(b, &sget("lines_by")?)?,
            "fails": names(&checks, &["failed", "not_measured"])?});
        let unmeasured = names(&checks, &["not_measured"])?;
        if !unmeasured.is_empty() {
            point["unmeasured"] = Value::Array(unmeasured);
        }
        points.push(point);
    }
    let limits = if with_checks {
        limits(&chosen, &fields_set(&[&x_key, &y_key])?)?
    } else {
        vec![]
    };
    let mut out = json!({"points": points, "limits": limits});
    let spread = if kind == "scatter" || kind == "line" {
        spread(&chosen, &x_key, &y_key)?
    } else {
        vec![]
    };
    if !spread.is_empty() {
        out["spread"] = Value::Array(spread);
    }
    Ok(out)
}

/// `{k for k in keys if k}`.
fn fields_set<'a>(keys: &[&'a Value]) -> R<Vec<&'a Value>> {
    let fields: Vec<&Value> = keys.iter().copied().filter(|k| truthy(k)).collect();
    fields.iter().try_for_each(|k| hash(k))?;
    Ok(fields)
}

fn limits(builds: &[&Value], fields: &[&Value]) -> R<Vec<Value>> {
    let mut seen: Vec<[Value; 3]> = vec![];
    let mut out = vec![];
    for b in builds {
        for c in list(get(b, "checks")?)? {
            let g = |k| get(&c, k).map(|v| v.cloned().unwrap_or(Value::Null));
            let (f, op, lim) = (g("field")?, g("op")?, g("limit")?);
            if marker(&f).is_none_or(|(m, _)| m != "$set") {
                hash(&f)?;
            }
            if !fields.iter().any(|k| py_eq(k, &f)) {
                continue;
            }
            let Some(n) = num(&lim, false) else { continue };
            hash(&op)?;
            if seen
                .iter()
                .any(|[a, b, c]| py_eq(a, &f) && py_eq(b, &op) && py_eq(c, &lim))
            {
                continue;
            }
            let label = format!("limit {}", fmt(&lim, n)?);
            out.push(json!({"field": f, "op": op, "value": lim, "label": label}));
            seen.push([f, op, lim]);
        }
    }
    Ok(out)
}

/// Port of `limits_of`.
pub fn limits_of(builds: Value, keys: Value) -> Result<Vec<Value>, String> {
    let keys = iter(&keys)?;
    let fields = fields_set(&keys.iter().collect::<Vec<_>>())?;
    limits(&iter(&builds)?.iter().collect::<Vec<_>>(), &fields)
}

fn spread(builds: &[&Value], x_key: &Value, y_key: &Value) -> R<Vec<Value>> {
    type Group<'a> = (Vec<(String, Value)>, Vec<&'a Value>);
    let mut groups: Vec<Group> = vec![];
    for b in builds {
        let mut s = vec![];
        for (k, v) in items(get(b, "facts")?)? {
            let k = str_key(&k)?;
            if rank(k).0 == 0 {
                s.push((k.to_string(), v.clone()));
            }
        }
        s.sort_by(|a, b| a.0.cmp(&b.0));
        if s.is_empty() || value(b, x_key)?.is_null() || num(&value(b, y_key)?, true).is_none() {
            continue;
        }
        for (_, v) in &s {
            hash(v)?;
        }
        let same = |g: &&mut Group| {
            g.0.len() == s.len()
                && g.0
                    .iter()
                    .zip(&s)
                    .all(|(a, c)| a.0 == c.0 && py_eq(&a.1, &c.1))
        };
        match groups.iter_mut().find(same) {
            Some(g) => g.1.push(b),
            None => groups.push((s, vec![b])),
        }
    }
    let mut out = vec![];
    for (_, members) in groups.iter().filter(|g| g.1.len() >= 2) {
        let ys = members
            .iter()
            .map(|b| float_of(&value(b, y_key)?))
            .collect::<R<Vec<f64>>>()?;
        let lo = ys[1..]
            .iter()
            .fold(ys[0], |m, &y| if y < m { y } else { m });
        let hi = ys[1..]
            .iter()
            .fold(ys[0], |m, &y| if y > m { y } else { m });
        out.push(json!({"x": value(members[0], x_key)?, "y_min": fl(lo), "y_max": fl(hi), "n": members.len()}));
    }
    Ok(out)
}

/// Port of `spread_of`.
pub fn spread_of(builds: Value, x_key: Value, y_key: Value) -> Result<Vec<Value>, String> {
    spread(&iter(&builds)?.iter().collect::<Vec<_>>(), &x_key, &y_key)
}

// ----------------------------------------------------------------------------------- histogram
/// `a - b`: exact for two ints, else in floats.
fn sub(a: N, b: N) -> R<N> {
    match (a, b) {
        (N::I(x), N::I(y)) if x.checked_sub(y).is_some() => Ok(N::I(x - y)),
        _ => Ok(N::F(to_f(a)? - to_f(b)?)),
    }
}

fn band(mid: f64, limit: Option<N>, low: bool, best: Option<N>, past: bool) -> R<&'static str> {
    let Some(lim) = limit.filter(|_| !past) else {
        return Ok(if past { "past" } else { "ok" });
    };
    let near = |c: bool| if c { "near" } else { "ok" };
    if low {
        if matches!(num_cmp(N::F(mid), lim), Some(Less | Equal)) {
            return Ok("past");
        }
        if let Some(best) = best {
            let bad = to_f(best)? - mid;
            let lim_bad = sub(best, lim)?;
            let pos = num_cmp(lim_bad, N::I(0)) == Some(Greater);
            return Ok(near(pos && bad >= NEAR * to_f(lim_bad)?));
        }
        return Ok(near(mid <= to_f(lim)? / NEAR));
    }
    if matches!(num_cmp(N::F(mid), lim), Some(Greater | Equal)) {
        return Ok("past");
    }
    Ok(near(mid >= NEAR * to_f(lim)?))
}

/// `sum(items)` as CPython 3.12 adds: exact ints while they fit a C long, then floats with
/// Neumaier's compensation (ints added plainly), then plain `+`.
fn py_sum(items: &[Value]) -> R<N> {
    fn add(a: N, v: &Value) -> R<N> {
        match (a, num(v, true)) {
            (N::I(x), Some(N::I(y))) if x.checked_add(y).is_some() => Ok(N::I(x + y)),
            (a, Some(b)) => Ok(N::F(to_f(a)? + to_f(b)?)),
            (a, None) => Err(format!(
                "TypeError: unsupported operand type(s) for +: '{}' and '{}'",
                if matches!(a, N::F(_)) { "float" } else { "int" },
                type_name(v)
            )),
        }
    }
    let long = |n: Option<N>| match n {
        Some(N::I(b)) => i64::try_from(b).ok(),
        _ => None,
    };
    let mut it = items.iter();
    let mut i: i64 = 0;
    let mut acc = loop {
        let Some(v) = it.next() else {
            return Ok(N::I(i.into()));
        };
        match long(num(v, true)).and_then(|b| i.checked_add(b)) {
            Some(s) => i = s,
            None => break add(N::I(i.into()), v)?,
        }
    };
    if let N::F(mut f) = acc {
        let mut c = 0.0;
        loop {
            let v = it.next();
            let n = v.and_then(|v| num(v, true));
            if let Some(N::F(x)) = n {
                let t = f + x;
                c += if f.abs() >= x.abs() {
                    (f - t) + x
                } else {
                    (x - t) + f
                };
                f = t;
            } else if let Some(b) = long(n) {
                f += b as f64;
            } else {
                if c != 0.0 && c.is_finite() {
                    f += c;
                }
                match v {
                    None => return Ok(N::F(f)),
                    Some(v) => acc = add(N::F(f), v)?,
                }
                break;
            }
        }
    }
    for v in it {
        acc = add(acc, v)?;
    }
    Ok(acc)
}

/// `list.sort` on float keys as CPython sorts a list under 64 items: the first natural run
/// (a strictly descending one reversed), then binary insertion, comparing with `<` only.
fn sort_by_key(v: &mut Vec<(f64, Value)>) {
    let n = v.len();
    if n < 2 {
        return;
    }
    let mut run = 2;
    if v[1].0 < v[0].0 {
        while run < n && v[run].0 < v[run - 1].0 {
            run += 1;
        }
        v[..run].reverse();
    } else {
        while run < n && v[run].0.partial_cmp(&v[run - 1].0) != Some(Less) {
            run += 1;
        }
    }
    for start in run..n {
        let (mut l, mut r) = (0, start);
        while l < r {
            let p = l + (r - l) / 2;
            if v[start].0 < v[p].0 {
                r = p
            } else {
                l = p + 1
            }
        }
        let item = v.remove(start);
        v.insert(l, item);
    }
}

/// Port of `histogram_of`.
pub fn histogram_of(surface: Option<Value>, measure: String) -> Result<Option<Value>, String> {
    let empty = json!({});
    let surface = surface.as_ref().filter(|s| truthy(s)).unwrap_or(&empty);
    let sub_map = |m: &Value, k: &str| -> R<Value> {
        Ok(get(m, k)?
            .filter(|v| mapping(v).is_some())
            .cloned()
            .unwrap_or(json!({})))
    };
    let qf = sub_map(surface, "quality_fields")?;
    let metrics = sub_map(&qf, "metrics")?;
    let Some(md) = get(&metrics, &measure)?.filter(|v| mapping(v).is_some()) else {
        return Ok(None);
    };
    let Some(sp) =
        (if truthy(md) { get(md, "spread")? } else { None }).filter(|v| mapping(v).is_some())
    else {
        return Ok(None);
    };
    let edges = list(get(sp, "edges")?)?;
    let counts = list(get(sp, "counts")?)?;
    let zeros = Value::Array(vec![json!(0); counts.len()]);
    let past_counts = list(Some(
        get(sp, "past_counts")?
            .filter(|p| truthy(p))
            .unwrap_or(&zeros),
    ))?;
    if edges.len() != counts.len() + 1 {
        return Ok(None);
    }
    let lim_v = get(md, "limit")?.filter(|l| num(l, false).is_some());
    let limit = lim_v.and_then(|l| num(l, false));
    let low = get(md, "low")?.is_some_and(truthy)
        || (edges.len() > 1 && float_of(&edges[0])? > float_of(&edges[edges.len() - 1])?);
    let best = get(md, "best")?.and_then(|b| num(b, true));
    let mut bins = vec![];
    for (i, c) in counts.iter().enumerate() {
        let (a, b) = (float_of(&edges[i])?, float_of(&edges[i + 1])?);
        let (lo, hi) = (if b < a { b } else { a }, if b > a { b } else { a });
        let count = out_int(int_of(c)?);
        let past = past_counts.get(i).is_some_and(truthy);
        let band = band((lo + hi) / 2.0, limit, low, best, past)?;
        bins.push((
            lo,
            json!({"from": fl(lo), "to": fl(hi), "count": count, "band": band}),
        ));
    }
    sort_by_key(&mut bins);
    let n = match get(sp, "n")?.filter(|n| truthy(n)) {
        Some(n) => int_of(n)?,
        None => int_n(py_sum(&counts)?)?,
    };
    let bins: Vec<Value> = bins.into_iter().map(|(_, b)| b).collect();
    let limit = lim_v.cloned().unwrap_or(Value::Null);
    Ok(Some(
        json!({"measure": measure, "limit": limit, "n": out_int(n), "bins": bins}),
    ))
}

// ------------------------------------------------------------------------------------- outputs
/// Port of `output_kind`.
pub fn output_kind(artifact_type: String, logical_key: String) -> Result<Option<String>, String> {
    let t = artifact_type.as_str();
    if t == "viewer_data" || t == "repair_viewer" {
        return Ok(None);
    }
    if logical_key.contains("export") && t == "mesh" {
        return Ok(Some("mesh".into()));
    }
    let kind = match t {
        "mesh" | "repaired_cad" | "returned_cad" => "mesh",
        "mesh_bundle" => "bundle",
        "repair_report" | "signoff_report" => "report",
        "mesh_hints" => "settings",
        _ => return Ok(None),
    };
    Ok(Some(kind.into()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn formats_as_python() {
        let cases = [
            (0.125, "0.12", "0.125", "0.125"),
            (0.375, "0.38", "0.375", "0.375"),
            (-0.125, "-0.12", "-0.125", "-0.125"),
            (0.015, "0.01", "0.015", "0.015"),
            (1.125, "1.12", "1.12", "1.125"),
            (2.5e6, "2500000.00", "2.5e+06", "2.5e+06"),
            (12.345, "12.35", "12.3", "12.35"),
            (0.9999, "1.00", "1", "0.9999"),
            (-0.004, "-0.00", "-0.004", "-0.004"),
            (9999.5, "9999.50", "1e+04", "1e+04"),
            (1e-7, "0.00", "1e-07", "1e-07"),
        ];
        for (v, f2, g3, g4) in cases {
            assert_eq!(
                (
                    format!("{v:.2}").as_str(),
                    fmt_g(v, 3).as_str(),
                    fmt_g(v, 4).as_str()
                ),
                (f2, g3, g4),
                "{v}"
            );
        }
        assert_eq!(fmt(&json!(1234567), N::I(1234567)).unwrap(), "1.23 M");
        assert_eq!(fmt(&json!(-999999), N::I(-999999)).unwrap(), "-999,999");
        assert_eq!(fmt(&json!(0.1), N::F(0.1)).unwrap(), "0.10");
    }

    #[test]
    fn capitalizes_as_python() {
        assert_eq!(capitalize("y plus ΑΣ"), "Y plus ας");
        assert_eq!(capitalize("ßa"), "Ssa");
        assert_eq!(capitalize("İSTANBUL"), "İstanbul");
        assert_eq!(capitalize("ǆx"), "ǅx");
    }

    #[test]
    fn sums_and_sorts_as_python() {
        let tenths = vec![json!(0.1); 10];
        assert!(matches!(py_sum(&tenths), Ok(N::F(f)) if f == 1.0));
        assert!(
            matches!(py_sum(&[json!(1), json!(0.1), json!(0.2), json!(0.3)]), Ok(N::F(f)) if f == 1.6)
        );
        assert_eq!(
            py_sum(&[json!(1), json!("2")]).unwrap_err(),
            "TypeError: unsupported operand type(s) for +: 'int' and 'str'"
        );
        for (keys, want) in [
            (vec![3.0, f64::NAN, 1.0, 2.0], "[3.0, NaN, 1.0, 2.0]"),
            (
                vec![3.0, 1.0, f64::NAN, 2.0, 0.5],
                "[0.5, 1.0, 2.0, 3.0, NaN]",
            ),
            (vec![2.0, 1.0, f64::NAN, 0.5], "[0.5, 1.0, 2.0, NaN]"),
        ] {
            let mut v: Vec<(f64, Value)> = keys.iter().map(|&x| (x, Value::Null)).collect();
            sort_by_key(&mut v);
            assert_eq!(
                format!("{:?}", v.iter().map(|p| p.0).collect::<Vec<_>>()),
                want
            );
        }
        assert!(matches!(parse_int(" ٤٢ "), Some(N::I(42))));
        assert!(parse_int("1__0").is_none());
        assert_eq!(parse_float("1_0.5e1"), Some(105.0));
    }
}
