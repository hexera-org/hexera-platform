//! `POST /api/v1/simulation/{job_id}/dispute` (`api/v1/simulation.py` `dispute_job` -> `send_change` ->
//! `_to_opus` -> `_finished_parent`), the outcomes that change nothing: a request with no mark and no words, or too
//! many marks (422); no such run for this tenant (404); a run cancelled (409) or not finished (409); and a finished
//! run whose conversation is no longer kept on a run that is Opus's (`_run_is_opus`, run-owner-rs): its plain 202,
//! nothing sent and nothing written. Everything else goes to Python, decided before anything is counted: a body
//! pydantic would refuse or convert, a run whose conversation is still kept (the send-back to Opus, or the kept
//! route's card and reply), a run of a kept route (its change or second look), and every read this glue does not
//! reproduce exactly.

use axum::body::Bytes;
use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use futures_util::StreamExt;
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};
use crate::python_api;
use crate::units::projects::{scope, to_python};

/// `contracts/failure_cause.GO_AGAIN`.
const GO_AGAIN: &str = "To go again, say so in this chat, with anything to change first; the new run starts when you \
                        press Proceed on its card.";
/// `api/v1/simulation.CHAT_GONE`.
const CHAT_GONE: &str = "This run's conversation is no longer kept, so the change can't be started from here. \
                         A new run of this part starts from a new upload.";
/// `api/v1/simulation.KIND_OPUS`.
const KIND_OPUS: &str = "engineer";
/// `DisputeFlag.ask`'s `Literal`.
const ASKS: [&str; 6] = ["finer", "coarser", "size", "quality", "layers", "look"];

/// What of a `DisputeIn` the outcomes here read, from a body pydantic accepts as it is.
struct Dispute {
    flags: usize,
    comment: String,
}

fn number(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64(),
        _ => None,
    }
}

/// `str` with `min_length`/`max_length` in code points; `None` for absent (the default).
fn text_ok(v: Option<&Value>, min: usize, max: Option<usize>) -> bool {
    match v {
        None => true,
        Some(Value::String(s)) => {
            let n = s.chars().count();
            n >= min && max.is_none_or(|m| n <= m)
        }
        Some(_) => false,
    }
}

/// `X | None = None` whose `X` passes `ok`.
fn optional(v: Option<&Value>, ok: impl Fn(&Value) -> bool) -> bool {
    match v {
        None | Some(Value::Null) => true,
        Some(x) => ok(x),
    }
}

/// `DisputePickedFace`, exactly as sent (extra keys are ignored, as pydantic ignores them).
fn face_ok(v: &Value) -> bool {
    let Value::Object(m) = v else { return false };
    m.get("id").is_some()
        && text_ok(m.get("id"), 1, Some(128))
        && text_ok(m.get("label"), 0, Some(200))
}

/// `DisputeFlag`, with no value pydantic would convert: numbers as JSON numbers, strings as strings.
fn flag_ok(v: &Value) -> bool {
    let Value::Object(m) = v else { return false };
    ["x", "y", "z"]
        .iter()
        .all(|k| m.get(*k).and_then(number).is_some())
        && optional(m.get("span"), |x| number(x).is_some())
        && text_ok(m.get("patch"), 0, None)
        && text_ok(m.get("note"), 0, None)
        && optional(
            m.get("normal"),
            |x| matches!(x, Value::Array(a) if a.len() == 3 && a.iter().all(|i| number(i).is_some())),
        )
        && optional(
            m.get("faces"),
            |x| matches!(x, Value::Array(a) if a.len() <= 20 && a.iter().all(face_ok)),
        )
        && optional(
            m.get("ask"),
            |x| matches!(x, Value::String(s) if ASKS.contains(&s.as_str())),
        )
        && optional(m.get("size_mm"), |x| {
            number(x).is_some_and(|f| f > 0.0 && f <= 1e6)
        })
}

/// `DisputeIn` as FastAPI reads it, when pydantic would accept the body as it is (no conversion), and its
/// `_accept_carries_no_rebuild_flags` holds; `None` for anything else, which is Python's to judge.
fn dispute_of(headers: &axum::http::HeaderMap, body: &[u8]) -> Option<Dispute> {
    let json_body = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    if !json_body || body.is_empty() {
        return None;
    }
    let Ok(Value::Object(m)) = serde_json::from_slice::<Value>(body) else {
        return None;
    };
    let flags = match m.get("flags") {
        None => 0,
        Some(Value::Array(a)) if a.iter().all(flag_ok) => a.len(),
        Some(_) => return None,
    };
    if !text_ok(m.get("comment"), 0, None) || !text_ok(m.get("mode"), 0, None) {
        return None;
    }
    if m.get("mode").and_then(Value::as_str) == Some("accept") && flags > 0 {
        return None;
    }
    let comment = m
        .get("comment")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    Some(Dispute { flags, comment })
}

