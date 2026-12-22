//! `WS /api/v1/ws/{job_id}/stream` (api/v1/ws.stream_logs): one job's events, live. The browser's ticket (or the
//! headers) names the owner; the job must be theirs. The stream subscribes first, then replays the job's event log
//! after the `since` cursor up to its last closing, then forwards what is published, each event projected again for
//! the trace mode in force now (trace-policy-rs); a job already over gets its closing line (terminal-closing-rs,
//! event-wire-rs). A refusal before the socket is accepted is Starlette's: the handshake answered with HTTP 403.

use std::collections::HashMap;
use std::time::{Duration, Instant};

use axum::body::Body;
use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::{FromRequestParts, Request};
use axum::http::StatusCode;
use axum::response::{IntoResponse, Response};
use futures_util::StreamExt;
use serde_json::{Value, json};
use sqlx::Row;

use super::projects::to_python;
use crate::auth;
use crate::python_api::optional_env;
use crate::stored_json;

/// The closing event's type (`events.CLOSING`).
const CLOSING: &str = "closing";
/// `ws._UUID_RE`: a version-4 uuid, any case (its `$` also before a final newline).
fn uuid_like(s: &str) -> bool {
    let s = s.strip_suffix('\n').unwrap_or(s);
    let b = s.as_bytes();
    let hex = |c: u8| c.is_ascii_hexdigit();
    b.len() == 36
        && b.iter().enumerate().all(|(i, &c)| match i {
            8 | 13 | 18 | 23 => c == b'-',
            14 => c == b'4',
            19 => matches!(c.to_ascii_lowercase(), b'8' | b'9' | b'a' | b'b'),
            _ => hex(c),
        })
}

/// Starlette's answer to a socket closed before it was accepted.
fn refused() -> Response {
    let mut res = (StatusCode::FORBIDDEN, Body::empty()).into_response();
    res.extensions_mut().insert(crate::python_api::AnsweredHere);
    res
}

fn redis_client() -> Result<redis::Client, String> {
    redis::Client::open(optional_env("REDIS_URL", "redis://localhost:6379/0"))
        .map_err(|e| e.to_string())
}

fn prefixed(name: &str) -> String {
    format!("{}{name}", optional_env("REDIS_KEY_PREFIX", ""))
}

/// `RedisWsTicketStore.consume`: (owner, job) of a ticket used once, none for an unknown one.
async fn consume(ticket: &str) -> Result<Option<(String, String)>, String> {
    if ticket.is_empty() || ticket.chars().count() > 128 {
        return Ok(None);
    }
    let mut conn = redis_client()?
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())?;
    let raw: Option<String> = redis::cmd("GETDEL")
        .arg(prefixed(&format!("wsticket:{ticket}")))
        .query_async(&mut conn)
        .await
        .map_err(|e| e.to_string())?;
    Ok(raw.and_then(|r| {
        r.split_once('\0')
            .map(|(o, j)| (o.to_owned(), j.to_owned()))
    }))
}

