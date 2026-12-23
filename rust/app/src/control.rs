//! Celery's remote control, asked from the front door: `celery_app.control.broadcast(command, arguments=...,
//! reply=True, timeout=..., pattern=..., matcher=...)` as celery 5.4 and kombu 5.4 send it over the Redis transport
//! (`kombu.pidbox.Mailbox._broadcast`, `_publish`, `_collect`; `kombu.transport.redis.Channel`). The same commands reach
//! Redis in the same order, captured with MONITOR from the Python API (rust/tools/check_stop.sh compares them):
//!
//! 1. the reply queue declared (its four priority lists sized in one MULTI) and bound to `reply.celery.pidbox` in
//!    `_kombu.binding.reply.celery.pidbox`;
//! 2. the command PUBLISHed on the fanout channel `/{db}.celery.pidbox` (kombu's `fanout_prefix`), the message as kombu
//!    writes it: `json.dumps` of the envelope, the body base64 of `json.dumps` of the command;
//! 3. the reply queue declared again (the consumer's declare: the sizes alone), then BRPOP over its four lists, one
//!    second at a time, until no message has come for `timeout` seconds (each `drain_events(timeout)` call starts its
//!    own wait, so every message received starts the wait again);
//! 4. the binding taken off and the four lists deleted (`after_reply_message_received`).
//!
//! Every key carries `REDIS_KEY_PREFIX` (kombu's `global_keyprefix`), the fanout channel included. A reply counts when
//! its ticket is this broadcast's and it has not expired; any message the consumer cannot decode is an error, as kombu
//! raises it. The mailbox's Lamport clock is the process's own, forwarded on each publish and adjusted on each message
//! received, as the Python process keeps its own.

use std::sync::Mutex;
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use redis::AsyncCommands;
use redis::aio::MultiplexedConnection;
use serde_json::{Map, Value, json};

use crate::python_api::optional_env;
use crate::stored_json;

/// celery's `control_exchange`.
const NAMESPACE: &str = "celery";
/// kombu's Redis `sep` between a queue's name and its priority, and between a binding's fields.
const SEP: &str = "\x06\x16";
/// kombu's Redis `PRIORITY_STEPS`: the lists one queue is kept in.
const PRIORITY_STEPS: [u8; 4] = [0, 3, 6, 9];
/// The seconds one BRPOP waits (kombu's `Channel._brpop_start(timeout=1)`).
const BRPOP_S: u64 = 1;
/// celery_app's broker socket bounds (BROKER_CONNECT_TIMEOUT_SECONDS, BROKER_SOCKET_TIMEOUT_SECONDS).
const CONNECT_S: u64 = 10;
const SOCKET_S: u64 = 30;

/// The mailbox's `LamportClock`.
static CLOCK: Mutex<i64> = Mutex::new(0);

fn clock() -> std::sync::MutexGuard<'static, i64> {
    CLOCK
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner)
}

/// `LamportClock.forward()`: the one clock of the process's mailbox, shared by every broadcast it sends (the
/// cancel's revoke too, units/job_cancel.rs).
pub(crate) fn forward() -> i64 {
    let mut c = clock();
    *c += 1;
    *c
}

/// `LamportClock.adjust(other)`.
fn adjust(other: i64) {
    let mut c = clock();
    *c = (*c).max(other) + 1;
}

fn now() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `base64.b64encode`.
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

/// `base64.b64decode` of a well-formed text; Err for anything else.
fn unbase64(text: &str) -> Result<Vec<u8>, String> {
    let digit = |c: u8| -> Result<u32, String> {
        Ok(u32::from(match c {
            b'A'..=b'Z' => c - b'A',
            b'a'..=b'z' => c - b'a' + 26,
            b'0'..=b'9' => c - b'0' + 52,
            b'+' => 62,
            b'/' => 63,
            _ => return Err("binascii.Error: Invalid base64-encoded string".into()),
        }))
    };
    let raw = text.as_bytes();
    if !raw.len().is_multiple_of(4) {
        return Err("binascii.Error: Incorrect padding".into());
    }
    let mut out = Vec::with_capacity(raw.len() / 4 * 3);
    for (i, quad) in raw.chunks(4).enumerate() {
        let last = i + 1 == raw.len() / 4;
        let pad = quad.iter().rev().take_while(|&&c| c == b'=').count();
        if pad > 2 || (pad > 0 && !last) {
            return Err("binascii.Error: Invalid base64-encoded string".into());
        }
        let mut n = 0u32;
        for (j, &c) in quad.iter().enumerate() {
            n |= if j >= 4 - pad { 0 } else { digit(c)? } << (18 - 6 * j);
        }
        let bytes = n.to_be_bytes();
        out.extend_from_slice(&bytes[1..4 - pad]);
    }
    Ok(out)
}

/// A reply queue's four lists, prefixed.
fn lists(prefix: &str, queue: &str) -> Vec<String> {
    PRIORITY_STEPS
        .iter()
        .map(|p| match p {
            0 => format!("{prefix}{queue}"),
            p => format!("{prefix}{queue}{SEP}{p}"),
        })
        .collect()
}