/// `bool(v)` of a value read from jsonb.
fn truthy(v: &Value) -> bool {
    match v {
        Value::Null => false,
        Value::Bool(b) => *b,
        Value::Number(n) => n.as_f64().is_some_and(|f| f != 0.0),
        Value::String(s) => !s.is_empty(),
        Value::Array(a) => !a.is_empty(),
        Value::Object(o) => !o.is_empty(),
    }
}

/// What the run's outcome here is, as read before anything is counted.
enum Peek {
    /// `svc.get_job` found nothing for this tenant.
    NoJob,
    /// `_finished_parent`'s refusal: the run's status.
    Unfinished(String),
    /// A finished run with no conversation kept, whose run is Opus's: `_to_opus`' CHAT_GONE.
    ChatGone,
    /// Python answers (a kept conversation, a kept route's run, a read not reproduced here).
    Python,
}

/// `_to_opus` up to its first write: `_finished_parent(needs_the_mesh=False, failed_ok=True)`, the session by the run
/// (`get_by_job_id`) or by the payload's `session_id` (`get_for_owner`), and `_run_is_opus` when neither is kept.
async fn peek(p: &Principal, job_id: uuid::Uuid) -> Result<Peek, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("simulation_jobs", p);
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.dispatch_payload FROM simulation_jobs \
         WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(&arg)
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(row) = row else {
        return Ok(Peek::NoJob);
    };
    let status: String = row.try_get("status").map_err(|e| e.to_string())?;
    if !matches!(status.as_str(), "succeeded" | "failed") {
        return Ok(Peek::Unfinished(status));
    }
    let raw: Option<Value> = row.try_get("dispatch_payload").map_err(|e| e.to_string())?;
    // `parent.dispatch_payload if isinstance(parent.dispatch_payload, dict) else {}`
    let payload = match raw {
        Some(Value::Object(m)) => m,
        _ => Map::new(),
    };
    // `get_by_job_id`: scalar_one_or_none, so a second row is Python's (MultipleResultsFound)
    let by_job = sqlx::query(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.job_id = $1 LIMIT 2",
    )
    .bind(job_id)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    if !by_job.is_empty() {
        return Ok(Peek::Python);
    }
    if let Some(sid) = payload.get("session_id").filter(|v| truthy(v)) {
        // `uuid.UUID(str(...))`: only the hyphenated spelling both read alike is judged here
        let Some(sid) = sid
            .as_str()
            .filter(|s| s.len() == 36)
            .and_then(|s| uuid::Uuid::parse_str(s).ok())
        else {
            return Ok(Peek::Python);
        };
        let (where_, arg) = scope("chat_sessions", p);
        let kept = sqlx::query(&format!(
            "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $2::uuid AND {where_}"
        ))
        .bind(&arg)
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
        if kept.is_some() {
            return Ok(Peek::Python);
        }
    }
    // `_run_is_opus`: an empty payload is Opus's, else `opus_run.owns`. The port reads a one-key `{"$...": ...}`
    // object as the recording's stand-in for a Python value, where the stored payload holds a plain dict: such a
    // payload is Python's. `owns` cannot raise on a dict, so an error is the port's, and Python's to judge too.
    if payload.is_empty() {
        return Ok(Peek::ChatGone);
    }
    let payload = Value::Object(payload);
    if marked(&payload) {
        return Ok(Peek::Python);
    }
    Ok(match run_owner_rs::port::owns(Some(payload)) {
        Ok(true) => Peek::ChatGone,
        Ok(false) | Err(_) => Peek::Python,
    })
}

/// Whether a value holds an object of one key starting with `$` anywhere (the recording's markers).
fn marked(v: &Value) -> bool {
    match v {
        Value::Object(m) => {
            (m.len() == 1 && m.keys().all(|k| k.starts_with('$'))) || m.values().any(marked)
        }
        Value::Array(a) => a.iter().any(marked),
        _ => false,
    }
}

