//! `GET /api/v1/chat/card/{session_id}` (api/v1/chat_card.read_card, application/card_press.current): the part's one
//! live card as the page draws it, and where the part's reading stands. On a part Opus owns (engineer-owner-rs over the
//! session's columns, its upload and the stage's stored choice) the card is read and drawn here (card-rules-rs,
//! card-view-rs, fea-check-rs, engineer-owner-rs `missing_of`); on a part no Opus path owns, the older routes first
//! bring their plan card up to date (card_press.sync_plan writes), so that request is Python's. The owner is decided
//! from the session's row before the request is counted, as the studies route decides its reaping reads.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::build_ledger_record::contract::{LIVE_CARD, PART_READING, shaped};
use super::projects::{scope, to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api::{self, json as respond};
use crate::storage::ReadError;
use crate::stored_json;

/// The session's row as the card reads it.
pub(super) struct Session {
    /// `engineer_chat.session_fields`: the columns the ownership check reads.
    pub(super) fields: Value,
    pub(super) source_id: Option<uuid::Uuid>,
    pub(super) job_id: Option<uuid::Uuid>,
    notes: Value,
    pub(super) interpretation: Option<uuid::Uuid>,
    owner_id: String,
    organization_id: Option<uuid::Uuid>,
}

/// What the ownership check reads besides the session: its upload and the stage's stored choice.
pub(super) struct Owner {
    pub(super) source: Option<Value>,
    pub(super) choice: String,
    pub(super) settled: bool,
    /// `engineer_chat.owns`, None when it could not be read as data (Python's to answer)
    pub(super) opus: Option<bool>,
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if route.ends_with("/repair") {
        return repair(params, req).await;
    }
    if route.ends_with("/save") {
        return save(params, req).await;
    }
    // the `uuid.UUID` path parameter, read as FastAPI reads it before the handler runs
    let params = match crate::validation::path_uuids(&params, &["session_id"]) {
        Ok(canonical) => canonical,
        Err(_) if auth::needs_python(req.headers()) => return to_python(req).await,
        Err(items) => return crate::validation::refused_for_owner(req, items).await,
    };
    let Some(sid) = params
        .get("session_id")
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return to_python(req).await;
    };
    if auth::needs_python(req.headers()) {
        return to_python(req).await;
    }
    let sid_text = sid.hyphenated().to_string();
    let Ok(part) = opus_part(sid, &sid_text).await else {
        return to_python(req).await; // the older routes' card sync writes first
    };
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let p = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    let Some((session, owner)) = part else {
        return not_found();
    };
    match owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => return not_found(),
        Err(e) => return python_api::server_error("card_view", e),
    }
    let got = match current(&session, &sid_text, &owner).await {
        Ok(card) => card_out(card, &sid_text).await,
        Err(e) => Err(e),
    };
    match got {
        Ok(body) => respond(StatusCode::OK, &body),
        Err(e) => python_api::server_error("card_view", e),
    }
}

/// Whose card it is, read before counting (reads only): the session with what the ownership check read, none when
/// there is no such session; Err when the part is not Opus's (or its row cannot be read): Python's, whose older routes
/// sync their plan card first.
async fn opus_part(sid: uuid::Uuid, sid_text: &str) -> Result<Option<(Session, Owner)>, ()> {
    if !CARD_READ_HERE {
        return Err(());
    }
    let Some(session) = session_of(sid).await.map_err(|_| ())? else {
        return Ok(None);
    };
    let owner = owner_of(&session, sid_text).await.map_err(|_| ())?;
    if owner.opus != Some(true) {
        return Err(());
    }
    Ok(Some((session, owner)))
}

pub(super) fn not_found() -> Response {
    respond(
        StatusCode::NOT_FOUND,
        &json!({ "detail": "Session not found" }),
    )
}

