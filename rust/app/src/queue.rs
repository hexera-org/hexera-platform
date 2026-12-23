//! Enqueue work for the Python workers (ADR-001: the geometry core stays Python, fed through its
//! Celery queues). Writes Celery protocol-2 messages to the Redis transport exactly as
//! `task.apply_async(...)` does from `meshpipeline.adapters.pipeline_execution.celery_app` (celery 5.4,
//! kombu 5.4): the same queue routing (`task_routes`), the same `global_keyprefix` (REDIS_KEY_PREFIX),
//! the same envelope and headers in Celery's order (`amqp.as_task_v2`), `argsrepr`/`kwargsrepr` as
//! `celery.utils.saferepr.saferepr(.., 1024)` writes them, the body and the envelope as kombu's
//! `json.dumps` writes them (its defaults: `", "`/`": "` between, every character past ASCII escaped),
//! and the publish tried again as Celery's `task_publish_retry_policy` tries it, each try bounded by the
//! broker's connect and socket timeouts. The process's own marks differ from Python's: `origin` (pid and
//! host), `reply_to` (Celery's per-thread id) and `delivery_tag`.

use std::time::Duration as StdDuration;

use chrono::{Duration, Timelike, Utc};
use serde_json::{Map, Value, json};

use crate::python_api::optional_env;
use crate::stored_json;

/// celery_app's `BROKER_CONNECT_TIMEOUT_SECONDS` and `BROKER_SOCKET_TIMEOUT_SECONDS`.
const BROKER_CONNECT_S: u64 = 10;
const BROKER_SOCKET_S: u64 = 30;
/// Celery's default `task_publish_retry_policy` (`max_retries` 3, `interval_start` 0, `interval_step` 0.2): the
/// waits before each try again.
const PUBLISH_WAITS_MS: [u64; 3] = [0, 200, 400];
/// Celery's `argsrepr_maxsize` and `kwargsrepr_maxsize`.
const REPR_MAXSIZE: i64 = 1024;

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

/// One `apply_async` call. `args` is the positional tuple (`apply_async(args=(...))`). The time limits are written as
/// given: a caller gives the task's own (`@celery_app.task(time_limit=..., soft_time_limit=...)`) where Python's
/// `apply_async` gives none, since `apply_async` falls back to them (rust/tools/check_queue.sh).
pub struct Send<'a> {
    pub task: &'a str,
    pub args: Vec<Value>,
    pub kwargs: Map<String, Value>,
    pub task_id: Option<String>,
    pub soft_time_limit: Option<i64>,
    pub time_limit: Option<i64>,
    pub countdown: Option<i64>,
}

