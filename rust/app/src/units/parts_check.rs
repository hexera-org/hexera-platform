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
//!   `part_cost_said.json`), no line;
//! - the count line owed after the user's last chat note (agent MM: `count_owed` past `_last_chat_note`, under its own
//!   lock per session in this process, what was foreseen read again under it): `card_sets_nothing` over the "Your
//!   model" card (units/model_card.rs: `model_spec.view`; a stale card read now, `reply_writer.read_card` ->
//!   `card_read.read_shared` -> `model_spec.read_now`, the said-kind and brief readers' model calls over
//!   rust/model-inference, the reading and its in-flight marker written beside the check), `count_due` (the approval,
//!   the note's turn, `costing_not_the_plan` over `reply_writer.model_plan`: `model_spec.plan_kinds` and
//!   `card_read.first_read_pending`), `plan_talk.mine` / `cost_mine` / `cost_line`; the line appended to the
//!   conversation under the row lock as `count_owed` appends it (read again: none when a reply is now owed or a run
//!   started; no tool's name in the kept message), then `count_said`, and `count_line` in the answer. Once the card's
//!   marker is written nothing is handed over: Python's own `except` clauses decide.
//!
//! - the reply owed to the user's last requirement (agent PP, units/owed_reply.rs: `plan_reply.answer_owed` - the
//!   requirement's reply or the question's answer, `plan_reply.say`, `reply_writer.write` with the look_up_mesh tool
//!   loop, the reply kept under the conversation's lock as `answer_owed` keeps it), then `count_owed` as it finds the
//!   part after it (`count_after_reply`); foreseen before counting, over the conversation as it would end on the reply
//!   too; what it leaves to Python is listed there. The check's own sizing the reply says (`fea_check.planned_sizes`:
//!   the check through its time box, the bodies' treatments, the kept plans) is units/sizes_said.rs's (agent AF).
//!
//! Python's, decided from reads before the request is counted (nothing written): a reply owed that owed_reply.rs
//! leaves to Python, a count line owed after a chat note whose words, card or line only Python reads (a card, marker or
//! parts model only `json.loads` reads; a part check that is a list; a word a port does not carry) or over notes that are no list, kept notes whose card left unread would owe either, an intake gate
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