/// `SessionRepository.get_for_owner`: the caller's own session (its tenant's scope).
pub(super) async fn owned(p: &auth::Principal, sid: uuid::Uuid) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    sqlx::query(&format!(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map(|row| row.is_some())
    .map_err(|e| e.to_string())
}

/// The session's row with the columns the card reads, whoever owns it (the caller's scope is read after counting).
/// JSON columns are read as their text and parsed as the driver's `json.loads` parses them.
pub(super) async fn session_of(sid: uuid::Uuid) -> Result<Option<Session>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT job_id, purpose, dimensionality, input_kind, messages::text AS messages, \
         intake_gate::text AS intake_gate, intake_patches::text AS intake_patches, geometry_source_id, \
         user_notes::text AS user_notes, geometry_interpretation_id, owner_id, organization_id \
         FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    let job_id: Option<uuid::Uuid> = r.try_get("job_id").map_err(col)?;
    let source_id: Option<uuid::Uuid> = r.try_get("geometry_source_id").map_err(col)?;
    let text = |name: &str| -> Result<Value, String> {
        Ok(json!(r.try_get::<Option<String>, _>(name).map_err(col)?))
    };
    let doc = |name: &str| -> Result<Value, String> {
        match r.try_get::<Option<String>, _>(name).map_err(col)? {
            None => Ok(Value::Null),
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
                .ok_or_else(|| format!("{name}: not JSON as stored")),
        }
    };
    let fields = json!({
        "id": sid.hyphenated().to_string(),
        "job_id": job_id.map(|j| j.hyphenated().to_string()),
        "purpose": text("purpose")?,
        "dimensionality": text("dimensionality")?,
        "input_kind": text("input_kind")?,
        "messages": doc("messages")?,
        "intake_gate": doc("intake_gate")?,
        "intake_patches": doc("intake_patches")?,
        "geometry_source_id": source_id.map(|s| s.hyphenated().to_string()),
        "analysis": analysis_of(&sid.hyphenated().to_string()).await,
    });
    Ok(Some(Session {
        fields,
        source_id,
        job_id,
        notes: doc("user_notes")?,
        interpretation: r.try_get("geometry_interpretation_id").map_err(col)?,
        owner_id: r.try_get("owner_id").map_err(col)?,
        organization_id: r.try_get("organization_id").map_err(col)?,
    }))
}

/// The upload (`engineer_chat.source_fields`) and the stage's stored choice (`shell_check._stored_choice`).
/// Whether the ownership check is read here (engineer-owner-rs follows main #650-#652: the plan record's analysis).
const OWNERS_READ_HERE: bool = true;

/// Whether the card is drawn here: off until this file's card read and Save follow main #650-#652 (`_row` now settles
/// the plan record and holds the part on Opus's part; the live rows, `due`, the "missed" and "lacks" facts; the Save's
/// part rows and re-plan). The card, the history and the reply poll (which draw it) are Python's meanwhile.
pub(super) const CARD_READ_HERE: bool = false;

/// `plan_record.analysis(plan_record.read(sid))`: what the plan record says the part is meshed for - its "analysis"
/// when it is one of the four, else its older "flow" (external, internal) as the analysis - "" when none is kept or
/// it cannot be read (`geometry_check.read_opus_stage`: any failure, or no dict, is `{}`).
async fn analysis_of(sid: &str) -> String {
    let raw = crate::storage::get_bytes(&format!("sessions/{sid}/geometry_check/opus_stage.json")).await;
    let record = raw
        .ok()
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    let Some(record) = record else {
        return String::new();
    };
    let text = |name: &str| record.get(name).and_then(Value::as_str).unwrap_or_default();
    let got = text("analysis");
    if matches!(got, "fea" | "external_cfd" | "internal_cfd" | "cfd") {
        return got.to_owned();
    }
    match text("flow") {
        "external" => "external_cfd".into(),
        "internal" => "internal_cfd".into(),
        _ => String::new(),
    }
}

pub(super) async fn owner_of(session: &Session, sid: &str) -> Result<Owner, String> {
    if !OWNERS_READ_HERE {
        return Err("the ownership check is Python's until engineer-owner-rs follows main #650-#652".into());
    }
    let source = match session.source_id {
        None => None,
        Some(id) => {
            let pool = crate::db::pool().ok_or("database settings unreadable")?;
            let row = sqlx::query(
                "SELECT suffix_hint, original_filename FROM geometry_sources WHERE id = $1",
            )
            .bind(id)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
            let col = |e: sqlx::Error| e.to_string();
            match row {
                Some(r) => Some(json!({
                    "suffix_hint": r.try_get::<String, _>("suffix_hint").map_err(col)?,
                    "original_filename": r.try_get::<String, _>("original_filename").map_err(col)?,
                })),
                None => None,
            }
        }
    };
    let (choice, settled) = stage_choice(sid).await?;
    let opus = engineer_owner_rs::port::owns_data(
        session.fields.clone(),
        source.clone(),
        json!(choice),
        json!([choice, settled]),
    )
    .ok();
    Ok(Owner {
        source,
        choice,
        settled,
        opus,
    })
}

