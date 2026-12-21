//! The Rust port of `src/meshpipeline/engines/quality_criteria.py`: evaluating a mesh's
//! measurements against its engine's declared criteria, and the reports of it. Each engine's
//! `criteria` is generated into `port/tables.rs` by `rust/tools/gen_engine_specs.py`. The functions
//! that return or take `Criterion`, `ReviewAxis` or a `GateFeedback` stay in Python.
//!
//! Measurements and rows are JSON as the manifest holds them: plain JSON values plus the
//! recording's `$int` (an int past 2**53), `$num` (NaN, infinities, -0.0) and `$object` (a dict
//! whose one key reads as a marker).

#![forbid(unsafe_code)]

mod tables;

use serde_json::{Map, Value, json};
use tables::{CATALOG, Criterion, DEFAULT_ENGINE, T};
use unicode_general_category::{GeneralCategory as G, get_general_category as category};

/// `str.isspace` for one character.
fn space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// `repr(s)` for a `str`; `str.isprintable` decides what is escaped.
fn repr_str(s: &str) -> String {
    use G::{Control, Format, LineSeparator, ParagraphSeparator, PrivateUse, SpaceSeparator};
    use G::{Surrogate, Unassigned};
    let q = ['\'', '"'][usize::from(s.contains('\'') && !s.contains('"'))];
    let mut out = String::from(q);
    for c in s.chars() {
        let (u, cat) = (c as u32, category(c));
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

/// `repr(x)` for a finite, non-zero `float`: shortest round-trip digits, fixed notation for
/// decimal exponents -4..16.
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
    let (sign, digits) = (
        if x.is_sign_negative() { "-" } else { "" },
        mant.replace(['-', '.'], ""),
    );
    let point = usize::try_from(exp + 1).unwrap_or(0);
    let body = match usize::try_from(-exp - 1) {
        Ok(zeros) => format!("0.{}{digits}", "0".repeat(zeros)),
        Err(_) if digits.len() <= point => format!("{digits:0<point$}.0"),
        Err(_) => format!("{}.{}", &digits[..point], &digits[point..]),
    };
    format!("{sign}{body}")
}

/// The payload of a `$int` or `$num` marker.
fn number_marker(v: &Value) -> Option<(&str, &str)> {
    let (k, inner) = v.as_object().filter(|m| m.len() == 1)?.iter().next()?;
    Some((k.as_str(), inner.as_str()?)).filter(|(k, _)| *k == "$int" || *k == "$num")
}

/// A `dict`: a JSON object that is not a number marker (`$object` holds one whose key reads as one).
fn dict(v: &Value) -> Option<&Map<String, Value>> {
    let m = v.as_object().filter(|_| number_marker(v).is_none())?;
    match m.get("$object") {
        Some(Value::Object(inner)) if m.len() == 1 => Some(inner), // a dict whose key reads as a marker
        _ => Some(m),
    }
}

/// `type(v).__name__`.
fn type_name(v: &Value) -> &'static str {
    match (number_marker(v), v) {
        (Some(("$int", _)), _) => "int",
        (Some(_), _) => "float",
        (_, Value::Number(n)) if n.is_f64() => "float",
        (_, Value::Number(_)) => "int",
        (_, Value::Null) => "NoneType",
        (_, Value::Bool(_)) => "bool",
        (_, Value::String(_)) => "str",
        (_, Value::Array(_)) => "list",
        _ => "dict",
    }
}

/// `bool(v)`.
fn truthy(v: &Value) -> bool {
    match (number_marker(v), v) {
        (Some((_, n)), _) => n != "-0",
        (_, Value::Null) => false,
        (_, Value::Bool(b)) => *b,
        (_, Value::Number(n)) => n.as_f64().is_some_and(|f| f != 0.0),
        (_, Value::String(s)) => !s.is_empty(),
        (_, Value::Array(a)) => !a.is_empty(),
        (_, Value::Object(m)) => !m.is_empty(),
    }
}

