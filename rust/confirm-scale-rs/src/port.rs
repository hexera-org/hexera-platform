//! The Rust port of `src/meshpipeline/application/confirm_scale.py`: the confirm form's own field rules (a direction,
//! a positive size, the far-field margins), the form re-read in the unit that stands, every length of a facts dict
//! re-read by a factor, the part's size and proposed reference lengths re-read from the stored check, and which way is
//! up as the code decides it.

#![forbid(unsafe_code)]

use confirmation_openings_rs::port::py::{R, float_or_none, fv, is, list, round_to, show, str_or};
use serde_json::{Value, json};
use turn_rs::port::carry::{answer, call, unlone};
use turn_rs::port::dicts::{dict_value, hashable, items_of, marker, py_type};
use turn_rs::port::{at, number, sort_keys};
use vocabulary_rs::port::truthy;

const UP_AXES: [&str; 6] = ["+z", "-z", "+y", "-y", "+x", "-x"];
const DEFAULT_UP: &str = "+z";
const CODE_TURNS_AT: f64 = 0.6;
const MODEL_TURNS_AT: f64 = 0.8;
const ALLOWED: [&str; 4] = ["upstream", "downstream", "lateral", "vertical"];

/// `sum(floats)` as CPython 3.12 adds them (Neumaier's compensation, added back only when finite).
fn py_sum(items: impl Iterator<Item = f64>) -> f64 {
    let (mut total, mut lost) = (0.0_f64, 0.0);
    for x in items {
        let t = total + x;
        lost += if total.abs() >= x.abs() {
            (total - t) + x
        } else {
            (x - t) + total
        };
        total = t;
    }
    if lost != 0.0 && lost.is_finite() {
        total + lost
    } else {
        total
    }
}

/// Whether a value is a Python int or float (`isinstance(v, (int, float)) and not isinstance(v, bool)`).
fn is_number(v: &Value) -> bool {
    matches!(py_type(v), "int" | "float") && !v.is_boolean()
}

/// `{}` when the value is no dict (`v if isinstance(v, dict) else {}`).
fn dict_or_empty(v: Value) -> Value {
    if items_of(&v).is_some() { v } else { json!({}) }
}

/// `(v or {})` with the dict's `.get(key) or {}`.
fn get_or_empty(v: &Value, key: &str) -> R<Value> {
    let got = at(v, key)?;
    Ok(if truthy(&got) { got } else { json!({}) })
}

// ------------------------------------------------------------------ the confirm form's field rules ----

/// Port of `extents_checked`.
fn extents(v: &Value) -> R<Value> {
    if v.is_null() {
        return Ok(Value::Null);
    }
    let mut bad: Vec<(Value, Value)> = Vec::new();
    for k in list(v)? {
        hashable(&k)?;
        if !k.as_str().is_some_and(|s| ALLOWED.contains(&s)) {
            bad.push((k, Value::Null));
        }
    }
    sort_keys(&mut bad)?;
    if !bad.is_empty() {
        let mut names = Vec::new();
        for (i, (k, _)) in bad.iter().enumerate() {
            let name = k.as_str().ok_or_else(|| {
                format!(
                    "TypeError: sequence item {i}: expected str instance, {} found",
                    py_type(k)
                )
            })?;
            names.push(name.to_owned());
        }
        return Err(format!(
            "ValueError: unknown far-field margin(s): {}",
            names.join(", ")
        ));
    }
    let pairs = items_of(v).ok_or_else(|| {
        format!(
            "AttributeError: '{}' object has no attribute 'items'",
            py_type(v)
        )
    })?;
    let mut out = Vec::new();
    for (k, x) in pairs {
        let positive = if is_number(&x) || x.is_boolean() {
            let f = number(&x)?;
            f.is_finite() && f > 0.0
        } else {
            false
        };
        if !positive {
            return Err(format!(
                "ValueError: the {} margin must be a positive number of body lengths",
                show(&k)?
            ));
        }
        out.push((k, fv(number(&x)?)));
    }
    Ok(dict_value(out))
}

// ------------------------------------------------------------------ lengths re-read by a factor ----

/// Port of `_scale_numbers`.
fn scale_numbers(v: &Value, k: f64) -> R<Value> {
    if is_number(v) {
        return Ok(fv(round_to(number(v)? * k, 6)));
    }
    if let Value::Array(items) = v {
        return items
            .iter()
            .map(|x| scale_numbers(x, k))
            .collect::<R<Vec<_>>>()
            .map(Value::Array);
    }
    Ok(v.clone())
}

