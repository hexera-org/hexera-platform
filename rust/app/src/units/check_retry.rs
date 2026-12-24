//! `POST /api/v1/geometry/{session_id}/check/retry` (api/v1/geometry.retry_check): run a step of the part check again -
//! the scout when the part was never measured, the naming when it was - and serve the check as it then stands. Answered
//! here when a geometry service is deployed (ADR-012; the caller has checked `GEOMETRY_SERVICE_URL` and judged the body
//! as FastAPI judges `RetryIn | None`). In Python's order:
//!
//! - the session must be the caller's (`_owned_session`'s 404) and not dispatched (409), read here;
//! - the stored check, its naming's marker and the worker's record, read here as Python reads them, and the step the
//!   check reports for a retry or the 409 that refuses one (check-retry-rs `retry_decision`: the check through its time
//!   box, check-hold-rs `retry_reported`); when one of the three is a document only Python's `json.loads` reads (or holds
//!   a text check-retry-rs does not read), the decision is the geometry service's (`retry_decision`: Python's own reads
//!   and decision), so such a document is no hand-over;
//! - the unit bound to the session and its upload (`geometry_hold.interpretation_payload`, `_source_payload`), read here
//!   in the caller's scope, refused as `GeometryInterpretationRef` / `GeometrySourceRef` refuse them (Python's 500);
//! - the scout: the upload's 409, then the geometry service's `retry_scout` (`clear_naming_request`, then
//!   `geometry_check.start_scout` from the retry: the pending marker, the engineer's reading, the queued scout); or the
//!   naming: whether Opus owns the part (`engineer_chat.owns`, read as card_view reads it), the words it is handed
//!   (check-retry-rs `naming_purpose`: Opus's route line, else the earlier naming's words or all the user has said),
//!   then the service's `restart_naming` (False: the 409);
//! - the check as GET .../check serves it, through the service (`stage_check`).
//!
//! Every write is the service's, made by Python's own code (the markers, the queued tasks): what only Python can do stays
//! Python's, on the far side of the seam. The writes run to the end however the client goes (`tokio::spawn`).
//!
//! Python's, decided after counting and before any write, with the count given back: a session row whose `messages`
//! this side does not read as Python does, a part whose ownership is not read as data here (a stage choice only Python
//! reads), a naming marker only Python's `json.loads` reads (on a part no Opus path owns, where its words are read, when
//! the service made the decision), and words holding half of a surrogate pair, or a text check-retry-rs does not read (U+10F800 and past). `_kept_wire`
//! (the older route's tripwire, reached only when the ownership read just said "not Opus's") only logs in a deployed
//! process; it is not repeated here.

use axum::extract::Request;
use axum::http::{HeaderMap, Method, StatusCode, Uri};
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use super::card_view;
use super::projects::{scope, to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::storage::{self, ReadError};
use crate::stored_json;
use crate::validation::py_json::{self, Loaded};

const DISPATCHED: &str = "This session has already been dispatched";
const NOT_STARTED: &str = "No geometry check has been started for this session";
const NO_UPLOAD: &str = "The uploaded file could not be found for this session";
const NOT_MEASURED: &str = concat!(
    "The part has not been measured yet, so its openings cannot be ",
    "named; run the scout again first"
);
/// `geometry_check.RETRY_SCOUT`.
const RETRY_SCOUT: &str = "scout";
/// The most body kept to hand the request to Python whole (the validator has read it already).
const BODY_LIMIT: usize = 64 * 1024 * 1024;
/// The port's refusals of a value it does not hold as Python does (turn-rs `carry`): Python reads those.
const NOT_READ: [&str; 3] = [
    "is not read by this port",
    "a value the port does not read",
    "not a code point",
];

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

/// How the retry ends before its answer.
enum Fail {
    /// Python raises: its blameless 500.
    Raised(String),
    /// Python answers the request whole (why, logged).
    Python(String),
    /// The route's own refusal.
    Refused(StatusCode, String),
}

impl From<String> for Fail {
    fn from(e: String) -> Self {
        Fail::Raised(e)
    }
}

impl From<crate::geometry::Failed> for Fail {
    fn from(e: crate::geometry::Failed) -> Self {
        Fail::Raised(e.0)
    }
}

/// `asked`: the body's `step` as validated (None for no body, `null` or no step).
pub async fn handle(session_id: uuid::Uuid, asked: Option<String>, req: Request) -> Response {
    // run to the end even when the client goes away (Python's handler is not cancelled by a disconnect once the
    // scout or the naming is being queued): every write is made
    match tokio::spawn(async move { served(session_id, asked, req).await }).await {
        Ok(res) => res,
        Err(e) => python_api::server_error("retry_check", e),
    }
}

async fn served(sid: uuid::Uuid, asked: Option<String>, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, BODY_LIMIT).await else {
        return python_api::server_error("retry_check", "the request's body was not read");
    };
    let kept = Asked {
        method: parts.method.clone(),
        uri: parts.uri.clone(),
        headers: parts.headers.clone(),
        bytes: bytes.clone(),
    };
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    let counted = crate::rate_limit::plan(&req);
    // (the plan counted with: a hand-over gives back exactly the keys it incremented)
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
    match retry(&p, sid, asked).await {
        Ok(payload) => python_api::json(StatusCode::OK, &payload),
        Err(Fail::Refused(status, detail)) => {
            python_api::json(status, &json!({ "detail": detail }))
        }
        Err(Fail::Raised(e)) => python_api::server_error("retry_check", e),
        Err(Fail::Python(why)) => {
            // Python answers the same request whole: its middleware counts it, so the count made here is given back
            eprintln!("check retry: left to Python - session={sid}: {why}");
            auth::give_back(given_back, plan_count).await;
            to_python(kept.request()).await
        }
    }
}