/// `shell_check._stored_choice`: ("shell" | "mixed", true) as confirmed, else ("solid", a shell picked that could not
/// be made); ("solid", false) when nothing says.
/// Err for a record `json.loads` reads that this side does not hold as Python does (another encoding, nested past the
/// reader's depth, a key holding half of a surrogate pair): the owner is then Python's to read.
async fn stage_choice(sid: &str) -> Result<(String, bool), String> {
    let raw =
        crate::storage::get_bytes(&format!("sessions/{sid}/geometry_check/confirmed.json")).await;
    let Ok(raw) = raw else {
        return Ok(("solid".into(), false));
    };
    let Some(record) = stored_json::loads_for_ports(&raw) else {
        return match crate::validation::py_json::loads(&raw) {
            crate::validation::py_json::Loaded::Invalid { .. } => Ok(("solid".into(), false)),
            _ => Err("confirmed.json: a record only Python reads".into()),
        };
    };
    let empty = Map::new();
    let m = stored_json::dict(&record).unwrap_or(&empty);
    if let Some(got @ ("shell" | "mixed")) = m.get("fea_mesh_as").and_then(Value::as_str) {
        return Ok((got.to_owned(), true));
    }
    let picked = match m
        .get("fea_mesh_as_picked")
        .filter(|v| vocabulary_rs::port::truthy(v))
    {
        Some(v) => match turn_rs::port::py_str(v) {
            Ok(s) => s,
            Err(_) => return Ok(("solid".into(), false)), // (an `except` around the whole read)
        },
        None => String::new(),
    };
    Ok(("solid".into(), picked.starts_with("shell")))
}

/// `artifact_keys.engineer_chat_key`.
fn key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/engineer/{name}")
}

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

/// `card_press._store_json`: `exists`, then `json.loads` of the object, a dict or none; Err when the store or the JSON
/// fails.
async fn store_json(key: &str) -> Result<Option<Value>, String> {
    if !crate::storage::exists(key).await? {
        return Ok(None);
    }
    let raw = crate::storage::get_bytes(key).await?;
    let got = stored_json::loads_for_ports(&raw).ok_or("JSONDecodeError")?;
    Ok(stored_json::dict(&got).is_some().then_some(got))
}

/// `card_press.part_reading`: where the part's reading stands, none when no reading was begun. Its marker's read and
/// the wake's are caught; drawing the view from a marker it cannot read raises, as in Python (outside every try).
async fn part_reading(sid: &str) -> Result<Value, String> {
    let Ok(m) = store_json(&key(sid, "preread.json")).await else {
        return Ok(Value::Null); // not known now; the page asks again
    };
    let state = card_view_rs::port::reading_state(m.clone())?;
    if state.is_null() {
        return Ok(Value::Null);
    }
    let m = m.unwrap_or(Value::Null);
    let at = now();
    let (mut known, mut woke) = (json!(true), Value::Null);
    // (stopped by the user: no turn is woken)
    let stopped = stored_json::dict(&m)
        .and_then(|d| d.get("stopped"))
        .is_some_and(vocabulary_rs::port::truthy);
    if state != json!("running")
        && !stopped
        && let Ok(Some((k, w))) = woken(sid, &m, at).await
    {
        (known, woke) = (k, w);
    }
    card_view_rs::port::reading_view(m, state, json!(at), Some(known), Some(woke))
}

/// A `(known, key)` pair as a port returns it.
fn pair(v: &Value) -> Option<(Value, Value)> {
    let items = v
        .get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| v.as_array())?;
    match items.as_slice() {
        [a, b] => Some((a.clone(), b.clone())),
        _ => None,
    }
}

/// `card_press._woken`: (known, the key of the turn the reading's end woke).
async fn woken(sid: &str, m: &Value, at: f64) -> Result<Option<(Value, Value)>, String> {
    let since = match stored_json::dict(m)
        .and_then(|m| m.get("since"))
        .filter(|v| vocabulary_rs::port::truthy(v))
    {
        Some(v) => turn_rs::port::number(v)?,
        None => 0.0,
    };
    let wake = store_json(&key(sid, "wake.json"))
        .await?
        .unwrap_or_else(|| json!({}));
    let got = card_view_rs::port::wake_key(wake, json!(since))?;
    if !got.is_null() {
        return Ok(pair(&got));
    }
    let asked = store_json(&key(sid, "preread-asked.json"))
        .await?
        .unwrap_or_else(|| json!({}));
    Ok(pair(&card_view_rs::port::asked_wait(
        asked,
        m.clone(),
        json!(at),
    )?))
}

/// `card_press.repair_hint`: whether the part check suggests repairing first; (false, "") when it cannot be read.
async fn repair_hint(sid: &str) -> Value {
    let no = json!({ "$tuple": [false, ""] });
    let stored =
        match crate::storage::read_object(&format!("sessions/{sid}/geometry_check/scout.json"))
            .await
        {
            Ok(raw) => match stored_json::loads_for_ports(&raw) {
                Some(v) => v,
                None => return no,
            },
            Err(ReadError::NotFound) => json!({}), // (read_check: no check stored is None)
            Err(_) => return no,
        };
    let facts = match stored_json::dict(&stored) {
        Some(m) => m
            .get("facts")
            .filter(|v| vocabulary_rs::port::truthy(v))
            .cloned()
            .unwrap_or_else(|| json!({})),
        None => json!({}),
    };
    let Ok(codes) = fea_check_rs::port::problem_codes(Some(facts)) else {
        return no;
    };
    card_view_rs::port::hint_of(codes).unwrap_or(no)
}