/// The job's status and stored result when it is the owner's (`JobRepository.get_for_owner`, no organisation).
async fn job_of(job: uuid::Uuid, owner: &str) -> Result<Option<(String, Option<Value>)>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.final_result FROM simulation_jobs \
         WHERE simulation_jobs.id = $1 AND simulation_jobs.owner_id = $2",
    )
    .bind(job)
    .bind(owner)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    row.map(|r| {
        let col = |e: sqlx::Error| e.to_string();
        Ok((
            r.try_get("status").map_err(col)?,
            r.try_get("final_result").map_err(col)?,
        ))
    })
    .transpose()
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if route == "GET /api/v1/ws/chat/{session_id}/stream" {
        return chat(params, req).await;
    }
    let job_text = params.get("job_id").cloned().unwrap_or_default();
    // Starlette's QueryParams (the last of a repeated name wins); raw non-ASCII bytes are Python's to read
    let Some(pairs) = crate::validation::query_params(req.uri().query()) else {
        return to_python(req).await;
    };
    let query: HashMap<String, String> = pairs.into_iter().collect();
    let ticket = query.get("ticket").cloned().unwrap_or_default();
    // a credential whose compare raises in Python is Python's; so is a path a regex reads with a final newline
    if ticket.is_empty() && auth::needs_python(req.headers()) || job_text.contains('\n') {
        return to_python(req).await;
    }
    let (mut parts, _body) = req.into_parts();
    let Ok(upgrade) = WebSocketUpgrade::from_request_parts(&mut parts, &()).await else {
        return to_python(Request::from_parts(parts, Body::empty())).await;
    };
    if !uuid_like(&job_text) {
        return refused();
    }
    let owner = if ticket.is_empty() {
        let h = &parts.headers;
        let strip = |name: &str| auth::header(h, name).map(|v| auth::py_strip(&v).to_owned());
        match auth::verify(
            Some(auth::header(h, "x-api-key").unwrap_or_default()),
            strip("x-user-id"),
            strip("x-user-sig"),
        ) {
            Ok(owner) => owner,
            Err(_) => return refused(),
        }
    } else {
        match consume(&ticket).await {
            Ok(Some((owner, job))) if job == job_text => owner,
            // an unknown ticket, one for another job, or the ticket store down (1013): refused before accepting
            _ => return refused(),
        }
    };
    let Ok(job) = uuid::Uuid::parse_str(&job_text) else {
        return refused();
    };
    match job_of(job, &owner).await {
        Ok(Some(_)) => {}
        Ok(None) => return refused(),
        Err(e) => return crate::python_api::server_error("trace_policy", e),
    }
    // `int(query.get("since", "0") or 0)`, 0 when it is no integer (a cursor past i64 delivers nothing)
    let since = match query.get("since").filter(|s| !s.is_empty()) {
        None => 0,
        Some(s) => match turn_rs::port::py_int(&json!(s)) {
            Ok(n) => {
                n.to_string()
                    .parse::<i64>()
                    .unwrap_or(if n.sign() == num_bigint::Sign::Minus {
                        i64::MIN
                    } else {
                        i64::MAX
                    })
            }
            Err(_) => 0,
        },
    };
    upgrade.on_upgrade(move |socket| async move {
        let mut s = Stream {
            socket,
            job,
            job_text,
            owner,
            sent: since,
        };
        if let Err(e) = s.run().await {
            eprintln!("WebSocket error for job {}: {e}", s.job_text);
        }
        // `websocket.close()`: code 1000 (ignored when the socket already closed)
        let frame = CloseFrame {
            code: 1000,
            reason: "".into(),
        };
        let _ = s.socket.send(Message::Close(Some(frame))).await;
    })
}

/// The job's terminal status and stored result, none while it runs (or when it cannot be read).
async fn terminal(job: uuid::Uuid, owner: &str) -> Option<(String, Option<Value>)> {
    let got = job_of(job, owner).await.ok().flatten()?;
    matches!(got.0.as_str(), "succeeded" | "failed" | "cancelled").then_some(got)
}

struct Stream {
    socket: WebSocket,
    job: uuid::Uuid,
    job_text: String,
    owner: String,
    sent: i64,
}

/// The trace mode in force (`settings.modes`): raw only when both switches say so, else safe.
fn trace_mode() -> String {
    let raw = optional_env("PUBLIC_TRACE_MODE", "safe")
        .trim()
        .to_lowercase()
        == "raw";
    let allowed = matches!(
        optional_env("ALLOW_PUBLIC_RAW_TRACE", "false")
            .trim()
            .to_lowercase()
            .as_str(),
        "1" | "true" | "yes" | "on"
    );
    if raw && allowed {
        "raw".into()
    } else {
        "safe".into()
    }
}

/// `int(v or 0)` of an event's `seq`.
fn seq_of(v: Option<&Value>) -> Result<i64, String> {
    match v {
        None | Some(Value::Null) => Ok(0),
        Some(v) if !vocabulary_rs::port::truthy(v) => Ok(0),
        Some(v) => turn_rs::port::py_int(v)
            .and_then(|n| n.to_string().parse::<i64>().map_err(|e| e.to_string())),
    }
}

