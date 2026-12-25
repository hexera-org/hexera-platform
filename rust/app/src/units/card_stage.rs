//! What reading Opus's card writes first (`card_press._row`), in the original's order: a plan record from before it
//! kept the analysis settled (`card_part.settle_record`: card-settle-rs decides, the record is kept here, and the part
//! check's proposal drawn again by the geometry service, `plan_record.draw`), and the part a card holds read
//! (`card_part.part_of` over `stage_inputs._stage`): from the stored check when it was drawn for the record and the
//! flow set now, or when drawing it again would draw nothing (`geometry_check.restage` and `served_for_opus` both
//! leave it as it is); else drawn by the geometry service (`stage_of`, Python's own `_stage`). Without a geometry
//! service a step that would draw is Python's, decided before counting (`foresee`), and again after counting should
//! the part have moved on between the two (the count given back). (Added by agent II.)

use serde_json::{Map, Value, json};

use super::{STAGE, Session, Stored, analysis_in, bound_unit, opus_stage, pair, stored};
use crate::storage::ReadError;
use crate::stored_json;

/// Why a step is not taken here: the geometry service would draw, and none is configured (or it gave no answer:
/// Python draws in process, and takes the request whole, what was written before it being what its own steps write).
pub(super) const UNDRAWN: &str = "the part check would be drawn again (geometry_check.restage) and no geometry \
service is configured or answered";

fn truthy(v: &Value) -> bool {
    vocabulary_rs::port::truthy(v)
}

/// `geometry_check.restage`'s own test on the stored check, for a part whose plan record is kept (`opus` not None):
/// whether it draws the stage again (a named, ready flow check with facts and the pictures' answer). Err where it
/// raises (`dict(stored["facts"])` of what is no dict is Python's own reading; `stored.get` on what is no dict).
fn restage_draws(check: &Value) -> Result<bool, ()> {
    if !truthy(check) {
        return Ok(false);
    }
    let m = stored_json::dict(check).ok_or(())?;
    let get = |k: &str| m.get(k).cloned().unwrap_or(Value::Null);
    if get("status") != json!("ready") || !truthy(&get("named")) || !truthy(&get("facts")) {
        return Ok(false);
    }
    let facts = get("facts");
    let facts = stored_json::dict(&facts).ok_or(())?;
    let thermal = facts.get("check_mode") == Some(&json!("thermal"));
    // (`stored["vision"] or opus is not None`: the record is kept, so only a dict matters)
    Ok(!thermal && stored_json::dict(&get("vision")).is_some())
}

/// `geometry_check.served_for_opus`'s test: whether a check not named yet is drawn again for Opus's part.
fn served_redraws(check: &Map<String, Value>) -> bool {
    let get = |k: &str| check.get(k).cloned().unwrap_or(Value::Null);
    let facts = get("facts");
    let Some(f) = stored_json::dict(&facts) else {
        return false;
    };
    !truthy(&get("named"))
        && stored_json::dict(&get("proposal")).is_some()
        && f.get("check_mode") != Some(&json!("thermal"))
        && get("opus_stage").is_null()
}

/// How the part's stage is read.
pub(super) enum Stage {
    /// From the stored check, as `_stage` reads it ({} with none).
    Read(Map<String, Value>),
    /// `_stage` draws first: the geometry service's to read (`stage_of`).
    Drawn,
}

/// `stage_inputs._stage` (through `card_part.stage_of`) on a part whose record is `opus` and whose flow is set, from
/// the stored check: the proposal's fields of `_STAGE`, or `Drawn` when the check would be drawn first.
pub(super) async fn stage(sid: &str, record: &Value, flow: &str) -> Result<Stage, String> {
    let none = || Ok(Stage::Read(Map::new()));
    // (any failure to read the check is no stage: `stage_of`'s except)
    let check = match stored(&format!("sessions/{sid}/geometry_check/scout.json")).await? {
        Stored::Got(v) if truthy(&v) => v,
        Stored::Got(_) | Stored::Missing => json!({}),
        Stored::Failed => return none(),
    };
    let Some(m) = stored_json::dict(&check).cloned() else {
        return none();
    };
    let proposal = m.get("proposal").cloned().unwrap_or_default();
    let drawn = if truthy(&proposal) {
        match stored_json::dict(&proposal) {
            Some(p) => p.get("flow").cloned().unwrap_or_default(),
            None => return none(),
        }
    } else {
        Value::Null
    };
    let kept = m.get("opus_stage").cloned().unwrap_or_default();
    if drawn != json!(flow) || !super::same_json(&kept, record) {
        // (drawn for something else: drawn again now, unless restage draws nothing; then served_for_opus may)
        match restage_draws(&check) {
            Err(()) => return none(),
            Ok(true) => return Ok(Stage::Drawn),
            Ok(false) => {}
        }
    }
    if served_redraws(&m) {
        return Ok(Stage::Drawn);
    }
    let mut stage = Map::new();
    if let Some(p) = stored_json::dict(&proposal).filter(|p| p.get("flow") == Some(&json!(flow))) {
        for k in STAGE {
            if let Some(v) = p.get(k).filter(|v| !v.is_null()) {
                stage.insert(k.into(), v.clone());
            }
        }
    }
    Ok(Stage::Read(stage))
}

