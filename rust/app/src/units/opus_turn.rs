//! `POST /api/v1/chat/message` on a part Opus owns at the plan step, with no run, typed words (with the faces and the
//! files it carries: `turn_with`, units/chat_message_files.rs), with or without a context: `_chat_turn` -> `msg.accept` (the message appended under the row lock; Opus
//! reads it: `opus_reads`, `_settle` -> `_to_engineer`) -> `_opus_turn` -> `_engineer_reply` -> `engineer_chat.ask` (the
//! turn's slot and the latest pointer, with the context the message was sent with, the early marker, the answer to the
//! last turn's question, its place in the conversation's line and the Celery talk task) -> `chat_extras.keep_context`
//! (the context kept for the conversation's latest user message), then the reply with Opus's brief and the part's live
//! card (`chat_message`).
//! The decisions are ports: engineer-ask-rs (the words, the plan's approval, the turn's fields, the line asked, the
//! named faces, an older flow, the task's arguments), chat-extras-view-rs (the context as kept), engineer-owner-rs (who owns the part, the plan step, the early
//! route, the engineer's job, a flow through the part), engineer-state-rs (the latest view, where the first plan
//! stands, a turn still going), chat-extras-view-rs (the unasked turns that ended), chat-history-rs (the run, the brief,
//! a waiting plan), user-notes-rs and engine-text-rs (the reply's words), card-view-rs through units/card_view.rs (the
//! card); this file reads and writes.
//!
//! Around that turn, as Python does it: the replies of turns nobody typed that ended are kept in the conversation first
//! (`_keep_unasked_before`: units/chat_history.rs `keep_unasked`); the run the message meets (`message._last_run`:
//! units/card_press.rs `last_run`, `live`) is read under the row lock: a run that ended is let go with the message
//! (`release_job`) and the turn goes on as with none; a run still going takes the message alone (`already_dispatched`:
//! no word rule, no bookkeeping) and Opus is asked with the run (`_opus_turn`'s `running`: the turn's slot, the latest
//! pointer and the talk task carry its id; the answer says done, with the run and no brief).
//!
//! Everything else is Python's, foreseen before counting from reads only (`foresee`); the same reads are made again
//! under the row lock (`fit`) and, when they differ, nothing is written: the count is given back and Python answers.
//! (Replies of unasked turns kept before such a hand-over are kept once: Python keeps none of them again.)

use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::card_view::{self, Owner, Session, card_press};
use super::chat_message_files as files;
use crate::auth::Principal;
use crate::python_api::optional_env;
use crate::storage::ReadError;
use crate::stored_json;
use crate::validation::py_json;

type R<T> = Result<T, String>;

/// `artifact_keys.engineer_chat_key`.
pub(super) fn key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/engineer/{name}")
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// A stored object as Python's `json.loads(store.get_bytes(key))` reads it.
pub(in crate::units) enum Stored {
    /// `ObjectNotFound`
    Missing,
    /// any other failure: the store's, or bytes `json.loads` refuses
    Failed,
    Got(Value),
}

/// Err when only Python reads the bytes (another encoding, nesting past the reader's depth, a key holding half of a
/// surrogate pair): the message is then Python's, decided before anything is written.
pub(in crate::units) async fn stored(key: &str) -> R<Stored> {
    match crate::storage::read_object(key).await {
        Err(ReadError::NotFound) => Ok(Stored::Missing),
        Err(ReadError::Storage) => Ok(Stored::Failed),
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(v) => Ok(Stored::Got(v)),
            None => match py_json::loads(&raw) {
                py_json::Loaded::Invalid { .. } => Ok(Stored::Failed),
                _ => Err(format!("{key}: a record only Python reads")),
            },
        },
    }
}

/// `engineer_chat._read_json` / `chat_extras._read` (`dict_only`): the object, None for any failure.
async fn read(sid: &str, name: &str, dict_only: bool) -> R<Option<Value>> {
    Ok(match stored(&key(sid, name)).await? {
        Stored::Got(v) if !dict_only || stored_json::dict(&v).is_some() => Some(v),
        _ => None,
    })
}

/// `json.dumps(row, ...)` into the store (`upload_file`, `application/json`).
async fn write(sid: &str, name: &str, row: &Value) -> R<()> {
    let body = stored_json::dumps(&stored_json::from_port(row.clone()));
    crate::storage::put_bytes(&key(sid, name), body.into_bytes(), "application/json").await
}

/// `str(v)` of a stored key; None for one holding half of a surrogate pair (no object key can hold it: its read is
/// None in Python).
pub(super) fn key_text(k: &Value) -> R<Option<String>> {
    let half = k.as_object().is_some_and(|m| {
        m.len() == 1 && (m.contains_key("$utf16") || m.contains_key("$codepoints"))
    });
    if half {
        return Ok(None);
    }
    turn_rs::port::py_str(k).map(Some)
}

/// `chat_extras.unasked_done`: every turn nobody typed that has ended, in the order they ended.
pub(in crate::units) async fn unasked_done(sid: &str) -> R<Value> {
    let mut rows = Vec::new();
    if let Some(Value::Array(keys)) = read(sid, "extras/unasked.json", false).await? {
        for k in keys {
            let Some(k) = key_text(&k)? else { continue };
            if k.is_empty() {
                continue; // (`unasked(sid, "")` is None)
            }
            if let Some(Value::Object(mut got)) =
                read(sid, &format!("extras/unasked-{k}.json"), true).await?
            {
                got.insert("key".into(), json!(k));
                rows.push(Value::Object(got));
            }
        }
    }
    chat_extras_view_rs::port::ended_in_order(json!(rows))
}

/// `engineer_chat._latest`: the pointer with the newest message's slot read in, and the plan the conversation holds.
async fn latest(sid: &str, pointer: Value) -> R<Value> {
    let at = match pointer
        .get("key")
        .filter(|k| vocabulary_rs::port::truthy(k))
    {
        Some(k) => key_text(k)?,
        None => Some(String::new()),
    };
    let own = match at.as_deref() {
        Some(k) if !k.is_empty() => read(sid, &format!("reply/{k}.json"), true).await?,
        _ => None,
    };
    let plan = read(sid, "plan.json", true)
        .await?
        .unwrap_or_else(|| json!({}));
    engineer_state_rs::port::latest_of(pointer, own, plan)
}

/// `engineer_chat.owed`: the conversation's latest view, None before any message to Opus or when the pointer cannot
/// be read; Err where `_latest` raises (outside owed's `try`).
pub(in crate::units) async fn owed(sid: &str) -> R<Value> {
    let Some(pointer) = read(sid, "owed.json", true).await? else {
        return Ok(Value::Null);
    };
    latest(sid, pointer).await
}

/// `engineer_chat.card_state`: where Opus's first plan stands. Err where `card_state_of` raises (outside its `try`).
pub(super) async fn card_state(sid: &str) -> R<String> {
    let row = match stored(&key(sid, "owed.json")).await? {
        Stored::Missing => return Ok("not_asked".into()),
        Stored::Failed => return Ok("unknown".into()),
        Stored::Got(p) if stored_json::dict(&p).is_some() => match latest(sid, p).await {
            Ok(row) => row,
            Err(_) => return Ok("unknown".into()),
        },
        Stored::Got(_) => Value::Null,
    };
    engineer_state_rs::port::card_state_of(row, now())
}

