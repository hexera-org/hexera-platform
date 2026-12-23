//! The plan card's Proceed on a part Opus owns, started here (application/card_press._start_plan): what the pressed
//! revision of the card gives the run (`card_part.run_of`, run-of-rs), the plan armed for the press under the session's
//! row lock (`message.arm_for_press` / `_engineer_approval`, press-arm-rs), then the approval authority's start
//! (`approval.confirm_pending_approval`): the compare-and-set under the lock, what the tenant can pay for and may run
//! (`spend_gate.admit`, `JobService.check_quotas`), the session's geometry, the job row linked in the same
//! transaction, the run payload (dispatch-notes-rs, dispatch-build-rs) checked against the approval, and the launch
//! (`pipeline_run.dispatch`: the payload kept on the job, the Celery message on `simulation_jobs` byte for byte as
//! `run_simulation.apply_async` writes it, the submission recorded).
//!
//! Python's, foreseen before anything is counted (`foreseen`): a part whose plan, once armed, would no longer be Opus's
//! (the press then reads the notes first: `_read_notes_first`), and a launcher other than Celery. Under the lock, before anything but the claim is written, a row that
//! reads otherwise than foreseen hands the press back (`Outcome::Handover`: the claim is given back and Python answers).

use std::time::Duration;

use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::super::run_contract;
use super::super::{Session, push_changed};
use super::{Pressing, keep, last_run, live};
use crate::{auth, python_api, stored_json};

type R<T> = Result<T, String>;

/// What a started press came to.
pub(super) enum Outcome {
    /// It started: the answer (`PressOut`'s fields).
    Started(Value),
    /// It started nothing: the plain reason (the card waits again: `CR.not_started`).
    Refused(Value),
    /// The locked row reads otherwise than foreseen, before anything but the claim was written: Python's.
    Handover,
    /// It started, and the answer cannot be made (Python's response model refuses it): a server error.
    Failed(String),
}

/// `message.NO_PLAN_AT_PRESS`.
const NO_PLAN_AT_PRESS: &str = "Nothing started: there is no plan to start yet.";
/// `arm_for_press`'s refusal of a session that is not the caller's.
const NOT_FOUND: &str = "This chat could not be found.";
/// `approval.DISPATCHED`, `APPROVED_CARD`, `ENGINEER_TOKEN`, `PART_REOPENED`.
const DISPATCHED: &str = "dispatched";
const APPROVED_CARD: &str = "card";
const ENGINEER_TOKEN: &str = "engineer";
const PART_REOPENED: &str = "part_reopened";
/// `card_rules.REPAIR_GOAL`: the run's repair goal for the card's repair choice.
fn repair_goal_of_choice(choice: &str) -> Option<&'static str> {
    match choice {
        "direct" => Some("off"),
        "repair" => Some("meshing"),
        _ => None,
    }
}
/// `message.DID_NOT_START_REPLY.format(why=DID_NOT_START_WHY)`.
const DID_NOT_START: &str = "That run did not start: the plan could not be handed to the mesher. Press Proceed to try again.";
/// `approval.confirm_pending_approval`'s answers.
const NO_GEOMETRY: &str = "No geometry is associated with this session. Upload a file first.";
const NO_UNIT: &str = "This geometry has no confirmed unit yet, so its physical size is unknown. Confirm what the \
                       file's units represent, then try again.";
const EXPIRED: &str = "This geometry was removed after its retention period. Upload the file again to start a new run.";
const ALREADY_DISPATCHED: &str = "That configuration has already been dispatched.";
const CREATE_FAILED: &str = "Failed to create simulation job";
/// `run_simulation`'s time limits (`time_limit`, `soft_time_limit`).
const TIME_LIMITS: (i64, i64) = (90000, 86400);

fn now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

fn new_hex() -> String {
    uuid::Uuid::new_v4().simple().to_string()
}

fn col(e: sqlx::Error) -> String {
    e.to_string()
}

/// A value of a port's answer as a plain value (a text holding half of a surrogate pair as the store's `$utf16`).
fn plain(v: Value) -> Value {
    stored_json::from_port(v)
}

/// `(a, b)` of a port's `{"$tuple": [a, b]}`.
fn pair(v: Value) -> R<(Value, Value)> {
    let items = v
        .get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| v.as_array())
        .cloned()
        .unwrap_or_default();
    match items.as_slice() {
        [a, b] => Ok((a.clone(), b.clone())),
        _ => Err(format!("a port answered {v}")),
    }
}

/// `card_view.failed_words("")`: a press that failed in plain words.
fn failed() -> R<Value> {
    card_view_rs::port::failed_words(json!(""))
}

// ----------------------------------------------------------------------------------------------- foreseen, reads only

/// The facts a start reads before it writes: the run the card gives, and what it would set on the part.
struct Facts {
    /// `run_of`'s answer, or the plain reason the press refuses with (a ValueError: `NOT_STARTED`), or the generic
    /// failure (any other error).
    run: Result<Value, Value>,
}

/// `card_press._start_plan`'s `run_of` on the claimed card, as the press reads it (`row.get("form")`,
/// `row.get("part") or {}`, its clock).
fn run_facts(row: &Value) -> R<Facts> {
    let mut form = row.get("form").cloned();
    let part = match row.get("part") {
        Some(p) if vocabulary_rs::port::truthy(p) => p.clone(),
        _ => json!({}),
    };
    let run = match run_of_rs::port::run_of_at(&mut form, part, now()) {
        Ok(run) => Ok(run),
        Err(e) => match e.strip_prefix("ValueError: ") {
            // `Refused(NOT_STARTED.format(why=str(exc)))` (not_started_why's `rstrip(".")` changes nothing on a reason
            // that ends otherwise)
            Some(why) if !why.ends_with('.') => {
                Err(card_view_rs::port::not_started_why(json!(why))?)
            }
            Some(_) => return Err("a run_of reason ending in a full stop".into()),
            None => Err(failed()?),
        },
    };
    Ok(Facts { run })
}

/// Whether the press of this plan card is started here, read only: the launcher is Celery and the part stays Opus's
/// once the plan is armed. A run the card cannot give, or a payload it cannot make, is refused here too. Read on
/// `conn` (the press's own transaction under the session's lock, or a connection of its own before counting).
pub(super) async fn foreseen(
    sid: &str,
    row: &Value,
    session: &Session,
    conn: &mut sqlx::PgConnection,
) -> R<bool> {
    if row.get("kind").and_then(Value::as_str) != Some("plan") || !celery() {
        return Ok(false);
    }
    let facts = run_facts(row)?;
    let Ok(run) = facts.run else { return Ok(true) };
    let Some(source) = session.source_id else {
        return Ok(true); // (no plan at the press)
    };
    let domain = source_domain(&mut *conn, source).await?;
    let Ok(payload) = approval_rs::port::engineer_payload(run.clone(), domain) else {
        return Ok(true); // (the press fails in plain words)
    };
    let gate = session
        .fields
        .get("intake_gate")
        .cloned()
        .unwrap_or_default();
    let messages = session.fields.get("messages").cloned().unwrap_or_default();
    let Some(gate) = gate_of(&gate) else {
        return Ok(false);
    };
    let Ok(after) = armed(
        sid,
        &session.owner_id,
        &run,
        &payload,
        None,
        &gate,
        &messages,
        source,
    ) else {
        return Ok(true);
    };
    owns_after(
        conn,
        &session.fields,
        session.source_id,
        &payload,
        &after.gate,
        &after.confirmation,
        false,
    )
    .await
}

/// `provcfg.PIPELINE_BACKEND == "celery"`.
fn celery() -> bool {
    python_api::optional_env("PIPELINE_BACKEND", "celery") == "celery"
}

/// `approval._meshing_standard`: the organisation's meshing standard as the run is dispatched with it
/// (`meshing_standard_service.for_dispatch`, `engines/meshing_standard.snapshot`), None with no organisation, no
/// standard, or one that could not be read (the run goes without it).
async fn meshing_standard(org: &str) -> Option<Value> {
    if org.is_empty() {
        return None;
    }
    let Some(Some(id)) = crate::validation::stdlib_uuid(org) else {
        return None;
    };
    let got: R<Option<Value>> = async {
        let pool = crate::db::pool().ok_or("database settings unreadable")?;
        let row = sqlx::query(
            "SELECT text, reading::text AS reading, shell_elements, shell_elements_set, updated_by, updated_at \
             FROM organization_meshing_standards WHERE organization_meshing_standards.organization_id = $1",
        )
        .bind(id)
        .fetch_optional(pool)
        .await
        .map_err(col)?;
        let Some(r) = row else { return Ok(None) };
        let text: String = r.try_get("text").map_err(col)?;
        let reading = match r.try_get::<Option<String>, _>("reading").map_err(col)? {
            None => Value::Null,
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes()).ok_or("reading: not JSON")?,
        };
        let shell: String = r.try_get("shell_elements").map_err(col)?;
        let shell_set: bool = r.try_get("shell_elements_set").map_err(col)?;
        let by: String = r.try_get("updated_by").map_err(col)?;
        let at: Option<chrono::DateTime<chrono::Utc>> = r.try_get("updated_at").map_err(col)?;
        // `snapshot(text, reading, updated_by=..., updated_at=_iso(row.updated_at) or "", ...)`
        let t = py_compat::strip(&text);
        let pick = py_compat::strip(&shell).to_lowercase();
        let tri = pick == "triangles";
        if t.is_empty() && !tri {
            return Ok(None);
        }
        let mut out = Map::new();
        out.insert("text".into(), json!(t.chars().take(24000).collect::<String>()));
        if tri {
            out.insert("shell_elements".into(), json!("triangles"));
        } else if shell_set && pick == "quads" {
            out.insert("shell_elements".into(), json!("quads"));
            out.insert("shell_elements_set".into(), json!(true));
        }
        if let Some(m) = stored_json::dict(&reading)
            && m.get("arguments").is_some_and(Value::is_string)
            && m.get("key").is_some_and(vocabulary_rs::port::truthy)
        {
            out.insert(
                "reading".into(),
                json!({"key": turn_rs::port::py_str(&m["key"])?, "arguments": m["arguments"]}),
            );
        }
        if !by.is_empty() {
            out.insert("updated_by".into(), json!(by));
        }
        if let Some(at) = at {
            use chrono::Timelike as _;
            let iso = if at.nanosecond() / 1000 == 0 {
                at.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
            } else {
                at.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
            };
            out.insert("updated_at".into(), json!(iso));
        }
        Ok(Some(Value::Object(out)))
    }
    .await;
    got.unwrap_or_else(|e| {
        eprintln!("approval: the meshing standard could not be read ({e}) - dispatched without it");
        None
    })
}

/// `str(getattr(locked.geometry_source, "original_filename", "") or "")`: the upload's name, unscoped (the relationship).
async fn source_domain(conn: &mut sqlx::PgConnection, source: uuid::Uuid) -> R<String> {
    let row = sqlx::query("SELECT original_filename FROM geometry_sources WHERE id = $1")
        .bind(source)
        .fetch_optional(&mut *conn)
        .await
        .map_err(col)?;
    Ok(match row {
        Some(r) => r
            .try_get::<Option<String>, _>("original_filename")
            .map_err(col)?
            .unwrap_or_default(),
        None => String::new(),
    })
}

/// `dict(gate or {})` for a gate that is a dict or falsy; None for any other (Python's own error or reading).
fn gate_of(gate: &Value) -> Option<Map<String, Value>> {
    match gate {
        g if !vocabulary_rs::port::truthy(g) => Some(Map::new()),
        Value::Object(m) if !m.contains_key("$object") => Some(m.clone()),
        _ => None,
    }
}

/// What the arm writes: the gate (as `set_intake_gate` keeps it), the payload's session columns and the confirmation.
struct Armed {
    gate: Value,
    confirmation: Value,
}

/// `_engineer_approval` then `arm_for_press`'s re-arm, as data: the snapshot and selection made from the payload, the
/// re-armed plan stamped with the press, and the gate `set_intake_gate` keeps (falsy entries dropped).
#[expect(clippy::too_many_arguments, reason = "the press's facts")]
fn armed(
    sid: &str,
    owner_id: &str,
    run: &Value,
    payload: &Value,
    identity: Option<Value>,
    gate: &Map<String, Value>,
    messages: &Value,
    source: uuid::Uuid,
) -> R<Armed> {
    let users = press_arm_rs::port::user_count(messages.clone())?;
    let revision = match gate.get("revision") {
        Some(r) if vocabulary_rs::port::truthy(r) => turn_rs::port::py_str(r)?,
        _ => ENGINEER_TOKEN.to_owned(),
    };
    // `create_for_engineer`: the selection's clock and id first, then the record's
    let (sel_now, sel_id) = (now(), new_hex());
    let (sel, kw) = pair(press_arm_rs::port::engineer_record_at(
        owner_id.to_owned(),
        sid.to_owned(),
        payload.clone(),
        identity,
        revision,
        users,
        ENGINEER_TOKEN.to_owned(),
        sel_now,
        sel_id,
    )?)?;
    let text = |k: &str| {
        kw.get(k)
            .and_then(Value::as_str)
            .unwrap_or_default()
            .to_owned()
    };
    let snap = approval_rs::port::create_at(
        text("owner_id"),
        text("session_id"),
        text("selection_id"),
        text("token_id"),
        kw.get("canonical").cloned().unwrap_or_default(),
        text("fingerprint"),
        kw.get("payload").cloned().unwrap_or_default(),
        text("summary"),
        text("proposal_revision"),
        kw.get("proposal_msg_count")
            .and_then(Value::as_i64)
            .unwrap_or_default(),
        kw.get("intent_canonical").cloned(),
        text("intent_fingerprint"),
        now(),
        new_hex(),
    )?;
    let mut gate = Value::Object(gate.clone());
    gate["selection"] = sel;
    if !press_arm_rs::port::plan_at_press(Some(snap.clone()), PART_REOPENED.to_owned())? {
        return Err("no plan at the press".into());
    }
    // `{**ap.rearm(approval, user_msg_count=users), "pressed_at": time.time()}`, the confirmed selection kept an hour
    let rearmed = approval_rs::port::rearm_at(snap.clone(), users, now(), new_hex())?;
    let pressed = json!(now());
    let gate = press_arm_rs::port::pressed_gate_at(
        &mut gate,
        snap.clone(),
        rearmed,
        pressed,
        json!(now()),
    )?;
    let record = match run.get("record") {
        Some(r) if vocabulary_rs::port::truthy(r) => r.clone(),
        _ => json!({}),
    };
    let Value::Object(mut confirmation) = record else {
        return Err("the run's record is no dict".into());
    };
    confirmation.insert("owner_id".into(), json!(owner_id));
    confirmation.insert("source_id".into(), json!(source.hyphenated().to_string()));
    Ok(Armed {
        gate: kept_gate(&gate),
        confirmation: Value::Object(confirmation),
    })
}