/// The analysis the record says, and its flow (`plan_record.flow`).
fn flow_of(record: &Value) -> (String, &'static str) {
    let analysis = analysis_in(record);
    let flow = match analysis.as_str() {
        "external_cfd" => "external",
        "internal_cfd" => "internal",
        _ => "",
    };
    (analysis, flow)
}

/// `card_part.part_of`: {"analysis", "unit", "scale_to_m", "stage"} - the part as the card holds it, its stage drawn by
/// the geometry service where `_stage` would draw (Err with `UNDRAWN` when none is configured).
pub(super) async fn part_of(session: &Session, sid: &str) -> Result<Value, String> {
    let opus = opus_stage(sid).await?;
    let record = opus.clone().unwrap_or_else(|| json!({}));
    let (analysis, flow) = flow_of(&record);
    let stage = if opus.is_some() && !flow.is_empty() {
        match stage(sid, &record, flow).await? {
            Stage::Read(stage) => stage,
            Stage::Drawn => drawn_stage(sid).await?,
        }
    } else {
        Map::new()
    };
    let unit = match session.interpretation {
        Some(id) => bound_unit(session, id).await,
        None => None,
    };
    let (unit, scale) = unit.unwrap_or((String::new(), Value::Null));
    Ok(json!({"analysis": analysis, "unit": unit, "scale_to_m": scale, "stage": stage}))
}

/// `card_part.stage_of` run by the geometry service (its JSON text, read as `json.loads` reads it): its stage's fields
/// of `_STAGE`. Err with `UNDRAWN` when no service is configured or it gave no answer (an outage is not `stage_of`'s own
/// except: the request is Python's then).
async fn drawn_stage(sid: &str) -> Result<Map<String, Value>, String> {
    if !crate::geometry::configured() {
        return Err(UNDRAWN.into());
    }
    let got = match crate::geometry::call("stage_of", &json!({ "session_id": sid })).await {
        Ok(Value::String(text)) => stored_json::loads_for_ports(text.as_bytes()),
        Ok(_) => None,
        Err(e) => {
            eprintln!(
                "card part: the stage was not read by the geometry service - session={sid}: {e}"
            );
            None
        }
    };
    let Some(got) = got else {
        return Err(UNDRAWN.into());
    };
    let mut stage = Map::new();
    if let Some(p) = stored_json::dict(&got) {
        for k in STAGE {
            if let Some(v) = p.get(k).filter(|v| !v.is_null()) {
                stage.insert(k.into(), v.clone());
            }
        }
    }
    Ok(stage)
}

/// `card_part._confirmed`: the earlier confirmation, {} with none (or none `json.loads` reads, or no dict); Err for
/// one only Python's `json.loads` reads.
async fn confirmed(sid: &str) -> Result<Value, String> {
    Ok(
        match stored(&format!("sessions/{sid}/geometry_check/confirmed.json")).await? {
            Stored::Got(v) if stored_json::dict(&v).is_some() => v,
            Stored::Got(_) | Stored::Missing | Stored::Failed => json!({}),
        },
    )
}

