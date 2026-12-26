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
//! With no run at all (agent BB), the two turns the authority leaves to the reply writer after its lock (intake_settle.rs
//! decides them): `STAGE_UNIT` (the file's unit all the part check waits for: `_before_route_reply` ->
//! `reply_writer.unit_holds`, the writer's words then the unit question, or the question alone) and `STAGE_CHECKING`
//! (the part check being drawn: `_while_checking_reply` -> `reply_writer.while_checking`, the drawing mark then the
//! writer's words, or the hold's wait line), each told the part's facts (`reply_writer.part_facts`, read before the
//! turn) and kept in the conversation (`append_message`), answered with `done` false and no run. The part's facts and
//! names come from `model_spec._facts` (agent FF): the check's parts table with the stored parts model's boxes and hole
//! spots (`facts_of` -> model-spec-facts-rs `facts_seen`, `measured_facts` over the table), else the proposal's one body.
//!
//! And the hold's own turns with no run (agent FF; `_settle_geometry_hold` with no writer, intake_settle.rs `Hold`),
//! decided again under the row lock and written there with the message: the wait line alone to words owed no answer;
//! the check-failed line (`CHECK_FAILED_LINE`, with its two buttons, `choices_for`); a step of a failed check run again
//! (by itself once when its worker went away, or because the words ask for it) by the geometry service's `run_again`,
//! answered with the hold's line drawn from the check as the write left it, or the check-failed line when it could not
//! be queued; the naming queued by the geometry service's `queue_naming` with the hold's line (withdrawn when the commit
//! then fails; not queued: Python's, nothing written) - for a typed answer to the purpose question with the intake
//! model's sentence said back before it (CFDREQ-37, agent JJ: `step_ack.sentence` over `call_intake_model` "StepAck",
//! 3 s in all, the guard, the plain sentence; asked under the row lock as Python asks it); each with the note owed when
//! the unit is left to the stage (`unit_to_stage`, `uc.ON_STAGE`).
//!
//! The decisions are ports: reply-reads-rs (agents/intake/reply_reads.py: the running note, the app's facts, the
//! bodies' names, the one-body facts of a check with no parts table, the run's state), model-spec-facts-rs
//! (`facts_seen`), reply-note-rs (`wants_views`, `with_part_names`, `messages_for`), reply-plan-rs (`part_check_of`,
//! `one_story`), reply-guard-rs (`check`, `leaks`, `without_internal`), part-matches-notes-rs (`parts_seen`),
//! check-again-rs (`asks_check_again`, `carried_on`), card-view-rs through card_view.rs (`kept_foresee`,
//! `kept_synced`: the older routes' card sync when the card is read after the reply - nothing, the card taken back, or
//! the plan's card put up, card_kept.rs over units/plan_brief.rs - then `kept_current`); this file reads, writes and asks.
//!
//! Everything else is Python's, foreseen before counting from reads only (`fit`): the model layer not installed; a
//! session not the caller's own in scope; turns nobody typed that ended (their replies are kept first); no run going,
//! or a run Python's reads raise on; a date the ORM cannot hold on the session, its upload, the run or its artifacts
//! (`accept` raises); a part Opus owns (opus_turn.rs) or whose owner is not read as data; a card whose `sync_plan`
//! does what card_kept.rs leaves to Python, now or by the time the card is read after the reply (`CARD_AHEAD_S`: a
//! starting card's window closing; a put that would replace the card in front, a part with a study, a brief only
//! Python builds), or whose records only Python reads; for the writer's turns: a model spec record (`parts_as_set` reads the user's
//! model: the treatments, the spec), a parts model only Python's `json.loads` reads (its `RecursionError` escapes
//! `_facts`), a value the ports do not carry (a str holding U+10F800..U+10FFFF), words that want the part's views
//! (`with_part_seen` / `part_views`: pictures and the vision look); a check record only Python reads; with no run,
//! every other `_settle` outcome (intake_settle.rs: among them a failed check the user went on without - the intake
//! loop - and a run again or a naming with no geometry service) and a reading of the notes kept while the
//! part is sized (`waits_for_sizing`); an ended run (`release_job` writes). The same reads are made again under the row
//! lock (`accept`); when the row differs, nothing is written: the count is given back and Python answers.
//! Race-only differences: the store records the note is made from are read before the lock (Python reads them while
//! writing the reply); a card whose sync turned Python's between the foresight and the card's read after the reply (a
//! study or a card to replace appearing meanwhile) is answered as no card (Python puts it up); a part check that
//! lands or is confirmed by another request while the checking reply is written (`_after_the_check` then writes it again
//! from the plan step's facts in Python; the clock alone moving it on is foreseen: Python's). Timing-only: the
//! note's `seconds_this_message_has_waited` is read on each side's own clock from when the message reached the app
//! (rounded seconds: a Python slower by half a second says 1 where Rust says 0); the 25 s / 15 s caps on the model's
//! two tries are not reached by the live check (the route's own 2 s attempts end first there). The said-back sentence's
//! 3 s cap covers the whole call here, the decision record's write and the telemetry included; Python's
//! `asyncio.wait_for` cannot cut those once the answer is in (they are synchronous there), so an answer landing within
//! that write's time of the cap is said by Python and is the plain sentence here (and a record read back slower than
//! 3 s is replayed by Python): timing-only.

