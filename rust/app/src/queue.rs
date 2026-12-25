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
//!
//! The arguments are values as a stored document is read (`stored_json::loads_for_ports`): an int past 64 bits, NaN
//! and the infinities, a text holding half of a surrogate pair and a dict of the document's own that reads like a
//! marker are written as Celery writes the Python value each stands for (`writes_exactly`); a value holding any other
//! marker is refused before anything is written.

use std::time::Duration as StdDuration;

use chrono::{Duration, Timelike, Utc};
use serde_json::{Map, Value, json};

use crate::python_api::optional_env;
use crate::stored_json;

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

/// The message `apply_async` writes, as the Redis transport stores it. Returns (queue, task id, JSON). (The app sends
/// through `apply_async`; the tests read the message itself.)
#[cfg(test)]
pub fn message(send: &Send) -> Result<(&'static str, String, String), String> {
    message_with(send, &[])
}

/// `message` with `apply_async(headers=...)`: the extra headers after Celery's own, in the order given.
pub fn message_with(
    send: &Send,
    extra: &[(&str, Value)],
) -> Result<(&'static str, String, String), String> {
    let queue = queue_for(send.task).ok_or_else(|| format!("no route for task {}", send.task))?;
    if !send.args.iter().all(writes_exactly) || !send.kwargs.values().all(writes_exactly) {
        return Err(format!(
            "a value queue.rs does not write as Celery does in task {}",
            send.task
        ));
    }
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
    // the kwargs dict as the dict it is, never read as a marker (`{"$int": ...}` as a keyword is a dict of one key)
    let kwargs = match Value::Object(send.kwargs.clone()) {
        k if py_compat::marker(&k).is_some() => json!({ "$object": k }),
        k => k,
    };
    let body = json!([send.args, kwargs, {"callbacks": null, "errbacks": null, "chain": null, "chord": null}]);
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
        "argsrepr": saferepr_args(&send.args, REPR_MAXSIZE)?,
        "kwargsrepr": saferepr(&kwargs, REPR_MAXSIZE)?,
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
        // (a port's `$codepoints` text as the store's `$utf16`: the same units, which `dumps` writes as kombu does)
        "body": base64(stored_json::dumps(&stored_json::from_port(body)).as_bytes()),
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
    // the broker's pooled connection, with celery_app's socket bounds (`redis_client::BROKER`)
    let client = crate::redis_client::open_profile(crate::redis_client::BROKER)
        .map_err(|e| (false, e.to_string()))?;
    let mut conn = client
        .get_multiplexed_async_connection()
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

/// Whether `message_with` writes these values as Celery writes the Python values they stand for, in the body (kombu's
/// `json.dumps`) and in `argsrepr`/`kwargsrepr` (`saferepr`): plain JSON, and of the markers a stored document is read
/// with (`stored_json`) an int past 64 bits (`$int`), NaN and the infinities (`$num`), a text holding half of a surrogate
/// pair (`$utf16`, or a port's `$codepoints`), and a dict of the document's own that reads like a marker (`$object`).
/// Any other marker (a port's `$tuple`, `$set`, `$bytes`, ...) is not: a caller hands such a value to Python before
/// anything is counted, and `message_with` refuses it.
pub fn writes_exactly(v: &Value) -> bool {
    match (py_compat::marker(v), v) {
        (Some(("$int", Value::String(digits))), _) => {
            // (as `str(int)` writes it: no leading zero, no `-0`)
            let digits = digits.strip_prefix('-').unwrap_or(digits);
            !digits.is_empty()
                && digits.bytes().all(|b| b.is_ascii_digit())
                && !digits.starts_with('0')
        }
        (Some(("$num", Value::String(s))), _) => {
            matches!(s.as_str(), "NaN" | "Infinity" | "-Infinity")
        }
        (Some(("$utf16" | "$codepoints", _)), _) => str_points(v).is_some(),
        (Some(("$object", Value::Object(m))), _) => m.values().all(writes_exactly),
        (Some(_), _) => false,
        (None, Value::Array(items)) => items.iter().all(writes_exactly),
        (None, Value::Object(m)) => m.values().all(writes_exactly),
        (None, _) => true,
    }
}

/// A text as Python's `str` holds it: its code points (a half of a surrogate pair is one of them). `saferepr` counts its
/// limit in code points and quotes a text without escaping anything but `'`, so its result may hold such a half.
type Text = Vec<u32>;

fn text(s: &str) -> Text {
    s.chars().map(u32::from).collect()
}

/// The code points of a str value: a plain string, a stored `$utf16` (its units read as `json.loads` reads `\u`
/// escapes: a high half then a low half is one character) or a port's `$codepoints`; None for any other value.
fn str_points(v: &Value) -> Option<Text> {
    let numbers = |items: &[Value]| -> Option<Vec<u32>> {
        items
            .iter()
            .map(|u| u.as_u64().and_then(|u| u32::try_from(u).ok()))
            .collect()
    };
    match (py_compat::marker(v), v) {
        (None, Value::String(s)) => Some(text(s)),
        (Some(("$utf16", Value::Array(units))), _) => {
            let units = numbers(units)?;
            let mut out = Vec::with_capacity(units.len());
            let mut i = 0;
            while let Some(&u) = units.get(i) {
                match units.get(i + 1) {
                    Some(&low)
                        if (0xD800..0xDC00).contains(&u) && (0xDC00..0xE000).contains(&low) =>
                    {
                        out.push(0x1_0000 + ((u - 0xD800) << 10) + (low - 0xDC00));
                        i += 2;
                    }
                    _ if u > 0xFFFF => return None,
                    _ => {
                        out.push(u);
                        i += 1;
                    }
                }
            }
            Some(out)
        }
        (Some(("$codepoints", Value::Array(points))), _) => {
            numbers(points).filter(|p| p.iter().all(|&c| c <= 0x10_FFFF))
        }
        _ => None,
    }
}

/// A header text as the envelope holds it: a string, or (holding half of a surrogate pair) its UTF-16 units as the store's
/// `$utf16`, which `stored_json::dumps` writes as kombu's `json.dumps` writes the `str`: each unit past ASCII escaped.
fn header_text(points: &[u32]) -> Value {
    if let Some(s) = points
        .iter()
        .map(|&c| char::from_u32(c))
        .collect::<Option<String>>()
    {
        return Value::String(s);
    }
    let mut units: Vec<u32> = Vec::with_capacity(points.len());
    for &c in points {
        if c > 0xFFFF {
            let c = c - 0x1_0000;
            units.extend([0xD800 + (c >> 10), 0xDC00 + (c & 0x3FF)]);
        } else {
            units.push(c);
        }
    }
    json!({ "$utf16": units })
}

/// `celery.utils.text.truncate(s, maxlen)`: `s[:maxlen].rsplit(' ', 1)[0] + '...'` once `len(s) >= maxlen` (a limit of 0
/// cuts nothing).
fn truncate(s: &[u32], maxlen: i64) -> Text {
    let n = usize::try_from(maxlen).unwrap_or(0);
    if n == 0 || s.len() < n {
        return s.to_vec();
    }
    let head = &s[..n];
    let mut kept = match head.iter().rposition(|&c| c == u32::from(' ')) {
        Some(at) => head[..at].to_vec(),
        None => head.to_vec(),
    };
    kept.extend(text("..."));
    kept
}

/// `_format_chars` of a str: truncated, quoted, each `'` escaped (nothing else is).
fn quoted(s: &[u32], maxlen: i64) -> Text {
    let mut out = text("'");
    for c in truncate(s, maxlen) {
        if c == u32::from('\'') {
            out.extend(text("\\'"));
        } else {
            out.push(c);
        }
    }
    out.push(u32::from('\''));
    out
}

/// `str(val)` of a `numbers.Number` (a bool, an int of any length, a float: NaN and the infinities as `nan`, `inf`,
/// `-inf`) and `repr(None)`; None for any other value.
fn scalar(v: &Value) -> Option<String> {
    Some(match (py_compat::marker(v), v) {
        (_, Value::Null) => "None".into(),
        (_, Value::Bool(b)) => (if *b { "True" } else { "False" }).into(),
        (_, Value::Number(n)) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => i.to_string(),
            (None, Some(u)) => u.to_string(),
            _ => py_compat::repr_float(n.as_f64().unwrap_or(f64::NAN)),
        },
        (Some(("$int", Value::String(digits))), _) => digits.clone(),
        (Some(("$num", Value::String(s))), _) => match s.as_str() {
            "NaN" => "nan".into(),
            "Infinity" => "inf".into(),
            "-Infinity" => "-inf".into(),
            _ => return None,
        },
        _ => return None,
    })
}

