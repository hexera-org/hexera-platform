//! `GET /api/v1/geometry/{session_id}/check/parts` (api/v1/geometry.get_check_parts): the parts checklist on the
//! request card - which parts the notes mean - with the reply and the count line still owed to the user's last
//! requirement. On a part Opus owns (engineer_chat.owns, read as card_view reads it) it is `{"status": "none"}`.
//! Off Opus's part the card's view is drawn here as `part_matches.view` draws it (part-matches-notes-rs,
//! part-matches-rows-rs, part-matches-view-rs, fea-check-rs, parts-poll-rs) from the session's row, the stored check
//! and the stored reading: the rows with the faces picked with the words (`with_faces`, part-matches-faces-rs), every
//! ask the notes' reader holds (`reader_asks` and `mesh_kind`, part-matches-asks-rs over notes-said-rs) and the CFD
//! reader's lines (`notes_lines`: engines/notes_acted.apply, notes-acted-rs, with the session's facts from
//! acted-facts-rs, then engines/mesh_requirements.words, notes-said-rs; the two calls are chained here as
//! `notes_lines` chains them, since one crate holding both would pass the checker's 20 path crates).
//!
//! Written here (agent KK), decided from reads before counting and read again after it (when what was foreseen changed,
//! nothing is written: the count is given back and Python answers); the writes run to the end however the client goes
//! (`tokio::spawn`):
//! - kept notes the card's poll reads now (`read_kept` -> `finalize` -> `enqueue_reading`, CHAT-N13) on a card that says
//!   "ready" with no reading of the notes as they stand: the team's standard read (`meshing_standard_service.
//!   for_reading`), the reading's mark written beside the check and `worker.tasks.read_part_words` queued (its arguments
//!   and the mark: part-words-queue-rs over application/part_words_queue.py; the envelope as kombu writes it,
//!   queue.rs), then the card as `_view` draws it ("reading", the last reading's rows kept). A mark the store refuses,
//!   arguments that raise or a queue that refuses answer the card as it stands, as Python does - so the card left unread
//!   must owe nothing either, which is foreseen (else the request is Python's);
//! - the count line owed for the notes as they stand (`plan_reply.count_owed`) with no chat note of the user's to say it
//!   after (`_last_chat_note` none, so `count_due` says no): the reading's count marked as said (`count_said`,
//!   `part_cost_said.json`), no line.
//!
//! Python's, decided from reads before the request is counted (nothing written): a reply owed to the user's last
//! requirement (`answer_owed`: the reply writer's model call from `plan_reply.say` - the card read with the newest
//! words (`card_now`, a model call of its own), the next run's plan, the part's facts and check, the plan card - kept in
//! the conversation), a count line owed after a chat note of the user's (`card_sets_nothing` and `count_due` read the
//! "Your model" card, `model_spec.view` / `card_read`, and `reply_writer.model_plan`; the line is `plan_talk.cost_line`,
//! kept as a message) or over notes that are no list, kept notes whose card left unread would owe either, an intake gate
//! that is no dict or an approval `is_live` refuses (Python's 500), a part whose owner cannot be read as data, and a
//! stored document only Python's `json.loads` reads. Race-only: Python reads the reading back from the store after
//! queueing it (a worker landing in between is drawn there); here the mark as written is drawn.