fn iso(t: chrono::DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

fn base64(bytes: &[u8]) -> String {
    use base64::Engine as _;
    base64::engine::general_purpose::STANDARD.encode(bytes)
}

/// The message `apply_async` writes, as the Redis transport stores it. Returns (queue, task id, JSON).
pub fn message(send: &Send) -> Result<(&'static str, String, String), String> {
    message_with(send, &[])
}

/// `message` with `apply_async(headers=...)`: the extra headers after Celery's own, in the order given.
pub fn message_with(
    send: &Send,
    extra: &[(&str, Value)],
) -> Result<(&'static str, String, String), String> {
    let queue = queue_for(send.task).ok_or_else(|| format!("no route for task {}", send.task))?;
    let id = send
        .task_id
        .clone()
        .unwrap_or_else(|| uuid::Uuid::new_v4().to_string());
    // (`if countdown:`: a countdown of 0 is none)
    let eta = send
        .countdown
        .filter(|s| *s != 0)
        .map(|s| Value::String(iso(Utc::now() + Duration::seconds(s))));
    let timelimit = json!([send.time_limit, send.soft_time_limit]);
    let host = std::fs::read_to_string("/proc/sys/kernel/hostname").unwrap_or_default();
    let body = json!([send.args, send.kwargs, {"callbacks": null, "errbacks": null, "chain": null, "chord": null}]);
    let mut headers = json!({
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
        "argsrepr": saferepr_args(&send.args, REPR_MAXSIZE),
        "kwargsrepr": saferepr(&Value::Object(send.kwargs.clone()), REPR_MAXSIZE),
        "origin": format!("gen{}@{}", std::process::id(), host.trim()),
        "ignore_result": false,
        "replaced_task_nesting": 0,
        "stamped_headers": null,
        "stamps": {},
    });
    for (name, value) in extra {
        headers[*name] = value.clone();
    }
    let envelope = json!({
        "body": base64(stored_json::dumps(&body).as_bytes()),
        "content-encoding": "utf-8",
        "content-type": "application/json",
        "headers": headers,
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
    Ok((queue, id, stored_json::dumps(&envelope)))
}

/// `apply_async`: the message pushed onto its queue (priority 0 is the queue's own key) and the queue's binding kept,
/// as kombu's Redis transport does. Returns the task id.
pub async fn apply_async(send: Send<'_>) -> Result<String, String> {
    apply_async_with(send, &[]).await
}

/// `apply_async(headers=...)`: `message_with`, then the publish, tried again as Celery's retry policy tries it (only
/// after a connection that failed, dropped or timed out: a reply refusing the command fails at once).
pub async fn apply_async_with(send: Send<'_>, extra: &[(&str, Value)]) -> Result<String, String> {
    let (queue, id, payload) = message_with(&send, extra)?;
    let mut got = publish(queue, &payload).await;
    for wait in PUBLISH_WAITS_MS {
        match &got {
            Err((true, e)) => eprintln!("celery: the publish failed ({e}) - retrying"),
            _ => break,
        }
        tokio::time::sleep(StdDuration::from_millis(wait)).await;
        got = publish(queue, &payload).await;
    }
    got.map(|()| id).map_err(|(_, e)| e)
}

/// One publish to the Redis transport: the queue's binding kept, the message pushed onto it. Err with whether kombu
/// tries it again.
async fn publish(queue: &str, payload: &str) -> Result<(), (bool, String)> {
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    let recoverable = |e: &redis::RedisError| {
        e.is_io_error() || e.is_timeout() || e.is_connection_dropped() || e.is_connection_refusal()
    };
    let failed = |e: redis::RedisError| (recoverable(&e), e.to_string());
    let client = redis::Client::open(optional_env("REDIS_URL", "redis://localhost:6379/0"))
        .map_err(|e| (false, e.to_string()))?;
    let config = redis::AsyncConnectionConfig::new()
        .set_connection_timeout(StdDuration::from_secs(BROKER_CONNECT_S))
        .set_response_timeout(StdDuration::from_secs(BROKER_SOCKET_S));
    let mut conn = client
        .get_multiplexed_async_connection_with_config(&config)
        .await
        .map_err(failed)?;
    let _: i64 = redis::cmd("SADD")
        .arg(format!("{prefix}_kombu.binding.{queue}"))
        .arg(format!("{queue}\x06\x16\x06\x16{queue}"))
        .query_async(&mut conn)
        .await
        .map_err(failed)?;
    let _: i64 = redis::cmd("LPUSH")
        .arg(format!("{prefix}{queue}"))
        .arg(payload)
        .query_async(&mut conn)
        .await
        .map_err(failed)?;
    Ok(())
}

// ------------------------------------------------------------------------------------------------------ saferepr

/// One of celery's `reprstream` tokens.
enum Tok<'a> {
    /// a literal: its text, whether a cut-off repr drops it (`truncate`), and the depth it changes (`direction`)
    Lit(&'static str, bool, i32),
    Key(&'a str),
    Val(&'a Value),
    /// a tuple (the positional arguments)
    Tuple(&'a [Value]),
    /// `_dirty`: the end of a container's items
    Dirty,
}

/// `celery.utils.text.truncate`.
fn truncate(s: &str, maxlen: Option<i64>) -> String {
    match maxlen {
        Some(n) if n != 0 && i64::try_from(s.chars().count()).unwrap_or(i64::MAX) >= n => {
            let head: String = s.chars().take(usize::try_from(n).unwrap_or(0)).collect();
            let kept = head.rsplit_once(' ').map_or(head.as_str(), |(a, _)| a);
            format!("{kept}...")
        }
        _ => s.to_owned(),
    }
}

/// `_format_chars`: a str quoted as celery's saferepr quotes it (only `'` escaped).
fn quoted(s: &str, maxlen: Option<i64>) -> String {
    format!("'{}'", truncate(s, maxlen).replace('\'', "\\'"))
}

/// `celery.utils.saferepr.saferepr(o, maxlen)` (maxlevels 3) of a JSON value as Python holds it: the streaming repr
/// celery writes as a task's `kwargsrepr`.
pub fn saferepr(o: &Value, maxlen: i64) -> String {
    reprstream(Tok::Val(o), maxlen)
}

/// `saferepr(args, maxlen)` of the positional arguments, a tuple: `()`, `(a,)`, `(a, b)`.
pub fn saferepr_args(args: &[Value], maxlen: i64) -> String {
    reprstream(Tok::Tuple(args), maxlen)
}

/// `_saferepr` over `reprstream`, the stream held as a stack (next token last).
fn reprstream(first: Tok<'_>, maxlen: i64) -> String {
    const MAXLEVELS: i32 = 3;
    let mut maxlen = Some(maxlen);
    let mut stream: Vec<Tok> = vec![first];
    let mut level = 0;
    let mut out = String::new();
    // a container opened into its tokens: its start, each item with the separators, `_dirty`, its end
    fn open<'a>(
        stream: &mut Vec<Tok<'a>>,
        start: &'static str,
        end: &'static str,
        items: Vec<Vec<Tok<'a>>>,
    ) {
        stream.push(Tok::Lit(end, false, -1));
        stream.push(Tok::Dirty);
        let n = items.len();
        for (i, item) in items.into_iter().enumerate().rev() {
            if i + 1 < n {
                stream.push(Tok::Lit(", ", true, 0));
            }
            stream.extend(item.into_iter().rev());
        }
        stream.push(Tok::Lit(start, false, 1));
    }
    while let Some(tok) = stream.pop() {
        // `reprstream`: a container is opened into its tokens (or `{...}` past the levels); the rest are yielded
        let text = match tok {
            Tok::Dirty => continue,
            Tok::Lit(text, _, direction) => {
                level += direction;
                text.to_owned()
            }
            // (`saferepr(key, maxlen)`: a str key, quoted)
            Tok::Key(k) => quoted(k, maxlen),
            Tok::Tuple(items) => {
                let end = if items.len() == 1 { ",)" } else { ")" };
                if level >= MAXLEVELS {
                    truncate(&format!("(...{end}"), maxlen)
                } else {
                    open(
                        &mut stream,
                        "(",
                        end,
                        items.iter().map(|x| vec![Tok::Val(x)]).collect(),
                    );
                    continue;
                }
            }
            Tok::Val(v) => match v {
                Value::String(s) => quoted(s, maxlen),
                Value::Array(items) => {
                    if level >= MAXLEVELS {
                        truncate("[...]", maxlen)
                    } else {
                        open(
                            &mut stream,
                            "[",
                            "]",
                            items.iter().map(|x| vec![Tok::Val(x)]).collect(),
                        );
                        continue;
                    }
                }
                Value::Object(m) => {
                    if level >= MAXLEVELS {
                        truncate("{...}", maxlen)
                    } else {
                        let items = m
                            .iter()
                            .map(|(k, x)| vec![Tok::Key(k), Tok::Lit(": ", true, 0), Tok::Val(x)])
                            .collect();
                        open(&mut stream, "{", "}", items);
                        continue;
                    }
                }
                // numbers, bools and None: `str(val)` / `repr(val)`, then `truncate`
                other => truncate(&py_compat::repr(other), maxlen),
            },
        };
        // `_saferepr`: past the length, ", ..." and the closing literals still in the stream (the token met here
        // is dropped)
        if maxlen.is_some_and(|n| n <= 0) {
            out.push_str(", ...");
            for rest in stream.iter().rev() {
                if let Tok::Lit(text, false, _) = rest {
                    out.push_str(text);
                }
            }
            break;
        }
        out.push_str(&text);
        if let Some(n) = maxlen.as_mut() {
            *n -= i64::try_from(text.chars().count()).unwrap_or(i64::MAX);
        }
    }
    out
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
        // kombu's `json.dumps`: its separators, past-ASCII escaped, the body likewise
        assert!(payload.starts_with("{\"body\": \""));
        let body = m["body"].as_str().unwrap();
        use base64::Engine as _;
        let body = base64::engine::general_purpose::STANDARD
            .decode(body)
            .unwrap();
        assert_eq!(
            String::from_utf8(body).unwrap(),
            "[[], {\"session_id\": \"0a5e0000-0000-4000-8000-000000000001\", \"n\": 3, \"ok\": true}, \
             {\"callbacks\": null, \"errbacks\": null, \"chain\": null, \"chord\": null}]"
        );
    }

    /// `celery.utils.saferepr.saferepr(value, maxlen)` (celery 5.4 in the repo venv), on random JSON values and limits.
    const CASES: &[(&str, i64, &str)] = &[
        (
            "{\"k0\": [{}, [], {}], \"k1\": [438480], \"k2\": \"back\\\\slash\"}",
            1024,
            "{'k0': [{}, [], {}], 'k1': [438480], 'k2': 'back\\slash'}",
        ),
        (
            "{\"k0\": {}, \"k1\": {\"a0\": [], \"W\\u00e4rmetauscher \\u27131\": [{\"it's0\": {\"\\u00e9 \\u00fc0\": false, \"it's1\": true, \"line\\nbreak2\": 379141, \"\\u00e9 \\u00fc3\": -0.0}, \"W\\u00e4rmetauscher \\u27131\": {\"0\": true, \"\\u00e9 \\u00fc1\": true}, \"a2\": [], \"W\\u00e4rmetauscher \\u27133\": {\"line\\nbreak0\": \"\", \"it's1\": \"\"}}, [{\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": 1e+16, \"\\u00e9 \\u00fc1\": 1e-05, \"\\u00e9 \\u00fc2\": \"back\\\\slash\"}, 576124]], \"back\\\\slash2\": [[{\"two words here0\": null, \"two words here1\": \"\\u00e9 \\u00fc\", \"\\u00e9 \\u00fc2\": -0.0}, [true, null, true, \"line\\nbreak\"]], 0.001]}, \"k2\": {}, \"k3\": [{\"line\\nbreak0\": {\"it's0\": true, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": null, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": {\"W\\u00e4rmetauscher \\u27130\": null}}, \"W\\u00e4rmetauscher \\u27131\": [false, {\"line\\nbreak0\": -0.0}, {\"two words here0\": 775808, \"W\\u00e4rmetauscher \\u27131\": true, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": 2.5, \"it's3\": 1e-05}, null]}, null, [[[null, \"\\u00e9 \\u00fc\"], false, [false, false, 454877]], 307192, [\"back\\\\slash\", [441055, true]]], [true, {}, {\"W\\u00e4rmetauscher \\u27130\": {\"it's0\": 1e-05, \"a1\": \"W\\u00e4rmetauscher \\u2713\", \"it's2\": 635576}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": {\"0\": -0.0, \"W\\u00e4rmetauscher \\u27131\": 880798, \"back\\\\slash2\": null, \"two words here3\": \"two words here\"}}, [[null, 927914]]]], \"k4\": [1e+16], \"k5\": {\"line\\nbreak0\": false, \"1\": {}}}",
            30,
            "{'k0': {}, 'k1': {'a0': [], 'Wä...', ...}}",
        ),
        (
            "{\"k0\": {\"W\\u00e4rmetauscher \\u27130\": [], \"two words here1\": []}, \"k1\": 1e-05, \"k2\": [[{\"W\\u00e4rmetauscher \\u27130\": {\"it's0\": 0.001, \"a1\": 87805}, \"it's1\": 0.001, \"W\\u00e4rmetauscher \\u27132\": {\"\\u00e9 \\u00fc0\": 983691, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": null}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": \"\\u00e9 \\u00fc\"}}, []], false, {\"it's0\": {\"0\": {\"W\\u00e4rmetauscher \\u27130\": 240712, \"\\u00e9 \\u00fc1\": \"line\\nbreak\", \"it's2\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"}, \"it's1\": {\"W\\u00e4rmetauscher \\u27130\": null, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": true, \"a2\": 573643}, \"a2\": [true, 527181]}, \"W\\u00e4rmetauscher \\u27131\": [], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": [{}]}]}",
            30,
            "{'k0': {'Wärmetauscher ✓0': [], ...}}",
        ),
        ("{\"k0\": false}", 200, "{'k0': False}"),
        (
            "{\"k0\": {\"back\\\\slash0\": [null, {\"\\u00e9 \\u00fc0\": [null, \"two words here\", true, null], \"two words here1\": {}, \"2\": [\"it's\", 0.001, true, \"it's\"], \"two words here3\": null}, [{\"a0\": null}, -0.0]], \"1\": {}, \"W\\u00e4rmetauscher \\u27132\": \"it's\", \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": {\"0\": [\"two words here\", 274521, {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": true, \"back\\\\slash1\": null, \"2\": true, \"line\\nbreak3\": 2.5}], \"back\\\\slash1\": null, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": false, \"it's3\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": [665802, 535778], \"line\\nbreak1\": [false, true, true], \"a2\": [2.5, 1e-05, null, false]}}}, \"k1\": true}",
            1024,
            "{'k0': {'back\\slash0': [None, {...}, [...]], '1': {}, 'Wärmetauscher ✓2': 'it\\'s', 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3': {'0': [...], 'back\\slash1': None, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2': False, 'it\\'s3': {...}}}, 'k1': True}",
        ),
        (
            "{\"k0\": null, \"k1\": {\"line\\nbreak0\": \"\", \"it's1\": 772503}, \"k2\": 1e+16}",
            1024,
            "{'k0': None, 'k1': {'line\nbreak0': '', 'it\\'s1': 772503}, 'k2': 1e+16}",
        ),
        (
            "{\"k0\": [], \"k1\": [{}, [{\"a0\": [1e-05, \"a\", 117787]}], null, [{\"line\\nbreak0\": {\"0\": 705991, \"\\u00e9 \\u00fc1\": true}, \"W\\u00e4rmetauscher \\u27131\": {}, \"2\": {\"a0\": null, \"back\\\\slash1\": false, \"W\\u00e4rmetauscher \\u27132\": 721788, \"a3\": 0.001}}]], \"k2\": {\"back\\\\slash0\": [608239, 200129, [[-0.0, false, true, \"a\"], {\"W\\u00e4rmetauscher \\u27130\": 91500, \"it's1\": true}, [\"\", null], false]]}, \"k3\": [[{\"back\\\\slash0\": {\"it's0\": \"\\u00e9 \\u00fc\", \"W\\u00e4rmetauscher \\u27131\": 368698, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": \"a\"}, \"it's1\": false}, {}], [[null, 272915, 1e-05, false], false], {\"two words here0\": null, \"a1\": [{\"W\\u00e4rmetauscher \\u27130\": null, \"it's1\": 932639, \"2\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"}], \"W\\u00e4rmetauscher \\u27132\": {\"line\\nbreak0\": \"it's\", \"\\u00e9 \\u00fc1\": {\"line\\nbreak0\": \"W\\u00e4rmetauscher \\u2713\", \"line\\nbreak1\": null}, \"line\\nbreak2\": {\"0\": 1e-05, \"two words here1\": null}, \"it's3\": {\"W\\u00e4rmetauscher \\u27130\": 532109}}}], \"k4\": {\"it's0\": [[], 2.5, [], {\"W\\u00e4rmetauscher \\u27130\": [], \"two words here1\": [null]}], \"W\\u00e4rmetauscher \\u27131\": [{}, false, \"line\\nbreak\"]}, \"k5\": [{\"\\u00e9 \\u00fc0\": {\"W\\u00e4rmetauscher \\u27130\": 267454, \"\\u00e9 \\u00fc1\": \"\\u00e9 \\u00fc\"}, \"\\u00e9 \\u00fc1\": true, \"2\": {}}, [{\"a0\": true}], {\"line\\nbreak0\": {}, \"two words here1\": [], \"2\": [[\"two words here\", true, 537039, 1e+16]]}]}",
            1024,
            "{'k0': [], 'k1': [{}, [{...}], None, [{...}]], 'k2': {'back\\slash0': [608239, 200129, [...]]}, 'k3': [[{...}, {...}], [[...], False], {'two words here0': None, 'a1': [...], 'Wärmetauscher ✓2': {...}}], 'k4': {'it\\'s0': [[...], 2.5, [...], {...}], 'Wärmetauscher ✓1': [{...}, False, 'line\nbreak']}, 'k5': [{'é ü0': {...}, 'é ü1': True, '2': {...}}, [{...}], {'line\nbreak0': {...}, 'two words here1': [...], '2': [...]}]}",
        ),
    ];

    /// The messages `message_with` writes for each send of a file of `{"task", "args", "kwargs", "task_id",
    /// "rust_time_limit", "rust_soft_time_limit", "headers": [[name, value], ...]}` lines, one JSON text a line, for
    /// rust/tools/check_queue.sh to compare with what Python's own `apply_async` writes. Run with
    /// `QUEUE_SENDS=<file> QUEUE_OUT=<file> cargo test -- --ignored messages_for_check`.
    #[test]
    #[ignore = "reads QUEUE_SENDS and writes QUEUE_OUT"]
    fn messages_for_check() {
        let sends = std::fs::read_to_string(std::env::var("QUEUE_SENDS").expect("QUEUE_SENDS"))
            .expect("the sends");
        let mut out = String::new();
        for line in sends.lines() {
            let c: Value = serde_json::from_str(line).expect("a send");
            let Value::Object(kwargs) = c["kwargs"].clone() else {
                panic!("kwargs: no dict");
            };
            let send = Send {
                task: c["task"].as_str().expect("task"),
                args: c["args"].as_array().cloned().unwrap_or_default(),
                kwargs,
                task_id: c["task_id"].as_str().map(str::to_owned),
                soft_time_limit: c["rust_soft_time_limit"].as_i64(),
                time_limit: c["rust_time_limit"].as_i64(),
                countdown: c["countdown"].as_i64(),
            };
            let extra: Vec<(String, Value)> = c["headers"]
                .as_array()
                .map(|hs| {
                    hs.iter()
                        .map(|h| (h[0].as_str().unwrap_or_default().to_owned(), h[1].clone()))
                        .collect()
                })
                .unwrap_or_default();
            let extra: Vec<(&str, Value)> =
                extra.iter().map(|(k, v)| (k.as_str(), v.clone())).collect();
            let (_, _, payload) = message_with(&send, &extra).expect("a message");
            out.push_str(&payload);
            out.push('\n');
        }
        std::fs::write(std::env::var("QUEUE_OUT").expect("QUEUE_OUT"), out).expect("written");
    }

    /// Every case of a file of `{"v", "tuple", "maxlen", "want"}` lines, `want` being celery's
    /// `saferepr(tuple(v) if tuple else v, maxlen)` (made by a script over random values and limits). Run with
    /// `SAFEREPR_CASES=<file> cargo test -- --ignored saferepr_against_celery`.
    #[test]
    #[ignore = "reads the cases file SAFEREPR_CASES names"]
    fn saferepr_against_celery() {
        let path = std::env::var("SAFEREPR_CASES").expect("SAFEREPR_CASES");
        let mut bad = 0;
        let mut n = 0;
        for line in std::fs::read_to_string(path).expect("the cases").lines() {
            let c: Value = serde_json::from_str(line).expect("a case");
            let maxlen = c["maxlen"].as_i64().expect("maxlen");
            let got = if c["tuple"] == json!(true) {
                saferepr_args(c["v"].as_array().expect("a tuple"), maxlen)
            } else {
                saferepr(&c["v"], maxlen)
            };
            n += 1;
            if got != c["want"].as_str().expect("want") {
                bad += 1;
                if bad < 10 {
                    eprintln!("{line}\n  rust {got}");
                }
            }
        }
        assert_eq!(bad, 0, "{bad} of {n} differ");
        eprintln!("{n} cases, 0 differ");
    }

    #[test]
    fn saferepr_as_celery_writes_it() {
        for (doc, maxlen, want) in CASES {
            let v: Value = serde_json::from_str(doc).expect("a case");
            assert_eq!(saferepr(&v, *maxlen), *want, "{doc} at {maxlen}");
        }
    }
}
