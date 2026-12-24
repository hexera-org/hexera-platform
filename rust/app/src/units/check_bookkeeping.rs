//! The part check's bookkeeping on a part Opus owns (agents/intake/message.`_part_check_bookkeeping`, and its run of a
//! step again `reopen_part_check`), decided here from what it reads and written by the geometry service (ADR-012):
//!
//! - what is due (`geometry_hold.hold_applies` then `rerun_due_now`: the confirmation, the naming's marker, the worker's
//!   record and the check, through check-hold-rs `bookkeeping_due`): nothing, a step whose worker went away run again
//!   by itself (`run_check_again(auto=True)`), or the naming queued once the route is set (`_route_said`:
//!   engineer-owner-rs `route_read_fields`) and the unit is known or the stage settles it (`uc.needs_confirmation`,
//!   `geometry_hold.stage_settles_unit`: the check's status through its time box, check-hold-rs `retry_reported`);
//! - the inputs of the write, read here as Python reads them: the unit bound to the session and its upload in the
//!   scope given (`interpretation_payload`, `source_payload`: units/check_retry.rs), the naming's marker, whether Opus
//!   owns the part (`EC.owns`, card_view's read) and the words (check-retry-rs `again_purpose`);
//! - the write itself, Python's own code on the far side of the seam: `run_again` (`geometry_check.run_again`: the
//!   pending marker or the naming put back, the queued task) or `queue_naming` (`geometry_hold.queue_naming`: the
//!   naming's words, the queued naming, its marker).
//!
//! `Keeping::Python` where only Python can answer exactly: a read Python would raise on (the store's failure, a check or
//! marker `json.loads` refuses, a unit or upload row the refs refuse: the turn's 500), a document only Python's
//! `json.loads` reads, an owner not read as data here, words holding half of a surrogate pair.

use serde_json::{Value, json};

use super::card_view::{self, Session};
use super::message_runs::opus_turn::{Stored, stored};
use crate::auth::Principal;
use crate::storage::ReadError;

type R<T> = Result<T, String>;

/// What the bookkeeping does, with what it writes with.
#[derive(PartialEq)]
pub(in crate::units) enum Keeping {
    /// nothing is due (or the naming waits for the route, or for the unit)
    Nothing,
    /// `geometry_check.run_again` with these arguments
    Again(Value),
    /// `geometry_hold.queue_naming` with these arguments
    Queue(Value),
    /// only Python answers exactly (why)
    Python(String),
}

/// `geometry_check.check_object_key`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// Why a read is Python's: it raises there, or only Python reads it.
pub(in crate::units) enum Read {
    Raises(String),
    Python(String),
}

impl From<Read> for Keeping {
    fn from(r: Read) -> Self {
        match r {
            Read::Raises(why) | Read::Python(why) => Keeping::Python(why),
        }
    }
}

/// `json.loads(get_bytes(key))` where only `ObjectNotFound` is caught (`read_check`, `naming_requested`): null for no
/// object.
async fn raising(sid: &str, name: &str) -> Result<Value, Read> {
    match stored(&check_key(sid, name)).await.map_err(Read::Python)? {
        Stored::Missing => Ok(Value::Null),
        Stored::Failed => Err(Read::Raises(format!("{name}: unreadable (Python raises)"))),
        Stored::Got(v) => Ok(v),
    }
}

/// The document inside a `try` that makes any failure None (`naming_requested` in `run_check_again`).
async fn caught(sid: &str, name: &str) -> Result<Value, Read> {
    match raising(sid, name).await {
        Err(Read::Raises(_)) => Ok(Value::Null),
        other => other,
    }
}

/// `gp.read_progress(sid) or {}`: the worker's record when it is a dict; {} when there is none or it cannot be read.
async fn progress(sid: &str) -> Result<Value, Read> {
    Ok(
        match stored(&check_key(sid, "progress.json"))
            .await
            .map_err(Read::Python)?
        {
            Stored::Got(v) if turn_rs::port::is_mapping(&v) => v,
            _ => json!({}),
        },
    )
}

/// Whether the part's confirmation is stored (`get_bytes` of `confirmed.json`; None for a failure other than
/// `ObjectNotFound`, which raises in `hold_applies` and is False in `stage_settles_unit`).
pub(in crate::units) async fn confirmed(sid: &str) -> Option<bool> {
    match crate::storage::read_object(&check_key(sid, "confirmed.json")).await {
        Ok(_) => Some(true),
        Err(ReadError::NotFound) => Some(false),
        Err(ReadError::Storage) => None,
    }
}