/// One of celery's `reprstream` tokens, the stream held as a stack (next token last).
enum Tok<'a> {
    /// a literal: its text, whether a cut-off repr drops it (`truncate`), and the depth it changes (`direction`)
    Lit(&'static str, bool, i64),
    /// `_key`: a dict's (str) key, written by a `saferepr` of its own: quoted
    Key(&'a str),
    Val(&'a Value),
    /// a tuple (the positional arguments)
    Tuple(&'a [Value]),
    /// `_dirty`: the end of a container's items
    Dirty,
}

/// `celery.utils.saferepr.saferepr(o, maxlen)` (maxlevels 3) of a JSON value as Python holds it (`writes_exactly`):
/// the streaming repr celery writes as a task's `kwargsrepr`, as the envelope holds it (`header_text`).
pub fn saferepr(o: &Value, maxlen: i64) -> Result<Value, String> {
    reprstream(Tok::Val(o), maxlen).map(|t| header_text(&t))
}

/// `saferepr(args, maxlen)` of the positional arguments, a tuple: `()`, `(a,)`, `(a, b)`.
pub fn saferepr_args(args: &[Value], maxlen: i64) -> Result<Value, String> {
    reprstream(Tok::Tuple(args), maxlen).map(|t| header_text(&t))
}

/// `_saferepr` over `reprstream`: each token written and counted off the limit; once the limit is used up, `, ...` and
/// the closing literals still in the stream (the token met then is dropped).
fn reprstream(first: Tok<'_>, maxlen: i64) -> Result<Text, String> {
    const MAXLEVELS: i64 = 3;
    let mut maxlen = maxlen;
    let mut stream: Vec<Tok> = vec![first];
    let mut level = 0;
    let mut out: Text = Vec::new();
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
    fn listed(items: &[Value]) -> Vec<Vec<Tok<'_>>> {
        items.iter().map(|x| vec![Tok::Val(x)]).collect()
    }
    while let Some(tok) = stream.pop() {
        // `reprstream`: a container is opened into its tokens (or `{...}` past the levels); the rest are yielded. A
        // token met once the limit is used up is dropped: what it would write is not made.
        let spent = maxlen <= 0;
        let val: Text = match tok {
            Tok::Dirty => continue,
            Tok::Lit(lit, _, direction) => {
                level += direction;
                text(lit)
            }
            _ if spent
                && !matches!(
                    tok,
                    Tok::Tuple(_) | Tok::Val(Value::Array(_) | Value::Object(_))
                ) =>
            {
                Vec::new()
            }
            Tok::Key(k) => quoted(&text(k), maxlen),
            Tok::Tuple(items) => {
                let end = if items.len() == 1 { ",)" } else { ")" };
                if level >= MAXLEVELS {
                    truncate(&text(&format!("(...{end}")), maxlen.max(0))
                } else {
                    open(&mut stream, "(", end, listed(items));
                    continue;
                }
            }
            Tok::Val(v) => {
                if let Some(points) = str_points(v) {
                    quoted(&points, maxlen)
                } else if let Some(plain) = scalar(v) {
                    truncate(&text(&plain), maxlen)
                } else {
                    let dict = match (py_compat::marker(v), v) {
                        (Some(("$object", Value::Object(inner))), _)
                        | (None, Value::Object(inner)) => Some(inner),
                        _ => None,
                    };
                    let (start, end, items) = match (dict, v) {
                        (Some(m), _) => {
                            let items = m
                                .iter()
                                .map(|(k, x)| {
                                    vec![Tok::Key(k), Tok::Lit(": ", true, 0), Tok::Val(x)]
                                })
                                .collect();
                            ("{", "}", items)
                        }
                        (None, Value::Array(items)) => ("[", "]", listed(items)),
                        _ => {
                            return Err(format!(
                                "a value queue.rs does not write as Celery does: {v}"
                            ));
                        }
                    };
                    if level >= MAXLEVELS {
                        truncate(&text(&format!("{start}...{end}")), maxlen.max(0))
                    } else {
                        open(&mut stream, start, end, items);
                        continue;
                    }
                }
            }
        };
        if spent {
            out.extend(text(", ..."));
            for rest in stream.iter().rev() {
                if let Tok::Lit(lit, false, _) = rest {
                    out.extend(text(lit));
                }
            }
            break;
        }
        maxlen -= i64::try_from(val.len()).unwrap_or(i64::MAX);
        out.extend(val);
    }
    Ok(out)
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
            // (as a stored document is read: an int past 64 bits, NaN, half of a surrogate pair, a dict that reads
            // like a marker reach `message_with` as the app holds them)
            let c: Value = stored_json::loads_for_ports(line.as_bytes()).expect("a send");
            // (a kwargs dict the reading wrapped, as reading like a marker, is the dict it wraps)
            let kwargs = match py_compat::marker(&c["kwargs"]) {
                Some(("$object", inner)) => inner.clone(),
                _ => c["kwargs"].clone(),
            };
            let Value::Object(kwargs) = kwargs else {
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
            let c: Value = stored_json::loads_for_ports(line.as_bytes()).expect("a case");
            let maxlen = c["maxlen"].as_i64().expect("maxlen");
            let got = if c["tuple"] == json!(true) {
                saferepr_args(c["v"].as_array().expect("a tuple"), maxlen)
            } else {
                saferepr(&c["v"], maxlen)
            };
            let got = stored_json::dumps(&got.expect("written"));
            n += 1;
            if got != stored_json::dumps(&c["want"]) {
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
            assert_eq!(saferepr(&v, *maxlen), Ok(json!(want)), "{doc} at {maxlen}");
        }
    }

    /// `saferepr` of what a stored document holds (read as the app reads it, `stored_json::loads_for_ports`), against
    /// `celery.utils.saferepr.saferepr(json.loads(doc), maxlen)` (celery 5.4 in the repo venv) as kombu's `json.dumps`
    /// writes it in the envelope.
    const MARKED: &[(&str, i64, &str)] = &[
        (
            r#"{"n": 12345678901234567890123, "neg": -98765432109876543210, "ok": 9223372036854775808}"#,
            1024,
            r#""{'n': 12345678901234567890123, 'neg': -98765432109876543210, 'ok': 9223372036854775808}""#,
        ),
        (
            r#"{"s": "a\udc80b", "t": "\ud83d", "pair": "\ud83d\ude00", "it's": "x'y\udcff"}"#,
            1024,
            r#""{'s': 'a\udc80b', 't': '\ud83d', 'pair': '\ud83d\ude00', 'it\\'s': 'x\\'y\udcff'}""#,
        ),
        (
            r#"{"m": {"$int": {"k": "v"}}, "u": {"$utf16": [104]}, "o": {"$object": {"a": 1}}, "n": {"$num": "NaN"}}"#,
            1024,
            r#""{'m': {'$int': {'k': 'v'}}, 'u': {'$utf16': [104]}, 'o': {'$object': {'a': 1}}, 'n': {'$num': 'NaN'}}""#,
        ),
        (
            r#"{"x": NaN, "y": Infinity, "z": -Infinity, "l": [NaN, 1e400]}"#,
            1024,
            r#""{'x': nan, 'y': inf, 'z': -inf, 'l': [nan, inf]}""#,
        ),
        (
            r#"{"deep": [[[[1]]]], "d": {"a": {"b": {"c": {"d": 1}}}}, "big": {"x": [1000000000000000000000000000000]}}"#,
            1024,
            r#""{'deep': [[[...]]], 'd': {'a': {'b': {...}}}, 'big': {'x': [1000000000000000000000000000000]}}""#,
        ),
        (
            r#"{"a": [1, 2, {"b": "\udc80\udc80\udc80\udc80\udc80\udc80\udc80\udc80\udc80\udc80"}]}"#,
            20,
            r#""{'a': [1, 2, {'b': '\udc80...', ...]}""#,
        ),
    ];

    #[test]
    fn saferepr_of_stored_values_as_celery_writes_it() {
        for (doc, maxlen, want) in MARKED {
            let v = stored_json::loads_for_ports(doc.as_bytes()).expect("a case");
            let got = saferepr(&v, *maxlen).expect("written");
            assert_eq!(stored_json::dumps(&got), *want, "{doc} at {maxlen}");
        }
        let args = stored_json::loads_for_ports(
            br#"[12345678901234567890123, "\udc80", {"$tuple": [1]}]"#,
        )
        .expect("args");
        let got = saferepr_args(args.as_array().expect("a list"), 1024).expect("written");
        assert_eq!(
            stored_json::dumps(&got),
            r#""(12345678901234567890123, '\udc80', {'$tuple': [1]})""#
        );
    }

    /// Texts and lists cut at the limit, counted in code points as Python counts a `str` (each expectation checked
    /// against celery's own `saferepr(value, 1024)`).
    #[test]
    fn saferepr_cuts_where_celery_cuts() {
        let of = |doc: &str| {
            let v = stored_json::loads_for_ports(doc.as_bytes()).expect("a case");
            stored_json::dumps(&saferepr(&v, 1024).expect("written"))
        };
        let quoted = |s: String| stored_json::dumps(&json!(s));
        assert_eq!(
            of(&format!(r#"{{"long": "{}"}}"#, "word ".repeat(300))),
            quoted(format!(
                "{{'long': '{}...', ...",
                "word ".repeat(203).trim_end()
            ))
        );
        let ints: Vec<String> = (0..400).map(|i| i.to_string()).collect();
        assert_eq!(
            of(&format!(r#"{{"many": [{}]}}"#, ints.join(", "))),
            quoted(format!("{{'many': [{}, , ...]}}", ints[..225].join(", ")))
        );
        assert_eq!(
            of(&format!(
                r#"{{"pad": "{}", "n": 123456789012345678901234567890}}"#,
                "p".repeat(1000)
            )),
            quoted(format!(
                "{{'pad': '{}', 'n': 1234567..., ...",
                "p".repeat(1000)
            ))
        );
        // a half of a surrogate pair is one code point, a character past the BMP one too
        for pad in ["p", r"\ud83d\ude00"] {
            let got = of(&format!(
                r#"{{"pad": "{}", "s": "ab\udc80cd efgh"}}"#,
                pad.repeat(1004)
            ));
            let shown = pad.repeat(1004);
            assert_eq!(
                got,
                format!(r#""{{'pad': '{shown}', 's': 'ab\udc80...', ...""#)
            );
        }
        assert_eq!(
            of(&format!(
                r#"{{"pad": "{}", "s": "a \ud83dxxxxxxxxx"}}"#,
                "p".repeat(1004)
            )),
            quoted(format!("{{'pad': '{}', 's': 'a...', ...", "p".repeat(1004)))
        );
    }

    /// The message of a send holding stored values: the body as kombu's `json.dumps` writes it (`kombu.utils.json.dumps`
    /// in the repo venv), `kwargsrepr` as celery's `saferepr` writes it and kombu escapes it.
    #[test]
    fn message_of_stored_values_as_kombu_writes_it() {
        let kwargs = stored_json::loads_for_ports(
            br#"{"n": 12345678901234567890123, "s": "a\udc80", "m": {"$int": {"k": "v"}}, "x": NaN, "y": -Infinity}"#,
        )
        .expect("kwargs");
        let Value::Object(kwargs) = kwargs else {
            panic!("no dict")
        };
        let send = Send {
            task: "worker.tasks.run_simulation",
            args: vec![],
            kwargs,
            task_id: Some("0a10b000-0000-4000-8000-000000000001".into()),
            soft_time_limit: Some(86400),
            time_limit: Some(90000),
            countdown: None,
        };
        let (_, _, payload) = message(&send).expect("a message");
        assert!(payload.contains(
            r#""kwargsrepr": "{'n': 12345678901234567890123, 's': 'a\udc80', 'm': {'$int': {'k': 'v'}}, 'x': nan, 'y': -inf}""#
        ));
        let at = payload.find("\"body\": \"").expect("a body") + 9;
        let body = &payload[at..at + payload[at..].find('"').expect("its end")];
        use base64::Engine as _;
        let body = base64::engine::general_purpose::STANDARD
            .decode(body)
            .expect("base64");
        assert_eq!(
            String::from_utf8(body).expect("ascii"),
            r#"[[], {"n": 12345678901234567890123, "s": "a\udc80", "m": {"$int": {"k": "v"}}, "x": NaN, "y": -Infinity}, {"callbacks": null, "errbacks": null, "chain": null, "chord": null}]"#
        );
    }

    #[test]
    fn values_it_does_not_write_are_refused() {
        for odd in [
            json!({"$tuple": [1]}),
            json!([{"$set": []}]),
            json!({"a": {"$bytes": [1]}}),
            json!({"$num": "-0"}),
            json!({"$int": "007"}),
            json!({"$int": "-0"}),
        ] {
            assert!(!writes_exactly(&odd), "{odd}");
            let mut kwargs = Map::new();
            kwargs.insert("v".into(), odd.clone());
            let send = Send {
                task: "worker.tasks.run_simulation",
                args: vec![],
                kwargs,
                task_id: None,
                soft_time_limit: None,
                time_limit: None,
                countdown: None,
            };
            assert!(message(&send).is_err(), "{odd}");
        }
        let stored = stored_json::loads_for_ports(
            br#"{"a": {"$tuple": [1]}, "b": 123456789012345678901234567890, "c": "\ud800", "d": NaN}"#,
        )
        .expect("stored");
        assert!(writes_exactly(&stored));
        // a keyword named like a marker: the kwargs stay the dict they are
        let mut kwargs = Map::new();
        kwargs.insert("$int".into(), json!("5"));
        let send = Send {
            task: "worker.tasks.measure_walls",
            args: vec![],
            kwargs,
            task_id: None,
            soft_time_limit: None,
            time_limit: None,
            countdown: None,
        };
        let (_, _, payload) = message(&send).expect("a message");
        assert!(payload.contains(r#""kwargsrepr": "{'$int': '5'}""#));
    }
}