/// The session's own columns the retry reads, when it is the caller's.
struct Part {
    job_id: Option<uuid::Uuid>,
    source_id: Option<uuid::Uuid>,
    interpretation_id: Option<uuid::Uuid>,
}

/// `SessionRepository.get_for_owner` (the caller's own session, its tenant's scope).
async fn part_of(p: &auth::Principal, sid: uuid::Uuid) -> Result<Option<Part>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    let row = sqlx::query(&format!(
        "SELECT chat_sessions.job_id, chat_sessions.geometry_source_id, chat_sessions.geometry_interpretation_id \
         FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    Ok(Some(Part {
        job_id: r.try_get("job_id").map_err(col)?,
        source_id: r.try_get("geometry_source_id").map_err(col)?,
        interpretation_id: r.try_get("geometry_interpretation_id").map_err(col)?,
    }))
}

/// `retry_check` after the credential: the check as it then stands, or how the request ends.
async fn retry(p: &auth::Principal, sid: uuid::Uuid, asked: Option<String>) -> Result<Value, Fail> {
    let refused = |status: StatusCode, detail: &str| Err(Fail::Refused(status, detail.to_owned()));
    let Some(part) = part_of(p, sid).await? else {
        return refused(StatusCode::NOT_FOUND, "Session not found");
    };
    if part.job_id.is_some() {
        return refused(StatusCode::CONFLICT, DISPATCHED);
    }
    let sid_text = sid.hyphenated().to_string();
    let (decided, requested) = match decided_here(&sid_text, asked.clone()).await? {
        Some(here) => here,
        // a document only Python's json.loads reads: the decision as Python makes it, by the geometry service
        None => (
            crate::geometry::call(
                "retry_decision",
                &json!({ "session_id": sid_text, "asked": asked }),
            )
            .await?,
            None,
        ),
    };
    if decided.get("missing").is_some_and(|m| m == &json!(true)) {
        return refused(StatusCode::NOT_FOUND, NOT_STARTED);
    }
    if let Some(detail) = decided.get("refused").and_then(Value::as_str) {
        return refused(StatusCode::CONFLICT, detail);
    }
    let Some(step) = decided
        .get("step")
        .and_then(Value::as_str)
        .map(str::to_owned)
    else {
        return Err(Fail::Raised(format!(
            "retry_decision: an answer with no step: {decided}"
        )));
    };
    let interpretation = interpretation_payload(p, part.interpretation_id).await?;
    let source = source_payload(p, part.source_id).await?;
    if step == RETRY_SCOUT {
        let Some(source) = source else {
            return refused(StatusCode::CONFLICT, NO_UPLOAD);
        };
        crate::geometry::call(
            "retry_scout",
            &json!({ "session_id": sid_text, "owner_id": p.owner_id, "source": source,
                     "interpretation": interpretation }),
        )
        .await?;
    } else {
        let purpose = words(sid, &sid_text, requested).await?;
        let queued = crate::geometry::call(
            "restart_naming",
            &json!({ "session_id": sid_text, "owner_id": p.owner_id, "purpose_text": purpose,
                     "interpretation": interpretation }),
        )
        .await?;
        if queued != json!(true) {
            return refused(StatusCode::CONFLICT, NOT_MEASURED);
        }
    }
    eprintln!("geometry check {step} retried - session_id={sid_text}");
    let args = json!({ "session_id": sid_text, "owner_id": p.owner_id, "organization_id": p.organization_id });
    Ok(crate::geometry::call("stage_check", &args).await?)
}

