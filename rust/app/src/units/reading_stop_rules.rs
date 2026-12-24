//! `POST /api/v1/geometry/{session_id}/check/stop` (api/v1/geometry.stop_check, application/reading_stop.stop): the user
//! stops the reading of an uploaded part. In Python's order: the mark (`geometry_check/stopped.json`, so a task still in
//! the queue never begins), the geometry workers asked to end the session's tasks at work (Celery's remote control,
//! `stop_reading` to `geometry@*`, answers awaited 2 s: crate::control), the chat turn waiting on the part stopped
//! (`chat_extras.request_stop`, as units/engineer_state.rs asks it), then the stored check closed with the way on and
//! the engineer's reading marker closed. The answer is `{"ok": true, "ended": n}`, n the tasks the workers ended.
//!
//! What is written is decided by reading-stop-rules-rs (`reads_naming`, `stopped_check`, `stopped_marker`,
//! `ended_count`); this file reads, writes and asks.
//!
//! Python's: a body sent in chunks, of no declared length over HTTP/2 or declared past 1 MiB (Python never reads it;
//! it is not read here either), decided before counting; and, decided once the caller's own part is found and before
//! anything is written, a stored document the stop reads (the check, the naming's marker, the reading's marker) that
//! only Python's `json.loads` reads (nested past the reader's depth, a key holding half of a surrogate pair, a BOM or
//! another encoding), with the count given back. Read again after the workers were asked (as Python reads them then),
//! a document that has become one of those meanwhile hands the request to Python too: the mark and the ask are then
//! made a second time, and the tasks ended by
//! the first ask are not counted in its answer (a race with a worker rewriting the document; no check reaches it).

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::{HeaderMap, Method, StatusCode, Uri};
use axum::response::Response;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::card_view;
use super::projects::{to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::storage::{self, ReadError};
use crate::stored_json;
use crate::validation::py_json::{self, Loaded};
use reading_stop_rules_rs::port as rules;
use vocabulary_rs::port::truthy;

const ALREADY_MESHED: &str = "This part is already being meshed. Stop the run instead";
const NOT_STOPPED: &str = "The reading could not be stopped just now. Please press Stop again.";
/// adapters/pipeline_execution/stop_reading: the command, the workers asked, how long their answers are awaited.
const NAME: &str = "stop_reading";
const WORKERS: &str = "geometry@*";
const ANSWER_S: f64 = 2.0;
/// geometry_check.STATUS_FAILED.
const STATUS_FAILED: &str = "failed";
/// `MinioStore.upload_file` without a content type (geometry_check._store_json).
const OCTETS: &str = "application/octet-stream";
/// The most body read here: Python never reads it, and a bigger one goes to Python unread.
const BODY_LIMIT: usize = 1024 * 1024;

/// Why the request is Python's (logged).
type Python = String;

/// Where the stop ends before its answer.
enum Fail {
    /// Python raises: its 503.
    Raised(String),
    /// A document read again that only Python reads: the request is Python's.
    Python(Python),
}

/// The request as it came, to hand to Python whole after it was counted.
struct Asked {
    method: Method,
    uri: Uri,
    headers: HeaderMap,
    bytes: axum::body::Bytes,
}

impl Asked {
    fn request(&self) -> Request {
        let mut req = Request::new(axum::body::Body::from(self.bytes.clone()));
        *req.method_mut() = self.method.clone();
        *req.uri_mut() = self.uri.clone();
        *req.headers_mut() = self.headers.clone();
        req
    }
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // run to the end even when the client goes away (Python's handler runs `reading_stop.stop` in a thread, which a
    // disconnect does not cancel): every write is made, and the broadcast's reply queue is taken down
    let route = route.to_owned();
    match tokio::spawn(async move { served(&route, params, req).await }).await {
        Ok(res) => res,
        Err(e) => python_api::server_error("stop_check", e),
    }
}

async fn served(_route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // the `uuid.UUID` path parameter, read as FastAPI reads it before the handler runs
    let params = match crate::validation::path_uuids(&params, &["session_id"]) {
        Ok(canonical) => canonical,
        Err(_) if auth::left_to_python(req.headers()) => return to_python(req).await,
        Err(items) => return crate::validation::refused_for_owner(req, items).await,
    };
    let Some(sid) = params
        .get("session_id")
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return to_python(req).await;
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let declared = req
        .headers()
        .get(axum::http::header::CONTENT_LENGTH)
        .and_then(|v| v.to_str().ok())
        .and_then(|v| v.trim().parse::<usize>().ok());
    // (HTTP/2 may send a body with no length declared)
    let unbounded = declared.is_none() && req.version() >= axum::http::Version::HTTP_2;
    if unbounded
        || req
            .headers()
            .contains_key(axum::http::header::TRANSFER_ENCODING)
        || declared.is_none_or(|n| n > BODY_LIMIT)
            && req
                .headers()
                .contains_key(axum::http::header::CONTENT_LENGTH)
    {
        return to_python(req).await;
    }
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, BODY_LIMIT).await else {
        return python_api::server_error("stop_check", "the request's body was not read");
    };
    let asked = Asked {
        method: parts.method.clone(),
        uri: parts.uri.clone(),
        headers: parts.headers.clone(),
        bytes: bytes.clone(),
    };
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    let sid_text = sid.hyphenated().to_string();
    let counted = crate::rate_limit::plan(&req);
    // (the count given back on a hand-over, before the writes or after them: a clone of what `enforce` counted)
    let given_back = counted.clone();
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let (p, plan_count) = match auth::resolve_counted(&headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return res,
        (Credential::Proxy, _) => (unreachable_proxy(), auth::PlanCount::default()),
    };
    match job_of(&p, sid).await {
        Ok(None) => return card_view::not_found(),
        Ok(Some(Some(_))) => {
            return python_api::json(StatusCode::CONFLICT, &json!({ "detail": ALREADY_MESHED }));
        }
        Ok(Some(None)) => {}
        Err(e) => return python_api::server_error("stop_check", e),
    }
    // decided before anything is written (the store is read only for the caller's own part, as Python reads it)
    if let Err(why) = readable(&sid_text).await {
        eprintln!("check stop: left to Python - session={sid_text}: {why}");
        auth::give_back(given_back, plan_count).await;
        return to_python(asked.request()).await;
    }
    match stop(&sid_text).await {
        Ok(ended) => python_api::json(StatusCode::OK, &json!({ "ok": true, "ended": ended })),
        Err(Fail::Raised(e)) => {
            eprintln!("reading stop: failed - session_id={sid_text}: {e}");
            python_api::json(
                StatusCode::SERVICE_UNAVAILABLE,
                &json!({ "detail": NOT_STOPPED }),
            )
        }
        Err(Fail::Python(why)) => {
            // Python answers the same request whole: its middleware counts it, so the count made here is given back
            eprintln!("check stop: left to Python - session={sid_text}: {why}");
            auth::give_back(given_back, plan_count).await;
            to_python(asked.request()).await
        }
    }
}

