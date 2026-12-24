//! The kept route's message authority on the two turns the reply writer answers after the row lock is let go
//! (`agents/intake/message.accept` -> `_settle`), decided from reads only, and the part's facts those replies are told
//! (`reply_writer.part_facts`):
//!
//! - `STAGE_UNIT` (`_settle_unit_that_holds`): the file's unit is all the part check waits for (`uc.holds_check`), and
//!   the words are no unit, no go and leave nothing to us; the unit question (`_unit_that_holds`: the measured size,
//!   the words, the check's reading of the unit: unit-inference-rs, unit-clarification-rs `holding_data`);
//! - `STAGE_CHECKING` (`_settle_geometry_hold`): the part check is being drawn (`gh.hold_applies` is "wait") and the
//!   words are owed an answer (`_words_owed_an_answer`); the hold's wait line (`gh.wait_reply`).
//!
//! The rules are spelled here in `_settle`'s order, each over its port (approval-rs, flow-rs, flow-kind-rs,
//! unit-clarification-rs, unit-leave-rs, message-words-rs, purpose-map-rs, check-hold-rs, intake-formats-rs). None, for
//! Python to answer, wherever another branch of `_settle` would act: a go in words, a live approval, a declaration the
//! stage wrote, a unit named or left to us, a unit question the stage does not settle, a flow stated, a check queued
//! for its naming or failed or done, an upload whose converter fixes the unit or that is no generic check's, words owed
//! no answer (the wait line alone), and any read Python raises on.

use serde_json::{Map, Value, json};

use super::super::opus_turn::{Stored, stored};
use crate::auth::Principal;
use crate::stored_json;
use crate::units::card_view::Session;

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