/// The words the naming run again is handed (`_opus_reads`, `check_retry.naming_purpose`).
/// `requested`: the naming's marker as the decision read it (None when the service decided: read here then).
async fn words(sid: uuid::Uuid, sid_text: &str, requested: Option<Value>) -> Result<String, Fail> {
    let session = match card_view::session_of(sid).await {
        Ok(Some(session)) => session,
        // (gone since it was read: a race, answered by Python - its 404)
        Ok(None) => return Err(Fail::Python("the session went away".into())),
        Err(why) => return Err(Fail::Python(why)),
    };
    let owner = card_view::owner_of(&session, sid_text)
        .await
        .map_err(Fail::Python)?;
    let Some(opus) = owner.opus else {
        return Err(Fail::Python(
            "whether Opus owns the part was not read".into(),
        ));
    };
    // (on Opus's part its words are never read)
    let requested = match requested {
        _ if opus => Value::Null,
        Some(read) => read,
        None => naming_marker(sid_text).await?,
    };
    let messages = session.fields["messages"].clone();
    match check_retry_rs::port::naming_purpose(messages, requested, opus) {
        Ok(Value::String(purpose)) => Ok(purpose),
        // (`$codepoints`: words holding half of a surrogate pair, which the service's JSON does not carry as Python's)
        Ok(_) => Err(Fail::Python(
            "words holding half of a surrogate pair".into(),
        )),
        Err(e) if NOT_READ.iter().any(|why| e.contains(why)) => Err(Fail::Python(e)),
        Err(e) => Err(Fail::Raised(e)),
    }
}

/// A stored document of the check as `json.loads(get_bytes(...))` meets it.
enum Doc {
    /// `ObjectNotFound`
    Missing,
    Value(Value),
    /// the store's failure, or bytes `json.loads` refuses
    Raises,
    /// a document only Python's `json.loads` reads
    Python,
}

async fn doc(sid: &str, name: &str) -> Doc {
    let raw = match storage::read_object(&format!("sessions/{sid}/geometry_check/{name}")).await {
        Err(ReadError::NotFound) => return Doc::Missing,
        Err(ReadError::Storage) => return Doc::Raises,
        Ok(raw) => raw,
    };
    match stored_json::loads_for_ports(&raw) {
        Some(v) => Doc::Value(v),
        None => match py_json::loads(&raw) {
            Loaded::Invalid { .. } => Doc::Raises,
            _ => Doc::Python,
        },
    }
}

/// The route's reads and decision (`read_check`, `naming_requested` in its `try`, `geometry_progress.read_progress`,
/// then check-retry-rs `retry_decision`), with the marker as read; None when a document is one only Python's
/// `json.loads` reads, or holds a text check-retry-rs does not read (the service decides then).
async fn decided_here(
    sid: &str,
    asked: Option<String>,
) -> Result<Option<(Value, Option<Value>)>, Fail> {
    let stored = match doc(sid, "scout.json").await {
        // (`json.loads("null")` is None too: no check)
        Doc::Missing | Doc::Value(Value::Null) => {
            return Ok(Some((json!({ "missing": true }), None)));
        }
        Doc::Value(v) => v,
        Doc::Raises => return Err(Fail::Raised("the stored check could not be read".into())),
        Doc::Python => return Ok(None),
    };
    // (any failure of either read is None: the marker in the route's `try`, the record in read_progress's)
    let mut read = Vec::new();
    for name in ["naming.json", "progress.json"] {
        read.push(match doc(sid, name).await {
            Doc::Missing | Doc::Raises => Value::Null,
            Doc::Value(v) => v,
            Doc::Python => return Ok(None),
        });
    }
    let (requested, progress) = (read[0].clone(), read[1].clone());
    match check_retry_rs::port::retry_decision(stored, requested.clone(), progress, asked, None) {
        Ok(decided) => Ok(Some((decided, Some(requested)))),
        Err(e) if NOT_READ.iter().any(|why| e.contains(why)) => Ok(None),
        Err(e) => Err(Fail::Raised(e)),
    }
}

