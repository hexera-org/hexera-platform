//! `POST /api/v1/chat/message` on a part no Opus path owns (the kept routes: shells, shell + solid, 2D plane stress and
//! flow, drawings, ECXML thermal; agents/intake), typed words (no faces, no attachments), meeting a run still going:
//! `_chat_turn` -> `msg.accept` (the message appended under the row lock; `_last_run` live: `already_dispatched` with
//! `STILL_RUNNING_REPLY`) -> `_opus_turn` (None: not Opus's) -> `_while_running_reply` (the session and the run as its
//! owner sees them, `run_facts`) -> `reply_writer.while_running` -> `reply_writer.write` (the note made whole: the part
//! check's state, the app's own facts, the bodies' names; the chat writer asked through rust/model-inference's
//! `call_chat_model`, "ChatReply", 25 s then 15 s; the truth check and its one correction; the authority's line when
//! the model gives nothing), then the reply with the part's live card (`chat_message`: `without_lead`,
//! `card_press.current` on a kept part, `_waits`). The reply is not kept in the conversation (as in Python).
//!
//! The decisions are ports: reply-reads-rs (agents/intake/reply_reads.py: the running note, the app's facts, the
//! bodies' names, the one-body facts of a check with no parts table, the run's state), reply-note-rs (`wants_views`,
//! `with_part_names`, `messages_for`), reply-plan-rs (`part_check_of`, `one_story`), reply-guard-rs (`check`,
//! `leaks`, `without_internal`), part-matches-notes-rs (`parts_seen`), card-view-rs through card_view.rs
//! (`kept_reads_only`, `kept_current`); this file reads, writes and asks.
//!
//! Everything else is Python's, foreseen before counting from reads only (`fit`): the model layer not installed; a
//! session not the caller's own in scope; turns nobody typed that ended (their replies are kept first); no run going,
//! or a run Python's reads raise on; a date the ORM cannot hold on the session, its upload, the run or its artifacts
//! (`accept` raises); a part Opus owns (opus_turn.rs) or whose owner is not read as data; a card whose `sync_plan`
//! writes now or would by the time the card is read after the reply (`CARD_AHEAD_S`: a starting card's window closing),
//! or whose records only Python reads; a model spec record (`parts_as_set` reads the user's model:
//! the treatments, the spec); a parts table or a parts model (`model_spec.facts_of`'s measured bodies, boxes and holes);
//! words that want the part's views (`with_part_seen` / `part_views`: pictures and the vision look); a check record
//! only Python reads. The same reads are made again under the row lock (`accept`); when the row differs, nothing is
//! written: the count is given back and Python answers.
//! Race-only differences: the store records the note is made from are read before the lock (Python reads them while
//! writing the reply), and the card is read without `sync_plan` when a plan changed between the two. Timing-only: the
//! note's `seconds_this_message_has_waited` is read on each side's own clock from when the message reached the app
//! (rounded seconds: a Python slower by half a second says 1 where Rust says 0); the 25 s / 15 s caps on the model's
//! two tries are not reached by the live check (the route's own 2 s attempts end first there).

use model_inference::router::RoundRequest;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::card_view::{self, Session, card_press};
use super::opus_turn::{Stored, stored, unasked_done};
use crate::auth::Principal;
use crate::stored_json;

type R<T> = Result<T, String>;

/// `message.STILL_RUNNING_REPLY` (with `final_result.GO_AGAIN`): the authority's own line, the reply's fallback.
const STILL_RUNNING_REPLY: &str = concat!(
    "The mesh is still being made; its progress shows here, and nothing in this run can change now. Once it ",
    "finishes: ",
    "To go again, say so in this chat, with anything to change first; the new run starts when you press ",
    "Proceed on its card.",
    " To mesh a different file, start a new session."
);
/// `reply_writer.TIMEOUT_S`, `RETRY_TIMEOUT_S`, `MODEL_NAME`.
const TIMEOUT_S: f64 = 25.0;
const RETRY_TIMEOUT_S: f64 = 15.0;
const MODEL_NAME: &str = "ChatReply";
/// How long after the foresight the card may be read (`_live_card` after the reply): the two model tries' caps and a
/// margin for the reads around them. A starting card's window that would close by then is Python's (`sync_plan` would
/// take the card back when it reads it).
const CARD_AHEAD_S: f64 = TIMEOUT_S + RETRY_TIMEOUT_S + 50.0;

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `geometry_check.check_object_key`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

