//! The study hooks as the lead and the versions run them (application/study_lead.py `on_round_done`,
//! `on_study_ended`, `_wake_now`, `_busy`, `_ask`; engineer/ws_tools/versions.py `on_study_ended`), for the study engine
//! here (units/study_engine.rs): each hook run where `_run_hook` runs it, one that raises logged and skipped.
//!
//! - `study_round_done`: the lead's state (`studies/{id}/lead.json`) read; with a part known, the round not woken yet
//!   and the study not closed, the study read again as `get_study` reads it (its reap included: the workers it settles
//!   run their own hooks first), and a study still going woken: the round kept in the lead's state (from the copy read
//!   before that read, as Python writes it), a pending wake added to the chat's `study_lead.json`, then `_wake_now`.
//! - `study_ended`: the lead's hook (a study the lead did not close: its state closed as stopped by the user, the
//!   ended wake added, `_wake_now`), then versions' (the study read; a family whose proposal was started saves its set
//!   and puts up its card: units/family_end.rs; any other study puts up nothing).
//! - `_wake_now`: the oldest pending wake not started, unless a turn is going in the chat (`_busy`: the latest view
//!   still going, or the worker on a turn); every pending wake marked started, then the wake's turn (`_ask`: the chat
//!   session row, `engineer_chat.ask(kind=WAKE_KIND)` -> `_ask_unasked`: opus_turn.rs `ask_unasked`); a turn not
//!   started takes every started mark off again.
//!
//! `wake_foreseen` says before anything is counted whether a wake in a chat is one made here exactly: a canonical
//! session id, the chat's state and every pending wake of shapes read here, the records the busy check reads read as
//! Python reads them, and, when the chat's row is there, an owner read as data and a turn whose reads
//! send_back.rs `turn_reads` takes. The times the lead writes (`time.time()`) are this process's clock.

use std::future::Future;
use std::pin::Pin;

use serde_json::{Map, Value, json};

use super::card_view;
use super::message_runs::{opus_turn, send_back};
use super::study_engine::{self as engine, R};

/// versions' hook at a family's end, past its reads.
#[path = "family_end.rs"]
pub(in crate::units) mod family_end;

/// `study_lead.WAKE_KIND`: the turn kind of the lead's wake.
pub(in crate::units) const WAKE_KIND: &str = "study round";

/// A hook as the engine awaits it (boxed: a hook's own read of the study may reap it, which runs hooks again).
pub(in crate::units) type Hook = Pin<Box<dyn Future<Output = ()> + Send>>;

/// `study_lead.WAKE_TEXT.format(n=..., name=...)`.
fn wake_text(n: &str, name: &str) -> String {
    format!(
        "Study round {n} of \u{201c}{name}\u{201d} has finished. (Started by Hexera, not typed by the user. If the \
         results are not in this turn's input, an earlier turn took them: read them with look_study.)"
    )
}

/// `study_lead.ENDED_TEXT.format(name=...)`.
fn ended_text(name: &str) -> String {
    format!(
        "The study \u{201c}{name}\u{201d} was stopped. (Started by Hexera, not typed by the user.)"
    )
}

/// `time.time()`.
fn now() -> f64 {
    engine::now_s()
}

fn truthy(v: Option<&Value>) -> bool {
    v.is_some_and(vocabulary_rs::port::truthy)
}

/// `engineer_chat_key(sid, name)`.
fn chat_key(sid: &str, name: &str) -> R<String> {
    artifact_keys_rs::port::engineer_chat_key(sid.to_owned(), name.to_owned())
}

/// `study_lead._study_key`.
fn lead_key(id: &str) -> String {
    format!("studies/{id}/lead.json")
}

/// A value `format(v, "")` writes here as `str(v)` does: text, a plain int, a bool or None.
fn plain_scalar(v: Option<&Value>) -> bool {
    match v {
        None | Some(Value::Null | Value::Bool(_) | Value::String(_)) => true,
        Some(Value::Number(n)) => n.is_i64(),
        Some(_) => false,
    }
}

