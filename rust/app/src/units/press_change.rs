//! The change card's Proceed (application/card_press._start_change): on a part Opus owns, a change card an older route
//! put up before the part was Opus's - nothing is started by code here, what the card holds goes to Opus; where no Opus
//! path takes it (a part no Opus path owns, or a send-back whose run is not Opus's), the change run or the second look
//! started as a child job of the run it changes (units/press_kept.rs, agent AJ).
//!
//! - The card holding the messages sent while a run was going (`data.notes`, engineer_followup's card):
//!   `_change_to_opus` - the turn nobody typed (`engineer_chat.ask(kind=CHANGE_PRESSED_KIND)` -> `_ask_unasked`:
//!   opus_turn.rs `ask_unasked`, asked twice when it could not be queued), its words change-press-rs `change_words`
//!   (followup-card-rs `quoted`), the line kept in the conversation (`_say`), `CR.started`, the answer naming no run.
//!   Opus not asked even twice: the press refused with `CHANGE_NOT_ASKED`, the card waiting again.
//! - The card holding a send-back (`data.body`, api/v1/simulation._on_the_card's card): `simulation.send_change(of_job,
//!   DisputeIn.model_validate(body), pressed=True)` -> `_to_opus`: the body's refusal with no mark and no words, the
//!   run's own (`_finished_parent`: not this tenant's, cancelled, not finished), the run's conversation no longer kept
//!   on a run that is Opus's (`CHAT_GONE`, nothing asked), and on this session's conversation the send-back as a press
//!   (send_back.rs `press_reply`: no words written in the person's name, Opus asked with the card's words told as what
//!   was sent, its marks tied as send_back.rs ties them); then
//!   `CR.started` with `change_of` the run it was sent on. Marks past `DISPUTE_MAX_FLAGS` are refused in plain words.
//!
//! Python's, decided before anything is counted or written (`foreseen`, reads only): a card's data of another shape;
//! notes that are not a list or whose words `change_words` cannot make; a body pydantic converts or refuses, or one with
//! marks on a session whose check or map only Python reads (`_tied_marks`); a run id not in its plain form (`uuid.UUID` reads
//! it, `PressOut.change_of` converts it) or one only `uuid.UUID` reads; a run with two conversations, or whose
//! conversation is another part's (the turn would go there), or whose payload reads through the recording's markers;
//! a run of Opus's on a conversation that reads kept (`_to_opus` asks Opus there); every turn whose reads
//! `send_back::turn_reads` leaves to Python; and what press_kept.rs leaves to Python on the older path.
//!
//! Race-only: a session or record that reads otherwise under the row lock than before counting, found before any write
//! but after the claim, is handed to Python with the claim given back (the card is written claimed, waiting, then
//! claimed again by Python's own press: one claim more than Python alone writes).

use serde_json::{Value, json};
use sqlx::Row;

use super::super::super::message_runs::{opus_turn, send_back};
use super::super::{Owner, Session, owner_of};
use super::press_start::{self, Outcome};
use super::{Pressing, plain_uuid};
use crate::auth::Principal;
use crate::units::projects::scope;

type R<T> = Result<T, String>;

/// `api/v1/simulation.CHAT_GONE`.
const CHAT_GONE: &str = "This run's conversation is no longer kept, so the change can't be started from here. \
                         A new run of this part starts from a new upload.";
/// `api/v1/simulation.CANCELLED_NO_MESH` (`contracts/failure_cause.GO_AGAIN` after it).
const CANCELLED_NO_MESH: &str = "This run was cancelled, so there is no mesh to review. To go again, say so in this \
                                 chat, with anything to change first; the new run starts when you press Proceed on its card.";
/// `_finished_parent`'s refusals of a run not finished, and of no run for this tenant.
const NOT_FINISHED: &str = "This job has not finished yet";
const NO_JOB: &str = "Job not found";
/// `send_change`'s refusal of a send-back with no mark and no words.
const EMPTY: &str = "Flag at least one region or describe the change you want";

