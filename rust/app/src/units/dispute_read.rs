//! `POST /api/v1/simulation/{job_id}/dispute` (`api/v1/simulation.py` `dispute_job` -> `send_change` ->
//! `_to_opus` -> `_finished_parent`), the outcomes that change nothing: a request with no mark and no words, or too
//! many marks (422); no such run for this tenant (404); a run cancelled (409) or not finished (409); and a finished
//! run whose conversation is no longer kept on a run that is Opus's (`_run_is_opus`, run-owner-rs): its plain 202,
//! nothing sent and nothing written; on a run whose conversation is kept, on a part Opus owns, the send-back to Opus
//! with words and with marks a kept face map ties or none, on the caller's own conversation or a colleague's
//! (message_runs/send_back.rs), and words holding a NUL there (Python's 500, nothing written); on a part no Opus path
//! owns (`_to_opus` answers None: kept_change.rs) the older path's outcomes: the "good enough" box's second look put on
//! the part's card, a rebuild with or without marks (the change or the second look `asks_change` picks, on the card,
//! or a change that starts nothing - its marks on no face, or asking only what the mesh cannot make at a spot - with
//! `change_reply.written`'s model call: units/change_reply.rs), a failed run's `_finished_parent` (its viewer read), and
//! the 409s of a run whose conversation is gone. Everything else goes to Python, decided before anything is counted: a
//! body pydantic would refuse or convert, the cases send_back.rs and kept_change.rs leave to Python (marks only Python
//! ties; a card whose reading writes first), and every read this glue does not reproduce exactly. Each hand-over is logged with its reason ("dispute: left to Python (...)").

use axum::body::Bytes;
use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use futures_util::StreamExt;
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};
use crate::python_api;
use crate::units::message_runs::send_back::kept_change::{self, Asked, Kept};
use crate::units::message_runs::send_back::{self, RunTimes as SendBackTimes};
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
    /// `[f.model_dump(exclude_none=True) for f in body.flags]`
    dumped: Vec<Value>,
    comment: String,
    /// `body.mode if body.mode in ("rebuild", "accept") else "rebuild"`
    mode: &'static str,
    /// `body.mode` as sent ("rebuild" when absent)
    sent_mode: String,
    /// `polcfg.DISPUTE_MAX_FLAGS`
    max_flags: i64,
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

/// `DisputeFlag.model_dump(exclude_none=True)` of a flag `flag_ok` takes: its fields in their order, the numbers as
/// floats, the defaults put in, the ones left None left out.
pub(in crate::units) fn dumped(flag: &Value) -> Value {
    let empty = Map::new();
    let m = flag.as_object().unwrap_or(&empty);
    let given = |k: &str| m.get(k).filter(|v| !v.is_null());
    let float = |v: &Value| json!(number(v).unwrap_or(f64::NAN));
    let mut out = Map::new();
    for k in ["x", "y", "z"] {
        out.insert(k.into(), given(k).map_or(Value::Null, float));
    }
    if let Some(span) = given("span") {
        out.insert("span".into(), float(span));
    }
    for k in ["patch", "note"] {
        out.insert(k.into(), given(k).cloned().unwrap_or_else(|| json!("")));
    }
    if let Some(Value::Array(n)) = given("normal") {
        out.insert("normal".into(), Value::Array(n.iter().map(float).collect()));
    }
    if let Some(Value::Array(faces)) = given("faces") {
        let faces = faces.iter().map(|f| {
            json!({"id": f.get("id").cloned().unwrap_or_default(), "label": f.get("label").cloned().unwrap_or_else(|| json!(""))})
        });
        out.insert("faces".into(), Value::Array(faces.collect()));
    }
    if let Some(ask) = given("ask") {
        out.insert("ask".into(), ask.clone());
    }
    if let Some(size) = given("size_mm") {
        out.insert("size_mm".into(), float(size));
    }
    Value::Object(out)
}

