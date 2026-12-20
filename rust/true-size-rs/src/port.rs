//! The Rust port of `src/meshpipeline/contracts/true_size.py` (UNIT-7), the plain-data part.
//! `SizeVerdict` and `judge` stay in Python until their callers move.

#![forbid(unsafe_code)]

use serde_json::Value;

/// `_UNIT_SCALES` values, in the original's order.
const UNIT_SCALES: [f64; 6] = [1.0, 0.01, 0.001, 1e-6, 0.0254, 0.3048];
const FACTOR_TOL: f64 = 0.06;

/// `PLAIN_FACTORS`: every ratio of two different scales, as a sorted set.
fn plain_factors() -> Vec<f64> {
    let mut out: Vec<f64> = UNIT_SCALES
        .iter()
        .flat_map(|a| {
            UNIT_SCALES
                .iter()
                .filter(move |b| a != *b)
                .map(move |b| a / b)
        })
        .collect();
    out.sort_by(f64::total_cmp);
    out.dedup();
    out
}

/// Port of `plain_factor` (`src/meshpipeline/contracts/true_size.py:18`).
pub fn plain_factor(ratio: f64) -> Result<Option<f64>, String> {
    // `not r > 0`: also true for NaN, which compares as nothing
    if ratio.partial_cmp(&0.0) != Some(std::cmp::Ordering::Greater) {
        return Ok(None);
    }
    Ok(plain_factors()
        .into_iter()
        .find(|f| (ratio / f - 1.0).abs() <= FACTOR_TOL))
}

/// Python `str.isspace` for one character: Rust's `char::is_whitespace` plus U+001C..U+001F.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c)
}

/// Python `float(s)` for a `str` (ASCII digits): surrounding whitespace, a sign, `inf`/`nan`
/// words, and `_` only between two digits. `None` where Python raises `ValueError`.
fn py_float_str(s: &str) -> Option<f64> {
    let t = s.trim_matches(py_space);
    let b = t.as_bytes();
    for (i, &c) in b.iter().enumerate() {
        if c == b'_' {
            let digit = |j: Option<usize>| j.and_then(|j| b.get(j)).is_some_and(u8::is_ascii_digit);
            if !digit(i.checked_sub(1)) || !digit(Some(i + 1)) {
                return None;
            }
        } else if !c.is_ascii() {
            return None;
        }
    }
    t.replace('_', "").parse::<f64>().ok()
}

/// Python `float(x)` on one item `_sides` iterates. `None` where Python raises `TypeError` or
/// `ValueError` (the two `_sides` catches).
fn py_float(v: &Value) -> Option<f64> {
    match v {
        Value::Bool(b) => Some(f64::from(u8::from(*b))),
        Value::Number(n) => n.as_f64(),
        Value::String(s) => py_float_str(s),
        Value::Object(m) if m.len() == 1 => match m.iter().next() {
            Some((k, Value::String(s))) if k == "$num" => match s.as_str() {
                "NaN" => Some(f64::NAN),
                "Infinity" => Some(f64::INFINITY),
                "-Infinity" => Some(f64::NEG_INFINITY),
                "-0" => Some(-0.0),
                _ => None,
            },
            Some((k, Value::String(s))) if k == "$int" => s.parse::<f64>().ok(),
            _ => None,
        },
        _ => None,
    }
}

/// What `for x in v` yields for the value kinds a recording carries; `None` when `v` is not
/// iterable (`TypeError`).
fn py_iter(v: &Value) -> Option<Vec<Value>> {
    let keys =
        |m: &serde_json::Map<String, Value>| m.keys().map(|k| Value::String(k.clone())).collect();
    match v {
        Value::Array(items) => Some(items.clone()),
        Value::String(s) => Some(s.chars().map(|c| Value::String(c.to_string())).collect()),
        Value::Object(m) if m.len() == 1 && m.keys().all(|k| k.starts_with('$')) => {
            match m.iter().next()? {
                (k, Value::Array(items)) if k == "$tuple" || k == "$set" || k == "$bytes" => {
                    Some(items.clone())
                }
                (k, Value::Array(pairs)) if k == "$dict" => Some(
                    pairs
                        .iter()
                        .filter_map(|p| p.as_array()?.first().cloned())
                        .collect(),
                ),
                (k, Value::Object(inner)) if k == "$object" => Some(keys(inner)),
                _ => None,
            }
        }
        Value::Object(m) => Some(keys(m)),
        _ => None,
    }
}

