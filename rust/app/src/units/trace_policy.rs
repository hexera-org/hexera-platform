//! `WS /api/v1/ws/{job_id}/stream` (api/v1/ws.stream_logs): one job's events, live. The browser's ticket (or the
//! headers) names the owner; the job must be theirs. The stream subscribes first, then replays the job's event log
//! after the `since` cursor up to its last closing, then forwards what is published, each event projected again for
//! the trace mode in force now (trace-policy-rs); a job already over gets its closing line (terminal-closing-rs,
//! event-wire-rs).
//!
//! The socket's edges are the chat socket's (units/chat_push_frame.rs, whose helpers are used here): a refusal before
//! accepting is Starlette's 403 as websockets writes it; an absolute-form target is refused; a handshake uvicorn or
//! websockets would answer otherwise is Python's; once accepted, keepalive pings, the 32-message queue, the client's
//! close echoed and its protocol errors (1007/1009/1002) are websockets'. The job read raising before the accept is
//! uvicorn's own 500 (`send_500_response`). Each event is read as `json.loads` reads it in the API's handler: one that
//! raises other than a decode error (an int past the digit limit, nesting past the recursion limit), one that is no
//! dict, a message or backlog that is no UTF-8, or the channel lost, ends the socket with `websocket.close()`: 1000.
//!
//! Not the same, beyond the chat socket's transport list:
//! - hyper writes a `date` header on the 500 that uvicorn's does not;
//! - Python reads the whole job row through its model (with its artifacts and its geometry source), this the columns
//!   whose read can raise there (a date past year 9999 or before year 1, the JSONB columns: the 500, or no terminal
//!   close later); the JSONB columns are read as `json.loads` reads them, at a direct call's recursion limit (the
//!   model's own stack may differ);
//! - a trace event, or a stored result, holding a character in U+10F800..U+10FFFF: the projection and closing ports
//!   carry half a surrogate pair in that range and refuse a real one, so the socket ends (1000) where Python sends;
//! - `str()` of a trace event's id, agent or name nested within a level or two of the recursion limit raises in
//!   Python, not here;
//! - redis-py sends SUBSCRIBE without waiting for its answer: a refused subscription (an ACL) surfaces in Python only
//!   after the backlog and the first terminal check, here before them;
//! - races: Python looks for a terminal job twice at once (its first wait returns on the subscribe confirmation), this
//!   once and then after 5 s; Python may read the backlog before its subscription stands; the client's frames are not
//!   read here while the backlog is replayed (websockets reads them all along).

use std::collections::HashMap;
use std::time::Duration;

use axum::body::Body;
use axum::extract::ws::{Message, WebSocket, WebSocketUpgrade};
use axum::extract::{FromRequestParts, Request};
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use num_bigint::BigInt;
use serde_json::{Value, json};
use sqlx::Row;
use tokio::time::Instant;

use super::chat_push_frame::{
    Client, Heard, MAX_SIZE, close, consume, deep, escaped, linger, on_big_stack, plain_handshake,
    recursion_error, refused, refused_unscanned, session_deadline,
};
use super::projects::to_python;
use crate::auth;
use crate::python_api::optional_env;
use crate::stored_json;