/// `card_press.said_rows`: each note the user typed, and the part's bound unit - the rows the card does not have.
async fn said_rows(session: &Session, rows: Value) -> Value {
    let mut out: Vec<Value> = Vec::new();
    let notes = if vocabulary_rs::port::truthy(&session.notes) {
        session.notes.clone()
    } else {
        json!([])
    };
    let Ok(notes) = user_notes_rs::port::clean(notes) else {
        return json!(out);
    };
    match card_view_rs::port::note_rows(json!(notes), rows.clone()) {
        Ok(Value::Array(got)) => out.extend(got),
        _ => return json!(out),
    }
    let unit = match session.interpretation {
        Some(id) => bound_unit(session, id).await,
        None => Value::Null,
    };
    if let Ok(Value::Array(got)) = card_view_rs::port::unit_rows(unit, rows) {
        out.extend(got);
    }
    json!(out)
}

/// `engineer_part.bound_unit(...).get("unit")`: the unit of the interpretation bound to the session (in the session
/// owner's scope), none when it cannot be read.
async fn bound_unit(session: &Session, id: uuid::Uuid) -> Value {
    let Some(pool) = crate::db::pool() else {
        return Value::Null;
    };
    let (where_, arg) = match session.organization_id {
        Some(org) => ("organization_id = $2::uuid", org.to_string()),
        None => ("owner_id = $2", session.owner_id.clone()),
    };
    let row = sqlx::query(&format!(
        "SELECT unit, basis FROM geometry_interpretations WHERE id = $1 AND {where_}"
    ))
    .bind(id)
    .bind(arg)
    .fetch_optional(pool)
    .await;
    let Ok(Some(r)) = row else {
        return Value::Null;
    };
    let unit: Option<String> = r.try_get("unit").ok();
    let basis: Option<String> = r.try_get("basis").ok();
    // (`LengthUnit(row.unit)` and `ResolutionBasis(row.basis)` refuse any other value: the read fails)
    match (unit.as_deref(), basis.as_deref()) {
        (Some(u @ ("m" | "mm" | "cm" | "in")), Some("file_declared" | "user_confirmed")) => {
            json!(u)
        }
        _ => Value::Null,
    }
}

/// `card_press.missing`: the one thing the card still lacks, "" when nothing (or when a fact cannot be read).
async fn missing(session: &Session, sid: &str, row: &Option<Value>, owner: &Owner) -> Value {
    let mut facts = Map::new();
    loop {
        let got =
            match engineer_owner_rs::port::missing_of(row.clone(), Value::Object(facts.clone())) {
                Ok(got) => got,
                Err(e) => {
                    eprintln!("card press: what the card lacks was not read - session={sid}: {e}");
                    return json!("");
                }
            };
        if let Some(say) = got.get("say") {
            return say.clone();
        }
        let Some(name) = got.get("read").and_then(Value::as_str).map(str::to_owned) else {
            return json!("");
        };
        match fact(&name, session, sid, owner).await {
            Ok(f) => {
                facts.insert(name, f);
            }
            Err(e) => {
                eprintln!("card press: what the card lacks was not read - session={sid}: {e}");
                return json!("");
            }
        }
    }
}

/// `card_press._fact`: one fact `missing_of` asks for, read only when it is asked.
async fn fact(name: &str, session: &Session, sid: &str, owner: &Owner) -> Result<Value, String> {
    Ok(match name {
        // (read again after a repair's write: the part may have changed hands since the check before counting)
        "opus" => json!(
            owner
                .opus
                .ok_or("whether Opus owns the part was not read")?
        ),
        // `engineer_chat.busy`: the newest message's slot still queued or being answered; unknown is nothing going
        "answering" => json!(busy(sid).await),
        "reading" => part_reading(sid).await?,
        // (main #652's facts: read as engineer_chat.missed and card_part.lacks once this file follows main; until then
        // OWNERS_READ_HERE is off and no request reaches here)
        "missed" | "lacks" => return Err(format!("the {name} fact is not read here yet")),
        "run" => json!(run_going(session.job_id).await?),
        "study" => json!(running_study(sid).await),
        // `unit_clarification.needs_confirmation`
        _ => json!(session.source_id.is_some() && session.interpretation.is_none()),
    })
}

/// `engineer_chat.busy`: the newest message's slot still queued or being answered; unknown is nothing going.
async fn busy(sid: &str) -> bool {
    match super::engineer_state::owed(sid).await {
        Ok(owed) => {
            let owed = (!owed.is_null()).then_some(owed);
            engineer_state_rs::port::going_at(owed, now()).unwrap_or(false)
        }
        Err(_) => false,
    }
}