/// What the change card's start comes to, read before anything is written.
enum Plan {
    /// Python's.
    Handover,
    /// Refused in plain words (`failed_words` of the refusal's detail): the card waits again.
    Refused(Value),
    /// The older card's messages to Opus: the turn's text and the line the user reads.
    Notes { text: String, line: String },
    /// The run's conversation is no longer kept and the run is Opus's: said plainly, nothing asked.
    Gone { of_job: String },
    /// The send-back pressed on this session's conversation.
    SendBack {
        of_job: String,
        comment: String,
        /// the marks, as `model_dump(exclude_none=True)` gives them
        flags: Vec<Value>,
        mode: &'static str,
    },
    /// No Opus path takes it: the kept change run, or the send-back's older path (press_kept.rs).
    Kept(super::press_kept::Start),
}

/// press_kept.rs's foresight as this start's plan.
fn kept_plan(start: super::press_kept::Start) -> Plan {
    use super::press_kept::Start;
    match start {
        Start::Handover => Plan::Handover,
        Start::Refused(why) => Plan::Refused(why),
        start => Plan::Kept(start),
    }
}

fn failed(detail: &str) -> R<Value> {
    card_view_rs::port::failed_words(json!(detail))
}

/// `dict(row.get("data") or {})` when the card's data is a dict (or nothing); None for any other shape.
fn data_of(row: &Value) -> Option<serde_json::Map<String, Value>> {
    match row.get("data") {
        None => Some(serde_json::Map::new()),
        Some(v) if !vocabulary_rs::port::truthy(v) => Some(serde_json::Map::new()),
        Some(v) => crate::stored_json::dict(v).cloned(),
    }
}

/// `DisputeIn.model_validate(body)`: (comment, mode, the marks dumped) when pydantic takes it as it is - a dict whose
/// `flags` is absent or a list of marks it takes as they are (dispute_read.rs `flag_ok`), and whose `comment` and
/// `mode` are absent or texts, and not accepting with marks; None for anything else.
fn body_of(body: &Value) -> Option<(String, String, Vec<Value>)> {
    use crate::units::run_owner::dispute_read::{dumped, flag_ok};
    let m = crate::stored_json::dict(body)?;
    let flags = match m.get("flags") {
        None => Vec::new(),
        Some(Value::Array(a)) if a.iter().all(flag_ok) => a.iter().map(dumped).collect(),
        Some(_) => return None,
    };
    let text = |name: &str, default: &str| match m.get(name) {
        None => Some(default.to_owned()),
        Some(Value::String(s)) => Some(s.clone()),
        Some(_) => None,
    };
    let mode = text("mode", "rebuild")?;
    // (`_accept_carries_no_rebuild_flags`: accepting with marks is refused by the model - Python's)
    if mode == "accept" && !flags.is_empty() {
        return None;
    }
    Some((text("comment", "")?, mode, flags))
}

/// The start of the claimed change card, read only (`p`: the caller, for the run's tenant scope).
async fn plan(
    sid: uuid::Uuid,
    sid_text: &str,
    row: &Value,
    session: &Session,
    p: &Principal,
) -> R<Plan> {
    let Some(data) = data_of(row) else {
        return Ok(Plan::Handover);
    };
    if data.get("body").is_some_and(|b| !b.is_null()) {
        return sent_back(sid, session, &data, p).await;
    }
    // `list(data.get("notes") or [])`
    let notes = match data.get("notes") {
        None => json!([]),
        Some(v) if !vocabulary_rs::port::truthy(v) => json!([]),
        Some(v @ Value::Array(_)) => v.clone(),
        Some(_) => return Ok(Plan::Handover),
    };
    // `_opus(session)`: else the kept change run (`engineer_followup.start_change`, press_kept.rs)
    let owner = owner_of(session, sid_text).await?;
    if owner.opus == Some(false) {
        let Some(of_job) = of_job_of(&data) else {
            return Ok(Plan::Handover);
        };
        return Ok(kept_plan(
            super::press_kept::notes(p, &of_job, notes).await?,
        ));
    }
    if owner.opus != Some(true) {
        return Ok(Plan::Handover);
    }
    let Ok(words) = change_press_rs::port::change_words(notes) else {
        return Ok(Plan::Handover);
    };
    let pair = words
        .get("$tuple")
        .and_then(Value::as_array)
        .cloned()
        .unwrap_or_default();
    let [Value::String(text), Value::String(line)] = pair.as_slice() else {
        return Ok(Plan::Handover);
    };
    if !send_back::turn_reads(session, &owner, sid_text, true).await? {
        return Ok(Plan::Handover);
    }
    Ok(Plan::Notes {
        text: text.clone(),
        line: line.clone(),
    })
}