/// `repr(v)`.
fn repr(v: &Value) -> String {
    let join = |parts: Vec<String>| parts.join(", ");
    match (number_marker(v), v) {
        (Some(("$int", digits)), _) => digits.into(),
        (Some((_, n)), _) => match n {
            "NaN" => "nan".into(),
            "-0" => "-0.0".into(),
            _ => n.replace("Infinity", "inf"),
        },
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => if *b { "True" } else { "False" }.into(),
        (_, Value::Number(n)) if n.is_f64() => repr_float(n.as_f64().unwrap_or(f64::NAN)),
        (_, Value::Number(n)) => n.to_string(),
        (_, Value::String(s)) => repr_str(s),
        (_, Value::Array(a)) => format!("[{}]", join(a.iter().map(repr).collect())),
        (_, Value::Object(o)) => {
            let m = dict(v).unwrap_or(o);
            let pair = |(k, x): (&String, &Value)| format!("{}: {}", repr_str(k), repr(x));
            format!("{{{}}}", join(m.iter().map(pair).collect()))
        }
    }
}

/// `str(v)`.
fn to_str(v: &Value) -> String {
    v.as_str().map_or_else(|| repr(v), str::to_owned)
}

/// `m.get(key)` on a value that must be a dict: `None` for a key it does not hold.
fn get<'a>(m: &'a Value, key: &str) -> Result<Option<&'a Value>, String> {
    let d = dict(m).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(m)
        )
    })?;
    Ok(d.get(key))
}

/// `m.items()` on a value that must be a dict.
fn items_of(m: &Value) -> Result<&Map<String, Value>, String> {
    dict(m).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            type_name(m)
        )
    })
}

/// `d.get(key) or {}`.
fn or_empty(v: Option<&Value>) -> Value {
    v.filter(|x| truthy(x))
        .cloned()
        .unwrap_or_else(|| json!({}))
}

/// A number's value: an int (exact, as `i128`) or a float. `None` for anything else.
#[derive(Clone, Copy)]
enum Num {
    Int(i128),
    Float(f64),
}

fn num(v: &Value) -> Option<Num> {
    match (number_marker(v), v) {
        (Some(("$int", d)), _) => d.parse().ok().map(Num::Int),
        (Some((_, n)), _) => Some(Num::Float(match n {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        })),
        (None, Value::Bool(b)) => Some(Num::Int(i128::from(*b))),
        (None, Value::Number(n)) if n.is_f64() => n.as_f64().map(Num::Float),
        (None, Value::Number(n)) => n
            .as_i64()
            .map(i128::from)
            .or_else(|| n.as_u64().map(i128::from))
            .map(Num::Int),
        _ => None,
    }
}

impl Num {
    fn f(self) -> f64 {
        match self {
            // INFALLIBLE: an i128 always converts to some f64
            Self::Int(i) => i.to_string().parse().unwrap_or(f64::NAN),
            Self::Float(x) => x,
        }
    }

    /// The value as a recording-encoded number (an int past 2**53 as `$int`).
    fn value(self) -> Value {
        match self {
            Self::Int(i) if i.unsigned_abs() > 1 << 53 => json!({ "$int": i.to_string() }),
            Self::Int(i) => {
                i64::try_from(i).map_or_else(|_| json!({ "$int": i.to_string() }), Value::from)
            }
            Self::Float(x) if x.is_nan() => json!({"$num": "NaN"}),
            Self::Float(x) if x.is_infinite() => {
                json!({ "$num": if x > 0.0 { "Infinity" } else { "-Infinity" } })
            }
            Self::Float(x) if x == 0.0 && x.is_sign_negative() => json!({"$num": "-0"}),
            Self::Float(x) => json!(x),
        }
    }
}

impl T {
    fn num(self) -> Option<Num> {
        match self {
            Self::None => None,
            Self::Bool(b) => Some(Num::Int(i128::from(b))),
            Self::Int(i) => Some(Num::Int(i128::from(i))),
            Self::Float(x) => Some(Num::Float(x)),
        }
    }

