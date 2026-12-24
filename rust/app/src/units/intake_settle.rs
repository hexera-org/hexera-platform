//! The kept route's message authority on the turns Rust answers with no run (`agents/intake/message.accept` ->
//! `_settle`), decided from reads only, and the part's facts the writer's replies are told (`reply_writer.part_facts`):
//!
//! - `STAGE_UNIT` (`_settle_unit_that_holds`): the file's unit is all the part check waits for (`uc.holds_check`), and
//!   the words are no unit, no go and leave nothing to us; the unit question (`_unit_that_holds`: the measured size,
//!   the words, the check's reading of the unit: unit-inference-rs, unit-clarification-rs `holding_data`);
//! - `STAGE_CHECKING` (`_settle_geometry_hold`): the part check is being drawn (`gh.hold_applies` is "wait") and the
//!   words are owed an answer (`_words_owed_an_answer`); the hold's wait line (`gh.wait_reply`);
//! - the hold's own turns, the authority's line kept with the message under the row lock (`Hold`): the wait line alone
//!   to words owed no answer; a check that did not finish (`hold_applies` "failed": the check-failed line, or a step run
//!   again - by itself once when its worker went away, `rerun_due_now`, or because the words ask for it,
//!   `asks_check_again` and `retry_step_now` - by the geometry service's `run_again`, `run_check_again`'s write); the
//!   naming due (`hold_applies` "queue": queued by the geometry service's `queue_naming`, with the hold's line; a typed
//!   answer to the purpose question said back first, CFDREQ-37: `Ack`, the intake model's sentence asked under the row
//!   lock once the naming is queued);
//! - each of those with the note owed when the unit is left to the stage before the part is measured (`unit_to_stage`:
//!   `uc.ON_STAGE` before the wait or check-failed line, after the naming's line; no writer then).
//!
//! The rules are spelled here in `_settle`'s order, each over its port (approval-rs, flow-rs, flow-kind-rs,
//! unit-clarification-rs, unit-leave-rs, message-words-rs, purpose-map-rs, check-hold-rs, check-again-rs,
//! check-retry-rs, intake-formats-rs). None, for Python to answer, wherever another branch of `_settle` would act: a go
//! in words, a live approval, a declaration the stage wrote, a unit named or left to us, a unit question the stage does
//! not settle, a flow stated, no hold (the intake loop, also after the unit left to the stage), a failed check the user
//! went on without (`carried_on`: the intake loop), a step run again or a naming queued with no geometry service, an
//! upload whose converter fixes the unit or that is no generic check's, and any read Python raises on.

use serde_json::{Map, Value, json};

use super::super::opus_turn::{Stored, stored};
use crate::auth::Principal;
use crate::stored_json;
use crate::units::card_view::Session;
use crate::units::check_bookkeeping::{self as cb, Read};

type R<T> = Result<T, String>;

/// `geometry_hold.DRAWING_MARK` and the hold's lines (`HOLD_REPLY` = `WAIT_REPLY` = `FEA_WAIT_REPLY`,
/// `THERMAL_WAIT_REPLY`, `purpose_map.FEA_SOLID_HOLD`).
pub(super) const DRAWING_MARK: &str = "GEOMETRY CHECK (drawing your part):";
const HOLD_REPLY: &str = "GEOMETRY CHECK (drawing your part): checking your part. It goes on by itself once the check is done; anything it needs from you is asked here.";
const THERMAL_WAIT_REPLY: &str = concat!(
    "GEOMETRY CHECK (drawing your part):",
    " still opening your thermal model - it will appear beside this chat in a ",
    "moment and go on by itself."
);
const FEA_SOLID_HOLD: &str = "checking your part.";
/// `intake_formats.THERMAL_CHECK`.
const THERMAL_CHECK: &str = "thermal";
/// `geometry_hold.THERMAL_OPENING_REPLY`, `THERMAL_HOLD_REPLY`'s tail, `CHECK_FAILED_LINE`; `purpose_map.ELECTRONICS_NOTE`.
const THERMAL_OPENING_REPLY: &str = concat!(
    "GEOMETRY CHECK (drawing your part):",
    " opening your thermal model now. It will appear beside this chat and goes on ",
    "by itself."
);
const THERMAL_HOLD_TAIL: &str = "The parts are beside this chat; it goes on by itself.";
pub(super) const CHECK_FAILED_LINE: &str =
    "The part check did not finish. Check it again, or carry on without it.";
const ELECTRONICS_NOTE: &str = concat!(
    "For the full electronics-cooling setup (parts, powers and fans read from the ",
    "file), upload the ECXML model exported from your thermal tool. For this file ",
    "only the cooling air round it is set up."
);

/// The turn Rust answers.
#[derive(PartialEq)]
pub(super) enum Kept {
    /// `STAGE_UNIT` with the unit question (the writer answers)
    Unit(String),
    /// `STAGE_CHECKING` with the hold's wait line (the writer answers; the line is the reply's fallback)
    Checking(String),
    /// the hold's own turn: its line kept with the message under the row lock, no writer
    Hold(Hold),
}

/// The hold's own turn (`_settle_geometry_hold`'s outcomes with no `write_reply`).
#[derive(PartialEq)]
pub(super) enum Hold {
    /// the line alone: the wait line to words owed no answer, or the check-failed line
    Line(String),
    /// a step of the failed check run again (`run_check_again`: the geometry service's `run_again` with these
    /// arguments); the hold's line when it runs (read after the write, as `stored_thermal` reads it), the check-failed
    /// line when it could not be queued; the note this turn owes before it ("" for none)
    Again(Value, String),
    /// the naming queued (`queue_naming`: the geometry service's, with these arguments), and the hold's line (with the
    /// note this turn owes after it); Python's when it could not be queued (the intake loop goes on). With a typed
    /// answer to the purpose question, the model's sentence said back before the line (`Ack`)
    Queue(Value, String, Option<Ack>),
}

