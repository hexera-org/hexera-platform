//! The Rust port of `src/meshpipeline/engines/domain_extent_gate.py`: the far-field margins a
//! request states in words, and the check of a built mesh's box against them.
//! `evaluate_domain_extents` (it returns an `ExtentVerdict`) stays in Python.
//!
//! Values arrive in the recording encoding: plain JSON plus `$int`, `$num`, `$tuple`, `$set`,
//! `$bytes`, `$dict`, `$utf16`/`$codepoints` and `$object`.

#![forbid(unsafe_code)]

use fancy_regex::Regex;
use serde_json::{Map, Value, json};
use std::sync::LazyLock;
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
pub fn text(v: &Value) -> Option<Vec<u32>> {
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
pub fn dict<'a>(v: &'a Value) -> Option<Vec<(Value, &'a Value)>> {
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
pub fn items(v: &Value) -> Option<&Vec<Value>> {
    match (marker(v), v) {
        (Some(("$tuple" | "$set", Value::Array(a))), _) | (None, Value::Array(a)) => Some(a),
        _ => None,
    }
}

/// `type(v).__name__`.
pub fn type_name(v: &Value) -> &'static str {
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
pub fn repr(v: &Value) -> String {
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
pub fn iterate(v: &Value) -> Result<Vec<Value>, String> {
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
/// `bool(v)`.
pub fn truthy(v: &Value) -> bool {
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

/// `str.isspace` for one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// The value of a Unicode decimal digit (category Nd): digits come in runs of ten from zero.
fn digit_value(c: char) -> Option<u32> {
    let nd = |u: u32| char::from_u32(u).is_some_and(|c| category(c) == G::DecimalNumber);
    let u = c as u32;
    if !nd(u) {
        return None;
    }
    let start = (0..u).rev().take_while(|&p| nd(p)).count();
    u32::try_from(start % 10).ok()
}

/// Why `float(v)` failed: an error the caller catches (`TypeError`, `ValueError`), or the
/// `OverflowError` of an int too large for a float, which no caller here catches.
pub enum Fail {
    Caught,
    Overflow,
    /// `x ** 2` past the largest float.
    Range,
}

impl Fail {
    pub fn into_error(self) -> String {
        match self {
            Self::Caught => "ValueError: could not convert to float".into(),
            Self::Overflow => "OverflowError: int too large to convert to float".into(),
            // CPython raises OverflowError(errno.ERANGE, strerror(ERANGE)) from float `**`
            Self::Range => {
                let text = "Numerical result out of range"; // recorded-literal: the C library's strerror(ERANGE), which CPython's float pow raises
                json!({"$error": {"type": "OverflowError", "message": format!("(34, '{text}')"), "args": [34, text]}}).to_string()
            }
        }
    }
}

/// `float(s)` for a `str`: Unicode digits and whitespace read as ASCII, `_` only between digits,
/// `inf`/`infinity`/`nan` in any case.
fn parse_float(points: &[u32]) -> Option<f64> {
    let mapped: String = points
        .iter()
        .map(|&u| {
            char::from_u32(u).map(|c| {
                if c.is_whitespace() {
                    ' '
                } else {
                    digit_value(c).map_or(c, |d| char::from(b'0' + d as u8))
                }
            })
        })
        .collect::<Option<String>>()?;
    let t = mapped.trim_matches(' ');
    let body = t.strip_prefix(['+', '-']).unwrap_or(t);
    if matches!(
        body.to_ascii_lowercase().as_str(),
        "inf" | "infinity" | "nan"
    ) {
        return t
            .to_ascii_lowercase()
            .replace("infinity", "inf")
            .parse()
            .ok();
    }
    static SHAPE: LazyLock<Option<Regex>> = LazyLock::new(|| {
        let digits = r"[0-9](?:_?[0-9])*";
        Regex::new(&format!(
            r"\A[+-]?(?:{digits}(?:\.(?:{digits})?)?|\.{digits})(?:[eE][+-]?{digits})?\z"
        ))
        .ok()
    });
    if !SHAPE
        .as_ref()
        .is_some_and(|shape| shape.is_match(t).unwrap_or(false))
    {
        return None;
    }
    t.replace('_', "").parse().ok()
}

/// `float(v)`.
pub fn to_float(v: &Value) -> Result<f64, Fail> {
    if let Some(points) = text(v) {
        return parse_float(&points).ok_or(Fail::Caught);
    }
    // bytes: ASCII only, and only ASCII whitespace around the number
    if let Some(b) = bytes(v) {
        let plain = b.iter().all(|c| c.is_ascii() && !(0x1c..=0x1f).contains(c));
        let points: Vec<u32> = b.into_iter().map(u32::from).collect();
        return parse_float(&points).filter(|_| plain).ok_or(Fail::Caught);
    }
    match (marker(v), v) {
        (Some(("$int", Value::String(d))), _) => d
            .parse::<f64>()
            .ok()
            .filter(|f| f.is_finite())
            .ok_or(Fail::Overflow),
        (Some(("$num", Value::String(n))), _) => Ok(match n.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        }),
        (None, Value::Bool(b)) => Ok(f64::from(u8::from(*b))),
        (None, Value::Number(n)) => n.as_f64().ok_or(Fail::Caught),
        _ => Err(Fail::Caught),
    }
}

/// `format(x, ".{p}g")`.
fn format_g(x: f64, p: usize) -> String {
    if !x.is_finite() {
        return if x.is_nan() {
            "nan"
        } else if x > 0.0 {
            "inf"
        } else {
            "-inf"
        }
        .into();
    }
    let sci = format!("{x:.*e}", p.saturating_sub(1));
    let (mant, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let trim = |s: String| {
        if s.contains('.') {
            s.trim_end_matches('0').trim_end_matches('.').to_owned()
        } else {
            s
        }
    };
    if exp < -4 || exp >= i32::try_from(p).unwrap_or(i32::MAX) {
        let sign = if exp < 0 { '-' } else { '+' };
        return format!("{}e{sign}{:02}", trim(mant.to_owned()), exp.abs());
    }
    let decimals = usize::try_from(i32::try_from(p).unwrap_or(0) - 1 - exp).unwrap_or(0);
    trim(format!("{x:.decimals$}"))
}

/// `int(x)` for a float: its integer part, exactly.
fn int_of(x: f64) -> Result<String, String> {
    if x.is_nan() {
        return Err("ValueError: cannot convert float NaN to integer".into());
    }
    if x.is_infinite() {
        return Err("OverflowError: cannot convert float infinity to integer".into());
    }
    let digits = format!("{:.0}", x.trunc());
    Ok(if digits == "-0" { "0".into() } else { digits })
}

/// `m.get(key)` on a value that must be a dict (`None` for a key it does not hold).
pub fn get<'a>(m: &'a Value, key: &str) -> Result<Option<&'a Value>, String> {
    let d = dict(m).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(m)
        )
    })?;
    let key: Vec<u32> = key.chars().map(u32::from).collect();
    Ok(d.into_iter()
        .find(|(k, _)| text(k).as_ref() == Some(&key))
        .map(|(_, v)| v))
}