/// `SessionRepository.set_intake_gate`: `{k: v for k, v in gate.items() if v} or None`.
fn kept_gate(gate: &Value) -> Value {
    let Some(m) = stored_json::dict(gate) else {
        return Value::Null;
    };
    let kept: Map<String, Value> = m
        .iter()
        .filter(|(_, v)| vocabulary_rs::port::truthy(v))
        .map(|(k, v)| (k.clone(), v.clone()))
        .collect();
    if kept.is_empty() {
        Value::Null
    } else {
        Value::Object(kept)
    }
}

/// `engineer_chat.owns` of the session as the arm leaves it: its purpose, dimensionality, input kind, patches and
/// gate set from the payload, its run let go, and the part check's confirmation file the press keeps (which the
/// stage's shell choice reads).
async fn owns_after(
    conn: &mut sqlx::PgConnection,
    fields: &Value,
    source_id: Option<uuid::Uuid>,
    payload: &Value,
    gate: &Value,
    confirmation: &Value,
    released: bool,
) -> R<bool> {
    let mut fields = fields.clone();
    for (column, name) in [
        ("purpose", "purpose"),
        ("dimensionality", "dimensionality"),
        ("input_kind", "input_kind"),
        ("intake_patches", "patches"),
    ] {
        fields[column] = payload.get(name).cloned().unwrap_or_default();
    }
    fields["intake_gate"] = gate.clone();
    if released {
        fields["job_id"] = Value::Null;
    }
    let source = match source_id {
        None => None,
        Some(id) => source_fields(conn, id).await?,
    };
    let (choice, settled) = choice_in(confirmation);
    engineer_owner_rs::port::owns_data(fields, source, json!(choice), json!([choice, settled]))
}

