//! The change card's Proceed where no Opus path takes it (agent AJ): `card_press._start_change` on a part no Opus path
//! owns, and the older path a send-back card goes on whatever the part when `_to_opus` answers None. The press starts a
//! child job of the run the card changes, as Python starts it:
//!
//! - The card holding the messages sent while a run was going (`data.notes`, engineer_followup's card) on a part no
//!   Opus path owns: `_start_change` -> `FU._job` (the run, any tenant's: one not the caller's is "no longer kept"),
//!   `engineer_followup.start_change`: the run's own payload whole or refused, `spend_gate.admit` on the run's owner and
//!   organisation (press_start.rs `admit_runs`), `JobService.check_quotas` (`quota_refusal`), the job made with the run's
//!   upload and scale, its notes and words (followup-start-rs `change_notes_at`), the payload (change-start-rs
//!   `brief_line`, `change_fields`, `delivered_engine_of`, then the run contract's build, dispatch-build-rs), committed,
//!   then `pipeline_run.dispatch` with the press's grant (`start_gate.require_job`, then units/run_dispatch.rs: the
//!   Celery message byte for byte); a launch that fails is recorded (`mark_launch_failed`) and refused as "it could not
//!   be queued". Then the line (followup-start-rs `changing_line`) kept in the conversation with the new run and the run
//!   it changes (`_say` -> `message.keep_change_request(job_id=new, also={"change_of": ...})`).
//! - The card holding a send-back (`data.body`) with no mark, its run not Opus's and its conversation this part's own (or
//!   none): `send_change(pressed=True)` past `_to_opus` - the operation's key (dispute-key-rs), `asks_change`
//!   (change-told-rs `asks_change_words`) picks `_change_request` or `_second_look`; `_finished_parent` (`UPLOAD_GONE`,
//!   `DISPUTE_MESH_GONE`), the run's own payload whole or `_rerun_base`'s (the intake from the payload or the run's
//!   session, the upload as `GeometrySourceRef.from_row` gives it); then under `dispute_operation.claim`'s lock the replay
//!   of a child already made (its answer, or `_DISPATCH_FAILED` when it never launched), the spend gate and the quotas on
//!   the caller, the child with its operation key, its payload (change-start-rs `change_note_at`, `brief_line`,
//!   `change_fields` / `review_fields`, `amended_brief_of`), `dispatch_or_record_failure` (as above, `_DISPATCH_FAILED`
//!   on a failure), the reply (`change_told.started_reply`, or the "good enough" box's), and `_answered`'s turn kept
//!   in the run's conversation with the new run (`keep_change_request(job_id=new)`).
//!
//! Python's, decided from reads alone before anything is counted and again under the session's lock (the claim given
//! back when they differ): marks; a failed run (`_finished_parent` reads its viewer); a run of another conversation, or
//! with no conversation but a `session_id` its payload names; a run id in another spelling; a payload or final result
//! holding the recording's markers; a `_rerun_base` that reads a scale (`geometry_interpretation_id`) or an upload
//! `GeometrySourceRef` refuses; intake fields that are no text or list; a date the ORM cannot hold; a launcher other than
//! Celery. Not made here because it changes nothing: `_answered`'s `_card_of` (the card read, the older routes' sync
//! finding the card just claimed: nothing to do; the press does not use it).
//!
//! Race-only: the run, its conversation or the tenant's credits changing between the foresight and the start; a claim
//! made by another process between the replay's read and the insert (the unique index refuses it there, as in Python).

use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::super::{run_contract, run_dispatch, trace_policy};
use super::press_start;
use crate::auth::Principal;
use crate::stored_json;
use crate::units::projects::scope;

type R<T> = Result<T, String>;

/// `api/v1/simulation._DISPATCH_FAILED`.
const DISPATCH_FAILED: &str = "Failed to enqueue dispute job";
/// `start_gate.require_job`'s refusal of a run of another conversation, as `dispatch_or_record_failure` records it.
const NOT_PRESSED: &str =
    "NotPressed: the mesh was not started: nothing starts without the user's Proceed on its card";
/// `card_press._start_change`'s and `engineer_followup.start_change`'s refusals.
const NO_LONGER_KEPT: &str = "the mesh it changes is no longer kept";
const SETUP_GONE: &str = "the finished run's setup is no longer kept";
const NOT_QUEUED: &str = "it could not be queued";
/// `uuid.UUID`'s refusal of a text whose hex digits are not 32.
const BADLY_FORMED: &str = "badly formed hexadecimal UUID string";
/// `change_request.UPLOAD_GONE`.
const UPLOAD_GONE: &str = "The file this run was made from is no longer kept, so no new run can start from it: a \
                           change needs the file uploaded again.";