/// The send-back card's start: `uuid.UUID(of_job)`, the body as pydantic takes it, `send_change`'s refusal of an empty
/// one, then `_to_opus` up to its first write (`_finished_parent(needs_the_mesh=False, failed_ok=True)`, the session by
/// the run or by the payload's `session_id`, `_run_is_opus` when neither is kept).
async fn sent_back(
    sid: uuid::Uuid,
    session: &Session,
    data: &serde_json::Map<String, Value>,
    p: &Principal,
) -> R<Plan> {
    let Some(of_job) = of_job_of(data) else {
        return Ok(Plan::Handover);
    };
    if !plain_uuid(&of_job) {
        // (`uuid.UUID` refuses it: the press fails in plain words; a spelling it reads is converted by `PressOut`)
        return Ok(match crate::validation::stdlib_uuid(&of_job) {
            Some(None) => Plan::Refused(failed("")?),
            _ => Plan::Handover,
        });
    }
    let Some((comment, mode, flags)) = body_of(&data["body"]) else {
        return Ok(Plan::Handover);
    };
    if flags.is_empty() && py_compat::strip(&comment).is_empty() {
        return Ok(Plan::Refused(failed(EMPTY)?));
    }
    // `polcfg.DISPUTE_MAX_FLAGS`, read at import: a value int() refuses stops Python's start, so it is Python's
    let Ok(max_flags) = crate::python_api::int_env("DISPUTE_MAX_FLAGS", "20") else {
        return Ok(Plan::Handover);
    };
    if i64::try_from(flags.len()).unwrap_or(i64::MAX) > max_flags {
        return Ok(Plan::Refused(failed(&format!(
            "Too many flagged regions (max {max_flags})"
        ))?));
    }
    let mode = if mode == "accept" {
        "accept"
    } else {
        "rebuild"
    };
    let job_id = uuid::Uuid::parse_str(&of_job).map_err(|e| e.to_string())?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let (where_, arg) = scope("simulation_jobs", p);
    let found = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.dispatch_payload FROM simulation_jobs \
         WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(&arg)
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(col)?;
    let Some(run) = found else {
        return Ok(Plan::Refused(failed(NO_JOB)?));
    };
    let status: String = run.try_get("status").map_err(col)?;
    match status.as_str() {
        "succeeded" | "failed" => {}
        "cancelled" => return Ok(Plan::Refused(failed(CANCELLED_NO_MESH)?)),
        _ => return Ok(Plan::Refused(failed(NOT_FINISHED)?)),
    }
    let raw: Option<Value> = run.try_get("dispatch_payload").map_err(col)?;
    // `parent.dispatch_payload if isinstance(parent.dispatch_payload, dict) else {}`
    let payload = match raw {
        Some(Value::Object(m)) => m,
        _ => serde_json::Map::new(),
    };
    // `get_by_job_id`: scalar_one_or_none, so a second row is Python's (MultipleResultsFound)
    let by_job: Vec<uuid::Uuid> = sqlx::query_scalar(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.job_id = $1 LIMIT 2",
    )
    .bind(job_id)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    let kept = match by_job.as_slice() {
        [] => None,
        [one] => Some(*one),
        _ => return Ok(Plan::Handover),
    };
    let kept = match kept {
        Some(one) => Some(one),
        None => match payload.get("session_id") {
            Some(v) if vocabulary_rs::port::truthy(v) => {
                // `uuid.UUID(str(...))`: only the hyphenated spelling both read alike is judged here
                let Some(other) = v
                    .as_str()
                    .filter(|s| s.len() == 36)
                    .and_then(|s| uuid::Uuid::parse_str(s).ok())
                else {
                    return Ok(Plan::Handover);
                };
                let (where_, arg) = scope("chat_sessions", p);
                let found: Option<uuid::Uuid> = sqlx::query_scalar(&format!(
                    "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $2::uuid AND {where_}"
                ))
                .bind(&arg)
                .bind(other)
                .fetch_optional(pool)
                .await
                .map_err(col)?;
                found
            }
            _ => None,
        },
    };
    let Some(found) = kept else {
        // `_run_is_opus`: an empty payload is Opus's, else `opus_run.owns` (a payload holding the recording's markers
        // is not read here); a run that is not Opus's goes on to the older path (press_kept.rs)
        if payload.is_empty() {
            return Ok(Plan::Gone { of_job });
        }
        let payload = Value::Object(payload);
        if marked(&payload) {
            return Ok(Plan::Handover);
        }
        return Ok(match run_owner_rs::port::owns(Some(payload)) {
            Ok(true) => Plan::Gone { of_job },
            Ok(false) => kept_plan(
                super::press_kept::older(p, sid, job_id, &of_job, &comment, mode, &flags, None)
                    .await?,
            ),
            Err(_) => Plan::Handover,
        });
    };
    // (the turn goes to the run's own conversation: another part's is Python's)
    let sid_text = sid.hyphenated().to_string();
    if found != sid {
        return Ok(Plan::Handover);
    }
    // `_to_opus`' older path: the run's conversation reads kept, and the run is not recorded as Opus's
    if owner_of(session, &sid_text).await?.opus == Some(false) {
        let payload = Value::Object(payload);
        if marked(&payload) {
            return Ok(Plan::Handover);
        }
        let empty = payload.as_object().is_some_and(serde_json::Map::is_empty);
        if !empty && !matches!(run_owner_rs::port::owns(Some(payload)), Ok(false)) {
            return Ok(Plan::Handover);
        }
        let by = Some(!by_job.is_empty());
        return Ok(kept_plan(
            super::press_kept::older(p, sid, job_id, &of_job, &comment, mode, &flags, by).await?,
        ));
    }
    if send_back::press_fits(sid, &sid_text).await?.is_none() {
        return Ok(Plan::Handover);
    }
    // (`_tied_marks`: marks tied here, by the faces they picked or where they are; what only Python ties is Python's)
    if send_back::marks_of(&sid_text, &flags).await.is_err() {
        return Ok(Plan::Handover);
    }
    Ok(Plan::SendBack {
        of_job,
        comment,
        flags,
        mode,
    })
}