/// `card_press._run_going`: the session's job is still in flight (`job_state.is_active`).
async fn run_going(job: Option<uuid::Uuid>) -> Result<bool, String> {
    let Some(job) = job else { return Ok(false) };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let status: Option<Option<String>> =
        sqlx::query_scalar("SELECT status::text FROM simulation_jobs WHERE id = $1")
            .bind(job)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?;
    Ok(matches!(
        status.flatten().as_deref(),
        Some("pending" | "running" | "queued")
    ))
}

/// `study_lead.running_study`: the name (else the id) of the newest study of this part building now, "" when none is
/// or the studies cannot be read.
async fn running_study(sid: &str) -> String {
    let Ok(id) = uuid::Uuid::parse_str(sid) else {
        return String::new();
    };
    let Ok(listed) = super::build_ledger_record::studies::list(id).await else {
        return String::new();
    };
    let studies = listed["studies"].as_array().cloned().unwrap_or_default();
    let Some(going) = studies
        .iter()
        .rev()
        .find(|s| s.get("status") == Some(&json!("running")))
    else {
        return String::new();
    };
    let id = going.get("id").cloned().unwrap_or(Value::Null);
    let name = going
        .get("name")
        .filter(|v| vocabulary_rs::port::truthy(v))
        .unwrap_or(&id);
    turn_rs::port::py_str(name).unwrap_or_default()
}

/// `card_press.current`: the part's live card as `live_card` draws it (not yet through the `LiveCard` model: a 409
/// carries it as it is), null with none.
pub(super) async fn current(session: &Session, sid: &str, owner: &Owner) -> Result<Value, String> {
    let row = front(sid).await?;
    let row = (!row.is_null()).then_some(row);
    let (hint, extra) = match &row {
        Some(r) => {
            let hint = repair_hint(sid).await;
            let extra = if r.get("kind") == Some(&json!("plan")) {
                said_rows(session, r.get("rows").cloned().unwrap_or(Value::Null)).await
            } else {
                json!([])
            };
            (hint, extra)
        }
        None => (json!({ "$tuple": [false, ""] }), json!([])),
    };
    let lacks = missing(session, sid, &row, owner).await;
    Ok(stored_json::from_port(card_view_rs::port::live_card(
        row,
        extra,
        Some(lacks),
        Some(hint),
        // (main #652's live rows and `due`: read once this file follows main; OWNERS_READ_HERE is off until then)
        None,
        None,
    )?))
}

/// `chat_card._out`: {card, part_reading}, as `CardOut` dumps them.
async fn card_out(card: Value, sid: &str) -> Result<Value, String> {
    let card = if card.is_null() {
        Value::Null
    } else {
        shaped(&card, LIVE_CARD, "LiveCard")?
    };
    let reading = stored_json::from_port(part_reading(sid).await?);
    let reading = if reading.is_null() {
        Value::Null
    } else {
        shaped(&reading, PART_READING, "PartReading")?
    };
    Ok(json!({ "card": card, "part_reading": reading }))
}

/// `RepairIn` as pydantic takes it without converting anything: {id: 1-64 characters, revision: an int >= 1, choice:
/// "direct" | "repair"} (other fields ignored). None for any other body: Python answers it (its 422 lists every
/// error, the path's with the body's, and pydantic's lax conversions are its own).
fn repair_in(content_type: Option<&str>, bytes: &[u8]) -> Option<(String, i64, String)> {
    if !json_body(content_type) {
        return None;
    }
    let Ok(Value::Object(m)) = serde_json::from_slice::<Value>(bytes) else {
        return None;
    };
    let id = m.get("id")?.as_str()?;
    let revision = m.get("revision")?.as_i64()?;
    let choice = m.get("choice")?.as_str()?;
    let chars = id.chars().count();
    ((1..=64).contains(&chars) && revision >= 1 && matches!(choice, "direct" | "repair"))
        .then(|| (id.to_owned(), revision, choice.to_owned()))
}