/// `application/job_service.DISPUTE_MESH_GONE` (with `failure_cause.GO_AGAIN`).
const DISPUTE_MESH_GONE: &str = "That mesh cannot be looked at again: it is no longer kept, so there is nothing to \
                                 check. To go again, say so in this chat, with anything to change first; the new run \
                                 starts when you press Proceed on its card.";
/// `_second_look`'s reply on the "good enough" box.
const CHECKED_AGAIN: &str = "Checking the same mesh again now. Nothing is rebuilt.";
/// `review_seed.SEED_LOGICAL_KEY`.
const SEED_LOGICAL_KEY: &str = "review_seed";

fn col(e: sqlx::Error) -> String {
    e.to_string()
}

fn pool() -> R<&'static sqlx::PgPool> {
    crate::db::pool().ok_or_else(|| "database settings unreadable".to_owned())
}

/// `datetime.now(UTC).isoformat(timespec="seconds")`: a note's time (`user_notes._now`).
fn now_iso() -> String {
    chrono::Utc::now()
        .format("%Y-%m-%dT%H:%M:%S+00:00")
        .to_string()
}

fn not_started(why: &str) -> R<Value> {
    card_view_rs::port::not_started_why(json!(why))
}

fn failed(detail: &str) -> R<Value> {
    card_view_rs::port::failed_words(json!(detail))
}

/// What the kept start comes to, read before anything is written.
pub(super) enum Start {
    /// Python's.
    Handover,
    /// Refused in plain words (the card waits again).
    Refused(Value),
    /// `engineer_followup.start_change` for the card's messages.
    Notes(Box<Notes>),
    /// `_change_request` / `_second_look` for the card's send-back.
    Older(Box<Older>),
}

/// The finished run a change is started from, as the start reads it (`SimulationJob` with its upload and artifacts).
pub(super) struct Run {
    id: uuid::Uuid,
    status: String,
    owner_id: String,
    organization_id: Option<uuid::Uuid>,
    source: Option<uuid::Uuid>,
    interpretation: Option<uuid::Uuid>,
    /// `parent.dispatch_payload if isinstance(parent.dispatch_payload, dict) else {}`, as the ports take it
    payload: Map<String, Value>,
    final_result: Value,
    purged: bool,
    seed: bool,
    upload_gone: bool,
    times: (Option<i64>, Option<i64>, Option<i64>),
}

/// The messages' change run.
pub(super) struct Notes {
    run: Run,
    /// `data.get("of_job")` as the card holds it (its plain spelling)
    of_job: String,
    notes: Value,
    line: String,
}

/// The send-back's child: a change (`_change_request`) or a second look (`_second_look`).
pub(super) struct Older {
    run: Run,
    of_job: String,
    /// `body.comment or ""` as sent, and `body.mode` as `send_change` reads it
    comment: String,
    mode: &'static str,
    change: bool,
    /// the run's payload as the child is made from it (its own, or `_rerun_base`'s)
    base: Map<String, Value>,
    /// `_parent_intake(...)`: the conversation and the reviewer's brief
    session_id: String,
    review_brief: String,
    key: String,
    reply: String,
    /// what a replay of a child made already says (`started_reply(facts)` whatever the mode)
    replayed: String,
}

/// Whether a value holds a dict of one key starting with `$` anywhere (the recording's markers).
fn marked(v: &Value) -> bool {
    match v {
        Value::Object(m) => {
            (m.len() == 1 && m.keys().all(|k| k.starts_with('$'))) || m.values().any(marked)
        }
        Value::Array(a) => a.iter().any(marked),
        _ => false,
    }
}

