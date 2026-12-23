//! The Rust port of `src/meshpipeline/render/payload_facts.py`: the build facts a stored viewer payload's summary gives
//! (`summary_facts`, the measured-number test `_num` they share) and the faces a patch draws (`_drawn_count`).

#![forbid(unsafe_code)]

use ground_plane_rs::port::{dict, type_name};
use serde_json::{Map, Value};
use vocabulary_rs::port::truthy;

type R<T> = Result<T, String>;

/// `SUMMARY_KEYS`: the summary keys (build facts) a payload can measure - each absent when not measured.
pub const SUMMARY_KEYS: [&str; 8] = [
    "size_min_mm",
    "size_median_mm",
    "size_max_mm",
    "first_layer_mm",
    "y_plus_est_max",
    "layer_cover_pct",
    "cad_gap_max_mm",
    "cells_across_min",
];

/// The marker a value crosses under (`{"$int": "..."}`, `{"$num": "NaN"}`), with what it holds.
fn marker(v: &Value) -> Option<(&str, &Value)> {
    let m = v.as_object().filter(|m| m.len() == 1)?;
    let (k, held) = m.iter().next()?;
    k.starts_with('$').then_some((k.as_str(), held))
}

/// `float(n)` of an int given by its digits: `OverflowError` past the largest float, as Python rounds it.
fn int_to_float(digits: &str) -> R<f64> {
    match digits.parse::<f64>() {
        Ok(x) if x.is_finite() => Ok(x),
        _ => Err("OverflowError: int too large to convert to float".into()),
    }
}

/// Port of `_num`: the value as a float when it is a finite int or float (never a bool), else None.
pub fn _num(v: Value) -> Result<Option<f64>, String> {
    match &v {
        Value::Number(n) => Ok(n.as_f64().filter(|x| x.is_finite())),
        _ => match marker(&v) {
            // an int past i64: `math.isfinite` converts it first
            Some(("$int", Value::String(digits))) => int_to_float(digits).map(Some),
            // NaN, an infinity (not finite) or -0.0
            Some(("$num", Value::String(s))) => Ok((s == "-0").then_some(-0.0)),
            _ => Ok(None),
        },
    }
}

/// `v.get(key)` of a value Python reads with `.get`: Err as Python's AttributeError where it is no dict.
fn get<'a>(v: &'a Value, key: &str) -> R<Option<&'a Value>> {
    match dict(v) {
        Some(m) => Ok(m.get(key)),
        None => Err(format!(
            "AttributeError: '{}' object has no attribute 'get'",
            type_name(v)
        )),
    }
}

/// `(v or {})`, then `.get(key)`.
fn or_get<'a>(v: Option<&'a Value>, key: &str) -> R<Option<&'a Value>> {
    match v.filter(|x| truthy(x)) {
        None => Ok(None),
        Some(x) => get(x, key),
    }
}

/// Port of `summary_facts`: the build facts a stored viewer payload's measures give (`SUMMARY_KEYS`): only what was
/// measured.
pub fn summary_facts(surface: Option<Value>) -> Result<Value, String> {
    let fields = or_get(surface.as_ref(), "quality_fields")?;
    let s = or_get(fields, "summary")?.filter(|x| truthy(x));
    let mut out = Map::new();
    for k in SUMMARY_KEYS {
        let got = match s {
            None => None,
            Some(s) => get(s, k)?,
        };
        let Some(v) = got else { continue };
        if _num(v.clone())?.is_some() {
            out.insert(k.to_owned(), v.clone());
        }
    }
    Ok(Value::Object(out))
}

/// Port of `_drawn_count`: the faces a patch draws, its `face_count` else its `tri_count` when either is an int (a
/// bool is not), else 0.
pub fn _drawn_count(p: Value) -> Result<Value, String> {
    for k in ["face_count", "tri_count"] {
        let Some(v) = get(&p, k)? else { continue };
        let int = match v {
            Value::Number(n) => !n.is_f64(),
            _ => matches!(marker(v), Some(("$int", _))),
        };
        if int {
            return Ok(v.clone());
        }
    }
    Ok(Value::from(0))
}