/// `SessionRepository.get_for_owner` (the caller's own session, its tenant's scope): none when it is not theirs, else
/// the run it was dispatched to.
async fn job_of(
    p: &auth::Principal,
    sid: uuid::Uuid,
) -> Result<Option<Option<uuid::Uuid>>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = super::projects::scope("chat_sessions", p);
    let row = sqlx::query(&format!(
        "SELECT chat_sessions.job_id FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    row.map(|r| r.try_get("job_id").map_err(|e| e.to_string()))
        .transpose()
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// A stored object as `json.loads(get_bytes(...))` meets it.
enum Read {
    /// `ObjectNotFound`
    Missing,
    Value(Value),
    /// any other failure: the store's, or bytes `json.loads` refuses
    Raises,
}

/// The bytes of a stored object as `json.loads` reads them; Err for a document `json.loads` reads that this side does
/// not hold as Python does.
fn loaded(raw: &[u8], name: &str) -> Result<Read, Python> {
    match stored_json::loads_for_ports(raw) {
        Some(v) => Ok(Read::Value(v)),
        None => match py_json::loads(raw) {
            Loaded::Invalid { .. } => Ok(Read::Raises),
            _ => Err(format!("{name}: a document only Python reads")),
        },
    }
}

/// `sessions/{sid}/geometry_check/{name}`, read (`geometry_check.read_check`, `naming_requested`).
async fn read_check_file(sid: &str, name: &str) -> Result<Read, Python> {
    match storage::read_object(&format!("sessions/{sid}/geometry_check/{name}")).await {
        Err(ReadError::NotFound) => Ok(Read::Missing),
        Err(ReadError::Storage) => Ok(Read::Raises),
        Ok(raw) => loaded(&raw, name),
    }
}

fn marker_key(sid: &str) -> Result<String, Python> {
    artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), "preread.json".to_owned())
}

/// `engineer_part._marker`: the reading's marker when it is a dict (`Value`), null when there is none or it is no dict;
/// `Raises` where `exists`, `get_bytes` or `json.loads` raises.
async fn read_marker(sid: &str) -> Result<Read, Python> {
    let key = marker_key(sid)?;
    match storage::exists(&key).await {
        Err(_) => return Ok(Read::Raises),
        Ok(false) => return Ok(Read::Value(Value::Null)),
        Ok(true) => {}
    }
    match storage::read_object(&key).await {
        Err(_) => Ok(Read::Raises),
        Ok(raw) => Ok(match loaded(&raw, "preread.json")? {
            Read::Value(v) if stored_json::dict(&v).is_some() || is_wrapped_dict(&v) => {
                Read::Value(v)
            }
            Read::Value(_) => Read::Value(Value::Null),
            other => other,
        }),
    }
}