/// `api/v1/chat._no_card_yet` on a part whose owner was read (`opus`): Opus has not put its first plan up. Never fails.
pub(super) async fn no_card_yet(session: &Session, sid: &str, opus: bool) -> bool {
    let waits = engineer_ask_rs::port::plan_waits(session.fields["intake_gate"].clone());
    if !waits.unwrap_or(false) || !opus {
        return false;
    }
    card_state(sid)
        .await
        .is_ok_and(|s| s != "up" && s != "unknown")
}

/// The geometry source row as `GeometrySourceRef.from_row(row).to_payload()` gives it, None for no upload.
pub(in crate::units) async fn source_payload(source_id: Option<uuid::Uuid>) -> R<Value> {
    let Some(id) = source_id else {
        return Ok(Value::Null);
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT id, owner_id, object_key, sha256, size_bytes, original_filename, suffix_hint \
         FROM geometry_sources WHERE id = $1",
    )
    .bind(id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else {
        return Ok(Value::Null);
    };
    let col = |e: sqlx::Error| e.to_string();
    let text = |name: &str| -> R<String> { r.try_get::<String, _>(name).map_err(col) };
    let id: uuid::Uuid = r.try_get("id").map_err(col)?;
    Ok(json!({
        "source_id": id.hyphenated().to_string(),
        "owner_id": text("owner_id")?,
        "object_key": text("object_key")?,
        "sha256": text("sha256")?,
        "size_bytes": r.try_get::<i64, _>("size_bytes").map_err(col)?,
        "original_filename": text("original_filename")?,
        "suffix_hint": text("suffix_hint")?,
    }))
}

/// `GeometrySourceRef.__post_init__`: a payload `from_row` builds without raising (`_HEX64` is `^[0-9a-f]{64}$`, whose
/// `$` also takes one trailing newline; the ids and the key not blank by `str.strip`; a positive size).
pub(in crate::units) fn source_ok(payload: &Value) -> bool {
    if payload.is_null() {
        return true;
    }
    let text = |k: &str| payload[k].as_str().unwrap_or_default();
    let sha = text("sha256");
    let sha = sha.strip_suffix('\n').unwrap_or(sha);
    sha.len() == 64
        && sha.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
        && payload["size_bytes"].as_i64().is_some_and(|n| n > 0)
        && ["source_id", "owner_id", "object_key"]
            .iter()
            .all(|k| !py_compat::strip(text(k)).is_empty())
}

/// engineer-owner-rs's four facts: the session's columns, the upload, the stage's choice and its settled pair.
pub(super) fn facts(session: &Session, owner: &Owner) -> (Value, Option<Value>, Value, Value) {
    (
        session.fields.clone(),
        owner.source.clone(),
        json!(owner.choice),
        json!([owner.choice, owner.settled]),
    )
}

/// The session's columns with `content` appended to its messages as `accept` appends it (`{"role": "user",
/// "content": ..., **extra}`, `extra`: what it carries, `_carried_here`); None when its messages are neither a list nor
/// empty (`list(...)` of anything else is Python's).
fn with_message(
    mut session: Session,
    content: &str,
    extra: &Map<String, Value>,
) -> Option<Session> {
    let messages = match session.fields["messages"].take() {
        Value::Null => Vec::new(),
        Value::Array(m) => m,
        _ => return None,
    };
    let mut messages = messages;
    let mut said = Map::new();
    said.insert("role".into(), json!("user"));
    said.insert("content".into(), json!(content));
    said.extend(extra.clone());
    messages.push(Value::Object(said));
    session.fields["messages"] = Value::Array(messages);
    Some(session)
}

/// The run `message._last_run` finds for the message, as read: its id, and whether it is still going.
#[derive(Clone, PartialEq, Eq, Debug)]
struct Run {
    id: String,
    live: bool,
}

/// What `fit` found: the session as the turn reads it (the message appended; the link to a run that ended let go, as
/// `release_job` lets it go before Opus's part is read), the run the message meets, and whether its link is let go.
struct Fit {
    session: Session,
    run: Option<Run>,
    release: bool,
    /// before the plan step with a geometry service: the part check's bookkeeping, read again and made under the row
    /// lock before the commit (units/check_bookkeeping.rs; None at the plan step, with a run going, or without one)
    keeping: Option<super::super::check_bookkeeping::Keeping>,
}

impl Fit {
    /// The run still going, which takes the message alone (`MessageStatus.already_dispatched`).
    fn running(&self) -> Option<String> {
        self.run.as_ref().filter(|r| r.live).map(|r| r.id.clone())
    }
}

/// `message._last_run` over the session's columns as the lock reads them (the message appended): the run's id
/// (units/card_press.rs `last_run`) and whether it is still going (`live`, read in its own transaction here; read again
/// under the row lock by `accept`). Ok(None) where Python raises reading either: Python's.
async fn run_of(session: &Session) -> R<Option<Option<Run>>> {
    let job = session.job_id.map(|j| j.hyphenated().to_string());
    let Ok(id) = card_press::last_run(
        job,
        &session.fields["messages"],
        &session.fields["intake_gate"],
    ) else {
        return Ok(None);
    };
    let Some(id) = id else {
        return Ok(Some(None));
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    let live = card_press::live(&mut tx, &id).await?;
    tx.rollback().await.map_err(|e| e.to_string())?;
    Ok(live.map(|live| Some(Run { id, live })))
}

/// Every condition of the slice, read now, or None when the message is Python's. Reads only. The caller's own session
/// in its tenant's scope; the unasked turns' records readable as Python reads them (the ended ones are kept before the
/// message: `keep_unasked_before`); the run it meets read as Python reads it; Opus's part; with no run going, at the
/// plan step (or before it with bookkeeping that writes nothing); a card read without writing; every record the turn
/// reads readable as Python reads it; and no flow through the part on the plan's record (`flow_set` reads the stage,
/// which may be drawn again).
async fn fit(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    content: &str,
    context: Option<&Value>,
    faces: &Value,
    attachments: &[String],
) -> R<Option<Fit>> {
    if content.contains('\0') {
        return Ok(None); // (the database refuses the text: Python's 500)
    }
    let Ok(ctx) = kept_context(context) else {
        return Ok(None);
    };
    if !card_view::owned(p, sid).await? {
        return Ok(None);
    }
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    if !owner_is(sid, &p.owner_id).await? {
        return Ok(None);
    }
    // (read for a record only Python reads; the ended turns' replies are kept before the message, once)
    unasked_done(sid_text).await?;
    // `_with_text(locked, _carried_here(locked, attachments, faces))`: the files and faces as kept
    // (units/chat_message_files.rs; one only Python keeps is Python's)
    let Some(extra) = files::extra(sid, attachments, faces).await? else {
        return Ok(None);
    };
    let Some(mut session) = with_message(session, content, &extra) else {
        return Ok(None);
    };
    let Some(run) = run_of(&session).await? else {
        return Ok(None);
    };
    let running = run.as_ref().is_some_and(|r| r.live);
    // a run that ended: `release_job` lets the session's link go before Opus's part is read
    let release = run.is_some() && !running && session.job_id.is_some();
    if release {
        session.job_id = None;
        session.fields["job_id"] = Value::Null;
    }
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(true) {
        return Ok(None);
    }
    if card_view::card_of(&session, sid_text).await.is_err() {
        return Ok(None);
    }
    let (f, s, c, t) = facts(&session, &owner);
    // with a run going the message is taken alone (no word rule, no bookkeeping); else at the plan step (`applies`)
    // Opus reads the message at once; before it (`OPUS_EARLY`) the part check's bookkeeping runs first, and only a turn
    // whose bookkeeping writes nothing is answered here (`opus_early.rs`)
    // (with a geometry service the bookkeeping's writes are made here too: units/check_bookkeeping.rs)
    let mut keeping = None;
    if !running {
        match engineer_owner_rs::port::applies_data(f.clone(), s.clone(), c.clone(), t.clone()) {
            Ok(true) => {}
            Ok(false) if crate::geometry::configured() => {
                let planned =
                    super::super::check_bookkeeping::plan(sid_text, &session, p, false).await;
                if let super::super::check_bookkeeping::Keeping::Python(why) = &planned {
                    eprintln!(
                        "chat: the part check's bookkeeping is Python's - session={sid_text}: {why}"
                    );
                    return Ok(None);
                }
                keeping = Some(planned);
            }
            Ok(false) if super::opus_early::quiet(sid_text, &session).await? => {}
            _ => return Ok(None),
        }
    }
    // what `ask` reads: the latest view and the question the last turn asked; and the contexts kept, with a context
    for name in ["owed.json", "plan.json"] {
        stored(&key(sid_text, name)).await?;
    }
    if ctx.is_some() {
        stored(&key(sid_text, CONTEXTS)).await?;
    }
    let before = owed(sid_text).await?;
    if let Some(k) = before.get("key").filter(|k| vocabulary_rs::port::truthy(k))
        && let Some(k) = key_text(k)?
    {
        for name in [
            format!("reply/{k}.json"),
            format!("extras/turn-{k}.json"),
            format!("extras/answer-{k}.json"),
        ] {
            stored(&key(sid_text, &name)).await?;
        }
    }
    let Ok(purpose) = engineer_owner_rs::port::purpose_of_data(f.clone(), s, c, t) else {
        return Ok(None);
    };
    let through = engineer_owner_rs::port::flow_through_data(f.clone()).unwrap_or(false);
    if through && f["analysis"] == json!("internal_cfd") {
        return Ok(None);
    }
    let on_record = purpose != "cfd" && vocabulary_rs::port::truthy(&f["analysis"]);
    let Ok(named) = engineer_ask_rs::port::named_of_data(
        json!(purpose),
        on_record,
        f["intake_patches"].clone(),
    ) else {
        return Ok(None);
    };
    let flow = match through {
        true => match engineer_ask_rs::port::older_flow(f["intake_patches"].clone()) {
            Ok(flow) => flow,
            Err(_) => return Ok(None),
        },
        false => json!({}),
    };
    // (`GeometrySourceRef.from_row` raising in `ask` is a 500 after the message was kept: Python's)
    let source = source_payload(session.source_id).await?;
    if !source_ok(&source) {
        return Ok(None);
    }
    // the talk task `ask_with` sends, built and written as Celery writes it (`enqueue_talk`), or the message is
    // Python's: with the typed words, and with every word said so far (`engineer_reply` asks with those when Opus's first
    // plan never came)
    let mut words = vec![content.to_owned()];
    if let Ok(Value::String(said)) =
        engineer_ask_rs::port::users_words(session.fields["messages"].clone())
    {
        words.push(said);
    }
    let running = run.as_ref().filter(|r| r.live).map(|r| r.id.as_str());
    // (the pictures `_engineer_reply` asks with, read again after the message was kept)
    let Some(images) = files::images(sid, attachments).await? else {
        return Ok(None);
    };
    let asked = Asked {
        owner_id: &p.owner_id,
        faces,
        images: &images,
        source: &source,
        purpose: &purpose,
        named: &named,
        flow: &flow,
        running,
    };
    if !words.iter().all(|w| talk_foreseen(sid_text, w, &asked)) {
        return Ok(None);
    }
    Ok(Some(Fit {
        session,
        run,
        release,
        keeping,
    }))
}

/// `accept`'s own check: the row's owner is the caller (`locked.owner_id != inbound.owner_id` is "not found").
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

/// Before counting: whether the message is this slice's (reads only), for a message carrying `faces` (as
/// `_picked_faces` kept them: face_pick.verify's rows; none: `[]`) and `attachments` (the ids as sent).
pub(in crate::units) async fn foresee_with(
    p: &Principal,
    sid: uuid::Uuid,
    content: &str,
    context: Option<&Value>,
    faces: &Value,
    attachments: &[String],
) -> R<bool> {
    let sid_text = sid.hyphenated().to_string();
    Ok(fit(p, sid, &sid_text, content, context, faces, attachments)
        .await?
        .is_some())
}

/// The turn after counting. None, with nothing written, when the reads under the row lock found the message is
/// Python's after all; else the answer's body. For a message carrying `faces` (as kept by `_picked_faces`; none: `[]`)
/// and `attachments` (the ids as sent): appended
/// with them (`_carried_here`, `_with_text`) and asked with them (`_engineer_reply(faces=..., attachments=...)` -> the
/// talk task's `faces` and `images`).
pub(in crate::units) async fn turn_with(
    p: &Principal,
    sid: uuid::Uuid,
    content: &str,
    context: Option<&Value>,
    faces: &Value,
    attachments: &[String],
) -> R<Option<Value>> {
    let sid_text = sid.hyphenated().to_string();
    let ctx = kept_context(context)?;
    keep_unasked_before(p, sid, &sid_text).await;
    let Some(fit) = accept(p, sid, &sid_text, content, context, faces, attachments).await? else {
        return Ok(None);
    };
    let running = fit.running();
    // `_opus_turn`: the session in the caller's scope, read again, still Opus's (only a write made between the commit
    // and this read can change either: Python then answers by another route, which is not taken here)
    let Some((session, owner)) = owner_now(p, sid, &sid_text).await? else {
        return Err("the session left the caller's scope while the message was taken".into());
    };
    if owner.opus != Some(true) {
        return Err("the part changed hands while the message was taken".into());
    }
    // `_engineer_reply`'s pictures: `ca.resolve` over the session as read now (raising there is Python's 500 too)
    let images = files::images(sid, attachments)
        .await?
        .ok_or("the session's attachment index reads only in Python")?;
    let reply = engineer_reply(
        p,
        sid,
        &sid_text,
        &session,
        &owner,
        content,
        ctx.as_ref(),
        running.as_deref(),
        faces,
        &images,
    )
    .await?;
    if let Some(ctx) = &ctx {
        keep_context(p, sid, &sid_text, ctx).await?;
    }
    Ok(Some(answered(p, sid, &sid_text, reply, running).await))
}

/// `chat._keep_unasked_before`: the replies of turns nobody typed that ended, kept in the conversation before these
/// words (`engineer_chat.keep_unasked` over the session in the caller's scope, units/chat_history.rs), so the
/// conversation stays in time order. Never fails (logged).
async fn keep_unasked_before(p: &Principal, sid: uuid::Uuid, sid_text: &str) {
    let kept: R<()> = async {
        if !vocabulary_rs::port::truthy(&unasked_done(sid_text).await?) {
            return Ok(());
        }
        if !card_view::owned(p, sid).await? {
            return Ok(());
        }
        let Some(mine) = card_view::session_of(sid).await? else {
            return Ok(());
        };
        super::super::chat_history::keep_unasked(sid, sid_text, &mine.fields["messages"]).await?;
        Ok(())
    }
    .await;
    if let Err(e) = kept {
        eprintln!("chat: the unasked replies were not kept - session={sid_text}: {e}");
    }
}

/// `chat_extras.FOLDER`'s contexts: what each user message was sent with, by its place among the user messages.
const CONTEXTS: &str = "extras/contexts.json";

/// `chat_extras_view.clean_context(context)` of a message's context: what a turn keeps of it, None when it carries
/// nothing kept (no context, or none of its own fields).
fn kept_context(context: Option<&Value>) -> R<Option<Value>> {
    let Some(raw) = context else {
        return Ok(None);
    };
    let ctx = chat_extras_view_rs::port::clean_context(raw.clone())?;
    Ok(vocabulary_rs::port::truthy(&ctx).then_some(ctx))
}

/// `_engineer_reply`'s `CX.keep_context(sid, users, context)` on the session read again (`held`, none when the caller's
/// scope no longer holds it): the context kept under the place of the conversation's latest user message (the count of
/// its user messages), beside the ones kept before. A write that fails is logged (`keep_context`'s own `try`).
async fn keep_context(p: &Principal, sid: uuid::Uuid, sid_text: &str, ctx: &Value) -> R<()> {
    if !card_view::owned(p, sid).await? {
        return Ok(());
    }
    let Some(held) = card_view::session_of(sid).await? else {
        return Ok(());
    };
    let users = held.fields["messages"].as_array().map_or(0, |all| {
        all.iter()
            .filter(|m| stored_json::dict(m).and_then(|m| m.get("role")) == Some(&json!("user")))
            .count()
    });
    if users < 1 {
        return Ok(());
    }
    // `_read`: None for any failure, then `got if isinstance(got, dict) else {}`
    let mut got = match stored(&key(sid_text, CONTEXTS)).await {
        Ok(Stored::Got(v)) => match v {
            Value::Object(mut m) if m.len() == 1 && m.contains_key("$object") => {
                match m.remove("$object") {
                    Some(Value::Object(inner)) => inner,
                    _ => Map::new(),
                }
            }
            v => stored_json::dict(&v).cloned().unwrap_or_default(),
        },
        Ok(Stored::Missing | Stored::Failed) => Map::new(),
        Err(e) => {
            // (read before counting; only a write made since leads here)
            eprintln!("chat extras: the contexts kept were not read - session={sid_text}: {e}");
            return Ok(());
        }
    };
    got.insert(users.to_string(), ctx.clone());
    if let Err(e) = write(sid_text, CONTEXTS, &Value::Object(got)).await {
        eprintln!("chat extras: a context was not kept - session={sid_text}: {e}");
    }
    Ok(())
}

/// The session's columns every condition reads, as one digest: the same digest under the row lock means the row the
/// conditions were read from is the row locked.
const ROW_DIGEST: &str = "SELECT md5(ROW(owner_id, organization_id, job_id, purpose, dimensionality, input_kind, \
     messages, intake_gate, intake_patches, geometry_source_id, geometry_interpretation_id, attachments)::text) \
     FROM chat_sessions WHERE id = $1";

/// `msg.accept` on this slice: the slice's conditions read again (the row's digest taken first), then, under the row
/// lock (`get_for_update`), the row compared with the one they were read from and the run it meets read again
/// (`_last_run`: still going, or not, as foreseen); the message appended (with `updated_at`, the ORM's onupdate), the
/// link to a run that ended let go (`release_job`), and committed. None, with nothing written, when the message is
/// Python's. (The conditions are read before the lock so that one connection holds it, as Python's one session does;
/// the store reads they make are not guarded by the row lock in Python either.)
async fn accept(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    content: &str,
    context: Option<&Value>,
    faces: &Value,
    attachments: &[String],
) -> R<Option<Fit>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let read: Option<String> = sqlx::query_scalar(ROW_DIGEST)
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
    // (nothing is written yet: a record that became one only Python reads since the foresight is Python's too)
    let Ok(Some(fit)) = fit(p, sid, sid_text, content, context, faces, attachments).await else {
        return Ok(None);
    };
    let mut tx = pool.begin().await.map_err(col)?;
    let locked: Option<String> = sqlx::query_scalar(&format!("{ROW_DIGEST} FOR UPDATE"))
        .bind(sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
    if locked.is_none() || locked != read {
        return Ok(None); // (the transaction rolls back as it is dropped)
    }
    if let Some(run) = &fit.run
        && card_press::live(&mut tx, &run.id).await? != Some(run.live)
    {
        return Ok(None); // (the run ended, or began again, since: rolled back as it is dropped)
    }
    // the bookkeeping read again while the row is held (as Python reads it under the lock: a reopen or a route set's
    // bookkeeping committed meanwhile holds the same lock); one that differs from the foresight is Python's
    if let Some(foreseen) = &fit.keeping
        && super::super::check_bookkeeping::plan(sid_text, &fit.session, p, false).await
            != *foreseen
    {
        return Ok(None); // (rolled back as it is dropped)
    }
    let written = stored_json::dumps(&stored_json::from_port(
        fit.session.fields["messages"].clone(),
    ));
    let release = if fit.release { ", job_id = NULL" } else { "" };
    sqlx::query(&format!(
        "UPDATE chat_sessions SET messages = $2::jsonb{release}, updated_at = now() WHERE chat_sessions.id = $1"
    ))
    .bind(sid)
    .bind(written)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    // `_opus_early`: the part check's bookkeeping, under the lock before the commit (a write that fails is the turn's
    // 500, nothing committed); a naming queued for a turn whose commit then fails is withdrawn (`withdraw_naming`)
    let queued = match &fit.keeping {
        Some(keeping) => super::super::check_bookkeeping::keep(keeping).await?,
        None => false,
    };
    if let Err(e) = tx.commit().await {
        if queued {
            super::super::check_bookkeeping::withdraw_naming(sid_text).await;
        }
        return Err(e.to_string());
    }
    Ok(Some(fit))
}

/// `get_for_owner` and `engineer_chat.owns` of it: the session and its owner, None when the caller's scope does not
/// hold it.
async fn owner_now(p: &Principal, sid: uuid::Uuid, sid_text: &str) -> R<Option<(Session, Owner)>> {
    if !card_view::owned(p, sid).await? {
        return Ok(None);
    }
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    let owner = card_view::owner_of(&session, sid_text).await?;
    Ok(Some((session, owner)))
}

/// What `_engineer_reply` answers with: the reply, and the key the console polls (none when the turn was not queued).
struct Reply {
    reply: String,
    key: Option<String>,
}

/// `chat._engineer_reply` for a typed message: the text Opus reads (with no run going: every word said so far when its
/// first plan never came), `ask` once more when the turn could not be queued, the plain line when it still could not.
/// `running`: the run going, which the turn is asked with (`job_id`); `faces`: the faces the message carries; `images`:
/// the pictures among its files (`_image_rows`).
#[expect(clippy::too_many_arguments, reason = "_engineer_reply's own keywords")]
async fn engineer_reply(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    session: &Session,
    owner: &Owner,
    content: &str,
    ctx: Option<&Value>,
    running: Option<&str>,
    faces: &Value,
    images: &Value,
) -> R<Reply> {
    let mut text = content.to_owned();
    if running.is_none() && no_card_yet(session, sid_text, true).await {
        let state = card_state(sid_text).await?;
        if state == "failed" || state == "not_asked" {
            let said = engineer_ask_rs::port::users_words(session.fields["messages"].clone())?;
            let said = said.as_str().ok_or("the user's words are no text")?;
            if !said.is_empty() {
                text = said.to_owned();
            }
        }
    }
    let mut key = String::new();
    for _ in 0..2 {
        key = ask_carrying(
            p, sid_text, session, owner, &text, ctx, "", false, running, faces, images,
        )
        .await?;
        if !key.is_empty() {
            break;
        }
    }
    if !key.is_empty() {
        return Ok(Reply {
            reply: String::new(),
            key: Some(key),
        });
    }
    eprintln!("chat: Opus's turn could not be queued - session={sid_text}");
    let failed = if running.is_none() && no_card_yet(session, sid_text, true).await {
        chat_history_rs::port::NO_PLAN_YET
    } else {
        chat_history_rs::port::NO_ANSWER
    };
    append_assistant(sid, failed).await?;
    Ok(Reply {
        reply: failed.to_owned(),
        key: None,
    })
}

/// `SessionRepository.append_message(db, sid, "assistant", text)` and the commit: the words with no tool's name.
pub(in crate::units) async fn append_assistant(sid: uuid::Uuid, text: &str) -> R<()> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let row = sqlx::query("SELECT messages::text AS messages FROM chat_sessions WHERE id = $1")
        .bind(sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
    let Some(row) = row else { return Ok(()) };
    let raw: Option<String> = row.try_get("messages").map_err(col)?;
    let mut all = match raw.map(|raw| stored_json::loads_for_ports(raw.as_bytes())) {
        None | Some(Some(Value::Null)) => Vec::new(),
        Some(Some(Value::Array(m))) => m,
        Some(_) => return Err("messages: not a list this side reads".into()),
    };
    let said = engine_text_rs::port::without_tool_names(text.to_owned())?;
    all.push(json!({"role": "assistant", "content": said}));
    let written = stored_json::dumps(&stored_json::from_port(Value::Array(all)));
    sqlx::query(
        "UPDATE chat_sessions SET messages = $2::jsonb, updated_at = now() WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .bind(written)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)
}

/// `engineer_chat.ask` for a typed message or a press (no pictures; `ctx`: the context as kept, `clean_context`'s): the
/// key the console polls, "" when the turn could not be queued (its slot then says failed: `_not_queued`). `running`:
/// the run going (`running=True, job_id=...`): its id is kept in the turn's slot and the latest pointer (`turn_mine`)
/// and sent with the talk task (`talk_kwargs`). `faces`: the faces picked with it, as `_picked_faces` kept them (sent
/// with the talk task: `[dict(f) for f in faces]`).
#[expect(
    clippy::too_many_arguments,
    reason = "engineer_chat.ask's own keywords"
)]
pub(in crate::units) async fn ask_with(
    p: &Principal,
    sid: &str,
    session: &Session,
    owner: &Owner,
    text: &str,
    ctx: Option<&Value>,
    told: &str,
    pressed: bool,
    running: Option<&str>,
    faces: &Value,
) -> R<String> {
    let images = engineer_state_rs::port::image_rows(json!([]))?;
    ask_carrying(
        p, sid, session, owner, text, ctx, told, pressed, running, faces, &images,
    )
    .await
}

/// `ask_with` with the pictures sent with the message (`images`: `_image_rows` of them, sent with the talk task).
#[expect(
    clippy::too_many_arguments,
    reason = "engineer_chat.ask's own keywords"
)]
async fn ask_carrying(
    p: &Principal,
    sid: &str,
    session: &Session,
    owner: &Owner,
    text: &str,
    ctx: Option<&Value>,
    told: &str,
    pressed: bool,
    running: Option<&str>,
    faces: &Value,
    images: &Value,
) -> R<String> {
    let source = source_payload(session.source_id).await?;
    if !source_ok(&source) {
        return Err("GeometrySourceError: the session's upload is no valid geometry source".into());
    }
    let key = uuid::Uuid::new_v4().simple().to_string();
    let before = match owed(sid).await? {
        v if vocabulary_rs::port::truthy(&v) => v,
        _ => json!({}),
    };
    let (f, s, c, t) = facts(session, owner);
    mark_early(sid, &f, &s, &c, &t).await;
    if engineer_ask_rs::port::answers_question(before.clone(), pressed)? {
        // (`str(before["key"])` is inside the call's `try`: any failure is logged)
        let kept = match turn_rs::port::py_str(&before["key"]) {
            Ok(asked) => keep_answer(sid, &asked, text).await,
            Err(e) => Err(e),
        };
        if let Err(e) = kept {
            eprintln!("engineer chat: the answer was not kept - session={sid}: {e}");
        }
    }
    let queued: R<()> = async {
        let now = now();
        let mine = engineer_ask_rs::port::turn_mine(
            json!(now),
            ctx.cloned(),
            pressed,
            json!(told),
            running.is_some(),
            json!(running.unwrap_or_default()),
        )?;
        let mut slot = mine.as_object().cloned().ok_or("turn_mine: no dict")?;
        slot.insert("status".into(), json!(engineer_state_rs::port::QUEUED));
        if engineer_state_rs::port::going_at(Some(before.clone()), self::now())? {
            slot.insert("behind".into(), json!(true));
        }
        slot.insert("key".into(), json!(key));
        write(sid, &format!("reply/{key}.json"), &Value::Object(slot)).await?;
        let asked = engineer_ask_rs::port::asked_line(before.clone(), json!(key))?;
        let mut pointer = Map::new();
        pointer.insert("key".into(), json!(key));
        pointer.extend(mine.as_object().cloned().unwrap_or_default());
        pointer.insert("asked".into(), asked);
        write(sid, "owed.json", &Value::Object(pointer)).await?;
        let purpose =
            engineer_owner_rs::port::purpose_of_data(f.clone(), s.clone(), c.clone(), t.clone())?;
        let flow = flow_of(sid, &f).await?;
        // `_named_of`: on_record read only off a CFD session
        let on_record = purpose != "cfd" && vocabulary_rs::port::truthy(&f["analysis"]);
        let named = engineer_ask_rs::port::named_of_data(
            json!(purpose),
            on_record,
            f["intake_patches"].clone(),
        )?;
        let kwargs = engineer_ask_rs::port::talk_kwargs(
            json!(sid),
            json!(p.owner_id),
            json!(key),
            json!(text),
            faces.clone(),
            Some(source.clone()),
            json!(purpose),
            named,
            flow,
            images.clone(),
            running.is_some(),
            json!(running.unwrap_or_default()),
        )?;
        enqueue_talk(sid, &key, stored_json::from_port(kwargs)).await
    }
    .await;
    if let Err(e) = queued {
        eprintln!("engineer chat: the talk turn was not queued - session={sid}: {e}");
        not_queued(sid, &key).await;
        return Ok(String::new());
    }
    Ok(key)
}

