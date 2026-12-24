//! `POST /api/v1/chat/message` on a part Opus owns at the plan step, with no run, typed words (no faces, no
//! attachments), with or without a context: `_chat_turn` -> `msg.accept` (the message appended under the row lock; Opus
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
pub(super) async fn source_payload(source_id: Option<uuid::Uuid>) -> R<Value> {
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
pub(super) fn source_ok(payload: &Value) -> bool {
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
    // `_carried_here(locked, (), faces)`: the faces as kept (`user_notes.carried`; an attached file is Python's)
    let extra = match user_notes_rs::port::carried(json!({"attachments": [], "faces": faces})) {
        Ok(Value::Object(extra)) => extra,
        _ => return Ok(None),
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
    if engineer_ask_rs::port::named_of_data(json!(purpose), on_record, f["intake_patches"].clone())
        .is_err()
        || (through && engineer_ask_rs::port::older_flow(f["intake_patches"].clone()).is_err())
    {
        return Ok(None);
    }
    // (`GeometrySourceRef.from_row` raising in `ask` is a 500 after the message was kept: Python's)
    if !source_ok(&source_payload(session.source_id).await?) {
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

/// Before counting: whether the message is this slice's (reads only).
pub(super) async fn foresee(
    p: &Principal,
    sid: uuid::Uuid,
    content: &str,
    context: Option<&Value>,
) -> R<bool> {
    foresee_with(p, sid, content, context, &json!([])).await
}

/// `foresee` for a message carrying `faces`: the faces as `_picked_faces` kept them (face_pick.verify's rows).
pub(in crate::units) async fn foresee_with(
    p: &Principal,
    sid: uuid::Uuid,
    content: &str,
    context: Option<&Value>,
    faces: &Value,
) -> R<bool> {
    let sid_text = sid.hyphenated().to_string();
    Ok(fit(p, sid, &sid_text, content, context, faces)
        .await?
        .is_some())
}

/// The turn after counting. None, with nothing written, when the reads under the row lock found the message is
/// Python's after all; else the answer's body.
pub(super) async fn turn(
    p: &Principal,
    sid: uuid::Uuid,
    content: &str,
    context: Option<&Value>,
) -> R<Option<Value>> {
    turn_with(p, sid, content, context, &json!([])).await
}

/// `turn` for a message carrying `faces` (as kept by `_picked_faces`): appended with them (`_carried_here`) and asked
/// with them (`_engineer_reply(faces=...)` -> the talk task's `faces`).
pub(in crate::units) async fn turn_with(
    p: &Principal,
    sid: uuid::Uuid,
    content: &str,
    context: Option<&Value>,
    faces: &Value,
) -> R<Option<Value>> {
    let sid_text = sid.hyphenated().to_string();
    let ctx = kept_context(context)?;
    keep_unasked_before(p, sid, &sid_text).await;
    let Some(fit) = accept(p, sid, &sid_text, content, context, faces).await? else {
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
     messages, intake_gate, intake_patches, geometry_source_id, geometry_interpretation_id)::text) \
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
) -> R<Option<Fit>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let read: Option<String> = sqlx::query_scalar(ROW_DIGEST)
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
    // (nothing is written yet: a record that became one only Python reads since the foresight is Python's too)
    let Ok(Some(fit)) = fit(p, sid, sid_text, content, context, faces).await else {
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
/// `running`: the run going, which the turn is asked with (`job_id`); `faces`: the faces the message carries.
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
        key = ask_with(
            p, sid_text, session, owner, &text, ctx, "", false, running, faces,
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
            engineer_state_rs::port::image_rows(json!([]))?,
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

/// `celery_app.BROKER_CONNECT_TIMEOUT_SECONDS` and `BROKER_SOCKET_TIMEOUT_SECONDS`: the producer's Redis timeouts.
const BROKER_CONNECT_S: u64 = 10;
const BROKER_SOCKET_S: u64 = 30;
/// `talk_order._default_client`: `sync_client(socket_timeout=5, socket_connect_timeout=5)`.
const LINE_TIMEOUT_S: u64 = 5;
/// Celery's `task_publish_retry_policy` (its defaults): the publish tried again 3 times, waiting 0, 0.2 and 0.4 s.
const PUBLISH_WAITS_MS: [u64; 3] = [0, 200, 400];

/// A Redis connection with Python's timeouts for it.
async fn redis_with(connect_s: u64, socket_s: u64) -> R<redis::aio::MultiplexedConnection> {
    let client = redis::Client::open(optional_env("REDIS_URL", "redis://localhost:6379/0"))
        .map_err(|e| e.to_string())?;
    let config = redis::AsyncConnectionConfig::new()
        .set_connection_timeout(std::time::Duration::from_secs(connect_s))
        .set_response_timeout(std::time::Duration::from_secs(socket_s));
    client
        .get_multiplexed_async_connection_with_config(&config)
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
/// `engineer_talk.apply_async(kwargs=kwargs, task_id=talk_task_id(...))` written as kombu's Redis transport writes it
/// (`json.dumps` of the envelope, the body `json.dumps` of `[args, kwargs, embed]` in base64, `kwargsrepr` celery's
/// `saferepr`), the publish tried again as Celery's retry policy tries it.
async fn enqueue_talk(sid: &str, key: &str, kwargs: Value) -> R<()> {
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    join_line(&prefix, sid, key).await;
    let Value::Object(kw) = kwargs else {
        return Err("talk_kwargs: no dict".into());
    };
    let send = crate::queue::Send {
        task: "worker.tasks.engineer_talk",
        args: vec![],
        kwargs: kw.clone(),
        task_id: Some(format!("engineer-talk-{sid}-{key}")),
        soft_time_limit: None,
        time_limit: None,
        countdown: None,
    };
    let (queue, _, envelope) = crate::queue::message(&send)?;
    let mut envelope: Value = serde_json::from_str(&envelope).map_err(|e| e.to_string())?;
    let kwargs = Value::Object(kw);
    let body =
        json!([[], kwargs, {"callbacks": null, "errbacks": null, "chain": null, "chord": null}]);
    envelope["body"] = json!(base64_text(stored_json::dumps(&body).as_bytes()));
    envelope["headers"]["kwargsrepr"] = json!(saferepr(&kwargs, 1024));
    let payload = stored_json::dumps(&envelope);
    // (kombu's `ensure` asks again only after a connection error: a reply refusing the command fails at once)
    let recoverable = |e: &redis::RedisError| {
        e.is_io_error() || e.is_timeout() || e.is_connection_dropped() || e.is_connection_refusal()
    };
    let publish = || async {
        let client = redis::Client::open(optional_env("REDIS_URL", "redis://localhost:6379/0"))
            .map_err(|e| (false, e.to_string()))?;
        let config = redis::AsyncConnectionConfig::new()
            .set_connection_timeout(std::time::Duration::from_secs(BROKER_CONNECT_S))
            .set_response_timeout(std::time::Duration::from_secs(BROKER_SOCKET_S));
        let failed = |e: redis::RedisError| (recoverable(&e), e.to_string());
        let mut conn = client
            .get_multiplexed_async_connection_with_config(&config)
            .await
            .map_err(failed)?;
        let _: i64 = redis::cmd("SADD")
            .arg(format!("{prefix}_kombu.binding.{queue}"))
            .arg(format!("{queue}\x06\x16\x06\x16{queue}"))
            .query_async(&mut conn)
            .await
            .map_err(failed)?;
        let _: i64 = redis::cmd("LPUSH")
            .arg(format!("{prefix}{queue}"))
            .arg(&payload)
            .query_async(&mut conn)
            .await
            .map_err(failed)?;
        Ok::<(), (bool, String)>(())
    };
    let mut got = publish().await;
    for wait in PUBLISH_WAITS_MS {
        match &got {
            Err((true, _)) => {}
            _ => break,
        }
        tokio::time::sleep(std::time::Duration::from_millis(wait)).await;
        got = publish().await;
    }
    got.map_err(|(_, e)| e)
}

fn base64_text(bytes: &[u8]) -> String {
    use base64::Engine;
    base64::engine::general_purpose::STANDARD.encode(bytes)
}

/// One of celery's `reprstream` tokens.
enum Tok<'a> {
    /// a literal: its text, whether a cut-off repr drops it, and the depth it changes
    Lit(&'static str, bool, i32),
    Key(&'a str),
    Val(&'a Value),
    /// `_dirty`: the end of a container's items
    Dirty,
}

/// `celery.utils.text.truncate`.
fn truncate(s: &str, maxlen: Option<i64>) -> String {
    match maxlen {
        Some(n) if n != 0 && i64::try_from(s.chars().count()).unwrap_or(i64::MAX) >= n => {
            let head: String = s.chars().take(usize::try_from(n).unwrap_or(0)).collect();
            let kept = head.rsplit_once(' ').map_or(head.as_str(), |(a, _)| a);
            format!("{kept}...")
        }
        _ => s.to_owned(),
    }
}

/// `_format_chars`: a str quoted as celery's saferepr quotes it (only `'` escaped).
fn quoted(s: &str, maxlen: Option<i64>) -> String {
    format!("'{}'", truncate(s, maxlen).replace('\'', "\\'"))
}

/// `celery.utils.saferepr.saferepr(o, maxlen)` (maxlevels 3) of a JSON value: the streaming repr celery writes as a
/// task's `kwargsrepr`.
fn saferepr(o: &Value, maxlen: i64) -> String {
    const MAXLEVELS: i32 = 3;
    let mut maxlen = Some(maxlen);
    // the stream, next token last
    let mut stream: Vec<Tok> = vec![Tok::Val(o)];
    let mut level = 0;
    let mut out = String::new();
    while let Some(tok) = stream.pop() {
        // `reprstream`: a container is opened into its tokens (or `{...}` past the levels); the rest are yielded
        let text = match tok {
            Tok::Dirty => continue,
            Tok::Lit(text, truncates, direction) => {
                level += direction;
                (Some((text, truncates)), None)
            }
            Tok::Key(k) => (None, Some(quoted(k, maxlen))),
            Tok::Val(v) => match v {
                Value::String(s) => (None, Some(quoted(s, maxlen))),
                Value::Array(items) => {
                    if level >= MAXLEVELS {
                        (None, Some(truncate("[...]", maxlen)))
                    } else {
                        stream.push(Tok::Lit("]", false, -1));
                        stream.push(Tok::Dirty);
                        for (i, x) in items.iter().enumerate().rev() {
                            if i + 1 < items.len() {
                                stream.push(Tok::Lit(", ", true, 0));
                            }
                            stream.push(Tok::Val(x));
                        }
                        stream.push(Tok::Lit("[", false, 1));
                        continue;
                    }
                }
                Value::Object(m) => {
                    if level >= MAXLEVELS {
                        (None, Some(truncate("{...}", maxlen)))
                    } else {
                        stream.push(Tok::Lit("}", false, -1));
                        stream.push(Tok::Dirty);
                        let n = m.len();
                        for (i, (k, x)) in m.iter().enumerate().rev() {
                            if i + 1 < n {
                                stream.push(Tok::Lit(", ", true, 0));
                            }
                            stream.push(Tok::Val(x));
                            stream.push(Tok::Lit(": ", true, 0));
                            stream.push(Tok::Key(k));
                        }
                        stream.push(Tok::Lit("{", false, 1));
                        continue;
                    }
                }
                // numbers, bools and None: `str(val)` / `repr(val)`, then `truncate`
                other => (None, Some(truncate(&py_compat::repr(other), maxlen))),
            },
        };
        // `_saferepr`: past the length, ", ..." and the closing literals still in the stream
        if maxlen.is_some_and(|n| n <= 0) {
            out.push_str(", ...");
            for rest in stream.iter().rev() {
                if let Tok::Lit(text, false, _) = rest {
                    out.push_str(text);
                }
            }
            break;
        }
        let val = match text {
            (Some((lit, _)), _) => lit.to_owned(),
            (None, Some(s)) => s,
            (None, None) => String::new(),
        };
        out.push_str(&val);
        if let Some(n) = maxlen.as_mut() {
            *n -= i64::try_from(val.chars().count()).unwrap_or(i64::MAX);
        }
    }
    out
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

    #[test]
    fn saferepr_writes_what_celery_writes() {
        let kw = json!({"session_id": "s", "owner_id": "o", "key": "k", "text": "x".repeat(50),
            "faces": [{"id": "Face_1", "label": "a"}], "source": {"source_id": "a", "size_bytes": 5},
            "flow": {"flow_topology": "internal", "intake_patches": [{"name": "in", "type": "inlet", "x": {"y": [1]}}]},
            "images": [], "u": "é✓"});
        assert_eq!(
            saferepr(&kw, 1024),
            format!(
                "{{'session_id': 's', 'owner_id': 'o', 'key': 'k', 'text': '{}', 'faces': [{{'id': 'Face_1', \
                 'label': 'a'}}], 'source': {{'source_id': 'a', 'size_bytes': 5}}, 'flow': {{'flow_topology': \
                 'internal', 'intake_patches': [{{...}}]}}, 'images': [], 'u': 'é✓'}}",
                "x".repeat(50)
            )
        );
        let long = json!({"session_id": "s", "text": "y".repeat(2000), "images": [], "n": null, "b": true, "f": 1.5});
        let got = saferepr(&long, 1024);
        assert!(got.ends_with("...', ...}"), "{got}");
        assert_eq!(saferepr(&json!({"a": "it's"}), 1024), r"{'a': 'it\'s'}");
        assert_eq!(
            saferepr(&json!({"n": null, "b": false, "f": 1e16}), 1024),
            "{'n': None, 'b': False, 'f': 1e+16}"
        );
    }

    #[test]
    fn truncate_cuts_at_the_last_space() {
        assert_eq!(truncate("ab cd ef", Some(5)), "ab...");
        assert_eq!(truncate("abcdef", Some(3)), "abc...");
        assert_eq!(truncate("abc", Some(3)), "abc...");
        assert_eq!(truncate("abc", Some(4)), "abc");
        assert_eq!(truncate("abc", None), "abc");
    }
}
