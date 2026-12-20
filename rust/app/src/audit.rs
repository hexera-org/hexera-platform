//! `application/audit.py` `record`: one JSON line on stdout (Cloud Logging ingests it), written
//! with `json.dumps`' default separators so the line reads as the Python API's does.

use chrono::{Timelike, Utc};

/// `json.dumps(value, ensure_ascii=False)` of a string.
fn py_json_str(s: &str) -> String {
    serde_json::to_string(s).unwrap_or_else(|_| "\"\"".into())
}

/// Write one audit line (`detail` is empty for the routes ported so far).
pub fn record(action: &str, actor: &str, organization_id: &str, target: &str) {
    let now = Utc::now();
    let timestamp = if now.nanosecond() / 1000 == 0 {
        now.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        now.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    };
    let actor = if actor.is_empty() { "anonymous" } else { actor };
    println!(
        "{{\"severity\": \"NOTICE\", \"message\": {}, \"timestamp\": {}, \"logging.googleapis.com/labels\": {{\"component\": \"api\", \"kind\": \"audit\"}}, \"audit\": {{\"action\": {}, \"outcome\": \"success\", \"actor\": {}, \"organization_id\": {}, \"target\": {}, \"detail\": {{}}}}}}",
        py_json_str(&format!("audit {action} success")),
        py_json_str(&timestamp),
        py_json_str(action),
        py_json_str(actor),
        py_json_str(organization_id),
        py_json_str(target),
    );
}