use super::super::card_view;
use super::super::model_card;
use super::super::projects::{to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api;
use crate::storage::{self, ReadError};
use crate::stored_json;
use crate::validation::py_json::{self, Loaded};
use turn_rs::port::{at, equal, is_mapping, joined, text_at};
use vocabulary_rs::port::truthy;

/// The reply owed to the user's last requirement (`plan_reply.answer_owed`).
#[path = "owed_reply.rs"]
mod owed_reply;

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
        Answer::AfterNote(body, after) => {
            match count_after_note(&body, *after, &p, sid, &sid_text).await {
                Ok(body) => body,
                Err(why) => {
                    eprintln!("geometry parts: left to Python - session={sid_text}: {why}");
                    let mut again = Request::new(axum::body::Body::empty());
                    *again.method_mut() = method;
                    *again.uri_mut() = uri;
                    *again.headers_mut() = headers;
                    auth::give_back(given_back, plan_count).await;
                    return to_python(again).await;
                }
            }
        }
        Answer::Reply(body, owed) => match reply_then_count(&body, *owed, &p, sid, &sid_text).await
        {
            Ok(body) => body,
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
    /// the body, once the count line owed after the user's last chat note is said or marked as said (`count_owed`)
    AfterNote(Value, Box<AfterNote>),
    /// the body, once the reply owed to the user's last requirement is written and kept (`answer_owed`), then the count
    /// line as `count_owed` finds it after
    Reply(Value, Box<owed_reply::Owed>),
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
        fields: session.fields.clone(),
        request_txt: columns.request_txt,
        user_notes: columns.user_notes,
        mesh_engine: columns.mesh_engine,
        check,
        stored,
        noted: OnceLock::new(),
        owner_id: columns.owner_id.clone(),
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
    let body = match got.clone() {
        Some(g) if truthy(&g) => g,
        _ => json!({ "status": "none" }),
    };
    Ok(Some(match owed {
        Owed::Nothing => Answer::Body(body),
        Owed::CountSaid(key) => Answer::CountSaid(body, key),
        Owed::AfterNote(mut after) => {
            after.view.clone_from(&got);
            after.foresee().await?;
            Answer::AfterNote(body, after)
        }
        Owed::Reply => {
            let Some(owed) =
                owed_reply::foresee(&part.card_session(), &part.request_txt, &got).await?
            else {
                return Err("a reply owed that owed_note does not find".into());
            };
            // `count_owed` right after it, foreseen over the conversation ending on a reply (what only Python reads on
            // its way is found before anything is written)
            let mut after_reply = part.clone();
            after_reply.noted = OnceLock::new();
            let mut messages = turn_rs::port::items(&part.fields["messages"])?;
            messages.push(json!({"role": "assistant", "content": "Noted."}));
            after_reply.fields["messages"] = Value::Array(messages);
            if let Owed::AfterNote(mut after) = after_reply.nothing_owed().await? {
                after.view = after_reply.view()?;
                after.foresee().await?;
            }
            Answer::Reply(body, Box::new(owed))
        }
    }))
}

/// `answer_owed` after counting, under the conversation's lock (`plan_reply._LOCKS`): what was foreseen read again
/// (Err, nothing written, when it changed: Python's), the reply written and kept, then `count_owed` as it finds the
/// part after it; the body with `reply` and `count_line` when they were kept.
async fn reply_then_count(
    body: &Value,
    owed: owed_reply::Owed,
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<Value, Python> {
    let lock = count_lock(sid_text);
    let held = lock.lock().await;
    match answer_of(sid, sid_text).await? {
        Some(Answer::Reply(b, o)) if b == *body && *o == owed => {}
        _ => return Err("the part changed since its reply was foreseen".into()),
    }
    // (from here nothing is handed over: Python's own branches decide)
    let mut owed = owed;
    owed.user.clone_from(&p.owner_id);
    owed_reply::foresee_owner(&owed).await?;
    let reply = owed_reply::answer(&owed, p).await;
    drop(held);
    let count = count_after_reply(p, sid, sid_text).await;
    let mut out = body.clone();
    if let Value::Object(m) = &mut out {
        if !reply.is_empty() {
            let shown = engine_text_rs::port::without_tool_names(reply.clone()).unwrap_or(reply);
            m.insert("reply".into(), json!(shown));
        }
        if let Some(line) = count {
            m.insert("count_line".into(), json!(line));
        }
    }
    Ok(out)
}

/// `plan_reply.count_owed` after the reply, under the conversation's lock: the part read again (scoped to the caller),
/// the count owed found and said or marked as said; the line when it was kept. Nothing is handed over: what only
/// Python reads here (foreseen before counting) is taken as the exception `count_owed` catches.
async fn count_after_reply(p: &auth::Principal, sid: uuid::Uuid, sid_text: &str) -> Option<String> {
    let lock = count_lock(sid_text);
    let _held = lock.lock().await;
    let got: Result<Option<String>, String> = async {
        if !card_view::owned(p, sid).await? {
            return Ok(None);
        }
        let Some(session) = card_view::session_of(sid).await? else {
            return Ok(None);
        };
        let columns = notes_columns(sid).await?;
        let part = Part {
            sid: sid_text,
            fields: session.fields.clone(),
            request_txt: columns.request_txt,
            user_notes: columns.user_notes,
            mesh_engine: columns.mesh_engine,
            check: read(sid_text, "scout.json").await?,
            stored: read_dict(sid_text, MATCHES).await?,
            noted: OnceLock::new(),
            owner_id: columns.owner_id,
        };
        Ok(match part.nothing_owed().await? {
            Owed::AfterNote(mut after) => {
                after.view = part.view()?;
                after.foresee().await?;
                settle_count(&after, p, sid, sid_text).await
            }
            Owed::CountSaid(key) => {
                if let Err(e) = mark_said(sid_text, &key).await {
                    eprintln!("plan reply: count line not said ({e}) - session={sid_text}");
                }
                None
            }
            Owed::Nothing | Owed::Reply => None,
        })
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("plan reply: count line not said ({e}) - session={sid_text}");
        None
    })
}

/// `count_owed`'s end once what it reads is decided: nothing, the count marked as said, or the line kept in the
/// conversation (then marked as said); the line when it was kept.
async fn settle_count(
    after: &AfterNote,
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
) -> Option<String> {
    let said = match &after.outcome {
        Some(said) => said.clone(),
        None => after.read_and_decide().await,
    };
    let line = match said {
        Said::Nothing => return None,
        Said::Marked => {
            if let Err(e) = mark_said(sid_text, &after.key).await {
                eprintln!("plan reply: count line not said ({e}) - session={sid_text}");
            }
            return None;
        }
        Said::Line(line) => line,
    };
    match appended(p, sid, &line).await {
        Ok(true) => {}
        Ok(false) => return None,
        Err(e) => {
            eprintln!("plan reply: count line not said ({e}) - session={sid_text}");
            return None;
        }
    }
    if let Err(e) = mark_said(sid_text, &after.key).await {
        eprintln!("plan reply: count line not said ({e}) - session={sid_text}");
        return None;
    }
    eprintln!("plan reply: the count line said (NOTE-26) - session={sid_text}");
    Some(line)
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

/// What `count_owed` comes to after the user's last chat note: nothing said or written, the reading's count marked as
/// said with no line (`count_said`), or the line kept in the conversation and handed back (then marked as said).
#[derive(Clone, Debug, PartialEq)]
enum Said {
    Nothing,
    Marked,
    Line(String),
}

/// `plan_reply.count_owed` past `_last_chat_note`: what it reads, as foreseen before counting.
#[derive(Debug, PartialEq)]
struct AfterNote {
    /// the reading whose count is owed (`got["key"]`) and its cost (`got["cost"]`)
    key: Value,
    cost: Value,
    /// the user's last chat note
    note: Value,
    /// the session as `count_owed`'s `fresh` holds it
    session: model_card::CardSession,
    /// `part_matches.view(fresh, owner_id=...)` (None: it answers none)
    view: Option<Value>,
    /// the "Your model" card as it stands (`model_spec.view`)
    card: Value,
    /// what is said when the card has nothing to read now; None while it is stale (decided after its read)
    outcome: Option<Said>,
}

/// One lock per session for the count line in this process (`plan_reply._LOCKS`).
fn count_lock(sid: &str) -> std::sync::Arc<tokio::sync::Mutex<()>> {
    static LOCKS: OnceLock<
        std::sync::Mutex<HashMap<String, std::sync::Arc<tokio::sync::Mutex<()>>>>,
    > = OnceLock::new();
    let all = LOCKS.get_or_init(|| std::sync::Mutex::new(HashMap::new()));
    let mut all = all
        .lock()
        .unwrap_or_else(std::sync::PoisonError::into_inner);
    all.entry(sid.to_owned()).or_default().clone()
}

/// A step's outcome before counting: what only Python reads is its request.
fn python_of<T>(got: model_card::F<T>) -> Result<Result<T, String>, Python> {
    match got {
        Ok(v) => Ok(Ok(v)),
        Err(model_card::Fail::Raised(e)) => Ok(Err(e)),
        Err(model_card::Fail::Python(e)) => Err(e),
    }
}

impl AfterNote {
    /// `UN.said(note)`: the words of the note the count line would follow.
    fn said(&self) -> Result<String, String> {
        turn_rs::port::py_str(&user_notes_rs::port::said(self.note.clone())?)
    }

    /// Before counting: the card as it stands, and when it has nothing to read now the whole outcome (no write); when
    /// it is stale, whether Rust can make its read and the line after it (Err: Python's).
    async fn foresee(&mut self) -> Result<(), Python> {
        let Ok(said) = self.said() else {
            self.outcome = Some(Said::Nothing); // (count_owed's own except)
            return Ok(());
        };
        self.card = python_of(model_card::view(&self.session).await)?.map_err(|e| e.to_string())?;
        if text_at(&self.card, "status").unwrap_or_default() == "stale" {
            python_of(model_card::read_foreseen(&self.session).await)?
                .map_err(|e| format!("the card's read foreseen: {e}"))?;
            let _ = python_of(self.line().await)?;
            return Ok(());
        }
        let nothing = match python_of(model_card::sets_nothing(&self.card, &said))? {
            Ok(n) => n,
            Err(_) => {
                self.outcome = Some(Said::Nothing);
                return Ok(());
            }
        };
        self.outcome = Some(match nothing {
            None => Said::Nothing,
            Some(true) => Said::Marked,
            Some(false) => match python_of(self.due().await)? {
                Ok(false) | Err(_) => Said::Marked,
                Ok(true) => match python_of(self.line().await)? {
                    Ok(Some(line)) => Said::Line(line),
                    Ok(None) => Said::Marked,
                    Err(_) => Said::Nothing,
                },
            },
        });
        Ok(())
    }

    /// After counting, when the card was stale: its read (`card_sets_nothing` -> `read_card`, the model's calls and the
    /// writes they make), then the rest of `count_owed` as Python decides it (nothing is handed over any more).
    async fn read_and_decide(&self) -> Said {
        let Ok(said) = self.said() else {
            return Said::Nothing;
        };
        let nothing = match model_card::card_sets_nothing(&self.session, &said).await {
            Ok(n) => n,
            Err(e) => {
                eprintln!(
                    "plan reply: count line not said ({e:?}) - session={}",
                    self.session.id
                );
                return Said::Nothing;
            }
        };
        match nothing {
            None => Said::Nothing,
            Some(true) => Said::Marked,
            Some(false) => match self.due().await {
                Ok(true) => match self.line().await {
                    Ok(Some(line)) => Said::Line(line),
                    Ok(None) => Said::Marked,
                    Err(e) => {
                        eprintln!(
                            "plan reply: count line not said ({e:?}) - session={}",
                            self.session.id
                        );
                        Said::Nothing
                    }
                },
                _ => Said::Marked,
            },
        }
    }

    /// `plan_reply.count_due(fresh, note, view)`: the user's newest message is the note, the plan awaits Proceed, and
    /// the costing is the plan (`costing_not_the_plan` reads the "Your model" card's plan). Any exception: no.
    async fn due(&self) -> model_card::F<bool> {
        let s = &self.session;
        let quick = || -> Result<bool, String> {
            if !s.job_id.is_null() {
                return Ok(false);
            }
            let approval = turn_rs::port::at_or(&s.intake_gate, "approval")?;
            if !is_mapping(&approval)
                || !equal(&at(&approval, "status")?, &json!("awaiting_confirmation"))
            {
                return Ok(false);
            }
            let turn = at(&self.note, "turn")?;
            let turn = if truthy(&turn) {
                turn_rs::port::py_int(&turn)?
            } else {
                num_bigint::BigInt::from(-1)
            };
            // `list(session.messages or [])`
            let messages = if truthy(&s.messages) {
                json!(
                    turn_rs::port::dicts::iterate(&s.messages).ok_or_else(|| format!(
                        "TypeError: '{}' object is not iterable",
                        ground_plane_rs::port::type_name(&s.messages)
                    ))?
                )
            } else {
                json!([])
            };
            Ok(turn == num_bigint::BigInt::from(parts_poll_rs::port::own_turns(messages)?))
        };
        match quick() {
            Ok(true) => {}
            Ok(false) | Err(_) => return Ok(false),
        }
        match model_card::costing_not_the_plan(s, self.view.as_ref()).await {
            Ok(not_plan) => Ok(!not_plan),
            Err(model_card::Fail::Raised(_)) => Ok(false),
            Err(f) => Err(f),
        }
    }

    /// The count line for the note: `PT.mine`'s rows, `cost_mine` when the view's cost is the one owed, the number the
    /// user typed, `cost_line`; None when the move is not worth saying. Raised where count_owed's `except` catches.
    async fn line(&self) -> model_card::F<Option<String>> {
        let port = |e: String| {
            if e.contains("is not read by this port") {
                model_card::Fail::Python(e)
            } else {
                model_card::Fail::Raised(e)
            }
        };
        let view = self.view.clone().filter(truthy);
        let nid = if truthy(&self.note) {
            let id = part_matches_notes_rs::port::note_id(
                self.session.user_notes.clone(),
                self.note.clone(),
            )
            .map_err(port)?;
            turn_rs::port::py_str(&id).map_err(port)?
        } else {
            String::new()
        };
        let rows = match &view {
            Some(v) if truthy(&self.note) => {
                let mine = plan_talk_rs::port::mine(self.note.clone(), Some(v.clone()), nid)
                    .map_err(port)?;
                match turn_rs::port::dicts::marker(&mine) {
                    Some(("$tuple", Value::Array(p))) => p.first().cloned().unwrap_or_default(),
                    _ => Value::Null,
                }
            }
            _ => json!([]),
        };
        let cost = match &view {
            Some(v) if equal(&at(v, "cost").map_err(port)?, &self.cost) => {
                plan_talk_rs::port::cost_mine(Some(v.clone()), rows.clone()).map_err(port)?
            }
            _ => None,
        };
        let Some(cost) = cost.filter(truthy) else {
            return Ok(None);
        };
        let mut typed = String::new();
        for r in turn_rs::port::items(&rows).map_err(port)? {
            let count = at(&r, "count").map_err(port)?;
            if truthy(&count) {
                typed = text_at(&count, "typed").map_err(port)?;
                break;
            }
        }
        plan_talk_rs::port::cost_line(cost, typed)
            .map(Some)
            .map_err(port)
    }
}

/// `plan_reply.owed_note(session)`: the requirement a reply is still owed to (Err where it raises).
fn owed_note(s: &model_card::CardSession) -> Result<Option<Value>, String> {
    if !s.job_id.is_null() {
        return Ok(None);
    }
    let approval = if !truthy(&s.intake_gate) {
        Value::Null
    } else if is_mapping(&s.intake_gate) {
        at(&s.intake_gate, "approval")?
    } else {
        return Err("AttributeError: the intake gate is no dict".into());
    };
    if !approval_rs::port::is_live_at(Some(approval), now())? {
        return Ok(None);
    }
    parts_poll_rs::port::owed_note_of(s.messages.clone(), s.user_notes.clone())
}

/// `count_owed`'s last write: the session read again (`get_for_owner`); unless it went, a reply is now owed or a run
/// started, the line appended (`append_message`: no tool's name) and committed. Ok(false) when nothing was written.
async fn appended(p: &auth::Principal, sid: uuid::Uuid, line: &str) -> Result<bool, String> {
    if !card_view::owned(p, sid).await? {
        return Ok(false);
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let row = sqlx::query(
        "SELECT messages::text AS messages, intake_gate::text AS intake_gate, user_notes::text AS user_notes, \
         job_id, owner_id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(row) = row else { return Ok(false) };
    let again = model_card::CardSession::of_row(sid, &row)?;
    if owed_note(&again)?.is_some() || !again.job_id.is_null() {
        return Ok(false);
    }
    let kept = engine_text_rs::port::without_tool_names(line.to_owned())?;
    let mut messages = if truthy(&again.messages) {
        turn_rs::port::dicts::iterate(&again.messages)
            .ok_or("TypeError: the session's messages are not iterable")?
    } else {
        Vec::new()
    };
    messages.push(json!({"role": "assistant", "content": kept}));
    let written = stored_json::dumps(&stored_json::from_port(Value::Array(messages)));
    sqlx::query(
        "UPDATE chat_sessions SET messages = $2::jsonb, updated_at = now() WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .bind(written)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(true)
}

/// `part_matches.count_said(sid, key)`.
async fn mark_said(sid_text: &str, key: &Value) -> Result<(), String> {
    let said = json!({ "key": key, "at": now() });
    let object = format!("sessions/{sid_text}/geometry_check/{COUNT_SAID}");
    let written = stored_json::dumps(&stored_json::from_port(said));
    storage::put_bytes(&object, written.into_bytes(), OCTETS).await
}

/// `plan_reply.count_owed` after the user's last chat note, once counted: what was foreseen read again (Err, nothing
/// written, when it changed: Python's), then under the count's lock the card's read when it is stale and the rest of
/// `count_owed`; the body with `count_line` when the line was kept.
async fn count_after_note(
    body: &Value,
    after: AfterNote,
    p: &auth::Principal,
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<Value, Python> {
    // `count_owed` takes the session's lock first and reads everything again under it: a poll that waited on another
    // finds the count said meanwhile (`part_cost_said.json`), which no longer matches what was foreseen (Python's)
    let lock = count_lock(sid_text);
    let _held = lock.lock().await;
    match answer_of(sid, sid_text).await? {
        Some(Answer::AfterNote(b, a)) if b == *body && *a == after => {}
        _ => return Err("the part changed since its count line was foreseen".into()),
    }
    // (from here nothing is handed over: Python's own branches decide)
    let mut out = body.clone();
    if let Some(line) = settle_count(&after, p, sid, sid_text).await
        && let Value::Object(m) = &mut out
    {
        m.insert("count_line".into(), json!(line));
    }
    Ok(out)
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

/// `part_matches.view(session)` for another unit (the plan card a reload draws, chat_history.rs `_brief`): the card's
/// view drawn as this poll draws it, from the session's row, the stored check and the stored reading; it starts no
/// reading. Ok(None) where it answers None; Err where only Python draws it.
pub(in crate::units) async fn view_of(
    session: &card_view::Session,
    sid: uuid::Uuid,
    sid_text: &str,
) -> Result<Option<Value>, Python> {
    let columns = notes_columns(sid).await?;
    let check = read(sid_text, "scout.json").await?;
    let stored = read_dict(sid_text, MATCHES).await?;
    let part = Part {
        sid: sid_text,
        fields: session.fields.clone(),
        request_txt: columns.request_txt,
        user_notes: columns.user_notes,
        mesh_engine: columns.mesh_engine,
        check,
        stored,
        noted: OnceLock::new(),
        owner_id: columns.owner_id,
    };
    part.view()
}

/// What one ask reads of the part.
#[derive(Clone)]
struct Part<'a> {
    sid: &'a str,
    /// the session's columns as `card_view::session_of` reads them (`engineer_chat.session_fields`)
    fields: Value,
    request_txt: Value,
    user_notes: Value,
    mesh_engine: Value,
    check: Read,
    stored: Option<Value>,
    /// what `view` read on its way: the notes' key, whether there are no parts to tie the words to (NOTES_ONLY), and
    /// whether the stored reading is of the notes as they stand (`current`)
    noted: OnceLock<(String, bool, bool)>,
    /// the session's owner (`session.owner_id`: whose words the card's reading is made for)
    owner_id: String,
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
                    self.fields["messages"].clone(),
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
            let gate = &self.fields["intake_gate"];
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
                "purpose": turn_rs::port::str_or_empty(&self.fields["purpose"])?,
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

    /// The session as `plan_reply` holds it (the card's columns).
    fn card_session(&self) -> model_card::CardSession {
        model_card::CardSession {
            id: self.sid.to_owned(),
            messages: self.fields["messages"].clone(),
            user_notes: self.user_notes.clone(),
            intake_gate: self.fields["intake_gate"].clone(),
            job_id: self.fields["job_id"].clone(),
            owner_id: self.owner_id.clone(),
        }
    }

    /// `plan_reply.answer_owed` and `plan_reply.count_owed` with nothing owed: Err when either would say something
    /// (or when `owed_note` raises: Python's 500).
    async fn nothing_owed(&self) -> Result<Owed, Python> {
        if !self.fields["job_id"].is_null() {
            return Ok(Owed::Nothing); // a run started: neither is owed
        }
        // owed_note: (session.intake_gate or {}).get("approval"), is_live, owed_note_of - outside every try
        let gate = &self.fields["intake_gate"];
        let approval = if !truthy(gate) {
            Value::Null
        } else if is_mapping(gate) {
            at(gate, "approval")?
        } else {
            return Err("an intake gate that is no dict".into());
        };
        if approval_rs::port::is_live_at(Some(approval), now())? {
            let note = parts_poll_rs::port::owed_note_of(
                self.fields["messages"].clone(),
                self.user_notes.clone(),
            )?;
            if note.is_some() {
                return Ok(Owed::Reply);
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
        let chat: Vec<&Value> = notes
            .iter()
            .filter(|n| {
                is_mapping(n) && at(n, "source").is_ok_and(|s| equal(&s, &json!(SOURCE_CHAT)))
            })
            .collect();
        if chat.is_empty() {
            return Ok(Owed::CountSaid(key));
        }
        // `max(notes, key=lambda n: int(n.get("turn") or 0))` (the first of the highest); a turn int() refuses is
        // count_owed's own exception: nothing said, nothing written
        let mut last: Option<(num_bigint::BigInt, &Value)> = None;
        for n in chat {
            let turn = match at(n, "turn") {
                Ok(t) if truthy(&t) => match turn_rs::port::py_int(&t) {
                    Ok(t) => t,
                    Err(_) => return Ok(Owed::Nothing),
                },
                Ok(_) => num_bigint::BigInt::from(0),
                Err(_) => return Ok(Owed::Nothing),
            };
            if last.as_ref().is_none_or(|(best, _)| turn > *best) {
                last = Some((turn, n));
            }
        }
        let Some((_, note)) = last else {
            return Ok(Owed::CountSaid(key));
        };
        let cost = at(&got, "cost").unwrap_or_default();
        let session = self.card_session();
        Ok(Owed::AfterNote(Box::new(AfterNote {
            key,
            cost,
            note: (*note).clone(),
            session,
            view: None,
            card: Value::Null,
            outcome: None,
        })))
    }
}

/// What `answer_owed` and `count_owed` do on a card that is not being read.
#[derive(PartialEq)]
enum Owed {
    /// nothing: no reply, no count line, nothing written
    Nothing,
    /// no line said, the reading's count marked as said (`part_matches.count_said`): no chat note to say it after
    CountSaid(Value),
    /// the count line owed after the user's last chat note (`count_owed` past `_last_chat_note`)
    AfterNote(Box<AfterNote>),
    /// a reply owed to the user's last requirement (`answer_owed`)
    Reply,
}