/// The three documents `hold_applies` reads after the confirmation: (the naming's marker, the worker's record, the
/// check), in its order.
pub(in crate::units) async fn documents(sid: &str) -> Result<(Value, Value, Value), Read> {
    let requested = raising(sid, "naming.json").await?;
    let progress = progress(sid).await?;
    let check = raising(sid, "scout.json").await?;
    Ok((requested, progress, check))
}

/// `geometry_hold.stage_settles_unit(sid)`: a check under way or ready and not yet confirmed (any failure is False).
pub(in crate::units) async fn stage_settles_unit(sid: &str) -> Result<bool, Read> {
    if confirmed(sid).await != Some(false) {
        return Ok(false);
    }
    let check = match raising(sid, "scout.json").await {
        Err(Read::Raises(_)) => return Ok(false),
        other => other?,
    };
    let requested = match raising(sid, "naming.json").await {
        Err(Read::Raises(_)) => return Ok(false),
        other => other?,
    };
    let progress = progress(sid).await?;
    Ok(
        match check_hold_rs::port::retry_reported(&check, &requested, &progress, now()) {
            Ok((status, _)) => matches!(status.as_str(), Some("pending" | "scouted" | "ready")),
            Err(_) => false,
        },
    )
}

/// The session's owner and organisation (`str(locked.owner_id)`, `str(locked.organization_id or "")`): the scope
/// `keep_route_set` reads the unit and the upload in.
pub(in crate::units) async fn session_scope(sid: uuid::Uuid) -> R<Option<Principal>> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row: Option<(String, Option<uuid::Uuid>)> = sqlx::query_as(
        "SELECT owner_id, organization_id FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok(row.map(|(owner_id, org)| Principal {
        owner_id,
        organization_id: org.map(|o| o.hyphenated().to_string()).unwrap_or_default(),
    }))
}

/// `check_retry.again_purpose(messages, requested, opus)`: the words, None when they hold half of a surrogate pair (or
/// the port does not read a text in them).
fn purpose(messages: &Value, requested: &Value, opus: bool) -> Result<String, Read> {
    match check_retry_rs::port::again_purpose(messages.clone(), requested.clone(), opus) {
        Ok(Value::String(words)) => Ok(words),
        Ok(_) => Err(Read::Python(
            "words holding half of a surrogate pair".into(),
        )),
        Err(e) => Err(Read::Python(format!("the words were not read here: {e}"))),
    }
}

/// `geometry_hold.run_check_again(db, session, sid, scope.owner_id, scope.organization_id, step, auto=auto)`'s inputs:
/// the arguments of `run_again`.
pub(in crate::units) async fn again_args(
    sid: &str,
    session: &Session,
    scope: &Principal,
    step: &str,
    auto: bool,
) -> Result<Value, Keeping> {
    let raised = |e: String| Keeping::Python(e);
    let interpretation = super::check_retry::interpretation_payload(scope, session.interpretation)
        .await
        .map_err(raised)?;
    let source = if step == "scout" {
        super::check_retry::source_payload(scope, session.source_id)
            .await
            .map_err(raised)?
    } else {
        None
    };
    let requested = caught(sid, "naming.json").await?;
    // (`EC.owns` inside a `try`: an owner that raises counts as Opus's; one not read as data here is Python's)
    let owner = card_view::owner_of(session, sid).await.map_err(raised)?;
    let Some(opus) = owner.opus else {
        return Err(Keeping::Python(
            "whether Opus owns the part was not read".into(),
        ));
    };
    let words = purpose(&session.fields["messages"], &requested, opus)?;
    Ok(
        json!({ "session_id": sid, "owner_id": scope.owner_id, "step": step, "source": source,
               "interpretation": interpretation, "purpose_text": words, "auto": auto }),
    )
}