/// A dict of the document's own that reads like a marker (`{"$object": {...}}`, `loads_for_ports`).
fn is_wrapped_dict(v: &Value) -> bool {
    v.as_object()
        .is_some_and(|m| m.len() == 1 && m.get("$object").is_some_and(Value::is_object))
}

/// `read_check(sid) or {}`.
fn or_empty(v: Value) -> Value {
    if truthy(&v) { v } else { json!({}) }
}

/// Whether every document the stop reads is one this side reads as Python does (decided once the part is found to be
/// the caller's, before anything is written).
async fn readable(sid: &str) -> Result<(), Python> {
    if let Read::Value(v) = read_check_file(sid, "scout.json").await?
        && rules::reads_naming(or_empty(v)).unwrap_or(false)
    {
        read_check_file(sid, "naming.json").await?;
    }
    read_marker(sid).await?;
    Ok(())
}

/// `round(time.time(), 3)`: the time rounded as Python rounds a float (the exact value, half to even).
fn round3(t: f64) -> f64 {
    format!("{t:.3}").parse().unwrap_or(t)
}

/// `reading_stop.stop`: the number of tasks stopped at work.
async fn stop(sid: &str) -> Result<i64, Fail> {
    let raised = Fail::Raised;
    // marked first, so a task not begun yet never begins (`GC._store_json`)
    let mark = stored_json::dumps(&json!({ "at": round3(now()) }));
    storage::put_bytes(
        &format!("sessions/{sid}/geometry_check/stopped.json"),
        mark.into_bytes(),
        OCTETS,
    )
    .await
    .map_err(raised)?;
    // contracts/geometry_check.stop_reading: 0 when the workers could not be asked
    let mut arguments = Map::new();
    arguments.insert("session_id".into(), json!(sid));
    let ended = match crate::control::broadcast(NAME, arguments, WORKERS, "glob", ANSWER_S).await {
        Ok(got) => rules::ended_count(Value::Array(got)).unwrap_or_else(|e| {
            eprintln!("stop reading: the workers were not asked - session={sid}: {e}");
            0
        }),
        Err(e) => {
            eprintln!("stop reading: the workers were not asked - session={sid}: {e}");
            0
        }
    };
    // a turn waiting on the part (it ends by itself when it cannot be stopped)
    if let Err(e) = super::engineer_state::request_stop(sid).await {
        eprintln!("reading stop: the chat turn was not stopped - session={sid}: {e}");
    }
    let stored = match read_check_file(sid, "scout.json")
        .await
        .map_err(Fail::Python)?
    {
        Read::Missing => json!({}),
        Read::Value(v) => or_empty(v),
        Read::Raises => return Err(raised("the stored check could not be read".into())),
    };
    let requested = if rules::reads_naming(stored.clone()).map_err(raised)? {
        match read_check_file(sid, "naming.json")
            .await
            .map_err(Fail::Python)?
        {
            Read::Missing | Read::Value(Value::Null) => None,
            Read::Value(v) => Some(v),
            Read::Raises => return Err(raised("the naming's marker could not be read".into())),
        }
    } else {
        None
    };
    if let Some(fields) = rules::stopped_check(stored, requested).map_err(raised)? {
        // `write_status(sid, STATUS_FAILED, **fields)`
        let mut record = Map::new();
        record.insert("status".into(), json!(STATUS_FAILED));
        record.insert("session_id".into(), json!(sid));
        record.insert("written_at".into(), json!(now()));
        let fields = stored_json::from_port(fields);
        let fields = match fields {
            Value::Object(m) if is_wrapped_dict(&Value::Object(m.clone())) => {
                match m.get("$object") {
                    Some(Value::Object(inner)) => inner.clone(),
                    _ => Map::new(),
                }
            }
            Value::Object(m) => m,
            other => return Err(raised(format!("fields that are no dict: {other}"))),
        };
        record.extend(fields);
        storage::put_bytes(
            &format!("sessions/{sid}/geometry_check/scout.json"),
            stored_json::dumps(&Value::Object(record)).into_bytes(),
            OCTETS,
        )
        .await
        .map_err(raised)?;
    }
    let m = match read_marker(sid).await.map_err(Fail::Python)? {
        Read::Missing | Read::Value(Value::Null) => json!({}),
        Read::Value(v) => v,
        Read::Raises => return Err(raised("the reading's marker could not be read".into())),
    };
    if let Some(marker) = rules::stopped_marker(m).map_err(raised)? {
        storage::put_bytes(
            &marker_key(sid).map_err(raised)?,
            stored_json::dumps(&stored_json::from_port(marker)).into_bytes(),
            "application/json",
        )
        .await
        .map_err(raised)?;
    }
    eprintln!("reading stop: {ended} task(s) stopped - session={sid}");
    Ok(ended)
}