/// `engineer_chat.mark_early(sid, turn_route(session))`: the route this turn is asked on ("plan" at the plan step and
/// after it, and when it cannot be read). Never fails (logged).
async fn mark_early(sid: &str, f: &Value, s: &Option<Value>, c: &Value, t: &Value) {
    let route =
        engineer_owner_rs::port::early_route_data(f.clone(), s.clone(), c.clone(), t.clone())
            .ok()
            .flatten();
    let early = json!({"route": route.unwrap_or_else(|| "plan".into()), "at": now()});
    if let Err(e) = write(sid, "early.json", &early).await {
        eprintln!("engineer chat: the early route was not kept - session={sid}: {e}");
    }
}

/// `chat_extras.MAX_UNASKED`: how many turns nobody typed the conversation's list keeps.
const MAX_UNASKED: usize = 200;

/// `engineer_chat.ask(session, owner_id=..., kind=kind, text=text)`: a turn nobody typed (`_ask_unasked`), the early
/// marker written first as for every turn. Its kind is kept under its key (`chat_extras.mark_unasked`: its own slot,
/// then its key at the end of the conversation's list), never in the reply slot, and the engineer_talk task is sent
/// with its arguments in `_ask_unasked`'s own order. The key, "" when it could not be queued (nothing marks it failed).
/// Err where Python raises out of `ask` (the upload `GeometrySourceRef` refuses, the latest view `_latest` cannot read).
pub(in crate::units) async fn ask_unasked(
    p: &Principal,
    sid: &str,
    session: &Session,
    owner: &Owner,
    text: &str,
    kind: &str,
) -> R<String> {
    let source = source_payload(session.source_id).await?;
    if !source_ok(&source) {
        return Err("GeometrySourceError: the session's upload is no valid geometry source".into());
    }
    let key = uuid::Uuid::new_v4().simple().to_string();
    // (`owed(sid) or {}`: read for what it raises; an unasked turn does not use it)
    owed(sid).await?;
    let (f, s, c, t) = facts(session, owner);
    mark_early(sid, &f, &s, &c, &t).await;
    let queued: R<()> = async {
        mark_unasked(sid, &key, kind).await?;
        let purpose =
            engineer_owner_rs::port::purpose_of_data(f.clone(), s.clone(), c.clone(), t.clone())?;
        let flow = flow_of(sid, &f).await?;
        let on_record = purpose != "cfd" && vocabulary_rs::port::truthy(&f["analysis"]);
        let named = engineer_ask_rs::port::named_of_data(
            json!(purpose),
            on_record,
            f["intake_patches"].clone(),
        )?;
        // `talk_kwargs` decides what goes (the purpose off FEA, named faces, a flow); `_ask_unasked` writes the same
        // keywords with `images` straight after `source`
        let kwargs = engineer_ask_rs::port::talk_kwargs(
            json!(sid),
            json!(p.owner_id),
            json!(key),
            json!(text),
            json!([]),
            Some(source.clone()),
            json!(purpose),
            named,
            flow,
            json!([]),
            false,
            json!(""),
        )?;
        let Value::Object(mut kw) = stored_json::from_port(kwargs) else {
            return Err("talk_kwargs: no dict".into());
        };
        let images = kw.shift_remove("images").ok_or("talk_kwargs: no images")?;
        let mut ordered = Map::new();
        for (k, v) in kw {
            let after_source = k == "source";
            ordered.insert(k, v);
            if after_source {
                ordered.insert("images".into(), images.clone());
            }
        }
        enqueue_talk(sid, &key, Value::Object(ordered)).await
    }
    .await;
    if let Err(e) = queued {
        eprintln!("engineer chat: an unasked turn was not queued - session={sid}: {e}");
        return Ok(String::new());
    }
    Ok(key)
}