/// The run `job` (in the caller's tenant scope when `p` is given, else any tenant's: `db.get`), None when there is none.
/// Err with why it is Python's: a date the ORM cannot hold, a payload or final result holding the recording's markers.
async fn run_of(job: uuid::Uuid, p: Option<&Principal>) -> R<Result<Option<Run>, &'static str>> {
    let (where_, arg) = match p {
        Some(p) => scope("simulation_jobs", p),
        None => ("$1::text IS NOT NULL".to_owned(), String::new()),
    };
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.id, simulation_jobs.status::text AS status, simulation_jobs.owner_id, \
         simulation_jobs.organization_id, simulation_jobs.geometry_source_id, \
         simulation_jobs.geometry_interpretation_id, simulation_jobs.dispatch_payload::text AS payload, \
         simulation_jobs.final_result::text AS final_result, simulation_jobs.workspace_purged, \
         simulation_jobs.created_at, simulation_jobs.started_at, simulation_jobs.ended_at, \
         EXISTS (SELECT 1 FROM artifacts WHERE artifacts.job_id = simulation_jobs.id AND artifacts.logical_key = $3) \
         AS seed, \
         EXISTS (SELECT 1 FROM geometry_sources WHERE geometry_sources.id = simulation_jobs.geometry_source_id \
         AND geometry_sources.purged_at IS NOT NULL) AS upload_gone, ({}) AS dates_out \
         FROM simulation_jobs WHERE simulation_jobs.id = $2::uuid AND {where_}",
        trace_policy::job_dates_out()
    ))
    .bind(&arg)
    .bind(job)
    .bind(SEED_LOGICAL_KEY)
    .fetch_optional(pool()?)
    .await
    .map_err(col)?;
    let Some(r) = row else { return Ok(Ok(None)) };
    if r.try_get::<Option<bool>, _>("dates_out").map_err(col)? == Some(true) {
        return Ok(Err("a date of the run the ORM cannot hold"));
    }
    // (a document only Python's `json.loads` reads, or holding the recording's markers, is Python's)
    let doc = |name: &str| -> R<Option<Value>> {
        Ok(match r.try_get::<Option<String>, _>(name).map_err(col)? {
            None => Some(Value::Null),
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes()).filter(|v| !marked(v)),
        })
    };
    let (Some(payload), Some(final_result)) = (doc("payload")?, doc("final_result")?) else {
        return Ok(Err("a run whose payload or final result only Python reads"));
    };
    let at = |name: &str| -> R<Option<i64>> {
        let t: Option<chrono::DateTime<chrono::Utc>> = r.try_get(name).map_err(col)?;
        Ok(t.map(|t| t.timestamp_micros()))
    };
    Ok(Ok(Some(Run {
        id: r.try_get("id").map_err(col)?,
        status: r
            .try_get::<Option<String>, _>("status")
            .map_err(col)?
            .unwrap_or_default(),
        owner_id: r.try_get("owner_id").map_err(col)?,
        organization_id: r.try_get("organization_id").map_err(col)?,
        source: r.try_get("geometry_source_id").map_err(col)?,
        interpretation: r.try_get("geometry_interpretation_id").map_err(col)?,
        payload: match payload {
            Value::Object(m) => m,
            _ => Map::new(),
        },
        final_result,
        purged: r
            .try_get::<Option<bool>, _>("workspace_purged")
            .map_err(col)?
            .unwrap_or(false),
        seed: r.try_get("seed").map_err(col)?,
        upload_gone: r.try_get("upload_gone").map_err(col)?,
        times: (at("created_at")?, at("started_at")?, at("ended_at")?),
    })))
}

/// `payload.get("job_id") and payload.get("owner_id")`: the run's own payload is whole.
fn whole(payload: &Map<String, Value>) -> bool {
    let truthy = |k: &str| payload.get(k).is_some_and(vocabulary_rs::port::truthy);
    truthy("job_id") && truthy("owner_id")
}

// ------------------------------------------------------------------------------------------- the card's messages

/// The messages' card on a part no Opus path owns: `_start_change` up to its first write (`of_job` as the card gives it,
/// `notes` as `list(data.get("notes") or [])` made it), read only.
pub(super) async fn notes(p: &Principal, of_job: &str, notes: Value) -> R<Start> {
    // (a launcher other than Celery is Python's)
    if !run_dispatch::celery() {
        return Ok(Start::Handover);
    }
    // `uuid.UUID(str(of_job))` (`FU._job`): its ValueError is the press refused with its words
    let job = if super::plain_uuid(of_job) {
        uuid::Uuid::parse_str(of_job).map_err(|e| e.to_string())?
    } else {
        return Ok(match crate::validation::stdlib_uuid(of_job) {
            Some(None) if hex_len(of_job) != 32 => Start::Refused(not_started(BADLY_FORMED)?),
            _ => Start::Handover,
        });
    };
    let run = match run_of(job, None).await? {
        Err(_) => return Ok(Start::Handover),
        Ok(None) => return Ok(Start::Refused(not_started(NO_LONGER_KEPT)?)),
        Ok(Some(run)) if run.owner_id != p.owner_id => {
            return Ok(Start::Refused(not_started(NO_LONGER_KEPT)?));
        }
        Ok(Some(run)) => run,
    };
    if !whole(&run.payload) {
        return Ok(Start::Refused(not_started(SETUP_GONE)?));
    }
    // (what the start makes of the messages, read now: one the ports refuse is Python's)
    let (Ok(_), Ok(line)) = (
        followup_start_rs::port::change_notes_at(notes.clone(), json!(job.to_string()), now_iso()),
        followup_start_rs::port::changing_line(notes.clone()),
    ) else {
        return Ok(Start::Handover);
    };
    Ok(Start::Notes(Box::new(Notes {
        run,
        of_job: of_job.to_owned(),
        notes,
        line,
    })))
}

/// The hex digits `uuid.UUID` counts (`urn:`, `uuid:`, braces and hyphens taken off).
fn hex_len(text: &str) -> usize {
    let text = text.replace("urn:", "").replace("uuid:", "");
    text.trim_matches(|c| c == '{' || c == '}')
        .replace('-', "")
        .chars()
        .count()
}