/// The steps a card write takes before its own, as the original orders them: the path and the body as FastAPI reads
/// them (any it refuses or converts is Python's: its 422 lists every error), the part's owner (a part no Opus path owns
/// is Python's: its card sync writes first), the rate limit, the caller, the owner-scoped 404. Err with the answer when
/// it ends there.
async fn write_prelude<T>(
    params: HashMap<String, String>,
    req: Request,
    read: impl FnOnce(Option<&str>, &[u8]) -> Option<T>,
) -> Result<(uuid::Uuid, String, T, Session, Owner), Response> {
    let canonical = crate::validation::path_uuids(&params, &["session_id"]).ok();
    let Some(sid) = canonical
        .as_ref()
        .and_then(|p| p.get("session_id"))
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return Err(to_python(req).await);
    };
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 16 * 1024 * 1024).await else {
        return Err(respond(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        ));
    };
    let content_type = parts
        .headers
        .get("content-type")
        .and_then(|v| v.to_str().ok());
    let asked = read(content_type, &bytes);
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    let Some(asked) = asked else {
        return Err(to_python(req).await);
    };
    if auth::needs_python(req.headers()) {
        return Err(to_python(req).await);
    }
    let sid_text = sid.hyphenated().to_string();
    let Ok(part) = opus_part(sid, &sid_text).await else {
        return Err(to_python(req).await);
    };
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return Err(limited);
    }
    let p = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return Err(res),
        Credential::Proxy => unreachable_proxy(),
    };
    let Some((session, owner)) = part else {
        return Err(not_found());
    };
    match owned(&p, sid).await {
        Ok(true) => Ok((sid, sid_text, asked, session, owner)),
        Ok(false) => Err(not_found()),
        Err(e) => Err(python_api::server_error("card_view", e)),
    }
}

/// A card write's answer: 200 with `CardOut`, or the `HTTPException` whose detail carries the card as it is (written
/// by Starlette's `JSONResponse` with `json.dumps`: allow_nan=False, the text as UTF-8, so a NaN or half of a
/// surrogate pair is a 500 there).
fn answered(got: Result<(StatusCode, Value), String>) -> Response {
    match got {
        Ok((StatusCode::OK, body)) => respond(StatusCode::OK, &body),
        Ok((status, body)) if !stored_json::unsendable(&body, false) => {
            python_api::json_dumps(status, &body)
        }
        Ok(_) => {
            python_api::server_error("card_view", "the refusal's card cannot be written as JSON")
        }
        Err(e) => python_api::server_error("card_view", e),
    }
}

/// `POST /api/v1/chat/card/{session_id}/repair` (chat_card.choose_repair, card_press.choose_repair): the card's repair
/// choice taken at once as its next revision, on the revision the user saw, under the session's row lock; 409 with the
/// reason and the card as it is now when it was not taken.
async fn repair(params: HashMap<String, String>, req: Request) -> Response {
    match write_prelude(params, req, repair_in).await {
        Ok((sid, sid_text, (card_id, revision, choice), _, _)) => {
            answered(chosen(sid, &sid_text, &card_id, revision, &choice).await)
        }
        Err(res) => res,
    }
}

/// `card_press.choose_repair` after the session was found: the choice under the session's row lock, then the card as
/// it is now (read again, as `current(await held())` reads it).
async fn chosen(
    sid: uuid::Uuid,
    sid_text: &str,
    card_id: &str,
    revision: i64,
    choice: &str,
) -> Result<(StatusCode, Value), String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    // `msg.under_session_lock`: `SessionRepository.get_for_update`, the step, the commit
    sqlx::query(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    let (got, row) = set_repair(sid_text, card_id, revision, choice).await?;
    tx.commit().await.map_err(|e| e.to_string())?;
    let card = match session_of(sid).await? {
        Some(session) => {
            let owner = owner_of(&session, sid_text).await?;
            current(&session, sid_text, &owner).await?
        }
        None => Value::Null,
    };
    if got == card_rules_rs::port::OK {
        return Ok((StatusCode::OK, card_out(card, sid_text).await?));
    }
    let reply = card_view_rs::port::repair_refusal(got, (!row.is_null()).then_some(row))?;
    Ok((
        StatusCode::CONFLICT,
        json!({ "detail": { "message": stored_json::from_port(reply), "card": card } }),
    ))
}

/// `CardRule.front`: the part's card record, as the ports take it (none when there is none or it cannot be read).
async fn front(sid: &str) -> Result<Value, String> {
    let raw = crate::storage::get_bytes(&key(sid, "front_card.json"))
        .await
        .ok()
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    card_rules_rs::port::as_front(json!(sid), raw)
}

/// `CardRule.set_repair` (by the page, no why): (OK | OLD | NONE | BUSY | LOCKED, the card as it stands).
async fn set_repair(
    sid: &str,
    card_id: &str,
    revision: i64,
    choice: &str,
) -> Result<(String, Value), String> {
    let row = front(sid).await?;
    let got = card_rules_rs::port::repair_set(
        (!row.is_null()).then_some(row),
        json!(card_id),
        json!(revision),
        json!(choice),
        Some(json!("")),
        Some(json!("page")),
        json!(now()),
    )?;
    let items = got
        .get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| got.as_array())
        .cloned()
        .unwrap_or_default();
    let [got, row, keep] = items.as_slice() else {
        return Err(format!("repair_set answered {got}"));
    };
    let got = got.as_str().unwrap_or_default().to_owned();
    if !vocabulary_rs::port::truthy(keep) {
        return Ok((got, row.clone()));
    }
    // `_write`: `json.dumps(row, default=str)` kept as the card record
    let body = stored_json::dumps(&stored_json::from_port(row.clone()));
    if let Err(e) = crate::storage::put_bytes(
        &key(sid, "front_card.json"),
        body.into_bytes(),
        "application/json",
    )
    .await
    {
        eprintln!("card rule: front_card.json was not kept - session={sid}: {e}");
        return Ok((card_rules_rs::port::BUSY.to_owned(), front(sid).await?));
    }
    push_changed(sid).await;
    Ok((card_rules_rs::port::OK.to_owned(), row.clone()))
}