    fn type_name(self) -> &'static str {
        match self {
            Self::None => "NoneType",
            Self::Bool(_) => "bool",
            Self::Int(_) => "int",
            Self::Float(_) => "float",
        }
    }

    /// `str(threshold)`.
    fn show(self) -> String {
        match self {
            Self::None => "None".into(),
            Self::Bool(b) => if b { "True" } else { "False" }.into(),
            Self::Int(i) => i.to_string(),
            Self::Float(x) => repr_float(x),
        }
    }
}

/// `a == b` for two numbers, exactly.
fn num_eq(a: Num, b: Num) -> bool {
    match (a, b) {
        (Num::Int(x), Num::Int(y)) => x == y,
        (Num::Int(i), Num::Float(f)) | (Num::Float(f), Num::Int(i)) => {
            f.fract() == 0.0
                && f.is_finite()
                && (f == 0.0 && i == 0 || format!("{f:.0}") == i.to_string())
        }
        (Num::Float(x), Num::Float(y)) => x == y,
    }
}

/// `a < b` for two numbers (an int against a float compares exactly).
fn num_lt(a: Num, b: Num) -> bool {
    // an int against a float compares exactly, through the float's floor
    let int_lt_float = |i: i128, f: f64| match f.floor() {
        fl if fl.is_nan() => None,
        fl if fl >= 2f64.powi(127) => Some(true),
        fl if fl < -(2f64.powi(127)) => Some(false),
        fl => Some(i < fl as i128 || i == fl as i128 && f > fl),
    };
    match (a, b) {
        (Num::Int(x), Num::Int(y)) => x < y,
        (Num::Int(i), Num::Float(f)) => int_lt_float(i, f).unwrap_or(false),
        (Num::Float(f), Num::Int(i)) => int_lt_float(i, f).is_some_and(|lt| !lt && !num_eq(a, b)),
        (Num::Float(x), Num::Float(y)) => x < y,
    }
}

/// `Criterion.evaluate(measurements)`.
fn evaluate_one(c: &Criterion, measurements: &Value) -> Result<Value, String> {
    let (key, _, op, threshold, ..) = *c;
    let Some(v) = get(measurements, key)?.filter(|v| !v.is_null()) else {
        return Ok(Value::Null);
    };
    let n = num(v);
    let float = matches!(n, Some(Num::Float(_)));
    if float && n.is_some_and(|x| !x.f().is_finite()) {
        return Ok(Value::Null);
    }
    let refused = || {
        format!(
            "TypeError: '{op}' not supported between instances of '{}' and '{}'",
            type_name(v),
            threshold.type_name()
        )
    };
    Ok(Value::Bool(match (op, n, threshold.num()) {
        ("empty", ..) => !truthy(v),
        ("==", Some(x), Some(t)) => num_eq(x, t),
        ("==", ..) => false,
        ("<=", Some(x), Some(t)) => num_lt(x, t) || num_eq(x, t),
        (">", Some(x), Some(t)) => num_lt(t, x),
        ("<=" | ">", ..) => return Err(refused()),
        _ => return Err(format!("ValueError: unknown criterion op: {op}")),
    }))
}

/// `criteria_for(engine)`: the criteria of the engine `engine` names (stripped, lower-cased), or
/// of the default engine (Python logs that fallback).
fn criteria_for(engine: &str) -> &'static [Criterion] {
    let key = engine.trim_matches(space).to_lowercase();
    let pick = |name: &str| CATALOG.iter().find(|e| e.0 == name).map(|e| e.2);
    pick(if key.is_empty() { DEFAULT_ENGINE } else { &key })
        .or_else(|| pick(DEFAULT_ENGINE))
        .unwrap_or_default()
}