// ---------------------------------------------------------------------------------------------- the send-back

/// The send-back card's older path (`_to_opus` answered None: the run's conversation is this part's own, which no Opus
/// path owns, by the run when `by_job` - or there is none, `by_job` None - and the run is not Opus's), up to its first
/// write, read only. `comment` and `mode` as `send_change` reads the body; `flags` its marks.
#[expect(
    clippy::too_many_arguments,
    reason = "send_change's own reads, passed on"
)]
pub(super) async fn older(
    p: &Principal,
    sid: uuid::Uuid,
    job: uuid::Uuid,
    of_job: &str,
    comment: &str,
    mode: &'static str,
    flags: &[Value],
    by_job: Option<bool>,
) -> R<Start> {
    if !flags.is_empty() || !run_dispatch::celery() {
        return Ok(Start::Handover);
    }
    let sid_text = sid.hyphenated().to_string();
    let run = match run_of(job, Some(p)).await? {
        Ok(Some(run)) => run,
        _ => return Ok(Start::Handover),
    };
    let rebuild = mode != "accept";
    let change = rebuild && change_told_rs::port::asks_change_words(json!(comment))?;
    // `_finished_parent`: a failed run is read through its viewer (Python's); the second look needs the mesh, the
    // change only its upload (`upload_gone`)
    if run.status != "succeeded" {
        return Ok(Start::Handover);
    }
    if !change && run.purged && !run.seed {
        return Ok(Start::Refused(failed(DISPUTE_MESH_GONE)?));
    }
    if change && run.upload_gone {
        return Ok(Start::Refused(failed(UPLOAD_GONE)?));
    }
    // `_parent_intake(get_by_job_id(job), parent_payload)`
    let session = match by_job {
        Some(true) => Some(intake_session(sid).await?),
        _ => None,
    };
    let Some(intake) = intake_of(session.as_ref(), &run.payload, &sid_text, by_job)? else {
        return Ok(Start::Handover);
    };
    let base = if whole(&run.payload) {
        run.payload.clone()
    } else {
        match rerun_base(&run, &intake, &p.owner_id).await? {
            Some(base) => base,
            None => return Ok(Start::Handover),
        }
    };
    // the operation: `user_dispute` with no marks, the comment as `[:2000]` cuts it (`card` is not in the digest)
    let cut: String = comment.chars().take(2000).collect();
    let key = dispute_key_rs::port::operation_key(
        p.owner_id.clone(),
        json!(of_job),
        json!({"of_job_id": of_job, "mode": mode, "comment": cut, "flags": []}),
    )?;
    let minutes = send_back_rs::port::last_run_minutes(run.times.0, run.times.1, run.times.2)?;
    let reply = if mode == "accept" {
        CHECKED_AGAIN.to_owned()
    } else {
        started_reply(!change, minutes)
    };
    Ok(Start::Older(Box::new(Older {
        run,
        of_job: of_job.to_owned(),
        comment: comment.to_owned(),
        mode,
        change,
        base,
        session_id: intake.session_id,
        review_brief: intake.review_brief,
        key,
        reply,
        replayed: started_reply(!change, minutes),
    })))
}

/// `change_told.started_reply` of a request with no mark (its facts name no face): the second look's (`review`) or the
/// change's, with the last run's minutes when known.
fn started_reply(review: bool, minutes: Option<i64>) -> String {
    let took = match minutes {
        Some(m) if m != 0 => format!(" The last run took {m} min."),
        _ => String::new(),
    };
    if review {
        format!("Taking the second look now, then rebuilding.{took}")
    } else {
        format!("Making the change now.{took}")
    }
}

/// The intake the child inherits (`_parent_intake`).
struct Intake {
    session_id: String,
    review_brief: String,
    patches: Value,
    dimensionality: String,
    purpose: String,
    input_kind: String,
}