/// Python `max()` over floats: a later item replaces the current one only when it compares greater.
fn py_max(s: &[f64]) -> f64 {
    s.iter()
        .skip(1)
        .fold(s[0], |m, &x| if x > m { x } else { m })
}

/// Port of `_sides`.
fn sides_of(v: &Value) -> Option<[f64; 3]> {
    let items = py_iter(v)?;
    let s = items
        .iter()
        .map(|x| py_float(x).map(f64::abs))
        .collect::<Option<Vec<f64>>>()?;
    (s.len() == 3 && py_max(&s) > 0.0).then(|| [s[0], s[1], s[2]])
}

/// Python `f"{v:,.0f}"`: rounded half to even on the exact value, with thousands commas.
fn comma_whole(v: f64) -> String {
    let digits = format!("{v:.0}");
    if !digits.bytes().all(|c| c.is_ascii_digit()) {
        return digits; // inf
    }
    let mut out = String::new();
    for (i, c) in digits.chars().enumerate() {
        if i > 0 && (digits.len() - i) % 3 == 0 {
            out.push(',');
        }
        out.push(c);
    }
    out
}

/// Python `f"{v:.3g}"` for a non-negative float.
fn general3(v: f64) -> String {
    if v.is_nan() {
        return "nan".into();
    }
    if v == 0.0 {
        return "0".into();
    }
    let sci = format!("{v:.2e}");
    let (mantissa, exp) = sci.split_once('e').unwrap_or((&sci, "0"));
    let exp: i32 = exp.parse().unwrap_or(0);
    let trim = |s: &str| -> String {
        if s.contains('.') {
            s.trim_end_matches('0').trim_end_matches('.').to_owned()
        } else {
            s.to_owned()
        }
    };
    if (-4..3).contains(&exp) {
        let decimals = usize::try_from(2 - exp).unwrap_or(0);
        trim(&format!("{v:.decimals$}"))
    } else {
        let sign = if exp < 0 { '-' } else { '+' };
        format!("{}e{sign}{:02}", trim(mantissa), exp.abs())
    }
}

/// Port of `mm_words` (`src/meshpipeline/contracts/true_size.py:39`).
pub fn mm_words(sides: serde_json::Value) -> Result<String, String> {
    let s = sides_of(&sides).unwrap_or([0.0; 3]);
    let one = |v: f64| {
        if v >= 10.0 {
            comma_whole(v)
        } else {
            general3(v)
        }
    };
    Ok(format!("{} mm", s.map(one).join(" x ")))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn plain_factors_are_found_within_tolerance() {
        assert_eq!(plain_factor(25.4).unwrap(), Some(0.0254 / 0.001));
        assert_eq!(plain_factor(0.001).unwrap(), Some(0.001));
        assert_eq!(plain_factor(f64::NAN).unwrap(), None);
        assert_eq!(plain_factor(-25.4).unwrap(), None);
        assert_eq!(plain_factor(3.0).unwrap(), None);
    }

    #[test]
    fn mm_words_formats_like_python() {
        assert_eq!(
            mm_words(json!([1200, 1350.5, 110])).unwrap(),
            "1,200 x 1,350 x 110 mm"
        );
        assert_eq!(
            mm_words(json!([9.9999, 0.000012345, 2.5])).unwrap(),
            "10 x 1.23e-05 x 2.5 mm"
        );
        assert_eq!(
            mm_words(json!(["1_000", " 2 ", -3])).unwrap(),
            "1,000 x 2 x 3 mm"
        );
        assert_eq!(mm_words(json!("123")).unwrap(), "1 x 2 x 3 mm");
    }

    #[test]
    fn unusable_sides_say_zeros() {
        for v in [
            json!(null),
            json!([1, 2]),
            json!([0, 0, 0]),
            json!([1, "x", 2]),
            json!(5),
            json!([{"$num": "NaN"}, 1, 2]),
        ] {
            assert_eq!(mm_words(v).unwrap(), "0 x 0 x 0 mm");
        }
        assert_eq!(
            mm_words(json!([1, {"$num": "NaN"}, 2])).unwrap(),
            "1 x nan x 2 mm"
        );
    }
}