/// `str(v)` of a pending wake's field (`p.get(k)`).
fn said(p: &Map<String, Value>, k: &str) -> R<String> {
    turn_rs::port::py_str(p.get(k).unwrap_or(&Value::Null))
}

// ------------------------------------------------------------------------------------------------ the chat's state

/// `study_lead.session_state`: the chat's state, `{}` when it is not there, not a dict or not read, with `studies`
/// and `pending` set when absent; Err for a document only Python's `json.loads` reads (foreseen).
async fn session_state(sid: &str) -> R<Map<String, Value>> {
    let mut got = engine::read_state(&chat_key(sid, "study_lead.json")?)
        .await
        .ok_or("study lead: a chat state only Python reads")?;
    got.entry("studies").or_insert_with(|| json!([]));
    got.entry("pending").or_insert_with(|| json!([]));
    Ok(got)
}

/// `study_lead._save_session`.
async fn save_session(sid: &str, state: &Map<String, Value>) -> R<()> {
    engine::write_json(
        &chat_key(sid, "study_lead.json")?,
        &Value::Object(state.clone()),
    )
    .await
}

/// `state["pending"]` as the wake reads it: a list of dicts (any other shape raises there: foreseen).
fn pending_of(state: &mut Map<String, Value>) -> R<&mut Vec<Value>> {
    match state.get_mut("pending") {
        Some(Value::Array(ps)) if ps.iter().all(Value::is_object) => Ok(ps),
        _ => Err("study lead: pending wakes of a shape only Python reads".into()),
    }
}

// ------------------------------------------------------------------------------------------------------- the wake

/// `study_lead._busy`: `engineer_chat.busy(sid)` (the latest view still going) or the worker on a turn
/// (`running_key`); anything raising is nothing going.
async fn busy(sid: &str) -> bool {
    if let Ok(owed) = opus_turn::owed(sid).await {
        let owed = (!owed.is_null()).then_some(owed);
        if engineer_state_rs::port::going_at(owed, now()).unwrap_or(false) {
            return true;
        }
    }
    let line = match chat_key(sid, "turns.json") {
        Ok(k) => match opus_turn::stored(&k).await {
            Ok(opus_turn::Stored::Got(v)) if crate::stored_json::dict(&v).is_some() => Some(v),
            Ok(_) => None,
            Err(_) => return false,
        },
        Err(_) => return false,
    };
    engineer_state_rs::port::turns_of(line)
        .and_then(|line| engineer_state_rs::port::running_key_of(line, now()))
        .is_ok_and(|k| vocabulary_rs::port::truthy(&k))
}

/// `study_lead._ask(sid, text)`: the chat session row (`get_internal`, by id alone), then `engineer_chat.ask(row,
/// owner_id=str(row.owner_id), text=text, kind=WAKE_KIND)`; "" when no row is there or the turn was not queued. Err
/// where Python raises out of `ask` (the wake then counts as not started).
async fn ask(sid: &str, text: &str) -> R<String> {
    let part = uuid::Uuid::parse_str(sid).map_err(|e| format!("ValueError: {e}"))?;
    let Some(session) = card_view::session_of(part).await? else {
        eprintln!("study lead: no chat session {sid} to wake");
        return Ok(String::new());
    };
    let owner = card_view::owner_of(&session, sid).await?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row_owner: Option<String> = sqlx::query_scalar(
        "SELECT chat_sessions.owner_id FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(part)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let asker = crate::auth::Principal {
        owner_id: row_owner.ok_or("the session row went away")?,
        organization_id: String::new(),
    };
    opus_turn::ask_unasked(&asker, sid, &session, &owner, text, WAKE_KIND).await
}