/// The run's session's intake columns (`get_by_job_id`: this part's own session).
async fn intake_session(sid: uuid::Uuid) -> R<Map<String, Value>> {
    let row = sqlx::query(
        "SELECT review_brief_txt, intake_patches::text AS intake_patches, dimensionality, purpose, input_kind \
         FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(pool()?)
    .await
    .map_err(col)?
    .ok_or("the session went between two reads")?;
    let mut out = Map::new();
    for name in [
        "review_brief_txt",
        "dimensionality",
        "purpose",
        "input_kind",
    ] {
        let v: Option<String> = row.try_get(name).map_err(col)?;
        out.insert(name.into(), v.map_or(Value::Null, Value::String));
    }
    let patches: Option<String> = row.try_get("intake_patches").map_err(col)?;
    out.insert(
        "intake_patches".into(),
        match patches {
            None => Value::Null,
            Some(raw) => {
                stored_json::loads_for_ports(raw.as_bytes()).unwrap_or(json!({"$unread": true}))
            }
        },
    );
    Ok(out)
}

/// `_parent_intake(session, payload)`: each field the payload's when it has the key, else the session's, `or` its
/// empty value; None where `str()` / `list()` would read a value of another kind (Python's).
fn intake_of(
    session: Option<&Map<String, Value>>,
    payload: &Map<String, Value>,
    sid_text: &str,
    by_job: Option<bool>,
) -> R<Option<Intake>> {
    let of = |key: &str| -> Value {
        match payload.get(key) {
            Some(v) => v.clone(),
            None => session
                .and_then(|s| s.get(key).cloned())
                .unwrap_or(Value::Null),
        }
    };
    let text = |key: &str| -> Option<String> {
        match of(key) {
            v if !vocabulary_rs::port::truthy(&v) => Some(String::new()),
            Value::String(s) => Some(s),
            _ => None,
        }
    };
    let (Some(review_brief), Some(dimensionality), Some(purpose), Some(input_kind)) = (
        text("review_brief_txt"),
        text("dimensionality"),
        text("purpose"),
        text("input_kind"),
    ) else {
        return Ok(None);
    };
    let patches = match of("intake_patches") {
        v if !vocabulary_rs::port::truthy(&v) => json!([]),
        v @ Value::Array(_) => v,
        _ => return Ok(None),
    };
    // `str(getattr(parent_session, "id", "") or payload.get("session_id") or "")`: the session by the run (this part's),
    // else the payload's own spelling of this part's id (`_to_opus` found it by that), else none - a session the payload
    // names but nobody found is Python's
    let session_id = match (by_job, payload.get("session_id")) {
        (Some(true), _) => sid_text.to_owned(),
        (Some(false), Some(Value::String(s))) => s.clone(),
        (_, Some(v)) if vocabulary_rs::port::truthy(v) => return Ok(None),
        (Some(false), _) => return Ok(None),
        (None, _) => String::new(),
    };
    Ok(Some(Intake {
        session_id,
        review_brief,
        patches,
        dimensionality,
        purpose,
        input_kind,
    }))
}

/// `_rerun_base`: the fields a re-run is dispatched with when the run's own payload is gone. None where it is Python's: a
/// scale to read (`geometry_interpretation_id`), an upload `GeometrySourceRef.from_row` refuses, notes that are no list.
async fn rerun_base(run: &Run, intake: &Intake, owner_id: &str) -> R<Option<Map<String, Value>>> {
    if run.interpretation.is_some() {
        return Ok(None);
    }
    let source = super::super::super::message_runs::opus_turn::source_payload(run.source).await?;
    if !super::super::super::message_runs::opus_turn::source_ok(&source) {
        return Ok(None);
    }
    let notes = match run.payload.get("user_notes") {
        Some(v) if vocabulary_rs::port::truthy(v) => match v {
            Value::Array(_) => v.clone(),
            _ => return Ok(None),
        },
        _ => json!([]),
    };
    let mut base = Map::new();
    if let Some(standard) = run
        .payload
        .get("meshing_standard")
        .filter(|v| vocabulary_rs::port::truthy(v))
    {
        base.insert("meshing_standard".into(), standard.clone());
    }
    for (k, v) in [
        ("job_id", json!(run.id.hyphenated().to_string())),
        ("owner_id", json!(owner_id)),
        ("geometry_source", source),
        ("geometry_interpretation", Value::Null),
        ("session_id", json!(intake.session_id)),
        ("request_txt", json!("")),
        ("review_brief_txt", json!(intake.review_brief)),
        ("intake_patches", intake.patches.clone()),
        ("dimensionality", json!(intake.dimensionality)),
        ("purpose", json!(intake.purpose)),
        ("input_kind", json!(intake.input_kind)),
        ("user_notes", notes),
    ] {
        base.insert(k.into(), v);
    }
    Ok(Some(base))
}

// --------------------------------------------------------------------------------------------------- the start

/// What the start answers the press with.
pub(super) enum Started {
    /// `what`: the reply, the new run, the run it changes.
    What(Value),
    Refused(Value),
    /// Nothing written yet: Python's.
    Handover,
}

/// The run contract's keys as `dispatch_contract.build` takes them.
fn keys(names: &[&str]) -> Value {
    Value::Array(names.iter().map(|n| json!(n)).collect())
}

/// `dispatch_contract.build(**fields)`: the payload, or the contract's error as the port gives it.
fn build(fields: Value) -> R<Value> {
    dispatch_build_rs::port::build_with(
        fields,
        keys(run_contract::ACCEPTED),
        keys(run_contract::REQUIRED),
    )
}

/// `tenant_scope.stamp`'s organisation: none, or a text `uuid.UUID` reads.
fn org_of(organization_id: &str) -> Option<uuid::Uuid> {
    match crate::validation::stdlib_uuid(organization_id) {
        Some(Some(id)) if !organization_id.is_empty() => Some(id),
        _ => None,
    }
}

/// `JobRepository.create` and the columns the start sets before its commit.
async fn insert_job(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    job_id: uuid::Uuid,
    owner_id: &str,
    organization_id: &str,
    run: &Run,
    key: Option<&str>,
) -> R<()> {
    sqlx::query(
        "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, current_attempt, workspace_purged, \
         geometry_source_id, geometry_interpretation_id, dispute_operation_key) \
         VALUES ($1, $2, $3, 'pending', 0, false, $4, $5, $6)",
    )
    .bind(job_id)
    .bind(owner_id)
    .bind(org_of(organization_id))
    .bind(run.source)
    .bind(run.interpretation)
    .bind(key)
    .execute(&mut **tx)
    .await
    .map_err(col)?;
    Ok(())
}

/// `pipeline_run.dispatch` under the press's grant: the contract's check, `start_gate.require_job` (the payload's
/// conversation must be the pressed part's, when it names one), then units/run_dispatch.rs.
async fn dispatch(job_id: uuid::Uuid, payload: &Value, sid_text: &str) -> R<()> {
    let named = match payload.get("session_id") {
        Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v)?,
        _ => String::new(),
    };
    if !named.is_empty() && named != sid_text {
        dispatch_build_rs::port::validate_with(
            payload.clone(),
            format!("dispatch job {job_id}"),
            keys(run_contract::ACCEPTED),
            keys(run_contract::REQUIRED),
        )?;
        return Err(NOT_PRESSED.into());
    }
    run_dispatch::dispatch(job_id, payload).await
}

