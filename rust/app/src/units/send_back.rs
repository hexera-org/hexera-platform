//! `POST /api/v1/simulation/{job_id}/dispute` on a finished run whose conversation is kept, on a part Opus owns: the
//! send-back with words and no mark (`send_change` -> `_to_opus`), and the send-back with marks when the upload's face
//! list is no longer kept (`_tied_marks`: no face map named, or its object gone - face_map.rs `gone`): every mark is
//! said untied (send-back-rs `send_back_lost_told`), no face goes with the turn, and with no words typed the turn is one
//! nobody typed (`_engineer_reply(text=told, pressed=True)`), nothing written in the person's name. The person's words (the comment as typed, stripped)
//! are appended to the conversation as their turn, then Opus is asked as the chat asks it (`chat._engineer_reply` ->
//! `engineer_chat.ask`, with the send-back's facts as the turn's `told`: opus_turn.rs `ask_told` writes the early
//! marker, the kept answer, the slot and pointer, the talk_order line and the engineer_talk Celery message), and the
//! answer carries Opus's key, the run's time and the part's live card (`_card_of` -> `card_press.current`:
//! card_view.rs). The words and the run's time are send-back-rs (`api/v1/send_back.py`: `send_back_told`,
//! `last_run_minutes`); dispute_read.rs reads the run and finds the conversation; this file reads and writes.
//!
//! Python's, decided before anything is counted or written (`foresee`, reads only): a send-back with marks on a session
//! whose face map is kept (they are tied to the upload's faces from it, `_tied_marks`, and the faces they tie go with
//! Opus's turn: opus_turn.rs `ask_as` takes no faces yet), or whose check or map only Python reads; a conversation whose part Opus does not
//! own by `engineer_chat.owns` (the kept route's card and reply, `change_reply.written`'s model call, and a run recorded
//! as Opus's on a session that reads kept: `_brief` then builds the older card); a session held by another owner of
//! the organisation (`_card_of` reads it in the owner's own scope); messages neither a list nor falsy; words holding a
//! NUL (the database refuses them: Python's 500); a card whose reading writes first (the plan record settled, the part check
//! drawn again: card_view::card_of); a flow through the part whose openings are read from its stage (`flow_set`); a
//! record of Opus's only Python's `json.loads` reads; an upload `GeometrySourceRef` refuses (a 500 after the turn was
//! kept). The 409s after `_to_opus` (the kept route's operation, its spend gate and its dispatch) are never reached
//! here. After counting, the run, the conversation and every condition are read again: what changed, or a read that
//! fails, is handed back to Python with the count given back and nothing written; what is locked with the row and found
//! changed too.

use serde_json::{Value, json};

use super::super::card_view::{self, Owner, Session};
use super::opus_turn::{self, stored};
use crate::auth::Principal;

type R<T> = Result<T, String>;

/// `api/v1/simulation.KIND_OPUS`.
const KIND_OPUS: &str = "engineer";

/// The session's columns every condition reads, as one digest (opus_turn.rs reads the same row so).
const ROW_DIGEST: &str = "SELECT md5(ROW(owner_id, organization_id, job_id, purpose, dimensionality, input_kind, \
     messages, intake_gate, intake_patches, geometry_source_id, geometry_interpretation_id)::text) \
     FROM chat_sessions WHERE id = $1";

fn pool() -> R<&'static sqlx::PgPool> {
    crate::db::pool().ok_or_else(|| "database settings unreadable".to_owned())
}

/// The session's owner: `_card_of` reads the session with `get_for_owner(db, sid, owner_id)` (no organisation, so in
/// the owner's own scope).
async fn owner_id(sid: uuid::Uuid) -> R<Option<String>> {
    sqlx::query_scalar("SELECT owner_id FROM chat_sessions WHERE id = $1")
        .bind(sid)
        .fetch_optional(pool()?)
        .await
        .map_err(|e| e.to_string())
}

/// The session's messages with `typed` appended as `append_message(db, sid, "user", typed)` appends it (`list(s.messages
/// or [])`: a falsy value is no message); None when they are neither a list nor falsy (`list()` of anything else is
/// Python's).
fn with_turn(session: &Session, typed: &str) -> Option<Value> {
    let mut messages = match &session.fields["messages"] {
        Value::Array(m) => m.clone(),
        m if !vocabulary_rs::port::truthy(m) => Vec::new(),
        _ => return None,
    };
    messages.push(json!({"role": "user", "content": typed}));
    Some(Value::Array(messages))
}