/// `study_lead._wake_now(sid)`: whether the wake's turn was started.
async fn wake_now(sid: &str) -> R<bool> {
    let mut state = session_state(sid).await?;
    let first = pending_of(&mut state)?
        .iter()
        .filter_map(Value::as_object)
        .find(|p| !truthy(p.get("started")))
        .cloned();
    let Some(first) = first else { return Ok(false) };
    if busy(sid).await {
        return Ok(false);
    }
    let text = if truthy(first.get("ended")) {
        ended_text(&said(&first, "name")?)
    } else {
        wake_text(&said(&first, "round")?, &said(&first, "name")?)
    };
    for p in pending_of(&mut state)? {
        if let Some(p) = p.as_object_mut()
            && !truthy(p.get("started"))
        {
            p.insert("started".into(), json!(now()));
        }
    }
    save_session(sid, &state).await?;
    let ok = match ask(sid, &text).await {
        Ok(key) => !key.is_empty(),
        Err(e) => {
            eprintln!("study lead: the wake turn was not started - session={sid}: {e}");
            false
        }
    };
    if ok {
        eprintln!("study lead: woke the lead - session={sid}");
    } else {
        let mut state = session_state(sid).await?;
        for p in pending_of(&mut state)? {
            if let Some(p) = p.as_object_mut() {
                p.shift_remove("started");
            }
        }
        save_session(sid, &state).await?;
    }
    Ok(ok)
}

// ------------------------------------------------------------------------------------------------------ the hooks

/// Hook `study_round_done` (study_lead's `on_round_done`), run as `_run_hook` runs it.
pub(in crate::units) fn round_done(id: &str, n: i64) -> Hook {
    let id = id.to_owned();
    Box::pin(async move {
        if let Err(e) = on_round_done(&id, n).await {
            eprintln!("study: hook study_round_done failed - args=('{id}', {n}): {e}");
        }
    })
}

/// Hook `study_ended`: study_lead's `on_study_ended`, then versions' (module order), each as `run_hooks` runs it.
pub(in crate::units) fn study_ended(id: &str) -> Hook {
    let id = id.to_owned();
    Box::pin(async move {
        if let Err(e) = on_study_ended(&id).await {
            eprintln!(
                "ws_registry: the study_ended hook study_lead._ended failed and was skipped: {e}"
            );
        }
        if let Err(e) = versions_ended(&id).await {
            eprintln!("versions: the study_ended hook (study {id}) failed: {e}");
        }
    })
}

/// `woken` as `[int(x) for x in meta.get("woken") or []]` reads it here: plain ints (anything else raises or reads
/// otherwise there: foreseen).
pub(in crate::units) fn woken_of(meta: &Map<String, Value>) -> Option<Vec<i64>> {
    match meta.get("woken") {
        None => Some(Vec::new()),
        Some(v) if !vocabulary_rs::port::truthy(v) => Some(Vec::new()),
        Some(Value::Array(xs)) => xs.iter().map(Value::as_i64).collect(),
        Some(_) => None,
    }
}

/// `study_lead.on_round_done(study_id, round_n)`.
async fn on_round_done(id: &str, n: i64) -> R<()> {
    let mut meta = engine::read_meta(id).await;
    let Some(sid) = meta
        .get("session_id")
        .filter(|v| vocabulary_rs::port::truthy(v))
    else {
        eprintln!("study lead: round {n} of study {id} ended but its part is not known");
        return Ok(());
    };
    let sid = sid.clone();
    let woken = woken_of(&meta).ok_or("study lead: woken rounds only Python reads")?;
    if woken.contains(&n) || truthy(meta.get("closed")) {
        return Ok(());
    }
    let study = match engine::get_study(id).await {
        Ok(s) => s,
        Err(e) => {
            eprintln!("study lead: study {id} not read after its round {n}: {e}");
            return Ok(());
        }
    };
    if !matches!(
        study.get("status").and_then(Value::as_str),
        Some("running" | "waiting_proceed")
    ) {
        return Ok(());
    }
    // (foreseen on a route; reached unforeseen - a worker the queue refused - a wake only Python makes is left
    // undone before anything of it is written)
    if !wake_foreseen(&sid).await? {
        return Err("a wake only Python makes: not made here".into());
    }
    let sid = sid.as_str().unwrap_or_default().to_owned();
    // `meta.setdefault("woken", []).append(int(round_n))`: the copy read before the study was read again
    match meta.get_mut("woken") {
        None => {
            meta.insert("woken".into(), json!([n]));
        }
        Some(Value::Array(xs)) => xs.push(json!(n)),
        Some(_) => return Err("AttributeError: woken is no list".into()),
    }
    engine::write_json(&lead_key(id), &Value::Object(meta)).await?;
    let mut state = session_state(&sid).await?;
    pending_of(&mut state)?.push(json!({
        "study": id, "round": n, "name": study.get("name").cloned().unwrap_or_default(), "at": now(),
    }));
    save_session(&sid, &state).await?;
    wake_now(&sid).await?;
    Ok(())
}