use std::collections::HashMap;
use std::sync::OnceLock;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use super::super::card_view::{self, Session};
use super::super::projects::{to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::storage::{self, ReadError};
use crate::stored_json;
use crate::validation::py_json::{self, Loaded};
use turn_rs::port::{at, equal, is_mapping, joined, text_at};
use vocabulary_rs::port::truthy;

/// part_matches.MATCHES, COUNT_SAID: the stored reading and the reading whose count line was said.
const MATCHES: &str = "part_matches.json";
const COUNT_SAID: &str = "part_cost_said.json";
/// contracts/user_notes.SOURCE_CHAT: a note kept from the user's chat message.
const SOURCE_CHAT: &str = "chat";

/// Why the request is Python's (logged).
type Python = String;

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // (kept notes read here write the reading's mark and queue it: run to the end however the client goes)
    let route = route.to_owned();
    match tokio::spawn(async move { served(&route, params, req).await }).await {
        Ok(res) => res,
        Err(e) => python_api::server_error("get_check_parts", e),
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
    let sid_text = sid.hyphenated().to_string();
    let got = match answer_of(sid, &sid_text).await {
        Ok(got) => got,
        Err(why) => {
            eprintln!("geometry parts: left to Python - session={sid_text}: {why}");
            return to_python(req).await;
        }
    };
    let (method, uri, headers) = (
        req.method().clone(),
        req.uri().clone(),
        req.headers().clone(),
    );
    let counted = crate::rate_limit::plan(&req);
    // (the plan counted with: a refund gives back exactly the keys it incremented)
    let given_back = counted.clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    // (the key's plan window counted with it, given back too when Python is handed the request after counting)
    let (p, plan_count) = match auth::resolve_counted(&headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return res,
        (Credential::Proxy, plan_count) => (unreachable_proxy(), plan_count),
    };
    let Some(answer) = got else {
        return card_view::not_found();
    };
    match card_view::owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => return card_view::not_found(),
        Err(e) => return python_api::server_error("get_check_parts", e),
    }
    let body = match answer {
        Answer::Body(body) => body,
        Answer::CountSaid(body, key) => match count_said(&body, &key, sid, &sid_text).await {
            Ok(()) => body,
            Err(why) => {
                eprintln!("geometry parts: left to Python - session={sid_text}: {why}");
                let mut again = Request::new(axum::body::Body::empty());
                *again.method_mut() = method;
                *again.uri_mut() = uri;
                *again.headers_mut() = headers;
                auth::give_back(given_back, plan_count).await;
                return to_python(again).await;
            }
        },
        Answer::Kept(kept) => match read_kept(*kept, &p, sid, &sid_text).await {
            Ok(body) => body,
            // what the request is answered from changed since it was foreseen: Python answers, and its middleware
            // counts the request, so the count made here is given back (nothing was written)
            Err(why) => {
                eprintln!("geometry parts: left to Python - session={sid_text}: {why}");
                let mut again = Request::new(axum::body::Body::empty());
                *again.method_mut() = method;
                *again.uri_mut() = uri;
                *again.headers_mut() = headers;
                auth::give_back(given_back, plan_count).await;
                return to_python(again).await;
            }
        },
    };
    python_api::json(StatusCode::OK, &stored_json::from_port(body))
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// A stored object as `json.loads(get_bytes(...))` meets it.
#[derive(Clone)]
enum Read {
    /// `ObjectNotFound`
    Missing,
    Value(Value),
    /// any other failure: the store's, or bytes `json.loads` refuses
    Raises,
}

/// `sessions/{sid}/geometry_check/{name}`, read; Err for a document `json.loads` reads that this side does not hold
/// as Python does (nested past the reader's depth, a key holding half of a surrogate pair, another encoding).
async fn read(sid: &str, name: &str) -> Result<Read, Python> {
    match storage::read_object(&format!("sessions/{sid}/geometry_check/{name}")).await {
        Err(ReadError::NotFound) => Ok(Read::Missing),
        Err(ReadError::Storage) => Ok(Read::Raises),
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(v) => Ok(Read::Value(v)),
            None => match py_json::loads(&raw) {
                Loaded::Invalid { .. } => Ok(Read::Raises),
                _ => Err(format!("{name}: a document only Python reads")),
            },
        },
    }
}

/// `part_matches._read`: the stored dict, none when it is absent, unreadable or no dict.
async fn read_dict(sid: &str, name: &str) -> Result<Option<Value>, Python> {
    Ok(match read(sid, name).await? {
        Read::Value(v) if is_mapping(&v) => Some(v),
        _ => None,
    })
}