/// `a.get(k1) or a.get(k2) or ...`: the first truthy value, else the last one read.
fn first_of<'a>(m: &'a Value, keys: &[&str]) -> Result<Option<&'a Value>, String> {
    let mut last = None;
    for k in keys {
        last = get(m, k)?;
        if last.is_some_and(truthy) {
            break;
        }
    }
    Ok(last)
}

/// `str(v)`.
pub fn to_str(v: &Value) -> String {
    match text(v) {
        Some(points) => points
            .into_iter()
            .map(|u| char::from_u32(u).unwrap_or('\u{fffd}'))
            .collect(),
        None => repr(v),
    }
}

/// `str(v or "").strip().lower()` for a value that is only compared with ASCII words.
fn word(v: Option<&Value>) -> String {
    match v.filter(|x| truthy(x)) {
        Some(x) if text(x).is_some() => to_str(x).trim_matches(space).to_lowercase(),
        _ => String::new(),
    }
}

const KEYS: [&str; 3] = ["upstream", "downstream", "lateral"];
const SEAT_TOL_FRACTION: f64 = 0.005;
const CLIP_TOL_FRACTION: f64 = 1e-4;

/// `_symmetry_seats(faces)`: (axis index, side) for every recorded symmetry face, in order.
/// `Err` when `faces` cannot be iterated (a `TypeError`).
fn symmetry_seats(faces: Option<&Value>) -> Result<Vec<(usize, String)>, Fail> {
    let rows = match faces.filter(|f| truthy(f)) {
        Some(f) => iterate(f).map_err(|_| Fail::Caught)?,
        None => Vec::new(),
    };
    let mut out: Vec<(usize, String)> = Vec::new();
    for f in rows.iter().filter(|f| dict(f).is_some()) {
        let ax = get(f, "axis").ok().flatten();
        let side = word(get(f, "side").ok().flatten());
        let j = match ax {
            Some(a) if text(a).is_some() => to_str(a)
                .trim_matches(space)
                .to_lowercase()
                .chars()
                .last()
                .and_then(|c| "xyz".find(c)),
            Some(Value::Number(n)) if !n.is_f64() => n
                .as_i64()
                .filter(|i| (0..=2).contains(i))
                .and_then(|i| usize::try_from(i).ok()),
            _ => None,
        };
        // a face recorded twice keeps its first place, as a dict key does
        if let Some(j) = j.filter(|_| side == "min" || side == "max")
            && !out.contains(&(j, side.clone()))
        {
            out.push((j, side));
        }
    }
    Ok(out)
}

