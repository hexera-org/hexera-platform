//! `POST /api/v1/simulation/{job_id}/dispute` on a finished run whose conversation is kept, on a part Opus owns: the
//! send-back with words and no mark (`send_change` -> `_to_opus`), and the send-back with marks (`_tied_marks`,
//! face_map.rs `tie`: face-reads-rs `tied_on` - each mark by the faces it picked, or by where it is through face-hits-rs's
//! `face_at`; with no face map kept every mark is said untied, send-back-rs `send_back_lost_told`, else each by the faces
//! it ties, `send_back_marks_told`): the faces the marks tie go with Opus's turn (`opus_turn::ask_with`) and in the
//! answer, with the marks on no face of the part; with no words typed the turn is one nobody typed
//! (`_engineer_reply(text=told, pressed=True)`), nothing written in the person's name. The person's words (the comment as typed, stripped)
//! are appended to the conversation as their turn, then Opus is asked as the chat asks it (`chat._engineer_reply` ->
//! `engineer_chat.ask`, with the send-back's facts as the turn's `told`: opus_turn.rs `ask_told` writes the early
//! marker, the kept answer, the slot and pointer, the talk_order line and the engineer_talk Celery message), and the
//! answer carries Opus's key, the run's time and the part's live card (`_card_of` -> `card_press.current`:
//! card_view.rs; on a colleague's session of the organisation none: `_card_of` reads in the caller's own scope, while
//! the turn is asked as the caller's, `engineer_chat.ask(owner_id=...)`). The words and the run's time are send-back-rs (`api/v1/send_back.py`: `send_back_told`,
//! `last_run_minutes`); dispute_read.rs reads the run and finds the conversation; this file reads and writes.
//!
//! Python's, decided before anything is counted or written (`foresee`, reads only): a send-back with marks on a session
//! whose check or map only Python reads, or whose tied faces' signatures JSON cannot hold; a conversation whose part Opus does not
//! own by `engineer_chat.owns` (the kept route's card and reply, `change_reply.written`'s model call, and a run recorded
//! as Opus's on a session that reads kept: `_brief` then builds the older card); messages neither a list nor falsy; words holding a
//! NUL (the database refuses them: Python's 500); a card whose reading writes first (the plan record settled, the part check
//! drawn again: card_view::card_of); a flow through the part whose openings are read from its stage (`flow_set`); a
//! record of Opus's only Python's `json.loads` reads; an upload `GeometrySourceRef` refuses (a 500 after the turn was
//! kept). The 409s after `_to_opus` (the kept route's operation, its spend gate and its dispatch) are never reached
//! here. After counting, the run, the conversation and every condition are read again: what changed, or a read that
//! fails, is handed back to Python with the count given back and nothing written; what is locked with the row and found
//! changed too.

use serde_json::{Value, json};

use super::super::card_view::{self, Owner, Session};

/// The dispute on a part no Opus path owns (`_to_opus` answered None): the older path's outcomes Rust answers.
#[path = "kept_change.rs"]
pub(in crate::units) mod kept_change;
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