/// `DisputeFlag`, with no value pydantic would convert: numbers as JSON numbers, strings as strings.
pub(in crate::units) fn flag_ok(v: &Value) -> bool {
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
    let dumped: Vec<Value> = match m.get("flags") {
        None => Vec::new(),
        Some(Value::Array(a)) if a.iter().all(flag_ok) => a.iter().map(dumped).collect(),
        Some(_) => return None,
    };
    let flags = dumped.len();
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
    let mode = match m.get("mode").and_then(Value::as_str) {
        Some("accept") => "accept",
        _ => "rebuild",
    };
    let sent_mode = m
        .get("mode")
        .and_then(Value::as_str)
        .unwrap_or("rebuild")
        .to_owned();
    Some(Dispute {
        flags,
        dumped,
        comment,
        mode,
        sent_mode,
        max_flags: 20,
    })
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
    /// A finished run whose conversation (this session) is kept, on a part Opus owns: the send-back with words and no
    /// mark (send_back.rs), with the run's times.
    SendBack(uuid::Uuid, SendBackTimes),
    /// The same, with words the database refuses to keep (a NUL): Python's 500, nothing written.
    Fails(uuid::Uuid),
    /// A part no Opus path owns: the older path's outcome (kept_change.rs).
    Kept(Kept),
    /// Python answers (a kept conversation, a kept route's run, a read not reproduced here): why.
    Python(&'static str),
}

/// `_to_opus` up to its first write: `_finished_parent(needs_the_mesh=False, failed_ok=True)`, the session by the run
/// (`get_by_job_id`) or by the payload's `session_id` (`get_for_owner`), and `_run_is_opus` when neither is kept; on a
/// kept session, whether the send-back is send_back.rs's (`foresee`).
async fn peek(p: &Principal, job_id: uuid::Uuid, dispute: &Dispute) -> Result<Peek, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("simulation_jobs", p);
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.dispatch_payload, \
         simulation_jobs.created_at, simulation_jobs.started_at, simulation_jobs.ended_at, {} AS dates_out \
         FROM simulation_jobs WHERE simulation_jobs.id = $2::uuid AND {where_}",
        crate::units::trace_policy::job_dates_out()
    ))
    .bind(&arg)
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(row) = row else {
        return Ok(Peek::NoJob);
    };
    // (`svc.get_job` loads the row with its artifacts and upload: a date it cannot hold is Python's 500)
    if row
        .try_get::<bool, _>("dates_out")
        .map_err(|e| e.to_string())?
    {
        return Ok(Peek::Python("a run's date the ORM cannot hold"));
    }
    let status: String = row.try_get("status").map_err(|e| e.to_string())?;
    if !matches!(status.as_str(), "succeeded" | "failed") {
        return Ok(Peek::Unfinished(status));
    }
    let raw: Option<Value> = row.try_get("dispatch_payload").map_err(|e| e.to_string())?;
    let at = |name: &str| -> Result<Option<i64>, String> {
        let t: Option<chrono::DateTime<chrono::Utc>> =
            row.try_get(name).map_err(|e| e.to_string())?;
        Ok(t.map(|t| t.timestamp_micros()))
    };
    let times = SendBackTimes {
        created: at("created_at")?,
        started: at("started_at")?,
        ended: at("ended_at")?,
    };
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
    let asked = Asked {
        flags: &dispute.dumped,
        comment: &dispute.comment,
        mode: dispute.mode,
        sent_mode: &dispute.sent_mode,
        max_flags: dispute.max_flags,
    };
    let (asked, payload_ref) = (&asked, &payload);
    let kept = |sid: uuid::Uuid, times: SendBackTimes, by_job: bool| async move {
        Ok(
            match send_back::foresee(sid, &dispute.comment, &dispute.dumped).await? {
                Ok(send_back::Foreseen::SendBack) => Peek::SendBack(sid, times),
                Ok(send_back::Foreseen::Fails) => Peek::Fails(sid),
                // `_to_opus` answered None: the older path
                Err("a part Opus does not own") if marked(&Value::Object(payload_ref.clone())) => {
                    Peek::Python("a payload holding a marker")
                }
                Err("a part Opus does not own") => {
                    match kept_change::with_conversation(p, job_id, sid, by_job, payload_ref, asked)
                        .await?
                    {
                        Ok(k) => Peek::Kept(k),
                        Err(why) => Peek::Python(why),
                    }
                }
                Err(why) => Peek::Python(why),
            },
        )
    };
    match by_job.as_slice() {
        [] => {}
        [one] => {
            return kept(one.try_get("id").map_err(|e| e.to_string())?, times, true).await;
        }
        _ => return Ok(Peek::Python("two conversations by the run")),
    }
    if let Some(sid) = payload.get("session_id").filter(|v| truthy(v)) {
        // `uuid.UUID(str(...))`: only the hyphenated spelling both read alike is judged here
        let Some(sid) = sid
            .as_str()
            .filter(|s| s.len() == 36)
            .and_then(|s| uuid::Uuid::parse_str(s).ok())
        else {
            return Ok(Peek::Python("a payload session id spelled otherwise"));
        };
        let (where_, arg) = scope("chat_sessions", p);
        let found = sqlx::query(&format!(
            "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $2::uuid AND {where_}"
        ))
        .bind(&arg)
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
        if found.is_some() {
            return kept(sid, times, false).await;
        }
    }
    // `_run_is_opus`: an empty payload is Opus's, else `opus_run.owns`. The port reads a one-key `{"$...": ...}`
    // object as the recording's stand-in for a Python value, where the stored payload holds a plain dict: such a
    // payload is Python's. `owns` cannot raise on a dict, so an error is the port's, and Python's to judge too.
    if payload.is_empty() {
        return Ok(Peek::ChatGone);
    }
    let whole = Value::Object(payload.clone());
    if marked(&whole) {
        return Ok(Peek::Python("a payload holding a marker"));
    }
    Ok(match run_owner_rs::port::owns(Some(whole)) {
        Ok(true) => Peek::ChatGone,
        // `_to_opus` answered None: the older path, with no conversation
        Ok(false) => match kept_change::without_conversation(job_id, &payload, asked).await? {
            Ok(k) => Peek::Kept(k),
            Err(why) => Peek::Python(why),
        },
        Err(_) => Peek::Python("the run's owner not read"),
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
    let Some(mut dispute) = dispute_of(&parts.headers, &bytes) else {
        return to_python(req_back(parts, bytes)).await;
    };
    // `polcfg.DISPUTE_MAX_FLAGS`, read at import: a value int() refuses stops Python's start, so it is Python's
    let Ok(max_flags) = python_api::int_env("DISPUTE_MAX_FLAGS", "20") else {
        return to_python(req_back(parts, bytes)).await;
    };
    dispute.max_flags = max_flags;
    let empty = dispute.flags == 0 && py_compat::strip(&dispute.comment).is_empty();
    let too_many = i64::try_from(dispute.flags).unwrap_or(i64::MAX) > max_flags;
    // decided before counting: what writes (or reads past this glue) is Python's
    let peeked = if empty || too_many {
        None
    } else {
        // (a read before counting: no key stamp, no plan count)
        match auth::peek(&parts.headers).await {
            Credential::Resolved(p) => match peek(&p, job_id, &dispute).await {
                Ok(Peek::Python(why)) => {
                    eprintln!("dispute: left to Python ({why}) - job={job_id}");
                    return to_python(req_back(parts, bytes)).await;
                }
                Err(e) => {
                    eprintln!("dispute: left to Python (a read failed: {e}) - job={job_id}");
                    return to_python(req_back(parts, bytes)).await;
                }
                Ok(found) => Some(found),
            },
            _ => None,
        }
    };
    let again = (
        parts.method.clone(),
        parts.uri.clone(),
        parts.headers.clone(),
        bytes,
    );
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    // (the plan counted with: a refund gives back exactly the keys it incremented)
    let given_back = counted.clone();
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    // (what the key's plan counted is given back with the transport's count when Python answers after all)
    let (credential, plan_count) = auth::resolve_counted(&headers).await;
    let p = match credential {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => {
            return python_api::server_error("dispute_read", "unexpected credential");
        }
    };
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
        Peek::SendBack(sid, _) | Peek::Fails(sid) => {
            sent_back(p, job_id, sid, dispute, again, (given_back, plan_count)).await
        }
        Peek::Kept(Kept::Refused(words)) => detail(StatusCode::CONFLICT, words),
        Peek::Kept(Kept::OnTheCard(card)) => {
            on_the_card(p, job_id, card, dispute, again, (given_back, plan_count)).await
        }
        Peek::Python(_) => {
            python_api::server_error("dispute_read", "a Python outcome after counting")
        }
    }
}