/// `float(d[key])`.
fn field(d: &Value, key: &str) -> Result<f64, Fail> {
    to_float(get(d, key).ok().flatten().ok_or(Fail::Caught)?)
}

/// `_gap(box, body, j, side)`.
fn gap(bx: &Value, body: &Value, j: usize, side: &str) -> Result<f64, Fail> {
    let n = &"xyz"[j..=j];
    Ok(if side == "min" {
        field(body, &format!("{n}min"))? - field(bx, &format!("{n}min"))?
    } else {
        field(bx, &format!("{n}max"))? - field(body, &format!("{n}max"))?
    })
}

/// `x ** y` as CPython takes it: C's `pow`, the exponent hidden so it is never rewritten as `x * x` or a square root
/// (their last bit can differ).
pub fn pow(x: f64, y: f64) -> f64 {
    x.powf(std::hint::black_box(y))
}

/// `_sits_on(box, body, j, side)`.
fn sits_on(bx: &Value, body: &Value, j: usize, side: &str) -> Result<bool, Fail> {
    let mut sum = 0.0;
    for n in ["x", "y", "z"] {
        let (lo, hi) = (format!("{n}min"), format!("{n}max"));
        if get(body, &lo).ok().flatten().is_some() && get(body, &hi).ok().flatten().is_some() {
            let span = field(body, &hi)? - field(body, &lo)?;
            let square = pow(span, 2.0);
            if span.is_finite() && square.is_infinite() {
                return Err(Fail::Range);
            }
            sum += square;
        }
    }
    let diag = pow(sum, 0.5);
    let g = gap(bx, body, j, side)?;
    Ok(-CLIP_TOL_FRACTION * diag <= g && g <= SEAT_TOL_FRACTION * diag)
}

/// `_applied_multipliers(geom)`: the margins the box gives, in reference lengths. `Ok(None)`
/// where Python returns `None` (a caught error included).
fn applied_multipliers(geom: &Value) -> Result<Option<[Option<f64>; 3]>, String> {
    let bx = first_of(geom, &["domain_box", "box"])?;
    let body = first_of(geom, &["body_bbox", "body_box"])?;
    let chord = first_of(geom, &["reference_length", "chord", "CHORD"])?;
    let (Some(bx), Some(body), Some(chord)) = (
        bx.filter(|b| dict(b).is_some()),
        body.filter(|b| dict(b).is_some()),
        chord.filter(|c| truthy(c)),
    ) else {
        return Ok(None);
    };
    let measured = || -> Result<Option<[Option<f64>; 3]>, Fail> {
        let c = to_float(chord)?;
        if c <= 0.0 {
            return Ok(None);
        }
        let up = (field(body, "xmin")? - field(bx, "xmin")?) / c;
        let down = (field(bx, "xmax")? - field(body, "xmax")?) / c;
        let mut sits: Vec<String> = Vec::new();
        for (j, s) in symmetry_seats(get(geom, "symmetry_faces").ok().flatten())? {
            if j == 1 && sits_on(bx, body, 1, &s)? {
                sits.push(s);
            }
        }
        let mut lat = Some((field(body, "ymin")? - field(bx, "ymin")?) / c);
        if sits.iter().any(|s| s == "min") {
            lat = if sits.iter().any(|s| s == "max") {
                None
            } else {
                Some((field(bx, "ymax")? - field(body, "ymax")?) / c)
            };
        }
        Ok(Some([Some(up), Some(down), lat]))
    };
    match measured() {
        Ok(m) => Ok(m),
        Err(Fail::Caught) => Ok(None),
        Err(overflow) => Err(overflow.into_error()),
    }
}