/// The start foreseen by `notes` or `older`, inside the press's grant. Err only before anything is written.
pub(super) async fn start(sid: uuid::Uuid, p: &Principal, start: Start) -> R<Started> {
    match start {
        Start::Handover => Ok(Started::Handover),
        Start::Refused(why) => Ok(Started::Refused(why)),
        Start::Notes(n) => start_notes(sid, p, *n).await,
        Start::Older(o) => start_older(sid, p, *o).await,
    }
}

/// `engineer_followup.start_change`, then the line kept (`_say`).
async fn start_notes(sid: uuid::Uuid, p: &Principal, n: Notes) -> R<Started> {
    let sid_text = sid.hyphenated().to_string();
    let run = &n.run;
    let parent = run.id.hyphenated().to_string();
    let org = run
        .organization_id
        .map(|o| o.hyphenated().to_string())
        .unwrap_or_default();
    let mut tx = pool()?.begin().await.map_err(col)?;
    let plan = match press_start::admit_runs(&mut tx, &run.owner_id, &org, 1).await? {
        Ok(plan) => plan,
        Err(words) => {
            tx.rollback().await.map_err(col)?;
            return Ok(Started::Refused(not_started(&words)?));
        }
    };
    if let Some(words) = press_start::quota_refusal(&mut tx, &run.owner_id, &plan).await? {
        tx.rollback().await.map_err(col)?;
        return Ok(Started::Refused(not_started(&words)?));
    }
    let job_id = uuid::Uuid::new_v4();
    insert_job(&mut tx, job_id, &run.owner_id, &org, run, None).await?;
    let job_text = job_id.hyphenated().to_string();
    let made = (|| -> R<Value> {
        let pair =
            followup_start_rs::port::change_notes_at(n.notes.clone(), json!(parent), now_iso())?;
        let items = pair
            .get("$tuple")
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let [words, notes] = items.as_slice() else {
            return Err(format!("change_notes_at answered {pair}"));
        };
        let brief = change_start_rs::port::brief_line(words.clone(), json!([]), json!(parent))?;
        let engine = change_start_rs::port::delivered_engine_of(run.final_result.clone())?;
        let fields = change_start_rs::port::change_fields(
            Value::Object(run.payload.clone()),
            json!(job_text),
            None,
            json!(brief),
            Some(notes.clone()),
            Some(json!(engine)),
        )?;
        build(fields)
    })();
    let payload = match made {
        Ok(payload) => payload,
        Err(e) => {
            // (raised before the commit: nothing kept; a ValueError - the contract's own - is the press refused with
            // its words, any other error the press failed)
            tx.rollback().await.map_err(col)?;
            // (the port names the contract's class by its module path: its last part is the class)
            let (class, rest) = e.split_once(": ").unwrap_or(("", &e));
            let class = class.rsplit('.').next().unwrap_or(class);
            return Ok(Started::Refused(
                if matches!(class, "ValueError" | "DispatchContractError") {
                    not_started(rest)?
                } else {
                    failed("")?
                },
            ));
        }
    };
    tx.commit().await.map_err(col)?;
    if let Err(e) = dispatch(job_id, &payload, &sid_text).await {
        eprintln!("card press: the change run {job_text} was not queued - session={sid_text}: {e}");
        if let Err(rec) =
            press_start::mark_launch_failed(job_id, &press_start::python_error(&e)).await
        {
            eprintln!("card press: the launch failure of {job_text} was not recorded: {rec}");
        }
        return Ok(Started::Refused(not_started(NOT_QUEUED)?));
    }
    keep_started(
        sid,
        &p.owner_id,
        &n.line,
        &job_text,
        Some(("change_of", &n.of_job)),
    )
    .await;
    Ok(Started::What(
        json!({"reply": n.line, "job_id": job_text, "change_of": n.of_job}),
    ))
}