/// `study_lead.on_study_ended(study_id)`.
async fn on_study_ended(id: &str) -> R<()> {
    let mut meta = engine::read_meta(id).await;
    let sid = meta.get("session_id").cloned();
    if !truthy(sid.as_ref()) || truthy(meta.get("replaced")) || truthy(meta.get("closed")) {
        return Ok(());
    }
    let sid = sid.unwrap_or_default();
    // (`get_study`, `{"id": study_id, "name": ""}` when it raises)
    let name = match engine::get_study(id).await {
        Ok(s) => s.get("name").cloned().unwrap_or_default(),
        Err(_) => json!(""),
    };
    if !wake_foreseen(&sid).await? {
        return Err("a wake only Python makes: not made here".into());
    }
    let sid = sid.as_str().unwrap_or_default().to_owned();
    meta.insert("closed".into(), json!(true));
    meta.insert("stopped_by_user".into(), json!(true));
    engine::write_json(&lead_key(id), &Value::Object(meta)).await?;
    let mut state = session_state(&sid).await?;
    pending_of(&mut state)?.push(json!({
        "study": id, "round": null, "ended": true, "name": name, "at": now(),
    }));
    save_session(&sid, &state).await?;
    wake_now(&sid).await?;
    Ok(())
}

/// versions' `on_study_ended` -> `version_service.study_ended`: the study read; a family whose proposal was started
/// saves its set and puts up its table card (units/family_end.rs, where no member's version is written; the rest is
/// foreseen as Python's, and reached from a worker the queue refused it is logged and not made); any other study puts
/// up nothing.
async fn versions_ended(id: &str) -> R<()> {
    let st = engine::get_study(id).await?;
    let kind = match st.get("kind") {
        Some(k) if vocabulary_rs::port::truthy(k) => turn_rs::port::py_str(k)?,
        _ => "study".to_owned(),
    };
    if kind != "family" {
        return Ok(());
    }
    family_end::finish(id).await
}

/// Before counting: whether the lead's wake in chat `sid` (the lead state's `session_id`) is made here exactly.
pub(in crate::units) async fn wake_foreseen(sid: &Value) -> R<bool> {
    let Some(sid) = sid.as_str() else {
        return Ok(false);
    };
    let Ok(part) = uuid::Uuid::parse_str(sid) else {
        return Ok(false);
    };
    if part.hyphenated().to_string() != sid {
        return Ok(false);
    }
    let Some(state) = engine::read_state(&chat_key(sid, "study_lead.json")?).await else {
        return Ok(false);
    };
    match state.get("pending") {
        None => {}
        Some(Value::Array(ps)) => {
            let fits = ps.iter().all(|p| {
                p.as_object()
                    .is_some_and(|p| plain_scalar(p.get("round")) && plain_scalar(p.get("name")))
            });
            if !fits {
                return Ok(false);
            }
        }
        Some(_) => return Ok(false),
    }
    // what the busy check reads, read as Python reads it
    if opus_turn::owed(sid).await.is_err()
        || opus_turn::stored(&chat_key(sid, "turns.json")?)
            .await
            .is_err()
    {
        return Ok(false);
    }
    let Some(session) = card_view::session_of(part).await? else {
        return Ok(true);
    };
    let Ok(owner) = card_view::owner_of(&session, sid).await else {
        return Ok(false);
    };
    if owner.opus.is_none() {
        return Ok(false);
    }
    Ok(send_back::turn_reads(&session, &owner, sid, true)
        .await
        .unwrap_or(false))
}