/// Port of `rescaled_lengths`.
fn rescaled(value: &Value, k: f64) -> R<Value> {
    if let Some(pairs) = items_of(value) {
        let mut out = Vec::new();
        for (key, v) in pairs {
            let Some(name) = key.as_str() else {
                return Err(format!(
                    "AttributeError: '{}' object has no attribute 'endswith'",
                    py_type(&key)
                ));
            };
            let got = if name.ends_with("_mm2") || name.ends_with("_m2") {
                scale_numbers(&v, k * k)?
            } else if name.ends_with("_mm") || name.ends_with("_m") {
                // (`key in ("bbox_min_m", "bbox_max_m")` ends with "_m" too)
                scale_numbers(&v, k)?
            } else {
                rescaled(&v, k)?
            };
            out.push((key, got));
        }
        return Ok(dict_value(out));
    }
    if marker(value).is_none()
        && let Value::Array(items) = value
    {
        return items
            .iter()
            .map(|x| rescaled(x, k))
            .collect::<R<Vec<_>>>()
            .map(Value::Array);
    }
    Ok(value.clone())
}

/// Port of `confirmed_unit_form`.
fn unit_form(plain: &Value, scale_to_metres: Option<f64>) -> R<Value> {
    let Some(scale) = scale_to_metres else {
        return Ok(Value::Null);
    };
    let form_scale = at(plain, "scale_to_m")?;
    if !truthy(&form_scale) {
        return Ok(Value::Null);
    }
    let was = number(&form_scale)?;
    if was == 0.0 {
        return Err("ZeroDivisionError: float division by zero".into());
    }
    let k = scale / was;
    if (k - 1.0).abs() <= 1e-9 {
        return Ok(Value::Null);
    }
    let kept: Vec<(Value, Value)> = items_of(plain)
        .unwrap_or_default()
        .into_iter()
        .filter(|(key, _)| key.as_str() != Some("scale_to_m"))
        .collect();
    let read = rescaled(&dict_value(kept), k)?;
    let mut out = items_of(&read).unwrap_or_default();
    out.push((json!("scale_to_m"), fv(scale)));
    Ok(dict_value(out))
}

// ------------------------------------------------------------------ which way is up ----

/// Port of `_unit_number`: a finite number in [0, 1], else None (an int too large for a float raises).
fn unit_number(v: &Value) -> R<Option<f64>> {
    if v.is_boolean() {
        return Ok(None);
    }
    Ok(float_or_none(v)?.filter(|x| x.is_finite()).map(|x| {
        let low = if x < 1.0 { x } else { 1.0 };
        if low > 0.0 { low } else { 0.0 }
    }))
}

/// `said(axis, conf, words)`.
fn said(axis: &str, conf: f64, words: String) -> Value {
    json!({"up_axis": axis, "up_axis_confidence": fv(round_to(conf, 2)), "up_axis_from": words})
}

/// `v.get(key) if v.get(key) in UP_AXES else None`.
fn axis_of(v: &Value, key: &str) -> R<Option<String>> {
    Ok(match at(v, key)? {
        Value::String(s) if UP_AXES.contains(&s.as_str()) => Some(s),
        _ => None,
    })
}

/// `_unit_number(v.get(key)) or 0.0`.
fn sureness(v: &Value, key: &str) -> R<f64> {
    Ok(unit_number(&at(v, key)?)?
        .filter(|x| *x != 0.0)
        .unwrap_or(0.0))
}

