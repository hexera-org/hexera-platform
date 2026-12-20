//! The Rust port of `src/meshpipeline/pipeline/repair_goal.py` `choice_of`: the customer's
//! three-way choice for a run (meshing, standalone, off), read from its stored state. A stored
//! request that no longer validates is no goal at all: today's run, "meshing".

#![forbid(unsafe_code)]

use serde_json::Value;

/// `MAX_AUTO_ACCEPT_MM`.
const MAX_AUTO_ACCEPT_MM: f64 = 1.0;

/// A one-key `$` marker (the recording's encoding of a value JSON cannot hold).
fn marker(v: &Value) -> bool {
    matches!(v, Value::Object(m) if m.len() == 1 && m.keys().all(|k| k.starts_with('$')))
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
}