/// What `card_part.settle_record` does now: the record it keeps, and whether `plan_record.draw` then draws (the
/// geometry service's); None when it keeps nothing. Reads only.
pub(super) async fn settling(
    session: &Session,
    sid: &str,
) -> Result<Option<(Value, bool)>, String> {
    let record = opus_stage(sid).await?.unwrap_or_else(|| json!({}));
    if truthy(&record.get("analysis").cloned().unwrap_or_default()) {
        return Ok(None);
    }
    // (`EC.route_read` raising is caught there: nothing is settled)
    let Ok(read) = engineer_owner_rs::port::route_read_fields(session.fields.clone()) else {
        return Ok(None);
    };
    let reading = pair(&read).map(|(_, r)| r).unwrap_or_default();
    let field = |name: &str| {
        reading
            .get(name)
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned()
    };
    let was = confirmed(sid).await?;
    let purpose = session.fields["purpose"].clone();
    let settled = match card_settle_rs::port::settled_record(
        record,
        field("route"),
        field("topology"),
        purpose,
        was,
    ) {
        Ok(Some(settled)) => settled,
        Ok(None) => return Ok(None),
        Err(e) => {
            eprintln!("card part: the part's record was not settled - session={sid}: {e}");
            return Ok(None);
        }
    };
    // `plan_record.draw` -> `geometry_check.restage` with the record now kept (any failure to read the check: nothing)
    let draws = match stored(&format!("sessions/{sid}/geometry_check/scout.json")).await? {
        Stored::Got(check) => restage_draws(&check).unwrap_or(false),
        Stored::Missing | Stored::Failed => false,
    };
    Ok(Some((stored_json::from_port(settled), draws)))
}

/// `card_part.settle_record`: the record settled and kept (`GC.keep_opus_stage`: `json.dump`, uploaded as a file), then
/// the part check's proposal drawn again with it (`plan_record.draw`, the geometry service's; a draw that raises is
/// its own except). Err with `UNDRAWN` when it would draw and no geometry service is configured (nothing kept) or the
/// service gave no answer (the record put back as it was first, so Python's own settle, taking the request over, keeps
/// and draws it: a record left settled would make it skip the draw). True when the record was kept (the ownership
/// check reads its analysis first).
pub(super) async fn settle(session: &Session, sid: &str) -> Result<bool, String> {
    let Some((record, draws)) = settling(session, sid).await? else {
        return Ok(false);
    };
    if draws && !crate::geometry::configured() {
        return Err(UNDRAWN.into());
    }
    let key = format!("sessions/{sid}/geometry_check/opus_stage.json");
    // (what the record held before, to put back should the draw find no geometry service; unread: Python's, nothing
    // written)
    let was = if draws {
        match crate::storage::read_object(&key).await {
            Ok(raw) => Some(raw),
            Err(ReadError::NotFound) => None,
            Err(ReadError::Storage) => return Err(UNDRAWN.into()),
        }
    } else {
        None
    };
    let body = stored_json::dumps(&record).into_bytes();
    if let Err(e) = crate::storage::put_bytes(&key, body, "application/octet-stream").await {
        eprintln!("geometry check: Opus's stage settings not kept for {sid} ({e})");
        return Ok(false);
    }
    if draws && let Err(e) = crate::geometry::call("draw", &json!({ "session_id": sid })).await {
        eprintln!(
            "plan record: the part check was not drawn again by the geometry service - session={sid}: {e}"
        );
        let back = match was {
            Some(raw) => crate::storage::put_bytes(&key, raw, "application/octet-stream").await,
            None => crate::storage::delete_object(&key).await,
        };
        if let Err(e) = back {
            eprintln!("plan record: the record was not put back - session={sid}: {e}");
        }
        return Err(UNDRAWN.into());
    }
    Ok(true)
}

/// Before counting: whether reading the card takes a step only Python takes here - a record settled whose check is
/// then drawn, or a part read whose check is drawn, with no geometry service. Reads only; the part is foreseen as it
/// will be once the record is settled (`needed`: whether the card reads its part at all).
pub(super) async fn foresee(session: &Session, sid: &str, needed: bool) -> Result<(), String> {
    if crate::geometry::configured() {
        return Ok(());
    }
    let settled = settling(session, sid).await?;
    if settled.as_ref().is_some_and(|(_, draws)| *draws) {
        return Err(UNDRAWN.into());
    }
    if !needed {
        return Ok(());
    }
    let record = match settled {
        Some((record, _)) => Some(record),
        None => opus_stage(sid).await?,
    };
    let Some(record) = record else { return Ok(()) };
    let (_, flow) = flow_of(&record);
    if !flow.is_empty() && matches!(stage(sid, &record, flow).await?, Stage::Drawn) {
        return Err(UNDRAWN.into());
    }
    Ok(())
}