/// The largest body read here; a longer one streams on to Python whole, as the proxy sends it.
const BODY_READ_MAX: usize = 1024 * 1024;

/// The body when it is at most `BODY_READ_MAX` bytes; else the body as it came (what was read put back in front).
async fn read_body(body: axum::body::Body) -> Result<Bytes, axum::body::Body> {
    let mut stream = body.into_data_stream();
    let mut read: Vec<Bytes> = Vec::new();
    let mut size = 0usize;
    while let Some(chunk) = stream.next().await {
        match chunk {
            Ok(chunk) => {
                size += chunk.len();
                read.push(chunk);
                if size > BODY_READ_MAX {
                    let head =
                        futures_util::stream::iter(read.into_iter().map(Ok::<_, axum::Error>));
                    return Err(axum::body::Body::from_stream(head.chain(stream)));
                }
            }
            Err(e) => {
                let head = futures_util::stream::iter(read.into_iter().map(Ok::<_, axum::Error>));
                let failed = futures_util::stream::iter([Err::<Bytes, axum::Error>(e)]);
                return Err(axum::body::Body::from_stream(head.chain(failed)));
            }
        }
    }
    Ok(read.concat().into())
}

fn detail(status: StatusCode, words: &str) -> Response {
    python_api::json_dumps(status, &json!({ "detail": words }))
}

pub async fn handle(job_id: uuid::Uuid, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let bytes = match read_body(body).await {
        Ok(bytes) => bytes,
        Err(whole) => return to_python(Request::from_parts(parts, whole)).await,
    };
    let req_back = |parts, bytes| Request::from_parts(parts, axum::body::Body::from(bytes));
    let Some(dispute) = dispute_of(&parts.headers, &bytes) else {
        return to_python(req_back(parts, bytes)).await;
    };
    // `polcfg.DISPUTE_MAX_FLAGS`, read at import: a value int() refuses stops Python's start, so it is Python's
    let Ok(max_flags) = python_api::int_env("DISPUTE_MAX_FLAGS", "20") else {
        return to_python(req_back(parts, bytes)).await;
    };
    let empty = dispute.flags == 0 && py_compat::strip(&dispute.comment).is_empty();
    let too_many = i64::try_from(dispute.flags).unwrap_or(i64::MAX) > max_flags;
    // decided before counting: what writes (or reads past this glue) is Python's
    let peeked = if empty || too_many {
        None
    } else {
        match auth::resolve(&parts.headers).await {
            Credential::Resolved(p) => match peek(&p, job_id).await {
                Ok(Peek::Python) | Err(_) => return to_python(req_back(parts, bytes)).await,
                Ok(found) => Some(found),
            },
            _ => None,
        }
    };
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    match auth::resolve(&headers).await {
        Credential::Resolved(_) => {}
        Credential::Refused(res) => return res,
        Credential::Proxy => {
            return python_api::server_error("dispute_read", "unexpected credential");
        }
    }
    if empty {
        return detail(
            StatusCode::UNPROCESSABLE_ENTITY,
            "Flag at least one region or describe the change you want",
        );
    }
    if too_many {
        return detail(
            StatusCode::UNPROCESSABLE_ENTITY,
            &format!("Too many flagged regions (max {max_flags})"),
        );
    }
    let Some(found) = peeked else {
        return python_api::server_error(
            "dispute_read",
            "the credential resolved only after counting",
        );
    };
    match found {
        Peek::NoJob => detail(StatusCode::NOT_FOUND, "Job not found"),
        Peek::Unfinished(status) if status == "cancelled" => detail(
            StatusCode::CONFLICT,
            &format!("This run was cancelled, so there is no mesh to review. {GO_AGAIN}"),
        ),
        Peek::Unfinished(_) => detail(StatusCode::CONFLICT, "This job has not finished yet"),
        Peek::ChatGone => python_api::json(
            StatusCode::ACCEPTED,
            &json!({
                "job_id": null,
                "dispute_of": job_id.hyphenated().to_string(),
                "flags": dispute.flags,
                "kind": KIND_OPUS,
                "reply": CHAT_GONE,
                "faces": [],
                "marks_not_on_the_part": [],
                "session_id": null,
                "last_run_minutes": null,
                "card": null,
                "engineer_reply": null,
            }),
        ),
        Peek::Python => python_api::server_error("dispute_read", "a Python outcome after counting"),
    }
}