/// `chat_extras.mark_unasked(sid, key, kind)` with no context: the turn's own slot (`{"kind": kind[:40], "at":
/// round(time.time(), 3)}`), then its key at the end of the conversation's list (any other value read there is an
/// empty list), the last `MAX_UNASKED` kept.
async fn mark_unasked(sid: &str, key: &str, kind: &str) -> R<()> {
    let kind: String = kind.chars().take(40).collect();
    let at: f64 = format!("{:.3}", now()).parse().unwrap_or_default();
    write(
        sid,
        &format!("extras/unasked-{key}.json"),
        &json!({"kind": kind, "at": at}),
    )
    .await?;
    let mut keys = match read(sid, "extras/unasked.json", false).await? {
        Some(Value::Array(keys)) => keys,
        _ => Vec::new(),
    };
    keys.push(json!(key));
    let from = keys.len().saturating_sub(MAX_UNASKED);
    write(
        sid,
        "extras/unasked.json",
        &Value::Array(keys.split_off(from)),
    )
    .await
}

/// `engineer_chat.flow_of`: {} unless the flow goes through the part; then a session's from before the plan's record
/// (the record's own flow through the part was foreseen: it is Python's).
async fn flow_of(sid: &str, fields: &Value) -> R<Value> {
    if !engineer_owner_rs::port::flow_through_data(fields.clone()).unwrap_or(false) {
        return Ok(json!({}));
    }
    if fields["analysis"] == json!("internal_cfd") {
        return Err(format!(
            "the flow through the part of session {sid} is read from its stage (flow_set)"
        ));
    }
    engineer_ask_rs::port::older_flow(fields["intake_patches"].clone())
}