/// `_change_request` / `_second_look` from the claim on, `dispatch_or_record_failure`, then `_answered`'s turn kept.
async fn start_older(sid: uuid::Uuid, p: &Principal, o: Older) -> R<Started> {
    let sid_text = sid.hyphenated().to_string();
    let mut tx = pool()?.begin().await.map_err(col)?;
    // `dispute_operation.claim`: the operation's lock, then a child it made already
    sqlx::query("SELECT pg_advisory_xact_lock(hashtext($1))")
        .bind(&o.key)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    let replay: Option<(uuid::Uuid, Option<String>)> = sqlx::query_as(
        "SELECT simulation_jobs.id, simulation_jobs.pipeline_dispatch_state FROM simulation_jobs \
         WHERE simulation_jobs.dispute_operation_key = $1 AND simulation_jobs.owner_id = $2",
    )
    .bind(&o.key)
    .bind(&p.owner_id)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    if let Some((child, state)) = replay {
        tx.rollback().await.map_err(col)?;
        if state.as_deref() == Some("launch_failed") {
            return Ok(Started::Refused(failed(DISPATCH_FAILED)?));
        }
        let child = child.hyphenated().to_string();
        return Ok(Started::What(
            answered(sid, p, &o, &o.replayed, &child).await,
        ));
    }
    let plan = match press_start::admit_runs(&mut tx, &p.owner_id, &p.organization_id, 1).await? {
        Ok(plan) => plan,
        Err(words) => {
            tx.rollback().await.map_err(col)?;
            return Ok(Started::Refused(failed(&words)?));
        }
    };
    if let Some(words) = press_start::quota_refusal(&mut tx, &p.owner_id, &plan).await? {
        tx.rollback().await.map_err(col)?;
        return Ok(Started::Refused(failed(&words)?));
    }
    let job_id = uuid::Uuid::new_v4();
    let job_text = job_id.hyphenated().to_string();
    insert_job(
        &mut tx,
        job_id,
        &p.owner_id,
        &p.organization_id,
        &o.run,
        Some(&o.key),
    )
    .await?;
    let payload = if o.change {
        // the change's note and brief from the words (`request_notes` with no mark: one note), made before the commit
        let cut: String = o.comment.chars().take(2000).collect();
        let made = (|| -> R<Value> {
            let note = change_start_rs::port::change_note_at(
                json!(cut),
                json!([]),
                Some(json!(o.of_job)),
                now_iso(),
            )?;
            let brief = change_start_rs::port::brief_line(json!(cut), json!([]), json!(o.of_job))?;
            let engine = change_start_rs::port::delivered_engine_of(o.run.final_result.clone())?;
            let fields = change_start_rs::port::change_fields(
                Value::Object(o.base.clone()),
                json!(job_text),
                None,
                json!(brief),
                Some(json!([note])),
                Some(json!(engine)),
            )?;
            build(fields)
        })();
        match made {
            Ok(payload) => {
                tx.commit().await.map_err(col)?;
                payload
            }
            Err(e) => {
                eprintln!("change request: the child was not made - session={sid_text}: {e}");
                tx.rollback().await.map_err(col)?;
                return Ok(Started::Refused(failed("")?));
            }
        }
    } else {
        tx.commit().await.map_err(col)?;
        // `_dispute`: the request's identity with its asks (none), and on a rebuild the tied marks (none)
        let mut dispute = json!({"of_job_id": o.of_job, "mode": o.mode,
                                  "comment": o.comment.chars().take(2000).collect::<String>(), "flags": [],
                                  "asks": []});
        if o.mode == "rebuild" {
            dispute["marks"] = json!([]);
        }
        let made = (|| -> R<Value> {
            let brief = change_start_rs::port::amended_brief_of(
                o.review_brief.clone(),
                o.mode.to_owned(),
                json!(o.comment),
            )?;
            let fields = change_start_rs::port::review_fields(
                Value::Object(o.base.clone()),
                json!(job_text),
                dispute,
                json!(brief),
            )?;
            build(fields)
        })();
        match made {
            Ok(payload) => payload,
            // (raised after the commit, inside the dispatch's `try`: the child stays as made)
            Err(e) => {
                eprintln!("dispute: the payload was not made - child={job_text}: {e}");
                return Ok(Started::Refused(failed(DISPATCH_FAILED)?));
            }
        }
    };
    if let Err(e) = dispatch(job_id, &payload, &sid_text).await {
        eprintln!(
            "dispute dispatch failed - parent={} child={job_text} operation={}",
            o.of_job,
            o.key.chars().take(16).collect::<String>()
        );
        if let Err(rec) =
            press_start::mark_launch_failed(job_id, &press_start::python_error(&e)).await
        {
            eprintln!(
                "dispute dispatch failed - could not record launch failure for child={job_text}: {rec}"
            );
        }
        return Ok(Started::Refused(failed(DISPATCH_FAILED)?));
    }
    Ok(Started::What(
        answered(sid, p, &o, &o.reply, &job_text).await,
    ))
}

