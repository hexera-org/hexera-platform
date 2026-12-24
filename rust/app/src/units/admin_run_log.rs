//! `GET /api/v1/admin/ops/jobs/{job_id}/run-log` (`api/v1/admin_ops.py` `read_job_run_log`): the
//! job's run-log records after `after`, read from Redis as `adapters/run_log/redis.py` keeps them
//! (one list per job, each record a JSON object led by its `seq`), with `contracts/run_log.summary`.

use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::python_api::optional_env;

/// `admin_ops._RUN_LOG_READ_MAX`.
const RUN_LOG_READ_MAX: i64 = 2_000;

/// `redis_keys.k`.
fn key(name: &str) -> String {
    format!("{}{name}", optional_env("REDIS_KEY_PREFIX", ""))
}

/// `RedisRunLogStore.read`: the records with `seq` > `after`, oldest first, at most `limit`.
async fn store_read(job: &str, after: i64, limit: i64) -> Result<Vec<Value>, String> {
    // `RedisRunLogStore`'s client: `sync_client(socket_timeout=2.0, socket_connect_timeout=2.0)`
    let client = crate::redis_client::open_profile(crate::redis_client::sync_timeouts(2, 2))
        .map_err(|e| e.to_string())?;
    let mut conn = client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())?;
    let log = key(&format!("job:{job}:run_log"));
    let seq = key(&format!("job:{job}:run_log:seq"));
    let (length, last): (Option<i64>, Option<String>) = redis::pipe()
        .cmd("LLEN")
        .arg(&log)
        .cmd("GET")
        .arg(&seq)
        .query_async(&mut conn)
        .await
        .map_err(|e| e.to_string())?;
    let length = length.unwrap_or(0);
    let last: i64 = match last {
        Some(s) => s
            .trim()
            .parse()
            .map_err(|_| format!("invalid literal for int() with base 10: '{s}'"))?,
        None => 0,
    };
    if length == 0 {
        return Ok(Vec::new());
    }
    let first = last - length + 1;
    // read a little early (a trim between the two reads); the seq filter drops what was early
    let mut start = (after - first + 1 - 64).max(0);
    let chunk = limit + 128;
    let mut out = Vec::new();
    while start < length && i64::try_from(out.len()).unwrap_or(i64::MAX) < limit {
        let raw: Vec<String> = redis::cmd("LRANGE")
            .arg(&log)
            .arg(start)
            .arg(start + chunk - 1)
            .query_async(&mut conn)
            .await
            .map_err(|e| e.to_string())?;
        if raw.is_empty() {
            break;
        }
        for item in &raw {
            // a malformed record must not hide the readable ones
            let Some(rec) = crate::stored_json::loads(item.as_bytes())
                .and_then(|v| crate::stored_json::dict(&v).cloned())
            else {
                continue;
            };
            let s = rec.get("seq").and_then(Value::as_i64).unwrap_or(0);
            if s > after {
                out.push(Value::Object(rec));
                if i64::try_from(out.len()).unwrap_or(i64::MAX) >= limit {
                    break;
                }
            }
        }
        start += i64::try_from(raw.len()).unwrap_or(i64::MAX);
    }
    Ok(out)
}

/// `run_log.summary`.
fn summary(records: &[Value]) -> Value {
    let mut by_source = Map::new();
    let mut errors = 0;
    let mut files: Vec<(String, String)> = Vec::new();
    for rec in records {
        let source = rec
            .get("source")
            .map_or_else(|| "None".to_owned(), py_compat::to_str);
        let n = by_source.get(&source).and_then(Value::as_i64).unwrap_or(0);
        by_source.insert(source, json!(n + 1));
        let severity = rec
            .get("severity")
            .map_or_else(|| "None".to_owned(), py_compat::to_str);
        if severity == "ERROR" || severity == "CRITICAL" {
            errors += 1;
        }
        if let Some(Value::String(sha)) = rec.get("file_sha256")
            && !sha.is_empty()
            && !files.iter().any(|(k, _)| k == sha)
        {
            let name = rec
                .get("file_name")
                .filter(|v| py_compat::truthy(v))
                .map_or_else(String::new, py_compat::to_str);
            files.push((sha.clone(), name));
        }
    }
    let files: Vec<Value> = files
        .into_iter()
        .map(|(k, v)| json!({ "sha256": k, "name": v }))
        .collect();
    json!({ "by_source": by_source, "errors": errors, "files": files })
}

/// The route, after the admin check: `Ok(None)` is the 404 for a job that does not exist.
pub async fn read(job: uuid::Uuid, after: i64, limit: i64) -> Result<Option<Value>, String> {
    let bounded = limit.clamp(1, RUN_LOG_READ_MAX);
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query("SELECT simulation_jobs.status::text AS status, simulation_jobs.ended_at IS NULL AS live FROM simulation_jobs WHERE simulation_jobs.id = $1")
        .bind(job)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
    let Some(row) = row else { return Ok(None) };
    let id = job.hyphenated().to_string();
    // `run_log.read` bounds the read itself too (1..=5000); the store's errors become words
    let (records, error) = match store_read(&id, after.max(0), bounded.clamp(1, 5000)).await {
        Ok(r) => (r, String::new()),
        Err(_) => (
            Vec::new(),
            "ConnectionError: the run log could not be read".to_owned(),
        ),
    };
    let last = records
        .iter()
        .map(|r| r.get("seq").and_then(Value::as_i64).unwrap_or(0))
        .max()
        .unwrap_or_else(|| after.max(0));
    let more = i64::try_from(records.len()).unwrap_or(i64::MAX) >= bounded;
    let summary = summary(&records);
    Ok(Some(json!({
        "job_id": id,
        "status": row.try_get::<String, _>("status").map_err(|e| e.to_string())?,
        "live": row.try_get::<bool, _>("live").map_err(|e| e.to_string())?,
        "records": records,
        "last_seq": last,
        "more": more,
        "summary": summary,
        "error": error,
    })))
}