/// `geometry_check.naming_requested` inside the route's `try`: the marker as `json.loads` reads it, null when there
/// is none or it cannot be read; a document only Python's `json.loads` reads is Python's.
async fn naming_marker(sid: &str) -> Result<Value, Fail> {
    let raw =
        match storage::read_object(&format!("sessions/{sid}/geometry_check/naming.json")).await {
            Err(ReadError::NotFound | ReadError::Storage) => return Ok(Value::Null),
            Ok(raw) => raw,
        };
    match stored_json::loads_for_ports(&raw) {
        Some(v) => Ok(v),
        None => match py_json::loads(&raw) {
            Loaded::Invalid { .. } => Ok(Value::Null),
            _ => Err(Fail::Python(
                "naming.json: a document only Python reads".into(),
            )),
        },
    }
}

/// `geometry_hold.interpretation_payload`: the unit bound to the session (in the caller's scope) as the worker reads
/// it, None when none is; Err where Python raises (`LengthUnit`, `ResolutionBasis`, the factor the unit defines).
pub(in crate::units) async fn interpretation_payload(
    p: &auth::Principal,
    id: Option<uuid::Uuid>,
) -> Result<Option<Value>, String> {
    let Some(id) = id else { return Ok(None) };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("geometry_interpretations", p);
    let row = sqlx::query(&format!(
        "SELECT id, geometry_source_id, unit, scale_to_metres, basis, evidence FROM geometry_interpretations \
         WHERE geometry_interpretations.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    let unit: String = r.try_get("unit").map_err(col)?;
    let basis: String = r.try_get("basis").map_err(col)?;
    let scale: f64 = r.try_get("scale_to_metres").map_err(col)?;
    // `LengthUnit(row.unit)` and the factor it defines, then `ResolutionBasis(row.basis)`
    let expected = geometry_units_rs::port::scale_to_metres(json!(unit))?;
    if !matches!(basis.as_str(), "file_declared" | "user_confirmed") {
        return Err(format!("unsupported resolution basis {basis:?}"));
    }
    if scale != expected {
        return Err(format!("scale {scale} does not match {unit}"));
    }
    let id: uuid::Uuid = r.try_get("id").map_err(col)?;
    let source: uuid::Uuid = r.try_get("geometry_source_id").map_err(col)?;
    let evidence: Option<String> = r.try_get("evidence").map_err(col)?;
    Ok(Some(json!({
        "interpretation_id": id.hyphenated().to_string(),
        "geometry_source_id": source.hyphenated().to_string(),
        "unit": unit,
        "scale_to_metres": scale,
        "basis": basis,
        "evidence": evidence.unwrap_or_default(),
    })))
}

/// `str.strip()` with no argument.
fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// `_source_payload`: the upload as the scout reads it (`GeometrySourceRef.from_row(row).to_payload()`), from the
/// session's source row in the caller's scope; None when there is none. Err where `__post_init__` refuses the row.
pub(in crate::units) async fn source_payload(
    p: &auth::Principal,
    id: Option<uuid::Uuid>,
) -> Result<Option<Value>, String> {
    let Some(id) = id else { return Ok(None) };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("geometry_sources", p);
    let row = sqlx::query(&format!(
        "SELECT id, owner_id, object_key, sha256, size_bytes, original_filename, suffix_hint FROM geometry_sources \
         WHERE geometry_sources.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    let id: uuid::Uuid = r.try_get("id").map_err(col)?;
    let owner: String = r.try_get("owner_id").map_err(col)?;
    let object_key: String = r.try_get("object_key").map_err(col)?;
    let sha256: String = r.try_get("sha256").map_err(col)?;
    let size: i64 = r.try_get("size_bytes").map_err(col)?;
    let filename: String = r.try_get("original_filename").map_err(col)?;
    let suffix: String = r.try_get("suffix_hint").map_err(col)?;
    // `_HEX64.match(sha256)` (a String(64) column: no room for the newline `$` lets through)
    if sha256.len() != 64
        || !sha256
            .bytes()
            .all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    {
        return Err("source sha256 must be 64 lowercase hex characters".into());
    }
    if size <= 0 {
        return Err("source size_bytes must be positive".into());
    }
    for (field, value) in [("owner_id", &owner), ("object_key", &object_key)] {
        if py_strip(value).is_empty() {
            return Err(format!("source {field} is required"));
        }
    }
    Ok(Some(json!({
        "source_id": id.hyphenated().to_string(),
        "owner_id": owner,
        "object_key": object_key,
        "sha256": sha256,
        "size_bytes": size,
        "original_filename": filename,
        "suffix_hint": suffix,
    })))
}