/// Port of `decide_up`.
fn up(flow: &str, code: Value, vision: Value) -> R<Value> {
    if flow != "external" {
        return Ok(said(
            DEFAULT_UP,
            0.0,
            "as drawn: the fluid flows through the part".into(),
        ));
    }
    let (code, vision) = (dict_or_empty(code), dict_or_empty(vision));
    let c_axis = axis_of(&code, "axis")?;
    let v_axis = axis_of(&vision, "up_axis")?;
    let c_conf = sureness(&code, "confidence")?;
    let v_conf = sureness(&vision, "up_confidence")?;
    let shape = str_or(&at(&code, "reason")?)?;
    if let Some(c) = &c_axis {
        if v_axis.as_ref() == Some(c) {
            let conf = 1.0 - (1.0 - c_conf) * (1.0 - v_conf);
            return Ok(said(c, conf, format!("{shape}, and the pictures agree")));
        }
        if c_conf >= CODE_TURNS_AT {
            return Ok(match &v_axis {
                Some(v) => said(
                    c,
                    0.75 * c_conf,
                    format!("{shape} (in the pictures it looked {v} up)"),
                ),
                None => said(c, c_conf, shape),
            });
        }
    }
    if let Some(v) = &v_axis
        && v_conf >= MODEL_TURNS_AT
    {
        let from = at(&vision, "up_from")?;
        let words = if truthy(&from) {
            show(&from)?
        } else {
            format!("it looks the right way up with {v} up")
        };
        return Ok(said(v, v_conf, words));
    }
    Ok(said(
        DEFAULT_UP,
        0.0,
        "as drawn: nothing says otherwise".into(),
    ))
}

// ------------------------------------------------------------------ the stored check's lengths ----

/// `round(float(v) * k, 6)`.
fn scaled(v: &Value, k: f64) -> R<f64> {
    Ok(round_to(number(v)? * k, 6))
}

/// Port of `_measuring_steps_guess`.
fn steps_guess(facts: &Value) -> R<Value> {
    let guessed = (|| -> R<f64> {
        let flow = str_or(&at(facts, "flow")?)?;
        let up = up(&flow, at(facts, "up_evidence")?, Value::Null)?;
        let axis = up["up_axis"].as_str().unwrap_or(DEFAULT_UP).to_owned();
        let got =
            geometry_fields_rs::port::external_defaults(facts.clone(), None, Some(axis), true)?;
        number(&at(&got, "reference_length_mm")?)
    })();
    match guessed {
        Ok(x) => Ok(fv(x)),
        Err(e) if is(&e, &["KeyError", "TypeError", "ValueError", "IndexError"]) => Ok(Value::Null),
        Err(e) => Err(e),
    }
}

/// Port of `stored_lengths`.
fn lengths(stored_check: &Value, scale_to_m: f64) -> R<Value> {
    let base = if truthy(stored_check) {
        stored_check.clone()
    } else {
        json!({})
    };
    let facts = get_or_empty(&base, "facts")?;
    let proposal = get_or_empty(&base, "proposal")?;
    let nothing = || json!({"$tuple": [null, {"$tuple": []}]});
    let mut was = at(&facts, "scale_to_m")?;
    if !truthy(&was) {
        was = json!(0.001);
    }
    let was = match number(&was) {
        Ok(x) => x,
        Err(e) if is(&e, &["TypeError", "ValueError"]) => return Ok(nothing()),
        Err(e) => return Err(e),
    };
    if was == 0.0 {
        return Ok(nothing());
    }
    let k = scale_to_m / was;
    let sizes = (|| -> R<Vec<Value>> {
        let mut from = at(&facts, "size_mm")?;
        if !truthy(&from) {
            from = at(&proposal, "size_mm")?;
        }
        if !truthy(&from) {
            return Ok(Vec::new());
        }
        list(&from)?.iter().map(|v| scaled(v, k).map(fv)).collect()
    })();
    let sizes = match sizes {
        Ok(s) => Some(s),
        Err(e) if is(&e, &["TypeError", "ValueError"]) => None,
        Err(e) => return Err(e),
    };
    let mut offered = Vec::new();
    for length in [at(&proposal, "reference_length_mm")?, steps_guess(&facts)?] {
        if !truthy(&length) {
            continue;
        }
        match scaled(&length, k) {
            Ok(x) => offered.push(fv(x)),
            Err(e) if is(&e, &["TypeError", "ValueError"]) => {}
            Err(e) => return Err(e),
        }
    }
    let sizes = match sizes {
        Some(s) if s.len() == 3 => Value::Array(s),
        _ => Value::Null,
    };
    Ok(json!({"$tuple": [sizes, {"$tuple": offered}]}))
}

// ------------------------------------------------------------------ the exports ----

/// Port of `normal_direction` (`src/meshpipeline/application/confirm_scale.py:17`).
pub fn normal_direction(v: Option<Vec<f64>>) -> Result<Option<Vec<f64>>, String> {
    let Some(v) = v.filter(|v| v.len() == 3 && v.iter().all(|x| x.is_finite())) else {
        return Ok(None);
    };
    let length = py_sum(v.iter().map(|x| x * x)).sqrt();
    Ok((length > 0.0).then(|| v.iter().map(|x| x / length).collect()))
}