/// `engineer_chat.source_fields` of the upload row (unscoped), None when there is none.
async fn source_fields(conn: &mut sqlx::PgConnection, id: uuid::Uuid) -> R<Option<Value>> {
    let row =
        sqlx::query("SELECT suffix_hint, original_filename FROM geometry_sources WHERE id = $1")
            .bind(id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(col)?;
    Ok(match row {
        Some(r) => Some(json!({
            "suffix_hint": r.try_get::<String, _>("suffix_hint").map_err(col)?,
            "original_filename": r.try_get::<String, _>("original_filename").map_err(col)?,
        })),
        None => None,
    })
}

/// `shell_check.stage_choice` over the confirmation the press keeps (card_view's `stage_choice`, on the record as
/// written rather than as read back): a settled shell or mixed choice, else solid, picked as a shell or not.
fn choice_in(record: &Value) -> (String, bool) {
    let empty = Map::new();
    let m = stored_json::dict(record).unwrap_or(&empty);
    if let Some(got @ ("shell" | "mixed")) = m.get("fea_mesh_as").and_then(Value::as_str) {
        return (got.to_owned(), true);
    }
    let picked = match m
        .get("fea_mesh_as_picked")
        .filter(|v| vocabulary_rs::port::truthy(v))
    {
        Some(v) => turn_rs::port::py_str(v).unwrap_or_default(),
        None => String::new(),
    };
    ("solid".into(), picked.starts_with("shell"))
}

// ---------------------------------------------------------------------------------------------------------- the start

/// `card_press._start_plan` on the claimed card, then `CR.started` and the answer. Err only where Python's press
/// would fail in plain words with nothing more written than here (the caller gives the claim back and says so).
pub(super) async fn start(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &auth::Principal,
    session: &Session,
    row: &Value,
) -> R<Outcome> {
    if !celery() {
        return Ok(Outcome::Handover);
    }
    let facts = run_facts(row)?;
    let run = match facts.run {
        Ok(run) => run,
        Err(why) => return Ok(Outcome::Refused(why)),
    };
    let armed = match arm(sid, sid_text, p, session, &run).await {
        Ok(Arm::Armed(a)) => a,
        Ok(Arm::Refused(why)) => return Ok(Outcome::Refused(json!(why))),
        Ok(Arm::Handover) => return Ok(Outcome::Handover),
        Err(e) => {
            eprintln!("card press: the plan was not armed - session={sid_text}: {e}");
            return Ok(Outcome::Refused(failed()?));
        }
    };
    // `CR.REPAIR_GOAL[CR.repair_of(row)["choice"]]`: the card's repair choice is the run's
    let choice = card_rules_rs::port::repair_of(Some(row.clone()))?;
    let chosen = choice
        .get("choice")
        .and_then(Value::as_str)
        .and_then(repair_goal_of_choice)
        .ok_or("the card's repair choice has no goal")?;
    let got = confirm(sid, sid_text, p, &armed, chosen).await?;
    let (message, job_id) = match got {
        Confirmed::Started { message, job_id } => (message, job_id),
        Confirmed::Refused(why) => return Ok(Outcome::Refused(json!(why))),
    };
    // `plan_started(row, got.message, got.job_id, str(session.job_id or ""))`: the run the session held before the press
    let of = session
        .job_id
        .map(|j| j.hyphenated().to_string())
        .unwrap_or_default();
    let what =
        card_view_rs::port::plan_started(row.clone(), json!(message), json!(job_id), json!(of))?;
    let what = plain(what);
    // `CR.started`: the card approved with what it started (kept and pushed), else the claimed card as it was
    // (`CR.front` never raises: a card it cannot read is none)
    let front = super::super::front(sid_text).await.unwrap_or_default();
    let (got_row, kept) = pair(card_rules_rs::port::started_row(
        (!front.is_null()).then_some(front),
        json!(asked.id),
        Some(what.clone()),
        json!(now()),
    )?)
    .map(|(r, k)| (plain(r), vocabulary_rs::port::truthy(&k)))?;
    if kept {
        keep(sid_text, &got_row).await;
        push_changed(sid_text).await;
    }
    let row = if vocabulary_rs::port::truthy(&got_row) {
        got_row
    } else {
        row.clone()
    };
    // (`PressOut.job_id` is a UUID: a run id stored in another spelling is the model's to convert or refuse)
    if !super::plain_uuid(&job_id) {
        return Ok(Outcome::Failed(format!(
            "a run id PressOut converts: {job_id:?}"
        )));
    }
    Ok(match what_answered(row, what) {
        Ok(answer) => Outcome::Started(answer),
        Err(e) => Outcome::Failed(e),
    })
}

/// `PressOut` of `_answer(row, what)`.
fn what_answered(row: Value, what: Value) -> R<Value> {
    let got = plain(card_view_rs::port::answer_of(row, what)?);
    let card = match got.get("card") {
        None | Some(Value::Null) => Value::Null,
        Some(card) => super::super::shaped(card, super::super::LIVE_CARD, "LiveCard")?,
    };
    Ok(json!({
        "card": card,
        "reply": got.get("reply").cloned().unwrap_or(json!("")),
        "job_id": got.get("job_id").cloned().unwrap_or_default(),
        "study_id": got.get("study_id").cloned().unwrap_or_default(),
        "change_of": got.get("change_of").cloned().unwrap_or_default(),
    }))
}

/// What the arm came to.
enum Arm {
    Armed(Held),
    Refused(&'static str),
    Handover,
}

/// The session as the press holds it after the arm (`get_for_owner` again), with what confirm reads of it.
struct Held {
    source_id: Option<uuid::Uuid>,
    interpretation_id: Option<uuid::Uuid>,
    notes: Value,
    intake_events: Value,
}

/// `message.arm_for_press` on Opus's part: under the session's row lock the ended run is let go and the plan is made
/// afresh from the card's run (`_engineer_approval`), re-armed by the press itself.
async fn arm(
    sid: uuid::Uuid,
    sid_text: &str,
    p: &auth::Principal,
    session: &Session,
    run: &Value,
) -> R<Arm> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(col)?;
    let locked = sqlx::query(
        "SELECT owner_id, job_id, messages::text AS messages, intake_gate::text AS intake_gate, \
         geometry_source_id, purpose, dimensionality, input_kind, intake_patches::text AS intake_patches \
         FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(locked) = locked else {
        return Ok(Arm::Refused(NOT_FOUND));
    };
    if locked.try_get::<String, _>("owner_id").map_err(col)? != p.owner_id {
        return Ok(Arm::Refused(NOT_FOUND));
    }
    let job: Option<uuid::Uuid> = locked.try_get("job_id").map_err(col)?;
    let source: Option<uuid::Uuid> = locked.try_get("geometry_source_id").map_err(col)?;
    let doc = |name: &str| -> R<Option<Value>> {
        Ok(
            match locked.try_get::<Option<String>, _>(name).map_err(col)? {
                None => Some(Value::Null),
                Some(raw) => stored_json::loads_for_ports(raw.as_bytes()),
            },
        )
    };
    let (Some(messages), Some(gate_raw), Some(patches)) = (
        doc("messages")?,
        doc("intake_gate")?,
        doc("intake_patches")?,
    ) else {
        return Ok(Arm::Handover);
    };
    let text = |name: &str| -> R<Value> {
        Ok(json!(
            locked.try_get::<Option<String>, _>(name).map_err(col)?
        ))
    };
    // (the locked row as foreseen: every column the ownership check reads, else the press is Python's)
    let f = &session.fields;
    let same = session.job_id == job
        && session.source_id == source
        && f.get("messages") == Some(&messages)
        && f.get("intake_gate") == Some(&gate_raw)
        && f.get("intake_patches") == Some(&patches)
        && f.get("purpose") == Some(&text("purpose")?)
        && f.get("dimensionality") == Some(&text("dimensionality")?)
        && f.get("input_kind") == Some(&text("input_kind")?);
    if !same {
        return Ok(Arm::Handover);
    }
    // `EC.owns(locked)`: read again under the lock (the upload's name and the stage's choice as they are now)
    // (and the plan record's analysis as it is now; anything that cannot be read hands the press back)
    if super::super::analysis_of(sid_text).await
        != f.get("analysis")
            .and_then(Value::as_str)
            .unwrap_or_default()
    {
        return Ok(Arm::Handover);
    }
    let upload = match source {
        None => Ok(None),
        Some(id) => source_fields(&mut tx, id).await,
    };
    let choice = super::super::stage_choice(sid_text).await;
    let owns = match (upload, choice) {
        (Ok(upload), Ok((choice, settled))) => engineer_owner_rs::port::owns_data(
            f.clone(),
            upload,
            json!(choice),
            json!([choice, settled]),
        ),
        _ => return Ok(Arm::Handover),
    };
    if owns != Ok(true) {
        return Ok(Arm::Handover); // (the older routes' arm: the asks since the run sorted into notes)
    }
    let Some(gate) = gate_of(&gate_raw) else {
        return Ok(Arm::Handover);
    };
    let Ok(last) = last_run(
        job.map(|j| j.hyphenated().to_string()),
        &messages,
        &gate_raw,
    ) else {
        return Ok(Arm::Handover);
    };
    if let Some(last) = &last {
        match live(&mut tx, last).await? {
            None => return Ok(Arm::Handover),
            Some(true) => return Ok(Arm::Refused(card_view_rs::port::RUN_GOING)),
            Some(false) => {}
        }
    }
    // `_engineer_approval`: the session's upload, scoped to the owner
    let Some(source) = source else {
        return Ok(Arm::Refused(NO_PLAN_AT_PRESS));
    };
    // (`GeometrySourceError` when it is not the owner's or reads wrong: the press fails in plain words)
    let source_payload = source_ref(&mut tx, source, &p.owner_id).await??;
    let domain = source_domain(&mut tx, source).await?;
    let payload = approval_rs::port::engineer_payload(run.clone(), domain)?;
    let identity = identity_of(&source_payload);
    let armed = armed(
        sid_text,
        &p.owner_id,
        run,
        &payload,
        Some(identity),
        &gate,
        &messages,
        source,
    )?;
    let released = last.is_some() && job.is_some();
    if !owns_after(
        &mut tx,
        f,
        Some(source),
        &payload,
        &armed.gate,
        &armed.confirmation,
        released,
    )
    .await?
    {
        return Ok(Arm::Handover); // (the notes are read first: `_read_notes_first`)
    }
    // `geometry_check.keep_confirmation`: what the run's staging reads of the part (raises: nothing is started)
    let body = stored_json::dumps(&plain(armed.confirmation.clone()));
    crate::storage::put_bytes(
        &format!("sessions/{sid_text}/geometry_check/confirmed.json"),
        body.into_bytes(),
        "application/octet-stream",
    )
    .await?;
    let text = |name: &str| payload.get(name).cloned().unwrap_or_default();
    sqlx::query(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, intake_patches = $5::jsonb, \
         intake_gate = $6::jsonb, job_id = CASE WHEN $7 THEN NULL ELSE job_id END, updated_at = now() \
         WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .bind(text("purpose").as_str().map(str::to_owned))
    .bind(text("dimensionality").as_str().map(str::to_owned))
    .bind(text("input_kind").as_str().map(str::to_owned))
    .bind(stored_json::dumps(&plain(text("patches"))))
    .bind(jsonb(&armed.gate))
    .bind(released)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    // `get_for_owner` again: a session the caller no longer sees is no plan (`Refused(why or NO_CARD)`)
    Ok(match held(sid, p).await? {
        Some(h) => Arm::Armed(h),
        None => Arm::Refused(card_view_rs::port::NO_CARD),
    })
}

/// A JSON column's value as written (None for SQL NULL).
fn jsonb(v: &Value) -> Option<String> {
    (!v.is_null()).then(|| stored_json::dumps(&plain(v.clone())))
}

/// `GeometrySourceRef.identity()` of a source payload.
fn identity_of(source: &Value) -> Value {
    json!({
        "source_id": source["source_id"], "sha256": source["sha256"],
        "size_bytes": source["size_bytes"], "suffix_hint": source["suffix_hint"],
    })
}

/// `get_for_owner(db, session_id, owner_id, organization_id=...)` after the arm: None when the caller no longer sees it.
async fn held(sid: uuid::Uuid, p: &auth::Principal) -> R<Option<Held>> {
    if !super::super::owned(p, sid).await? {
        return Ok(None);
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let Some(r) = sqlx::query(
        "SELECT geometry_source_id, geometry_interpretation_id, user_notes::text AS user_notes, \
         llm_metadata::text AS llm_metadata FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(col)?
    else {
        return Ok(None);
    };
    let doc = |name: &str| -> R<Value> {
        match r.try_get::<Option<String>, _>(name).map_err(col)? {
            None => Ok(Value::Null),
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
                .ok_or_else(|| format!("{name}: not JSON")),
        }
    };
    Ok(Some(Held {
        source_id: r.try_get("geometry_source_id").map_err(col)?,
        interpretation_id: r.try_get("geometry_interpretation_id").map_err(col)?,
        notes: doc("user_notes")?,
        intake_events: doc("llm_metadata")?,
    }))
}

/// `geometry_materializer.source_ref_for_session`'s row, scoped to the owner, as `GeometrySourceRef.from_row(row)
/// .to_payload()` gives it (with `$purged`: whether retention removed its bytes): Ok(Err(why)) for
/// `GeometrySourceError` (not the owner's, or a row the ref refuses).
async fn source_ref(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    id: uuid::Uuid,
    owner_id: &str,
) -> R<Result<Value, String>> {
    let row = sqlx::query(
        "SELECT id, owner_id, object_key, sha256, size_bytes, original_filename, suffix_hint, purged_at IS NOT NULL \
         AS purged FROM geometry_sources WHERE geometry_sources.id = $1 AND geometry_sources.owner_id = $2",
    )
    .bind(id)
    .bind(owner_id)
    .fetch_optional(&mut **tx)
    .await
    .map_err(col)?;
    let Some(r) = row else {
        return Ok(Err(
            "the uploaded geometry is not available for this owner".into()
        ));
    };
    let id: uuid::Uuid = r.try_get("id").map_err(col)?;
    let text = |name: &str| -> R<String> {
        Ok(r.try_get::<Option<String>, _>(name)
            .map_err(col)?
            .unwrap_or_default())
    };
    let (owner, object_key, sha) = (text("owner_id")?, text("object_key")?, text("sha256")?);
    let size: i64 = r.try_get("size_bytes").map_err(col)?;
    // `__post_init__`: `re.match(r"^[0-9a-f]{64}$")` (a newline may end it), a positive size, the ids given
    let hex = sha.strip_suffix('\n').unwrap_or(&sha);
    if !(hex.len() == 64
        && hex
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b)))
    {
        return Ok(Err(
            "source sha256 must be 64 lowercase hex characters".into()
        ));
    }
    if size <= 0 {
        return Ok(Err("source size_bytes must be positive".into()));
    }
    for (field, v) in [("owner_id", &owner), ("object_key", &object_key)] {
        if py_compat::strip(v).is_empty() {
            return Ok(Err(format!("source {field} is required")));
        }
    }
    Ok(Ok(json!({
        "source_id": id.hyphenated().to_string(), "owner_id": owner, "object_key": object_key, "sha256": sha,
        "size_bytes": size, "original_filename": text("original_filename")?, "suffix_hint": text("suffix_hint")?,
        "$purged": r.try_get::<bool, _>("purged").map_err(col)?,
    })))
}

/// `interpretation_ref_for_session`'s row, scoped to the owner, as `GeometryInterpretationRef.from_domain(...)
/// .to_payload()` gives it: Ok(Err(why)) where Python raises (not the owner's, a unit, basis or scale it refuses).
async fn interpretation_ref(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    id: uuid::Uuid,
    owner_id: &str,
) -> R<Result<Value, String>> {
    let row = sqlx::query(
        "SELECT id, geometry_source_id, unit, scale_to_metres, basis, evidence FROM geometry_interpretations \
         WHERE geometry_interpretations.id = $1 AND geometry_interpretations.owner_id = $2",
    )
    .bind(id)
    .bind(owner_id)
    .fetch_optional(&mut **tx)
    .await
    .map_err(col)?;
    let Some(r) = row else {
        return Ok(Err(
            "the geometry's confirmed unit is not available for this owner".into(),
        ));
    };
    let unit: String = r.try_get("unit").map_err(col)?;
    let basis: String = r.try_get("basis").map_err(col)?;
    let scale: f64 = r.try_get("scale_to_metres").map_err(col)?;
    // (`LengthUnit(row.unit)`, `ResolutionBasis(row.basis)`, then the factor the unit defines)
    let Ok(expected) = geometry_units_rs::port::scale_to_metres(json!(unit)) else {
        return Ok(Err(format!("{unit:?} is not a valid LengthUnit")));
    };
    if !matches!(basis.as_str(), "file_declared" | "user_confirmed") {
        return Ok(Err(format!("{basis:?} is not a valid ResolutionBasis")));
    }
    if scale != expected {
        return Ok(Err(format!("scale {scale} does not match {unit}")));
    }
    let id: uuid::Uuid = r.try_get("id").map_err(col)?;
    let source: uuid::Uuid = r.try_get("geometry_source_id").map_err(col)?;
    let evidence: Option<String> = r.try_get("evidence").map_err(col)?;
    Ok(Ok(json!({
        "interpretation_id": id.hyphenated().to_string(), "geometry_source_id": source.hyphenated().to_string(),
        "unit": unit, "scale_to_metres": scale, "basis": basis, "evidence": evidence.unwrap_or_default(),
    })))
}

/// What the approval authority's start came to.
enum Confirmed {
    /// `ConfirmOutcome.ok` with a run: its line and its id.
    Started { message: String, job_id: String },
    /// Nothing runs: the reason the press refuses with.
    Refused(String),
}

/// A refusal before any job exists (`_refuse_in_the_conversation`, or verify's own): the gate as given and the line
/// written as the assistant's turn, committed.
async fn refuse_in_the_conversation(
    mut tx: sqlx::Transaction<'_, sqlx::Postgres>,
    sid: uuid::Uuid,
    exists: bool,
    gate: Value,
    line: &str,
) -> R<Confirmed> {
    if exists {
        let messages: Option<String> = sqlx::query_scalar(
            "SELECT messages::text FROM chat_sessions WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .fetch_one(&mut *tx)
        .await
        .map_err(col)?;
        let messages = appended(messages, line)?;
        sqlx::query(
            "UPDATE chat_sessions SET intake_gate = $2::jsonb, messages = $3::jsonb, updated_at = now() \
             WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .bind(jsonb(&kept_gate(&gate)))
        .bind(messages)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    }
    tx.commit().await.map_err(col)?;
    Ok(Confirmed::Refused(line.to_owned()))
}

/// `SessionRepository.append_message(.., "assistant", line)`: the conversation with the line (no tool's name) after it.
fn appended(messages: Option<String>, line: &str) -> R<String> {
    let mut all = match messages.and_then(|raw| stored_json::loads_for_ports(raw.as_bytes())) {
        Some(Value::Array(m)) => m,
        Some(Value::Null) | None => Vec::new(),
        Some(_) => return Err("messages: not a list as stored".into()),
    };
    let said = engine_text_rs::port::without_tool_names(line.to_owned())?;
    all.push(json!({"role": "assistant", "content": said}));
    Ok(stored_json::dumps(&plain(Value::Array(all))))
}

/// `approval.confirm_pending_approval` with the card's repair choice, on the session the arm left (`held`).
async fn confirm(
    sid: uuid::Uuid,
    sid_text: &str,
    p: &auth::Principal,
    held: &Held,
    chosen: &str,
) -> R<Confirmed> {
    if held.source_id.is_none() {
        return Ok(Confirmed::Refused(NO_GEOMETRY.into()));
    }
    // (`approved_card(session)` is None on Opus's part: no rule card is kept for its run)
    let opened = match open_transaction(sid, sid_text, p, held).await {
        Ok(got) => got,
        Err(e) => {
            eprintln!("approval: failed to create job: {e}");
            return Ok(Confirmed::Refused(CREATE_FAILED.into()));
        }
    };
    let Opened {
        job_id,
        snapshot,
        source,
        interpretation,
    } = match opened {
        Open::Opened(o) => o,
        Open::Done(got) => return Ok(got),
    };
    let job_text = job_id.hyphenated().to_string();
    let launched: R<Result<Value, String>> = async {
        let standard = meshing_standard(&p.organization_id).await;
        let repair_goal = repair_goal(sid_text, p, &snapshot, chosen).await?;
        let notes = dispatch_notes_rs::port::dispatch_notes(snapshot.clone(), held.notes.clone())?;
        let fields = dispatch_build_rs::port::dispatch_payload_data(
            json!(job_text),
            p.owner_id.clone(),
            json!(sid_text),
            Value::Array(notes),
            held.intake_events.clone(),
            snapshot.clone(),
            source.clone(),
            interpretation.clone(),
            standard,
            Some(repair_goal.clone()),
        )?;
        let payload = dispatch_build_rs::port::build_with(
            fields,
            keys(run_contract::ACCEPTED),
            keys(run_contract::REQUIRED),
        )?;
        if let Some(refusal) = approval_rs::port::payload_mismatch_data(
            payload.clone(),
            snapshot.clone(),
            Some(identity_of(&source)),
        )? {
            // (an internal defect: refused as it stands, the job left linked and not launched)
            let message = refusal
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or_default();
            return Ok(Err(message.to_owned()));
        }
        dispatch(job_id, &job_text, &payload).await?;
        Ok(Ok(repair_goal))
    }
    .await;
    match launched {
        Ok(Ok(repair_goal)) => {
            // (after the launch, outside its failure handling: accepted for asynchronous launch)
            let filename = source["original_filename"].as_str().unwrap_or_default();
            let message = approval_rs::port::accepted_line(
                filename.to_owned(),
                json!(job_text),
                Some(repair_goal),
            )?;
            Ok(Confirmed::Started {
                message,
                job_id: job_text,
            })
        }
        Ok(Err(inconsistent)) => Ok(Confirmed::Refused(inconsistent)),
        Err(e) => {
            // the job exists but nothing is running: recorded, and the plan offered again
            eprintln!("approval: failed to enqueue task: {e}");
            if let Err(rec) = mark_launch_failed(job_id, &python_error(&e)).await {
                eprintln!("approval: could not record launch failure: {rec}");
            }
            eprintln!("card press: the run did not start - session={sid_text} job={job_text}");
            Ok(Confirmed::Refused(offer_again(sid, p).await?))
        }
    }
}

/// The generated key list as the ports take it.
fn keys(names: &[&str]) -> Value {
    Value::Array(names.iter().map(|n| json!(n)).collect())
}

/// `f"{type(exc).__name__}: {exc}"` of a port's error (its class without the module), cut at 2000 characters.
fn python_error(e: &str) -> String {
    let (class, rest) = e.split_once(": ").unwrap_or(("Exception", e));
    let class = class.rsplit('.').next().unwrap_or(class);
    format!("{class}: {rest}").chars().take(2000).collect()
}

/// What `_open_transaction` came to.
enum Open {
    Opened(Opened),
    /// An answer before any job (a refusal, or a run already linked or dispatched).
    Done(Confirmed),
}

struct Opened {
    job_id: uuid::Uuid,
    snapshot: Value,
    source: Value,
    interpretation: Value,
}

/// `approval._open_transaction`: under the session's row lock the compare-and-set, what the tenant can pay for and run,
/// the session's geometry, then the job created and linked with the approval dispatched, in one transaction. Err where
/// Python raises (`dispatch_failed`: "Failed to create simulation job").
async fn open_transaction(
    sid: uuid::Uuid,
    sid_text: &str,
    p: &auth::Principal,
    held: &Held,
) -> R<Open> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(col)?;
    let locked = sqlx::query(
        "SELECT job_id, intake_gate::text AS intake_gate, messages::text AS messages FROM chat_sessions \
         WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let exists = locked.is_some();
    let (job, gate_raw, messages) = match &locked {
        None => (None, Value::Null, None),
        Some(r) => {
            let raw: Option<String> = r.try_get("intake_gate").map_err(col)?;
            let gate = match raw {
                None => Value::Null,
                Some(raw) => {
                    stored_json::loads_for_ports(raw.as_bytes()).ok_or("intake_gate: not JSON")?
                }
            };
            (
                r.try_get::<Option<uuid::Uuid>, _>("job_id").map_err(col)?,
                gate,
                r.try_get::<Option<String>, _>("messages").map_err(col)?,
            )
        }
    };
    if let Some(job) = job {
        // (a race between the press's arm and this start: the card's own line, the run's id beside it)
        tx.commit().await.map_err(col)?;
        return Ok(Open::Done(Confirmed::Started {
            message: card_view_rs::port::RUN_GOING.into(),
            job_id: job.hyphenated().to_string(),
        }));
    }
    let gate = gate_of(&gate_raw).ok_or("the intake gate is no dict")?;
    let snapshot_in = gate.get("approval").cloned();
    let selection = gate.get("selection").cloned();
    let status = match &snapshot_in {
        Some(s) if vocabulary_rs::port::truthy(s) => stored_json::dict(s)
            .ok_or("the approval is no dict")?
            .get("status")
            .cloned(),
        _ => None,
    };
    if status == Some(json!(DISPATCHED)) {
        tx.commit().await.map_err(col)?;
        let job_id = snapshot_in
            .as_ref()
            .and_then(|s| s.get("job_id"))
            .cloned()
            .unwrap_or_default();
        return Ok(Open::Done(if vocabulary_rs::port::truthy(&job_id) {
            Confirmed::Started {
                message: ALREADY_DISPATCHED.into(),
                job_id: turn_rs::port::py_str(&job_id)?,
            }
        } else {
            Confirmed::Refused(ALREADY_DISPATCHED.into())
        }));
    }
    let checked = approval_rs::port::verify_at(
        snapshot_in.clone(),
        p.owner_id.clone(),
        sid_text.to_owned(),
        selection,
        now(),
    )?;
    let (ok, why) = pair(checked)?;
    let mut gate = Value::Object(gate);
    if !vocabulary_rs::port::truthy(&ok) {
        let why = turn_rs::port::py_str(&why)?;
        gate["approval"] =
            approval_rs::port::invalidate_at(snapshot_in, why.clone(), now())?.unwrap_or_default();
        let refusal = format!("Nothing started: {why}. Press Proceed on the card to try again.");
        eprintln!("approval: refused - {why} - session={sid_text}");
        return Ok(Open::Done(
            refuse_in_the_conversation(tx, sid, exists, gate, &refusal).await?,
        ));
    }
    let snapshot = snapshot_in.unwrap_or_default();
    let deferred = |gate: &Value| -> R<Value> {
        let mut gate = gate.clone();
        gate["approval"] = approval_rs::port::defer(Some(snapshot.clone()))?.unwrap_or_default();
        Ok(gate)
    };
    // what the tenant can pay for, then how many it may run (an OutOfCredits or a quota: in the conversation)
    let plan = match admit(&mut tx, p).await? {
        Ok(plan) => plan,
        Err(reason) => {
            let gate = deferred(&gate)?;
            return Ok(Open::Done(
                refuse_in_the_conversation(tx, sid, exists, gate, &reason).await?,
            ));
        }
    };
    if let Some(reason) = quota_refusal(&mut tx, &p.owner_id, &plan).await? {
        let gate = deferred(&gate)?;
        return Ok(Open::Done(
            refuse_in_the_conversation(tx, sid, exists, gate, &reason).await?,
        ));
    }
    let Some(source_id) = held.source_id else {
        let gate = deferred(&gate)?;
        return Ok(Open::Done(
            refuse_in_the_conversation(tx, sid, exists, gate, NO_GEOMETRY).await?,
        ));
    };
    let mut source = source_ref(&mut tx, source_id, &p.owner_id).await??;
    let Some(interpretation_id) = held.interpretation_id else {
        let gate = deferred(&gate)?;
        return Ok(Open::Done(
            refuse_in_the_conversation(tx, sid, exists, gate, NO_UNIT).await?,
        ));
    };
    let interpretation = interpretation_ref(&mut tx, interpretation_id, &p.owner_id).await??;
    let purged = source
        .as_object_mut()
        .and_then(|m| m.remove("$purged"))
        .unwrap_or_default();
    if purged == json!(true) {
        let gate = deferred(&gate)?;
        return Ok(Open::Done(
            refuse_in_the_conversation(tx, sid, exists, gate, EXPIRED).await?,
        ));
    }
    // the job, stamped with the owner and the organisation, its geometry, linked in the same transaction
    let job_id = uuid::Uuid::new_v4();
    let org = match crate::validation::stdlib_uuid(&p.organization_id) {
        Some(Some(id)) if !p.organization_id.is_empty() => Some(id),
        _ => None,
    };
    sqlx::query(
        "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, current_attempt, workspace_purged, \
         geometry_source_id, geometry_interpretation_id) VALUES ($1, $2, $3, 'pending', 0, false, $4, $5)",
    )
    .bind(job_id)
    .bind(&p.owner_id)
    .bind(org)
    .bind(source_id)
    .bind(interpretation_id)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    let job_text = job_id.hyphenated().to_string();
    let gate = press_arm_rs::port::dispatched_gate_at(
        &mut gate,
        snapshot.clone(),
        job_text.clone(),
        json!(now()),
        None,
        DISPATCHED.to_owned(),
        APPROVED_CARD.to_owned(),
    )?;
    if exists {
        // `link_job` (the last message marked with the run), the gate, `set_request_txt("")`
        let mut all = match messages.and_then(|raw| stored_json::loads_for_ports(raw.as_bytes())) {
            Some(Value::Array(m)) => Some(m),
            Some(Value::Null) | None => None,
            Some(_) => return Err("messages: not a list as stored".into()),
        };
        if let Some(Value::Object(last)) = all.as_mut().and_then(|m| m.last_mut()) {
            last.insert("job_id".into(), json!(job_text));
        }
        let written = all.map(|m| stored_json::dumps(&plain(Value::Array(m))));
        sqlx::query(
            "UPDATE chat_sessions SET job_id = $2, messages = CASE WHEN $3::text IS NULL THEN messages \
             ELSE $3::jsonb END, intake_gate = $4::jsonb, request_txt = '', intake_submitted = false, \
             updated_at = now() WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .bind(job_id)
        .bind(written)
        .bind(jsonb(&kept_gate(&gate)))
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    }
    tx.commit().await.map_err(col)?;
    Ok(Open::Opened(Opened {
        job_id,
        snapshot,
        source,
        interpretation,
    }))
}

/// `spend_gate.admit`: Ok(the plan whose limits apply), or Ok(Err(the OutOfCredits words)).
async fn admit(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    p: &auth::Principal,
) -> R<Result<String, String>> {
    // `_organization`: no id, or one `uuid.UUID(str(..))` refuses, is no organisation
    let org = match crate::validation::stdlib_uuid(&p.organization_id) {
        Some(Some(id)) if !p.organization_id.is_empty() => Some(id),
        Some(_) => None,
        None => return Err("an organisation id only uuid.UUID reads".into()),
    };
    let row = match org {
        None => None,
        Some(id) => sqlx::query(
            "SELECT id, plan, subscription_status FROM organizations WHERE organizations.id = $1",
        )
        .bind(id)
        .fetch_optional(&mut **tx)
        .await
        .map_err(col)?,
    };
    let Some(row) = row else {
        // a signed-up person waiting on email verification has no organisation yet
        let user = sqlx::query("SELECT 1 FROM users WHERE users.email = lower($1)")
            .bind(py_compat::strip(&p.owner_id))
            .fetch_optional(&mut **tx)
            .await
            .map_err(col)?;
        return Ok(match user {
            Some(_) => Err(
                "Verify your email address to start runs. Your free credits are added as soon as \
                            it is verified."
                    .into(),
            ),
            None => Ok(String::new()),
        });
    };
    let text = |name: &str| -> R<String> {
        Ok(row
            .try_get::<Option<String>, _>(name)
            .map_err(col)?
            .unwrap_or_default())
    };
    // `paying_plan`
    let plan = py_compat::strip(&text("plan")?).to_lowercase();
    let status = py_compat::strip(&text("subscription_status")?).to_lowercase();
    if !plan.is_empty() && matches!(status.as_str(), "active" | "trialing" | "past_due" | "") {
        return Ok(Ok(plan));
    }
    if python_api::optional_env("CREDIT_GATE_ENABLED", "true").to_lowercase() != "true" {
        return Ok(Ok(String::new()));
    }
    let id: uuid::Uuid = row.try_get("id").map_err(col)?;
    sqlx::query("SELECT pg_advisory_xact_lock(hashtext($1))")
        .bind(format!("credit-admission:{id}"))
        .execute(&mut **tx)
        .await
        .map_err(col)?;
    let base: i64 = python_api::optional_env("JOB_BASE_CREDITS", "10")
        .trim()
        .parse()
        .map_err(|e| format!("JOB_BASE_CREDITS: {e}"))?;
    let per_job = base.max(1);
    let (running,): (i64,) = sqlx::query_as(
        "SELECT count(*) FROM simulation_jobs WHERE simulation_jobs.organization_id = $1 AND \
         simulation_jobs.status IN ('pending', 'queued', 'running')",
    )
    .bind(id)
    .fetch_one(&mut **tx)
    .await
    .map_err(col)?;
    let (balance,): (i64,) = sqlx::query_as(
        "SELECT coalesce(sum(credit_ledger.amount), 0)::bigint FROM credit_ledger \
         WHERE credit_ledger.organization_id = $1",
    )
    .bind(id)
    .fetch_one(&mut **tx)
    .await
    .map_err(col)?;
    if balance - running * per_job >= per_job {
        return Ok(Ok(String::new()));
    }
    eprintln!("refused a job for organisation {id}: balance {balance} does not cover a run");
    Ok(Err(if running > 0 {
        "Your remaining credits are held by the run already in progress. Wait for it to finish, or choose a \
         plan under Billing to keep running meshes."
            .into()
    } else {
        "You are out of credits, so this run was not started. Choose a plan under Billing to keep running meshes."
            .into()
    }))
}

/// `JobService.check_quotas(db, owner_id, plan=plan)`: the words of the limit reached, None when there is room.
async fn quota_refusal(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    owner_id: &str,
    plan: &str,
) -> R<Option<String>> {
    sqlx::query("SELECT pg_advisory_xact_lock(hashtext($1))")
        .bind(owner_id)
        .execute(&mut **tx)
        .await
        .map_err(col)?;
    let [per_owner, concurrent, _, _] = super::super::super::billing_service::limits_for(plan)?;
    let active = "simulation_jobs.status IN ('pending', 'queued', 'running')";
    let (mine,): (i64,) = sqlx::query_as(&format!(
        "SELECT count(*) FROM simulation_jobs WHERE simulation_jobs.owner_id = $1 AND {active}"
    ))
    .bind(owner_id)
    .fetch_one(&mut **tx)
    .await
    .map_err(col)?;
    if mine >= per_owner {
        return Ok(Some(format!(
            "You already have {mine} active job(s). Wait for one to complete before submitting a new one \
             (limit: {per_owner} per user)."
        )));
    }
    let (all,): (i64,) = sqlx::query_as(&format!(
        "SELECT count(*) FROM simulation_jobs WHERE {active}"
    ))
    .fetch_one(&mut **tx)
    .await
    .map_err(col)?;
    if all >= concurrent {
        return Ok(Some(format!(
            "The system is at capacity ({all} active jobs). Please try again in a few minutes."
        )));
    }
    Ok(None)
}

/// `approval._repair_goal`: the confirmed repair choice (the confirmation the press kept), the organisation's bypass
/// permission read now when it asks for one, and the card's choice over both. An unreadable confirmation or setting
/// is the default without a bypass.
async fn repair_goal(sid: &str, p: &auth::Principal, snapshot: &Value, chosen: &str) -> R<Value> {
    let confirmed = async {
        let raw =
            crate::storage::get_bytes(&format!("sessions/{sid}/geometry_check/confirmed.json"))
                .await?;
        let record = stored_json::loads_for_ports(&raw).ok_or("confirmed.json: not JSON")?;
        confirmation_records_rs::port::repair_goal_of(record)
    }
    .await
    .unwrap_or_else(|_| json!({}));
    let asks = confirmed
        .get("auto_accept_repairs")
        .is_some_and(vocabulary_rs::port::truthy);
    let allowed = asks && !p.organization_id.is_empty() && bypass_allowed(&p.organization_id).await;
    let approved = approval_rs::port::builder_payload(snapshot.clone())?;
    approval_rs::port::repair_goal_for(approved, confirmed, allowed, Some(chosen.to_owned()))
}

/// `repair_settings.bypass_allowed`: fails closed.
async fn bypass_allowed(org: &str) -> bool {
    let Some(Some(id)) = crate::validation::stdlib_uuid(org) else {
        return false;
    };
    let Some(pool) = crate::db::pool() else {
        return false;
    };
    sqlx::query_scalar::<_, Option<bool>>(
        "SELECT organizations.repair_auto_accept_allowed FROM organizations WHERE organizations.id = $1",
    )
    .bind(id)
    .fetch_optional(pool)
    .await
    .ok()
    .flatten()
    .flatten()
    .unwrap_or(false)
}

/// `pipeline_run.dispatch`: the payload validated, kept on the job (committed), the run launched on Celery, then the
/// submission recorded (best effort: the launch already happened).
async fn dispatch(job_id: uuid::Uuid, job_text: &str, payload: &Value) -> R<()> {
    let accepted = keys(run_contract::ACCEPTED);
    let required = keys(run_contract::REQUIRED);
    dispatch_build_rs::port::validate_with(
        payload.clone(),
        format!("dispatch job {job_text}"),
        accepted.clone(),
        required.clone(),
    )?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    sqlx::query(
        "UPDATE simulation_jobs SET dispatch_payload = $2::jsonb, updated_at = now() WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .bind(stored_json::dumps(&plain(payload.clone())))
    .execute(pool)
    .await
    .map_err(col)?;
    let kwargs = dispatch_build_rs::port::to_run_kwargs_with(
        payload.clone(),
        format!("celery launch job {job_text}"),
        accepted,
        required,
    )?;
    launch(job_text, &plain(kwargs)).await?;
    let marked = sqlx::query(
        "UPDATE simulation_jobs SET pipeline_dispatch_state = 'submitted', pipeline_backend = $2, \
         pipeline_submitted_at = now(), updated_at = now() WHERE simulation_jobs.id = $1 AND \
         simulation_jobs.pipeline_submitted_at IS NULL",
    )
    .bind(job_id)
    .bind("celery")
    .execute(pool)
    .await;
    if let Err(e) = marked {
        eprintln!("dispatch: job {job_text} launched but its submission record failed: {e}");
    }
    Ok(())
}

/// `JobRepository.mark_launch_failed`: failed (from a state that may fail) with the launch error, else only the error.
async fn mark_launch_failed(job_id: uuid::Uuid, error: &str) -> R<()> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let error: String = error.chars().take(2000).collect();
    let mut tx = pool.begin().await.map_err(col)?;
    let done = sqlx::query(
        "UPDATE simulation_jobs SET pipeline_dispatch_state = 'launch_failed', pipeline_launch_error = $2, \
         status = 'failed', ended_at = now(), updated_at = now() WHERE simulation_jobs.id = $1 AND \
         simulation_jobs.status IN ('pending', 'queued', 'running', 'pending_review')",
    )
    .bind(job_id)
    .bind(&error)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    if done.rows_affected() == 0 {
        sqlx::query(
            "UPDATE simulation_jobs SET pipeline_dispatch_state = 'launch_failed', pipeline_launch_error = $2, \
             updated_at = now() WHERE simulation_jobs.id = $1",
        )
        .bind(job_id)
        .bind(&error)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    }
    tx.commit().await.map_err(col)
}

/// `message.offer_again_after_failed_start`: the plan re-armed, the run let go and the line kept in the conversation,
/// under the session's lock. The line.
async fn offer_again(sid: uuid::Uuid, p: &auth::Principal) -> R<String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(col)?;
    let locked = sqlx::query(
        "SELECT owner_id, job_id, intake_gate::text AS intake_gate, messages::text AS messages FROM chat_sessions \
         WHERE chat_sessions.id = $1 FOR UPDATE",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(r) = locked else {
        return Ok(DID_NOT_START.into());
    };
    if r.try_get::<String, _>("owner_id").map_err(col)? != p.owner_id {
        return Ok(DID_NOT_START.into());
    }
    let raw: Option<String> = r.try_get("intake_gate").map_err(col)?;
    let gate_raw = match raw {
        None => Value::Null,
        Some(raw) => stored_json::loads_for_ports(raw.as_bytes()).ok_or("intake_gate: not JSON")?,
    };
    let mut gate = Value::Object(gate_of(&gate_raw).ok_or("the intake gate is no dict")?);
    let messages: Option<String> = r.try_get("messages").map_err(col)?;
    let approval = gate.get("approval").cloned().unwrap_or_default();
    let has_payload = vocabulary_rs::port::truthy(&approval)
        && vocabulary_rs::port::truthy(
            stored_json::dict(&approval)
                .ok_or("the approval is no dict")?
                .get("payload")
                .unwrap_or(&Value::Null),
        );
    if has_payload {
        let all = messages
            .as_deref()
            .and_then(|raw| stored_json::loads_for_ports(raw.as_bytes()))
            .unwrap_or_default();
        let users = press_arm_rs::port::user_count(all)?;
        gate["approval"] = approval_rs::port::rearm_at(approval, users, now(), new_hex())?;
    }
    let job: Option<uuid::Uuid> = r.try_get("job_id").map_err(col)?;
    let written = appended(messages, DID_NOT_START)?;
    sqlx::query(
        "UPDATE chat_sessions SET intake_gate = CASE WHEN $2 THEN $3::jsonb ELSE intake_gate END, \
         job_id = CASE WHEN $4 THEN NULL ELSE job_id END, messages = $5::jsonb, updated_at = now() \
         WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .bind(has_payload)
    .bind(jsonb(&kept_gate(&gate)))
    .bind(job.is_some())
    .bind(written)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(DID_NOT_START.into())
}

// ------------------------------------------------------------------------------------------------------- the launch

/// `celery.launch`: `run_simulation.apply_async(kwargs=..., task_id=job_id, headers=platform_contract.headers())`,
/// the message written to the Redis transport as kombu writes it (`json.dumps` with its defaults, the headers in
/// Celery's order with the contract's last), and the queue's binding kept. The process's own marks differ from
/// Python's: `origin` (pid and host), `reply_to` (Celery's per-thread id) and `delivery_tag`.
async fn launch(job_id: &str, kwargs: &Value) -> R<()> {
    let task = "worker.tasks.run_simulation";
    let queue = "simulation_jobs";
    let body =
        json!([[], kwargs, {"callbacks": null, "errbacks": null, "chain": null, "chord": null}]);
    let body = stored_json::dumps(&body);
    let host = std::fs::read_to_string("/proc/sys/kernel/hostname").unwrap_or_default();
    let mut headers = json!({
        "lang": "py", "task": task, "id": job_id, "shadow": null, "eta": null, "expires": null, "group": null,
        "group_index": null, "retries": 0, "timelimit": [TIME_LIMITS.0, TIME_LIMITS.1], "root_id": job_id,
        "parent_id": null, "argsrepr": "()", "kwargsrepr": saferepr(kwargs, 1024),
        "origin": format!("gen{}@{}", std::process::id(), host.trim()), "ignore_result": false,
        "replaced_task_nesting": 0, "stamped_headers": null, "stamps": {},
    });
    headers[run_contract::HEADER] = json!(run_contract::RUN_CONTRACT);
    let envelope = json!({
        "body": base64_of(body.as_bytes()),
        "content-encoding": "utf-8",
        "content-type": "application/json",
        "headers": headers,
        "properties": {
            "correlation_id": job_id, "reply_to": uuid::Uuid::new_v4().to_string(), "delivery_mode": 2,
            "delivery_info": {"exchange": "", "routing_key": queue}, "priority": 0, "body_encoding": "base64",
            "delivery_tag": uuid::Uuid::new_v4().to_string(),
        },
    });
    // kombu's publish, retried as Celery's `task_publish_retry_policy` retries it (three more tries, 0 s, 0.2 s and
    // 0.4 s apart), each bounded by the broker's connect and socket timeouts
    let message = stored_json::dumps(&envelope);
    let mut tries = 0u32;
    loop {
        match publish(queue, &message).await {
            Ok(()) => break,
            Err((e, retried)) if tries >= 3 || !retried => return Err(e),
            Err((e, _)) => {
                eprintln!("celery: the publish failed ({e}) - retrying");
                tokio::time::sleep(Duration::from_millis(u64::from(tries) * 200)).await;
                tries += 1;
            }
        }
    }
    eprintln!("pipeline dispatched via celery - job_id={job_id}");
    Ok(())
}

/// One publish to the Redis transport: the queue's binding kept, the message pushed onto it. Err with whether kombu
/// retries it (a connection that failed, dropped or timed out; not an error the server replied with).
async fn publish(queue: &str, message: &str) -> Result<(), (String, bool)> {
    let retried = |e: redis::RedisError| {
        let again = e.is_io_error()
            || e.is_timeout()
            || e.is_connection_dropped()
            || e.is_connection_refusal();
        (e.to_string(), again)
    };
    let prefix = python_api::optional_env("REDIS_KEY_PREFIX", "");
    let client = redis::Client::open(python_api::optional_env(
        "REDIS_URL",
        "redis://localhost:6379/0",
    ))
    .map_err(|e| (e.to_string(), false))?;
    let mut conn = tokio::time::timeout(
        Duration::from_secs(10),
        client.get_multiplexed_async_connection(),
    )
    .await
    .map_err(|_| ("Timeout connecting to server".to_owned(), true))?
    .map_err(retried)?;
    let pushed = async {
        let _: () = redis::cmd("SADD")
            .arg(format!("{prefix}_kombu.binding.{queue}"))
            .arg(format!("{queue}\x06\x16\x06\x16{queue}"))
            .query_async(&mut conn)
            .await?;
        redis::cmd("LPUSH")
            .arg(format!("{prefix}{queue}"))
            .arg(message)
            .query_async::<()>(&mut conn)
            .await
    };
    tokio::time::timeout(Duration::from_secs(30), pushed)
        .await
        .map_err(|_| ("Timeout reading from socket".to_owned(), true))?
        .map_err(retried)
}

fn base64_of(bytes: &[u8]) -> String {
    use base64::Engine as _;
    base64::engine::general_purpose::STANDARD.encode(bytes)
}

/// One token of `celery.utils.saferepr`'s stream.
enum Token<'a> {
    /// A separator (`, ` or `: `): left out of the tail after a cut.
    Sep(&'static str),
    Key(&'a str),
    Quoted(&'a str),
    Plain(String),
    /// A container opened, with its end.
    Open(&'static str, &'static str),
    Close(&'static str),
}

/// `celery.utils.saferepr.saferepr(o, maxlen)` with its default three levels, over a JSON value as Python holds it:
/// texts quoted with `'` (a `'` in them as `\'`, nothing else escaped), numbers as `str()`, `None`, containers past
/// the third level as `{...}` / `[...]`; each piece cut by `celery.utils.text.truncate` to what is left of `maxlen`,
/// and once nothing is left `, ...` and the containers still open closed.
fn saferepr(v: &Value, maxlen: i64) -> String {
    fn walk<'a>(v: &'a Value, level: usize, out: &mut Vec<Token<'a>>) {
        let (open, close) = match v {
            Value::Object(_) => ("{", "}"),
            Value::Array(_) => ("[", "]"),
            Value::String(s) => return out.push(Token::Quoted(s)),
            Value::Null => return out.push(Token::Plain("None".into())),
            Value::Bool(b) => {
                return out.push(Token::Plain(if *b { "True" } else { "False" }.into()));
            }
            Value::Number(_) => return out.push(Token::Plain(py_compat::repr(v))),
        };
        if level >= 3 {
            return out.push(Token::Plain(format!("{open}...{close}")));
        }
        out.push(Token::Open(open, close));
        match v {
            Value::Object(m) => {
                for (i, (k, x)) in m.iter().enumerate() {
                    out.push(Token::Key(k));
                    out.push(Token::Sep(": "));
                    walk(x, level + 1, out);
                    if i + 1 < m.len() {
                        out.push(Token::Sep(", "));
                    }
                }
            }
            Value::Array(a) => {
                for (i, x) in a.iter().enumerate() {
                    walk(x, level + 1, out);
                    if i + 1 < a.len() {
                        out.push(Token::Sep(", "));
                    }
                }
            }
            _ => {}
        }
        out.push(Token::Close(close));
    }
    /// `truncate(s, maxlen)`.
    fn truncate(s: &str, maxlen: i64) -> String {
        if maxlen != 0 && s.chars().count() as i64 >= maxlen {
            let head: String = s.chars().take(maxlen.max(0) as usize).collect();
            let kept = head.rsplit_once(' ').map_or(head.as_str(), |(a, _)| a);
            return format!("{kept}...");
        }
        s.to_owned()
    }
    let quoted = |s: &str, maxlen: i64| format!("'{}'", truncate(s, maxlen).replace('\'', "\\'"));
    let mut tokens = Vec::new();
    walk(v, 0, &mut tokens);
    let mut out = String::new();
    let mut left = maxlen;
    let mut open: Vec<&'static str> = Vec::new();
    for t in &tokens {
        if left <= 0 {
            // the token met here is dropped: a container it opens is open, one it ends is not
            out.push_str(", ...");
            match t {
                Token::Open(_, close) => out.push_str(close),
                Token::Close(_) => {
                    open.pop();
                }
                _ => {}
            }
            while let Some(c) = open.pop() {
                out.push_str(c);
            }
            return out;
        }
        let piece = match t {
            Token::Sep(s) => (*s).to_owned(),
            Token::Open(s, close) => {
                open.push(close);
                (*s).to_owned()
            }
            Token::Close(s) => {
                open.pop();
                (*s).to_owned()
            }
            Token::Key(k) => quoted(k, left),
            Token::Quoted(s) => quoted(s, left),
            Token::Plain(s) => truncate(s, left),
        };
        left -= piece.chars().count() as i64;
        out.push_str(&piece);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    /// `celery.utils.saferepr.saferepr(value, maxlen)` (celery 5 in the repo venv), on random JSON values and limits.
    const CASES: &[(&str, i64, &str)] = &[
        (
            "{\"k0\": [{}, [], {}], \"k1\": [438480], \"k2\": \"back\\\\slash\"}",
            1024,
            "{'k0': [{}, [], {}], 'k1': [438480], 'k2': 'back\\slash'}",
        ),
        (
            "{\"k0\": {}, \"k1\": {\"a0\": [], \"W\\u00e4rmetauscher \\u27131\": [{\"it's0\": {\"\\u00e9 \\u00fc0\": false, \"it's1\": true, \"line\\nbreak2\": 379141, \"\\u00e9 \\u00fc3\": -0.0}, \"W\\u00e4rmetauscher \\u27131\": {\"0\": true, \"\\u00e9 \\u00fc1\": true}, \"a2\": [], \"W\\u00e4rmetauscher \\u27133\": {\"line\\nbreak0\": \"\", \"it's1\": \"\"}}, [{\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": 1e+16, \"\\u00e9 \\u00fc1\": 1e-05, \"\\u00e9 \\u00fc2\": \"back\\\\slash\"}, 576124]], \"back\\\\slash2\": [[{\"two words here0\": null, \"two words here1\": \"\\u00e9 \\u00fc\", \"\\u00e9 \\u00fc2\": -0.0}, [true, null, true, \"line\\nbreak\"]], 0.001]}, \"k2\": {}, \"k3\": [{\"line\\nbreak0\": {\"it's0\": true, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": null, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": {\"W\\u00e4rmetauscher \\u27130\": null}}, \"W\\u00e4rmetauscher \\u27131\": [false, {\"line\\nbreak0\": -0.0}, {\"two words here0\": 775808, \"W\\u00e4rmetauscher \\u27131\": true, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": 2.5, \"it's3\": 1e-05}, null]}, null, [[[null, \"\\u00e9 \\u00fc\"], false, [false, false, 454877]], 307192, [\"back\\\\slash\", [441055, true]]], [true, {}, {\"W\\u00e4rmetauscher \\u27130\": {\"it's0\": 1e-05, \"a1\": \"W\\u00e4rmetauscher \\u2713\", \"it's2\": 635576}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": {\"0\": -0.0, \"W\\u00e4rmetauscher \\u27131\": 880798, \"back\\\\slash2\": null, \"two words here3\": \"two words here\"}}, [[null, 927914]]]], \"k4\": [1e+16], \"k5\": {\"line\\nbreak0\": false, \"1\": {}}}",
            30,
            "{'k0': {}, 'k1': {'a0': [], 'Wä...', ...}}",
        ),
        (
            "{\"k0\": {\"W\\u00e4rmetauscher \\u27130\": [], \"two words here1\": []}, \"k1\": 1e-05, \"k2\": [[{\"W\\u00e4rmetauscher \\u27130\": {\"it's0\": 0.001, \"a1\": 87805}, \"it's1\": 0.001, \"W\\u00e4rmetauscher \\u27132\": {\"\\u00e9 \\u00fc0\": 983691, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": null}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": \"\\u00e9 \\u00fc\"}}, []], false, {\"it's0\": {\"0\": {\"W\\u00e4rmetauscher \\u27130\": 240712, \"\\u00e9 \\u00fc1\": \"line\\nbreak\", \"it's2\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"}, \"it's1\": {\"W\\u00e4rmetauscher \\u27130\": null, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": true, \"a2\": 573643}, \"a2\": [true, 527181]}, \"W\\u00e4rmetauscher \\u27131\": [], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": [{}]}]}",
            30,
            "{'k0': {'Wärmetauscher ✓0': [], ...}}",
        ),
        ("{\"k0\": false}", 200, "{'k0': False}"),
        (
            "{\"k0\": {\"back\\\\slash0\": [null, {\"\\u00e9 \\u00fc0\": [null, \"two words here\", true, null], \"two words here1\": {}, \"2\": [\"it's\", 0.001, true, \"it's\"], \"two words here3\": null}, [{\"a0\": null}, -0.0]], \"1\": {}, \"W\\u00e4rmetauscher \\u27132\": \"it's\", \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": {\"0\": [\"two words here\", 274521, {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": true, \"back\\\\slash1\": null, \"2\": true, \"line\\nbreak3\": 2.5}], \"back\\\\slash1\": null, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": false, \"it's3\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": [665802, 535778], \"line\\nbreak1\": [false, true, true], \"a2\": [2.5, 1e-05, null, false]}}}, \"k1\": true}",
            1024,
            "{'k0': {'back\\slash0': [None, {...}, [...]], '1': {}, 'Wärmetauscher ✓2': 'it\\'s', 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3': {'0': [...], 'back\\slash1': None, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2': False, 'it\\'s3': {...}}}, 'k1': True}",
        ),
        (
            "{\"k0\": false, \"k1\": false, \"k2\": true, \"k3\": {\"two words here0\": {\"a0\": {\"line\\nbreak0\": \"W\\u00e4rmetauscher \\u2713\", \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": [\"\", false, true], \"2\": 234666, \"W\\u00e4rmetauscher \\u27133\": []}, \"1\": 1427}, \"a1\": {\"\\u00e9 \\u00fc0\": {\"back\\\\slash0\": {}, \"it's1\": 989368, \"back\\\\slash2\": -0.0, \"3\": true}, \"W\\u00e4rmetauscher \\u27131\": null}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": \"two words here\", \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": 970096}, \"k4\": {\"back\\\\slash0\": {\"two words here0\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\", \"two words here1\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": [\"two words here\"]}, \"2\": {\"0\": {}}}, \"\\u00e9 \\u00fc1\": []}}",
            1024,
            "{'k0': False, 'k1': False, 'k2': True, 'k3': {'two words here0': {'a0': {...}, '1': 1427}, 'a1': {'é ü0': {...}, 'Wärmetauscher ✓1': None}, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2': 'two words here', 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3': 970096}, 'k4': {'back\\slash0': {'two words here0': 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', 'two words here1': {...}, '2': {...}}, 'é ü1': []}}",
        ),
        ("{\"k0\": [{}]}", 1024, "{'k0': [{}]}"),
        (
            "{\"k0\": {\"it's0\": [null], \"1\": 2.5}, \"k1\": {}, \"k2\": true, \"k3\": []}",
            12,
            "{'k0': {'it\\'s...', ...}}",
        ),
        (
            "{\"k0\": {\"back\\\\slash0\": false, \"1\": \"line\\nbreak\"}, \"k1\": {\"back\\\\slash0\": \"a\"}}",
            60,
            "{'k0': {'back\\slash0': False, '1': 'line\nbreak'}, 'k1': {'bac...', ...}}",
        ),
        (
            "{\"k0\": [\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\", 2.5, \"it's\", {\"back\\\\slash0\": [[null], [false, 410706, false, \"back\\\\slash\"], true], \"1\": [false, [2.5], null], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": 194753}], \"k1\": true}",
            60,
            "{'k0': ['xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', 2.5, 'it\\'...', ...]}",
        ),
        (
            "{\"k0\": {\"it's0\": {}}, \"k1\": true}",
            60,
            "{'k0': {'it\\'s0': {}}, 'k1': True}",
        ),
        ("{\"k0\": [629657]}", 1024, "{'k0': [629657]}"),
        (
            "{\"k0\": {\"0\": {}}, \"k1\": 0.001, \"k2\": \"a\"}",
            12,
            "{'k0': {'0': , ...}}}",
        ),
        (
            "{\"k0\": {\"a0\": [{\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": false}, {\"it's0\": [true, true, -0.0, null], \"two words here1\": {\"two words here0\": true, \"it's1\": true, \"\\u00e9 \\u00fc2\": null}, \"back\\\\slash2\": 773056}, 169670]}, \"k1\": [], \"k2\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": 1e+16}, \"k3\": null, \"k4\": [{\"back\\\\slash0\": {\"0\": false}}], \"k5\": 129029}",
            5,
            "{'k0', ...}",
        ),
        ("{\"k0\": null, \"k1\": []}", 30, "{'k0': None, 'k1': []}"),
        (
            "{\"k0\": {\"back\\\\slash0\": null, \"line\\nbreak1\": {\"\\u00e9 \\u00fc0\": true, \"1\": [{}, true, {}], \"a2\": {}}}, \"k1\": [[null, [643950], null, [640092]], 949021], \"k2\": -0.0, \"k3\": {\"line\\nbreak0\": {\"\\u00e9 \\u00fc0\": {\"line\\nbreak0\": [\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"], \"line\\nbreak1\": [null, 1e+16, true]}}}, \"k4\": -0.0}",
            60,
            "{'k0': {'back\\slash0': None, 'line\nbreak1': {'é ü0': True, '1...', ...}}}",
        ),
        (
            "{\"k0\": [[[], true], {}, \"two words here\", false], \"k1\": {\"back\\\\slash0\": {\"\\u00e9 \\u00fc0\": \"\", \"two words here1\": [true, [], false], \"2\": {\"0\": false, \"a1\": {\"\\u00e9 \\u00fc0\": false}, \"two words here2\": null, \"W\\u00e4rmetauscher \\u27133\": {\"\\u00e9 \\u00fc0\": null, \"1\": null, \"2\": \"\"}}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": null}}, \"k2\": [[{\"W\\u00e4rmetauscher \\u27130\": [\"two words here\", 882605], \"line\\nbreak1\": 344508, \"back\\\\slash2\": [\"W\\u00e4rmetauscher \\u2713\", 598040, 592654, 111855]}, \"\\u00e9 \\u00fc\"], null], \"k3\": null, \"k4\": 112314, \"k5\": null}",
            5,
            "{'k0', ...}",
        ),
        (
            "{\"k0\": {\"it's0\": [\"line\\nbreak\"]}, \"k1\": {\"a0\": [[{\"a0\": \"a\", \"line\\nbreak1\": 564003}, [], {\"\\u00e9 \\u00fc0\": \"W\\u00e4rmetauscher \\u2713\", \"a1\": true}, {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": null, \"two words here1\": true, \"W\\u00e4rmetauscher \\u27132\": true, \"back\\\\slash3\": 0.001}], false], \"\\u00e9 \\u00fc1\": {\"0\": -0.0}}, \"k2\": {\"W\\u00e4rmetauscher \\u27130\": [{\"two words here0\": false, \"two words here1\": 758467}], \"line\\nbreak1\": {\"\\u00e9 \\u00fc0\": 271249, \"it's1\": null}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": {\"it's0\": {}}}}",
            60,
            "{'k0': {'it\\'s0': ['line\nbreak']}, 'k1': {'a0': [[...], Fals..., ...}}",
        ),
        (
            "{\"k0\": [null, 485778, true], \"k1\": [[[[2.5], {}, [true], {\"back\\\\slash0\": \"\\u00e9 \\u00fc\", \"back\\\\slash1\": false, \"two words here2\": \"two words here\", \"3\": null}], [{\"0\": \"\\u00e9 \\u00fc\", \"line\\nbreak1\": true, \"a2\": null}, {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": false, \"two words here1\": 484559}], true], {\"\\u00e9 \\u00fc0\": {\"0\": [1e-05, true, null, false], \"it's1\": {\"\\u00e9 \\u00fc0\": false, \"line\\nbreak1\": null}, \"a2\": {\"it's0\": false}}}, 1e+16, [[null, [null], [], {\"back\\\\slash0\": false, \"a1\": 734440}]]]}",
            30,
            "{'k0': [None, 485778, True], 'k...', ...}",
        ),
        ("{\"k0\": {}, \"k1\": true}", 5, "{'k0', ...}"),
        (
            "{\"k0\": [{}, \"line\\nbreak\"], \"k1\": {\"it's0\": {\"\\u00e9 \\u00fc0\": 1e-05, \"it's1\": [1e-05, {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": true, \"back\\\\slash1\": -0.0, \"two words here2\": 1e-05}], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": true}, \"W\\u00e4rmetauscher \\u27131\": [{\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": false, \"a1\": [null, null, \"it's\", 0.001], \"\\u00e9 \\u00fc2\": [\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\", \"back\\\\slash\", true, \"back\\\\slash\"]}, {\"\\u00e9 \\u00fc0\": {\"W\\u00e4rmetauscher \\u27130\": null, \"a1\": \"a\", \"two words here2\": 0.001}, \"two words here1\": {\"a0\": 0.001}, \"W\\u00e4rmetauscher \\u27132\": [null, \"a\", 764870], \"3\": {\"line\\nbreak0\": 492618, \"it's1\": true}}, {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": [null, null, false, null], \"back\\\\slash1\": {\"0\": 2.5}, \"back\\\\slash2\": false}, 1e+16]}, \"k2\": {\"W\\u00e4rmetauscher \\u27130\": {\"two words here0\": [true], \"two words here1\": [[\"it's\", false, 617950], 2.5, {\"back\\\\slash0\": true, \"line\\nbreak1\": \"line\\nbreak\"}, false], \"a2\": true}, \"two words here1\": true, \"\\u00e9 \\u00fc2\": 355297, \"back\\\\slash3\": -0.0}}",
            200,
            "{'k0': [{}, 'line\nbreak'], 'k1': {'it\\'s0': {'é ü0': 1e-05, 'it\\'s1': [...], 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2': True}, 'Wärmetauscher ✓1': [{...}, {...}, {...}, 1e+16]}, 'k2': {'Wärmetauscher...', ...}}",
        ),
        (
            "{\"k0\": {}, \"k1\": [[], null, {\"0\": [[\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"], []]}], \"k2\": [], \"k3\": \"W\\u00e4rmetauscher \\u2713\", \"k4\": 791618, \"k5\": {\"0\": [], \"1\": 0.001}}",
            30,
            "{'k0': {}, 'k1': [[], None, {'0...', ...}]}",
        ),
        (
            "{\"k0\": null, \"k1\": [[[[true]]], [[], {\"line\\nbreak0\": [149697, false, 1e-05], \"back\\\\slash1\": {\"a0\": 1e-05}}, {\"0\": [], \"\\u00e9 \\u00fc1\": []}], {\"W\\u00e4rmetauscher \\u27130\": {\"it's0\": 1e+16, \"two words here1\": []}}], \"k2\": {\"\\u00e9 \\u00fc0\": true, \"W\\u00e4rmetauscher \\u27131\": false, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": 42512}, \"k3\": false}",
            200,
            "{'k0': None, 'k1': [[[...]], [[...], {...}, {...}], {'Wärmetauscher ✓0': {...}}], 'k2': {'é ü0': True, 'Wärmetauscher ✓1': False, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2': 42512}, 'k3': False}",
        ),
        (
            "{\"k0\": [{}], \"k1\": [[611244], false, [true, [false, [\"line\\nbreak\", \"\"], {\"line\\nbreak0\": 0.001}]]]}",
            200,
            "{'k0': [{}], 'k1': [[611244], False, [True, [...]]]}",
        ),
        (
            "{\"k0\": [{}, {\"\\u00e9 \\u00fc0\": 234560, \"\\u00e9 \\u00fc1\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\", \"it's2\": [null], \"3\": \"it's\"}, false]}",
            200,
            "{'k0': [{}, {'é ü0': 234560, 'é ü1': 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', 'it\\'s2': [...], '3': 'it\\'s'}, False]}",
        ),
        (
            "{\"k0\": false, \"k1\": {\"\\u00e9 \\u00fc0\": {\"back\\\\slash0\": null, \"back\\\\slash1\": {\"W\\u00e4rmetauscher \\u27130\": 2.5, \"back\\\\slash1\": false, \"line\\nbreak2\": [153746, false, false, true], \"3\": {}}, \"a2\": [\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\", {\"it's0\": 0.001, \"it's1\": false}, [false, 129934, 2.5, -0.0], [681944, -0.0, \"\", false]]}}, \"k2\": {\"back\\\\slash0\": 1e-05, \"W\\u00e4rmetauscher \\u27131\": 1e-05, \"a2\": [{\"line\\nbreak0\": {}, \"W\\u00e4rmetauscher \\u27131\": {\"line\\nbreak0\": null, \"\\u00e9 \\u00fc1\": false, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": 1e+16}, \"\\u00e9 \\u00fc2\": {}, \"a3\": {\"it's0\": false, \"it's1\": 1e+16, \"line\\nbreak2\": false, \"back\\\\slash3\": true}}], \"3\": true}}",
            12,
            "{'k0': False..., ...}",
        ),
        (
            "{\"k0\": {}, \"k1\": [true, []], \"k2\": 1e+16, \"k3\": [{\"W\\u00e4rmetauscher \\u27130\": [{\"a0\": null, \"it's1\": false}, {\"\\u00e9 \\u00fc0\": true, \"line\\nbreak1\": 2.5, \"line\\nbreak2\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\", \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": null}, 855803], \"W\\u00e4rmetauscher \\u27131\": [null, {}, {}], \"a2\": true}, [true, [false, false, [], true], [{}, {\"line\\nbreak0\": 371028, \"a1\": \"it's\", \"line\\nbreak2\": 20492, \"back\\\\slash3\": false}, false, [false, 995839]], {\"two words here0\": {\"0\": 91709, \"line\\nbreak1\": true, \"W\\u00e4rmetauscher \\u27132\": 1e+16}, \"back\\\\slash1\": {}, \"back\\\\slash2\": [1e+16, null], \"a3\": \"\\u00e9 \\u00fc\"}]]}",
            1024,
            "{'k0': {}, 'k1': [True, []], 'k2': 1e+16, 'k3': [{'Wärmetauscher ✓0': [...], 'Wärmetauscher ✓1': [...], 'a2': True}, [True, [...], [...], {...}]]}",
        ),
        (
            "{\"k0\": {\"W\\u00e4rmetauscher \\u27130\": {\"\\u00e9 \\u00fc0\": {\"back\\\\slash0\": {\"two words here0\": 529347, \"1\": false, \"line\\nbreak2\": 637742, \"\\u00e9 \\u00fc3\": \"it's\"}}}}, \"k1\": {\"back\\\\slash0\": true, \"it's1\": {\"line\\nbreak0\": -0.0}}, \"k2\": [1e-05, true]}",
            200,
            "{'k0': {'Wärmetauscher ✓0': {'é ü0': {...}}}, 'k1': {'back\\slash0': True, 'it\\'s1': {'line\nbreak0': -0.0}}, 'k2': [1e-05, True]}",
        ),
        (
            "{\"k0\": [[\"line\\nbreak\"]], \"k1\": {\"two words here0\": [{}, null, false], \"\\u00e9 \\u00fc1\": {\"\\u00e9 \\u00fc0\": {}, \"W\\u00e4rmetauscher \\u27131\": false}, \"2\": [[\"a\", [\"a\", null, null, \"two words here\"], null, {\"W\\u00e4rmetauscher \\u27130\": 449152, \"1\": -0.0, \"\\u00e9 \\u00fc2\": 570348}], [{\"it's0\": null, \"1\": \"two words here\", \"W\\u00e4rmetauscher \\u27132\": null}]]}, \"k2\": 616089, \"k3\": 574887}",
            5,
            "{'k0', ...}",
        ),
        (
            "{\"k0\": 880259, \"k1\": true, \"k2\": 2.5, \"k3\": 469776, \"k4\": 2.5, \"k5\": true}",
            200,
            "{'k0': 880259, 'k1': True, 'k2': 2.5, 'k3': 469776, 'k4': 2.5, 'k5': True}",
        ),
        (
            "{\"k0\": -0.0, \"k1\": 455329, \"k2\": [null, {\"two words here0\": 26516, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": {\"\\u00e9 \\u00fc0\": -0.0, \"back\\\\slash1\": 1e-05, \"\\u00e9 \\u00fc2\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": null, \"back\\\\slash1\": true}, \"\\u00e9 \\u00fc3\": [148775, true, \"two words here\", 1e-05]}}], \"k3\": 1e+16}",
            1024,
            "{'k0': -0.0, 'k1': 455329, 'k2': [None, {'two words here0': 26516, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1': {...}}], 'k3': 1e+16}",
        ),
        (
            "{\"k0\": true, \"k1\": null, \"k2\": false, \"k3\": null}",
            200,
            "{'k0': True, 'k1': None, 'k2': False, 'k3': None}",
        ),
        (
            "{\"k0\": [{}, [{\"back\\\\slash0\": [false, 889302, 724937], \"line\\nbreak1\": {\"line\\nbreak0\": \"\", \"two words here1\": 574734, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": null}}, {\"0\": false, \"it's1\": [], \"2\": null, \"it's3\": {\"it's0\": 570734, \"1\": \"\\u00e9 \\u00fc\", \"back\\\\slash2\": null, \"two words here3\": true}}], [], {\"it's0\": [0.001, -0.0]}], \"k1\": []}",
            200,
            "{'k0': [{}, [{...}, {...}], [], {'it\\'s0': [...]}], 'k1': []}",
        ),
        (
            "{\"k0\": {\"W\\u00e4rmetauscher \\u27130\": 1e-05, \"line\\nbreak1\": true}, \"k1\": \"a\", \"k2\": [916182], \"k3\": {\"W\\u00e4rmetauscher \\u27130\": [[], true], \"a1\": []}, \"k4\": 883901}",
            5,
            "{'k0', ...}",
        ),
        (
            "{\"k0\": {\"W\\u00e4rmetauscher \\u27130\": 1e-05, \"\\u00e9 \\u00fc1\": {}, \"two words here2\": 1e+16, \"3\": {\"line\\nbreak0\": \"\", \"two words here1\": {\"a0\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": 2.5}, \"W\\u00e4rmetauscher \\u27131\": {\"a0\": true}, \"it's2\": {\"two words here0\": 0.001, \"line\\nbreak1\": 1e-05}, \"W\\u00e4rmetauscher \\u27133\": [true, 1e-05]}}}, \"k1\": true, \"k2\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": [2.5, [{\"it's0\": 1e-05, \"line\\nbreak1\": null}, [], [false, 656874], [-0.0]], [], \"a\"], \"it's1\": \"line\\nbreak\", \"two words here2\": \"a\", \"two words here3\": true}, \"k3\": {\"\\u00e9 \\u00fc0\": \"back\\\\slash\", \"line\\nbreak1\": [{\"a0\": \"line\\nbreak\", \"back\\\\slash1\": {\"\\u00e9 \\u00fc0\": false, \"it's1\": false}, \"W\\u00e4rmetauscher \\u27132\": -0.0}, [[false, 555356], null, [\"two words here\", false]], -0.0, [[true]]]}}",
            200,
            "{'k0': {'Wärmetauscher ✓0': 1e-05, 'é ü1': {}, 'two words here2': 1e+16, '3': {'line\nbreak0': '', 'two words here1': {...}}}, 'k1': True, 'k2': {'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0': [2.5, [......, ...]}}",
        ),
        (
            "{\"k0\": true, \"k1\": \"a\", \"k2\": [{\"a0\": null, \"two words here1\": 275058}, null, 227126], \"k3\": {\"\\u00e9 \\u00fc0\": [509132, \"\"], \"two words here1\": [191147, [{}, 139858]]}}",
            12,
            "{'k0': True, , ...}",
        ),
        (
            "{\"k0\": {\"0\": {}}, \"k1\": {\"line\\nbreak0\": [], \"two words here1\": false, \"two words here2\": {}}, \"k2\": [], \"k3\": [126310, {}], \"k4\": false, \"k5\": [{\"it's0\": null, \"it's1\": 2.5, \"it's2\": [{\"W\\u00e4rmetauscher \\u27130\": null, \"a1\": -0.0, \"back\\\\slash2\": 1e+16}]}, {\"\\u00e9 \\u00fc0\": {\"back\\\\slash0\": [], \"two words here1\": {\"back\\\\slash0\": \"two words here\", \"a1\": -0.0}, \"2\": {\"0\": false, \"line\\nbreak1\": 1e+16}}, \"it's1\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": {\"it's0\": false, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": false}, \"1\": {\"it's0\": 381776}, \"W\\u00e4rmetauscher \\u27132\": 250229, \"3\": 1e+16}, \"back\\\\slash2\": true}, false, 1e+16]}",
            30,
            "{'k0': {'0': {}}, 'k1': {'line\n...', ...}}",
        ),
        (
            "{\"k0\": false, \"k1\": false, \"k2\": {\"line\\nbreak0\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": -0.0, \"a1\": {\"W\\u00e4rmetauscher \\u27130\": 1e-05, \"1\": 900607}, \"\\u00e9 \\u00fc2\": {\"line\\nbreak0\": [true, true, 969735], \"line\\nbreak1\": \"two words here\"}}, \"1\": {\"back\\\\slash0\": {}, \"it's1\": {\"0\": [true, null, \"two words here\"], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": {\"0\": false, \"a1\": false, \"2\": true}, \"a2\": {\"\\u00e9 \\u00fc0\": 1e-05, \"line\\nbreak1\": -0.0, \"W\\u00e4rmetauscher \\u27132\": null}}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": {\"back\\\\slash0\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": false, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": false}, \"line\\nbreak1\": [383488, null, false], \"line\\nbreak2\": 1e+16, \"two words here3\": [980265, null, false, null]}, \"\\u00e9 \\u00fc3\": {\"two words here0\": {\"\\u00e9 \\u00fc0\": true}, \"it's1\": true}}, \"two words here2\": {\"0\": {\"a0\": [false]}, \"line\\nbreak1\": [340145]}, \"\\u00e9 \\u00fc3\": [{}]}, \"k3\": 671904, \"k4\": {}, \"k5\": true}",
            60,
            "{'k0': False, 'k1': False, 'k2': {'line\nbreak0': {'xxxxxxxxxx...', ...}}}",
        ),
        (
            "{\"k0\": {}, \"k1\": [], \"k2\": {\"W\\u00e4rmetauscher \\u27130\": {\"0\": 932591, \"1\": false}}, \"k3\": [false], \"k4\": [], \"k5\": {}}",
            1024,
            "{'k0': {}, 'k1': [], 'k2': {'Wärmetauscher ✓0': {'0': 932591, '1': False}}, 'k3': [False], 'k4': [], 'k5': {}}",
        ),
        (
            "{\"k0\": \"\\u00e9 \\u00fc\", \"k1\": 471459, \"k2\": 0.001}",
            200,
            "{'k0': 'é ü', 'k1': 471459, 'k2': 0.001}",
        ),
        ("{\"k0\": [false, {}, true]}", 5, "{'k0', ...}"),
        (
            "{\"k0\": null, \"k1\": {\"line\\nbreak0\": null}, \"k2\": [98574, false, false], \"k3\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": {\"\\u00e9 \\u00fc0\": [\"it's\", \"two words here\", \"\\u00e9 \\u00fc\", false]}}, \"it's1\": false, \"W\\u00e4rmetauscher \\u27132\": [], \"two words here3\": 102834}, \"k4\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": \"\"}, \"k5\": \"back\\\\slash\"}",
            1024,
            "{'k0': None, 'k1': {'line\nbreak0': None}, 'k2': [98574, False, False], 'k3': {'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0': {'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0': {...}}, 'it\\'s1': False, 'Wärmetauscher ✓2': [], 'two words here3': 102834}, 'k4': {'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0': ''}, 'k5': 'back\\slash'}",
        ),
        (
            "{\"k0\": 711774, \"k1\": [null]}",
            1024,
            "{'k0': 711774, 'k1': [None]}",
        ),
        (
            "{\"k0\": [\"W\\u00e4rmetauscher \\u2713\", [], true]}",
            1024,
            "{'k0': ['Wärmetauscher ✓', [], True]}",
        ),
        (
            "{\"k0\": [{\"0\": null, \"1\": [-0.0, [71331, true, null, true], [true], []], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": {}}, [{\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": {\"W\\u00e4rmetauscher \\u27130\": false, \"a1\": null}, \"1\": {\"two words here0\": true, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": 379971, \"line\\nbreak2\": 1e+16, \"W\\u00e4rmetauscher \\u27133\": true}, \"W\\u00e4rmetauscher \\u27132\": true, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx3\": []}, [{\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": -0.0}, {\"line\\nbreak0\": null, \"a1\": null}, [], []], {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": [true], \"\\u00e9 \\u00fc1\": false, \"W\\u00e4rmetauscher \\u27132\": null}]], \"k1\": [false], \"k2\": [], \"k3\": [{\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": false, \"line\\nbreak1\": [{}]}, \"W\\u00e4rmetauscher \\u2713\", {\"line\\nbreak0\": [-0.0], \"1\": {\"line\\nbreak0\": {\"0\": true, \"W\\u00e4rmetauscher \\u27131\": \"\\u00e9 \\u00fc\", \"\\u00e9 \\u00fc2\": null}, \"back\\\\slash1\": [null, \"\"]}, \"W\\u00e4rmetauscher \\u27132\": [\"line\\nbreak\", [], [975206, true, true], [true, 1e-05]]}], \"k4\": {\"it's0\": {\"two words here0\": {\"two words here0\": {\"\\u00e9 \\u00fc0\": 0.001, \"a1\": 921344}, \"back\\\\slash1\": {\"it's0\": 286285, \"two words here1\": \"line\\nbreak\"}, \"line\\nbreak2\": 0.001}, \"two words here1\": false, \"a2\": [{}, 115910, false, 1e-05], \"W\\u00e4rmetauscher \\u27133\": [[]]}, \"W\\u00e4rmetauscher \\u27131\": null, \"it's2\": {\"back\\\\slash0\": {\"back\\\\slash0\": false, \"line\\nbreak1\": {\"it's0\": null, \"1\": 117311}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": [], \"W\\u00e4rmetauscher \\u27133\": 1e-05}, \"two words here1\": {\"a0\": [true, -0.0, \"line\\nbreak\", true], \"a1\": [1e-05, 0.001, \"\"]}, \"W\\u00e4rmetauscher \\u27132\": {\"back\\\\slash0\": 688207, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": [168768, false, true, false], \"it's2\": [\"\", \"line\\nbreak\"], \"\\u00e9 \\u00fc3\": [false, 903552, null]}}}, \"k5\": [\"\", {\"a0\": {\"a0\": \"two words here\"}}, {\"two words here0\": [[]], \"W\\u00e4rmetauscher \\u27131\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": \"\", \"it's1\": false, \"line\\nbreak2\": \"back\\\\slash\"}, \"a2\": {}}, {\"W\\u00e4rmetauscher \\u27130\": false, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": {}, \"W\\u00e4rmetauscher \\u27132\": [], \"\\u00e9 \\u00fc3\": [\"two words here\", {}, {\"it's0\": \"two words here\", \"line\\nbreak1\": 799450}]}]}",
            30,
            "{'k0': [{'0': None, '1': [...]..., ...}]}",
        ),
        (
            "{\"k0\": {\"two words here0\": null, \"two words here1\": {\"back\\\\slash0\": [{}, [], [], {\"back\\\\slash0\": -0.0}], \"1\": 2.5, \"a2\": 170005}}, \"k1\": [[false, 2.5], \"two words here\", {}], \"k2\": 2.5, \"k3\": 480277, \"k4\": {\"two words here0\": [[{}, {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": true}, [true], null], [{\"\\u00e9 \\u00fc0\": 1e+16, \"it's1\": \"it's\", \"line\\nbreak2\": null, \"W\\u00e4rmetauscher \\u27133\": 965429}, [true, 1e+16]], 32183], \"it's1\": [{\"a0\": [], \"it's1\": 693334}, true], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": {\"two words here0\": 15532, \"line\\nbreak1\": {\"\\u00e9 \\u00fc0\": {\"line\\nbreak0\": 695393, \"\\u00e9 \\u00fc1\": 977535}}, \"two words here2\": [[\"\"], 877050, \"\"], \"it's3\": {\"it's0\": {\"0\": \"two words here\", \"it's1\": true, \"two words here2\": false}, \"two words here1\": {\"back\\\\slash0\": 550329}, \"W\\u00e4rmetauscher \\u27132\": \"line\\nbreak\"}}, \"3\": \"\"}}",
            200,
            "{'k0': {'two words here0': None, 'two words here1': {'back\\slash0': [...], '1': 2.5, 'a2': 170005}}, 'k1': [[False, 2.5], 'two words here', {}], 'k2': 2.5, 'k3': 480277, 'k4': {'two words here0': [[....., ...]}}",
        ),
        (
            "{\"k0\": {}, \"k1\": null, \"k2\": [\"W\\u00e4rmetauscher \\u2713\", {}, {\"0\": {\"line\\nbreak0\": 0.001}}], \"k3\": {\"two words here0\": true}}",
            1024,
            "{'k0': {}, 'k1': None, 'k2': ['Wärmetauscher ✓', {}, {'0': {...}}], 'k3': {'two words here0': True}}",
        ),
        ("{\"k0\": 1e-05}", 5, "{'k0', ...}"),
        (
            "{\"k0\": {}, \"k1\": {\"a0\": {\"two words here0\": null, \"two words here1\": {\"two words here0\": [1e-05]}, \"a2\": {\"back\\\\slash0\": {}, \"line\\nbreak1\": [-0.0]}}}, \"k2\": {\"W\\u00e4rmetauscher \\u27130\": {\"\\u00e9 \\u00fc0\": true, \"\\u00e9 \\u00fc1\": [929585, true, [null, true], []], \"a2\": []}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": [[null, {\"it's0\": false, \"line\\nbreak1\": \"W\\u00e4rmetauscher \\u2713\", \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": null, \"two words here3\": null}, [\"two words here\", true, 451553, 1e-05]]], \"line\\nbreak2\": {\"line\\nbreak0\": 1e-05, \"it's1\": false, \"back\\\\slash2\": {\"0\": [1e+16, null, \"\\u00e9 \\u00fc\", null], \"two words here1\": {\"two words here0\": 680230, \"it's1\": false, \"W\\u00e4rmetauscher \\u27132\": \"W\\u00e4rmetauscher \\u2713\", \"a3\": \"it's\"}, \"\\u00e9 \\u00fc2\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"}}}}",
            1024,
            "{'k0': {}, 'k1': {'a0': {'two words here0': None, 'two words here1': {...}, 'a2': {...}}}, 'k2': {'Wärmetauscher ✓0': {'é ü0': True, 'é ü1': [...], 'a2': [...]}, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1': [[...]], 'line\nbreak2': {'line\nbreak0': 1e-05, 'it\\'s1': False, 'back\\slash2': {...}}}}",
        ),
        ("{\"k0\": true}", 60, "{'k0': True}"),
        (
            "{\"k0\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": 1e-05, \"it's1\": 730461, \"line\\nbreak2\": false}, \"W\\u00e4rmetauscher \\u27131\": [[{}, \"it's\", true]]}}",
            200,
            "{'k0': {'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0': {'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0': 1e-05, 'it\\'s1': 730461, 'line\nbreak2': False}, 'Wärmetauscher ✓1': [[...]]}}",
        ),
        (
            "{\"k0\": {\"back\\\\slash0\": 978935, \"it's1\": [false, {}, -0.0], \"two words here2\": {\"two words here0\": [[1e+16, false]], \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1\": \"line\\nbreak\", \"line\\nbreak2\": {\"\\u00e9 \\u00fc0\": [false]}}}, \"k1\": [{\"W\\u00e4rmetauscher \\u27130\": false, \"back\\\\slash1\": {}, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": [null, {\"W\\u00e4rmetauscher \\u27130\": \"line\\nbreak\", \"1\": false}, \"\", true]}, {\"back\\\\slash0\": {}}]}",
            1024,
            "{'k0': {'back\\slash0': 978935, 'it\\'s1': [False, {...}, -0.0], 'two words here2': {'two words here0': [...], 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx1': 'line\nbreak', 'line\nbreak2': {...}}}, 'k1': [{'Wärmetauscher ✓0': False, 'back\\slash1': {...}, 'xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2': [...]}, {'back\\slash0': {...}}]}",
        ),
        (
            "{\"k0\": [{}], \"k1\": 632984, \"k2\": null}",
            60,
            "{'k0': [{}], 'k1': 632984, 'k2': None}",
        ),
        (
            "{\"k0\": \"two words here\", \"k1\": 495729, \"k2\": {\"0\": {\"\\u00e9 \\u00fc0\": [\"W\\u00e4rmetauscher \\u2713\", false, null]}, \"two words here1\": {}}}",
            200,
            "{'k0': 'two words here', 'k1': 495729, 'k2': {'0': {'é ü0': [...]}, 'two words here1': {}}}",
        ),
        (
            "{\"k0\": [\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\", [2.5, 1e+16], null, [[[]], [[1e+16, null]], [[null], [null, 2.5, \"it's\", \"a\"]], {\"a0\": 1e+16, \"1\": [null, false], \"W\\u00e4rmetauscher \\u27132\": null}]]}",
            1024,
            "{'k0': ['xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx', [2.5, 1e+16], None, [[...], [...], [...], {...}]]}",
        ),
        ("{\"k0\": null, \"k1\": []}", 30, "{'k0': None, 'k1': []}"),
        (
            "{\"k0\": {}, \"k1\": [[{\"line\\nbreak0\": null, \"back\\\\slash1\": 974927, \"line\\nbreak2\": true, \"W\\u00e4rmetauscher \\u27133\": []}], {\"back\\\\slash0\": [[false], {}, null, [587160]]}, true], \"k2\": 633496, \"k3\": {\"0\": null, \"\\u00e9 \\u00fc1\": [{\"W\\u00e4rmetauscher \\u27130\": [null]}], \"2\": [\"back\\\\slash\"], \"3\": [[], [{\"line\\nbreak0\": true}, [1e+16], {\"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx0\": 467175, \"two words here1\": 529065}, {\"0\": 494322, \"1\": 524465, \"it's2\": \"back\\\\slash\"}], {\"line\\nbreak0\": {\"\\u00e9 \\u00fc0\": null, \"1\": false, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": null}, \"line\\nbreak1\": {\"line\\nbreak0\": false, \"W\\u00e4rmetauscher \\u27131\": 299527, \"a2\": 1e+16}, \"line\\nbreak2\": {}}]}, \"k4\": null}",
            30,
            "{'k0': {}, 'k1': [[{...}], {'ba...', ...}]}",
        ),
        ("{\"k0\": false}", 200, "{'k0': False}"),
        (
            "{\"k0\": null, \"k1\": {\"line\\nbreak0\": \"\", \"it's1\": 772503}, \"k2\": 1e+16}",
            1024,
            "{'k0': None, 'k1': {'line\nbreak0': '', 'it\\'s1': 772503}, 'k2': 1e+16}",
        ),
        (
            "{\"k0\": [], \"k1\": [{}, [{\"a0\": [1e-05, \"a\", 117787]}], null, [{\"line\\nbreak0\": {\"0\": 705991, \"\\u00e9 \\u00fc1\": true}, \"W\\u00e4rmetauscher \\u27131\": {}, \"2\": {\"a0\": null, \"back\\\\slash1\": false, \"W\\u00e4rmetauscher \\u27132\": 721788, \"a3\": 0.001}}]], \"k2\": {\"back\\\\slash0\": [608239, 200129, [[-0.0, false, true, \"a\"], {\"W\\u00e4rmetauscher \\u27130\": 91500, \"it's1\": true}, [\"\", null], false]]}, \"k3\": [[{\"back\\\\slash0\": {\"it's0\": \"\\u00e9 \\u00fc\", \"W\\u00e4rmetauscher \\u27131\": 368698, \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx2\": \"a\"}, \"it's1\": false}, {}], [[null, 272915, 1e-05, false], false], {\"two words here0\": null, \"a1\": [{\"W\\u00e4rmetauscher \\u27130\": null, \"it's1\": 932639, \"2\": \"xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx\"}], \"W\\u00e4rmetauscher \\u27132\": {\"line\\nbreak0\": \"it's\", \"\\u00e9 \\u00fc1\": {\"line\\nbreak0\": \"W\\u00e4rmetauscher \\u2713\", \"line\\nbreak1\": null}, \"line\\nbreak2\": {\"0\": 1e-05, \"two words here1\": null}, \"it's3\": {\"W\\u00e4rmetauscher \\u27130\": 532109}}}], \"k4\": {\"it's0\": [[], 2.5, [], {\"W\\u00e4rmetauscher \\u27130\": [], \"two words here1\": [null]}], \"W\\u00e4rmetauscher \\u27131\": [{}, false, \"line\\nbreak\"]}, \"k5\": [{\"\\u00e9 \\u00fc0\": {\"W\\u00e4rmetauscher \\u27130\": 267454, \"\\u00e9 \\u00fc1\": \"\\u00e9 \\u00fc\"}, \"\\u00e9 \\u00fc1\": true, \"2\": {}}, [{\"a0\": true}], {\"line\\nbreak0\": {}, \"two words here1\": [], \"2\": [[\"two words here\", true, 537039, 1e+16]]}]}",
            1024,
            "{'k0': [], 'k1': [{}, [{...}], None, [{...}]], 'k2': {'back\\slash0': [608239, 200129, [...]]}, 'k3': [[{...}, {...}], [[...], False], {'two words here0': None, 'a1': [...], 'Wärmetauscher ✓2': {...}}], 'k4': {'it\\'s0': [[...], 2.5, [...], {...}], 'Wärmetauscher ✓1': [{...}, False, 'line\nbreak']}, 'k5': [{'é ü0': {...}, 'é ü1': True, '2': {...}}, [{...}], {'line\nbreak0': {...}, 'two words here1': [...], '2': [...]}]}",
        ),
    ];

    #[test]
    fn saferepr_as_celery_writes_it() {
        for (doc, maxlen, want) in CASES {
            let v: Value = serde_json::from_str(doc).expect("a case");
            assert_eq!(saferepr(&v, *maxlen), *want, "{doc} at {maxlen}");
        }
    }

    #[test]
    fn errors_as_python_names_them() {
        assert_eq!(
            python_error(
                "meshpipeline.application.dispatch_build.DispatchContractError: dispatch job x: bad"
            ),
            "DispatchContractError: dispatch job x: bad"
        );
        assert_eq!(
            kept_gate(&json!({"a": {}, "b": 1, "c": null})),
            json!({"b": 1})
        );
        assert_eq!(kept_gate(&json!({"a": ""})), Value::Null);
    }
}