/// The session's columns the checklist reads besides the card's.
struct Columns {
    request_txt: Value,
    user_notes: Value,
    mesh_engine: Value,
    owner_id: String,
}

/// The session's columns the checklist reads besides the card's: `request_txt`, `user_notes`, `mesh_engine` and its
/// `owner_id`.
async fn notes_columns(sid: uuid::Uuid) -> Result<Columns, Python> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT request_txt, user_notes::text AS user_notes, mesh_engine, owner_id FROM chat_sessions WHERE id = $1",
    )
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?
    .ok_or("the session went meanwhile")?;
    let col = |e: sqlx::Error| e.to_string();
    let request_txt = json!(
        row.try_get::<Option<String>, _>("request_txt")
            .map_err(col)?
    );
    let user_notes = match row
        .try_get::<Option<String>, _>("user_notes")
        .map_err(col)?
    {
        None => Value::Null,
        Some(raw) => {
            stored_json::loads_for_ports(raw.as_bytes()).ok_or("user_notes: not JSON as stored")?
        }
    };
    let mesh_engine = json!(
        row.try_get::<Option<String>, _>("mesh_engine")
            .map_err(col)?
    );
    let owner_id = row.try_get::<String, _>("owner_id").map_err(col)?;
    Ok(Columns {
        request_txt,
        user_notes,
        mesh_engine,
        owner_id,
    })
}

/// What the poll answers, decided before counting.
enum Answer {
    /// the body, nothing written
    Body(Value),
    /// kept notes not read yet: their reading is marked and queued, then the card is answered
    Kept(Box<Kept>),
    /// the body, once the count line of the reading `key` is marked as said (no line: no chat note to say it after)
    CountSaid(Value, Value),
}

/// `part_matches.read_kept` on a card that says "ready" (`finalize` -> `_view(start=True)` with no reading of the notes
/// as they stand: `enqueue_reading`), as foreseen from the reads.
#[derive(PartialEq)]
struct Kept {
    /// the notes' key (`key_of`), and whether there are no parts to tie the words to (NOTES_ONLY)
    key: String,
    notes_only: bool,
    /// the reading stored now (`_read(sid, MATCHES)`), kept with the mark as `previous`
    stored: Option<Value>,
    /// the session's own: what the worker is handed
    user_notes: Value,
    request_txt: Value,
    owner_id: String,
    /// the card once the reading is queued ("reading", the last reading's rows kept)
    reading: Value,
    /// the card when it is not queued (the mark not written, or the queue refusing): as it stands, nothing owed
    ready: Value,
}

/// The answer, decided before counting: none when there is no such session (404 after counting); Err when the
/// request is Python's.
async fn answer_of(sid: uuid::Uuid, sid_text: &str) -> Result<Option<Answer>, Python> {
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    let owner = card_view::owner_of(&session, sid_text).await?;
    match owner.opus {
        Some(true) => return Ok(Some(Answer::Body(json!({ "status": "none" })))), // (_opus_reads)
        Some(false) => {}
        None => return Err("the owner could not be read as data".into()),
    }
    let columns = notes_columns(sid).await?;
    let check = read(sid_text, "scout.json").await?;
    let stored = read_dict(sid_text, MATCHES).await?;
    let part = Part {
        sid: sid_text,
        session: &session,
        request_txt: columns.request_txt,
        user_notes: columns.user_notes,
        mesh_engine: columns.mesh_engine,
        check,
        stored,
        noted: OnceLock::new(),
    };
    let got = part.view()?;
    let status = got.as_ref().map(|g| at(g, "status").unwrap_or_default());
    let status = status.as_ref().and_then(Value::as_str);
    if status == Some("ready")
        && part_matches_notes_rs::port::kept_notes_due_data(
            part.request_txt.clone(),
            session.fields["job_id"].clone(),
            part.user_notes.clone(),
        )
        .unwrap_or(true)
    {
        // CHAT-N13: read_kept -> finalize: the reading starts unless the notes as they stand have one (`current`: a
        // reading neither done nor under way, which the card shows as "ready" too: then nothing is queued)
        let noted = part.noted.get().cloned();
        let Some((key, notes_only, current)) = noted else {
            return Err("kept notes the poll reads now (read_kept), their key not read".into());
        };
        if !current {
            let ready = got.clone().unwrap_or_default();
            return part
                .kept(key, notes_only, ready, columns.owner_id)
                .await
                .map(|k| Some(Answer::Kept(Box::new(k))));
        }
    }
    let owed = if matches!(status, Some("reading" | "waiting")) {
        Owed::Nothing
    } else {
        part.nothing_owed().await?
    };
    let body = match got {
        Some(g) if truthy(&g) => g,
        _ => json!({ "status": "none" }),
    };
    Ok(Some(match owed {
        Owed::Nothing => Answer::Body(body),
        Owed::CountSaid(key) => Answer::CountSaid(body, key),
    }))
}