/// Port of `manifest_symmetry_faces` (`src/meshpipeline/engines/domain_extent_gate.py:87`).
pub fn manifest_symmetry_faces(manifest: Option<Value>) -> Result<Vec<Value>, String> {
    let m = manifest.filter(truthy).unwrap_or_else(|| json!({}));
    if get(&m, "flow_topology")?
        .filter(|t| truthy(t))
        .map(to_str)
        .as_deref()
        == Some("internal")
    {
        return Ok(Vec::new());
    }
    let geometry = get(&m, "geometry")?
        .filter(|g| truthy(g))
        .cloned()
        .unwrap_or_else(|| json!({}));
    Ok(
        // `list(faces) if isinstance(faces, list) else []`: a tuple is not a list
        match get(&geometry, "symmetry_faces")? {
            Some(Value::Array(faces)) => faces.clone(),
            _ => Vec::new(),
        },
    )
}

/// A Python `re` pattern, with `re.IGNORECASE`, as `fancy-regex` reads it.
fn folded(pattern: &str) -> String {
    py_re::re_pattern(pattern, true)
}

/// The patterns of `parse_requested_extents`, per direction: `D_UPSTREAM=...`, then the phrase.
type Patterns = Vec<(Option<Regex>, Option<Regex>)>;

static PATTERNS: LazyLock<Patterns> = LazyLock::new(|| {
    let num = folded(r"(?<![\w.])(\d+(?:\.\d+)?|\.\d+)");
    // `(?-i:c)`: the single-letter multiple is a lower-case c
    let multiple = format!(
        "(?:c|{}){}",
        folded("chords?"),
        py_re::re_pattern(r"\b", false)
    );
    let words = [
        ("UPSTREAM", r"(?:upstream|in\s+front)", "inlet"),
        ("DOWNSTREAM", r"(?:downstream|wake|behind)", "outlet"),
        ("LATERAL", r"(?:lateral|above/below|above|below)", "side"),
    ];
    // no backtracking limit: Python's `re` has none, and a long request must still be read whole
    let compile = |p: &str| {
        fancy_regex::RegexBuilder::new(p)
            .backtrack_limit(usize::MAX)
            .build()
            .ok()
    };
    words
        .iter()
        .map(|(key, place, noun)| {
            let explicit = folded(&format!(r"D_{key}\s*[=:]\s*([\d.]+)"));
            let ws = folded(r"\s*");
            let phrase = format!(
                "{num}{ws}(?:{multiple}{ws})?{}|{num}{ws}{multiple}{ws}{}{}",
                folded(place),
                folded(noun),
                folded(r"(?!s\b)")
            );
            (compile(&explicit), compile(&phrase))
        })
        .collect()
});

/// `parse_requested_extents` as (direction, margin) pairs.
pub fn requested_in_words(text: &str) -> Vec<(&'static str, f64)> {
    let mut out = Vec::new();
    for (key, (explicit, phrase)) in KEYS.iter().zip(PATTERNS.iter()) {
        let search =
            |re: &Option<Regex>| re.as_ref().and_then(|re| re.captures(text).ok().flatten());
        let found = search(explicit).or_else(|| search(phrase));
        let group = found.and_then(|m| {
            m.iter()
                .skip(1)
                .flatten()
                .next()
                .map(|g| g.as_str().to_owned())
        });
        if let Some(v) =
            group.and_then(|g| parse_float(&g.chars().map(u32::from).collect::<Vec<_>>()))
        {
            out.push((*key, v));
        }
    }
    out
}

/// Port of `parse_requested_extents` (`src/meshpipeline/engines/domain_extent_gate.py:143`).
pub fn parse_requested_extents(request_txt: String) -> Result<Value, String> {
    let mut out = Map::new();
    for (key, v) in requested_in_words(&request_txt) {
        out.insert(key.into(), json!(v));
    }
    Ok(Value::Object(out))
}

