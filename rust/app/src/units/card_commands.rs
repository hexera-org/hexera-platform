//! A waiting plan card from before it held every command of its plan (`"commands": null` on its form), on Opus's part:
//! `card_press._row` takes them from the plan's record onto it, once - `EC.plan_record` (the engineer record restored
//! read only by cancel_restore.rs: its `session.json` once the unread slots are taken in, and `scene/scene.json`),
//! `CF.with_commands` (card-form-edit-rs) and `CR.hold_form` (card-rules-rs `hold_form_row`, the card kept and pushed).
//! Foreseen before counting (`foresee`: the record read as Python reads it, `with_commands` answering, the card's id and
//! revision read), the record read again after counting before anything is written (`plan_record`, by the caller), and
//! the card held (`hold`). (Added by agent QQ.)
//!
//! Python's, decided before counting and again after it (the count given back, nothing written by this step): a record
//! cancel_restore.rs leaves to Python (an archive or a value it does not read as Python does), a `scene/scene.json` only
//! Python's `json.loads` reads, a store that fails while the record is read (Python's `restore` takes that for no
//! record; here the request is handed over), `with_commands` raising (Python's 500), a card whose id or revision Python
//! cannot read (its 500), and a truthy form that is no dict (`.get` raises there).

use serde_json::{Value, json};

use super::cancel_restore::{self, Got, Restored, json_of};
use crate::stored_json;

/// Why an older card's step is not taken here after counting: what was foreseen moved on, or the record turned
/// Python's to read (the request is then handed over whole, the count given back).
pub(super) const UNREAD: &str = "an older card takes its plan's commands first and its record is Python's to read now (card_press._row)";

/// The plan's record as `EC.plan_record` reads it: the record's session and the part's facts (`_scene_facts`, null
/// when it has none), none with no record.
pub(super) type Kept = Option<(Value, Value)>;

/// Whether `_row` takes the plan's commands onto this card: a waiting plan card whose form holds `"commands": null`
/// (`(row.get("form") or {}).get("commands", ()) is None`). Err for a truthy form that is no dict (Python's 500).
pub(super) fn older(row: &Value) -> Result<bool, String> {
    if row.get("kind") != Some(&json!("plan")) || row.get("state") != Some(&json!("waiting")) {
        return Ok(false);
    }
    let form = row.get("form").cloned().unwrap_or_default();
    if !vocabulary_rs::port::truthy(&form) {
        return Ok(false);
    }
    let Some(m) = stored_json::dict(&form) else {
        return Err("a card's form that is no dict: `.get` raises (Python's)".into());
    };
    Ok(m.get("commands") == Some(&Value::Null))
}

/// `EC.plan_record(sid)`: the record restored (`REC.restore`: none when it is not there or restores nothing), its
/// `session.json` when a dict, and `_scene_facts`. Err with why the request is Python's.
pub(super) async fn plan_record(sid: &str) -> Result<Kept, String> {
    let record = artifact_keys_rs::port::engineer_record_key(sid.to_owned())?;
    // (`_fetch`: `store.exists` first; a store that fails here is restore's `except` in Python - no record - and the
    // request is Python's here)
    let there = crate::storage::exists(&record)
        .await
        .map_err(|e| format!("the plan's record was not looked up: {e}"))?;
    if !there {
        return Ok(None);
    }
    let (s, scene) = match cancel_restore::restore(sid, &record)
        .await
        .map_err(|e| format!("the plan's record was not read: {e}"))?
    {
        Restored::Python => return Err("the plan's record is one only Python reads".into()),
        Restored::No => return Ok(None),
        Restored::Session(s, scene) => (s, scene),
    };
    // (`isinstance(s, dict)`; `json.loads` of what `json.dumps` wrote of plain values gives them back)
    if !s.is_object() {
        return Ok(None);
    }
    // `_scene_facts`: `json.loads(read_text("utf-8"))`, any OSError or ValueError none, a dict or none
    let facts = match scene {
        None => Value::Null,
        Some(raw) => match json_of(&raw) {
            Got::Value(v) if v.is_object() => v,
            Got::Value(_) | Got::Raises => Value::Null,
            Got::Python => return Err("the part's facts are a record only Python reads".into()),
        },
    };
    Ok(Some((s, facts)))
}

/// What `_row` hands `CR.hold_form`: `str(row["id"])`, `int(row.get("revision") or 0)` and
/// `CF.with_commands(row["form"], *kept)` (the card's own form changed in place where the new form shares with it, as
/// `_fit` changes it). Err where Python raises.
pub(super) fn held_form(
    row: &mut Value,
    s: Value,
    facts: Value,
) -> Result<(String, Value, Value), String> {
    let id = turn_rs::port::py_str(row.get("id").ok_or("KeyError: 'id'")?)?;
    let revision = row.get("revision").cloned().unwrap_or_default();
    let revision = if vocabulary_rs::port::truthy(&revision) {
        turn_rs::port::int(&turn_rs::port::py_int(&revision)?)
    } else {
        json!(0)
    };
    let form = row.get_mut("form").ok_or("KeyError: 'form'")?;
    let new = card_form_edit_rs::port::with_commands(form, s, facts)?;
    Ok((id, revision, new))
}

/// Before counting, on the card in front (`older`): Err with why the step is Python's.
/// The reason is logged here and answered as `UNREAD`, so that a card read again after a write (`card_now`) that meets
/// it hands a refusal over as Python's.
pub(super) async fn foresee(sid: &str, row: &Value) -> Result<(), String> {
    let got = match plan_record(sid).await {
        Ok(None) => return Ok(()),
        Ok(Some((s, facts))) => held_form(&mut row.clone(), s, facts)
            .map(|_| ())
            .map_err(|e| format!("its commands are not taken here: {e}")),
        Err(e) => Err(e),
    };
    got.map_err(|e| {
        eprintln!("card view: an older card - session={sid}: {e}");
        UNREAD.to_owned()
    })
}

/// `CR.hold_form`: the waiting card holds the form at its next revision, kept and pushed; false when the card is not
/// the one read (or it could not be kept).
pub(super) async fn hold(
    sid: &str,
    id: &str,
    revision: Value,
    form: Value,
) -> Result<bool, String> {
    let now = super::front(sid).await?;
    let held = card_rules_rs::port::hold_form_row(
        (!now.is_null()).then_some(now),
        json!(id),
        revision,
        form,
    )?;
    if held.is_null() {
        return Ok(false);
    }
    Ok(super::keep_held(sid, held).await)
}