/// The send-back on a kept conversation (send_back.rs), run to its end even when the client goes away (Python's
/// handler is not cancelled by a disconnect). The run and its conversation are read again first (`peek`); when they or
/// the reads under the row lock find the send-back is Python's after all, nothing was written: the count made here is
/// given back and Python answers.
async fn sent_back(
    p: Principal,
    job_id: uuid::Uuid,
    sid: uuid::Uuid,
    dispute: Dispute,
    again: (
        axum::http::Method,
        axum::http::Uri,
        axum::http::HeaderMap,
        Bytes,
    ),
    given_back: (Option<crate::rate_limit::Plan>, auth::PlanCount),
) -> Response {
    let served = tokio::spawn(async move {
        // (nothing is written yet: a read that fails now is Python's to answer, the count given back)
        match peek(&p, job_id, &dispute)
            .await
            .unwrap_or(Peek::Python("a read failed"))
        {
            // (`append_message`'s commit refused: the unhandled error's blameless 500)
            Peek::Fails(now) if now == sid => Err(
                "IntegrityError: the conversation's words hold a NUL the database refuses"
                    .to_owned(),
            ),
            Peek::SendBack(now, times) if now == sid => {
                send_back::send_back(
                    &p,
                    job_id,
                    sid,
                    &dispute.comment,
                    &dispute.dumped,
                    dispute.mode,
                    times,
                )
                .await
            }
            _ => Ok(None),
        }
    });
    match served.await {
        Ok(Ok(Some(body))) => python_api::json(StatusCode::ACCEPTED, &body),
        Ok(Ok(None)) => {
            let (method, uri, headers, bytes) = again;
            let mut req = Request::new(axum::body::Body::from(bytes));
            *req.method_mut() = method;
            *req.uri_mut() = uri;
            *req.headers_mut() = headers;
            auth::give_back(given_back.0, given_back.1).await;
            to_python(req).await
        }
        Ok(Err(e)) => python_api::server_error("dispute_read", e),
        Err(e) => python_api::server_error("dispute_read", e),
    }
}