use model_inference::router::RoundRequest;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::card_view::{self, Session, card_press};
use super::opus_turn::{Stored, stored, unasked_done};
use crate::auth::Principal;
use crate::stored_json;

#[path = "intake_settle.rs"]
mod settle;
use settle::{Hold, Kept, Part};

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

/// The turn `fit` found.
enum Slice {
    /// `already_dispatched`: the run going
    Running(uuid::Uuid),
    /// no run: a turn the reply writer answers after the lock (`STAGE_UNIT`, `STAGE_CHECKING`), with the part's facts
    /// it is told (`reply_writer.part_facts`, read now)
    Kept(Kept, Part),
    /// no run: the hold's own turn, its line kept with the message under the lock (intake_settle.rs `Hold`)
    Hold(Hold),
}

/// What `fit` found: the session with the message appended, the turn and what the note is made from.
struct Fit {
    session: Session,
    slice: Slice,
    reads: Reads,
    /// the hold's line as kept under the lock (`accept`), for `Slice::Hold`
    said: Option<String>,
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

/// `part_names` over the check and the parts model as read: `names_of(model_spec._facts(sid) or {})` (`facts_of`: the
/// measured bodies of a parts table, else the proposal's one body); any failure is {} (`part_names`' own `except`).
/// None where only Python reads on (a value the ports do not carry).
fn names_of_check(check: &Stored, model: Option<Value>) -> Option<Value> {
    let got = match check {
        Stored::Got(v) => Some(v.clone()),
        // (no check: `facts_of(None)` gives no body; a check `read_check` raises on: `part_names`' except)
        Stored::Missing | Stored::Failed => return Some(json!({})),
    };
    match settle::facts_of(got, model) {
        Ok(Some(facts)) if vocabulary_rs::port::truthy(&facts) => {
            match reply_reads_rs::port::names_of(facts) {
                Err(e) if settle::only_python(&e) => None,
                got => Some(got.unwrap_or_else(|_| json!({}))),
            }
        }
        Err(e) if settle::only_python(&e) => None,
        _ => Some(json!({})),
    }
}

/// `part_matches.model_bytes(sid)` read as `model_spec._facts` reads it: the stored parts model, None when there is
/// none, the store fails or `json.loads` refuses it (`ValueError`); Err for a document only Python reads (its
/// `RecursionError` on deep nesting escapes `_facts`).
async fn parts_model(sid: &str) -> R<Option<Value>> {
    Ok(match stored(&check_key(sid, "parts/model.json")).await? {
        Stored::Got(v) => Some(v),
        Stored::Missing | Stored::Failed => None,
    })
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
    // `_last_run`: a run, still going; or none at all (an ended run is Python's: `release_job` writes)
    let job = session.job_id.map(|j| j.hyphenated().to_string());
    let run = match card_press::last_run(
        job,
        &session.fields["messages"],
        &session.fields["intake_gate"],
    ) {
        Ok(Some(id)) => match uuid::Uuid::parse_str(&id) {
            Ok(run) => Some(run),
            Err(_) => return Ok(None),
        },
        Ok(None) => None,
        Err(_) => return Ok(None),
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    let live = match run {
        Some(run) => card_press::live(&mut tx, &run.hyphenated().to_string()).await?,
        None => None,
    };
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
    if (run.is_some() && live != Some(true)) || dates_out {
        return Ok(None);
    }
    // `_opus_turn`: not Opus's part
    let owner = card_view::owner_of(&session, sid_text).await?;
    if owner.opus != Some(false) {
        return Ok(None);
    }
    // the card read after the reply: its sync (nothing, taken back, or the plan's card put up) must be Rust's
    if let Err(why) = card_view::kept_foresee(&session, sid_text, CARD_AHEAD_S).await {
        eprintln!("chat: the card's sync after the turn is Python's ({why}) - session={sid_text}");
        return Ok(None);
    }
    let checked = stored(&check_key(sid_text, "scout.json")).await?;
    let slice = match run {
        Some(run) => Slice::Running(run),
        None => match settle::settle(p, sid_text, &session, content, &checked).await? {
            None => return Ok(None),
            // (the hold's own line: no writer, so none of the writer's reads below)
            Some(Kept::Hold(hold)) => {
                return Ok(Some(Fit {
                    session,
                    slice: Slice::Hold(hold),
                    reads: Reads {
                        check: None,
                        names: json!({}),
                    },
                    said: None,
                }));
            }
            Some(kept) => Slice::Kept(kept, Part::Raised),
        },
    };
    // `parts_as_set`: no model spec record that says anything (`model_spec.load`: any failure or no dict is {})
    if let Stored::Got(v) = stored(&check_key(sid_text, "model_spec.json")).await?
        && stored_json::dict(&v).is_some_and(|m| !m.is_empty())
    {
        return Ok(None);
    }
    // `part_matches.model_bytes`: the parts model (`facts_of` reads its boxes and spots for a parts table)
    let model = parts_model(sid_text).await?;
    let Some(names) = names_of_check(&checked, model.clone()) else {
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
    let slice = match slice {
        Slice::Kept(kept, _) => {
            let Some(part) = settle::part_facts(sid_text, &checked, model).await? else {
                return Ok(None);
            };
            Slice::Kept(kept, part)
        }
        other => other,
    };
    let check = match checked {
        Stored::Got(v) => Some(v),
        Stored::Missing | Stored::Failed => None,
    };
    Ok(Some(Fit {
        session,
        slice,
        reads: Reads { check, names },
        said: None,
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
    let Ok(Some(mut fit)) = fit(p, sid, sid_text, content).await else {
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
    if let Slice::Running(run) = &fit.slice
        && card_press::live(&mut tx, &run.hyphenated().to_string()).await? != Some(true)
    {
        return Ok(None);
    }
    // the hold's own turn: decided again while the row is held (the store's markers and the clock may have moved it on;
    // one that differs from the foresight is Python's), then its write and its line, in this transaction
    let mut messages = fit.session.fields["messages"].clone();
    let mut queued = false;
    if let Slice::Hold(hold) = &fit.slice {
        // (a check that only Python reads now: Python's, rolled back as it is dropped)
        let Ok(checked) = stored(&check_key(sid_text, "scout.json")).await else {
            return Ok(None);
        };
        match settle::settle(p, sid_text, &fit.session, content, &checked).await {
            Ok(Some(Kept::Hold(now))) if now == *hold => {}
            _ => return Ok(None), // (rolled back as it is dropped)
        }
        let said = match hold {
            Hold::Line(line) => line.clone(),
            // `run_check_again` (a write that fails is the turn's 500, nothing committed), then `hold_reply` of the check
            // as the write left it, or the check-failed line when it could not be queued
            Hold::Again(args, note) => {
                let line = if crate::geometry::call("run_again", args).await? == json!(true) {
                    let thermal = settle::thermal_now(sid_text).await?;
                    settle::hold_reply(thermal, "", None, false)
                        .ok_or("the hold's line was not drawn")?
                } else {
                    settle::CHECK_FAILED_LINE.to_owned()
                };
                if note.is_empty() {
                    line
                } else {
                    format!("{note} {line}")
                }
            }
            // `queue_naming`: not queued, the intake loop goes on (Python's)
            Hold::Queue(args, line, ack) => {
                if crate::geometry::call("queue_naming", args).await? != json!(true) {
                    return Ok(None);
                }
                queued = true;
                match ack {
                    None => line.clone(),
                    // CFDREQ-37: the model's sentence, asked while the row is held (as Python asks it), before the
                    // line (a reply that cannot be made is the turn's 500, the naming left queued, as in Python)
                    Some(ack) => {
                        let said = sentence(&ack.facts, sid_text, &p.owner_id).await;
                        ack.reply(line, &said)?
                    }
                }
            }
        };
        // `append_message(db, sid, "assistant", reply)`: kept as the chat shows it again, with no tool's name
        let kept = match engine_text_rs::port::without_tool_names(said.clone()) {
            Ok(kept) => kept,
            Err(e) => {
                if queued {
                    crate::units::check_bookkeeping::withdraw_naming(sid_text).await;
                }
                return Err(e);
            }
        };
        if let Value::Array(all) = &mut messages {
            all.push(json!({"role": "assistant", "content": kept}));
        }
        fit.said = Some(said);
    }
    let written = stored_json::dumps(&stored_json::from_port(messages));
    let stored_now = async {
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
    .await;
    // a naming queued for a turn that is then not stored is withdrawn (`withdraw_naming`, as `_settle_geometry_hold`
    // does when the append raises and `accept` when the commit fails): the next turn holds again
    if let Err(e) = stored_now {
        if queued {
            crate::units::check_bookkeeping::withdraw_naming(sid_text).await;
        }
        return Err(e);
    }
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
    // the reply's conversation: the caller's session read again (`get_for_owner`; none when it cannot be read)
    let held = match card_view::owned(p, sid).await {
        Ok(true) => card_view::session_of(sid).await.ok().flatten(),
        _ => None,
    };
    let conversation = match held.as_ref().map(|s| &s.fields["messages"]) {
        Some(Value::Array(m)) => Value::Array(m.clone()),
        _ => json!([]),
    };
    let user = p.owner_id.as_str();
    let (kept, part) = match fit.slice {
        Slice::Running(run) => {
            // `_while_running_reply`: the run as its owner sees it
            let facts = run_facts(p, run).await;
            let reply = while_running(
                &conversation,
                content,
                &sid_text,
                user,
                &facts,
                at,
                &fit.reads,
            )
            .await;
            return Ok(Some(
                answered(p, sid, &sid_text, &reply, Some(run), json!([])).await,
            ));
        }
        // the hold's own turn: its line, kept under the lock, with the buttons under it (`choices_for`)
        Slice::Hold(_) => {
            let said = fit.said.unwrap_or_default();
            let choices = choices_for(&said);
            return Ok(Some(
                answered(p, sid, &sid_text, &said, None, choices).await,
            ));
        }
        Slice::Kept(kept, part) => (kept, part),
    };
    let ask = Asked {
        conversation: &conversation,
        text: content,
        sid: &sid_text,
        user,
        at,
        reads: &fit.reads,
    };
    let reply = match kept {
        // `_before_route_reply`
        Kept::Unit(question) => unit_holds(&ask, &question, part).await,
        // (never here: `fit` makes the hold's own turn `Slice::Hold`)
        Kept::Hold(_) => return Err("the hold's own turn reached the writer".into()),
        // `_while_checking_reply`, then `_after_the_check`
        Kept::Checking(fallback) => {
            let reply = while_checking(&ask, &fallback, part).await;
            if settle::check_moved_on(&sid_text).await {
                // (Python writes the reply again from the plan step's facts, `plan_reply.say`: a check that moves on
                // between the reads before the turn and the reply's end is the one race this side answers as written)
                eprintln!(
                    "chat: the check moved on while the reply was written - answered as written - session={sid_text}"
                );
            }
            reply
        }
    };
    // kept in the conversation (`append_message`; said, not kept, when it fails)
    if let Err(e) = super::opus_turn::append_assistant(sid, &reply).await {
        eprintln!("chat: the reply was not kept ({e}) - session={sid_text}");
    }
    Ok(Some(
        answered(p, sid, &sid_text, &reply, None, json!([])).await,
    ))
}

/// `step_ack.MODEL_NAME`, `TIMEOUT_S`; the quotes `written` strips from the model's sentence.
const STEP_ACK_MODEL: &str = "StepAck";
const STEP_ACK_TIMEOUT_S: f64 = 3.0;
const STEP_ACK_QUOTES: [char; 3] = ['"', '\u{201c}', '\u{201d}'];

/// `step_ack.sentence(f, session_id=sid, user_id=user)`: the said-back sentence (`written`'s text), "" when nothing was
/// taken (no model asked) or the guard's check raised (`sentence`'s `except`). The model is the intake's own
/// (`call_intake_model`, "StepAck", `job_id` `step-ack-{sid}`), capped at `TIMEOUT_S` in all; a failure, a slower answer
/// or one the guard refuses says the plain sentence. (`never_on_opus`'s tripwire only logs in a deployed process.)
async fn sentence(f: &Value, sid: &str, user: &str) -> String {
    let plain = match f.get("plain_version_that_is_exactly_right") {
        Some(Value::String(s)) => s.clone(),
        _ => step_ack_rs::port::plain(f.clone()).unwrap_or_default(),
    };
    if plain.is_empty() {
        return String::new();
    }
    let asked = async {
        let messages = step_ack_rs::port::messages_for(f.clone())?;
        let mut r = RoundRequest::new(messages);
        r.job_id = format!("step-ack-{sid}");
        r.user_id = user.to_owned();
        r.name = Some(STEP_ACK_MODEL.to_owned());
        match model_inference::router::call_intake_model(r).await {
            Err(e) => Err(e.class.clone()),
            Ok(got) if !got.ok() => Err("RuntimeError".to_owned()),
            Ok(got) => Ok(py_compat::strip(&got.assistant_text).to_owned()),
        }
    };
    let said = match tokio::time::timeout(
        std::time::Duration::from_secs_f64(STEP_ACK_TIMEOUT_S),
        asked,
    )
    .await
    {
        Ok(Ok(said)) => said,
        Ok(Err(why)) => {
            eprintln!("step ack: the plain sentence (CFDREQ-37, purpose, {why}) - session={sid}");
            return plain;
        }
        Err(_) => {
            eprintln!(
                "step ack: the plain sentence (CFDREQ-37, purpose, TimeoutError) - session={sid}"
            );
            return plain;
        }
    };
    let said = turn_rs::port::joined(py_compat::strip(&said).trim_matches(STEP_ACK_QUOTES));
    match step_ack_rs::port::check(said.clone(), f.clone()) {
        Ok(why) if why.is_empty() => said,
        Ok(why) => {
            eprintln!(
                "step ack: the model's sentence refused by the check '{why}' (CFDREQ-37) - session={sid}"
            );
            plain
        }
        Err(e) => {
            eprintln!("step ack: not said (CFDREQ-37: {e}) - session={sid}");
            String::new()
        }
    }
}

/// `purpose_map.choices_for(reply)`: the buttons under the application's own question (`own_choices`), the check-failed
/// line's two (`geometry_hold.CHECK_FAILED_CHOICES`), else none.
pub(in crate::units) fn choices_for(reply: &str) -> Value {
    if let Ok(Some(own)) = purpose_map_rs::port::own_choices(reply.to_owned()) {
        return Value::Array(own);
    }
    if py_compat::strip(reply) == settle::CHECK_FAILED_LINE {
        let (again, carry_on) = ("Check again", "Carry on without the part check");
        return json!([
            {"label": again, "send": again, "soon": false},
            {"label": "Carry on without it", "send": carry_on, "soon": false},
        ]);
    }
    json!([])
}

/// What every reply the writer gives on a turn is asked with.
struct Asked<'a> {
    /// the conversation as the caller's session holds it after the message
    conversation: &'a Value,
    /// their words
    text: &'a str,
    sid: &'a str,
    user: &'a str,
    /// when the message reached the app
    at: f64,
    reads: &'a Reads,
}

/// `reply_writer.UNIT_STAGE`.
const UNIT_STAGE: &str = concat!(
    "the part is measured; nothing is being drawn or worked out now. The app is waiting for one thing from the ",
    "user: what unit the file's numbers are in"
);
/// `reply_did.NOTHING`.
const NOTHING: &str = "nothing_to_set";
/// `reply_plan.RULE_CARD_SAID`, `ENGINE_NOT_CHOSEN`, `CHECK_DRAWN`.
const RULE_CARD_SAID: &str = "CHAT-N11";
const ENGINE_NOT_CHOSEN: &str = concat!(
    "not chosen yet: the app picks it from the part check once the check is done and confirmed, and ",
    "the plan card names it then - say that; never name an engine before the card does"
);
const CHECK_DRAWN: &str = "being drawn on screen: nothing is chosen or set yet";

/// `reply_note.brief(words=text, stage=stage, did=[item(text, NOTHING, why=why)], part=part, facts=facts,
/// next_step=next, plain=next)`.
fn brief_of(text: &str, stage: &str, why: &str, part: Value, facts: Value, next: &str) -> R<Value> {
    let did = reply_did_rs::port::item(
        text.to_owned(),
        NOTHING.to_owned(),
        String::new(),
        why.to_owned(),
        String::new(),
    )?;
    reply_note_rs::port::brief(
        text.to_owned(),
        stage.to_owned(),
        Some(json!([did])),
        None,
        0,
        String::new(),
        Some(part),
        None,
        Some(facts),
        next.to_owned(),
        String::new(),
        next.to_owned(),
    )
}

/// `reply_writer.unit_holds`: their words answered by the writer, the unit question after them; the question alone
/// when the writer gives nothing (or `part_facts` raised).
async fn unit_holds(ask: &Asked<'_>, question: &str, part: Part) -> String {
    let Part::Facts(part) = part else {
        return question.to_owned();
    };
    let got = async {
        let b = brief_of(
            ask.text,
            UNIT_STAGE,
            "no unit was named",
            part,
            json!({ "the_app_asks_after_your_reply": question }),
            "",
        )?;
        write(b, ask, "").await
    }
    .await;
    match got {
        Ok(w) if w.by_model && !w.text.is_empty() => format!("{}\n\n{question}", w.text),
        Ok(_) => question.to_owned(),
        Err(e) => {
            eprintln!(
                "chat reply: the unit reply fell back ({e}) - session={}",
                ask.sid
            );
            question.to_owned()
        }
    }
}

/// `reply_writer.while_checking`: their words answered by the writer while the part is drawn, starting with the
/// drawing mark; the hold's own line (`fallback`) when the writer gives nothing (or `part_facts` raised).
async fn while_checking(ask: &Asked<'_>, fallback: &str, part: Part) -> String {
    let plain = fallback.to_owned();
    let said = match plain.strip_prefix(settle::DRAWING_MARK) {
        Some(rest) => py_compat::strip(rest).to_owned(),
        None => plain.clone(),
    };
    let Part::Facts(part) = part else {
        return plain;
    };
    let got = async {
        // CHAT-N11: no engine is chosen while the part is drawn
        let facts = json!({
            "the_plan_card_on_screen": {"rule": RULE_CARD_SAID, "engine": ENGINE_NOT_CHOSEN},
            "the_part_check": {"rule": RULE_CARD_SAID, "state": CHECK_DRAWN},
        });
        let b = brief_of(
            ask.text,
            "the part check is being drawn on screen; nothing is meshed yet",
            concat!(
                "the part is still being checked; it goes on by itself once the ",
                "check is done - there is nothing for the user to press or confirm"
            ),
            part,
            facts,
            &said,
        )?;
        write(b, ask, "").await
    }
    .await;
    match got {
        Ok(w) if w.by_model && !w.text.is_empty() => format!("{} {}", settle::DRAWING_MARK, w.text),
        Ok(_) => plain,
        Err(e) => {
            eprintln!(
                "chat reply: the part-check reply fell back ({e}) - session={}",
                ask.sid
            );
            plain
        }
    }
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
    let ask = Asked {
        conversation,
        text,
        sid,
        user,
        at,
        reads,
    };
    match write(b, &ask, &plain).await {
        Ok(said) => said.text,
        Err(e) => {
            eprintln!("chat reply: the running reply fell back ({e}) - session={sid}");
            plain
        }
    }
}

/// What `reply_writer.write` gives: the words, and whether the model wrote them (`source` is not the fallback).
struct Written {
    text: String,
    by_model: bool,
}

/// `reply_writer.write` for a turn whose words want no views: the note made whole, the model asked (a correction asked
/// once when the truth check names a miss), `fallback` when it gives nothing. Err where Python's `write` raises (its
/// caller then says its own line).
async fn write(b: Value, asked: &Asked<'_>, fallback: &str) -> R<Written> {
    let Asked {
        conversation,
        sid,
        user,
        at,
        reads,
        ..
    } = *asked;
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
            return Ok(Written {
                text: raw,
                by_model: true,
            });
        }
        msgs.push(json!({"role": "assistant", "content": raw}));
        msgs.push(json!({"role": "user", "content": format!(
            "One thing in that reply isn't true: {why}. Please write your reply again with that corrected."
        )}));
    }
    let said = fallback.to_owned();
    let text = if reply_guard_rs::port::leaks(said.clone())?.is_empty() {
        said
    } else {
        reply_guard_rs::port::without_internal(said)?
    };
    Ok(Written {
        text,
        by_model: false,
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

/// `ChatResponse` as `chat_message` sends it for these turns: the reply without the app's lead (and no tool's name),
/// done with the run when one goes (`run`), the buttons under it (`choices`), no brief, the part's live card after the
/// turn and whether it waits for Proceed.
async fn answered(
    p: &Principal,
    sid: uuid::Uuid,
    sid_text: &str,
    reply: &str,
    run: Option<uuid::Uuid>,
    choices: Value,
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
            // (`_row`: the older routes' sync first, foreseen as Rust's; one that turned Python's since is the
            // exception `_live_card` catches - race-only)
            Some(false) => card_view::kept_synced(&session, sid_text, &owner).await,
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
        "done": run.is_some(),
        "job_id": run.map(|r| r.hyphenated().to_string()),
        "awaiting_confirmation": waits,
        "brief": null,
        "choices": choices,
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
    given_back: (Option<crate::rate_limit::Plan>, crate::auth::PlanCount),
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
            crate::auth::give_back(given_back.0, given_back.1).await;
            super::super::projects::to_python(req).await
        }
        Ok(Err(e)) => crate::python_api::server_error("chat_message", e),
        Err(e) => crate::python_api::server_error("chat_message", e),
    }
}
