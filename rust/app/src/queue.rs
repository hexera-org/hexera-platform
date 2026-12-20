//! Enqueue work for the Python workers (ADR-001: the geometry core stays Python, fed through its
//! Celery queues). Writes Celery protocol-2 messages to the Redis transport exactly as
//! `task.apply_async(...)` does from `meshpipeline.adapters.pipeline_execution.celery_app`:
//! the same queue routing (`task_routes`), the same `global_keyprefix` (REDIS_KEY_PREFIX), the
//! same envelope and headers, captured from a real `apply_async` against the same Redis.

use chrono::{Duration, Timelike, Utc};
use serde_json::{Map, Value, json};

use crate::python_api::optional_env;

/// `task_routes`: the queue each task name is sent to.
pub fn queue_for(task: &str) -> Option<&'static str> {
    Some(match task {
        "worker.tasks.run_simulation" => "simulation_jobs",
        "worker.tasks.scout_geometry"
        | "worker.tasks.name_geometry"
        | "worker.tasks.read_part_words"
        | "worker.tasks.measure_walls"
        | "worker.tasks.engineer_preread"
        | "worker.tasks.shell_check_geometry"
        | "worker.tasks.watch_fea_sizing"
        | "worker.tasks.study_build_view" => "geometry_checks",
        "worker.tasks.engineer_talk" => "engineer_talk",
        "worker.tasks.study_worker_turn" => "study_workers",
        "tasks.cleanup.purge_expired_workspaces"
        | "tasks.cleanup.reap_stalled_jobs"
        | "tasks.cleanup.reconcile_orphan_artifacts"
        | "tasks.billing.report_pending_usage" => "cleanup_tasks",
        "tasks.export_conversation_data.export_conversation_sample" => "training_export",
        _ => return None,
    })
}

/// One `apply_async` call.
pub struct Send<'a> {
    pub task: &'a str,
    pub args: Vec<Value>,
    pub kwargs: Map<String, Value>,
    pub task_id: Option<String>,
    pub soft_time_limit: Option<i64>,
    pub time_limit: Option<i64>,
    pub countdown: Option<i64>,
}

/// kombu's `saferepr` at Celery's default `argsrepr_maxsize` (1024).
fn saferepr(v: &Value) -> String {
    let full = py_compat::repr(v);
    if full.chars().count() <= 1024 {
        full
    } else {
        full.chars().take(1021).chain("...".chars()).collect()
    }
}