/// Every condition of the slice, read now (reads only): the session as `_to_opus` read it, and its owner; Err(why) when
/// the send-back is Python's.
/// `marked`: the send-back carries marks (with no words typed, no turn of theirs is appended).
async fn fit(
    sid: uuid::Uuid,
    sid_text: &str,
    typed: &str,
    marked: bool,
) -> R<Result<Fit, &'static str>> {
    if py_compat::strip(typed).is_empty() && !marked {
        return Ok(Err("no words and no mark"));
    }
    let Some(session) = card_view::session_of(sid).await? else {
        return Ok(Err("a session read otherwise"));
    };
    if typed.contains('\0') {
        // the words appended as the person's turn (`append_message`, whatever the messages' shape: `list()` of
        // them or its TypeError) and the commit that the database refuses (jsonb holds no NUL): Python's 500, nothing
        // written, on a part Opus owns by its session (on another, the kept route or `_run_is_opus` is Python's)
        let owner = card_view::owner_of(&session, sid_text).await?;
        return Ok(if owner.opus == Some(true) {
            Ok(Fit::Fails)
        } else {
            Err("words holding a NUL off Opus's part")
        });
    }
    // (a colleague's session of the organisation is sent back the same way: Opus's turn carries the caller as its
    // owner, as `engineer_chat.ask(owner_id=...)` does, and `_card_of` reads the session in the caller's own scope -
    // none, so no card: `card_of` below)
    let messages = if typed.is_empty() {
        // (no turn appended: the failed line is appended as `append_assistant` reads the column, a list or none)
        if !matches!(session.fields["messages"], Value::Null | Value::Array(_)) {
            return Ok(Err("messages neither a list nor none"));
        }
        session.fields["messages"].clone()
    } else {
        let Some(messages) = with_turn(&session, typed) else {
            return Ok(Err("messages neither a list nor falsy"));
        };
        messages
    };
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(true) {
        return Ok(Err("a part Opus does not own"));
    }
    // the card is read after the turn is kept: from the row with the person's words appended
    let mut after = card_view::session_of(sid)
        .await?
        .ok_or("the session went away")?;
    after.fields["messages"] = messages;
    if card_view::card_of(&after, sid_text).await.is_err() {
        return Ok(Err("a card whose reading writes first"));
    }
    if !turn_reads(&session, &owner, sid_text, false).await? {
        return Ok(Err("a turn reading what only Python reads"));
    }
    Ok(Ok(Fit::Turn(Box::new(session), owner)))
}

/// What `fit` finds the send-back does.
enum Fit {
    /// Opus's turn on this session, with its owner.
    Turn(Box<Session>, Owner),
    /// The person's words cannot be kept: `append_message`'s commit fails (Python's 500), nothing written.
    Fails,
}

/// What `foresee` finds the send-back does, when it is this slice's.
pub(in crate::units) enum Foreseen {
    /// Opus is asked (`send_back`).
    SendBack,
    /// Python's 500 before anything is written (words holding a NUL).
    Fails,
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

/// Before counting: what the send-back of `comment` with marks `flags` (as `model_dump(exclude_none=True)` gives them)
/// on session `sid` does when it is this slice's (reads only); Err(why) when it is Python's (logged, so a check can say
/// why).
pub(in crate::units) async fn foresee(
    sid: uuid::Uuid,
    comment: &str,
    flags: &[Value],
) -> R<Result<Foreseen, &'static str>> {
    let sid_text = sid.hyphenated().to_string();
    let why = if !flags.is_empty() && super::face_map::tie(&sid_text, flags).await?.is_none() {
        Err("marks only Python ties")
    } else {
        let typed = py_compat::strip(comment);
        fit(sid, &sid_text, typed, !flags.is_empty())
            .await?
            .map(|f| match f {
                Fit::Turn(..) => Foreseen::SendBack,
                Fit::Fails => Foreseen::Fails,
            })
    };
    if let Err(why) = why {
        eprintln!("dispute: the send-back is Python's ({why}) - session={sid_text}");
    }
    Ok(why)
}