/// Every condition of the slice, read now (reads only): the session as `_to_opus` read it, and its owner; None when
/// the send-back is Python's.
/// `marked`: the send-back carries marks (with no words typed, no turn of theirs is appended).
async fn fit(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    typed: &str,
    marked: bool,
) -> R<Option<(Session, Owner)>> {
    if typed.contains('\0') || (py_compat::strip(typed).is_empty() && !marked) {
        return Ok(None);
    }
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    if owner_id(sid).await?.as_deref() != Some(p.owner_id.as_str()) {
        return Ok(None);
    }
    let messages = if typed.is_empty() {
        // (no turn appended: the failed line is appended as `append_assistant` reads the column, a list or none)
        if !matches!(session.fields["messages"], Value::Null | Value::Array(_)) {
            return Ok(None);
        }
        session.fields["messages"].clone()
    } else {
        let Some(messages) = with_turn(&session, typed) else {
            return Ok(None);
        };
        messages
    };
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(true) {
        return Ok(None);
    }
    // the card is read after the turn is kept: from the row with the person's words appended
    let mut after = card_view::session_of(sid)
        .await?
        .ok_or("the session went away")?;
    after.fields["messages"] = messages;
    if card_view::card_of(&after, sid_text).await.is_err() {
        return Ok(None);
    }
    if !turn_reads(&session, &owner, sid_text, false).await? {
        return Ok(None);
    }
    Ok(Some((session, owner)))
}

/// Whether Opus's turn on this session reads only what is read here (reads only; Err where a record only Python's
/// `json.loads` reads): the latest view and the question the last turn asked, the purpose, the named faces, an older
/// flow (a flow through the part on the plan's record is read from its stage: Python's), every word the user said, and
/// an upload `GeometrySourceRef` takes; with `unasked`, the conversation's list of the turns nobody typed as well.
pub(in crate::units) async fn turn_reads(
    session: &Session,
    owner: &Owner,
    sid_text: &str,
    unasked: bool,
) -> R<bool> {
    // what `ask` reads: the latest view and the question the last turn asked
    for name in ["owed.json", "plan.json"] {
        stored(&opus_turn::key(sid_text, name)).await?;
    }
    if unasked {
        stored(&opus_turn::key(sid_text, "extras/unasked.json")).await?;
    }
    let before = opus_turn::owed(sid_text).await?;
    if let Some(k) = before.get("key").filter(|k| vocabulary_rs::port::truthy(k))
        && let Some(k) = opus_turn::key_text(k)?
    {
        for name in [
            format!("reply/{k}.json"),
            format!("extras/turn-{k}.json"),
            format!("extras/answer-{k}.json"),
        ] {
            stored(&opus_turn::key(sid_text, &name)).await?;
        }
    }
    let (f, s, c, t) = opus_turn::facts(session, owner);
    let Ok(purpose) = engineer_owner_rs::port::purpose_of_data(f.clone(), s, c, t) else {
        return Ok(false);
    };
    let through = engineer_owner_rs::port::flow_through_data(f.clone()).unwrap_or(false);
    if through && f["analysis"] == json!("internal_cfd") {
        return Ok(false);
    }
    let on_record = purpose != "cfd" && vocabulary_rs::port::truthy(&f["analysis"]);
    if engineer_ask_rs::port::named_of_data(json!(purpose), on_record, f["intake_patches"].clone())
        .is_err()
        || (through && engineer_ask_rs::port::older_flow(f["intake_patches"].clone()).is_err())
        || engineer_ask_rs::port::users_words(f["messages"].clone()).is_err()
    {
        return Ok(false);
    }
    Ok(opus_turn::source_ok(
        &opus_turn::source_payload(session.source_id).await?,
    ))
}

/// Before counting: whether the send-back of `comment` with marks `flags` (as `model_dump(exclude_none=True)` gives
/// them) on session `sid` is this slice's (reads only).
pub(in crate::units) async fn foresee(
    p: &Principal,
    sid: uuid::Uuid,
    comment: &str,
    flags: &[Value],
) -> R<bool> {
    let sid_text = sid.hyphenated().to_string();
    if !flags.is_empty() && super::face_map::gone(&sid_text).await? != Some(true) {
        return Ok(false);
    }
    let typed = py_compat::strip(comment);
    Ok(fit(p, sid, &sid_text, typed, !flags.is_empty())
        .await?
        .is_some())
}

/// `_send_back_words(comment, flags, marks, ...)` of a send-back whose marks no face map ties (none, or no face list
/// kept: `marks_lost`): (the words as typed, the facts told).
fn told_of(
    comment: &str,
    flags: &[Value],
    mode: &str,
    job_text: &str,
    pressed: bool,
) -> R<(String, String)> {
    let told = if flags.is_empty() {
        send_back_rs::port::send_back_told(
            comment.to_owned(),
            mode.to_owned(),
            job_text.to_owned(),
            pressed,
        )?
    } else {
        send_back_rs::port::send_back_lost_told(
            comment.to_owned(),
            Value::Array(flags.to_vec()),
            mode.to_owned(),
            job_text.to_owned(),
            pressed,
        )?
    };
    match told
        .get("$tuple")
        .and_then(Value::as_array)
        .map(Vec::as_slice)
    {
        Some([Value::String(typed), Value::String(told)]) => Ok((typed.clone(), told.clone())),
        _ => Err("_send_back_words: no (typed, told) pair".into()),
    }
}