fn iso(t: chrono::DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

fn base64(bytes: &[u8]) -> String {
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for chunk in bytes.chunks(3) {
        let n = chunk
            .iter()
            .enumerate()
            .fold(0u32, |n, (i, &b)| n | u32::from(b) << (16 - 8 * i));
        for i in 0..4 {
            out.push(if i <= chunk.len() {
                char::from(A[(n >> (18 - 6 * i) & 63) as usize])
            } else {
                '='
            });
        }
    }
    out
}

/// The message `apply_async` writes, as the Redis transport stores it. Returns (queue, task id, JSON).
pub fn message(send: &Send) -> Result<(&'static str, String, String), String> {
    let queue = queue_for(send.task).ok_or_else(|| format!("no route for task {}", send.task))?;
    let id = send
        .task_id
        .clone()
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
    let eta = send
        .countdown
        .map(|s| Value::String(iso(Utc::now() + Duration::seconds(s))));
    let timelimit = json!([send.time_limit, send.soft_time_limit]);
    let host = std::fs::read_to_string("/proc/sys/kernel/hostname").unwrap_or_default();
    let body = json!([send.args, send.kwargs, {"callbacks": null, "errbacks": null, "chain": null, "chord": null}]);
    let envelope = json!({
        "body": base64(body.to_string().as_bytes()),
        "content-encoding": "utf-8",
        "content-type": "application/json",
        "headers": {
            "lang": "py",
            "task": send.task,
            "id": id,
            "shadow": null,
            "eta": eta,
            "expires": null,
            "group": null,
            "group_index": null,
            "retries": 0,
            "timelimit": timelimit,
            "root_id": id,
            "parent_id": null,
            "argsrepr": saferepr(&json!({ "$tuple": send.args })),
            "kwargsrepr": saferepr(&Value::Object(send.kwargs.clone())),
            "origin": format!("gen{}@{}", std::process::id(), host.trim()),
            "ignore_result": false,
            "replaced_task_nesting": 0,
            "stamped_headers": null,
            "stamps": {},
        },
        "properties": {
            "correlation_id": id,
            "reply_to": uuid::Uuid::new_v4().to_string(),
            "delivery_mode": 2,
            "delivery_info": {"exchange": "", "routing_key": queue},
            "priority": 0,
            "body_encoding": "base64",
            "delivery_tag": uuid::Uuid::new_v4().to_string(),
        },
    });
    Ok((queue, id, envelope.to_string()))
}

/// `apply_async`: push the message onto its queue (priority 0 is the queue's own key) and keep the
/// queue's binding, as kombu's Redis transport does. Returns the task id.
pub async fn apply_async(send: Send<'_>) -> Result<String, String> {
    let (queue, id, payload) = message(&send)?;
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    let client = redis::Client::open(optional_env("REDIS_URL", "redis://localhost:6379/0"))
        .map_err(|e| e.to_string())?;
    let mut conn = client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())?;
    let binding = format!("{queue}\x06\x16\x06\x16{queue}");
    let _: () = redis::cmd("SADD")
        .arg(format!("{prefix}_kombu.binding.{queue}"))
        .arg(binding)
        .query_async(&mut conn)
        .await
        .map_err(|e| e.to_string())?;
    let _: () = redis::cmd("LPUSH")
        .arg(format!("{prefix}{queue}"))
        .arg(payload)
        .query_async(&mut conn)
        .await
        .map_err(|e| e.to_string())?;
    Ok(id)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Writes one real message to REDIS_URL for the Python side to consume and decode
    /// (`rust/tools/check_celery_message.py`). Run explicitly: `cargo test -- --ignored enqueue_for_python`.
    #[tokio::test]
    #[ignore = "needs the local Redis; run with the recording stack up"]
    async fn enqueue_for_python() {
        let mut kwargs = Map::new();
        kwargs.insert(
            "session_id".into(),
            json!("0a5e0000-0000-4000-8000-000000000001"),
        );
        kwargs.insert("words".into(), json!(["Bracket", "Wärmetauscher ✓"]));
        kwargs.insert("size".into(), json!({"bytes": 123_456, "ratio": 0.5}));
        let id = apply_async(Send {
            task: "worker.tasks.measure_walls",
            args: vec![],
            kwargs,
            task_id: Some("rust-check-measure-walls".into()),
            soft_time_limit: Some(60),
            time_limit: Some(120),
            countdown: Some(30),
        })
        .await
        .unwrap();
        assert_eq!(id, "rust-check-measure-walls");
    }

    #[test]
    fn message_matches_a_captured_apply_async() {
        let mut kwargs = Map::new();
        kwargs.insert(
            "session_id".into(),
            json!("0a5e0000-0000-4000-8000-000000000001"),
        );
        kwargs.insert("n".into(), json!(3));
        kwargs.insert("ok".into(), json!(true));
        let send = Send {
            task: "worker.tasks.measure_walls",
            args: vec![],
            kwargs,
            task_id: Some("measure-walls-0a5e0000-0000-4000-8000-000000000001".into()),
            soft_time_limit: Some(60),
            time_limit: Some(120),
            countdown: None,
        };
        let (queue, id, payload) = message(&send).unwrap();
        assert_eq!(queue, "geometry_checks");
        let m: Value = serde_json::from_str(&payload).unwrap();
        assert_eq!(m["headers"]["timelimit"], json!([120, 60]));
        assert_eq!(m["headers"]["root_id"], json!(id));
        assert_eq!(m["headers"]["argsrepr"], json!("()"));
        assert_eq!(
            m["headers"]["kwargsrepr"],
            json!("{'session_id': '0a5e0000-0000-4000-8000-000000000001', 'n': 3, 'ok': True}")
        );
        assert_eq!(
            m["properties"]["delivery_info"]["routing_key"],
            json!("geometry_checks")
        );
    }
}