/// `CardRule.push_changed`: the page watching this part is told its card changed (`chat_push.publish_event` of
/// `changed_push`, on the conversation's channel). Never fails: the page reads the card with every answer.
async fn push_changed(sid: &str) {
    let row = match front(sid).await {
        Ok(row) if !row.is_null() => row,
        Ok(_) => json!({}),
        Err(e) => return eprintln!("card rule: the card's push failed - session={sid}: {e}"),
    };
    let got = card_rules_rs::port::changed_push(row)
        .and_then(|body| chat_push_payloads_rs::port::event_payload(json!("live_card"), body));
    let got = match got {
        Ok(None) => {
            return eprintln!(
                "chat push: a live_card event was not sent (a field the socket does not forward) - session={sid}"
            );
        }
        Ok(Some(got)) => got,
        Err(e) => return eprintln!("card rule: the card's push failed - session={sid}: {e}"),
    };
    let body = stored_json::dumps(&stored_json::from_port(got));
    // `redis.publish_chat`: one message on `chat:{sid}:live` (no key prefix)
    let sent = async {
        let client = redis::Client::open(python_api::optional_env(
            "REDIS_URL",
            "redis://localhost:6379/0",
        ))
        .map_err(|e| e.to_string())?;
        let mut conn = client
            .get_multiplexed_async_connection()
            .await
            .map_err(|e| e.to_string())?;
        redis::cmd("PUBLISH")
            .arg(format!("chat:{sid}:live"))
            .arg(body)
            .query_async::<i64>(&mut conn)
            .await
            .map_err(|e| e.to_string())
    };
    if let Err(e) = sent.await {
        eprintln!("chat push: live_card event not sent - session={sid}: {e}");
    }
}

/// A body FastAPI reads as JSON without question.
fn json_body(content_type: Option<&str>) -> bool {
    content_type
        .and_then(|v| v.split(';').next())
        .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
}

/// `SaveIn` as pydantic takes it without converting anything: {id: 1-64 characters, revision: an int >= 1, ops: 1-40
/// dicts} (other fields ignored), the ops as `json.loads` reads them (NaN, long ints and half pairs as the ports take
/// them). None for any other body: Python answers it.
fn save_in(content_type: Option<&str>, bytes: &[u8]) -> Option<(String, i64, Value)> {
    if !json_body(content_type) {
        return None;
    }
    let body = stored_json::loads_for_ports(bytes)?;
    let m = body.as_object().filter(|m| !m.contains_key("$object"))?;
    let id = m.get("id")?.as_str()?;
    let revision = m.get("revision")?.as_i64()?;
    let ops = m.get("ops")?.as_array()?;
    let fits = (1..=64).contains(&id.chars().count())
        && revision >= 1
        && (1..=40).contains(&ops.len())
        && ops.iter().all(|op| stored_json::dict(op).is_some());
    fits.then(|| (id.to_owned(), revision, Value::Array(ops.clone())))
}

/// `POST /api/v1/chat/card/{session_id}/save` (chat_card.save_card, card_press.save_card): the user's edits on the
/// card's form, on the card and revision they saw, taken as its next revision under the session's row lock (no chat
/// message, no Opus turn, nothing started). 422 with the rows whose values can't work and the card as it is; 409 with
/// the reason and the card as it is when it was not taken.
async fn save(params: HashMap<String, String>, req: Request) -> Response {
    // a log of Saves `json.loads` reads and Rust does not (a key holding half of a surrogate pair, nesting past
    // py_json's depth: a Save Python took): Python's, so the next Save appends to it rather than starting it afresh
    let canonical = crate::validation::path_uuids(&params, &["session_id"]).ok();
    if let Some(sid) = canonical.as_ref().and_then(|p| p.get("session_id")) {
        let raw = crate::storage::get_bytes(&key(sid, "card_changes.json")).await;
        if raw.is_ok_and(|raw| stored_json::loads_for_ports(&raw).is_none()) {
            return to_python(req).await;
        }
    }
    match write_prelude(params, req, save_in).await {
        Ok((sid, sid_text, (card_id, revision, ops), session, owner)) => {
            answered(saved(sid, &sid_text, &card_id, revision, ops, &session, &owner).await)
        }
        Err(res) => res,
    }
}