/// `_send_back_words(comment, flags, marks, ...)`: (the words as typed, the facts told); `marks` as `_tied_marks` tied
/// them (none with no mark).
fn told_of(
    comment: &str,
    flags: &[Value],
    marks: Option<&super::face_map::Tied>,
    mode: &str,
    job_text: &str,
    pressed: bool,
) -> R<(String, String)> {
    let (comment, mode, job) = (comment.to_owned(), mode.to_owned(), job_text.to_owned());
    let all = || Value::Array(flags.to_vec());
    let told = match marks {
        None => send_back_rs::port::send_back_told(comment, mode, job, pressed)?,
        Some(m) if m.lost => {
            send_back_rs::port::send_back_lost_told(comment, all(), mode, job, pressed)?
        }
        Some(m) => send_back_rs::port::send_back_marks_told(
            comment,
            all(),
            Value::Array(m.per_mark.clone()),
            mode,
            job,
            pressed,
        )?,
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

/// `_tied_marks(sid, flags)` for a send-back with marks (None: no mark); Err(()) when only Python ties them.
pub(in crate::units) async fn marks_of(
    sid_text: &str,
    flags: &[Value],
) -> Result<Option<super::face_map::Tied>, ()> {
    if flags.is_empty() {
        return Ok(None);
    }
    match super::face_map::tie(sid_text, flags).await {
        Ok(Some(t)) => Ok(Some(t)),
        _ => Err(()),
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
    // (`_tied_marks` read again: marks only Python ties now are Python's, nothing written yet)
    let Ok(marks) = marks_of(&sid_text, flags).await else {
        return Ok(None);
    };
    let (typed, told) = told_of(comment, flags, marks.as_ref(), mode, &job_text, false)?;
    let faces = marks
        .as_ref()
        .map_or_else(|| json!([]), |m| m.faces.clone());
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
    let Ok(Ok(Fit::Turn(session, owner))) = fit(sid, &sid_text, &typed, !flags.is_empty()).await
    else {
        return Ok(None);
    };
    if typed.is_empty() {
        // marks and no words: nothing written in the person's name, the turn one nobody typed (`pressed=True`)
        let (reply, key) =
            turn_reply(p, sid, &sid_text, &session, &owner, &told, "", true, &faces).await?;
        let card = card_of(p, sid, &sid_text).await;
        let said = Said {
            flags: flags.len(),
            marks: marks.as_ref(),
            minutes,
            card,
            key,
        };
        return Ok(Some(answer(&job_text, reply, &sid_text, said)));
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
    let (reply, key) = turn_reply(
        p, sid, &sid_text, &session, &owner, &typed, &told, false, &faces,
    )
    .await?;
    let card = card_of(p, sid, &sid_text).await;
    let said = Said {
        flags: flags.len(),
        marks: marks.as_ref(),
        minutes,
        card,
        key,
    };
    Ok(Some(answer(&job_text, reply, &sid_text, said)))
}

/// What the answer says beside the reply.
struct Said<'a> {
    flags: usize,
    marks: Option<&'a super::face_map::Tied>,
    minutes: Option<i64>,
    card: Value,
    key: Option<String>,
}

/// `DisputeOut` of a send-back that went to Opus: the faces the marks tie (`DisputeFace`: id, label) and the marks on no
/// face of the part (none when the face list is gone).
fn answer(job_text: &str, reply: String, sid_text: &str, said: Said<'_>) -> Value {
    let faces: Vec<Value> = said
        .marks
        .and_then(|m| m.faces.as_array().cloned())
        .unwrap_or_default()
        .iter()
        .map(|f| {
            let label = f
                .get("label")
                .filter(|l| vocabulary_rs::port::truthy(l))
                .cloned();
            json!({"id": f["id"], "label": label.unwrap_or_else(|| json!(""))})
        })
        .collect();
    let untied = said
        .marks
        .filter(|m| !m.lost)
        .map_or_else(Vec::new, |m| m.untied.clone());
    json!({
        "job_id": null,
        "dispute_of": job_text,
        "flags": said.flags,
        "kind": KIND_OPUS,
        "reply": reply,
        "faces": faces,
        "marks_not_on_the_part": untied,
        "session_id": sid_text,
        "last_run_minutes": said.minutes,
        "card": said.card,
        "engineer_reply": said.key,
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
    marks: Option<&super::face_map::Tied>,
    mode: &str,
    job_text: &str,
) -> R<String> {
    let sid_text = sid.hyphenated().to_string();
    let (typed, told) = told_of(comment, flags, marks, mode, job_text, true)?;
    if !typed.is_empty() {
        return Err("send_back_told: a press carries typed words".into());
    }
    let faces = marks.map_or_else(|| json!([]), |m| m.faces.clone());
    let (reply, _) = turn_reply(p, sid, &sid_text, session, owner, &told, "", true, &faces).await?;
    card_of(p, sid, &sid_text).await;
    Ok(reply)
}

/// `chat._engineer_reply(..., text=text, faces=faces, session=session, told=told | pressed=True)` with no run: every word
/// said so far in place of the typed ones when Opus's first plan never came, the turn asked with `told` or as a press's
/// with the faces the marks tie (`opus_turn::ask_with`), once more when it could not be queued, the plain line when it
/// still could not. (reply, key).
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
    faces: &Value,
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
        key = opus_turn::ask_with(
            p, sid_text, session, owner, &text, None, told, pressed, None, faces,
        )
        .await?;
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