/// The turn the reply writer answers.
pub(super) enum Kept {
    /// `STAGE_UNIT` with the unit question
    Unit(String),
    /// `STAGE_CHECKING` with the hold's wait line (the reply's fallback)
    Checking(String),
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

/// `json.loads(get_bytes(key))` where only `ObjectNotFound` is caught (`read_check`, `naming_requested`): Some(null)
/// for no object, None where Python raises.
async fn raising(sid: &str, name: &str) -> R<Option<Value>> {
    Ok(match stored(&check_key(sid, name)).await? {
        Stored::Missing => Some(Value::Null),
        Stored::Failed => None,
        Stored::Got(v) => Some(v),
    })
}

/// `json.loads(...)` that is a dict, else None (`part_matches._read`, `part_seen._read_json`, `gp.read_progress`,
/// `fea_check._kept_plans` before its `or {}`): any failure is None.
async fn dict_read(key: &str) -> R<Option<Value>> {
    Ok(match stored(key).await? {
        Stored::Got(v) if stored_json::dict(&v).is_some() => Some(v),
        _ => None,
    })
}

/// `geometry_hold.hold_applies(sid)`: "queue", "wait" or None; Err(()) where Python raises (a store failure on the
/// confirmation, a check or marker `json.loads` refuses, the time box's own error).
pub(super) async fn hold_applies(sid: &str) -> R<Result<Option<String>, ()>> {
    hold_at(sid, &[now()])
        .await
        .map(|got| got.map(|mut d| d.remove(0)))
}

/// `hold_applies` over one read of the store at each clock reading in `at` (the decisions in their order).
async fn hold_at(sid: &str, at: &[f64]) -> R<Result<Vec<Option<String>>, ()>> {
    let confirmed = match crate::storage::read_object(&check_key(sid, "confirmed.json")).await {
        Ok(_) => true,
        Err(crate::storage::ReadError::NotFound) => false,
        Err(crate::storage::ReadError::Storage) => return Ok(Err(())),
    };
    let Some(requested) = raising(sid, "naming.json").await? else {
        return Ok(Err(()));
    };
    let progress = dict_read(&check_key(sid, "progress.json"))
        .await?
        .unwrap_or_else(|| json!({}));
    let Some(check) = raising(sid, "scout.json").await? else {
        return Ok(Err(()));
    };
    Ok(at
        .iter()
        .map(|t| {
            check_hold_rs::port::hold_now(
                check.clone(),
                requested.clone(),
                progress.clone(),
                confirmed,
                *t,
            )
        })
        .collect::<Result<Vec<_>, _>>()
        .map_err(|_| ()))
}

/// `geometry_hold.stage_settles_unit(sid)`: a check under way or ready and not yet confirmed (any failure is False).
async fn stage_settles_unit(sid: &str) -> R<bool> {
    match crate::storage::read_object(&check_key(sid, "confirmed.json")).await {
        Err(crate::storage::ReadError::NotFound) => {}
        _ => return Ok(false),
    }
    let (Some(check), Some(requested)) = (
        raising(sid, "scout.json").await?,
        raising(sid, "naming.json").await?,
    ) else {
        return Ok(false);
    };
    let progress = dict_read(&check_key(sid, "progress.json"))
        .await?
        .unwrap_or_else(|| json!({}));
    Ok(
        match check_hold_rs::port::retry_reported(&check, &requested, &progress, now()) {
            Ok((status, _)) => matches!(status.as_str(), Some("pending" | "scouted" | "ready")),
            Err(_) => false,
        },
    )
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
        // the unit question asked, a unit said, or no stage to settle it: `_settle_unit` (Python's)
        let Ok(asked) = unit_clarification_rs::port::already_asked(Some(gate.clone())) else {
            return Ok(None);
        };
        if asked || stated.is_some() {
            return Ok(None);
        }
        // `fea_unit_on_stage` or `flow_unit_on_stage`
        let Ok(fea) = message_words_rs::port::fea_words(messages.clone()) else {
            return Ok(None);
        };
        if !fea && !stage_settles_unit(sid).await? {
            return Ok(None);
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
    // `_settle_geometry_hold` with no note: the check drawn, the words owed an answer. Still drawn by the clock alone
    // when the reply has been written (`_after_the_check`'s `check_moved_on` then writes it again from the plan step's
    // facts, `plan_reply.say`: Python's), so the decision is read at the reply's far end too
    let t = now();
    let wait = Some("wait".to_owned());
    if hold_at(sid, &[t, t + super::CARD_AHEAD_S]).await? != Ok(vec![wait.clone(), wait]) {
        return Ok(None);
    }
    let thermal = match check {
        Stored::Got(v) if truthy(v) => match stored_json::dict(v) {
            Some(m) => m.get("check_mode") == Some(&json!("thermal")),
            // (`stored.get` on what is no dict raises after the read's `try`)
            None => return Ok(None),
        },
        _ => false,
    };
    if !thermal && generic_upload(p, session.source_id).await?.is_none() {
        return Ok(None);
    }
    let reply = if thermal {
        THERMAL_WAIT_REPLY.to_owned()
    } else {
        // in the words the part is being checked under: the ones before this message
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
    match message_words_rs::port::words_owed_an_answer(json!(content)) {
        Ok(true) => Ok(Some(Kept::Checking(reply))),
        _ => Ok(None),
    }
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

/// `reply_writer._check_facts(sid)` over the check as read: {} for anything it catches; None where only Python goes on
/// (a parts table; a reading of the notes kept while the part is sized: `waits_for_sizing` reads the sizing's records).
async fn check_facts(sid: &str, check: &Stored) -> R<Option<Value>> {
    let none = || Ok(Some(json!({})));
    let check = match check {
        Stored::Failed => return none(),
        Stored::Missing => json!({}),
        Stored::Got(v) if !truthy(v) => json!({}),
        Stored::Got(v) => v.clone(),
    };
    match part_matches_notes_rs::port::parts_seen(Some(check.clone())) {
        Ok(None) => {}
        Ok(Some(_)) => return Ok(None),
        Err(_) => return none(),
    }
    let Ok(out) = part_facts_rs::port::measured_facts(check.clone(), None)
        .and_then(|so_far| check_facts_rs::port::raisers_of(check.clone(), so_far))
    else {
        return none();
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

/// `reply_writer.part_facts(sid)` over the check as read: None where only Python goes on (`check_facts`'s, and a parts
/// table: `model_spec.facts_of`'s measured bodies).
pub(super) async fn part_facts(sid: &str, check: &Stored) -> R<Option<Part>> {
    let seen = part_seen_of(sid).await?;
    let seen_only = |seen: Option<Value>| {
        Some(Part::Facts(match seen {
            Some(s) => json!({ "seen": s }),
            None => json!({}),
        }))
    };
    // `model_spec._facts(sid) or {}`: `facts_of(read_check(sid))` (a check the read raises on: the look alone)
    let checked = match check {
        Stored::Failed => return Ok(seen_only(seen)),
        Stored::Missing => Value::Null,
        Stored::Got(v) => v.clone(),
    };
    match part_matches_notes_rs::port::parts_seen(Some(checked.clone())) {
        Ok(None) => {}
        Ok(Some(_)) => return Ok(None),
        Err(_) => return Ok(seen_only(seen)),
    }
    let got = match reply_reads_rs::port::proposal_facts(Some(checked)) {
        Ok(Some(f)) if truthy(&f) => f,
        Ok(_) => json!({}),
        Err(_) => return Ok(seen_only(seen)),
    };
    let Some(extra) = check_facts(sid, check).await? else {
        return Ok(None);
    };
    let Ok(bodies) = part_facts_rs::port::fact_bodies(got.clone()) else {
        return Ok(Some(Part::Raised));
    };
    Ok(Some(
        match part_facts_rs::port::part_facts_from(got, bodies, extra, seen) {
            Ok(facts) => Part::Facts(facts),
            Err(_) => Part::Raised,
        },
    ))
}