/// The card as it is now, read again (`current(await held())`).
async fn card_now(sid: uuid::Uuid, sid_text: &str) -> Result<Value, String> {
    match session_of(sid).await? {
        Some(session) => {
            let owner = owner_of(&session, sid_text).await?;
            current(&session, sid_text, &owner).await
        }
        None => Ok(Value::Null),
    }
}

/// `card_press.save_card` after the session was found.
async fn saved(
    sid: uuid::Uuid,
    sid_text: &str,
    card_id: &str,
    revision: i64,
    ops: Value,
    session: &Session,
    owner: &Owner,
) -> Result<(StatusCode, Value), String> {
    let refused = |why: Value, rows: Option<Value>| async move {
        let card = card_now(sid, sid_text).await?;
        Ok::<_, String>(match rows {
            Some(rows) if vocabulary_rs::port::truthy(&rows) => (
                StatusCode::UNPROCESSABLE_ENTITY,
                json!({ "detail": { "message": why, "rows": stored_json::from_port(rows), "card": card } }),
            ),
            _ => (
                StatusCode::CONFLICT,
                json!({ "detail": { "message": stored_json::from_port(why), "card": card } }),
            ),
        })
    };
    // `_row(session)` on Opus's part reads the card only
    let row = front(sid_text).await?;
    if !row.is_null()
        && vocabulary_rs::port::truthy(&card_view_rs::port::_is(
            Some(row.clone()),
            json!(card_id),
            json!(revision),
        )?)
    {
        let kind = row.get("kind").and_then(Value::as_str);
        if matches!(kind, Some("plan" | "change")) && run_going(session.job_id).await? {
            return refused(json!(card_view_rs::port::RUN_GOING), None).await;
        }
        if owner.opus == Some(true) && busy(sid_text).await {
            // (the turn going now ends by putting its plan on the card: it would go over the Save)
            return refused(json!(card_view_rs::port::SAVE_WHILE_OPUS), None).await;
        }
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    // `msg.under_session_lock`: `SessionRepository.get_for_update`, the step, the commit
    sqlx::query(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(|e| e.to_string())?;
    let (got, why) = form_save(sid_text, card_id, revision, ops).await?;
    tx.commit().await.map_err(|e| e.to_string())?;
    if got == card_rules_rs::port::OK {
        let card = card_now(sid, sid_text).await?;
        return Ok((StatusCode::OK, card_out(card, sid_text).await?));
    }
    if why.is_array() {
        return refused(json!(card_view_rs::port::SAVE_ROWS), Some(why)).await;
    }
    refused(card_view_rs::port::save_refusal(got, Some(why))?, None).await
}

/// `card_form.save` (the caller holds the session's row lock): the Save checked and taken as the card's next revision
/// (card-form-save-rs `save_step`), the log of Saves then the card kept, the page told. (OK | OLD | NONE | BUSY |
/// "refused", the plain reason: a string, or the rows' list).
async fn form_save(
    sid: &str,
    card_id: &str,
    revision: i64,
    ops: Value,
) -> Result<(String, Value), String> {
    let row = front(sid).await?;
    // `CR._read(sid, LOG)`: the stored record when it is a dict (one Rust cannot read went to Python before counting)
    let kept = crate::storage::get_bytes(&key(sid, "card_changes.json"))
        .await
        .ok()
        .and_then(|raw| stored_json::loads_for_ports(&raw))
        .filter(|v| stored_json::dict(v).is_some());
    let change_id = uuid::Uuid::new_v4().simple().to_string()[..12].to_owned();
    let got = card_form_save_rs::port::save_step(
        (!row.is_null()).then_some(row),
        json!(card_id),
        json!(revision),
        ops,
        kept,
        json!(now()),
        json!(change_id),
        // (main #652's live rows, part size and holds: read once this file follows main; OWNERS_READ_HERE is off)
        None,
        None,
        None,
    )?;
    let said = got
        .get("got")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    if said != card_rules_rs::port::OK {
        return Ok((said, got.get("why").cloned().unwrap_or(Value::Null)));
    }
    let busy = (card_rules_rs::port::BUSY.to_owned(), json!(""));
    for (name, record) in [
        ("card_changes.json", &got["log"]),
        ("front_card.json", &got["new"]),
    ] {
        // `CR._write`: `json.dumps(row, default=str)`, a failure logged and answered BUSY
        let body = stored_json::dumps(&stored_json::from_port(record.clone()));
        if let Err(e) =
            crate::storage::put_bytes(&key(sid, name), body.into_bytes(), "application/json").await
        {
            eprintln!("card rule: {name} was not kept - session={sid}: {e}");
            return Ok(busy);
        }
    }
    push_changed(sid).await;
    Ok((said, json!("")))
}
