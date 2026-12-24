//! The Rust port of `src/meshpipeline/pipeline/repair_goal.py` `choice_of`: the customer's
//! three-way choice for a run (meshing, standalone, off), read from its stored state. A stored
//! request that no longer validates is no goal at all: today's run, "meshing". And `parsed_data`: a request a producer
//! was handed (the operator's standalone route), validated as `parse` validates it, as plain data, or
//! `GoalRequestError`.

#![forbid(unsafe_code)]

use domain_extent_gate_rs::port::{dict, repr, text, type_name};
use serde_json::Value;

/// `MAX_AUTO_ACCEPT_MM`.
const MAX_AUTO_ACCEPT_MM: f64 = 1.0;

/// A one-key `$` marker (the recording's encoding of a value JSON cannot hold).
fn marker(v: &Value) -> bool {
    v.as_object()
        .and_then(vocabulary_rs::port::marker)
        .is_some()
}

/// `bool(v)` for the values a stored request holds.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(m) => !m.is_empty(),
    }
}

/// `_threshold` accepts it: absent, or a real finite number in 0..=MAX_AUTO_ACCEPT_MM.
fn threshold_ok(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null) => true,
        Some(Value::Number(n)) => n
            .as_f64()
            .is_some_and(|x| x.is_finite() && (0.0..=MAX_AUTO_ACCEPT_MM).contains(&x)),
        // -0.0 (written as a marker) is finite and not below 0
        Some(Value::Object(m)) if m.len() == 1 => {
            m.get("$num") == Some(&Value::String("-0".into()))
        }
        // a bool, a string, a container, or another marker (nan, inf, an int too big for the bound)
        _ => false,
    }
}

/// `parse(raw).choice`, or `None` where `parse` raises `GoalRequestError`.
fn parsed_choice(raw: &Value) -> Option<&'static str> {
    let goal_only;
    let payload = match raw {
        Value::String(_) => {
            goal_only = serde_json::Map::from_iter([("goal".to_owned(), raw.clone())]);
            &goal_only
        }
        Value::Object(m) if !marker(raw) => m,
        _ => return None,
    };
    // `_bypass`: a real boolean or absent
    if !matches!(
        payload.get("auto_accept_repairs"),
        None | Some(Value::Null | Value::Bool(_))
    ) {
        return None;
    }
    if !threshold_ok(payload.get("auto_accept_deviation_mm")) {
        return None;
    }
    match payload.get("goal").and_then(Value::as_str) {
        Some("off") => Some("off"),
        Some("standalone") => Some("standalone"),
        Some("meshing") => Some("meshing"),
        _ => None,
    }
}

/// Port of `choice_of` (`src/meshpipeline/pipeline/repair_goal.py:202`).
pub fn choice_of(state: Value) -> Result<String, String> {
    // `state.get("repair_goal") if hasattr(state, "get")`: only a dict has `get`
    let raw = match &state {
        Value::Object(m) if !marker(&state) => m.get("repair_goal").filter(|r| truthy(r)),
        _ => None,
    };
    Ok(raw.and_then(parsed_choice).unwrap_or("meshing").to_owned())
}

/// `THRESHOLD_FIELD`, `BYPASS_FIELD`.
const THRESHOLD_FIELD: &str = "auto_accept_deviation_mm";
const BYPASS_FIELD: &str = "auto_accept_repairs";

fn refused(text: String) -> String {
    format!("meshpipeline.pipeline.repair_goal.GoalRequestError: {text}")
}

/// `_threshold(value)`: None for none declared, the number, or the refusal.
fn threshold(value: Option<&Value>) -> Result<Option<f64>, String> {
    let value = match value {
        None | Some(Value::Null) => return Ok(None),
        Some(v) => v,
    };
    let mark = value.as_object().and_then(vocabulary_rs::port::marker);
    let number = match (mark, value) {
        (Some(("$num", Value::String(s))), _) => match s.as_str() {
            "NaN" => f64::NAN,
            "Infinity" => f64::INFINITY,
            "-Infinity" => f64::NEG_INFINITY,
            _ => -0.0,
        },
        // `float(int)`: an int past the float range is Python's OverflowError
        (Some(("$int", Value::String(d))), _) => match d.parse::<f64>() {
            Ok(x) if x.is_finite() => x,
            _ => return Err("OverflowError: int too large to convert to float".into()),
        },
        (None, Value::Number(n)) => n.as_f64().ok_or("a number serde cannot read")?,
        _ => {
            return Err(refused(format!(
                "{THRESHOLD_FIELD} must be a number of millimetres or omitted, not {}",
                type_name(value)
            )));
        }
    };
    if !number.is_finite() {
        return Err(refused(format!(
            "{THRESHOLD_FIELD} must be a finite number, not {}",
            repr(value)
        )));
    }
    if number < 0.0 {
        return Err(refused(format!(
            "{THRESHOLD_FIELD} may not be negative ({})",
            repr(&float_value(Some(number)))
        )));
    }
    if number > MAX_AUTO_ACCEPT_MM {
        return Err(refused(format!(
            "{THRESHOLD_FIELD} {} is over the {} mm bound - a wider threshold is a request to skip the reviewer, \
             which is a person's decision",
            repr(&float_value(Some(number))),
            repr(&float_value(Some(MAX_AUTO_ACCEPT_MM)))
        )));
    }
    Ok(Some(number))
}

