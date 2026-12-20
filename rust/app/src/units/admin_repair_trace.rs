//! `GET /api/v1/admin/ops/jobs/{job_id}/repair-trace` (`api/v1/admin_ops.py` `read_job_repair_trace`):
//! the repair investigation's per-region outcomes and its parked transcript lines, read from the
//! run's repair report in the object store.

use serde_json::{Map, Value, json};
use sqlx::Row;

/// `admin_ops._TRACE_LINES_MAX`.
const TRACE_LINES_MAX: usize = 5_000;

fn as_dict(v: Option<&Value>) -> Map<String, Value> {
    match v {
        Some(Value::Object(m)) => m.clone(),
        _ => Map::new(),
    }
}

/// `str.splitlines()`: the line boundaries Python's `str` knows.
fn splitlines(text: &str) -> Vec<&str> {
    let mut out = Vec::new();
    let mut start = 0;
    let mut chars = text.char_indices().peekable();
    while let Some((i, c)) = chars.next() {
        let end_of_line = matches!(
            c,
            '\n' | '\r'
                | '\u{b}'
                | '\u{c}'
                | '\u{1c}'
                | '\u{1d}'
                | '\u{1e}'
                | '\u{85}'
                | '\u{2028}'
                | '\u{2029}'
        );
        if end_of_line {
            out.push(&text[start..i]);
            let mut next = i + c.len_utf8();
            if c == '\r'
                && let Some(&(j, '\n')) = chars.peek()
            {
                chars.next();
                next = j + 1;
            }
            start = next;
        }
    }
    if start < text.len() {
        out.push(&text[start..]);
    }
    out
}

/// `_trace_view`: one trace's outcome table, its location, and its parked lines (capped).
async fn trace_view(trace: Option<&Value>) -> Result<Map<String, Value>, String> {
    let trace = as_dict(trace);
    let mut transcript = as_dict(trace.get("transcript"));
    let mut lines = Vec::new();
    if let Some(key) = transcript
        .get("object_key")
        .filter(|k| py_compat::truthy(k))
        .cloned()
    {
        let read = match &key {
            Value::String(k) => crate::storage::read_object(k).await,
            _ => Err(crate::storage::ReadError::Storage(
                "empty object key".into(),
            )),
        };
        match read {
            Ok(raw) => {
                let text = String::from_utf8_lossy(&raw);
                for line in splitlines(&text).into_iter().take(TRACE_LINES_MAX) {
                    if let Ok(v) = serde_json::from_str::<Value>(line) {
                        lines.push(v);
                    }
                }
            }
            Err(e) => {
                transcript.insert("read_error".into(), json!(e.class()));
            }
        }
    }
    let outcomes = match trace.get("outcomes").filter(|o| py_compat::truthy(o)) {
        Some(o) => py_compat::iterate(o)?,
        None => Vec::new(),
    };
    let mut out = Map::new();
    out.insert("outcomes".into(), Value::Array(outcomes));
    out.insert(
        "truncated".into(),
        json!(trace.get("truncated").is_some_and(py_compat::truthy)),
    );
    out.insert("transcript".into(), Value::Object(transcript));
    out.insert("lines".into(), Value::Array(lines));
    Ok(out)
}

/// The route after the admin check: `Ok(None)` is the 404 (no investigation trace for this run).
pub async fn read(job: uuid::Uuid) -> Result<Option<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let key: Option<String> = sqlx::query(
        "SELECT artifacts.storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = 'repair_report' LIMIT 1",
    )
    .bind(job)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?
    .map(|r| r.try_get("storage_key"))
    .transpose()
    .map_err(|e| e.to_string())?;
    let Some(key) = key.filter(|k| !k.is_empty()) else {
        return Ok(None);
    };
    // an unreadable report traced nothing we can show
    let Ok(raw) = crate::storage::read_object(&key).await else {
        return Ok(None);
    };
    let Ok(report) = serde_json::from_slice::<Value>(&raw) else {
        return Ok(None);
    };
    let report = as_dict(Some(&report));
    let attempt = as_dict(report.get("repair_attempt"));
    let mut measurements = as_dict(attempt.get("measurements"));
    if measurements.is_empty() {
        measurements = as_dict(
            as_dict(attempt.get("detail"))
                .get("measurements")
                .map(|v| v as &Value),
        );
    }
    let trace = measurements.get("investigation_trace");
    let handback = as_dict(as_dict(report.get("repair_handback")).get("report"))
        .get("investigation_trace")
        .cloned();
    if !matches!(trace, Some(Value::Object(_))) && !matches!(handback, Some(Value::Object(_))) {
        return Ok(None);
    }
    let mut out = Map::new();
    out.insert("job_id".into(), json!(job.hyphenated().to_string()));
    out.extend(trace_view(trace).await?);
    if matches!(handback, Some(Value::Object(_))) {
        out.insert(
            "handback".into(),
            Value::Object(trace_view(handback.as_ref()).await?),
        );
    }
    Ok(Some(Value::Object(out)))
}