/// Port of `evaluate` (`src/meshpipeline/engines/quality_criteria.py:16`).
pub fn evaluate(engine: String, measurements: Value) -> Result<Vec<Value>, String> {
    let mut rows = Vec::new();
    for c in criteria_for(&engine) {
        let (key, label, op, threshold, gating, rationale, evidence_url) = *c;
        let ok_when = if op == "empty" {
            "empty".to_owned()
        } else {
            format!("{op} {}", threshold.show())
        };
        let measured = get(&measurements, key)?.cloned().unwrap_or(Value::Null);
        let passed = evaluate_one(c, &measurements)?;
        rows.push(json!({
            "key": key, "label": label, "gating": gating, "ok_when": ok_when, "measured": measured,
            "passed": passed, "rationale": rationale, "evidence_url": evidence_url,
        }));
    }
    Ok(rows)
}

/// Port of `production_grade` (`src/meshpipeline/engines/quality_criteria.py:30`).
pub fn production_grade(engine: String, measurements: Value) -> Result<Value, String> {
    for row in evaluate(engine, measurements)? {
        if row["gating"] == true && row["passed"] == false {
            return Ok(json!({ "$tuple": [false, row] }));
        }
    }
    Ok(json!({"$tuple": [true, null]}))
}

/// `sum()` so far, as CPython 3.12 keeps it: an exact int, or a float with the compensation
/// term of its Neumaier summation (floats are compensated, ints added to a float are not).
#[derive(Clone, Copy)]
enum Sum {
    Int(i128),
    Float(f64, f64),
}

/// `total + v` in `sum()`.
fn add(total: Sum, v: &Value) -> Result<Sum, String> {
    let left = if matches!(total, Sum::Int(_)) {
        "int"
    } else {
        "float"
    };
    let refused = || {
        format!(
            "TypeError: unsupported operand type(s) for +: '{left}' and '{}'",
            type_name(v)
        )
    };
    Ok(match (total, num(v).ok_or_else(refused)?) {
        (Sum::Int(a), Num::Int(b)) => {
            Sum::Int(a.checked_add(b).ok_or("OverflowError: int past 128 bits")?)
        }
        (Sum::Int(a), Num::Float(x)) => Sum::Float(Num::Int(a).f() + x, 0.0),
        (Sum::Float(f, c), Num::Int(b)) => Sum::Float(f + Num::Int(b).f(), c),
        (Sum::Float(f, c), Num::Float(x)) => {
            let t = f + x;
            let c = c + if f.abs() >= x.abs() {
                (f - t) + x
            } else {
                (x - t) + f
            };
            Sum::Float(t, c)
        }
    })
}

/// Port of `measurements_from_manifest` (`src/meshpipeline/engines/quality_criteria.py:46`).
pub fn measurements_from_manifest(manifest: Value) -> Result<Value, String> {
    let quality = or_empty(get(&manifest, "quality")?);
    let fc = or_empty(get(&manifest, "patch_face_counts")?);
    let roles = or_empty(get(&manifest, "patch_types")?);
    let topology = get(&manifest, "flow_topology")?
        .filter(|t| truthy(t))
        .map(to_str)
        .unwrap_or_default();
    let external = topology != "internal";
    let mut total = Sum::Int(0);
    for (p, r) in items_of(&roles)? {
        // a wall, but not the ground plane of an external mesh (`is_ground`: a wall named ground)
        if r.as_str() != Some("wall")
            || external && p.trim_matches(space).to_lowercase() == "ground"
        {
            continue;
        }
        let counts = items_of(&fc).map_err(|_| {
            format!(
                "AttributeError: '{}' object has no attribute 'get'",
                type_name(&fc)
            )
        })?;
        let count = counts.get(p).cloned().unwrap_or(json!(0));
        total = add(total, &count)?;
    }
    let total = match total {
        Sum::Int(i) => Num::Int(i),
        Sum::Float(f, c) if c != 0.0 && c.is_finite() => Num::Float(f + c),
        Sum::Float(f, _) => Num::Float(f),
    };
    let wall_faces = match total {
        Num::Int(0) | Num::Float(0.0) => Value::Null,
        t => t.value(),
    };
    let mut out: Map<String, Value> = items_of(&quality)?
        .iter()
        .filter(|(k, _)| *k != "bounds")
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    out.insert("wall_faces".into(), wall_faces);
    Ok(Value::Object(out))
}