/// `Channel._size` of each of the queue's lists, in one MULTI (what `queue_declare` asks).
async fn sizes(conn: &mut MultiplexedConnection, keys: &[String]) -> Result<(), String> {
    let mut pipe = redis::pipe();
    pipe.atomic();
    for k in keys {
        pipe.cmd("LLEN").arg(k);
    }
    pipe.query_async::<Vec<i64>>(conn)
        .await
        .map(|_| ())
        .map_err(|e| e.to_string())
}

/// What one message received does: a reply of this broadcast, or nothing to keep (another ticket, expired).
/// Err where kombu raises: a message the consumer cannot decode.
fn received(raw: &[u8], ticket: &str) -> Result<Option<Value>, String> {
    let envelope = stored_json::loads(raw).ok_or("a message that is no JSON")?;
    let header = |name: &str| envelope.get("headers").and_then(|h| h.get(name)).cloned();
    // kombu's virtual `Message(payload)`: `payload['properties']`, `properties['delivery_tag']`, the body decoded by
    // its `body_encoding` when it is not utf-8 (only base64 is known)
    let properties = envelope
        .get("properties")
        .filter(|p| p.is_object())
        .ok_or("KeyError: 'properties'")?;
    if properties.get("delivery_tag").is_none() {
        return Err("KeyError: 'delivery_tag'".into());
    }
    let body = match envelope.get("body") {
        None | Some(Value::Null) => Vec::new(),
        Some(Value::String(b)) if b.is_empty() => Vec::new(),
        Some(Value::String(b)) => match properties.get("body_encoding").and_then(Value::as_str) {
            Some(e) if !e.is_empty() && !e.eq_ignore_ascii_case("utf-8") => {
                if e != "base64" {
                    return Err(format!("AttributeError: no body codec {e:?}"));
                }
                unbase64(b)?
            }
            _ => b.clone().into_bytes(),
        },
        Some(_) => return Err("a body that is no text".into()),
    };
    // kombu.serialization.loads: the content type must be one accepted (json), the encoding utf-8 when not given
    // kombu.serialization.loads: an empty body is handed on undecoded; any other must be of a type accepted (json),
    // which the json decoder reads whatever the content encoding says
    let content_type = envelope.get("content-type").and_then(Value::as_str);
    let decoded = if body.is_empty() {
        Value::Null
    } else {
        if content_type != Some("application/json") {
            return Err(format!(
                "ContentDisallowed: refusing to deserialize content of type {content_type:?}"
            ));
        }
        let text = String::from_utf8(body).map_err(|e| e.to_string())?;
        stored_json::loads_for_ports(text.as_bytes()).ok_or("a reply that is no JSON")?
    };
    // on_message: the clock first, then the expiry, then the ticket
    match header("clock") {
        None | Some(Value::Null | Value::Bool(false)) => adjust(0),
        Some(Value::Number(n)) if n.as_i64().is_some() => adjust(n.as_i64().unwrap_or(0)),
        Some(other) => return Err(format!("a clock this mailbox does not keep: {other}")),
    }
    if let Some(expires) = header("expires").filter(vocabulary_rs::port::truthy)
        && expires.as_f64().is_some_and(|e| now() > e)
    {
        return Ok(None);
    }
    match header("ticket") {
        None => Ok(Some(decoded)),
        Some(Value::String(t)) if t == ticket => Ok(Some(decoded)),
        Some(_) => Ok(None),
    }
}

/// `Mailbox._collect(ticket, limit=None, timeout=timeout)`: the bodies of this broadcast's replies.
async fn collect(
    conn: &mut MultiplexedConnection,
    keys: &[String],
    ticket: &str,
    timeout: f64,
) -> Result<Vec<Value>, String> {
    let mut replies = Vec::new();
    // each `drain_events(timeout)`: BRPOP until a message comes, or `timeout` has passed without one
    'drains: loop {
        let start = Instant::now();
        loop {
            let got: Option<(Vec<u8>, Vec<u8>)> = redis::cmd("BRPOP")
                .arg(keys)
                .arg(BRPOP_S)
                .query_async(conn)
                .await
                .map_err(|e| e.to_string())?;
            if let Some((_, raw)) = got {
                if let Some(reply) = received(&raw, ticket)? {
                    replies.push(reply);
                }
                continue 'drains;
            }
            if start.elapsed() >= Duration::from_secs_f64(timeout) {
                break 'drains;
            }
        }
    }
    Ok(replies)
}