/// `_part_check_bookkeeping(db, session, owner_id=scope.owner_id, organization_id=scope.organization_id,
/// messages=session's, unit_known=unit_known)`: what it does, from reads only.
pub(in crate::units) async fn plan(
    sid: &str,
    session: &Session,
    scope: &Principal,
    unit_known: bool,
) -> Keeping {
    let Some(confirmed) = confirmed(sid).await else {
        return Keeping::Python("confirmed.json: unreadable (Python raises)".into());
    };
    let (requested, progress, check) = match documents(sid).await {
        Ok(got) => got,
        Err(why) => return why.into(),
    };
    let due =
        match check_hold_rs::port::bookkeeping_due(check, requested, progress, confirmed, now()) {
            Ok(due) => due,
            Err(e) => return Keeping::Python(format!("the check's time box raised: {e}")),
        };
    match due.as_str() {
        "" => Keeping::Nothing,
        "queue" => queue(sid, session, scope, unit_known).await,
        step => match again_args(sid, session, scope, step, true).await {
            Ok(args) => Keeping::Again(args),
            Err(why) => why,
        },
    }
}

/// The naming due: queued once the route is set and the unit allows it.
async fn queue(sid: &str, session: &Session, scope: &Principal, unit_known: bool) -> Keeping {
    let Ok(read) = engineer_owner_rs::port::route_read_fields(session.fields.clone()) else {
        return Keeping::Python("the route Opus set was not read".into());
    };
    let route = read["$tuple"][1]["route"].as_str().unwrap_or_default();
    if !matches!(route, "fea" | "flow") {
        return Keeping::Nothing;
    }
    // `uc.needs_confirmation(locked)`: an upload and no unit bound to it
    let needs = session.source_id.is_some() && session.interpretation.is_none();
    if !unit_known && needs && route != "fea" {
        match stage_settles_unit(sid).await {
            Ok(true) => {}
            Ok(false) => return Keeping::Nothing,
            Err(why) => return why.into(),
        }
    }
    let interpretation =
        match super::check_retry::interpretation_payload(scope, session.interpretation).await {
            Ok(got) => got,
            Err(e) => return Keeping::Python(e),
        };
    // (Opus's part: the route line Opus set, never a word pattern's reading of a later message)
    let words = match purpose(&session.fields["messages"], &Value::Null, true) {
        Ok(words) => words,
        Err(why) => return why.into(),
    };
    Keeping::Queue(
        json!({ "session_id": sid, "owner_id": scope.owner_id, "purpose_text": words,
                           "interpretation": interpretation }),
    )
}

/// The bookkeeping's write, by the geometry service: whether the naming was queued (`_part_check_bookkeeping`'s
/// answer; a run again answers False there).
pub(in crate::units) async fn keep(keeping: &Keeping) -> R<bool> {
    match keeping {
        Keeping::Again(args) => {
            crate::geometry::call("run_again", args).await?;
            Ok(false)
        }
        Keeping::Queue(args) => {
            Ok(crate::geometry::call("queue_naming", args).await? == json!(true))
        }
        Keeping::Nothing | Keeping::Python(_) => Ok(false),
    }
}

/// `geometry_hold.withdraw_naming`: the marker goes (a naming queued for a turn that will not exist). Never fails.
pub(in crate::units) async fn withdraw_naming(sid: &str) {
    if let Err(e) = crate::storage::delete_object(&check_key(sid, "naming.json")).await {
        eprintln!("geometry naming: could not clear the request marker for {sid} ({e})");
    }
}

/// `geometry_hold.hold_applies(sid)` and, when it says "failed", `retry_step_now(sid)` (Opus's reopen_part_check):
/// None when the check did not fail ("open"), Some(None) when it failed with no step to run, Some(step) else.
/// Err(true) where Python raises, Err(false) where only Python reads a document.
pub(in crate::units) async fn failed_step(sid: &str) -> Result<Option<Option<String>>, bool> {
    let Some(confirmed) = confirmed(sid).await else {
        return Err(true);
    };
    let (requested, progress, check) = match documents(sid).await {
        Ok(got) => got,
        Err(Read::Raises(_)) => return Err(true),
        Err(Read::Python(_)) => return Err(false),
    };
    let decision = check_hold_rs::port::hold_now(
        check.clone(),
        requested.clone(),
        progress.clone(),
        confirmed,
        now(),
    )
    .map_err(|_| true)?;
    if decision.as_deref() != Some("failed") {
        return Ok(None);
    }
    // `retry_step_now`: the three read again (`_reported`), the step for a check reported failed
    let (requested, progress, check) = match documents(sid).await {
        Ok(got) => got,
        Err(Read::Raises(_)) => return Err(true),
        Err(Read::Python(_)) => return Err(false),
    };
    let (_, step) = check_hold_rs::port::retry_reported(&check, &requested, &progress, now())
        .map_err(|_| true)?;
    Ok(Some(step))
}