/// A float as the recording writes it (-0.0 as its marker).
fn float_value(x: Option<f64>) -> Value {
    match x {
        None => Value::Null,
        Some(x) if x == 0.0 && x.is_sign_negative() => serde_json::json!({"$num": "-0"}),
        Some(x) => serde_json::Number::from_f64(x).map_or(Value::Null, Value::Number),
    }
}

/// Port of `parsed_data` (`src/meshpipeline/pipeline/repair_goal.py:174`): `parse(payload)` as
/// `{"state": to_state(), "goal": goal.value, "auto_accept_mm": ...}`.
pub fn parsed_data(payload: Value) -> Result<Value, String> {
    let goal_only;
    let request = if text(&payload).is_some() {
        goal_only = serde_json::json!({ "goal": payload });
        &goal_only
    } else {
        &payload
    };
    let Some(items) = dict(request) else {
        return Err(refused(format!(
            "a repair goal request must be an object with a `goal`, not {}",
            type_name(request)
        )));
    };
    // `payload.get(key)` for a str key (the last of equal keys, as a dict keeps it)
    let get = |key: &str| {
        items
            .iter()
            .rev()
            .find(|(k, _)| k.as_str() == Some(key))
            .map(|(_, v)| *v)
    };
    let name = get("goal").unwrap_or(&Value::Null);
    let bypass = match get(BYPASS_FIELD) {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(v) => {
            return Err(refused(format!(
                "{BYPASS_FIELD} must be true or false, not {}",
                type_name(v)
            )));
        }
    };
    let threshold = threshold(get(THRESHOLD_FIELD))?;
    let (choice, goal, threshold, bypass) = match name.as_str() {
        // mesh only: a bypass or a threshold beside it is dropped
        Some("off") => ("off", "meshing", None, false),
        Some("standalone") => ("standalone", "standalone", threshold, bypass),
        Some("meshing") => ("meshing", "meshing", threshold, bypass),
        _ => {
            return Err(refused(format!(
                "`goal` must be one of ['meshing', 'standalone', 'off'], not {}",
                repr(name)
            )));
        }
    };
    let mut state = serde_json::Map::new();
    state.insert("goal".into(), Value::String(choice.into()));
    state.insert(THRESHOLD_FIELD.into(), float_value(threshold));
    if bypass {
        state.insert(BYPASS_FIELD.into(), Value::Bool(true));
    }
    Ok(serde_json::json!({
        "state": state, "goal": goal, "auto_accept_mm": float_value(threshold),
    }))
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn a_goal_that_no_longer_validates_is_todays_run() {
        assert_eq!(
            choice_of(json!({"repair_goal": "standalone"})).unwrap(),
            "standalone"
        );
        assert_eq!(
            choice_of(json!({"repair_goal": {"goal": "off", "auto_accept_deviation_mm": 0.5}}))
                .unwrap(),
            "off"
        );
        assert_eq!(
            choice_of(
                json!({"repair_goal": {"goal": "standalone", "auto_accept_deviation_mm": 2}})
            )
            .unwrap(),
            "meshing"
        );
        assert_eq!(
            choice_of(json!({"repair_goal": {"goal": "off", "auto_accept_repairs": "no"}}))
                .unwrap(),
            "meshing"
        );
        assert_eq!(choice_of(json!(["repair_goal"])).unwrap(), "meshing");
    }

    #[test]
    fn a_request_parsed_as_the_route_reads_it() {
        assert_eq!(
            parsed_data(json!({"goal": "off", "auto_accept_deviation_mm": 0.5})).unwrap(),
            json!({"state": {"goal": "off", "auto_accept_deviation_mm": null}, "goal": "meshing", "auto_accept_mm": null})
        );
        assert_eq!(
            parsed_data(json!({"goal": "standalone", "auto_accept_deviation_mm": 1.5}))
                .unwrap_err(),
            "meshpipeline.pipeline.repair_goal.GoalRequestError: auto_accept_deviation_mm 1.5 is over the 1.0 mm bound - a wider threshold is a \
             request to skip the reviewer, which is a person's decision"
        );
        assert!(
            parsed_data(json!({"goal": "x"}))
                .unwrap_err()
                .ends_with("not 'x'")
        );
    }
}