/// `celery_app.control.broadcast(command, arguments=arguments, reply=True, timeout=timeout, pattern=pattern,
/// matcher=matcher)`: the replies' bodies. Err where Python's raises (the broker unreachable, a reply it cannot
/// decode); the queue is cleaned up whenever it was consumed, as kombu's `finally` does.
pub async fn broadcast(
    command: &str,
    arguments: Map<String, Value>,
    pattern: &str,
    matcher: &str,
    timeout: f64,
) -> Result<Vec<Value>, String> {
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    let client = redis::Client::open(optional_env("REDIS_URL", "redis://localhost:6379/0"))
        .map_err(|e| e.to_string())?;
    let db = client.get_connection_info().redis.db;
    let config = redis::AsyncConnectionConfig::new()
        .set_connection_timeout(Duration::from_secs(CONNECT_S))
        .set_response_timeout(Duration::from_secs(SOCKET_S));
    let mut conn = client
        .get_multiplexed_async_connection_with_config(&config)
        .await
        .map_err(|e| e.to_string())?;
    // the mailbox's oid: a uuid3 under NAMESPACE_OID, as `kombu.common.generate_oid` makes it (here of a fresh seed, so
    // no two broadcasts share a reply queue)
    let seed = uuid::Uuid::new_v4().simple().to_string();
    let oid = uuid::Uuid::new_v3(&uuid::Uuid::NAMESPACE_OID, seed.as_bytes()).to_string();
    let ticket = uuid::Uuid::new_v4().to_string();
    let exchange = format!("{NAMESPACE}.pidbox");
    let reply_exchange = format!("reply.{NAMESPACE}.pidbox");
    let queue = format!("{oid}.{reply_exchange}");
    let keys = lists(&prefix, &queue);
    let binding_key = format!("{prefix}_kombu.binding.{reply_exchange}");
    let binding = format!("{oid}{SEP}{SEP}{queue}");

    // maybe_declare(reply_queue): declared, then bound
    sizes(&mut conn, &keys).await?;
    let _: i64 = conn
        .sadd(&binding_key, &binding)
        .await
        .map_err(|e| e.to_string())?;
    // _publish
    let message = json!({
        "method": command,
        "arguments": arguments,
        "destination": null,
        "pattern": pattern,
        "matcher": matcher,
        "ticket": ticket,
        "reply_to": {"exchange": reply_exchange, "routing_key": oid},
    });
    let envelope = json!({
        "body": base64(stored_json::dumps(&message).as_bytes()),
        "content-encoding": "utf-8",
        "content-type": "application/json",
        "headers": {"clock": forward(), "expires": now() + timeout},
        "properties": {
            "delivery_mode": 2,
            "delivery_info": {"exchange": exchange, "routing_key": ""},
            "priority": 0,
            "body_encoding": "base64",
            "delivery_tag": uuid::Uuid::new_v4().to_string(),
        },
    });
    let _: i64 = conn
        .publish(
            format!("{prefix}/{db}.{exchange}"),
            stored_json::dumps(&envelope),
        )
        .await
        .map_err(|e| e.to_string())?;
    // _collect: the consumer declares the queue (its sizes), drains, and in its `finally` the queue goes
    let got = match sizes(&mut conn, &keys).await {
        Ok(()) => collect(&mut conn, &keys, &ticket, timeout).await,
        Err(e) => Err(e),
    };
    let _: i64 = conn
        .srem(&binding_key, &binding)
        .await
        .map_err(|e| e.to_string())?;
    let mut pipe = redis::pipe();
    pipe.atomic();
    for k in &keys {
        pipe.cmd("DEL").arg(k);
    }
    pipe.query_async::<Vec<i64>>(&mut conn)
        .await
        .map_err(|e| e.to_string())?;
    got
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn base64_goes_both_ways() {
        for text in [
            "",
            "a",
            "ab",
            "abc",
            "abcd",
            "{\"geometry@x\": {\"ended\": []}}",
        ] {
            let coded = base64(text.as_bytes());
            assert_eq!(unbase64(&coded).ok(), Some(text.as_bytes().to_vec()));
        }
        assert_eq!(base64(b"ab"), "YWI=");
        assert!(unbase64("YWI").is_err());
        assert!(unbase64("Y=WI").is_err());
    }

    /// (one test: the clock is the process's own, and a reply received moves it)
    #[test]
    fn a_reply_counts_for_its_own_ticket_only_and_moves_the_clock() {
        let a = forward();
        adjust(a + 10);
        assert_eq!(forward(), a + 12);
        let reply = |ticket: &str| {
            let body = base64(b"{\"geometry@a\": {\"ended\": [\"t1\"]}}");
            format!(
                "{{\"body\": \"{body}\", \"content-encoding\": \"utf-8\", \"content-type\": \"application/json\", \
                 \"headers\": {{\"ticket\": \"{ticket}\", \"clock\": {}}}, \"properties\": {{\"body_encoding\": \
                 \"base64\", \"delivery_tag\": \"d\"}}}}",
                a + 100
            )
        };
        let got = received(reply("t").as_bytes(), "t").ok().flatten();
        assert_eq!(got, Some(json!({"geometry@a": {"ended": ["t1"]}})));
        assert_eq!(forward(), a + 102);
        assert_eq!(received(reply("u").as_bytes(), "t").ok(), Some(None));
        let pickled = reply("t").replace("application/json", "application/x-python-serialize");
        assert!(received(pickled.as_bytes(), "t").is_err());
        let untagged = reply("t").replace(", \"delivery_tag\": \"d\"", "");
        assert!(received(untagged.as_bytes(), "t").is_err());
    }
}
