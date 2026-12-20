//! The Rust port of `src/meshpipeline/engines/fitness.py`'s pure helpers: the Wilson bounds on a
//! pass rate, which evidence levels describe a shape class, and a ladder re-ordered by a ranking.
//! The functions that take `ShapeTraits`, `EngineFit` or `Evidence`, and `recommend` with what
//! reads the committed table, stay in Python.
//!
//! `class_levels`' levels arrive in the recording encoding (tuples as `$tuple`, sets as `$set`).

#![forbid(unsafe_code)]

use num_bigint::BigUint;
use serde_json::Value;

/// `fitness.Z95`.
const Z95: f64 = 1.959964;

/// `a / b` for ints as Python divides them: correctly rounded (`b > 0`).
fn true_div(a: i64, b: i64) -> f64 {
    const EXACT: u64 = 1 << 53;
    if a.unsigned_abs() <= EXACT && b.unsigned_abs() <= EXACT {
        return a as f64 / b as f64;
    }
    let (num, den) = (
        BigUint::from(a.unsigned_abs()),
        BigUint::from(b.unsigned_abs()),
    );
    // scale so the quotient carries 55 or more bits, then round it to 53, half to even
    let shift =
        55 + i64::try_from(den.bits()).unwrap_or(0) - i64::try_from(num.bits()).unwrap_or(0);
    let (n, d) = match u32::try_from(shift) {
        Ok(s) => (num << s, den),
        Err(_) => (num, den << u32::try_from(-shift).unwrap_or(0)),
    };
    let (q, sticky) = (&n / &d, &n % &d != BigUint::ZERO);
    let extra = u32::try_from(q.bits().saturating_sub(53)).unwrap_or(0);
    let low = &q & ((BigUint::from(1u8) << extra) - 1u8);
    let half = BigUint::from(1u8) << extra.saturating_sub(1);
    let mut top: u64 = u64::try_from(&q >> extra).unwrap_or(0);
    if extra > 0 && (low > half || low == half && (sticky || top % 2 == 1)) {
        top += 1;
    }
    let exp = i32::try_from(i64::from(extra) - shift).unwrap_or(0);
    let magnitude = top as f64 * 2f64.powi(exp);
    if a < 0 { -magnitude } else { magnitude }
}

/// `_wilson(passed, runs)`: the 95% Wilson interval of a pass rate.
fn wilson(passed: i64, runs: i64) -> (f64, f64) {
    if runs <= 0 {
        return (0.0, 1.0);
    }
    let p = true_div(passed, runs).clamp(0.0, 1.0);
    let n = runs as f64;
    let z2 = Z95 * Z95;
    let centre = (p + z2 / (2.0 * n)) / (1.0 + z2 / n);
    let half = Z95 * (p * (1.0 - p) / n + z2 / (4.0 * n * n)).sqrt() / (1.0 + z2 / n);
    // Python's max(0.0, x) and min(1.0, x): the first argument unless the second beats it
    let (low, high) = (centre - half, centre + half);
    (
        if low > 0.0 { low } else { 0.0 },
        if high < 1.0 { high } else { 1.0 },
    )
}

/// Port of `wilson_lower` (`src/meshpipeline/engines/fitness.py:473`).
pub fn wilson_lower(passed: i64, runs: i64) -> Result<f64, String> {
    Ok(wilson(passed, runs).0)
}

/// Port of `wilson_upper` (`src/meshpipeline/engines/fitness.py:478`).
pub fn wilson_upper(passed: i64, runs: i64) -> Result<f64, String> {
    Ok(wilson(passed, runs).1)
}

/// `type(v).__name__` for the values a level can hold.
fn type_name(v: &Value) -> &'static str {
    match v {
        Value::Null => "NoneType",
        Value::Bool(_) => "bool",
        Value::Number(n) if n.is_f64() => "float",
        Value::Number(_) => "int",
        Value::String(_) => "str",
        Value::Array(_) => "list",
        Value::Object(m) if m.len() == 1 && m.contains_key("$int") => "int",
        Value::Object(m) if m.len() == 1 && m.contains_key("$num") => "float",
        Value::Object(_) => "dict",
    }
}

/// `list(v)`: list, tuple and set items, a str's characters, a dict's keys; `None` for a value
/// that cannot be iterated.
fn iterate(v: &Value) -> Option<Vec<Value>> {
    let marked = |key: &str| {
        v.as_object()
            .filter(|m| m.len() == 1)
            .and_then(|m| m.get(key))
    };
    match (v, marked("$tuple").or_else(|| marked("$set"))) {
        (_, Some(Value::Array(a))) | (Value::Array(a), None) => Some(a.clone()),
        (Value::String(s), _) => Some(s.chars().map(|c| Value::String(c.into())).collect()),
        (Value::Object(m), _) if marked("$int").is_none() && marked("$num").is_none() => {
            Some(m.keys().map(|k| Value::String(k.clone())).collect())
        }
        _ => None,
    }
}

/// `a, b, ... = v` with `n` targets: the items, or Python's unpacking error.
fn unpack(v: &Value, n: usize) -> Result<Vec<Value>, String> {
    let items = iterate(v).ok_or_else(|| {
        format!(
            "TypeError: cannot unpack non-iterable {} object",
            type_name(v)
        )
    })?;
    match items.len() {
        k if k < n => Err(format!(
            "ValueError: not enough values to unpack (expected {n}, got {k})"
        )),
        k if k > n => Err(format!(
            "ValueError: too many values to unpack (expected {n})"
        )),
        _ => Ok(items),
    }
}

/// Port of `class_levels` (`src/meshpipeline/engines/fitness.py:483`).
pub fn class_levels(levels: Value, cls: String, detail: String) -> Result<Vec<i64>, String> {
    let levels = iterate(&levels)
        .ok_or_else(|| format!("TypeError: '{}' object is not iterable", type_name(&levels)))?;
    let mut out = Vec::new();
    for (i, level) in levels.iter().enumerate() {
        let key = unpack(&unpack(level, 2)?[0], 4)?;
        if key[1].as_str() == Some(&cls) && (key[3].as_str() == Some(&detail) || cls.is_empty()) {
            out.push(i64::try_from(i).map_err(|e| e.to_string())?);
        }
    }
    Ok(out)
}

/// Port of `ranked_engines` (`src/meshpipeline/engines/fitness.py:1030`): ranked engines first,
/// in ranking order (an engine ranked twice takes its last place), then the rest as declared.
pub fn ranked_engines(order: Vec<String>, ranking: Vec<String>) -> Result<Vec<String>, String> {
    let pos = |e: &String| ranking.iter().rposition(|r| r == e);
    let mut known: Vec<String> = order.iter().filter(|e| pos(e).is_some()).cloned().collect();
    known.sort_by_key(|e| pos(e));
    known.extend(order.iter().filter(|e| pos(e).is_none()).cloned());
    Ok(known)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn python_division_and_order() {
        assert_eq!(true_div(1, 3), 1.0 / 3.0);
        assert_eq!(
            true_div(9_007_199_254_740_993, 9_007_199_254_740_995),
            0.9999999999999998
        );
        let order = vec!["a".into(), "b".into(), "c".into()];
        assert_eq!(
            ranked_engines(order, vec!["c".into(), "a".into()]).unwrap(),
            ["c", "a", "b"]
        );
    }
}