/// `_answered`: the reply kept in the run's conversation with the child's id (`_keep_in_chat`), then the press's `what`.
async fn answered(sid: uuid::Uuid, p: &Principal, o: &Older, reply: &str, child: &str) -> Value {
    if !o.session_id.is_empty() && !py_compat::strip(reply).is_empty() {
        keep_started(sid, &p.owner_id, reply, child, None).await;
    }
    json!({"reply": reply, "job_id": child, "change_of": o.of_job})
}

/// `message.keep_change_request(sid, owner, said="", reply=line, job_id=job, also=...)`: under the session's row lock,
/// nothing when the row is gone, another owner's, or already holds a turn of this run; else the line (stripped, no
/// tool's name) appended as the assistant's turn carrying the run (and what `also` adds), and the session pointed at the
/// run. Never fails (logged, as `_say` and `_keep_in_chat` log it).
async fn keep_started(
    sid: uuid::Uuid,
    owner: &str,
    line: &str,
    job: &str,
    also: Option<(&str, &str)>,
) {
    let kept = async {
        let reply = py_compat::strip(line);
        if reply.is_empty() {
            return Ok::<_, String>(());
        }
        let job_id = uuid::Uuid::parse_str(job).map_err(|e| e.to_string())?;
        let mut tx = pool()?.begin().await.map_err(col)?;
        let locked = sqlx::query(
            "SELECT owner_id, messages::text AS messages FROM chat_sessions WHERE chat_sessions.id = $1 FOR UPDATE",
        )
        .bind(sid)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        let Some(r) = locked else { return Ok(()) };
        if r.try_get::<String, _>("owner_id").map_err(col)? != owner {
            return Ok(());
        }
        let raw: Option<String> = r.try_get("messages").map_err(col)?;
        let messages = match raw {
            None => Value::Null,
            Some(raw) => {
                stored_json::loads_for_ports(raw.as_bytes()).ok_or("messages: not JSON")?
            }
        };
        // `any(isinstance(m, dict) and m.get("job_id") == job_id for m in messages or [])`, then
        // `(messages or [])[-2:]` (a dict's slice raises) and `list(s.messages or [])`
        let mut all: Vec<Value> = match messages {
            v if !vocabulary_rs::port::truthy(&v) => Vec::new(),
            Value::Array(a) => {
                if a.iter().any(|m| {
                    stored_json::dict(m).is_some_and(|d| d.get("job_id") == Some(&json!(job)))
                }) {
                    return Ok(());
                }
                a
            }
            Value::Object(_) => return Err("TypeError: unhashable type: 'slice'".into()),
            Value::String(s) => s.chars().map(|c| json!(c.to_string())).collect(),
            _ => return Err("TypeError: the messages are not iterable".into()),
        };
        let said = engine_text_rs::port::without_tool_names(reply.to_owned())?;
        let mut turn = Map::new();
        turn.insert("role".into(), json!("assistant"));
        turn.insert("content".into(), json!(said));
        turn.insert("job_id".into(), json!(job));
        if let Some((k, v)) = also {
            turn.insert(k.into(), json!(v));
        }
        all.push(Value::Object(turn));
        sqlx::query(
            "UPDATE chat_sessions SET messages = $2::jsonb, job_id = $3, updated_at = now() \
             WHERE chat_sessions.id = $1",
        )
        .bind(sid)
        .bind(stored_json::dumps(&stored_json::from_port(Value::Array(
            all,
        ))))
        .bind(job_id)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
        tx.commit().await.map_err(col)
    };
    if let Err(e) = kept.await {
        eprintln!("card press: the press was not kept in the chat - session={sid}: {e}");
    }
}