/// `str(data.get("of_job") or "")`; None where `str()` is not read here.
fn of_job_of(data: &serde_json::Map<String, Value>) -> Option<String> {
    match data.get("of_job") {
        Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v).ok(),
        _ => Some(String::new()),
    }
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

/// Whether the press of this change card is started here, read only. Without a caller (its credential refused) the
/// press never reaches its start.
pub(super) async fn foreseen(
    sid: &str,
    row: &Value,
    session: &Session,
    p: Option<&Principal>,
) -> R<bool> {
    let Some(p) = p else { return Ok(true) };
    let id = uuid::Uuid::parse_str(sid).map_err(|e| e.to_string())?;
    Ok(!matches!(
        plan(id, sid, row, session, p).await?,
        Plan::Handover
    ))
}

/// `card_press._start_change` on the claimed card, then `CR.started` and the answer.
pub(super) async fn start(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &Principal,
    session: &Session,
    row: &Value,
) -> R<Outcome> {
    let what = match plan(sid, sid_text, row, session, p).await? {
        Plan::Handover => return Ok(Outcome::Handover),
        Plan::Refused(why) => return Ok(Outcome::Refused(why)),
        Plan::Notes { text, line } => {
            let owner = owner_of(session, sid_text).await?;
            match notes_to_opus(sid, sid_text, p, session, &owner, &text, &line).await {
                Ok(Some(what)) => what,
                Ok(None) => {
                    return Ok(Outcome::Refused(json!(
                        change_press_rs::port::CHANGE_NOT_ASKED
                    )));
                }
                Err(e) => {
                    eprintln!(
                        "card press: card {} revision {} did not start - session={sid_text}: {e}",
                        asked.id, asked.revision
                    );
                    return Ok(Outcome::Refused(failed("")?));
                }
            }
        }
        Plan::Gone { of_job } => json!({"reply": CHAT_GONE, "job_id": null, "change_of": of_job}),
        Plan::Kept(start) => {
            use super::press_kept::Started;
            match super::press_kept::start(sid, p, start).await {
                Ok(Started::What(what)) => what,
                Ok(Started::Refused(why)) => return Ok(Outcome::Refused(why)),
                Ok(Started::Handover) => return Ok(Outcome::Handover),
                Err(e) => {
                    eprintln!(
                        "card press: card {} revision {} did not start - session={sid_text}: {e}",
                        asked.id, asked.revision
                    );
                    return Ok(Outcome::Refused(failed("")?));
                }
            }
        }
        Plan::SendBack {
            of_job,
            comment,
            flags,
            mode,
        } => {
            // (`_to_opus` reads the session again: one that reads otherwise now, nothing written yet, is Python's)
            let Some((held, owner)) = send_back::press_fits(sid, sid_text).await? else {
                return Ok(Outcome::Handover);
            };
            // (the marks tied once for the press, as `send_change` ties them once)
            let Ok(marks) = send_back::marks_of(sid_text, &flags).await else {
                return Ok(Outcome::Handover);
            };
            match send_back::press_reply(
                p,
                sid,
                &held,
                &owner,
                &comment,
                &flags,
                marks.as_ref(),
                mode,
                &of_job,
            )
            .await
            {
                Ok(reply) => json!({"reply": reply, "job_id": null, "change_of": of_job}),
                Err(e) => {
                    eprintln!(
                        "card press: card {} revision {} did not start - session={sid_text}: {e}",
                        asked.id, asked.revision
                    );
                    return Ok(Outcome::Refused(failed("")?));
                }
            }
        }
    };
    // (`CR.started` is outside Python's `try`: its failure is a server error, the card left claimed)
    let row = match press_start::started(sid_text, asked, row, &what).await {
        Ok(row) => row,
        Err(e) => return Ok(Outcome::Failed(e)),
    };
    Ok(match press_start::what_answered(row, what) {
        Ok(answer) => Outcome::Started(answer),
        Err(e) => Outcome::Failed(e),
    })
}

/// `_change_to_opus`: Opus asked (twice when it could not be queued), then the line kept in the conversation. The
/// press's `what` (no run named), None when Opus could not be asked.
async fn notes_to_opus(
    sid: uuid::Uuid,
    sid_text: &str,
    p: &Principal,
    session: &Session,
    owner: &Owner,
    text: &str,
    line: &str,
) -> R<Option<Value>> {
    let mut key = String::new();
    for _ in 0..2 {
        key = opus_turn::ask_unasked(
            p,
            sid_text,
            session,
            owner,
            text,
            change_press_rs::port::CHANGE_PRESSED_KIND,
        )
        .await?;
        if !key.is_empty() {
            break;
        }
    }
    if key.is_empty() {
        eprintln!(
            "card press: Opus could not be asked about the change card's messages - session={sid_text}"
        );
        return Ok(None);
    }
    super::press_version::say(sid, &p.owner_id, line).await;
    Ok(Some(json!({ "reply": line })))
}