/// The closing event's type (`events.CLOSING`).
const CLOSING: &str = "closing";
/// `ws._UUID_RE`: a version-4 uuid, any case (its `$` also before a final newline).
pub(super) fn uuid_like(s: &str) -> bool {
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

/// `event_stream.redis._get_async_redis()`: `async_client(decode_responses=True)`, pooled (`redis_client`).
fn redis_client() -> Result<crate::redis_client::Client, String> {
    crate::redis_client::open_profile(crate::redis_client::ASYNC).map_err(|e| e.to_string())
}

fn prefixed(name: &str) -> String {
    format!("{}{name}", optional_env("REDIS_KEY_PREFIX", ""))
}

/// SQL true when asyncpg cannot hand the timestamptz `col` to Python: outside `datetime`'s years 1 to 9999 in UTC
/// (`OverflowError: date value out of range`; the infinities are read as `datetime.max` and `datetime.min`).
pub(super) fn date_out(col: &str) -> String {
    format!(
        "({col} IS NOT NULL AND isfinite({col}) AND ({col} < '0001-01-01 00:00:00+00' OR {col} >= '10000-01-01 00:00:00+00'))"
    )
}

/// SQL true when a date of the geometry source `table`'s row names (loaded with the row: `lazy="selectin"`) is one
/// Python's read raises on.
pub(super) fn source_dates_out(table: &str) -> String {
    let dates = ["created_at", "purged_at", "purge_claimed_at"]
        .map(|c| date_out(&format!("geometry_sources.{c}")))
        .join(" OR ");
    format!(
        "EXISTS (SELECT 1 FROM geometry_sources WHERE geometry_sources.id = {table}.geometry_source_id AND ({dates}))"
    )
}

/// SQL true when Python's model read of a `simulation_jobs` row (`JobRepository.get_for_owner`: the row with its
/// artifacts and its geometry source) raises on a date.
pub(super) fn job_dates_out() -> String {
    let own = [
        "created_at",
        "updated_at",
        "started_at",
        "ended_at",
        "pipeline_submitted_at",
        "lease_acquired_at",
        "lease_heartbeat_at",
        "lease_expires_at",
        "pipeline_deadline_at",
    ]
    .map(|c| date_out(&format!("simulation_jobs.{c}")))
    .join(" OR ");
    let artifacts = ["created_at", "updated_at"]
        .map(|c| date_out(&format!("artifacts.{c}")))
        .join(" OR ");
    format!(
        "({own} OR EXISTS (SELECT 1 FROM artifacts WHERE artifacts.job_id = simulation_jobs.id AND ({artifacts})) \
         OR {})",
        source_dates_out("simulation_jobs")
    )
}

/// The job's status and stored result when it is the owner's (`JobRepository.get_for_owner`, no organisation). Err
/// where Python's model read of the row raises: a date it cannot hold, or a JSONB column `json.loads` raises on
/// (`dispatch_payload` here, the stored result by its callers, which read it).
async fn job_of(job: uuid::Uuid, owner: &str) -> Result<Option<(String, Option<String>)>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.final_result::text AS final_result, \
         simulation_jobs.dispatch_payload::text AS dispatch_payload, {} AS dates_out \
         FROM simulation_jobs \
         WHERE simulation_jobs.id = $1 AND simulation_jobs.owner_id = $2",
        job_dates_out()
    ))
    .bind(job)
    .bind(owner)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else {
        return Ok(None);
    };
    let col = |e: sqlx::Error| e.to_string();
    if r.try_get::<bool, _>("dates_out").map_err(col)? {
        return Err("OverflowError: date value out of range".into());
    }
    let payload: Option<String> = r.try_get("dispatch_payload").map_err(col)?;
    let deep = payload.as_deref().is_some_and(deep);
    on_big_stack(deep, move || final_result(payload).map(|_| ())).await??;
    Ok(Some((
        r.try_get("status").map_err(col)?,
        r.try_get("final_result").map_err(col)?,
    )))
}

/// A JSONB column of the job as the model reads it (`json.loads` of the JSONB's text): Err where that raises (an int
/// past the digit limit, nesting past the recursion limit; the model's read raises with it).
fn final_result(text: Option<String>) -> Result<Value, String> {
    let Some(text) = text else {
        return Ok(Value::Null);
    };
    if let Some(v) = stored_json::loads_for_ports(text.as_bytes()) {
        return Ok(v);
    }
    held_payload_rs::port::loads(text.as_bytes())
}

/// uvicorn's answer when the app raises before the socket is accepted (`send_500_response`): plain text, the
/// connection closed, no CORS header (not marked as answered here).
fn raised() -> Response {
    let mut res = (StatusCode::INTERNAL_SERVER_ERROR, "Internal Server Error").into_response();
    let h = res.headers_mut();
    h.insert(
        header::CONTENT_TYPE,
        HeaderValue::from_static("text/plain; charset=utf-8"),
    );
    h.insert(header::CONNECTION, HeaderValue::from_static("close"));
    res
}