/// `chat_extras.keep_answer`: the user's next words answer the question turn `asked` ended on, kept once.
async fn keep_answer(sid: &str, asked: &str, answer: &str) -> R<bool> {
    if asked.is_empty() || py_compat::strip(answer).is_empty() {
        return Ok(false);
    }
    let rec = read(sid, &format!("extras/turn-{asked}.json"), false)
        .await?
        .filter(|v| stored_json::dict(v).is_some())
        .unwrap_or_else(|| json!({}));
    let kept = read(sid, &format!("extras/answer-{asked}.json"), false).await?;
    if !rec.get("asked").is_some_and(vocabulary_rs::port::truthy)
        || kept
            .as_ref()
            .is_some_and(|v| stored_json::dict(v).is_some())
    {
        return Ok(false);
    }
    let words: String = py_compat::collapse_ws(answer).chars().take(400).collect();
    write(
        sid,
        &format!("extras/answer-{asked}.json"),
        &json!({ "answer": words }),
    )
    .await?;
    Ok(true)
}

/// `engineer_chat._not_queued`: no worker has this turn, so its slot says failed now. Never fails.
async fn not_queued(sid: &str, key: &str) {
    let got: R<()> = async {
        let Some(Value::Object(mut got)) = read(sid, &format!("reply/{key}.json"), true).await?
        else {
            return Ok(());
        };
        let status = got.get("status").cloned().unwrap_or_default();
        let going = [
            engineer_state_rs::port::QUEUED,
            engineer_state_rs::port::RUNNING,
        ]
        .iter()
        .any(|s| turn_rs::port::equal(&status, &json!(s)));
        if !going {
            return Ok(());
        }
        got.insert("status".into(), json!("failed"));
        got.insert("reply".into(), json!(chat_history_rs::port::NO_ANSWER));
        got.insert("key".into(), json!(key));
        write(sid, &format!("reply/{key}.json"), &Value::Object(got)).await
    }
    .await;
    if let Err(e) = got {
        eprintln!("engineer chat: the turn not queued was not marked - session={sid}: {e}");
    }
}

