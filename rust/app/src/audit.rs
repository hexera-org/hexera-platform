//! `application/audit.py` `record`: one JSON line on stdout (Cloud Logging ingests it), written
//! with `json.dumps`' default separators so the line reads as the Python API's does.

use chrono::{Timelike, Utc};

/// `json.dumps(value, ensure_ascii=False)` of a string.
fn py_json_str(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_else(|_| "\"\"".into())
}

/// `json.dumps(value, ensure_ascii=False)`: `", "` and `": "` separators, Python float repr.
fn py_dumps(v: &serde_json::Value) -> String {
    use serde_json::Value;
    match v {
        Value::Null => "null".into(),
        Value::Bool(b) => if *b { "true" } else { "false" }.into(),
        Value::Number(n) if n.is_f64() => py_compat::repr_float(n.as_f64().unwrap_or(f64::NAN)),
        Value::Number(n) => n.to_string(),
        Value::String(s) => py_json_str(s),
        Value::Array(a) => format!(
            "[{}]",
            a.iter().map(py_dumps).collect::<Vec<_>>().join(", ")
        ),
        Value::Object(m) => format!(
            "{{{}}}",
            m.iter()
                .map(|(k, x)| format!("{}: {}", py_json_str(k), py_dumps(x)))
                .collect::<Vec<_>>()
                .join(", ")
        ),
    }
}

/// Write one audit line with no detail.
pub fn record(action: &str, actor: &str, organization_id: &str, target: &str) {
    record_with(
        action,
        actor,
        organization_id,
        target,
        &serde_json::json!({}),
    );
}

/// Write one audit line; `detail` holds only plain values (no key the scrubber would redact).
pub fn record_with(
    action: &str,
    actor: &str,
    organization_id: &str,
    target: &str,
    detail: &serde_json::Value,
) {
    record_outcome(action, "success", actor, organization_id, target, detail);
}

/// Write one audit line with its outcome (`success`, `refused`, ...).
pub fn record_outcome(
    action: &str,
    outcome: &str,
    actor: &str,
    organization_id: &str,
    target: &str,
    detail: &serde_json::Value,
) {
    let now = Utc::now();
    let timestamp = if now.nanosecond() / 1000 == 0 {
        now.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        now.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    };
    let actor = if actor.is_empty() { "anonymous" } else { actor };
    println!(
        "{{\"severity\": \"NOTICE\", \"message\": {}, \"timestamp\": {}, \"logging.googleapis.com/labels\": {{\"component\": \"api\", \"kind\": \"audit\"}}, \"audit\": {{\"action\": {}, \"outcome\": {}, \"actor\": {}, \"organization_id\": {}, \"target\": {}, \"detail\": {}}}}}",
        py_json_str(&format!("audit {action} {outcome}")),
        py_json_str(&timestamp),
        py_json_str(action),
        py_json_str(outcome),
        py_json_str(actor),
        py_json_str(organization_id),
        py_json_str(target),
        py_dumps(detail),
    );
}