/// What the note is made from, read before counting.
struct Reads {
    /// `read_check`: the stored check, None when there is none or it cannot be read (`about_this_app` then says
    /// nothing of the part)
    check: Option<Value>,
    /// `part_names`: each body's id and the name the user sees
    names: Value,
}

/// What `fit` found: the session with the message appended, the run going and what the note is made from.
struct Fit {
    session: Session,
    run: uuid::Uuid,
    reads: Reads,
}

/// The session's columns with `content` appended as `accept` appends it (`{"role": "user", "content": ..., **extra}`);
/// None when its messages are neither a list nor empty.
fn with_message(
    mut session: Session,
    content: &str,
    extra: &Map<String, Value>,
) -> Option<Session> {
    let mut messages = match session.fields["messages"].take() {
        Value::Null => Vec::new(),
        Value::Array(m) => m,
        _ => return None,
    };
    let mut said = Map::new();
    said.insert("role".into(), json!("user"));
    said.insert("content".into(), json!(content));
    said.extend(extra.clone());
    messages.push(Value::Object(said));
    session.fields["messages"] = Value::Array(messages);
    Some(session)
}

/// `accept`'s own check: the row's owner is the caller.
async fn owner_is(sid: uuid::Uuid, owner: &str) -> R<bool> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let got: Option<String> =
        sqlx::query_scalar("SELECT owner_id FROM chat_sessions WHERE id = $1")
            .bind(sid)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
    Ok(got.as_deref() == Some(owner))
}

/// `part_names` over the check as read: `model_spec._facts` -> `facts_of(check, None)`; a parts table is Python's (None
/// here), any failure is {} (`part_names`' own `except`).
fn names_of_check(check: &Stored) -> Option<Value> {
    let got = match check {
        Stored::Got(v) => Some(v.clone()),
        // (no check: `facts_of(None)` gives no body; a check `read_check` raises on: `part_names`' except)
        Stored::Missing | Stored::Failed => return Some(json!({})),
    };
    match part_matches_notes_rs::port::parts_seen(got.clone()) {
        Err(_) => Some(json!({})),
        Ok(Some(_)) => None,
        Ok(None) => Some(match reply_reads_rs::port::proposal_facts(got) {
            Ok(Some(facts)) => reply_reads_rs::port::names_of(facts).unwrap_or_else(|_| json!({})),
            _ => json!({}),
        }),
    }
}