// ------------------------------------------------------------------------------------------------ the talk task

/// `talk_order._default_client`: `sync_client(socket_timeout=5, socket_connect_timeout=5)`.
const LINE_TIMEOUT_S: u64 = 5;

/// A Redis connection with Python's timeouts for it.
async fn redis_with(connect_s: u64, socket_s: u64) -> R<crate::redis_client::Conn> {
    let client =
        crate::redis_client::open_profile(crate::redis_client::sync_timeouts(connect_s, socket_s))
            .map_err(|e| e.to_string())?;
    // `talk_order` makes its client at each call: a connection of its own
    client
        .get_unpooled_connection()
        .await
        .map_err(|e| e.to_string())
}

/// `talk_order.join`: the message's place at the end of its conversation's line. Never fails.
async fn join_line(prefix: &str, sid: &str, key: &str) {
    let joined: R<()> = async {
        let mut conn = redis_with(LINE_TIMEOUT_S, LINE_TIMEOUT_S).await?;
        let line = format!("{prefix}chat:turns:{sid}");
        let _: i64 = redis::cmd("RPUSH")
            .arg(&line)
            .arg(key)
            .query_async(&mut conn)
            .await
            .map_err(|e| e.to_string())?;
        let _: i64 = redis::cmd("EXPIRE")
            .arg(&line)
            .arg(3600)
            .query_async(&mut conn)
            .await
            .map_err(|e| e.to_string())?;
        Ok(())
    }
    .await;
    if let Err(e) = joined {
        eprintln!("chat order: no place taken ({e}) - session={sid}");
    }
}

