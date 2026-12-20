//! The Rust port of `src/meshpipeline/persistence/repair_job_state.py`: which repair-job
//! transitions are legal, and who a state is waiting on. `RepairJobStatus` is a `str` enum, so a
//! plain string equal to a member's value is that member wherever the original hashes or compares.

#![forbid(unsafe_code)]

use serde_json::{Value, json};

/// `TERMINAL_STATES`.
const TERMINAL: [&str; 5] = [
    "delivered",
    "repair_delivered",
    "cancelled",
    "dead_lettered",
    "expired",
];

/// `AWAITING_HUMAN`.
const AWAITING_HUMAN: [&str; 7] = [
    "waiting_customer",
    "awaiting_strategy",
    "repair_review",
    "mesh_review",
    "manual_cleanup",
    "escalated",
    "delivery_disputed",
];

/// `BLOCKED`.
const BLOCKED: [&str; 2] = ["customer_blocked", "service_failed"];

/// `LEGAL_SOURCES`: target -> the states a transition to it is legal from.
const LEGAL_SOURCES: [(&str, &[&str]); 19] = [
    ("inspecting", &["received", "retrying"]),
    (
        "awaiting_strategy",
        &["inspecting", "repair_review", "mesh_review", "escalated"],
    ),
    ("repairing", &["awaiting_strategy", "retrying"]),
    ("repair_review", &["repairing", "manual_cleanup"]),
    (
        "meshing",
        &["awaiting_strategy", "repair_review", "retrying"],
    ),
    ("mesh_review", &["meshing"]),
    (
        "manual_cleanup",
        &[
            "awaiting_strategy",
            "repair_review",
            "mesh_review",
            "escalated",
        ],
    ),
    ("retrying", &["repair_review", "mesh_review", "escalated"]),
    (
        "escalated",
        &[
            "awaiting_strategy",
            "repairing",
            "repair_review",
            "meshing",
            "mesh_review",
            "manual_cleanup",
            "retrying",
            "service_failed",
        ],
    ),
    (
        "waiting_customer",
        &[
            "received",
            "inspecting",
            "awaiting_strategy",
            "repair_review",
            "mesh_review",
            "manual_cleanup",
            "escalated",
        ],
    ),
    ("received", &["waiting_customer", "customer_blocked"]),
    (
        "customer_blocked",
        &["waiting_customer", "awaiting_strategy", "escalated"],
    ),
    (
        "service_failed",
        &[
            "inspecting",
            "repairing",
            "meshing",
            "retrying",
            "escalated",
        ],
    ),
    ("delivered", &["mesh_review", "delivery_disputed"]),
    ("repair_delivered", &["repair_review", "delivery_disputed"]),
    ("delivery_disputed", &["delivered", "repair_delivered"]),
    ("dead_lettered", &["service_failed", "escalated"]),
    ("expired", &["waiting_customer", "customer_blocked"]),
    (
        "cancelled",
        &[
            "received",
            "inspecting",
            "awaiting_strategy",
            "repairing",
            "repair_review",
            "meshing",
            "mesh_review",
            "manual_cleanup",
            "retrying",
            "escalated",
            "waiting_customer",
            "customer_blocked",
            "service_failed",
        ],
    ),
];

/// `hash(value)`: a list or a dict cannot be a key or a set member.
fn hashable(value: &Value) -> Result<(), String> {
    match value {
        Value::Array(_) => Err("TypeError: unhashable type: 'list'".into()),
        Value::Object(_) => Err("TypeError: unhashable type: 'dict'".into()),
        _ => Ok(()),
    }
}

/// The member a value is equal to (only a `str` can equal a `str` enum's member).
fn member(value: &Value) -> Option<&str> {
    value.as_str()
}

fn sources(target: &Value) -> Result<&'static [&'static str], String> {
    hashable(target)?;
    Ok(member(target)
        .and_then(|t| LEGAL_SOURCES.iter().find(|(k, _)| *k == t))
        .map_or(&[][..], |(_, s)| *s))
}

/// Port of `legal_sources` (`src/meshpipeline/persistence/repair_job_state.py:85`).
pub fn legal_sources(target: Value) -> Result<Value, String> {
    let mut found: Vec<&str> = sources(&target)?.to_vec();
    found.sort_unstable();
    Ok(json!({ "$set": found }))
}

/// Port of `is_legal` (`src/meshpipeline/persistence/repair_job_state.py:89`).
pub fn is_legal(current: Value, target: Value) -> Result<bool, String> {
    let found = sources(&target)?;
    hashable(&current)?;
    Ok(member(&current).is_some_and(|c| found.contains(&c)))
}

/// `S(status) in states`: a value that is no member (`ValueError`) is in none of them.
fn within(status: &Value, states: &[&str]) -> bool {
    member(status).is_some_and(|s| states.contains(&s))
}

/// Port of `is_terminal` (`src/meshpipeline/persistence/repair_job_state.py:93`).
pub fn is_terminal(status: Value) -> Result<bool, String> {
    Ok(within(&status, &TERMINAL))
}

/// Port of `awaits_human` (`src/meshpipeline/persistence/repair_job_state.py:100`).
pub fn awaits_human(status: Value) -> Result<bool, String> {
    Ok(within(&status, &AWAITING_HUMAN))
}

/// Port of `is_blocked` (`src/meshpipeline/persistence/repair_job_state.py:112`).
pub fn is_blocked(status: Value) -> Result<bool, String> {
    Ok(within(&status, &BLOCKED))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_string_is_the_member_of_its_value() {
        assert!(is_legal(json!("received"), json!("inspecting")).unwrap());
        assert!(!is_legal(json!("Received"), json!("inspecting")).unwrap());
        assert!(is_terminal(json!("expired")).unwrap());
        assert!(!is_terminal(json!(1)).unwrap());
        assert!(awaits_human(json!("escalated")).unwrap());
        assert!(is_blocked(json!("service_failed")).unwrap());
    }

    #[test]
    fn unhashable_values_raise_as_python_does() {
        assert_eq!(
            is_legal(json!(["a"]), json!("nope")).unwrap_err(),
            "TypeError: unhashable type: 'list'"
        );
        assert_eq!(
            legal_sources(json!({"a": 1})).unwrap_err(),
            "TypeError: unhashable type: 'dict'"
        );
        assert_eq!(legal_sources(json!(true)).unwrap(), json!({"$set": []}));
    }
}