/// Every condition of the slice, read now, or None when the message is Python's. Reads only.
async fn fit(p: &Principal, sid: uuid::Uuid, sid_text: &str, content: &str) -> R<Option<Fit>> {
    if !crate::models::ready() || content.contains('\0') {
        return Ok(None);
    }
    if !card_view::owned(p, sid).await? || !owner_is(sid, &p.owner_id).await? {
        return Ok(None);
    }
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    // (the ended turns' replies are kept before the message: Python's)
    if vocabulary_rs::port::truthy(&unasked_done(sid_text).await?) {
        return Ok(None);
    }
    let extra = match user_notes_rs::port::carried(json!({"attachments": [], "faces": []})) {
        Ok(Value::Object(extra)) => extra,
        _ => return Ok(None),
    };
    let Some(session) = with_message(session, content, &extra) else {
        return Ok(None);
    };
    // `_last_run`: a run, still going
    let job = session.job_id.map(|j| j.hyphenated().to_string());
    let Ok(Some(id)) = card_press::last_run(
        job,
        &session.fields["messages"],
        &session.fields["intake_gate"],
    ) else {
        return Ok(None);
    };
    let Ok(run) = uuid::Uuid::parse_str(&id) else {
        return Ok(None);
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    let live = card_press::live(&mut tx, &id).await?;
    // a date the ORM cannot hold on the session, its upload, the run or its artifacts: `accept` raises reading them
    let dates_out: bool = sqlx::query_scalar(&format!(
        "SELECT ({} OR {} OR {}) OR COALESCE((SELECT {} FROM simulation_jobs WHERE simulation_jobs.id = $2), false) \
         FROM chat_sessions WHERE chat_sessions.id = $1",
        super::super::trace_policy::date_out("chat_sessions.created_at"),
        super::super::trace_policy::date_out("chat_sessions.updated_at"),
        super::super::trace_policy::source_dates_out("chat_sessions"),
        super::super::trace_policy::job_dates_out()
    ))
    .bind(sid)
    .bind(run)
    .fetch_one(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    tx.rollback().await.map_err(|e| e.to_string())?;
    if live != Some(true) || dates_out {
        return Ok(None);
    }
    // `_opus_turn`: not Opus's part
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(false)
        || !card_view::kept_reads_only(&session, sid_text, CARD_AHEAD_S).await?
    {
        return Ok(None);
    }
    // `parts_as_set`: no model spec record that says anything (`model_spec.load`: any failure or no dict is {})
    if let Stored::Got(v) = stored(&check_key(sid_text, "model_spec.json")).await?
        && stored_json::dict(&v).is_some_and(|m| !m.is_empty())
    {
        return Ok(None);
    }
    // `part_matches.model_bytes`: no parts model (`facts_of` reads its boxes and spots)
    if crate::storage::read_object(&check_key(sid_text, "parts/model.json"))
        .await
        .is_ok()
    {
        return Ok(None);
    }
    let check = stored(&check_key(sid_text, "scout.json")).await?;
    let Some(names) = names_of_check(&check) else {
        return Ok(None);
    };
    // words that want the part's views: the look at its pictures and the renders (Python's)
    match reply_note_rs::port::wants_views(
        content.to_owned(),
        Some(session.fields["messages"].clone()),
    ) {
        Ok(false) => {}
        _ => return Ok(None),
    }
    let check = match check {
        Stored::Got(v) => Some(v),
        Stored::Missing | Stored::Failed => None,
    };
    Ok(Some(Fit {
        session,
        run,
        reads: Reads { check, names },
    }))
}

/// Before counting: whether the message is this slice's (reads only).
pub(super) async fn foresee(p: &Principal, sid: uuid::Uuid, content: &str) -> R<bool> {
    let sid_text = sid.hyphenated().to_string();
    Ok(fit(p, sid, &sid_text, content).await?.is_some())
}

/// The session's columns every condition reads, as one digest: the same digest under the row lock means the row the
/// conditions were read from is the row locked.
const ROW_DIGEST: &str = "SELECT md5(ROW(owner_id, organization_id, job_id, purpose, dimensionality, input_kind, \
     messages, intake_gate, intake_patches, user_notes, geometry_source_id, geometry_interpretation_id)::text) \
     FROM chat_sessions WHERE id = $1";

/// `msg.accept` on this slice: the conditions read again (the row's digest taken first), then under the row lock the
/// row compared with the one they were read from and the run read again (still going); the message appended (with
/// `updated_at`) and committed (`already_dispatched`). None, with nothing written, when the message is Python's.
async fn accept(p: &Principal, sid: uuid::Uuid, sid_text: &str, content: &str) -> R<Option<Fit>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let read: Option<String> = sqlx::query_scalar(ROW_DIGEST)
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
    let Ok(Some(fit)) = fit(p, sid, sid_text, content).await else {
        return Ok(None);
    };
    let mut tx = pool.begin().await.map_err(col)?;
    let locked: Option<String> = sqlx::query_scalar(&format!("{ROW_DIGEST} FOR UPDATE"))
        .bind(sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
    if locked.is_none() || locked != read {
        return Ok(None);
    }
    if card_press::live(&mut tx, &fit.run.hyphenated().to_string()).await? != Some(true) {
        return Ok(None);
    }
    let written = stored_json::dumps(&stored_json::from_port(
        fit.session.fields["messages"].clone(),
    ));
    sqlx::query(
        "UPDATE chat_sessions SET messages = $2::jsonb, updated_at = now() WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .bind(written)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(Some(fit))
}

/// The turn after counting. None, with nothing written, when the reads under the row lock found the message is
/// Python's after all; else the answer's body. `at`: when the message reached the app (`reply_writer.MESSAGE_AT`).
pub(super) async fn turn(
    p: &Principal,
    sid: uuid::Uuid,
    content: &str,
    at: f64,
) -> R<Option<Value>> {
    let sid_text = sid.hyphenated().to_string();
    let Some(fit) = accept(p, sid, &sid_text, content).await? else {
        return Ok(None);
    };
    // `_while_running_reply`: the conversation (the caller's session read again) and the run as its owner sees it
    let held = match card_view::owned(p, sid).await {
        Ok(true) => card_view::session_of(sid).await.ok().flatten(),
        _ => None,
    };
    let conversation = match held.as_ref().map(|s| &s.fields["messages"]) {
        Some(Value::Array(m)) => Value::Array(m.clone()),
        _ => json!([]),
    };
    let run = run_facts(p, fit.run).await;
    let reply = while_running(
        &conversation,
        content,
        &sid_text,
        &p.owner_id,
        &run,
        at,
        &fit.reads,
    )
    .await;
    Ok(Some(answered(p, sid, &sid_text, &reply, fit.run).await))
}

/// `RW.run_facts(await owned_run(db, job_id, owner_id, organization_id=...))`: {} when the run is not the caller's in
/// scope, or when reading it raises (`_while_running_reply`'s `except`: a date the model cannot hold).
async fn run_facts(p: &Principal, run: uuid::Uuid) -> Value {
    let got: R<Value> = async {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let (where_, arg) = super::super::projects::scope("simulation_jobs", p);
        let row = sqlx::query(&format!(
            "SELECT simulation_jobs.status::text AS status, simulation_jobs.started_at, simulation_jobs.created_at, \
             simulation_jobs.current_attempt, {} AS dates_out FROM simulation_jobs \
             WHERE simulation_jobs.id = $2 AND {where_}",
            super::super::trace_policy::job_dates_out()
        ))
        .bind(arg)
        .bind(run)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
        // (times as microseconds from 1970-01-01 UTC, as `run_facts_data` takes them)
        let us = |t: chrono::DateTime<chrono::Utc>| t.timestamp_micros();
        let job = match row {
            None => Value::Null,
            Some(r) => {
                let col = |e: sqlx::Error| e.to_string();
                if r.try_get::<bool, _>("dates_out").map_err(col)? {
                    return Err("OverflowError: date value out of range".into());
                }
                let t = |name: &str| -> R<Value> {
                    Ok(r.try_get::<Option<chrono::DateTime<chrono::Utc>>, _>(name)
                        .map_err(col)?
                        .map_or(Value::Null, |t| json!(us(t))))
                };
                json!({
                    "status": r.try_get::<Option<String>, _>("status").map_err(col)?,
                    "started_at": t("started_at")?,
                    "created_at": t("created_at")?,
                    "current_attempt": r.try_get::<Option<i32>, _>("current_attempt").map_err(col)?,
                })
            }
        };
        reply_reads_rs::port::run_facts_data(Some(job).filter(|j| !j.is_null()), json!(us(chrono::Utc::now())))
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("chat: the run was not read for the reply: {e}");
        json!({})
    })
}

/// `reply_writer.while_running`: the running note written by the model, else the authority's line.
async fn while_running(
    conversation: &Value,
    text: &str,
    sid: &str,
    user: &str,
    run: &Value,
    at: f64,
    reads: &Reads,
) -> String {
    let plain = STILL_RUNNING_REPLY.to_owned();
    let run = Some(run.clone()).filter(vocabulary_rs::port::truthy);
    let Ok(b) = reply_reads_rs::port::running_note(text.to_owned(), run) else {
        return plain;
    };
    match write(b, conversation, &plain, sid, user, at, reads).await {
        Ok(said) => said,
        Err(e) => {
            eprintln!("chat reply: the running reply fell back ({e}) - session={sid}");
            plain
        }
    }
}

/// `reply_writer.write` for a turn whose words want no views: the note made whole, the model asked (a correction asked
/// once when the truth check names a miss), `fallback` when it gives nothing. Err where Python's `write` raises (its
/// caller then says its own line).
async fn write(
    b: Value,
    conversation: &Value,
    fallback: &str,
    sid: &str,
    user: &str,
    at: f64,
    reads: &Reads,
) -> R<String> {
    // `with_part_check`: no treatments set (`parts_as_set` is None here); what the part check settled, when said
    let mut b = b;
    if let Ok(Some(settled)) = reply_plan_rs::port::part_check_of(conversation.clone(), None)
        && vocabulary_rs::port::truthy(&settled)
        && let Some(m) = b.as_object_mut()
    {
        let mut part = match m.get("part") {
            Some(Value::Object(p)) => p.clone(),
            _ => Map::new(),
        };
        part.insert("part_check".into(), settled);
        m.insert("part".into(), Value::Object(part));
    }
    let mut b = reply_plan_rs::port::one_story(b)?;
    let about = reply_reads_rs::port::about_of(
        reads.check.clone().unwrap_or_default(),
        Some(at).filter(|t| *t != 0.0),
        now(),
    )?;
    b.as_object_mut()
        .ok_or("TypeError: 'one_story' gave no dict")?
        .insert("about_this_app".into(), about);
    let b = reply_note_rs::port::with_part_names(b, reads.names.clone())?;
    // (`with_part_seen` and `part_views` give nothing: the words want no views)
    let mut msgs =
        reply_note_rs::port::messages_for(b.clone(), Some(conversation.clone()), Some(Vec::new()))?;
    let miss = |raw: &str| {
        reply_guard_rs::port::check(raw.to_owned(), b.clone(), Some(conversation.clone()))
    };
    for (attempt, cap) in [(1, TIMEOUT_S), (2, RETRY_TIMEOUT_S)] {
        let asked = tokio::time::timeout(
            std::time::Duration::from_secs_f64(cap),
            ask(msgs.clone(), sid, user),
        )
        .await;
        let raw = match asked {
            Ok(Ok(raw)) => py_compat::strip(&raw).to_owned(),
            Ok(Err(why)) => {
                eprintln!("chat reply: no answer ({why}) - session={sid}");
                break;
            }
            Err(_) => {
                eprintln!("chat reply: no answer (TimeoutError) - session={sid}");
                break;
            }
        };
        let why = miss(&raw)?;
        if raw.is_empty() {
            continue;
        }
        if attempt == 2 && !reply_guard_rs::port::leaks(raw.clone())?.is_empty() {
            break;
        }
        if why.is_empty() || attempt == 2 {
            return Ok(raw);
        }
        msgs.push(json!({"role": "assistant", "content": raw}));
        msgs.push(json!({"role": "user", "content": format!(
            "One thing in that reply isn't true: {why}. Please write your reply again with that corrected."
        )}));
    }
    let said = fallback.to_owned();
    Ok(if reply_guard_rs::port::leaks(said.clone())?.is_empty() {
        said
    } else {
        reply_guard_rs::port::without_internal(said)?
    })
}

/// `reply_writer._ask_model`: the chat writer's words (stripped), Err with the class when the call raises or answers
/// with a failure.
async fn ask(messages: Vec<Value>, sid: &str, user: &str) -> Result<String, String> {
    let mut r = RoundRequest::new(messages);
    r.job_id = format!("chat-reply-{sid}");
    r.user_id = user.to_owned();
    r.name = Some(MODEL_NAME.to_owned());
    match model_inference::router::call_chat_model(r).await {
        Err(e) => Err(e.class.clone()),
        Ok(got) if !got.ok() => Err("RuntimeError".into()),
        Ok(got) => Ok(py_compat::strip(&got.assistant_text).to_owned()),
    }
}

/// `ChatResponse` as `chat_message` sends it for a message while the run goes: the reply without the app's lead (and
/// no tool's name), done with the run, no brief, the part's live card after the turn and whether it waits for Proceed.
async fn answered(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    reply: &str,
    run: uuid::Uuid,
) -> Value {
    let words = |t: &str| -> String {
        engine_text_rs::port::without_tool_names(t.to_owned()).unwrap_or_else(|_| t.to_owned())
    };
    let shown = user_notes_rs::port::without_lead(json!(words(reply)))
        .ok()
        .and_then(|v| v.as_str().map(str::to_owned))
        .unwrap_or_default();
    // `_live_card(held)`: none when it cannot be read
    let card: R<Value> = async {
        if !card_view::owned(p, sid).await? {
            return Ok(Value::Null);
        }
        let Some(session) = card_view::session_of(sid).await? else {
            return Ok(Value::Null);
        };
        let owner = card_view::owner_of(&session, sid_text).await?;
        match owner.opus {
            Some(false) => card_view::kept_current(&session, sid_text, &owner).await,
            _ => {
                let read = card_view::card_of(&session, sid_text).await?;
                card_view::current(&session, sid_text, &owner, &read).await
            }
        }
    }
    .await;
    let card = card.unwrap_or_else(|e| {
        eprintln!("chat: the part's card was not read: {e}");
        Value::Null
    });
    let waits = chat_history_rs::port::waits(Some(card.clone())).unwrap_or(false);
    json!({
        "session_id": sid_text,
        "reply": words(&shown),
        "done": true,
        "job_id": run.hyphenated().to_string(),
        "awaiting_confirmation": waits,
        "brief": null,
        "choices": [],
        "then": null,
        "card": card,
        "restage": false,
        "stage_flow": null,
        "reply_later": false,
        "change_of": null,
        "change_faces": [],
        "engineer_reply": null,
    })
}

/// The turn (`turn`), run to its end even when the client goes away. When the reads under the row lock find the
/// message is Python's after all, nothing was written: the count made here is given back and Python answers.
pub(super) async fn respond(
    p: Principal,
    session_id: uuid::Uuid,
    words: String,
    again: (
        axum::http::Method,
        axum::http::Uri,
        axum::http::HeaderMap,
        axum::body::Bytes,
    ),
    given_back: Option<crate::rate_limit::Plan>,
) -> axum::response::Response {
    let at = now();
    let served = tokio::spawn(async move { turn(&p, session_id, &words, at).await });
    match served.await {
        Ok(Ok(Some(body))) => crate::python_api::json(axum::http::StatusCode::OK, &body),
        Ok(Ok(None)) => {
            let (method, uri, headers, bytes) = again;
            let mut req = axum::extract::Request::new(axum::body::Body::from(bytes));
            *req.method_mut() = method;
            *req.uri_mut() = uri;
            *req.headers_mut() = headers;
            crate::rate_limit::refund(given_back).await;
            super::super::projects::to_python(req).await
        }
        Ok(Err(e)) => crate::python_api::server_error("chat_message", e),
        Err(e) => crate::python_api::server_error("chat_message", e),
    }
}