/// The run's times as `last_run_minutes` takes them (microseconds since the epoch).
pub(in crate::units) struct RunTimes {
    pub(in crate::units) created: Option<i64>,
    pub(in crate::units) started: Option<i64>,
    pub(in crate::units) ended: Option<i64>,
}

/// The send-back after counting. None, with nothing written, when the reads made again find it is Python's after all
/// (the caller gives the count back); else the answer's body (`DisputeOut`).
pub(in crate::units) async fn send_back(
    p: &Principal,
    job_id: uuid::Uuid,
    sid: uuid::Uuid,
    comment: &str,
    flags: &[Value],
    mode: &str,
    times: RunTimes,
) -> R<Option<Value>> {
    let sid_text = sid.hyphenated().to_string();
    let job_text = job_id.hyphenated().to_string();
    // (`_tied_marks` read again: a face map kept since the foresight is Python's, nothing written yet)
    if !flags.is_empty() && super::face_map::gone(&sid_text).await.ok().flatten() != Some(true) {
        return Ok(None);
    }
    let (typed, told) = told_of(comment, flags, mode, &job_text, false)?;
    let minutes = send_back_rs::port::last_run_minutes(times.created, times.started, times.ended)?;
    let col = |e: sqlx::Error| e.to_string();
    let Ok(read): Result<Option<String>, _> = sqlx::query_scalar(ROW_DIGEST)
        .bind(sid)
        .fetch_optional(pool()?)
        .await
    else {
        return Ok(None);
    };
    // (nothing is written yet: a read that fails now, or a record that became one only Python reads, is Python's too)
    let Ok(Some((session, owner))) = fit(p, sid, &sid_text, &typed, !flags.is_empty()).await else {
        return Ok(None);
    };
    if typed.is_empty() {
        // marks and no words: nothing written in the person's name, the turn one nobody typed (`pressed=True`)
        let (reply, key) = turn_reply(p, sid, &sid_text, &session, &owner, &told, "", true).await?;
        let card = card_of(p, sid, &sid_text).await;
        return Ok(Some(answer(
            &job_text,
            flags.len(),
            reply,
            &sid_text,
            minutes,
            card,
            key,
        )));
    }
    // `repo.append_message(db, session.id, "user", typed)` and the commit, under the row lock: the row the conditions
    // were read from, or nothing written
    let mut tx = pool()?.begin().await.map_err(col)?;
    let locked: Option<String> = sqlx::query_scalar(&format!("{ROW_DIGEST} FOR UPDATE"))
        .bind(sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
    if locked.is_none() || locked != read {
        return Ok(None);
    }
    let messages = with_turn(&session, &typed).ok_or("messages: no list")?;
    let written = crate::stored_json::dumps(&crate::stored_json::from_port(messages));
    sqlx::query(
        "UPDATE chat_sessions SET messages = $2::jsonb, updated_at = now() WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .bind(written)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    // `_engineer_reply` on the session as `_to_opus` read it (before the words were appended: the ORM object is
    // detached, its messages as first read)
    let (reply, key) = engineer_reply(p, sid, &sid_text, &session, &owner, &typed, &told).await?;
    let card = card_of(p, sid, &sid_text).await;
    Ok(Some(answer(
        &job_text,
        flags.len(),
        reply,
        &sid_text,
        minutes,
        card,
        key,
    )))
}

/// `DisputeOut` of a send-back that went to Opus: no face tied, and no mark said off the part (the face list is gone,
/// or there is no mark).
fn answer(
    job_text: &str,
    flags: usize,
    reply: String,
    sid_text: &str,
    minutes: Option<i64>,
    card: Value,
    key: Option<String>,
) -> Value {
    json!({
        "job_id": null,
        "dispute_of": job_text,
        "flags": flags,
        "kind": KIND_OPUS,
        "reply": reply,
        "faces": [],
        "marks_not_on_the_part": [],
        "session_id": sid_text,
        "last_run_minutes": minutes,
        "card": card,
        "engineer_reply": key,
    })
}

/// The session an older change card's send-back is pressed on, when everything `_to_opus(..., pressed=True)` reads of
/// it past the run is read here (reads only): Opus owns the part, its messages are a list (or none: SQL or JSON null) the
/// failed line can be appended to, its card reads without writing (`_card_of`), and Opus's turn reads only what `turn_reads` reads. None
/// when it is Python's.
pub(in crate::units) async fn press_fits(
    sid: uuid::Uuid,
    sid_text: &str,
) -> R<Option<(Session, Owner)>> {
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(None);
    };
    // (the failed line is appended as `append_assistant` reads the column: a list or none; another falsy value, which
    // `list(s.messages or [])` takes as none, is Python's)
    if !matches!(session.fields["messages"], Value::Null | Value::Array(_)) {
        return Ok(None);
    }
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(true) || card_view::card_of(&session, sid_text).await.is_err() {
        return Ok(None);
    }
    if !turn_reads(&session, &owner, sid_text, false).await? {
        return Ok(None);
    }
    Ok(Some((session, owner)))
}

/// `_to_opus(job_id, body, pressed=True)` on a session `press_fits` took, a send-back with no mark or with marks no face
/// map ties (the caller found it gone: face_map.rs `gone`, every mark said untied): nothing is written in
/// the person's name (`_send_back_words(..., pressed=True)`: the card's words are told as what was sent, the turn's
/// text), Opus is asked as a press asks (`_engineer_reply(text=told, faces=[], session=session, pressed=True)`), and the
/// card is read as `_card_of` reads it (the press does not use it). `DisputeOut.reply`: "" once Opus has the turn, else
/// the plain line kept in the conversation.
#[expect(clippy::too_many_arguments, reason = "_to_opus's own keywords")]
pub(in crate::units) async fn press_reply(
    p: &Principal,
    sid: uuid::Uuid,
    session: &Session,
    owner: &Owner,
    comment: &str,
    flags: &[Value],
    mode: &str,
    job_text: &str,
) -> R<String> {
    let sid_text = sid.hyphenated().to_string();
    let (typed, told) = told_of(comment, flags, mode, job_text, true)?;
    if !typed.is_empty() {
        return Err("send_back_told: a press carries typed words".into());
    }
    let (reply, _) = turn_reply(p, sid, &sid_text, session, owner, &told, "", true).await?;
    card_of(p, sid, &sid_text).await;
    Ok(reply)
}

/// `chat._engineer_reply(..., text=typed, faces=[], session=session, told=told)`: every word said so far in place of the
/// typed ones when Opus's first plan never came, `ask` once more when the turn could not be queued, the plain line
/// when it still could not. (reply, key).
async fn engineer_reply(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    session: &Session,
    owner: &Owner,
    typed: &str,
    told: &str,
) -> R<(String, Option<String>)> {
    turn_reply(p, sid, sid_text, session, owner, typed, told, false).await
}

/// `chat._engineer_reply(..., text=text, faces=[], session=session, told=told | pressed=True)` with no run: as
/// `engineer_reply`, the turn asked with `told` or as a press's (`opus_turn::ask_as`).
#[expect(clippy::too_many_arguments, reason = "_engineer_reply's own keywords")]
async fn turn_reply(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    session: &Session,
    owner: &Owner,
    typed: &str,
    told: &str,
    pressed: bool,
) -> R<(String, Option<String>)> {
    let mut text = typed.to_owned();
    if opus_turn::no_card_yet(session, sid_text, true).await {
        let state = opus_turn::card_state(sid_text).await?;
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
        key = opus_turn::ask_as(p, sid_text, session, owner, &text, None, told, pressed).await?;
        if !key.is_empty() {
            break;
        }
    }
    if !key.is_empty() {
        return Ok((String::new(), Some(key)));
    }
    eprintln!("chat: Opus's turn could not be queued - session={sid_text}");
    let failed = if opus_turn::no_card_yet(session, sid_text, true).await {
        chat_history_rs::port::NO_PLAN_YET
    } else {
        chat_history_rs::port::NO_ANSWER
    };
    opus_turn::append_assistant(sid, failed).await?;
    Ok((failed.to_owned(), None))
}

/// `_card_of`: the part's live card for the answer (the session in its owner's own scope, `card_press.current`), null
/// when there is none or it cannot be read (logged, as Python logs it).
pub(in crate::units) async fn card_of(p: &Principal, sid: uuid::Uuid, sid_text: &str) -> Value {
    let got: R<Value> = async {
        if owner_id(sid).await?.as_deref() != Some(p.owner_id.as_str()) {
            return Ok(Value::Null);
        }
        let Some(held) = card_view::session_of(sid).await? else {
            return Ok(Value::Null);
        };
        let owner = card_view::owner_of(&held, sid_text).await?;
        if owner.opus != Some(true) {
            return Err("the part changed hands after the send-back".into());
        }
        let read = card_view::card_of(&held, sid_text).await?;
        card_view::current(&held, sid_text, &owner, &read).await
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("change request: the card was not read - session={sid_text}: {e}");
        Value::Null
    })
}