pub async fn handle(_route: &str, params: HashMap<String, String>, req: Request) -> Response {
    let job_text = params.get("job_id").cloned().unwrap_or_default();
    // Starlette's QueryParams (the last of a repeated name wins); raw non-ASCII bytes are Python's to read
    let Some(pairs) = crate::validation::query_params(req.uri().query()) else {
        return to_python(req).await;
    };
    let query: HashMap<String, String> = pairs.into_iter().collect();
    let ticket = query.get("ticket").cloned().unwrap_or_default();
    // an absolute-form target is no path Starlette routes (websockets hands it on whole): its 403, nothing read
    if req.uri().scheme().is_some() || req.uri().authority().is_some() {
        return refused();
    }
    // Starlette routes the percent-decoded path (`scope["path"]`), the router here the path as sent: an escaped one
    // may be another route's in Python (`/ws/chat%2F<sid>/stream` is the chat socket's) or none, so it is Python's
    if escaped(&req) {
        return to_python(req).await;
    }
    // a signature Python cannot make (`auth::compare_raises`; a credential beyond ASCII is compared here, as bytes) is
    // Python's; so is a path a regex reads with a final newline, and a handshake uvicorn or websockets answers
    // otherwise. (`ws._authenticate_ws` reads X-API-Key, X-User-Id and
    // X-User-Sig alone, the first of each, as `auth::header` does: an `Authorization` header, a bearer key included,
    // is read by nobody here, and no limiter counts a socket, so a header sent twice is no matter either)
    if ticket.is_empty() && auth::compare_raises(req.headers())
        || job_text.contains('\n')
        || !plain_handshake(&req)
    {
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
    let read = match job_of(job, &owner).await {
        Ok(Some((_, fr))) => {
            let deep = fr.as_deref().is_some_and(deep);
            on_big_stack(deep, move || final_result(fr).map(|_| ()))
                .await
                .and_then(|r| r)
        }
        Ok(None) => return refused(),
        Err(e) => Err(e),
    };
    if let Err(e) = read {
        eprintln!("Exception in ASGI application (the job read): {e}");
        return raised();
    }
    // `int(query.get("since", "0") or 0)`, 0 when it is no integer
    let since = match query.get("since").filter(|s| !s.is_empty()) {
        None => BigInt::ZERO,
        Some(s) => turn_rs::port::py_int(&json!(s)).unwrap_or(BigInt::ZERO),
    };
    upgrade
        .max_message_size(MAX_SIZE)
        .max_frame_size(MAX_SIZE)
        .on_upgrade(move |socket| async move {
            let opened = Instant::now();
            let mut s = Stream {
                socket,
                job,
                job_text,
                owner,
                sent: since,
            };
            if let Err(e) = s.run(opened).await {
                eprintln!("WebSocket error for job {}: {e}", s.job_text);
            }
            // `websocket.close()`: code 1000 (nothing when the socket already closed), then websockets' closing
            let _ = s.socket.send(close(1000, "")).await;
            linger(&mut s.socket).await;
        })
}

/// `_is_terminal`: the job's terminal status, none while it runs or when it cannot be read (the model's read of its
/// stored result raising included).
async fn terminal(job: uuid::Uuid, owner: &str) -> Option<String> {
    let (status, fr) = job_of(job, owner).await.ok().flatten()?;
    let deep = fr.as_deref().is_some_and(deep);
    on_big_stack(deep, move || final_result(fr).map(|_| ()))
        .await
        .ok()?
        .ok()?;
    matches!(status.as_str(), "succeeded" | "failed" | "cancelled").then_some(status)
}

struct Stream {
    socket: WebSocket,
    job: uuid::Uuid,
    job_text: String,
    owner: String,
    sent: BigInt,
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

/// `int(v or 0)` of an event's `seq` (any size, as Python's).
fn seq_of(v: Option<&Value>) -> Result<BigInt, String> {
    match v {
        None | Some(Value::Null) => Ok(BigInt::ZERO),
        Some(v) if !vocabulary_rs::port::truthy(v) => Ok(BigInt::ZERO),
        Some(v) => turn_rs::port::py_int(v),
    }
}

/// `projected == data` as Python compares them (numbers by value, dicts whatever their order). A NaN in the
/// projection is the event's own float object (the projection makes none of its own), and Python's comparison takes an
/// object as equal to itself, so NaN meets NaN here.
fn same(projected: &Value, data: &Value) -> bool {
    fn nan_marked(v: &Value) -> Value {
        match v {
            Value::Object(m) if m.len() == 1 && m.get("$num") == Some(&json!("NaN")) => {
                json!({ "\u{1}nan": true })
            }
            Value::Object(m) => {
                Value::Object(m.iter().map(|(k, x)| (k.clone(), nan_marked(x))).collect())
            }
            Value::Array(a) => a.iter().map(nan_marked).collect(),
            other => other.clone(),
        }
    }
    turn_rs::port::equal(&nan_marked(projected), &nan_marked(data))
}

/// `data.get("type") not in E.EVENT_TYPES`. A text holding U+10F800..U+10FFFF is no event type (event-wire-rs, like
/// every port carrying half a surrogate pair in that range, does not read one).
fn not_event_type(kind: &Value) -> Result<bool, String> {
    if kind
        .as_str()
        .is_some_and(|k| k.chars().any(|c| u32::from(c) >= 0x10_F800))
    {
        return Ok(true);
    }
    Ok(!event_wire_rs::port::is_event_type(kind.clone())?)
}

/// `json.loads(raw)` as the handler reads an event: None for a `JSONDecodeError` (skipped), Err for what else it
/// raises (the socket ends). `loads_for_ports` leaves two documents it does not read to held-payload-rs, which reads
/// them as Python does: one nested past 200 levels and one with a key holding half of a surrogate pair.
fn read_event(raw: &str) -> Result<Option<Value>, String> {
    if refused_unscanned(raw) {
        return Ok(None);
    }
    if let Some(e) = recursion_error(raw) {
        return Err(e);
    }
    if let Some(v) = stored_json::loads_for_ports(raw.as_bytes()) {
        return Ok(Some(v));
    }
    match held_payload_rs::port::loads(raw.as_bytes()) {
        Err(e) if e.starts_with("json.decoder.JSONDecodeError: ") => Ok(None),
        read => read.map(Some),
    }
}

/// `data.get(key)`: Err (Python's AttributeError) when the event is no dict.
fn field(data: &Value, key: &str) -> Result<Option<Value>, String> {
    let Some(items) = turn_rs::port::dicts::items_of(data) else {
        let kind = turn_rs::port::dicts::py_type(data);
        return Err(format!(
            "AttributeError: '{kind}' object has no attribute 'get'"
        ));
    };
    Ok(items
        .into_iter()
        .find(|(k, _)| k.as_str() == Some(key))
        .map(|(_, v)| v))
}

/// What `_send` does with one event: the text it sends (if any), the cursor after it, and false once the closing was
/// sent.
struct Step {
    body: Option<String>,
    sent: BigInt,
    more: bool,
}

/// `_send(data, raw)` up to the socket. An event that is no trace event is `project`'s own (it returns it as it is),
/// so its stored text is sent without the projection.
fn decide(data: &Value, raw: &str, sent: BigInt, job: &str) -> Result<Step, String> {
    let kind = field(data, "type")?.unwrap_or(Value::Null);
    let skip = |sent| Step {
        body: None,
        sent,
        more: true,
    };
    if not_event_type(&kind)? {
        eprintln!("dropping non-event payload for job {job}");
        return Ok(skip(sent));
    }
    let seq = seq_of(field(data, "seq")?.as_ref())?;
    let numbered = seq != BigInt::ZERO;
    if numbered && seq <= sent {
        return Ok(skip(sent)); // already delivered (replay/live overlap)
    }
    let sent = if numbered { seq } else { sent }; // a suppressed event still advances the cursor
    let trace = matches!(
        kind.as_str(),
        Some("reasoning" | "tool_call" | "tool_result" | "screenshot")
    );
    if !trace {
        return Ok(Step {
            body: Some(raw.to_owned()),
            sent,
            more: kind.as_str() != Some(CLOSING),
        });
    }
    let projected = trace_policy_rs::port::project_in(data.clone(), trace_mode())?;
    let Some(projected) = projected.filter(|p| !p.is_null()) else {
        return Ok(skip(sent));
    };
    let projected = stored_json::from_port(projected);
    // the raw string is only reusable when the projection changed nothing
    let body = if same(&projected, data) {
        raw.to_owned()
    } else {
        let mut out = String::new();
        chat_push_frame_rs::port::dumps(&projected, &mut out)?;
        out
    };
    let closing = field(&projected, "type")?.and_then(|t| t.as_str().map(str::to_owned));
    Ok(Step {
        body: Some(body),
        sent,
        more: closing.as_deref() != Some(CLOSING),
    })
}

/// The backlog's replay: every entry read first (one that raises ends the socket before anything is sent), then each
/// sent until the LAST closing (a parked run re-run has two) or the first one that raises.
struct Replay {
    bodies: Vec<String>,
    sent: BigInt,
    raised: Option<String>,
    closed: bool,
}

fn replay(backlog: Vec<String>, mut sent: BigInt, job: &str) -> Replay {
    let mut out = Replay {
        bodies: Vec::new(),
        sent: sent.clone(),
        raised: None,
        closed: false,
    };
    let mut parsed = Vec::new();
    for raw in backlog {
        match read_event(&raw) {
            Ok(Some(v)) => parsed.push((v, raw)),
            Ok(None) => {}
            Err(e) => {
                out.raised = Some(e);
                return out;
            }
        }
    }
    let last_closing = parsed.iter().rposition(|(d, _)| {
        field(d, "type").is_ok_and(|t| t.as_ref().and_then(Value::as_str) == Some(CLOSING))
    });
    for (i, (data, raw)) in parsed.iter().enumerate() {
        match decide(data, raw, sent.clone(), job) {
            Err(e) => {
                out.raised = Some(e);
                break;
            }
            Ok(step) => {
                sent = step.sent;
                out.bodies.extend(step.body);
                if !step.more && last_closing.is_none_or(|l| i >= l) {
                    out.closed = true; // the run already closed - history is all
                    break;
                }
            }
        }
    }
    out.sent = sent;
    out
}

impl Stream {
    async fn text(&mut self, body: String) -> Result<(), String> {
        self.socket
            .send(Message::Text(body.into()))
            .await
            .map_err(|e| e.to_string())
    }

    /// The closing line of a job already over, sent as `E.closing(text).wire()`: `_terminal_closing` reads the job
    /// again and renders from that row, or from the status it was given when that read fails.
    async fn close_terminal(&mut self, status: String) -> Result<(), String> {
        let again = job_of(self.job, &self.owner).await.ok().flatten();
        let text = on_big_stack(
            again
                .as_ref()
                .and_then(|(_, fr)| fr.as_deref())
                .is_some_and(deep),
            move || {
                let (status, fr) = match again.map(|(st, fr)| final_result(fr).map(|fr| (st, fr))) {
                    Some(Ok(read)) => read,
                    _ => (status, Value::Null),
                };
                terminal_closing_rs::port::terminal_closing_text_of(fr, json!(status))
            },
        )
        .await??;
        let now = chrono::Utc::now();
        // `datetime.now(UTC).isoformat()`: the fraction only when there are microseconds
        let ts = if now.timestamp_subsec_micros() == 0 {
            now.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
        } else {
            now.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
        };
        let wire = event_wire_rs::port::closing_wire(json!(text), json!(""), json!(ts))?;
        self.text(stored_json::dumps(&stored_json::from_port(wire)))
            .await
    }

    async fn run(&mut self, opened: Instant) -> Result<(), String> {
        let (job, owner) = (self.job, self.owner.clone());
        let deadline = session_deadline(Instant::now());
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
        // decode_responses=True: an entry that is no UTF-8 raises here
        let backlog: Vec<String> = redis::cmd("LRANGE")
            .arg(prefixed(&format!("jobs:{}:eventlog", self.job_text)))
            .arg(0)
            .arg(-1)
            .query_async(&mut conn)
            .await
            .map_err(|e| e.to_string())?;
        let (sent, name) = (self.sent.clone(), self.job_text.clone());
        let deep_log = backlog.iter().any(|raw| deep(raw));
        let replayed = on_big_stack(deep_log, move || replay(backlog, sent, &name)).await?;
        for body in replayed.bodies {
            self.text(body).await?;
        }
        self.sent = replayed.sent;
        if let Some(e) = replayed.raised {
            return Err(e);
        }
        if replayed.closed {
            return Ok(());
        }
        if let Some(term) = terminal(job, &owner).await {
            return self.close_terminal(term).await;
        }
        let mut live = pubsub.into_on_message();
        let mut client = Client::new(opened);
        let who = format!("job {}", self.job_text);
        loop {
            if deadline.is_some_and(|d| Instant::now() > d) {
                let _ = self.socket.send(close(1012, "resume")).await;
                return Ok(());
            }
            let poll_until = Instant::now() + Duration::from_secs(5);
            let msg = match client
                .wait(&mut self.socket, &mut live, poll_until, &who)
                .await?
            {
                Heard::Over => return Ok(()),
                Heard::Quiet => {
                    // silence is normal: a crashed or reaped job still ends the stream
                    if let Some(term) = terminal(job, &owner).await {
                        return self.close_terminal(term).await;
                    }
                    continue;
                }
                Heard::Push(msg) => msg,
            };
            // decode_responses=True: a message that is no UTF-8 raises in the subscription
            let raw = String::from_utf8(msg.get_payload_bytes().to_vec())
                .map_err(|e| format!("UnicodeDecodeError: {e}"))?;
            let (sent, name) = (self.sent.clone(), self.job_text.clone());
            let step = on_big_stack(deep(&raw), move || {
                read_event(&raw)?
                    .map(|data| decide(&data, &raw, sent, &name))
                    .transpose()
            })
            .await??;
            let Some(step) = step else {
                continue;
            };
            self.sent = step.sent;
            if let Some(body) = step.body {
                self.text(body).await?;
            }
            if !step.more {
                return Ok(());
            }
        }
    }
}