/// CFDREQ-37: a typed answer to "What are you meshing this for?" said back - what the stage is opened under, in one
/// short sentence the intake's model writes under a guard (`step_ack.sentence`, asked under the row lock once the
/// naming is queued), before the stage line (`step_ack.before_stage_line`).
#[derive(PartialEq)]
pub(super) struct Ack {
    /// `SA.facts(SA.PURPOSE, words=..., route=..., flow=..., analysis=..., analysis_label=..., the_file=...)`
    pub(super) facts: Value,
    /// the engineer's FEA solid with the plain hold (`pm.fea_hold_text(reading, solid=True) == pm.FEA_SOLID_HOLD`):
    /// the model's sentence is the whole line, with the note owed
    plain_hold: bool,
    /// the note this turn owes ("" for none)
    note: String,
}

impl Ack {
    /// The reply with the sentence `said` ("" when none was said) before the hold's `line` (which carries the note).
    pub(super) fn reply(&self, line: &str, said: &str) -> R<String> {
        if self.plain_hold && !said.is_empty() {
            let note = if self.note.is_empty() {
                String::new()
            } else {
                format!(" {}", self.note)
            };
            return Ok(format!("{DRAWING_MARK} {said}{note}"));
        }
        step_ack_rs::port::before_stage_line(line.to_owned(), said.to_owned())
    }
}

/// `unit_clarification.ON_STAGE`: the note owed when the unit is left to us before the part is measured (the stage
/// proposes it).
const ON_STAGE: &str = concat!(
    "The file does not say its unit, so one is proposed from the part's size: it is shown ",
    "with the part's length. If it is wrong, name the right one in the chat."
);

/// `purpose_map.ANALYSIS_LABELS` (`ANALYSES`' keys and labels).
const ANALYSIS_LABELS: [(&str, &str); 7] = [
    ("static", "Static stress"),
    ("modal", "Vibration (modal)"),
    ("buckling", "Buckling"),
    ("thermal", "Thermal or thermal stress"),
    ("nonlinear", "Nonlinear or contact"),
    ("impact", "Impact or crash"),
    ("fatigue", "Fatigue"),
];

/// `f"{note} {reply}"` when a note is owed.
fn noted(note: &str, reply: String) -> String {
    if note.is_empty() {
        reply
    } else {
        format!("{note} {reply}")
    }
}

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `geometry_check.check_object_key`.
fn check_key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/geometry_check/{name}")
}

/// `json.loads(...)` that is a dict, else None (`part_matches._read`, `part_seen._read_json`, `gp.read_progress`,
/// `fea_check._kept_plans` before its `or {}`): any failure is None.
async fn dict_read(key: &str) -> R<Option<Value>> {
    Ok(match stored(key).await? {
        Stored::Got(v) if stored_json::dict(&v).is_some() => Some(v),
        _ => None,
    })
}

/// What `geometry_hold.hold_applies` reads, in its order: whether the confirmation is stored, the naming's marker, the
/// worker's record (`read_progress(sid) or {}`) and the check (units/check_bookkeeping.rs reads them).
pub(super) struct HoldReads {
    confirmed: bool,
    requested: Value,
    progress: Value,
    check: Value,
}

impl HoldReads {
    /// `hold_applies` over these reads at the clock reading `t`: "queue", "wait", "failed" or None; Err(()) where the
    /// time box raises.
    fn at(&self, t: f64) -> Result<Option<String>, ()> {
        check_hold_rs::port::hold_now(
            self.check.clone(),
            self.requested.clone(),
            self.progress.clone(),
            self.confirmed,
            t,
        )
        .map_err(|_| ())
    }
}

/// The reads, None where Python raises (a store failure on the confirmation, a check or marker `json.loads` refuses);
/// Err for a document only Python reads.
async fn hold_reads(sid: &str) -> R<Option<HoldReads>> {
    let Some(confirmed) = cb::confirmed(sid).await else {
        return Ok(None);
    };
    match cb::documents(sid).await {
        Ok((requested, progress, check)) => Ok(Some(HoldReads {
            confirmed,
            requested,
            progress,
            check,
        })),
        Err(Read::Raises(_)) => Ok(None),
        Err(Read::Python(why)) => Err(why),
    }
}

/// `geometry_hold.hold_applies(sid)`: "queue", "wait", "failed" or None; Err(()) where Python raises.
async fn hold_applies(sid: &str) -> R<Result<Option<String>, ()>> {
    Ok(match hold_reads(sid).await? {
        Some(reads) => reads.at(now()),
        None => Err(()),
    })
}

/// `geometry_hold.stage_settles_unit(sid)` (units/check_bookkeeping.rs); Err for a document only Python reads.
async fn stage_settles_unit(sid: &str) -> R<bool> {
    cb::stage_settles_unit(sid).await.map_err(|r| match r {
        Read::Raises(why) | Read::Python(why) => why,
    })
}