/// `composition._enqueue_engineer_talk`: the message's place in its conversation's line (`talk_order.join`), then
/// `engineer_talk.apply_async(kwargs=kwargs, task_id=talk_task_id(...))` through queue.rs (`queue::apply_async`: the
/// message as Celery 5.4 and kombu 5.4 write it, `kwargsrepr` and the body included, the publish tried again as Celery's
/// retry policy tries it). `kwargs`: values as a stored document is read (a port's through `stored_json::from_port`). A
/// value queue.rs does not write as Celery does (`queue::writes_exactly`) is refused before anything is written: `fit`
/// hands such a typed message to Python before counting (`talk_foreseen`), and the turns nobody typed never carry one
/// (their text is a Rust str, the faces none, the upload's payload plain, the named faces and an older flow read from
/// the session's columns as `stored_json::loads_for_ports` reads them).
async fn enqueue_talk(sid: &str, key: &str, kwargs: Value) -> R<()> {
    let send = talk_send(sid, key, kwargs)?;
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    join_line(&prefix, sid, key).await;
    crate::queue::apply_async(send).await.map(drop)
}

/// The talk task's `apply_async` call for message `key`: its keyword arguments, `talk_order.talk_task_id`, and no time
/// limit (the task sets none). Err for arguments queue.rs does not write as Celery does.
fn talk_send(sid: &str, key: &str, kwargs: Value) -> R<crate::queue::Send<'static>> {
    let Value::Object(kwargs) = kwargs else {
        return Err("talk_kwargs: no dict".into());
    };
    if !kwargs.values().all(crate::queue::writes_exactly) {
        return Err(
            "the talk task's arguments hold a value queue.rs does not write as Celery does".into(),
        );
    }
    Ok(crate::queue::Send {
        task: "worker.tasks.engineer_talk",
        args: vec![],
        kwargs,
        task_id: Some(format!("engineer-talk-{sid}-{key}")),
        soft_time_limit: None,
        time_limit: None,
        countdown: None,
    })
}

/// What a turn's talk task is asked with besides its words (`ask_with`'s `talk_kwargs` arguments).
struct Asked<'a> {
    owner_id: &'a str,
    faces: &'a Value,
    images: &'a Value,
    source: &'a Value,
    purpose: &'a str,
    named: &'a Value,
    flow: &'a Value,
    running: Option<&'a str>,
}

/// Whether the talk task `ask_with` sends for `words` is sent as Python sends it: its arguments built as `ask_with`
/// builds them (`talk_kwargs`, whose port refuses what it cannot carry) and written by queue.rs as Celery writes them
/// (`talk_send`: `queue::writes_exactly`). Read in `fit`, before counting. (The turn's key is made later: any key of
/// its form writes alike.)
fn talk_foreseen(sid: &str, words: &str, asked: &Asked) -> bool {
    let kwargs = engineer_ask_rs::port::talk_kwargs(
        json!(sid),
        json!(asked.owner_id),
        json!(uuid::Uuid::nil().simple().to_string()),
        json!(words),
        asked.faces.clone(),
        Some(asked.source.clone()),
        json!(asked.purpose),
        asked.named.clone(),
        asked.flow.clone(),
        asked.images.clone(),
        asked.running.is_some(),
        json!(asked.running.unwrap_or_default()),
    );
    kwargs.is_ok_and(|kw| talk_send(sid, "-", stored_json::from_port(kw)).is_ok())
}

// ------------------------------------------------------------------------------------------------ the answer