/// Port of `check_domain_extents` (`src/meshpipeline/engines/domain_extent_gate.py:189`).
pub fn check_domain_extents(
    requested: Option<Value>,
    manifest: Value,
    tol: f64,
) -> Result<Value, String> {
    let verdict = |ok: bool, text: String| json!({ "$tuple": [ok, text] });
    let requested = requested.unwrap_or(Value::Null);
    if !truthy(&requested) {
        return Ok(verdict(true, String::new()));
    }
    let m = if truthy(&manifest) {
        manifest
    } else {
        json!({})
    };
    let geom = get(&m, "geometry")?
        .filter(|g| truthy(g))
        .cloned()
        .unwrap_or_else(|| json!({}));
    let Some(applied) = applied_multipliers(&geom)? else {
        return Ok(verdict(true, String::new()));
    };
    let mut mismatches = Vec::new();
    for (k, av) in KEYS.iter().zip(applied) {
        let Some(rv) = get(&requested, k)?.filter(|v| !v.is_null()) else {
            continue;
        };
        let Some(av) = av else {
            continue;
        };
        let rv = match to_float(rv) {
            Ok(rv) => rv,
            Err(Fail::Caught) => continue,
            Err(overflow) => return Err(overflow.into_error()),
        };
        if rv == 0.0 || *k == "lateral" && av >= rv {
            continue;
        }
        if (av - rv).abs() / rv.abs() > tol {
            mismatches.push(format!(
                "{k}: requested {}c, mesh has {}c",
                format_g(rv, 3),
                format_g(av, 3)
            ));
        }
    }
    if mismatches.is_empty() {
        return Ok(verdict(true, String::new()));
    }
    let ruler_value = first_of(&geom, &["reference_length", "chord"])?
        .filter(|v| truthy(v))
        .cloned()
        .unwrap_or(json!(0.0));
    let ruler = to_float(&ruler_value).map_err(Fail::into_error)?;
    let src = get(&geom, "reference_length_source")?
        .filter(|v| truthy(v))
        .map_or_else(|| "body_streamwise_extent".to_owned(), to_str);
    let (pct, ruler) = (int_of(tol * 100.0)?, format_g(ruler, 4));
    // the original's pieces, as it writes them
    let diag = [
        "[DOMAIN_EXTENT_MISMATCH] Domain extents do not match the user's request ".to_owned(),
        format!("(tolerance {pct}%, measured in units of the {src} reference length "),
        format!("{ruler} m): "),
        mismatches.join("; "),
        ". ".to_owned(),
        "Recompute the far-field box corners (domain_min/domain_max passed to ".to_owned(),
        "prepare_surface) so the box spans EXACTLY the requested chord multiples ".to_owned(),
        "around the body - do NOT fall back to a default external-aero prior. ".to_owned(),
        "Then re-run prepare_surface and run_mesh.".to_owned(),
    ]
    .concat();
    Ok(verdict(false, diag))
}

/// Port of `far_field_exists` (`src/meshpipeline/engines/domain_extent_gate.py:224`).
pub fn far_field_exists(
    flow_topology: Option<String>,
    manifest: Option<Value>,
) -> Result<bool, String> {
    let m = manifest.filter(truthy).unwrap_or_else(|| json!({}));
    let from_manifest = word(get(&m, "flow_topology")?);
    let given = flow_topology
        .unwrap_or_default()
        .trim_matches(space)
        .to_lowercase();
    Ok(given != "internal" && from_manifest != "internal")
}

/// Port of `extent_gate_for_request` (`src/meshpipeline/engines/domain_extent_gate.py:237`).
pub fn extent_gate_for_request(request_txt: String, manifest: Value) -> Result<Value, String> {
    if !far_field_exists(None, Some(manifest.clone()))? {
        return Ok(json!({ "$tuple": [true, ""] }));
    }
    let requested = parse_requested_extents(request_txt)?;
    check_domain_extents(Some(requested), manifest, 0.15)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_formats() {
        assert_eq!(
            [0.5, 12.34, 1234.0, 1e-5, 100.0].map(|x| format_g(x, 3)),
            ["0.5", "12.3", "1.23e+03", "1e-05", "100"]
        );
        assert_eq!(
            parse_float(&"\u{663}.5".chars().map(u32::from).collect::<Vec<_>>()),
            Some(3.5)
        );
        assert_eq!(int_of(15.000_000_000_000_002), Ok("15".into()));
        assert_eq!(
            requested_in_words("8 chords downstream, 9 outlets"),
            vec![("downstream", 8.0)]
        );
    }
}