/// The second look of the "good enough" box put on a kept route's card (kept_change.rs), run to its end even when the
/// client goes away. The run, its conversation and the card are read again first (`peek`); when the card would not be
/// the one foreseen, nothing was written: the count made here is given back and Python answers.
async fn on_the_card(
    p: Principal,
    job_id: uuid::Uuid,
    card: Box<kept_change::Card>,
    dispute: Dispute,
    again: (
        axum::http::Method,
        axum::http::Uri,
        axum::http::HeaderMap,
        Bytes,
    ),
    given_back: (Option<crate::rate_limit::Plan>, auth::PlanCount),
) -> Response {
    let served = tokio::spawn(async move {
        match peek(&p, job_id, &dispute)
            .await
            .unwrap_or(Peek::Python("a read failed"))
        {
            Peek::Kept(Kept::OnTheCard(now)) if now == card => {
                kept_change::on_the_card(&p, job_id, dispute.flags, &now)
                    .await
                    .map(Some)
            }
            _ => Ok(None),
        }
    });
    match served.await {
        Ok(Ok(Some(body))) => python_api::json(StatusCode::ACCEPTED, &body),
        Ok(Ok(None)) => {
            let (method, uri, headers, bytes) = again;
            let mut req = Request::new(axum::body::Body::from(bytes));
            *req.method_mut() = method;
            *req.uri_mut() = uri;
            *req.headers_mut() = headers;
            auth::give_back(given_back.0, given_back.1).await;
            to_python(req).await
        }
        Ok(Err(e)) => python_api::server_error("dispute_read", e),
        Err(e) => python_api::server_error("dispute_read", e),
    }
}