/// `MinioStore.upload_file` without a content type (geometry_check._store_json).
const OCTETS: &str = "application/octet-stream";
/// adapters/pipeline_execution/celery.read_part_words: its name and its own time limits.
const READ_PART_WORDS: &str = "worker.tasks.read_part_words";
const READ_SOFT_S: i64 = 300;
const READ_HARD_S: i64 = 360;

/// `read_kept` after counting: the team's standard read (`meshing_standard_service.for_reading`), what was foreseen
/// read again (Err, nothing written, when it changed), then `enqueue_reading`: the mark written, the reading queued
/// (`composition._enqueue_part_words`), and the card as `_view` draws it then. A mark the store refuses, arguments that
/// raise or a queue that refuses answer the card as it stands (`enqueue_reading` False), as Python does.
async fn read_kept(
    kept: Kept,
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<Value, Python> {
    let standard = meshing_standard(&p.organization_id).await;
    match answer_of(sid, sid_text).await? {
        Some(Answer::Kept(again)) if *again == kept => {}
        _ => return Err("the part changed since its kept notes were foreseen".into()),
    }
    let owner = if p.owner_id.is_empty() {
        kept.owner_id.clone()
    } else {
        p.owner_id.clone()
    };
    let mark = part_words_queue_rs::port::reading_mark(
        kept.key.clone(),
        json!(now()),
        kept.stored.clone(),
        kept.notes_only,
    );
    let mark = match mark {
        Ok(m) => m,
        Err(e) => return Ok(not_queued(sid_text, e, kept.ready)),
    };
    let object = format!("sessions/{sid_text}/geometry_check/{MATCHES}");
    let written = stored_json::dumps(&stored_json::from_port(mark));
    if let Err(e) = storage::put_bytes(&object, written.into_bytes(), OCTETS).await {
        return Ok(not_queued(sid_text, e, kept.ready));
    }
    let kwargs = part_words_queue_rs::port::part_words_kwargs(
        sid_text.to_owned(),
        kept.key.clone(),
        owner,
        kept.user_notes.clone(),
        kept.request_txt.clone(),
        standard,
    );
    let kwargs = match kwargs {
        Ok(Value::Object(k)) => k,
        Ok(_) => return Ok(not_queued(sid_text, "no dict".into(), kept.ready)),
        Err(e) => return Ok(not_queued(sid_text, e, kept.ready)),
    };
    let send = crate::queue::Send {
        task: READ_PART_WORDS,
        args: vec![],
        kwargs,
        task_id: Some(format!("part-words-{sid_text}-{}", kept.key)),
        soft_time_limit: Some(READ_SOFT_S),
        time_limit: Some(READ_HARD_S),
        countdown: None,
    };
    match crate::queue::apply_async(send).await {
        Ok(_) => Ok(kept.reading),
        Err(e) => Ok(not_queued(sid_text, e, kept.ready)),
    }
}

/// `plan_reply.count_owed` with no chat note, after counting: what was foreseen read again (Err, nothing written, when
/// it changed: Python's), then `part_matches.count_said` (a store that refuses it is logged: `count_owed` catches it).
async fn count_said(
    body: &Value,
    key: &Value,
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<(), Python> {
    match answer_of(sid, sid_text).await? {
        Some(Answer::CountSaid(b, k)) if b == *body && k == *key => {}
        _ => return Err("the part changed since its count line was foreseen".into()),
    }
    let said = json!({ "key": key, "at": now() });
    let object = format!("sessions/{sid_text}/geometry_check/{COUNT_SAID}");
    let written = stored_json::dumps(&stored_json::from_port(said));
    if let Err(e) = storage::put_bytes(&object, written.into_bytes(), OCTETS).await {
        eprintln!("plan reply: count line not said ({e}) - session={sid_text}");
    }
    Ok(())
}

/// `enqueue_reading`'s warning when nothing was queued; the card as it stands.
fn not_queued(sid: &str, why: String, ready: Value) -> Value {
    eprintln!("part matches: the reading was not queued ({why}) - session={sid}");
    ready
}

/// `meshing_standard_service.for_reading` (`for_dispatch`, `engines/meshing_standard.snapshot`): the organisation's
/// standard, None with no organisation, no standard, or one that could not be read. (The same read as
/// card_press/press_start.rs's `meshing_standard`, which is private to it.)
async fn meshing_standard(org: &str) -> Option<Value> {
    if org.is_empty() {
        return None;
    }
    let Some(Some(id)) = crate::validation::stdlib_uuid(org) else {
        return None;
    };
    let col = |e: sqlx::Error| e.to_string();
    let got: Result<Option<Value>, String> = async {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let row = sqlx::query(
            "SELECT text, reading::text AS reading, shell_elements, shell_elements_set, updated_by, updated_at \
             FROM organization_meshing_standards WHERE organization_meshing_standards.organization_id = $1",
        )
        .bind(id)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
        let Some(r) = row else { return Ok(None) };
        let text: String = r.try_get("text").map_err(col)?;
        let reading = match r.try_get::<Option<String>, _>("reading").map_err(col)? {
            None => Value::Null,
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes()).ok_or("reading: not JSON")?,
        };
        let shell: String = r.try_get("shell_elements").map_err(col)?;
        let shell_set: bool = r.try_get("shell_elements_set").map_err(col)?;
        let by: String = r.try_get("updated_by").map_err(col)?;
        let at: Option<chrono::DateTime<chrono::Utc>> = r.try_get("updated_at").map_err(col)?;
        // `snapshot(text, reading, updated_by=..., updated_at=_iso(row.updated_at) or "", ...)`
        let t = py_compat::strip(&text);
        let pick = py_compat::strip(&shell).to_lowercase();
        let tri = pick == "triangles";
        if t.is_empty() && !tri {
            return Ok(None);
        }
        let mut out = serde_json::Map::new();
        out.insert("text".into(), json!(t.chars().take(24000).collect::<String>()));
        if tri {
            out.insert("shell_elements".into(), json!("triangles"));
        } else if shell_set && pick == "quads" {
            out.insert("shell_elements".into(), json!("quads"));
            out.insert("shell_elements_set".into(), json!(true));
        }
        if let Some(m) = stored_json::dict(&reading)
            && m.get("arguments").is_some_and(Value::is_string)
            && m.get("key").is_some_and(truthy)
        {
            out.insert(
                "reading".into(),
                json!({"key": turn_rs::port::py_str(&m["key"])?, "arguments": m["arguments"]}),
            );
        }
        if !by.is_empty() {
            out.insert("updated_by".into(), json!(by));
        }
        if let Some(at) = at {
            use chrono::Timelike as _;
            let iso = if at.nanosecond() / 1000 == 0 {
                at.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
            } else {
                at.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
            };
            out.insert("updated_at".into(), json!(iso));
        }
        Ok(Some(Value::Object(out)))
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("geometry parts: the meshing standard could not be read ({e}) - read without it");
        None
    })
}

