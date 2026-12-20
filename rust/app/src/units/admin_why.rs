//! `GET /api/v1/admin/ops/jobs/{job_id}/why` (`api/v1/admin_ops.py` `read_job_why`): the run's why
//! record from its terminal capture record (`final_result_built`), with its decisions in words
//! (`decision-record-rs` `sentences`).

use chrono::{DateTime, Timelike, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;

fn object(v: Option<&Value>) -> Option<&Map<String, Value>> {
    match v {
        Some(Value::Object(m)) => Some(m),
        _ => None,
    }
}

/// `datetime.isoformat()` of an aware UTC time.
fn isoformat(t: DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

/// The route after the admin check: `Ok(None)` is the 404 (no why record for this run).
pub async fn read(job: uuid::Uuid) -> Result<Option<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT capture_operations.payload, capture_operations.created_at FROM capture_operations \
         WHERE capture_operations.job_id = $1 AND capture_operations.name = 'final_result_built' \
         ORDER BY capture_operations.seq DESC LIMIT 1",
    )
    .bind(job)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let (payload, created): (Option<Value>, Option<DateTime<Utc>>) = match &row {
        Some(r) => (
            r.try_get("payload").map_err(|e| e.to_string())?,
            r.try_get("created_at").map_err(|e| e.to_string())?,
        ),
        None => (None, None),
    };
    let why = object(payload.as_ref())
        .and_then(|p| object(p.get("agent_model_configs")))
        .and_then(|c| object(c.get("reproducibility")))
        .and_then(|r| object(r.get("why")));
    let Some(why) = why else { return Ok(None) };
    // [d for d in (why.get("decisions") or []) if isinstance(d, dict)]
    let decisions: Vec<Value> = match why.get("decisions").filter(|d| py_compat::truthy(d)) {
        None => Vec::new(),
        Some(d) => py_compat::iterate(d)?
            .into_iter()
            .filter(|x| matches!(x, Value::Object(_)) && py_compat::marker(x).is_none())
            .collect(),
    };
    let rules_version = why
        .get("rules_version")
        .filter(|v| py_compat::truthy(v))
        .map_or_else(String::new, py_compat::to_str);
    let sentences = decision_record_rs::port::sentences(Value::Array(decisions.clone()))?;
    Ok(Some(json!({
        "job_id": job.hyphenated().to_string(),
        "recorded_at": created.map(isoformat),
        "rules_version": rules_version,
        "decisions": decisions,
        "sentences": sentences,
    })))
}