/// `ChatResponse` as `chat_message` sends it: the reply without the app's lead (and no tool's name), Opus's brief,
/// the part's live card after the turn and whether its plan waits for Proceed. With a run going (`running`): done, the
/// run, and no brief (`_engineer_reply`'s answer while a run goes).
async fn answered(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    reply: Reply,
    running: Option<String>,
) -> Value {
    // `_engineer_reply`'s `held` and `_brief`: Opus's brief on Opus's part, none when the session is gone (or a run goes)
    let brief = match running {
        Some(_) => Ok(None),
        None => owner_now(p, sid, sid_text).await,
    };
    let brief = match brief {
        Ok(Some((_, owner))) if owner.opus == Some(true) => {
            chat_history_rs::port::opus_brief().unwrap_or(Value::Null)
        }
        Ok(None) => Value::Null,
        Ok(Some(_)) => {
            eprintln!("chat: the part changed hands after the turn - session={sid_text}");
            Value::Null
        }
        Err(e) => {
            eprintln!("chat: the session was not read after the turn - session={sid_text}: {e}");
            Value::Null
        }
    };
    let words = |t: &str| -> String {
        engine_text_rs::port::without_tool_names(t.to_owned()).unwrap_or_else(|_| t.to_owned())
    };
    let shown = user_notes_rs::port::without_lead(json!(words(&reply.reply)))
        .ok()
        .and_then(|v| v.as_str().map(str::to_owned))
        .unwrap_or_default();
    // `_live_card(held)`: the card as it stands now; none when it cannot be read (and none when reading it would write
    // what is not written here, `card_view::card_of`: only a write made after the commit, which was foreseen, leads
    // there)
    let card = match owner_now(p, sid, sid_text).await {
        Ok(Some((session, owner))) => {
            let got = match card_view::card_of(&session, sid_text).await {
                Ok(read) => card_view::current(&session, sid_text, &owner, &read).await,
                Err(e) => Err(e),
            };
            got.unwrap_or_else(|e| {
                eprintln!("chat: the part's card was not read: {e}");
                Value::Null
            })
        }
        Ok(None) => Value::Null,
        Err(e) => {
            eprintln!("chat: the card was not read after the turn - session={sid_text}: {e}");
            Value::Null
        }
    };
    let waits = chat_history_rs::port::waits(Some(card.clone())).unwrap_or(false);
    json!({
        "session_id": sid_text,
        "reply": words(&shown),
        "done": running.is_some(),
        "job_id": running,
        "awaiting_confirmation": waits,
        "brief": brief,
        "choices": [],
        "then": null,
        "card": card,
        "restage": false,
        "stage_flow": null,
        "reply_later": reply.key.is_some(),
        "change_of": null,
        "change_faces": [],
        "engineer_reply": reply.key,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    const SID: &str = "0a5e0000-0000-4000-8000-000000000001";
    const KEY: &str = "5f0c3a2e9b8d4c1aa0b1c2d3e4f50617";
    const EMBED: &str = r#"{"callbacks": null, "errbacks": null, "chain": null, "chord": null}"#;

    /// A text as kombu's `json.dumps` writes it.
    fn repr(text: String) -> String {
        stored_json::dumps(&json!(text))
    }

    /// The upload's payload as `GeometrySourceRef.to_payload` gives it, its size given (as `json.dumps` writes it, and
    /// as celery's `saferepr` writes it).
    fn source(size: &str) -> (String, String) {
        let sha = "a".repeat(64);
        (
            format!(
                r#"{{"source_id": "0a90e000-0000-4000-8000-000000000001", "owner_id": "recorder-user", "object_key": "sources/x/Bracket.step", "sha256": "{sha}", "size_bytes": {size}, "original_filename": "Bracket.step", "suffix_hint": ".step"}}"#
            ),
            format!(
                "{{'source_id': '0a90e000-0000-4000-8000-000000000001', 'owner_id': 'recorder-user', 'object_key': \
                 'sources/x/Bracket.step', 'sha256': '{sha}', 'size_bytes': {size}, 'original_filename': \
                 'Bracket.step', 'suffix_hint': '.step'}}"
            ),
        )
    }

    /// The message `enqueue_talk` publishes for talk kwargs stored as `doc` (read as the app reads a stored document):
    /// its route and id, and `kwargsrepr` (`shown`: as kombu's `json.dumps` writes it in the envelope) and the body as
    /// Celery 5.4 and kombu 5.4 write them (each expectation made by `celery.utils.saferepr.saferepr(json.loads(doc),
    /// 1024)` and `kombu.utils.json.dumps` in the repo venv).
    fn check(doc: &str, shown: &str) {
        let kwargs = stored_json::loads_for_ports(doc.as_bytes()).expect("a stored document");
        let send = talk_send(SID, KEY, kwargs).expect("written as Celery writes it");
        let (queue, id, payload) = crate::queue::message(&send).expect("a message");
        assert_eq!(queue, "engineer_talk");
        assert_eq!(id, format!("engineer-talk-{SID}-{KEY}"));
        let want = format!(r#""kwargsrepr": {shown}"#);
        assert!(payload.contains(&want), "{payload}\n  wants {want}");
        for header in [
            r#""argsrepr": "()""#,
            r#""timelimit": [null, null]"#,
            r#""eta": null"#,
        ] {
            assert!(payload.contains(header), "{payload}\n  wants {header}");
        }
        let at = payload.find("\"body\": \"").expect("a body") + 9;
        let body = &payload[at..at + payload[at..].find('"').expect("its end")];
        use base64::Engine as _;
        let body = base64::engine::general_purpose::STANDARD
            .decode(body)
            .expect("base64");
        // (`json.dumps(json.loads(doc))` is `doc` for each of these)
        assert_eq!(
            String::from_utf8(body).expect("ascii"),
            format!("[[], {doc}, {EMBED}]")
        );
    }

    #[test]
    fn the_talk_message_is_what_celery_writes() {
        let (src, src_repr) = source("2048");
        let head = format!(
            r#"{{"session_id": "{SID}", "owner_id": "recorder-user", "key": "{KEY}", "text": "#
        );
        let head_repr = format!(
            "{{'session_id': '{SID}', 'owner_id': 'recorder-user', 'key': '{KEY}', 'text': "
        );
        // a flow through the part holding an int past 64 bits and dicts that read like markers
        check(
            &format!(
                r#"{head}"the flow goes through the elbow", "faces": [], "source": {src}, "purpose": "cfd", "flow": {{"flow_topology": "internal", "intake_patches": [{{"name": "inlet", "type": "inlet", "q": 12345678901234567890123, "m": {{"$int": "5"}}}}, {{"$utf16": [104]}}, {{"$object": {{"a": 1}}}}]}}, "images": []}}"#
            ),
            &repr(format!(
                "{head_repr}'the flow goes through the elbow', 'faces': [], 'source': {src_repr}, 'purpose': 'cfd', \
                 'flow': {{'flow_topology': 'internal', 'intake_patches': [{{...}}, {{...}}, {{...}}]}}, 'images': []}}"
            )),
        );
        // words saferepr cuts at the last space before the limit, a face picked, a named face, a run going
        let words = "long words ".repeat(120);
        check(
            &format!(
                r#"{head}"{}", "faces": [{{"id": "Face_1", "label": "Face 1 \u00b7 flat 2 \u00d7 3 mm", "sig": {{"area_m2": 6e-06, "centroid_m": [0.001, 0.0015, 0.0], "normal": [0.0, 0.0, 1.0]}}}}], "source": {src}, "named": [{{"name": "Bolt holes", "role": "fixed"}}], "images": [], "running": true, "job_id": "0a10b000-0000-4000-8000-000000000004"}}"#,
                words.trim_end()
            ),
            &repr(format!(
                "{head_repr}'{}long...', ...}}",
                "long words ".repeat(80)
            )),
        );
        // half of a surrogate pair in the words, a face's label and a named face; an int past 64 bits and dicts that
        // read like markers where saferepr shows them; NaN and an infinity
        let (big, big_repr) = source("10000000000000000000000");
        check(
            &format!(
                r#"{head}"a\udc80b \ud83d mm", "faces": [{{"id": "Face_1", "label": "Bolt \udcff face 3 \u00b7 flat", "sig": {{"area_m2": 6e-06, "centroid_m": [0.001, 0.0015, 0.0], "normal": [0.0, 0.0, 1.0]}}, "n": 98765432109876543210987, "m": {{"$int": "7"}}}}], "source": {big}, "named": [{{"name": "x\ud800", "role": ""}}], "extra": {{"$num": "NaN"}}, "nan": NaN, "inf": -Infinity, "images": []}}"#
            ),
            &format!(
                r#"{}'a\udc80b \ud83d mm', 'faces': [{{'id': 'Face_1', 'label': 'Bolt \udcff face 3 \u00b7 flat', 'sig': {{...}}, 'n': 98765432109876543210987, 'm': {{...}}}}], 'source': {big_repr}, 'named': [{{'name': 'x\ud800', 'role': ''}}], 'extra': {{'$num': 'NaN'}}, 'nan': nan, 'inf': -inf, 'images': []}}""#,
                repr(head_repr.clone()).trim_end_matches('"')
            ),
        );
        // a long text holding halves, cut in code points (a character past the BMP counts once, a half once)
        let (pair, half) = (r"\ud83d\ude00", r" \udc80");
        check(
            &format!(
                r#"{head}"{}{}", "faces": [], "source": null, "images": []}}"#,
                pair.repeat(500),
                half.repeat(400)
            ),
            &format!(
                r#"{}'{}{}...', ...}}""#,
                repr(head_repr).trim_end_matches('"'),
                pair.repeat(500),
                half.repeat(194)
            ),
        );
    }

    #[test]
    fn values_queue_rs_does_not_write_are_refused() {
        // (a port's -0.0, `{"$num": "-0"}`: Celery writes the float, queue.rs refuses the marker)
        let odd =
            json!({"session_id": SID, "faces": [{"sig": {"normal": [{"$num": "-0"}, 0.0, 1.0]}}]});
        assert!(talk_send(SID, KEY, odd.clone()).is_err());
        assert!(talk_send(SID, KEY, json!([1])).is_err());
        let source =
            json!({"source_id": "0a90e000-0000-4000-8000-000000000001", "size_bytes": 2048});
        let asked = |faces: &Value, flow: &Value, running: Option<&'static str>| -> bool {
            let a = Asked {
                owner_id: "recorder-user",
                faces,
                images: &json!([]),
                source: &source,
                purpose: "cfd",
                named: &json!([]),
                flow,
                running,
            };
            talk_foreseen(SID, "the flow goes through the elbow", &a)
        };
        assert!(!asked(&odd["faces"], &json!({}), None));
        // a port's text holding half of a surrogate pair, an int past 64 bits, a dict that reads like a marker
        let fine = json!([{"id": "Face_1", "label": {"$codepoints": [97, 0xDC80]}, "n": {"$int": "123456789012345678901234"},
            "m": {"$object": {"$int": "5"}}}]);
        let flow = json!({"flow_topology": "internal", "intake_patches": [{"q": {"$int": "12345678901234567890123"}}]});
        assert!(asked(
            &fine,
            &flow,
            Some("0a10b000-0000-4000-8000-000000000004")
        ));
        // words the talk task's port cannot carry (a code point it stands half of a surrogate pair in for)
        let a = Asked {
            owner_id: "recorder-user",
            faces: &json!([]),
            images: &json!([]),
            source: &source,
            purpose: "fea",
            named: &json!([]),
            flow: &json!({}),
            running: None,
        };
        assert!(talk_foreseen(SID, "plain words", &a));
        assert!(!talk_foreseen(SID, "a \u{10F800} b", &a));
    }
}
