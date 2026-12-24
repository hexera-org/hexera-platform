//! `POST /api/v1/chat/message` on a part Opus owns before the plan step (`message.opus_reads` -> `_settle` ->
//! `_opus_early` -> `_part_check_bookkeeping`): no word of the message is read and nothing is said; only the part
//! check's bookkeeping runs, then the chat hands Opus the message exactly as at the plan step (`opus_turn.rs`).
//! This file answers whether that bookkeeping writes nothing, from what it reads (`geometry_hold.hold_applies`: the
//! confirmation, the naming's marker, the worker's record, the check): the decision is check-hold-rs
//! (`application/check_hold.bookkeeping_due`: no check, a confirmed or finished one, a naming on its way, a failed check
//! with no step to run again by itself) and, when the naming is due, the route Opus set (`_route_said`:
//! engineer-owner-rs's `route_read_fields`): while none is set nothing is queued.
//!
//! What writes stays Python's, decided before counting: a check whose worker went away run again by itself
//! (`run_check_again`), and the naming queued once the route is set (the unit question, the interpretation, the marker
//! and the naming task: `queue_naming`). So is every read Python would raise on (a store failure other than a missing
//! object, a check or marker `json.loads` refuses, a check the time box cannot read).

use serde_json::{Value, json};

use super::super::card_view::Session;
use super::opus_turn::{Stored, stored};
use crate::storage::ReadError;

type R<T> = Result<T, String>;

/// `geometry_check.check_object_key`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `json.loads(get_bytes(key))` where only `ObjectNotFound` is caught (`read_check`, `naming_requested`): None for no
/// object; Err for any other failure (Python's 500).
async fn raising(sid: &str, name: &str) -> R<Value> {
    match stored(&check_key(sid, name)).await? {
        Stored::Missing => Ok(Value::Null),
        Stored::Failed => Err(format!("{name}: unreadable (Python raises)")),
        Stored::Got(v) => Ok(v),
    }
}

/// `gp.read_progress(sid) or {}`: the worker's record when it is a dict; {} when there is none or it cannot be read.
async fn progress(sid: &str) -> R<Value> {
    Ok(match stored(&check_key(sid, "progress.json")).await? {
        Stored::Got(v) if turn_rs::port::is_mapping(&v) => v,
        _ => json!({}),
    })
}

/// Whether `_part_check_bookkeeping` writes nothing for this turn (`session`: the locked session's columns, the
/// message appended, as `_route_said` reads them). Reads only. Err where only Python reads what is stored.
pub(in crate::units) async fn quiet(sid: &str, session: &Session) -> R<bool> {
    // `hold_applies`: the confirmation first (any failure but ObjectNotFound raises), then the naming's marker, the
    // worker's record and the check
    let confirmed = match crate::storage::read_object(&check_key(sid, "confirmed.json")).await {
        Ok(_) => true,
        Err(ReadError::NotFound) => false,
        Err(ReadError::Storage) => return Ok(false),
    };
    let Ok(requested) = raising(sid, "naming.json").await else {
        return Ok(false);
    };
    let progress = progress(sid).await?;
    let Ok(check) = raising(sid, "scout.json").await else {
        return Ok(false);
    };
    let due = check_hold_rs::port::bookkeeping_due(check, requested, progress, confirmed, now());
    match due.as_deref() {
        Ok("") => Ok(true),
        // `_route_said`: the naming waits for the route Opus sets (fea or flow); with one set it is queued: Python's
        Ok("queue") => {
            let Ok(read) = engineer_owner_rs::port::route_read_fields(session.fields.clone())
            else {
                return Ok(false);
            };
            let route = &read["$tuple"][1]["route"];
            Ok(!matches!(route.as_str(), Some("fea" | "flow")))
        }
        _ => Ok(false),
    }
}