/// Port of `positive_size` (`src/meshpipeline/application/confirm_scale.py:27`).
pub fn positive_size(v: Option<f64>) -> Result<Option<f64>, String> {
    Ok(v.filter(|x| x.is_finite() && *x > 0.0))
}

/// Port of `extents_checked` (`src/meshpipeline/application/confirm_scale.py:33`).
pub fn extents_checked(v: Option<serde_json::Value>) -> Result<Option<serde_json::Value>, String> {
    let _call = call();
    let got = answer(unlone(v.unwrap_or_default()).and_then(|v| extents(&v)))?;
    Ok(Some(got).filter(|g| !g.is_null()))
}

/// Port of `rescaled_lengths` (`src/meshpipeline/application/confirm_scale.py:49`).
pub fn rescaled_lengths(value: serde_json::Value, k: f64) -> Result<serde_json::Value, String> {
    let _call = call();
    answer(unlone(value).and_then(|v| rescaled(&v, k)))
}

/// Port of `confirmed_unit_form` (`src/meshpipeline/application/confirm_scale.py:76`).
pub fn confirmed_unit_form(
    plain: serde_json::Value,
    scale_to_metres: Option<f64>,
) -> Result<Option<serde_json::Value>, String> {
    let _call = call();
    let got = answer(unlone(plain).and_then(|p| unit_form(&p, scale_to_metres)))?;
    Ok(Some(got).filter(|g| !g.is_null()))
}

/// Port of `decide_up` (`src/meshpipeline/application/confirm_scale.py:97`).
pub fn decide_up(
    flow: String,
    code: Option<serde_json::Value>,
    vision: Option<serde_json::Value>,
) -> Result<serde_json::Value, String> {
    let _call = call();
    let read = |v: Option<Value>| unlone(v.unwrap_or_default());
    answer((|| up(&flow, read(code)?, read(vision)?))())
}

/// Port of `stored_lengths` (`src/meshpipeline/application/confirm_scale.py:143`).
pub fn stored_lengths(
    stored_check: Option<serde_json::Value>,
    scale_to_m: f64,
) -> Result<serde_json::Value, String> {
    let _call = call();
    answer(unlone(stored_check.unwrap_or_default()).and_then(|s| lengths(&s, scale_to_m)))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_normal_is_made_a_unit_vector() {
        assert_eq!(
            normal_direction(Some(vec![3.0, 4.0, 0.0])),
            Ok(Some(vec![0.6, 0.8, 0.0]))
        );
        assert_eq!(normal_direction(Some(vec![0.0, 0.0, 0.0])), Ok(None));
        assert_eq!(normal_direction(Some(vec![1.0, 2.0])), Ok(None));
        assert_eq!(normal_direction(Some(vec![f64::NAN, 0.0, 1.0])), Ok(None));
    }

    #[test]
    fn lengths_scale_by_their_unit_and_areas_by_its_square() {
        let got = rescaled_lengths(
            json!({"a_mm": 2, "b_mm2": [1.5], "n": 3, "c": {"d_m": 0.5}}),
            10.0,
        );
        assert_eq!(
            got,
            Ok(json!({"a_mm": 20.0, "b_mm2": [150.0], "n": 3, "c": {"d_m": 5.0}}))
        );
    }

    #[test]
    fn an_unknown_margin_is_refused_by_name() {
        let got = extents_checked(Some(json!({"zeta": 1.0, "alpha": 2.0})));
        assert_eq!(
            got,
            Err("ValueError: unknown far-field margin(s): alpha, zeta".into())
        );
        assert_eq!(
            extents_checked(Some(json!({"upstream": 3}))),
            Ok(Some(json!({"upstream": 3.0})))
        );
    }

    #[test]
    fn the_shape_and_the_pictures_agreeing_is_surer() {
        let code = json!({"axis": "-z", "confidence": 0.8, "reason": "it stands on feet"});
        let vision = json!({"up_axis": "-z", "up_confidence": 0.5});
        let got = decide_up("external".into(), Some(code), Some(vision));
        assert_eq!(got.map(|v| v["up_axis_confidence"].clone()), Ok(json!(0.9)));
    }
}