impl Stream {
    /// `_send`: false once the closing was sent.
    async fn send(&mut self, data: &Value, raw: Option<&str>) -> Result<bool, String> {
        let Some(m) = data.as_object() else {
            return Err("AttributeError: the event is not a dict".into());
        };
        let kind = m.get("type").cloned().unwrap_or(Value::Null);
        if !event_wire_rs::port::is_event_type(kind.clone())? {
            eprintln!("dropping non-event payload for job {}", self.job_text);
            return Ok(true);
        }
        let seq = seq_of(m.get("seq"))?;
        if seq != 0 && seq <= self.sent {
            return Ok(true); // already delivered (replay/live overlap)
        }
        let trace = matches!(
            kind.as_str(),
            Some("reasoning" | "tool_call" | "tool_result" | "screenshot")
        );
        let mode = if trace { trace_mode() } else { "safe".into() };
        let projected = trace_policy_rs::port::project_in(data.clone(), mode)?;
        let Some(projected) = projected.filter(|p| !p.is_null()) else {
            if seq != 0 {
                self.sent = seq; // suppressed, but the cursor still advances
            }
            return Ok(true);
        };
        let projected = stored_json::from_port(projected);
        if seq != 0 {
            self.sent = seq;
        }
        let body = match raw {
            Some(raw) if projected == *data => raw.to_owned(),
            _ => stored_json::dumps(&projected),
        };
        self.socket
            .send(Message::Text(body.into()))
            .await
            .map_err(|e| e.to_string())?;
        Ok(projected.get("type").and_then(Value::as_str) != Some(CLOSING))
    }

    /// The closing line of a job already over, sent as `E.closing(text).wire()`.
    async fn close_terminal(
        &mut self,
        (status, fr): (String, Option<Value>),
    ) -> Result<(), String> {
        let text = terminal_closing_rs::port::terminal_closing_text_of(
            fr.unwrap_or(Value::Null),
            json!(status),
        )?;
        let now = chrono::Utc::now();
        // `datetime.now(UTC).isoformat()`: the fraction only when there are microseconds
        let ts = if now.timestamp_subsec_micros() == 0 {
            now.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
        } else {
            now.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
        };
        let wire = event_wire_rs::port::closing_wire(json!(text), json!(""), json!(ts))?;
        let body = stored_json::dumps(&stored_json::from_port(wire));
        self.socket
            .send(Message::Text(body.into()))
            .await
            .map_err(|e| e.to_string())
    }

    async fn run(&mut self) -> Result<(), String> {
        let (job, owner) = (self.job, self.owner.clone());
        let cap: u64 = optional_env("WS_MAX_SESSION_SECONDS", "3000")
            .trim()
            .parse()
            .unwrap_or(3000);
        let deadline = Instant::now() + Duration::from_secs(cap);
        // SUBSCRIBE FIRST, THEN REPLAY: an event published between the two is delivered live
        let client = redis_client()?;
        let mut pubsub = client.get_async_pubsub().await.map_err(|e| e.to_string())?;
        pubsub
            .subscribe(prefixed(&format!("jobs:{}:events", self.job_text)))
            .await
            .map_err(|e| e.to_string())?;
        let mut conn = client
            .get_multiplexed_async_connection()
            .await
            .map_err(|e| e.to_string())?;
        let backlog: Vec<String> = redis::cmd("LRANGE")
            .arg(prefixed(&format!("jobs:{}:eventlog", self.job_text)))
            .arg(0)
            .arg(-1)
            .query_async(&mut conn)
            .await
            .map_err(|e| e.to_string())?;
        let parsed: Vec<(Value, String)> = backlog
            .into_iter()
            .filter_map(|raw| stored_json::loads_for_ports(raw.as_bytes()).map(|v| (v, raw)))
            .collect();
        // only the LAST closing ends the history (a parked run re-run has two)
        let last_closing = parsed
            .iter()
            .rposition(|(d, _)| d.get("type").and_then(Value::as_str) == Some(CLOSING));
        for (i, (data, raw)) in parsed.iter().enumerate() {
            if !self.send(data, Some(raw)).await? && last_closing.is_none_or(|l| i >= l) {
                return Ok(()); // the run already closed - history is all
            }
        }
        if let Some(term) = terminal(job, &owner).await {
            return self.close_terminal(term).await;
        }
        let mut live = pubsub.into_on_message();
        loop {
            if Instant::now() > deadline {
                let frame = CloseFrame {
                    code: 1012,
                    reason: "resume".into(),
                };
                let _ = self.socket.send(Message::Close(Some(frame))).await;
                return Ok(());
            }
            let next = tokio::select! {
                got = tokio::time::timeout(Duration::from_secs(5), live.next()) => got,
                incoming = self.socket.recv() => match incoming {
                    None | Some(Err(_)) | Some(Ok(Message::Close(_))) => return Ok(()), // the client went away
                    Some(Ok(_)) => continue,
                },
            };
            let Ok(Some(msg)) = next else {
                // silence is normal: a crashed or reaped job still ends the stream
                if let Some(term) = terminal(job, &owner).await {
                    return self.close_terminal(term).await;
                }
                continue;
            };
            let Ok(raw) = msg.get_payload::<String>() else {
                continue;
            };
            let Some(data) = stored_json::loads_for_ports(raw.as_bytes()) else {
                continue;
            };
            if !self.send(&data, Some(&raw)).await? {
                return Ok(());
            }
        }
    }
}