/// `r[key]` for one report row.
fn field<'a>(r: &'a Value, key: &str) -> Result<&'a Value, String> {
    if dict(r).is_none() {
        let kind = type_name(r);
        return Err(match kind {
            "list" => "TypeError: list indices must be integers or slices, not str".into(),
            "str" => "TypeError: string indices must be integers, not 'str'".into(),
            _ => format!("TypeError: '{kind}' object is not subscriptable"),
        });
    }
    get(r, key)?.ok_or_else(|| format!("KeyError: {}", repr_str(key)))
}

/// Port of `render_report` (`src/meshpipeline/engines/quality_criteria.py:95`).
pub fn render_report(rows: Value, include_advisory: bool) -> Result<String, String> {
    // `for r in rows`: a list's items, a dict's keys, a str's characters
    let rows: Vec<Value> = match (&rows, dict(&rows)) {
        (Value::Array(a), _) => a.clone(),
        (_, Some(d)) => d.keys().map(|k| json!(k)).collect(),
        (Value::String(s), _) => s.chars().map(|c| json!(c.to_string())).collect(),
        _ => {
            return Err(format!(
                "TypeError: '{}' object is not iterable",
                type_name(&rows)
            ));
        }
    };
    let mut lines = Vec::new();
    for r in &rows {
        if !include_advisory && !truthy(field(r, "gating")?) {
            continue;
        }
        let passed = field(r, "passed")?;
        let status = match (num(passed), passed) {
            (_, Value::Null) => "n/a",
            (Some(n), _) if num_eq(n, Num::Int(1)) => "PASS",
            (Some(n), _) if num_eq(n, Num::Int(0)) => "FAIL",
            _ if passed.is_array() || dict(passed).is_some() => {
                return Err(format!(
                    "TypeError: unhashable type: '{}'",
                    type_name(passed)
                ));
            }
            _ => return Err(format!("KeyError: {}", repr(passed))),
        };
        let kind = if truthy(field(r, "gating")?) {
            "required"
        } else {
            "advisory"
        };
        let shown = |key: &str| field(r, key).map(to_str);
        let (label, measured, ok_when) = (shown("label")?, shown("measured")?, shown("ok_when")?);
        let (rationale, source) = (shown("rationale")?, shown("evidence_url")?);
        lines.push(format!("- [{status}] {label} ({kind}): measured={measured} bar={ok_when} - {rationale} (source: {source})"));
    }
    Ok(lines.join("\n"))
}

/// Port of `render_defaults_block` (`src/meshpipeline/engines/quality_criteria.py:235`).
pub fn render_defaults_block(engine: String) -> Result<String, String> {
    let engines: Vec<String> = if engine.is_empty() {
        let mut names: Vec<String> = CATALOG
            .iter()
            .filter(|e| e.1)
            .map(|e| e.0.to_owned())
            .collect();
        names.sort_unstable();
        names
    } else {
        vec![engine.to_lowercase()]
    };
    let mut parts = Vec::new();
    for e in engines {
        let label = display_names_rs::port::display_name("mesh_engine".into(), e.clone())?;
        parts.push(format!("[{label}] production-grade criteria:"));
        for (key, label, op, threshold, gating, rationale, evidence_url) in criteria_for(&e) {
            let kind = if *gating { "required" } else { "advisory" };
            let bar = if *op == "empty" {
                "empty".to_owned()
            } else {
                format!("{op} {}", threshold.show())
            };
            parts.push(format!(
                "  - {label} ({kind}, bar: {key} {bar}) - {rationale} (source: {evidence_url})"
            ));
        }
    }
    Ok(parts.join("\n"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_comparisons() {
        assert!(num_eq(Num::Int(1), Num::Float(1.0)));
        assert!(!num_eq(
            Num::Int(9_007_199_254_740_993),
            Num::Float(9_007_199_254_740_992.0)
        ));
        assert!(num_lt(Num::Float(0.5), Num::Int(1)));
        assert_eq!(T::Float(85.0).show(), "85.0");
    }
}