/// The upload's recorded suffix as `geometry_hold._upload_suffix` reads it (the row in the caller's scope): None when
/// there is none; Err when the row cannot be read as the ORM reads it (Python then says None: here it is Python's).
async fn upload_suffix(p: &Principal, source: Option<uuid::Uuid>) -> R<Option<String>> {
    let Some(source) = source else {
        return Ok(None);
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = crate::units::projects::scope("geometry_sources", p);
    let row: Option<Option<String>> = sqlx::query_scalar(&format!(
        "SELECT geometry_sources.suffix_hint FROM geometry_sources WHERE geometry_sources.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(source)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok(row.map(Option::unwrap_or_default))
}

/// Whether the upload is read by the generic part check, its unit not fixed by a converter (`unit_fixing_format` None,
/// `upload_check_mode` ""): no upload row, or a plain `.ext` suffix the generic check reads. None for any other suffix:
/// `str.strip()`, `_suffix_of` and the thermal and drawing formats read those, so they are Python's.
async fn generic_upload(p: &Principal, source: Option<uuid::Uuid>) -> R<Option<()>> {
    let Some(hint) = upload_suffix(p, source).await? else {
        return Ok(Some(()));
    };
    let plain = hint.strip_prefix('.').is_some_and(|ext| {
        !ext.is_empty()
            && ext
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
    });
    let generic = plain
        && intake_formats_rs::port::generic_check(hint.to_ascii_lowercase(), String::new())
            .unwrap_or(false);
    Ok(generic.then_some(()))
}

/// `geometry_hold.measured_size_mm(sid)` over the check as read: the scout's size read as millimetres, None when it is
/// not measured, the file states its unit, or anything in the read raises (its `except`).
fn measured_size_mm(check: &Stored) -> Option<Vec<f64>> {
    let Stored::Got(check) = check else {
        return None;
    };
    let check = if truthy(check) {
        check.clone()
    } else {
        json!({})
    };
    let facts = turn_rs::port::at(&check, "facts").ok()?;
    let facts = if truthy(&facts) { facts } else { json!({}) };
    let assumed = stored_json::dict(&facts)?
        .get("unit_assumed")
        .is_none_or(truthy);
    if !assumed {
        return None;
    }
    let Some(Value::Array(size)) = facts.get("size_mm") else {
        return None;
    };
    if size.len() != 3 {
        return None;
    }
    size.iter().map(|v| turn_rs::port::number(v).ok()).collect()
}

/// `geometry_hold.measured_unit_inference(sid, words)` over the check as read: the check's reading of the unit, None
/// when there is nothing measured to read, the file states its unit, or the read raises (its `except`). Err(()) for a
/// proposal only Python's `dict()` reads (a list of pairs).
async fn measured_unit_inference(
    sid: &str,
    check: &Stored,
    words: &str,
) -> R<Result<Option<Value>, ()>> {
    let Stored::Got(record) = check else {
        return Ok(Ok(None));
    };
    let record = if truthy(record) {
        record.clone()
    } else {
        json!({})
    };
    let Some(m) = stored_json::dict(&record) else {
        return Ok(Ok(None));
    };
    let facts = m
        .get("facts")
        .cloned()
        .filter(truthy)
        .unwrap_or_else(|| json!({}));
    let Some(f) = stored_json::dict(&facts) else {
        return Ok(Ok(None));
    };
    if !f.get("unit_assumed").is_none_or(truthy) {
        return Ok(Ok(None));
    }
    let proposal = m.get("proposal").cloned().unwrap_or_default();
    let mut proposal: Map<String, Value> = if !truthy(&proposal) {
        Map::new()
    } else if let Some(p) = stored_json::dict(&proposal) {
        p.clone()
    } else {
        return Ok(Err(()));
    };
    if !proposal.get("size_mm").is_some_and(truthy) {
        proposal.insert(
            "size_mm".into(),
            f.get("size_mm").cloned().unwrap_or_default(),
        );
    }
    let confirmed = match stored(&check_key(sid, "confirmed.json")).await? {
        Stored::Missing => Value::Null,
        Stored::Failed => return Ok(Ok(None)),
        Stored::Got(v) => v,
    };
    if let Some(c) = stored_json::dict(&confirmed) {
        for key in ["flow", "grounded", "up_axis", "part"] {
            match c.get(key) {
                None | Some(Value::Null) => {}
                Some(Value::String(s)) if s.is_empty() => {}
                Some(v) => {
                    proposal.insert(key.into(), v.clone());
                }
            }
        }
    }
    Ok(Ok(unit_inference_rs::port::unit_inference(
        Value::Object(proposal),
        Some(facts),
        words.to_owned(),
    )
    .ok()
    .flatten()))
}

/// `_settle_unit_that_holds` from `_settle_unit` on, for a message that is no go while the unit holds the check: the
/// unit question (`_unit_that_holds`), None where `_settle_unit` would record a unit (one named, the proposal's ok, a
/// unit left to us on a measured part, a converter's fixed unit) or a read is Python's.
async fn unit_holds(
    p: &Principal,
    sid: &str,
    session: &Session,
    gate: &Value,
    content: &str,
    check: &Stored,
) -> R<Option<Kept>> {
    // `_settle_unit`: `ensure_fixed_unit` (an upload whose converter fixes the unit is recorded, not asked)
    if generic_upload(p, session.source_id).await?.is_none() {
        return Ok(None);
    }
    let Ok(proposal) = unit_clarification_rs::port::proposed_value(Some(gate.clone())) else {
        return Ok(None);
    };
    match unit_clarification_rs::port::classify_value(content.to_owned(), proposal) {
        Ok(None) => {}
        _ => return Ok(None),
    }
    let size = measured_size_mm(check);
    if size.is_some() {
        match unit_leave_rs::port::leaves_unit_to_us(content.to_owned()) {
            Ok(false) => {}
            _ => return Ok(None),
        }
    }
    // `_unit_that_holds(sid, locked.messages)`: the words with this message
    let words = match check_retry_rs::port::again_purpose(
        session.fields["messages"].clone(),
        Value::Null,
        false,
    ) {
        Ok(Value::String(w)) => w,
        _ => return Ok(None),
    };
    let (proposal, inference) = match &size {
        None => (None, None),
        Some(size) => {
            let Ok(inference) = measured_unit_inference(sid, check, &words).await? else {
                return Ok(None);
            };
            let Ok(proposal) = unit_clarification_rs::port::proposal_for_value(
                Some(size.clone()),
                Some(words.clone()),
                inference.clone(),
            ) else {
                return Ok(None);
            };
            (Some(proposal), inference)
        }
    };
    Ok(
        unit_clarification_rs::port::holding_data(size, proposal, inference)
            .ok()
            .map(Kept::Unit),
    )
}

/// `_settle` on a kept part with no run, for the two turns the writer answers: Some when the message is one of them,
/// None for Python. `session` holds the message appended; `check` is the stored check as read.
pub(super) async fn settle(
    p: &Principal,
    sid: &str,
    session: &Session,
    content: &str,
    check: &Stored,
) -> R<Option<Kept>> {
    let messages = &session.fields["messages"];
    // `dict(locked.intake_gate or {})`
    let raw = &session.fields["intake_gate"];
    let gate = if !truthy(raw) {
        json!({})
    } else if stored_json::dict(raw).is_some() {
        raw.clone()
    } else {
        return Ok(None);
    };
    let approval = gate.get("approval").cloned();
    // a go in words: `yes_with_nothing_pending`, `_settle_unit_that_holds`' go (Python's)
    for said in [content, py_compat::strip(content)] {
        match approval_rs::port::classify(said.to_owned(), String::new()) {
            Ok(intent) if intent != "approve" => {}
            _ => return Ok(None),
        }
    }
    // `ap.is_live(approval)`: the plan step's own reading (Python's)
    match approval_rs::port::is_live_at(approval, now()) {
        Ok(false) => {}
        _ => return Ok(None),
    }
    // `_settle_route_change`: a declaration the stage wrote (another analysis named after it is Python's)
    match flow_rs::port::latest_declaration(messages.clone()) {
        Ok(d) if d.is_empty() => {}
        _ => return Ok(None),
    }
    let needs = session.source_id.is_some() && session.interpretation.is_none();
    // the note this turn owes the hold's line (`uc.ON_STAGE` when the unit is left to the stage)
    let mut note = "";
    let Ok(stated) = unit_clarification_rs::port::stated_unit_value(content.to_owned()) else {
        return Ok(None);
    };
    if needs {
        let Ok(holds) = unit_clarification_rs::port::holds_check(Some(gate.clone())) else {
            return Ok(None);
        };
        if holds {
            return unit_holds(p, sid, session, &gate, content, check).await;
        }
        let Ok(asked) = unit_clarification_rs::port::already_asked(Some(gate.clone())) else {
            return Ok(None);
        };
        if asked {
            // `unit_to_stage` (`_unit_left_unmeasured`): the unit question asked, the unit left to us and the part not
            // measured yet - the stage proposes it, and the hold's turn says so (`uc.ON_STAGE`); else `_settle_unit`
            // (Python's)
            match unit_leave_rs::port::leaves_unit_to_us(content.to_owned()) {
                Ok(true) if measured_size_mm(check).is_none() => note = ON_STAGE,
                _ => return Ok(None),
            }
        } else {
            // a unit said, or no stage to settle it: `_settle_unit` (Python's)
            if stated.is_some() {
                return Ok(None);
            }
            // `fea_unit_on_stage` or `flow_unit_on_stage`
            let Ok(fea) = message_words_rs::port::fea_words(messages.clone()) else {
                return Ok(None);
            };
            if !fea && !stage_settles_unit(sid).await? {
                return Ok(None);
            }
        }
    } else if session.source_id.is_some() && stated.is_some() {
        // `_settle_unit_change` (Python's)
        return Ok(None);
    }
    // `_settle_stated_flow`: a flow stated in the words (Python's)
    match flow_kind_rs::port::answer_reading_data(content.to_owned()) {
        Ok(r) if r.get("tier") != Some(&json!("said")) => {}
        _ => return Ok(None),
    }
    // `_settle_geometry_hold` with no note
    let Some(reads) = hold_reads(sid).await? else {
        return Ok(None);
    };
    let t = now();
    let Ok(decision) = reads.at(t) else {
        return Ok(None);
    };
    match decision.as_deref() {
        Some("wait") => wait(p, session, content, &reads, t, note).await,
        Some("failed") => failed(p, sid, session, content, &reads, t, note).await,
        Some("queue") => queue(p, sid, session, content, &reads, note).await,
        // no hold: `proceed`, the intake loop (Python's)
        _ => Ok(None),
    }
}

/// `geometry_hold.stored_thermal` over the check as read: whether it reads the upload as a whole thermal model, and
/// its headline; None where Python raises (`stored.get` on a check that is no dict, after the read's `try`).
fn stored_thermal(check: &Value) -> Option<(bool, String)> {
    if !truthy(check) {
        return Some((false, String::new()));
    }
    let m = stored_json::dict(check)?;
    let view = match m.get("thermal") {
        Some(v) if stored_json::dict(v).is_some() => v.clone(),
        _ => json!({}),
    };
    let headline = turn_rs::port::text_at(&view, "headline").ok()?;
    Some((m.get("check_mode") == Some(&json!("thermal")), headline))
}

/// Whether the hold reads the upload as a whole thermal model: the stored check's reading, else the upload's format
/// (`upload_check_mode(...) == THERMAL_CHECK`); None where only Python decides (a suffix only Python's reading tells),
/// with the headline.
async fn thermal_of(p: &Principal, session: &Session, check: &Value) -> R<Option<(bool, String)>> {
    let Some((thermal, headline)) = stored_thermal(check) else {
        return Ok(None);
    };
    if thermal {
        return Ok(Some((thermal, headline)));
    }
    Ok(upload_thermal(p, session.source_id)
        .await?
        .map(|thermal| (thermal, headline)))
}

/// `gh.upload_check_mode(...) == THERMAL_CHECK`: the format the upload's recorded suffix names
/// (`format_for_suffix(suffix).check_mode`), not thermal with no upload, no row or an empty suffix (`_upload_suffix`'s
/// None and ""). None for a suffix other than a plain `.ext` (`str.lower` beyond ASCII: Python's).
async fn upload_thermal(p: &Principal, source: Option<uuid::Uuid>) -> R<Option<bool>> {
    let hint = match upload_suffix(p, source).await? {
        None => return Ok(Some(false)),
        Some(hint) if hint.is_empty() => return Ok(Some(false)),
        Some(hint) => hint,
    };
    let plain = hint.strip_prefix('.').is_some_and(|ext| {
        !ext.is_empty()
            && ext
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
    });
    if !plain {
        return Ok(None);
    }
    let suffix = hint.to_ascii_lowercase();
    let Ok(table) = intake_formats_rs::port::capability_payload() else {
        return Ok(None);
    };
    let key = table["formats"].as_array().and_then(|formats| {
        formats.iter().find_map(|f| {
            let named = f["suffixes"]
                .as_array()
                .is_some_and(|s| s.iter().any(|x| x.as_str() == Some(suffix.as_str())));
            named.then(|| f["key"].as_str().unwrap_or_default().to_owned())
        })
    });
    Ok(Some(match key {
        None => false,
        Some(key) => {
            intake_formats_rs::port::check_mode_of(key).ok().as_deref() == Some(THERMAL_CHECK)
        }
    }))
}

/// `gh.hold_applies` is "wait": the wait line (`wait_reply`), in the words the part is being checked under (the ones
/// before this message), after the note owed. Words owed an answer with no note are the writer's (`STAGE_CHECKING`), so
/// the check must still be drawn by the clock alone when the reply has been written (`_after_the_check`'s
/// `check_moved_on` then writes it again from the plan step's facts, `plan_reply.say`: Python's); other words get the
/// wait line alone.
async fn wait(
    p: &Principal,
    session: &Session,
    content: &str,
    reads: &HoldReads,
    t: f64,
    note: &str,
) -> R<Option<Kept>> {
    let messages = &session.fields["messages"];
    let Some((thermal, _)) = thermal_of(p, session, &reads.check).await? else {
        return Ok(None);
    };
    let reply = if thermal {
        THERMAL_WAIT_REPLY.to_owned()
    } else {
        let Value::Array(all) = messages else {
            return Ok(None);
        };
        let before = Value::Array(all[..all.len().saturating_sub(1)].to_vec());
        let Ok(reading) = purpose_map_rs::port::reading_for_data(before) else {
            return Ok(None);
        };
        let Ok(solid) =
            purpose_map_rs::port::solid_fea_data(Some(reading.clone()), messages.clone())
        else {
            return Ok(None);
        };
        if solid && reading.get("route") == Some(&json!("fea")) {
            format!("{DRAWING_MARK} {FEA_SOLID_HOLD}")
        } else {
            HOLD_REPLY.to_owned()
        }
    };
    // (a note this turn owes, UNIT-6, is never swallowed by the hold: the line with it, no writer)
    if !note.is_empty() {
        return Ok(Some(Kept::Hold(Hold::Line(noted(note, reply)))));
    }
    match message_words_rs::port::words_owed_an_answer(json!(content)) {
        Ok(true) if reads.at(t + super::CARD_AHEAD_S) == Ok(Some("wait".to_owned())) => {
            Ok(Some(Kept::Checking(reply)))
        }
        Ok(false) => Ok(Some(Kept::Hold(Hold::Line(reply)))),
        _ => Ok(None),
    }
}

/// `gh.hold_applies` is "failed": the check-failed line, or the step to run again - by itself once when its worker went
/// away (`rerun_due_now`), or because the words ask for it (`asks_check_again`, `retry_step_now`) - with
/// `run_check_again`'s inputs (units/check_bookkeeping.rs `again_args`, in the caller's scope as the turn reads them).
/// None when they went on without it (`carried_on`: the intake loop), or the step needs a geometry service there is
/// not.
async fn failed(
    p: &Principal,
    sid: &str,
    session: &Session,
    content: &str,
    reads: &HoldReads,
    t: f64,
    note: &str,
) -> R<Option<Kept>> {
    let messages = &session.fields["messages"];
    match check_again_rs::port::carried_on(Some(messages.clone())) {
        Ok(false) => {}
        _ => return Ok(None),
    }
    let Ok(rerun) = check_hold_rs::port::bookkeeping_due(
        reads.check.clone(),
        reads.requested.clone(),
        reads.progress.clone(),
        reads.confirmed,
        t,
    ) else {
        return Ok(None);
    };
    let (step, auto) = if rerun.is_empty() {
        match check_again_rs::port::asks_check_again(json!(content)) {
            Ok(false) => (None, false),
            Ok(true) => match check_hold_rs::port::retry_reported(
                &reads.check,
                &reads.requested,
                &reads.progress,
                t,
            ) {
                Ok((_, step)) => (step, false),
                Err(_) => return Ok(None),
            },
            Err(_) => return Ok(None),
        }
    } else {
        (Some(rerun), true)
    };
    let Some(step) = step else {
        let line = noted(note, CHECK_FAILED_LINE.to_owned());
        return Ok(Some(Kept::Hold(Hold::Line(line))));
    };
    if !crate::geometry::configured() {
        return Ok(None);
    }
    Ok(cb::again_args(sid, session, p, &step, auto)
        .await
        .ok()
        .map(|args| Kept::Hold(Hold::Again(args, note.to_owned()))))
}

/// `gh.hold_applies` is "queue": the naming queued with everything the user has said (`purpose_from(messages)`) and the
/// unit bound to the session (`interpretation_payload`), and the hold's line (`hold_reply`, in the words with this
/// message), the note owed after it. A typed answer to the purpose question (CFDREQ-37) carries what the model is told
/// to say back (`Ack`). None with no geometry service, or where Python raises.
async fn queue(
    p: &Principal,
    sid: &str,
    session: &Session,
    content: &str,
    reads: &HoldReads,
    note: &str,
) -> R<Option<Kept>> {
    let messages = &session.fields["messages"];
    let Some((thermal, headline)) = thermal_of(p, session, &reads.check).await? else {
        return Ok(None);
    };
    if !crate::geometry::configured() {
        return Ok(None);
    }
    let reading = if thermal {
        None
    } else {
        match purpose_map_rs::port::reading_for_data(messages.clone()) {
            Ok(r) => Some(r),
            Err(_) => return Ok(None),
        }
    };
    let typed = match &reading {
        None => false,
        Some(_) => {
            match message_words_rs::port::typed_purpose_answer(json!(content), messages.clone()) {
                Ok(typed) => typed,
                Err(_) => return Ok(None),
            }
        }
    };
    let Ok(interpretation) =
        crate::units::check_retry::interpretation_payload(p, session.interpretation).await
    else {
        return Ok(None);
    };
    let words = match check_retry_rs::port::again_purpose(messages.clone(), Value::Null, false) {
        Ok(Value::String(w)) => w,
        _ => return Ok(None),
    };
    let solid = match &reading {
        None => false,
        Some(r) => match purpose_map_rs::port::solid_fea_data(Some(r.clone()), messages.clone()) {
            Ok(solid) => solid,
            Err(_) => return Ok(None),
        },
    };
    let Some(mut reply) = hold_reply(thermal, &headline, reading.as_ref(), solid) else {
        return Ok(None);
    };
    if !note.is_empty() {
        reply = format!("{reply} {note}");
    }
    let ack = match (&reading, typed) {
        (Some(r), true) => match ack_of(sid, messages, content, r, solid, note).await? {
            Some(ack) => Some(ack),
            None => return Ok(None),
        },
        _ => None,
    };
    let args = json!({ "session_id": sid, "owner_id": p.owner_id, "purpose_text": words,
                       "interpretation": interpretation });
    Ok(Some(Kept::Hold(Hold::Queue(args, reply, ack))))
}

/// CFDREQ-37's facts for a typed answer to the purpose question, over the reading the stage is opened under (the route,
/// and the flow or the analysis when the words gave it) and the part check's reading of a file with no closed solid
/// (`_file_fact`); and whether the model's sentence is the whole line (the engineer's FEA solid). None where Python
/// raises (after the naming is queued: its 500) or only Python reads on.
async fn ack_of(
    sid: &str,
    messages: &Value,
    content: &str,
    reading: &Value,
    solid: bool,
    note: &str,
) -> R<Option<Ack>> {
    let field = |k: &str| match reading.get(k) {
        Some(Value::String(s)) => Some(s.clone()),
        _ => None,
    };
    let (Some(route), Some(flow), Some(analysis)) =
        (field("route"), field("topology"), field("analysis"))
    else {
        return Ok(None);
    };
    let label = ANALYSIS_LABELS
        .iter()
        .find(|(k, _)| *k == analysis)
        .map_or("", |(_, label)| label);
    let the_file = file_fact(sid, messages).await?;
    let Ok(facts) = step_ack_rs::port::facts(
        "purpose".to_owned(),
        content.to_owned(),
        route,
        flow,
        analysis,
        label.to_owned(),
        Some(the_file),
    ) else {
        return Ok(None);
    };
    let plain_hold = if solid {
        match purpose_map_rs::port::fea_hold_text_data(reading.clone(), true) {
            Ok(text) => text == FEA_SOLID_HOLD,
            Err(_) => return Ok(None),
        }
    } else {
        false
    };
    Ok(Some(Ack {
        facts,
        plain_hold,
        note: note.to_owned(),
    }))
}

/// `message._file_fact(sid, messages)`: the part check's reading of a file with no closed solid
/// (`surface_check.chat_fact` over the check as it stands, the user's words unread when Opus's stage marker is there),
/// null for any other file or any failure (its `except`). Err for a check only Python reads.
async fn file_fact(sid: &str, messages: &Value) -> R<Value> {
    // `read_check(sid) or {}` (a store failure or bytes `json.loads` refuses raise: None)
    let check = match stored(&check_key(sid, "scout.json")).await? {
        Stored::Failed => return Ok(Value::Null),
        Stored::Missing => json!({}),
        Stored::Got(v) if !truthy(&v) => json!({}),
        Stored::Got(v) => v,
    };
    // `read_opus_stage(sid) is not None`: the marker is there (any read but `ObjectNotFound`)
    let opus = !matches!(
        crate::storage::read_object(&check_key(sid, "opus_stage.json")).await,
        Err(crate::storage::ReadError::NotFound)
    );
    // `check.get("facts") or {}` (a check that is no dict: AttributeError)
    let Ok(facts) = turn_rs::port::at(&check, "facts") else {
        return Ok(Value::Null);
    };
    let facts = Some(facts).filter(truthy).unwrap_or_else(|| json!({}));
    let Ok(live) = fea_check_rs::port::check_live(Some(check.clone())) else {
        return Ok(Value::Null);
    };
    let words = if opus { None } else { Some(messages.clone()) };
    Ok(surface_chat_rs::port::chat_fact(Some(facts), words, Some(live)).unwrap_or(Value::Null))
}

/// `geometry_hold.hold_reply(thermal, headline, reading, solid=solid)`: an FEA part's line, the generic one (with the
/// electronics note for cooling words), or a thermal model's (its headline once the check read the file). None where
/// the port does not read the reading.
pub(super) fn hold_reply(
    thermal: bool,
    headline: &str,
    reading: Option<&Value>,
    solid: bool,
) -> Option<String> {
    if !thermal {
        let route = reading
            .and_then(|r| r.get("route"))
            .and_then(Value::as_str)
            .unwrap_or_default();
        return Some(match (route, reading) {
            ("fea", Some(r)) => format!(
                "{DRAWING_MARK} {}",
                purpose_map_rs::port::fea_hold_text_data(r.clone(), solid).ok()?
            ),
            ("electronics", _) => format!("{HOLD_REPLY} {ELECTRONICS_NOTE}"),
            _ => HOLD_REPLY.to_owned(),
        });
    }
    let said = py_compat::strip(headline);
    if said.is_empty() {
        return Some(THERMAL_OPENING_REPLY.to_owned());
    }
    let said = if said.ends_with('.') {
        said.to_owned()
    } else {
        format!("{said}.")
    };
    Some(format!("{DRAWING_MARK} {said} {THERMAL_HOLD_TAIL}"))
}

/// `geometry_hold.stored_thermal(sid)[0]` read again after a step was run again (the reply's line is drawn from the
/// check as the write left it): False when there is none or it cannot be read; Err where Python raises. The write may
/// have left a record copied from an earlier check of the same file (`geometry_reuse.reuse_scout`) holding `NaN` or
/// `Infinity`, which `json.loads` reads: read here with those numbers as null (only `check_mode` is looked at). Err for
/// any other document only Python reads (it can no longer be handed over: the turn's 500).
pub(super) async fn thermal_now(sid: &str) -> R<bool> {
    let got = match stored(&check_key(sid, "scout.json")).await {
        Ok(Stored::Got(v)) => v,
        Ok(Stored::Missing | Stored::Failed) => return Ok(false),
        Err(why) => {
            let raw = crate::storage::read_object(&check_key(sid, "scout.json"))
                .await
                .map_err(|_| why.clone())?;
            serde_json::from_slice(&without_non_finite(&raw)).map_err(|_| why)?
        }
    };
    stored_thermal(&got)
        .map(|(thermal, _)| thermal)
        .ok_or_else(|| "AttributeError: the stored check is no dict".to_owned())
}

/// A JSON document with each `NaN`, `Infinity` and `-Infinity` outside its strings written as `null`.
fn without_non_finite(raw: &[u8]) -> Vec<u8> {
    let (mut out, mut i, mut quoted) = (Vec::with_capacity(raw.len()), 0, false);
    while i < raw.len() {
        let b = raw[i];
        if quoted {
            out.push(b);
            if b == b'\\' && i + 1 < raw.len() {
                out.push(raw[i + 1]);
                i += 1;
            } else if b == b'"' {
                quoted = false;
            }
            i += 1;
            continue;
        }
        let word = [&b"-Infinity"[..], b"Infinity", b"NaN"]
            .into_iter()
            .find(|w| raw[i..].starts_with(w));
        match (b, word) {
            (b'"', _) => {
                quoted = true;
                out.push(b);
                i += 1;
            }
            (_, Some(w)) => {
                out.extend_from_slice(b"null");
                i += w.len();
            }
            _ => {
                out.push(b);
                i += 1;
            }
        }
    }
    out
}

/// `reply_writer.check_moved_on(sid)`: the check is no longer drawn (its `except`: False).
pub(super) async fn check_moved_on(sid: &str) -> bool {
    match hold_applies(sid).await {
        Ok(Ok(decision)) => !matches!(decision.as_deref(), Some("wait" | "queue")),
        _ => false,
    }
}

/// What `reply_writer.part_facts` gives: the facts, or Raised where it raises (the reply then falls back).
pub(super) enum Part {
    Facts(Value),
    Raised,
}

/// `reply_writer.part_seen_of(sid)`: `part_seen.for_chat(part_seen.load(sid))`, None for any failure.
async fn part_seen_of(sid: &str) -> R<Option<Value>> {
    let got = dict_read(&check_key(sid, "part_understanding.json")).await?;
    let loaded = part_seen_chat_rs::port::loaded(got).unwrap_or_default();
    Ok(part_seen_chat_rs::port::for_chat(Some(loaded))
        .ok()
        .filter(|v| !v.is_null()))
}

/// `mesh_lookup.kept_plan(sid)`: the plan with the notes when its reading is costed, else the check's full plan; {}.
async fn kept_plan(sid: &str) -> R<Value> {
    let matches = dict_read(&check_key(sid, "part_matches.json")).await?;
    if let Stored::Got(got) = stored(&check_key(sid, "fea_plan_with_notes.json")).await? {
        let reading = matches.unwrap_or_else(|| json!({}));
        let with_notes =
            mesh_plan_reads_rs::port::notes_plan_of(got, reading).unwrap_or_else(|_| json!({}));
        if truthy(&with_notes) {
            return Ok(with_notes);
        }
    }
    let kept = dict_read(&check_key(sid, "fea_plans.json"))
        .await?
        .unwrap_or_else(|| json!({}));
    Ok(mesh_plan_reads_rs::port::full_plan_of(Some(kept)).unwrap_or_else(|_| json!({})))
}

/// `reply_writer._check_facts(sid)` over the check as read (`raisers_of(check, measured_facts(check, parts_seen(check)))`
/// and the plan's thinnest wall): {} for anything it catches; None where only Python goes on (a value the ports do not
/// carry; a reading of the notes kept while the part is sized: `waits_for_sizing` reads the sizing's records).
async fn check_facts(sid: &str, check: &Stored) -> R<Option<Value>> {
    let none = || Ok(Some(json!({})));
    let check = match check {
        Stored::Failed => return none(),
        Stored::Missing => json!({}),
        Stored::Got(v) if !truthy(v) => json!({}),
        Stored::Got(v) => v.clone(),
    };
    let out = part_matches_notes_rs::port::parts_seen(Some(check.clone()))
        .and_then(|seen| part_facts_rs::port::measured_facts(check.clone(), seen))
        .and_then(|so_far| check_facts_rs::port::raisers_of(check.clone(), so_far));
    let out = match out {
        Ok(out) => out,
        Err(e) if only_python(&e) => return Ok(None),
        Err(_) => return none(),
    };
    let plan = kept_plan(sid).await?;
    let matches = dict_read(&check_key(sid, "part_matches.json")).await?;
    let held = matches
        .as_ref()
        .and_then(|m| mesh_plan_reads_rs::port::held_of(m.clone()).ok())
        .filter(|h| !h.is_null());
    let Ok(mut planned) = mesh_plan_reads_rs::port::planned_thinnest_wall(Some(plan), held) else {
        return none();
    };
    if truthy(&planned) {
        // `mesh_lookup.notes_state(sid)` (no session): pending, from the latest reading of the notes
        let reading = matches.unwrap_or_else(|| json!({}));
        let pending = if !truthy(&reading) {
            false
        } else {
            match mesh_plan_reads_rs::port::reading_state(reading.clone()) {
                Ok(state) if truthy(&state) => state == json!("pending"),
                Ok(_) => {
                    let costed = reading.get("cost").is_some_and(truthy);
                    let sizing = reading
                        .get("cost_after_sizing")
                        .is_some_and(|v| stored_json::dict(v).is_some());
                    if !costed && sizing {
                        return Ok(None);
                    }
                    false
                }
                Err(_) => false,
            }
        };
        if pending {
            let Ok(wall) = mesh_plan_reads_rs::port::wall_while_pending(Some(planned)) else {
                return none();
            };
            planned = wall;
        }
    }
    Ok(Some(
        check_facts_rs::port::file_facts(check, out, planned).unwrap_or_else(|_| json!({})),
    ))
}

/// `model_spec.facts_of(check, model)`: the measured bodies of a parts table (`facts_seen`, the parts model's boxes and
/// hole spots), else the one body the check's proposal sizes (`proposal_facts`, None without a size of three).
pub(super) fn facts_of(check: Option<Value>, model: Option<Value>) -> R<Option<Value>> {
    match part_matches_notes_rs::port::parts_seen(check.clone())? {
        Some(seen) => model_spec_facts_rs::port::facts_seen(seen, check, model).map(Some),
        None => reply_reads_rs::port::proposal_facts(check),
    }
}

/// A port's refusal of a value it does not carry (a str holding U+10F800..U+10FFFF, turn-rs `carry`), not an exception
/// of Python's: Python reads on, so the message is Python's.
pub(super) fn only_python(e: &str) -> bool {
    e.contains("is not read by this port")
}

/// `reply_writer.part_facts(sid)` over the check and the parts model as read (`model_spec._facts`): None where only
/// Python goes on (`check_facts`'s, and a value the ports do not carry).
pub(super) async fn part_facts(sid: &str, check: &Stored, model: Option<Value>) -> R<Option<Part>> {
    let seen = part_seen_of(sid).await?;
    let seen_only = |seen: Option<Value>| {
        Some(Part::Facts(match seen {
            Some(s) => json!({ "seen": s }),
            None => json!({}),
        }))
    };
    // `model_spec._facts(sid) or {}`: `facts_of(read_check(sid), model)` (a check the read raises on: the look alone)
    let checked = match check {
        Stored::Failed => return Ok(seen_only(seen)),
        Stored::Missing => Value::Null,
        Stored::Got(v) => v.clone(),
    };
    let got = match facts_of(Some(checked), model) {
        Ok(Some(f)) if truthy(&f) => f,
        Ok(_) => json!({}),
        Err(e) if only_python(&e) => return Ok(None),
        Err(_) => return Ok(seen_only(seen)),
    };
    let Some(extra) = check_facts(sid, check).await? else {
        return Ok(None);
    };
    let bodies = match part_facts_rs::port::fact_bodies(got.clone()) {
        Ok(bodies) => bodies,
        Err(e) if only_python(&e) => return Ok(None),
        Err(_) => return Ok(Some(Part::Raised)),
    };
    Ok(
        match part_facts_rs::port::part_facts_from(got, bodies, extra, seen) {
            Ok(facts) => Some(Part::Facts(facts)),
            Err(e) if only_python(&e) => None,
            Err(_) => Some(Part::Raised),
        },
    )
}

#[cfg(test)]
mod tests {
    use super::without_non_finite;

    #[test]
    fn non_finite_numbers_read_as_null_outside_strings_only() {
        let raw = br#"{"a": NaN, "b": [-Infinity, Infinity], "c": "NaN \" Infinity", "check_mode": "thermal"}"#;
        let got: serde_json::Value =
            serde_json::from_slice(&without_non_finite(raw)).unwrap_or_default();
        assert_eq!(
            got,
            serde_json::json!({"a": null, "b": [null, null], "c": "NaN \" Infinity", "check_mode": "thermal"})
        );
    }
}