// ------------------------------------------------------------------------------------------------- the chat stream
/// `chat_push.FIELDS`: the fields the page's socket forwards (key, status, doing, unasked, the live fields, the event
/// fields); a push carrying any other field is dropped.
const CHAT_FIELDS: [&str; 14] = [
    "key",
    "status",
    "doing",
    "unasked",
    "text",
    "plan",
    "lines",
    "thought_s",
    "show",
    "card",
    "study",
    "worker",
    "study_id",
    "live_card",
];

/// `WS /api/v1/ws/chat/{session_id}/stream` (api/v1/ws.chat_stream): one conversation's chat pushes, live, for a
/// ticket scoped `chat:<session>`; nothing is replayed (the page's poll catches up).
async fn chat(params: HashMap<String, String>, req: Request) -> Response {
    let sid = params.get("session_id").cloned().unwrap_or_default();
    let Some(pairs) = crate::validation::query_params(req.uri().query()) else {
        return to_python(req).await;
    };
    let ticket = pairs
        .into_iter()
        .rev()
        .find(|(k, _)| k == "ticket")
        .map(|(_, v)| v)
        .unwrap_or_default();
    if sid.contains('\n') {
        return to_python(req).await;
    }
    let (mut parts, _body) = req.into_parts();
    let Ok(upgrade) = WebSocketUpgrade::from_request_parts(&mut parts, &()).await else {
        return to_python(Request::from_parts(parts, Body::empty())).await;
    };
    if !uuid_like(&sid) {
        return refused();
    }
    match consume(&ticket).await {
        Ok(Some((_, scope))) if scope == format!("chat:{sid}") => {}
        // an unknown ticket, another scope, or the ticket store down (1013): refused before accepting
        _ => return refused(),
    }
    upgrade.on_upgrade(move |mut socket| async move {
        if let Err(e) = chat_pushes(&mut socket, &sid).await {
            eprintln!("chat socket ended - session={sid}: {e}");
        }
        let frame = CloseFrame {
            code: 1000,
            reason: "".into(),
        };
        let _ = socket.send(Message::Close(Some(frame))).await;
    })
}

async fn chat_pushes(socket: &mut WebSocket, sid: &str) -> Result<(), String> {
    let cap: u64 = optional_env("WS_MAX_SESSION_SECONDS", "3000")
        .trim()
        .parse()
        .unwrap_or(3000);
    let deadline = Instant::now() + Duration::from_secs(cap);
    let mut pubsub = redis_client()?
        .get_async_pubsub()
        .await
        .map_err(|e| e.to_string())?;
    // `redis.chat_channel`: live only, nothing kept (no key prefix)
    pubsub
        .subscribe(format!("chat:{sid}:live"))
        .await
        .map_err(|e| e.to_string())?;
    let mut live = pubsub.into_on_message();
    while Instant::now() < deadline {
        let next = tokio::select! {
            got = tokio::time::timeout(Duration::from_secs(5), live.next()) => got,
            incoming = socket.recv() => match incoming {
                None | Some(Err(_)) | Some(Ok(Message::Close(_))) => return Ok(()), // the page went away
                Some(Ok(_)) => continue,
            },
        };
        let Ok(Some(msg)) = next else {
            continue;
        };
        let Ok(raw) = msg.get_payload::<String>() else {
            continue;
        };
        let Some(data) = stored_json::loads_for_ports(raw.as_bytes()) else {
            continue;
        };
        if stored_json::dict(&data)
            .is_some_and(|m| m.keys().all(|k| CHAT_FIELDS.contains(&k.as_str())))
        {
            let body = stored_json::dumps(&data);
            socket
                .send(Message::Text(body.into()))
                .await
                .map_err(|e| e.to_string())?;
        }
    }
    let frame = CloseFrame {
        code: 1012,
        reason: "resume".into(),
    };
    let _ = socket.send(Message::Close(Some(frame))).await;
    Ok(())
}