/// What one ask reads of the part.
#[derive(Clone)]
struct Part<'a> {
    sid: &'a str,
    session: &'a Session,
    request_txt: Value,
    user_notes: Value,
    mesh_engine: Value,
    check: Read,
    stored: Option<Value>,
    /// what `view` read on its way: the notes' key, whether there are no parts to tie the words to (NOTES_ONLY), and
    /// whether the stored reading is of the notes as they stand (`current`)
    noted: OnceLock<(String, bool, bool)>,
}

/// A port's error inside `part_matches.view`: the view is None (it catches everything).
fn soft<T>(got: Result<T, String>) -> Option<T> {
    got.ok()
}

impl Part<'_> {
    /// `part_matches._view(start=False)` past its owner guard: Ok(None) where it answers None or raises; Err where it
    /// calls what is not ported here.
    fn view(&self) -> Result<Option<Value>, Python> {
        macro_rules! or_none {
            ($e:expr) => {
                match soft($e) {
                    Some(v) => v,
                    None => return Ok(None),
                }
            };
        }
        let notes = or_none!(part_matches_notes_rs::port::notes_of(
            self.user_notes.clone(),
            self.request_txt.clone()
        ));
        let Some(text) = notes.as_str() else {
            return Err("notes that are no plain text".into());
        };
        if joined(text).is_empty() {
            return Ok(None);
        }
        let check = match &self.check {
            Read::Missing => Value::Null,
            Read::Value(v) => v.clone(),
            Read::Raises => return Ok(None),
        };
        let seen = or_none!(part_matches_notes_rs::port::parts_seen(Some(check.clone())));
        let (seen, notes_only) = match seen {
            Some(seen) => (seen, false),
            None => {
                let base = if truthy(&check) {
                    check.clone()
                } else {
                    json!({})
                };
                let status = or_none!(text_at(&base, "status"));
                if matches!(status.as_str(), "pending" | "scouted") {
                    return Ok(Some(json!({ "status": "waiting" })));
                }
                let route = or_none!(fea_check_rs::port::stage_route(
                    Some(base),
                    self.session.fields["messages"].clone(),
                    None
                ));
                if route != json!("flow") {
                    return Ok(None);
                }
                // NOTES_ONLY
                (json!({ "route": "cfd", "table": [] }), true)
            }
        };
        let table = or_none!(at(&seen, "table"));
        let key = or_none!(part_matches_notes_rs::port::key_of(notes.clone(), table));
        let stored = self.stored.clone();
        let was = stored.clone().unwrap_or_else(|| json!({}));
        let current = stored.is_some() && equal(&or_none!(at(&was, "key")), &key);
        if let Some(text) = key.as_str() {
            let _ = self.noted.set((text.to_owned(), notes_only, current));
        }
        // `lapsed = current and was["status"] == "reading" and time.time() - float(was.get("at") or 0) > ...`: computed
        // whatever `start` is, so a time `float()` refuses (or reads its own way: text, a long int) fails the view
        if current && equal(&or_none!(at(&was, "status")), &json!("reading")) {
            let when = or_none!(at(&was, "at"));
            if vocabulary_rs::port::truthy(&when)
                && !matches!(when, Value::Number(_) | Value::Bool(_))
            {
                return Err("a current reading's time that float() reads its own way".into());
            }
        }
        let finished = equal(&or_none!(at(&was, "status")), &json!("done"));
        let waits = if current && finished {
            let check = match &self.check {
                Read::Value(v) => Some(v.clone()),
                _ => None,
            };
            parts_poll_rs::port::waits_of(stored.clone(), check, now()).unwrap_or_default()
        } else {
            String::new()
        };
        let own = self.user_notes.clone();
        let done = current && stored.is_some() && finished;
        let reading = or_none!(part_matches_view_rs::port::shown_reading(
            current,
            stored.clone()
        ));
        let faced = match reading {
            None => None,
            Some(reading) => {
                let section = or_none!(part_matches_notes_rs::port::section_of(reading));
                let rows = or_none!(part_matches_rows_rs::port::rows_of(
                    section,
                    seen.clone(),
                    json!(self.sid)
                ));
                // with_faces: rows read from words sent with faces picked show those faces (mesh_requirements)
                or_none!(part_matches_faces_rs::port::with_faces(rows, own.clone()))
            }
        };
        let route = or_none!(text_at(&seen, "route"));
        let (asks, lines) = if done {
            let sec = or_none!(part_matches_notes_rs::port::reader_section(
                stored.clone(),
                json!(route)
            ));
            let here = or_none!(part_matches_asks_rs::port::mesh_kind(Some(check)));
            let asks = or_none!(part_matches_asks_rs::port::reader_asks(sec, route, here));
            let lines = or_none!(self.notes_lines(&was, &notes));
            (json!(asks), json!(lines))
        } else {
            (json!([]), json!([]))
        };
        Ok(soft(part_matches_view_rs::port::shown(
            own,
            seen,
            notes_only,
            stored,
            current,
            json!(waits),
            faced,
            asks,
            lines,
        )))
    }

    /// `part_matches.notes_lines(stored, notes=notes, facts=_acted_facts(session))`: the CFD reader's lines for a
    /// reading - engines/notes_acted.apply (notes-acted-rs) over its "notes" section, then
    /// engines/mesh_requirements.words (notes-said-rs).
    fn notes_lines(&self, stored: &Value, notes: &Value) -> Result<Vec<String>, String> {
        let sec = turn_rs::port::at_or(stored, "notes")?;
        if !is_mapping(&sec) {
            return Ok(Vec::new());
        }
        let sec = if truthy(notes) {
            let facts = self.acted_facts();
            notes_acted_rs::port::apply(Some(sec), turn_rs::port::py_str(notes)?, Some(facts))?
        } else {
            sec
        };
        notes_said_rs::port::words(Some(sec))
    }

    /// `part_matches._acted_facts(session)`: the engine the session meshes with (the gate's selection, else the
    /// session's own), its purpose and its plan, as engines/acted_facts.facts_of reads them; {} when any is no data.
    fn acted_facts(&self) -> Value {
        let read = || -> Result<Value, String> {
            let gate = &self.session.fields["intake_gate"];
            let gate = if truthy(gate) {
                gate.clone()
            } else {
                json!({})
            };
            let selection = at(&gate, "selection")?;
            let selection = if truthy(&selection) {
                selection
            } else {
                json!({})
            };
            let mut engine = at(&selection, "engine")?;
            if !truthy(&engine) {
                engine = self.mesh_engine.clone();
            }
            let engine = turn_rs::port::str_or_empty(&engine)?;
            let state = json!({
                "purpose": turn_rs::port::str_or_empty(&self.session.fields["purpose"])?,
                "request_txt": turn_rs::port::str_or_empty(&self.request_txt)?,
            });
            acted_facts_rs::port::facts_of(Some(state), engine)
        };
        read().unwrap_or_else(|_| json!({}))
    }

    /// `read_kept`'s plan for kept notes the card shows as "ready" (`ready`) with no reading of the notes as they stand:
    /// the card once the mark is written (`_view` reads the reading back: "reading"), and Err when the card left as it
    /// stands (nothing queued) would owe a reply or a count line (`answer_owed`, `count_owed` read with the mark
    /// written, and without it).
    async fn kept(
        &self,
        key: String,
        notes_only: bool,
        ready: Value,
        owner_id: String,
    ) -> Result<Kept, Python> {
        let mark = part_words_queue_rs::port::reading_mark(
            key.clone(),
            json!(now()),
            self.stored.clone(),
            notes_only,
        )
        .map_err(|e| format!("kept notes (read_kept) whose mark raises: {e}"))?;
        let marked = Part {
            stored: Some(mark),
            noted: OnceLock::new(),
            ..self.clone()
        };
        let reading = match marked.view()? {
            Some(v) if truthy(&v) => v,
            _ => ready.clone(), // (`finalize(...) or got`)
        };
        // (a count owed with nothing queued would be the stored reading's: in "ready" there is none, marked or not)
        for part in [self, &marked] {
            if part.nothing_owed().await? != Owed::Nothing {
                return Err(
                    "kept notes (read_kept) whose card left unread owes a count line".into(),
                );
            }
        }
        Ok(Kept {
            key,
            notes_only,
            stored: self.stored.clone(),
            user_notes: self.user_notes.clone(),
            request_txt: self.request_txt.clone(),
            owner_id,
            reading,
            ready,
        })
    }

    /// `plan_reply.answer_owed` and `plan_reply.count_owed` with nothing owed: Err when either would say something
    /// (or when `owed_note` raises: Python's 500).
    async fn nothing_owed(&self) -> Result<Owed, Python> {
        if !self.session.fields["job_id"].is_null() {
            return Ok(Owed::Nothing); // a run started: neither is owed
        }
        // owed_note: (session.intake_gate or {}).get("approval"), is_live, owed_note_of - outside every try
        let gate = &self.session.fields["intake_gate"];
        let approval = if !truthy(gate) {
            Value::Null
        } else if is_mapping(gate) {
            at(gate, "approval")?
        } else {
            return Err("an intake gate that is no dict".into());
        };
        if approval_rs::port::is_live_at(Some(approval), now())? {
            let note = parts_poll_rs::port::owed_note_of(
                self.session.fields["messages"].clone(),
                self.user_notes.clone(),
            )?;
            if note.is_some() {
                return Err("a reply owed (answer_owed)".into());
            }
        }
        // part_matches.count_owed (it catches everything: a read or a port that raises owes nothing)
        let check = match &self.check {
            Read::Missing => Value::Null,
            Read::Value(v) => v.clone(),
            Read::Raises => return Ok(Owed::Nothing),
        };
        let Ok(seen) = part_matches_notes_rs::port::parts_seen(Some(check)) else {
            return Ok(Owed::Nothing);
        };
        // (the notes are read only once the reading is done and costed; one that raises then owes nothing either)
        let Ok(notes) = part_matches_notes_rs::port::notes_of(
            self.user_notes.clone(),
            self.request_txt.clone(),
        ) else {
            return Ok(Owed::Nothing);
        };
        let Ok(Some(got)) = parts_poll_rs::port::cost_owed(seen, self.stored.clone(), notes) else {
            return Ok(Owed::Nothing);
        };
        let said = read_dict(self.sid, COUNT_SAID)
            .await?
            .unwrap_or_else(|| json!({}));
        let (Ok(said), Ok(key)) = (at(&said, "key"), at(&got, "key")) else {
            return Ok(Owed::Nothing);
        };
        if equal(&said, &key) {
            return Ok(Owed::Nothing);
        }
        // plan_reply.count_owed: the user's last chat note (`_last_chat_note`); with none, `count_due` says no, and the
        // reading is marked as said (`count_said`) with no line
        let notes = match &self.user_notes {
            Value::Null => Vec::new(),
            Value::Array(notes) => notes.clone(),
            _ => return Err("a count line owed (count_owed) over notes that are no list".into()),
        };
        let chat = notes.iter().any(|n| {
            is_mapping(n) && at(n, "source").is_ok_and(|s| equal(&s, &json!(SOURCE_CHAT)))
        });
        if chat {
            return Err("a count line owed (count_owed) after a chat note".into());
        }
        Ok(Owed::CountSaid(key))
    }
}

/// What `answer_owed` and `count_owed` do on a card that is not being read.
#[derive(PartialEq)]
enum Owed {
    /// nothing: no reply, no count line, nothing written
    Nothing,
    /// no line said, the reading's count marked as said (`part_matches.count_said`): no chat note to say it after
    CountSaid(Value),
}
