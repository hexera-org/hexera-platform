//! The study card's Proceed, started here (application/card_press._start_study -> study_lead.start_first_round): the
//! study read as `study_service.get_study` reads it (the `studies` row and its rounds through the Study model), the
//! lead's own state (`studies/{id}/lead.json`), the refusals of `start_first_round` and `_round` (a study no longer
//! waiting, one of another part, no point, past its budget), then the engine's `start_round`: the press's grant
//! (`start_gate.require_study`), one build number reserved per brief in the ledger (`build_ledger.reserve_build`: its
//! sync, then the new row), each worker's row (study-pool-rs `round_brief`, `round_worker`), the budget taken and the
//! round inserted under the study's row lock (`SqlStudyStore.add_round`), the `study` and `worker` pushes, and the pool
//! given out (`pump`: the claim under `POOL_LOCK`, the fair share `pick`, each worker sent marked, pushed and started
//! on the study queue as `start_study_worker` sends `study_worker_turn`, byte for byte); then the lead's state with
//! the round, the round's card (`round_card` -> `ws_registry.emit_card`: the `card` push, then the `card_emitted`
//! hook, `chat_extras.keep_card`: the card kept loose beside the turn owed), the line said in the conversation
//! (`_say`), the card approved (`CR.started`) and the answer.
//!
//! Python's, foreseen from reads alone before anything is counted, and again before the first write (the press then
//! hands back with nothing written but the claim, the count given back): a launcher other than Celery; a study whose
//! read reaps it (running, or a worker working: `get_study` writes); a study the Study model refuses; a region swarm
//! (its planned trials, `region_swarm.trial_briefs` / `trials_started`); a first round that is not a list of briefs
//! `round_brief` reads, a parent that is no plain int, a lead state whose `rounds` is no list; a pool holding a worker
//! row that is no dict or whose build is no plain int or whose attempt is no plain int (the claim and `_find` read
//! them), or a round the claim's SQL cannot read; and a study id that is not plain printable ASCII (its refusal
//! quotes it with `repr`).
//!
//! The `card_emitted` hook: Python runs it only once the workspace's hooks are loaded in its process
//! (`ws_registry.load_all`, done by the first job end, cancel or study settle a process handles; a fresh API process
//! has none and keeps no loose card). Here the round card is always kept, as a process with its hooks loaded keeps it.
//!
//! A worker the queue refuses (kombu's publish failing after its tries) is recorded as Python records it
//! (`_finish_ledger`, `worker_finished`: the worker failed and pushed, its round and study settled, the pool given out
//! again), except the hooks a settled round or study runs (`study_round_done`, `study_ended`: the lead's wake, Opus's
//! turn), which are Python's and are not run here (said in the log): a broker that cannot be reached is the only way
//! there.

use chrono::{DateTime, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::Session;
use super::press_start::{self, Outcome};
use super::{Pressing, key};
use crate::units::build_ledger_record::contract::{STUDY, shaped};
use crate::{auth, python_api, stored_json};

pub(super) type R<T> = Result<T, String>;

/// `settings/study.STUDY_POOL` (a plain constant there): worker Opus engineers building at once over every study.
const STUDY_POOL: i64 = 16;
/// `settings/study.STUDY_TASK`.
const STUDY_TASK: &str = "worker.tasks.study_worker_turn";
/// `chat_extras.MAX_LOOSE`.
const MAX_LOOSE: usize = 400;
/// `_round`'s refusal of no point.
const NO_POINT: &str = "a round needs at least one point";
/// `start_round`'s refusal when no build number was reserved.
const NONE_STARTED: &str =
    "No build of this round could be started, so nothing is building. Try the round again.";
/// `pump`'s words for a worker the queue did not take.
const NOT_QUEUED: &str = "Its worker could not be started on the study queue.";
/// `study_store._STUDY_COLS`, the JSONB ones read as text.
const STUDY_COLUMNS: &str = "id, session_id::text AS session_id, owner_id, organization_id::text AS organization_id, \
     kind, name, status, aim::text AS aim, limits::text AS limits, vary::text AS vary, worker_mode, plan, \
     budget_builds, used_builds, estimate::text AS estimate, card_numbers::text AS card_numbers, best::text AS best, \
     user_cells, ended_hook, started_at, ended_at, created_at";
/// The JSONB columns of a study.
const JSONB: [&str; 6] = ["aim", "limits", "vary", "estimate", "card_numbers", "best"];

pub(super) fn col(e: sqlx::Error) -> String {
    e.to_string()
}

pub(super) fn pool() -> R<&'static sqlx::PgPool> {
    crate::db::pool().ok_or_else(|| "database settings unreadable".to_owned())
}

/// `study_service._now`: the engine's clock, to the second.
fn stamp() -> String {
    Utc::now().format("%Y-%m-%dT%H:%M:%SZ").to_string()
}

/// `study_store._to_iso`.
fn iso(t: Option<DateTime<Utc>>) -> Value {
    t.map_or(Value::Null, |t| {
        json!(t.format("%Y-%m-%dT%H:%M:%SZ").to_string())
    })
}

/// `study_store._to_dt` of `_to_iso`: a time kept to the second (an ISO string from the dict, a time from the row).
fn to_dt(v: &Value) -> R<Option<DateTime<Utc>>> {
    match v {
        Value::Null => Ok(None),
        Value::String(s) if s.is_empty() => Ok(None),
        Value::String(s) => chrono::NaiveDateTime::parse_from_str(s, "%Y-%m-%dT%H:%M:%SZ")
            .map(|t| Some(t.and_utc()))
            .map_err(|e| format!("ValueError: time data {s:?}: {e}")),
        other => Err(format!("a study time that is no text: {other}")),
    }
}

/// A port's answer as a plain value.
pub(super) fn plain(v: Value) -> Value {
    stored_json::from_port(v)
}

/// `(a, b, ...)` as a port answers a tuple.
pub(super) fn tuple(v: &Value) -> R<Vec<Value>> {
    v.get("$tuple")
        .and_then(Value::as_array)
        .or_else(|| v.as_array())
        .cloned()
        .ok_or_else(|| format!("a port answered {v} for a tuple"))
}

/// A JSON integer that is no bool, as `int` it is.
fn plain_int(v: &Value) -> Option<i64> {
    v.as_i64()
}

/// `str(row.get("ref") or "")` of the card.
pub(super) fn ref_of(row: &Value) -> R<String> {
    match row.get("ref") {
        Some(r) if vocabulary_rs::port::truthy(r) => turn_rs::port::py_str(r),
        _ => Ok(String::new()),
    }
}

/// `provcfg.PIPELINE_BACKEND == "celery"`.
pub(super) fn celery() -> bool {
    python_api::optional_env("PIPELINE_BACKEND", "celery") == "celery"
}

/// `settings/policy.CELL_BUILD_WITHOUT_ASKING`: `int(optional_env(...))`; None when Python would not start with it.
pub(super) fn policy_cells() -> Option<i64> {
    let raw = python_api::optional_env("CELL_BUILD_WITHOUT_ASKING", "20000000");
    let got = turn_rs::port::py_int(&json!(raw)).ok()?;
    i64::try_from(&got).ok()
}

// --------------------------------------------------------------------------------------------------- the rows

/// A `studies` row as `study_store._study_dict` gives it (times as ISO strings, the JSONB values as `json.loads`
/// reads them).
pub(super) async fn study_row(
    conn: &mut sqlx::PgConnection,
    id: &str,
    lock: bool,
) -> R<Option<Map<String, Value>>> {
    let sql = format!(
        "SELECT {STUDY_COLUMNS} FROM studies WHERE studies.id = $1{}",
        if lock { " FOR UPDATE" } else { "" }
    );
    let row = sqlx::query(&sql)
        .bind(id)
        .fetch_optional(&mut *conn)
        .await
        .map_err(col)?;
    row.map(|r| study_dict(&r)).transpose()
}

fn study_dict(r: &sqlx::postgres::PgRow) -> R<Map<String, Value>> {
    let mut d = Map::new();
    let text = |name: &str| -> R<Value> {
        Ok(r.try_get::<Option<String>, _>(name)
            .map_err(col)?
            .map_or(Value::Null, Value::String))
    };
    let jsonb = |name: &str| -> R<Value> {
        match r.try_get::<Option<String>, _>(name).map_err(col)? {
            None => Ok(Value::Null),
            Some(raw) => stored_json::loads_for_ports(raw.as_bytes())
                .ok_or_else(|| format!("study column {name}: not JSON")),
        }
    };
    d.insert("id".into(), text("id")?);
    d.insert("session_id".into(), text("session_id")?);
    d.insert("owner_id".into(), text("owner_id")?);
    d.insert("organization_id".into(), text("organization_id")?);
    d.insert("kind".into(), text("kind")?);
    d.insert("name".into(), text("name")?);
    d.insert("status".into(), text("status")?);
    d.insert("aim".into(), jsonb("aim")?);
    d.insert("limits".into(), jsonb("limits")?);
    d.insert("vary".into(), jsonb("vary")?);
    d.insert("worker_mode".into(), text("worker_mode")?);
    d.insert("plan".into(), text("plan")?);
    d.insert(
        "budget_builds".into(),
        json!(r.try_get::<i32, _>("budget_builds").map_err(col)?),
    );
    d.insert(
        "used_builds".into(),
        json!(r.try_get::<i32, _>("used_builds").map_err(col)?),
    );
    d.insert("estimate".into(), jsonb("estimate")?);
    d.insert("card_numbers".into(), jsonb("card_numbers")?);
    d.insert("best".into(), jsonb("best")?);
    d.insert(
        "user_cells".into(),
        r.try_get::<Option<i64>, _>("user_cells")
            .map_err(col)?
            .map_or(Value::Null, |n| json!(n)),
    );
    d.insert(
        "ended_hook".into(),
        json!(r.try_get::<bool, _>("ended_hook").map_err(col)?),
    );
    for t in ["started_at", "ended_at", "created_at"] {
        d.insert(t.into(), iso(r.try_get(t).map_err(col)?));
    }
    Ok(d)
}

/// The study's rounds as `study_store._round_dict` gives them, by `n`; None when a round's workers are something
/// `list(...)` would read otherwise than a list (Python's).
pub(super) async fn rounds_of(conn: &mut sqlx::PgConnection, id: &str) -> R<Option<Vec<Value>>> {
    let rows = sqlx::query(
        "SELECT study_id, n, why, workers::text AS workers, done_hook FROM study_rounds \
         WHERE study_rounds.study_id = $1 ORDER BY study_rounds.n",
    )
    .bind(id)
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    let mut out = Vec::with_capacity(rows.len());
    for r in &rows {
        let Some(d) = round_dict(r)? else {
            return Ok(None);
        };
        out.push(d);
    }
    Ok(Some(out))
}

fn round_dict(r: &sqlx::postgres::PgRow) -> R<Option<Value>> {
    let raw: Option<String> = r.try_get("workers").map_err(col)?;
    let workers = match raw {
        None => json!([]),
        Some(raw) => match stored_json::loads_for_ports(raw.as_bytes()) {
            Some(Value::Array(ws)) => Value::Array(ws),
            Some(v) if !vocabulary_rs::port::truthy(&v) => json!([]),
            _ => return Ok(None),
        },
    };
    Ok(Some(json!({
        "study_id": r.try_get::<String, _>("study_id").map_err(col)?,
        "n": r.try_get::<i32, _>("n").map_err(col)?,
        "why": r.try_get::<Option<String>, _>("why").map_err(col)?.unwrap_or_default(),
        "workers": workers,
        "done_hook": r.try_get::<bool, _>("done_hook").map_err(col)?,
    })))
}

fn workers(rnd: &Value) -> &[Value] {
    rnd.get("workers")
        .and_then(Value::as_array)
        .map_or(&[], Vec::as_slice)
}

/// `_as_study(st, rounds)` then `dump`: the contract's Study as the push and the API send it.
pub(super) fn study_dump(st: &Map<String, Value>, rounds: &[Value]) -> R<Value> {
    let d = study_pool_rs::port::_study_dict(Value::Object(st.clone()), json!(rounds))?;
    shaped(&plain(d), STUDY, "Study")
}

/// `study_lead.study_meta`: `studies/{id}/lead.json` as a dict, `{}` when it is not there or not one (or not read).
async fn read_meta(id: &str) -> Map<String, Value> {
    read_lead(id).await.unwrap_or_default()
}

/// `read_meta`, None when the state is there but is a document `json.loads` may read otherwise than it is read here.
pub(super) async fn read_lead(id: &str) -> Option<Map<String, Value>> {
    read_state(&format!("studies/{id}/lead.json")).await
}

/// `study_lead._read(key)`: the stored state as a dict, `{}` when it is not there or not one (or not read); None when
/// it is there but is a document `json.loads` may read otherwise than it is read here.
pub(super) async fn read_state(k: &str) -> Option<Map<String, Value>> {
    match crate::storage::exists(k).await {
        Ok(true) => {}
        Ok(false) => return Some(Map::new()),
        Err(e) => {
            eprintln!("study lead: state {k} was not read: {e}");
            return Some(Map::new());
        }
    }
    match crate::storage::get_bytes(k).await {
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(Value::Object(m)) => Some(m),
            Some(_) => Some(Map::new()),
            None => {
                eprintln!("study lead: state {k} was not read: not JSON");
                None
            }
        },
        Err(e) => {
            eprintln!("study lead: state {k} was not read: {e}");
            Some(Map::new())
        }
    }
}

/// `study_lead._write`: `json.dumps(data, default=str)` uploaded as `application/json`.
pub(super) async fn write_json(k: &str, data: &Value) -> R<()> {
    let body = stored_json::dumps(&plain(data.clone()));
    crate::storage::put_bytes(k, body.into_bytes(), "application/json").await
}

// ---------------------------------------------------------------------------------------------- what it starts

/// What the reads before the start came to.
enum Plan {
    /// Python's whole.
    Handover,
    /// Nothing starts: the reason the press answers (already in `not_started_why`'s or `failed_words`' words).
    Refused(Value),
    /// The round to start.
    Start(Box<Start>),
}

/// The round as foreseen.
pub(super) struct Start {
    pub(super) id: String,
    pub(super) session: String,
    pub(super) name: String,
    pub(super) kind: Value,
    pub(super) why: String,
    pub(super) n: i64,
    pub(super) ceiling: i64,
    /// Each brief as `round_brief` read it: (brief, mode, commands, held, engine), and its parent.
    pub(super) briefs: Vec<Brief>,
}

/// A brief as `round_brief` read it: (brief, mode, commands, held, engine), and its parent.
pub(super) type Brief = (Vec<Value>, Option<i64>);

/// Each brief as `study_service.start_round` reads it (`round_brief` under the study's worker mode and cell ceiling);
/// None when one is something it reads otherwise than here, or with an error (Python's: it raises past the
/// reservations made before it), or when its parent is no plain int.
pub(super) fn read_briefs(
    briefs: &[Value],
    worker_mode: &Value,
    ceiling: i64,
) -> R<Option<Vec<Brief>>> {
    let mut out = Vec::with_capacity(briefs.len());
    for b in briefs {
        let Ok(read) = study_pool_rs::port::round_brief(b.clone(), worker_mode.clone(), ceiling)
        else {
            return Ok(None);
        };
        let read = tuple(&read)?;
        let parent = match read.first().and_then(|b| b.get("parent")) {
            None | Some(Value::Null) => None,
            Some(p) => match plain_int(p) {
                Some(p) => Some(p),
                None => return Ok(None),
            },
        };
        if !read.get(1).is_some_and(Value::is_string) {
            return Ok(None);
        }
        out.push((read, parent));
    }
    Ok(Some(out))
}

fn refused_why(why: &str) -> R<Plan> {
    Ok(Plan::Refused(card_view_rs::port::not_started_why(json!(
        why
    ))?))
}

/// Every read the start makes before its first write, in Python's order, decided: started, refused, or Python's.
async fn plan(sid: &str, row: &Value, conn: &mut sqlx::PgConnection) -> R<Plan> {
    if !celery() {
        return Ok(Plan::Handover);
    }
    let reference = ref_of(row)?;
    // (`{study_id!r}` in the refusal; a NUL would fail the database's read)
    if !reference.chars().all(|c| (' '..='~').contains(&c)) {
        return Ok(Plan::Handover);
    }
    // `get_study`: `_require`, its rounds, the reap of a running study, the Study model
    let Some(st) = study_row(conn, &reference, false).await? else {
        return refused_why(&format!(
            "there is no study {} on this part",
            py_compat::repr_str(&reference)
        ));
    };
    let Some(rounds) = rounds_of(conn, &reference).await? else {
        return Ok(Plan::Handover);
    };
    let status = st
        .get("status")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    if status == "running"
        || rounds
            .iter()
            .flat_map(workers)
            .any(|w| !w.is_object() || w.get("state").and_then(Value::as_str) == Some("working"))
    {
        return Ok(Plan::Handover);
    }
    let Ok(study) = study_dump(&st, &rounds) else {
        return Ok(Plan::Handover);
    };
    let id = study
        .get("id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    // (a state, or loose cards, that `json.loads` may read otherwise than they are read here: Python's)
    let Some(meta) = read_lead(&id).await else {
        return Ok(Plan::Handover);
    };
    if let Ok(raw) = crate::storage::get_bytes(&key(sid, "extras/loose.json")).await
        && stored_json::loads_for_ports(&raw).is_none()
    {
        return Ok(Plan::Handover);
    }
    let meta_session = match meta.get("session_id") {
        Some(v) if vocabulary_rs::port::truthy(v) => match turn_rs::port::py_str(v) {
            Ok(s) => s,
            Err(_) => return Ok(Plan::Handover),
        },
        _ => sid.to_owned(),
    };
    if status != "waiting_proceed" || meta_session != sid {
        return refused_why(&format!("the study is {}", status.replace('_', " ")));
    }
    if study.get("kind").and_then(Value::as_str) == Some("region_swarm") {
        return Ok(Plan::Handover);
    }
    let first = match meta.get("first_round") {
        None => Vec::new(),
        Some(Value::Array(items)) => items.clone(),
        Some(v) if !vocabulary_rs::port::truthy(v) => Vec::new(),
        Some(_) => return Ok(Plan::Handover),
    };
    match meta.get("rounds") {
        None | Some(Value::Array(_)) => {}
        Some(_) => return Ok(Plan::Handover),
    }
    // `_round`
    if first.is_empty() {
        return refused_why(NO_POINT);
    }
    let budget = study.get("budget").cloned().unwrap_or_default();
    let builds = budget
        .get("builds")
        .and_then(Value::as_i64)
        .unwrap_or_default();
    let used = budget
        .get("used")
        .and_then(Value::as_i64)
        .unwrap_or_default();
    let left = builds - used;
    let count = i64::try_from(first.len()).map_err(|e| e.to_string())?;
    if count > left {
        return refused_why(&format!(
            "{count} builds would pass the approved budget: {left} of {builds} left. Pick fewer points, or end the study."
        ));
    }
    // `start_round`: the press's grant is for this part's study only (`NotPressed`, said as a start that failed)
    let session = st
        .get("session_id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    if session != sid {
        return Ok(Plan::Refused(card_view_rs::port::failed_words(json!(""))?));
    }
    let ceiling = match st.get("user_cells").and_then(Value::as_i64) {
        Some(n) if n != 0 => n,
        _ => match policy_cells() {
            Some(n) => n,
            None => return Ok(Plan::Handover),
        },
    };
    let worker_mode = st.get("worker_mode").cloned().unwrap_or_default();
    let Some(briefs) = read_briefs(&first, &worker_mode, ceiling)? else {
        return Ok(Plan::Handover);
    };
    if !pool_readable(conn).await {
        return Ok(Plan::Handover);
    }
    let n = i64::try_from(rounds.len()).map_err(|e| e.to_string())? + 1;
    let name = match study.get("name") {
        Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v)?,
        _ => String::new(),
    };
    let why = match study.get("plan") {
        Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v)?,
        _ => String::new(),
    };
    Ok(Plan::Start(Box::new(Start {
        id,
        session,
        name,
        kind: study.get("kind").cloned().unwrap_or_default(),
        why,
        n,
        ceiling,
        briefs,
    })))
}

/// The pool as the claim reads it: every live study's round readable by its SQL, and each worker a dict with a plain
/// int build and attempt (`pick`, the claim's `w.get("build") == build`, `_find` and `attempt_of` read them).
pub(super) async fn pool_readable(conn: &mut sqlx::PgConnection) -> bool {
    let Ok((_, rounds)) = live(conn, false).await else {
        return false;
    };
    rounds.iter().flat_map(workers).all(|w| {
        w.is_object()
            && w.get("build").and_then(plain_int).is_some()
            && w.get("attempt")
                .is_none_or(|a| a.is_null() || plain_int(a).is_some())
    })
}

/// Whether the start is made here, read only (`card_press.rs` foresees it before counting and again under the
/// session's lock).
pub(super) async fn foreseen(
    sid: &str,
    row: &Value,
    _session: &Session,
    conn: &mut sqlx::PgConnection,
) -> R<bool> {
    Ok(!matches!(plan(sid, row, conn).await?, Plan::Handover))
}

/// `_STARTS["study"]` inside the press's grant.
pub(super) async fn start(
    sid: uuid::Uuid,
    sid_text: &str,
    asked: &Pressing,
    p: &auth::Principal,
    _session: &Session,
    row: &Value,
) -> R<Outcome> {
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let got = plan(sid_text, row, &mut conn).await?;
    drop(conn);
    let s = match got {
        Plan::Handover => return Ok(Outcome::Handover),
        Plan::Refused(why) => return Ok(Outcome::Refused(why)),
        Plan::Start(s) => s,
    };
    let builds = match start_round(&s).await? {
        Ok(builds) => builds,
        Err(why) => {
            return Ok(Outcome::Refused(card_view_rs::port::not_started_why(
                json!(why),
            )?));
        }
    };
    lead_round(&s).await?;
    round_card(&s).await;
    let line = card_view_rs::port::study_line(json!(builds.len()))?;
    let line = line.as_str().unwrap_or_default().to_owned();
    super::press_version::say(sid, &p.owner_id, &line).await;
    let study_id = turn_rs::port::py_str(row.get("ref").unwrap_or(&Value::Null))?;
    let what = json!({"reply": line, "study_id": study_id});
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

/// `study_service.start_round` from the reservations on: the build numbers (Ok), or the engine's refusal (Err).
pub(super) async fn start_round(s: &Start) -> R<Result<Vec<i64>, String>> {
    let mut made: Vec<Value> = Vec::new();
    for (read, parent) in &s.briefs {
        let mode = read[1].as_str().unwrap_or_default();
        let engine = read[4].as_str();
        let number = match reserve(&s.session, *parent, &s.id, s.n, mode, engine).await {
            Ok(n) => n,
            Err(e) => {
                eprintln!(
                    "study {}: a build number was not reserved - this brief is skipped: {e}",
                    s.id
                );
                continue;
            }
        };
        let w = study_pool_rs::port::round_worker(
            read[0].clone(),
            read[1].clone(),
            read[2].clone(),
            read[3].clone(),
            read[4].clone(),
            s.ceiling,
            number,
            stamp(),
        )?;
        made.push(plain(w));
    }
    if made.is_empty() {
        return Ok(Err(NONE_STARTED.to_owned()));
    }
    match add_round(s, &made).await {
        Ok(()) => {}
        Err(e) => {
            for w in &made {
                let build = w.get("build").and_then(Value::as_i64).unwrap_or_default();
                finish_ledger(
                    &s.session,
                    &s.id,
                    build,
                    "not_delivered",
                    "Not started: the study could not take this build into its budget.",
                )
                .await;
            }
            return match e.strip_prefix("StudyError: ") {
                Some(why) => Ok(Err(why.to_owned())),
                None => Err(e),
            };
        }
    }
    let mut conn = pool()?.acquire().await.map_err(col)?;
    if let (Some(st), Some(rounds)) = (
        study_row(&mut conn, &s.id, false).await?,
        rounds_of(&mut conn, &s.id).await?,
    ) {
        drop(conn);
        push_study(&st, &rounds).await;
        for w in &made {
            push_worker(&st, w).await;
        }
    }
    pump().await?;
    Ok(Ok(made
        .iter()
        .filter_map(|w| w.get("build").and_then(Value::as_i64))
        .collect()))
}

/// `build_ledger.reserve_build`: the part's ledger synced, then a new row numbered after the highest ever given, with
/// status "building", in one transaction.
async fn reserve(
    session: &str,
    parent: Option<i64>,
    study_id: &str,
    round: i64,
    mode: &str,
    engine: Option<&str>,
) -> R<i64> {
    let sid = uuid::Uuid::parse_str(session).map_err(|e| e.to_string())?;
    let mut tx = pool()?.begin().await.map_err(col)?;
    let part = sqlx::query(
        "SELECT owner_id, organization_id FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(part) = part else {
        return Err(format!("KeyError: 'no part {session}'"));
    };
    let owner: String = part.try_get("owner_id").map_err(col)?;
    let organization: Option<uuid::Uuid> = part.try_get("organization_id").map_err(col)?;
    let rows = crate::units::build_ledger_record::sync_in(&mut tx, sid)
        .await?
        .ok_or_else(|| format!("KeyError: 'no part {session}'"))?;
    let number = rows.iter().map(|r| r.number).max().unwrap_or(0) + 1;
    let parent_id = parent.and_then(|p| rows.iter().find(|r| r.number == p).map(|r| r.id));
    let engine: String = engine.unwrap_or_default().chars().take(32).collect();
    sqlx::query(
        "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, parent_build_id, study_id, \
         round, status, engine, started_by, worker_mode, started_at, facts, checks, steps, tries, pictures, summary, \
         final) VALUES ($1, $2, $3, $4, $5, NULL, $6, $7, $8, 'building', $9, 'opus', $10, $11, '{}'::jsonb, \
         '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '', false)",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(sid)
    .bind(&owner)
    .bind(organization)
    .bind(i32::try_from(number).map_err(|e| e.to_string())?)
    .bind(parent_id)
    .bind(study_id)
    .bind(i32::try_from(round).map_err(|e| e.to_string())?)
    .bind(&engine)
    .bind(mode)
    .bind(Utc::now())
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(number)
}

/// `SqlStudyStore.update`'s write of a study dict (`_study_values`): every column again, the JSONB values as
/// `json.dumps` writes them (None as JSON null), the times kept to the second, `updated_at` now.
pub(super) async fn write_study(conn: &mut sqlx::PgConnection, d: &Map<String, Value>) -> R<()> {
    let jsonb = |k: &str| stored_json::dumps(&plain(d.get(k).cloned().unwrap_or_default()));
    let text = |k: &str| d.get(k).and_then(Value::as_str).map(str::to_owned);
    let int = |k: &str| d.get(k).and_then(Value::as_i64);
    let org = match d.get("organization_id") {
        Some(Value::String(s)) if !s.is_empty() => {
            Some(uuid::Uuid::parse_str(s).map_err(|e| e.to_string())?)
        }
        _ => None,
    };
    let created = to_dt(d.get("created_at").unwrap_or(&Value::Null))?;
    sqlx::query(
        "UPDATE studies SET session_id = $2::uuid, owner_id = $3, organization_id = $4, kind = $5, name = $6, \
         status = $7, aim = $8::jsonb, limits = $9::jsonb, vary = $10::jsonb, worker_mode = $11, plan = $12, \
         budget_builds = $13, used_builds = $14, estimate = $15::jsonb, card_numbers = $16::jsonb, best = $17::jsonb, \
         user_cells = $18, ended_hook = $19, started_at = $20, ended_at = $21, created_at = COALESCE($22, created_at), \
         updated_at = $23 WHERE studies.id = $1",
    )
    .bind(text("id"))
    .bind(text("session_id"))
    .bind(text("owner_id"))
    .bind(org)
    .bind(text("kind"))
    .bind(text("name"))
    .bind(text("status"))
    .bind(jsonb(JSONB[0]))
    .bind(jsonb(JSONB[1]))
    .bind(jsonb(JSONB[2]))
    .bind(text("worker_mode"))
    .bind(text("plan"))
    .bind(int("budget_builds").map(i32::try_from).transpose().map_err(|e| e.to_string())?)
    .bind(int("used_builds").map(i32::try_from).transpose().map_err(|e| e.to_string())?)
    .bind(jsonb(JSONB[3]))
    .bind(jsonb(JSONB[4]))
    .bind(jsonb(JSONB[5]))
    .bind(int("user_cells"))
    .bind(d.get("ended_hook").and_then(Value::as_bool))
    .bind(to_dt(d.get("started_at").unwrap_or(&Value::Null))?)
    .bind(to_dt(d.get("ended_at").unwrap_or(&Value::Null))?)
    .bind(created)
    .bind(Utc::now())
    .execute(&mut *conn)
    .await
    .map_err(col)?;
    Ok(())
}

/// `SqlStudyStore.add_round` with `start_round`'s `take_budget`: under the study's row lock, the builds taken from
/// its budget (a waiting study starts running), the row written again and the round inserted.
async fn add_round(s: &Start, made: &[Value]) -> R<()> {
    let mut tx = pool()?.begin().await.map_err(col)?;
    let mut d = study_row(&mut tx, &s.id, true)
        .await?
        .ok_or("TypeError: 'NoneType' object is not subscriptable")?;
    let budget = d
        .get("budget_builds")
        .and_then(Value::as_i64)
        .unwrap_or_default();
    let used = d
        .get("used_builds")
        .and_then(Value::as_i64)
        .unwrap_or_default()
        + i64::try_from(made.len()).map_err(|e| e.to_string())?;
    if used > budget {
        return Err(format!(
            "StudyError: The budget of {budget} builds is used, so no more builds start."
        ));
    }
    d.insert("used_builds".into(), json!(used));
    if d.get("status").and_then(Value::as_str) == Some("waiting_proceed") {
        d.insert("status".into(), json!("running"));
    }
    if !d.get("started_at").is_some_and(vocabulary_rs::port::truthy) {
        d.insert("started_at".into(), json!(stamp()));
    }
    write_study(&mut tx, &d).await?;
    sqlx::query(
        "INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, updated_at) \
         VALUES ($1, $2, $3, $4, $5::jsonb, false, $6)",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(&s.id)
    .bind(i32::try_from(s.n).map_err(|e| e.to_string())?)
    .bind(&s.why)
    .bind(stored_json::dumps(&json!(made)))
    .bind(Utc::now())
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)
}

// --------------------------------------------------------------------------------------------------- the pushes

/// `chat_push.publish_event(session, status, body)`: one message on `chat:{session}:live` (no key prefix), as
/// `json.dumps(event_payload(status, body), default=str)`. Never fails (logged).
async fn publish_event(session: &str, status: &str, body: Value) {
    let got = match chat_push_payloads_rs::port::event_payload(json!(status), body) {
        Ok(Some(got)) => got,
        Ok(None) => {
            return eprintln!(
                "chat push: a {status} event was not sent (a field the socket does not forward) - session={session}"
            );
        }
        Err(e) => return eprintln!("chat push: {status} event not sent - session={session}: {e}"),
    };
    let body = stored_json::dumps(&plain(got));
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
            .arg(format!("chat:{session}:live"))
            .arg(body)
            .query_async::<i64>(&mut conn)
            .await
            .map_err(|e| e.to_string())
    };
    if let Err(e) = sent.await {
        eprintln!("chat push: {status} event not sent - session={session}: {e}");
    }
}

/// `_push_study`: the study through the Study model; a shape it refuses is logged and not pushed.
pub(super) async fn push_study(st: &Map<String, Value>, rounds: &[Value]) {
    let session = st
        .get("session_id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    match study_dump(st, rounds) {
        Ok(study) => publish_event(&session, "study", json!({ "study": study })).await,
        Err(e) => eprintln!(
            "study: the study push was not made - study={}: {e}",
            st.get("id").and_then(Value::as_str).unwrap_or_default()
        ),
    }
}

/// `_push_worker`.
async fn push_worker(st: &Map<String, Value>, w: &Value) {
    let session = st
        .get("session_id")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    let worker = match study_pool_rs::port::public_worker(w.clone()) {
        Ok(worker) => plain(worker),
        Err(e) => return eprintln!("study: a worker push was not made - session={session}: {e}"),
    };
    let id = st.get("id").cloned().unwrap_or_default();
    publish_event(
        &session,
        "worker",
        json!({"study_id": id, "worker": worker}),
    )
    .await;
}

// ------------------------------------------------------------------------------------------------------ the pool

/// The workers `pump` started, as (study, round, build); boxed: a worker the queue refuses pumps again.
type Pumped =
    std::pin::Pin<Box<dyn std::future::Future<Output = R<Vec<(String, i64, i64)>>> + Send>>;

/// `study_store.POOL_LOCK`: `zlib.crc32(b"study_pool") & 0x7FFFFFFF`.
fn pool_lock() -> i64 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for b in b"study_pool" {
        crc ^= u32::from(*b);
        for _ in 0..8 {
            crc = if crc & 1 == 1 {
                (crc >> 1) ^ 0xEDB8_8320
            } else {
                crc >> 1
            };
        }
    }
    i64::from(!crc & 0x7FFF_FFFF)
}

/// The claim's reads: the running studies and those with a worker out (by start, then id), and their rounds (locked
/// when `lock`), each with its study's id.
async fn live(conn: &mut sqlx::PgConnection, lock: bool) -> R<(Vec<Value>, Vec<Value>)> {
    let rows = sqlx::query(&format!(
        "SELECT {STUDY_COLUMNS} FROM studies WHERE studies.status = 'running' OR studies.id IN (SELECT study_rounds.study_id \
         FROM study_rounds WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(workers) w WHERE (w->>'dispatched')::boolean \
         AND w->>'state' IN ('waiting', 'working'))) ORDER BY studies.started_at, studies.id"
    ))
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    let active: Vec<Value> = rows
        .iter()
        .map(|r| study_dict(r).map(Value::Object))
        .collect::<R<_>>()?;
    let ids: Vec<String> = active
        .iter()
        .filter_map(|s| s.get("id").and_then(Value::as_str).map(str::to_owned))
        .collect();
    if ids.is_empty() {
        return Ok((active, Vec::new()));
    }
    let rows = sqlx::query(&format!(
        "SELECT study_id, n, why, workers::text AS workers, done_hook FROM study_rounds \
         WHERE study_rounds.study_id = ANY($1){}",
        if lock { " FOR UPDATE" } else { "" }
    ))
    .bind(&ids)
    .fetch_all(&mut *conn)
    .await
    .map_err(col)?;
    let mut rounds = Vec::with_capacity(rows.len());
    for r in &rows {
        rounds.push(round_dict(r)?.ok_or("a round's workers are no list")?);
    }
    Ok((active, rounds))
}

/// `study_service.pump`: the free places given to waiting workers (`SqlStudyStore.claim` with `pick`), each pushed and
/// started on the study queue; one the queue refuses is recorded as not delivered.
fn pump() -> Pumped {
    Box::pin(async move {
        let when = stamp();
        let chosen = claim(&when).await?;
        for (sid, n, build) in &chosen {
            let mut conn = pool()?.acquire().await.map_err(col)?;
            let st = study_row(&mut conn, sid, false).await?;
            let rnd = match &st {
                Some(_) => rounds_of(&mut conn, sid)
                    .await?
                    .unwrap_or_default()
                    .into_iter()
                    .find(|r| r.get("n").and_then(Value::as_i64) == Some(*n)),
                None => None,
            };
            drop(conn);
            let w = match &rnd {
                Some(r) if vocabulary_rs::port::truthy(r) => {
                    study_pool_rs::port::_find(r.clone(), *build)?.map(plain)
                }
                _ => None,
            };
            if let (Some(st), Some(w)) = (&st, &w) {
                push_worker(st, w).await;
            }
            let attempt = study_pool_rs::port::attempt_of(w.clone().unwrap_or_else(|| json!({})));
            let started = match attempt {
                Ok(attempt) => match attempt.as_i64() {
                    Some(attempt) => start_worker(sid, *build, attempt).await,
                    None => Err(format!("an attempt past i64: {attempt}")),
                },
                Err(e) => Err(e),
            };
            if let Err(e) = started {
                eprintln!("study {sid}: worker for build #{build} was not started: {e}");
                if let Some(st) = &st {
                    let session = st
                        .get("session_id")
                        .and_then(Value::as_str)
                        .unwrap_or_default();
                    finish_ledger(
                        session,
                        sid,
                        *build,
                        "not_delivered",
                        &format!("Not delivered: {NOT_QUEUED}"),
                    )
                    .await;
                }
                worker_failed(sid, *build, NOT_QUEUED).await?;
            }
        }
        Ok(chosen)
    })
}

/// `SqlStudyStore.claim(lambda a, r: pick(a, r, _pool()), mark)`: under the pool's advisory lock, the fair share
/// picked and each chosen worker marked sent.
async fn claim(when: &str) -> R<Vec<(String, i64, i64)>> {
    let mut tx = pool()?.begin().await.map_err(col)?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)")
        .bind(pool_lock())
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    let (active, mut rounds) = live(&mut tx, true).await?;
    let picked = study_pool_rs::port::pick(json!(active), json!(rounds), STUDY_POOL)?;
    let mut chosen = Vec::new();
    for c in picked.into_iter().map(plain) {
        let c = tuple(&c)?;
        let (Some(sid), Some(n), Some(build)) = (
            c.first().and_then(Value::as_str),
            c.get(1).and_then(Value::as_i64),
            c.get(2).and_then(Value::as_i64),
        ) else {
            return Err(format!("pick answered {c:?}"));
        };
        chosen.push((sid.to_owned(), n, build));
    }
    let mut touched: Vec<usize> = Vec::new();
    for (sid, n, build) in &chosen {
        let i = rounds
            .iter()
            .position(|r| {
                r.get("study_id").and_then(Value::as_str) == Some(sid.as_str())
                    && r.get("n").and_then(Value::as_i64) == Some(*n)
            })
            .ok_or("StopIteration")?;
        let mut ws: Vec<Value> = workers(&rounds[i]).to_vec();
        for w in &mut ws {
            if turn_rs::port::equal(w.get("build").unwrap_or(&Value::Null), &json!(build)) {
                *w = plain(study_pool_rs::port::marked(w.clone(), when.to_owned())?);
            }
        }
        rounds[i]["workers"] = Value::Array(ws);
        if !touched.contains(&i) {
            touched.push(i);
        }
    }
    for i in touched {
        let r = &rounds[i];
        sqlx::query("UPDATE study_rounds SET workers = $3::jsonb, updated_at = $4 WHERE study_rounds.study_id = $1 AND study_rounds.n = $2")
            .bind(r.get("study_id").and_then(Value::as_str))
            .bind(r.get("n").and_then(Value::as_i64).map(i32::try_from).transpose().map_err(|e| e.to_string())?)
            .bind(stored_json::dumps(&plain(r.get("workers").cloned().unwrap_or_default())))
            .bind(Utc::now())
            .execute(&mut *tx)
            .await
            .map_err(col)?;
    }
    tx.commit().await.map_err(col)?;
    Ok(chosen)
}

/// `celery.start_study_worker`: `study_worker_turn.apply_async(kwargs={study_id, build, attempt},
/// task_id="study-{study_id}-b{build}[-a{attempt}]", queue=STUDY_QUEUE)`.
async fn start_worker(sid: &str, build: i64, attempt: i64) -> R<()> {
    let tail = if attempt > 1 {
        format!("-a{attempt}")
    } else {
        String::new()
    };
    let mut kwargs = Map::new();
    kwargs.insert("study_id".into(), json!(sid));
    kwargs.insert("build".into(), json!(build));
    kwargs.insert("attempt".into(), json!(attempt));
    crate::queue::apply_async(crate::queue::Send {
        task: STUDY_TASK,
        args: vec![],
        kwargs,
        task_id: Some(format!("study-{sid}-b{build}{tail}")),
        soft_time_limit: None,
        time_limit: None,
        countdown: None,
    })
    .await
    .map(|_| ())
}

/// `study_service._finish_ledger` -> `build_ledger.finish_build(status, summary)`: under the part's ledger lock, the
/// build ended (its end now, final). Never fails (logged).
async fn finish_ledger(session: &str, study_id: &str, build: i64, status: &str, summary: &str) {
    let done = async {
        let sid = uuid::Uuid::parse_str(session).map_err(|e| e.to_string())?;
        let mut tx = pool()?.begin().await.map_err(col)?;
        sqlx::query("SELECT pg_advisory_xact_lock($1)")
            .bind(crate::units::build_ledger_record::lock_key(sid))
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        let changed = sqlx::query(
            "UPDATE part_builds SET status = $3, summary = $4, ended_at = COALESCE(ended_at, $5), final = true, \
             updated_at = now() WHERE part_builds.session_id = $1 AND part_builds.number = $2",
        )
        .bind(sid)
        .bind(i32::try_from(build).map_err(|e| e.to_string())?)
        .bind(status)
        .bind(summary)
        .bind(Utc::now())
        .execute(&mut *tx)
        .await
        .map_err(col)?;
        if changed.rows_affected() == 0 {
            return Err(format!("KeyError: 'part {session} has no build #{build}'"));
        }
        tx.commit().await.map_err(col)
    };
    if let Err(e) = done.await {
        eprintln!("study {study_id}: build #{build} was not finished in the ledger: {e}");
    }
}

/// `study_service.worker_finished(ok=False, status="not_delivered", reason=words)`: the worker failed and pushed, its
/// round settled (`done_hook`, the study pushed), its study settled (`ended_hook`), the pool given out again. The hooks
/// a settled round or study runs (`study_round_done`, `study_ended`: the lead's wake) are Python's: logged, not run.
async fn worker_failed(sid: &str, build: i64, words: &str) -> R<()> {
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let Some(st) = study_row(&mut conn, sid, false).await? else {
        return Ok(());
    };
    let when = stamp();
    let n = round_of(&mut conn, sid, build).await?;
    drop(conn);
    if let Some(n) = n {
        let got = update_round(sid, n, |r| {
            let mut out = None;
            if let Some(ws) = r.get_mut("workers").and_then(Value::as_array_mut) {
                for w in ws.iter_mut() {
                    if study_pool_rs::port::_find(json!({"workers": [w.clone()]}), build)
                        .is_ok_and(|f| f.is_some())
                    {
                        let state = w.get("state").and_then(Value::as_str).unwrap_or_default();
                        if state != "done" && state != "failed" {
                            let step = match w.get("of") {
                                Some(of) if vocabulary_rs::port::truthy(of) => of.clone(),
                                _ => w.get("step").cloned().unwrap_or_default(),
                            };
                            let doing: String = words.chars().take(240).collect();
                            if let Some(m) = w.as_object_mut() {
                                m.insert("state".into(), json!("failed"));
                                m.insert("status".into(), json!("not_delivered"));
                                m.insert("since".into(), json!(when));
                                m.insert("step".into(), step);
                                m.insert("numbers".into(), json!({}));
                                m.insert("doing".into(), json!(doing));
                                m.insert("reason".into(), json!(words));
                            }
                        }
                        out = Some(w.clone());
                        break;
                    }
                }
            }
            out
        })
        .await?;
        if let Some(w) = got.flatten() {
            let mut conn = pool()?.acquire().await.map_err(col)?;
            if let Some(st) = study_row(&mut conn, sid, false).await? {
                drop(conn);
                push_worker(&st, &w).await;
            }
        }
        // `_settle_round`
        let mut conn = pool()?.acquire().await.map_err(col)?;
        let settled_n = round_of(&mut conn, sid, build).await?;
        drop(conn);
        if let Some(n) = settled_n {
            let fire = update_round(sid, n, |r| {
                let settled = workers(r).iter().all(|w| {
                    matches!(
                        w.get("state").and_then(Value::as_str),
                        Some("done" | "failed")
                    )
                });
                if settled && !r.get("done_hook").is_some_and(vocabulary_rs::port::truthy) {
                    r["done_hook"] = json!(true);
                    return true;
                }
                false
            })
            .await?;
            if fire == Some(true) {
                let mut conn = pool()?.acquire().await.map_err(col)?;
                if let (Some(st), Some(rounds)) = (
                    study_row(&mut conn, sid, false).await?,
                    rounds_of(&mut conn, sid).await?,
                ) {
                    drop(conn);
                    push_study(&st, &rounds).await;
                }
                eprintln!(
                    "study {sid}: round {n} settled; its study_round_done hook (the lead's wake) is Python's and was not run"
                );
            }
        }
    }
    // `_settle_study`
    let mut conn = pool()?.acquire().await.map_err(col)?;
    let rounds = rounds_of(&mut conn, sid).await?.unwrap_or_default();
    let out = rounds.iter().flat_map(workers).any(|w| {
        let state = w.get("state").and_then(Value::as_str);
        state == Some("working")
            || (state == Some("waiting")
                && w.get("dispatched").is_some_and(vocabulary_rs::port::truthy))
    });
    if !out {
        let mut tx = pool()?.begin().await.map_err(col)?;
        if let Some(mut d) = study_row(&mut tx, sid, true).await? {
            let ended = matches!(
                d.get("status").and_then(Value::as_str),
                Some("ended" | "stopped")
            );
            let fire = ended && !d.get("ended_hook").is_some_and(vocabulary_rs::port::truthy);
            if fire {
                d.insert("ended_hook".into(), json!(true));
            }
            write_study(&mut tx, &d).await?;
            tx.commit().await.map_err(col)?;
            if fire {
                eprintln!("study {sid}: ended; its study_ended hook is Python's and was not run");
            }
        }
    }
    drop(conn);
    let _ = st;
    pump().await?;
    Ok(())
}

/// `_round_of`: the n of the first round holding this build.
async fn round_of(conn: &mut sqlx::PgConnection, sid: &str, build: i64) -> R<Option<i64>> {
    for r in rounds_of(conn, sid).await?.unwrap_or_default() {
        if study_pool_rs::port::_find(r.clone(), build)?.is_some() {
            return Ok(r.get("n").and_then(Value::as_i64));
        }
    }
    Ok(None)
}

/// `SqlStudyStore.update_round`: the round read under its row lock, changed and written (with `updated_at`); None
/// when there is no such round.
async fn update_round<T>(sid: &str, n: i64, change: impl FnOnce(&mut Value) -> T) -> R<Option<T>> {
    let mut tx = pool()?.begin().await.map_err(col)?;
    let row = sqlx::query(
        "SELECT study_id, n, why, workers::text AS workers, done_hook FROM study_rounds \
         WHERE study_rounds.study_id = $1 AND study_rounds.n = $2 FOR UPDATE",
    )
    .bind(sid)
    .bind(i32::try_from(n).map_err(|e| e.to_string())?)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let Some(row) = row else { return Ok(None) };
    let mut d = round_dict(&row)?.ok_or("a round's workers are no list")?;
    let got = change(&mut d);
    sqlx::query(
        "UPDATE study_rounds SET why = $3, workers = $4::jsonb, done_hook = $5, updated_at = $6 \
         WHERE study_rounds.study_id = $1 AND study_rounds.n = $2",
    )
    .bind(sid)
    .bind(i32::try_from(n).map_err(|e| e.to_string())?)
    .bind(d.get("why").and_then(Value::as_str).unwrap_or_default())
    .bind(stored_json::dumps(&plain(
        d.get("workers").cloned().unwrap_or_default(),
    )))
    .bind(d.get("done_hook").is_some_and(vocabulary_rs::port::truthy))
    .bind(Utc::now())
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    Ok(Some(got))
}

// ------------------------------------------------------------------------------------------- the lead's side

/// `_round` after the engine: the lead's state for the study takes the round (a state not there starts as the lead's
/// own: this chat, the study's kind, nothing woken, open).
async fn lead_round(s: &Start) -> R<()> {
    let mut meta = read_meta(&s.id).await;
    if meta.is_empty() {
        meta.insert("session_id".into(), json!(s.session));
        meta.insert("kind".into(), s.kind.clone());
        meta.insert("woken".into(), json!([]));
        meta.insert("closed".into(), json!(false));
    }
    let rounds = meta.entry("rounds").or_insert_with(|| json!([]));
    let Value::Array(list) = rounds else {
        return Err(format!(
            "AttributeError: '{}' object has no attribute 'append'",
            turn_rs::port::dicts::py_type(rounds)
        ));
    };
    list.push(json!(s.n));
    write_json(&format!("studies/{}/lead.json", s.id), &Value::Object(meta)).await
}

/// `round_card` -> `ws_registry.emit_card`: the round's `study` card pushed, then (`card_emitted`) kept loose beside the
/// turn owed (`chat_extras.keep_card`). Never fails (logged).
async fn round_card(s: &Start) {
    let title = match card_rules_rs::port::title(
        if s.kind == json!("family") {
            "family"
        } else {
            "study"
        }
        .into(),
        Some(json!(s.name)),
    ) {
        Ok(Value::String(t)) => t,
        Ok(other) => {
            return eprintln!(
                "study lead: the round card was not sent - study={}: title {other}",
                s.id
            );
        }
        Err(e) => {
            return eprintln!(
                "study lead: the round card was not sent - study={}: {e}",
                s.id
            );
        }
    };
    let count = s.briefs.len();
    let title = format!(
        "{title} · round {} · {count} worker{}",
        s.n,
        if count == 1 { "" } else { "s" }
    );
    // `Card.model_validate(...).model_dump(by_alias=True, mode="json", exclude_unset=True)`
    let card = json!({"kind": "study", "ref": s.id, "title": title, "round": s.n});
    publish_event(&s.session, "card", json!({ "card": card })).await;
    keep_card(&s.session, card).await;
}

/// `chat_extras.keep_card` in a process running no turn of this part: the card kept in `extras/loose.json`, anchored
/// to the turn owed (running: before its reply; done: after it), the newest `MAX_LOOSE`.
async fn keep_card(sid: &str, card: Value) {
    let got = match chat_extras_view_rs::port::clean_card(card) {
        Ok(Value::Null) => return eprintln!("chat extras: not a card, not kept - session={sid}"),
        Ok(got) => plain(got),
        Err(e) => {
            return eprintln!("ws_registry: the card_emitted hook failed - session={sid}: {e}");
        }
    };
    let owed = match crate::units::engineer_state::owed(sid).await {
        Ok(o) => o,
        Err(e) => {
            return eprintln!("ws_registry: the card_emitted hook failed - session={sid}: {e}");
        }
    };
    let owed = if vocabulary_rs::port::truthy(&owed) {
        owed
    } else {
        json!({})
    };
    let text = |k: &str| -> R<String> {
        match owed.get(k) {
            Some(v) if vocabulary_rs::port::truthy(v) => turn_rs::port::py_str(v),
            _ => Ok(String::new()),
        }
    };
    let (Ok(at), Ok(status)) = (text("key"), text("status")) else {
        return eprintln!("ws_registry: the card_emitted hook failed - session={sid}");
    };
    let anchor = json!({"key": at, "running": status == "queued" || status == "thinking"});
    let k = key(sid, "extras/loose.json");
    let mut loose = match crate::storage::get_bytes(&k).await {
        Ok(raw) => match stored_json::loads_for_ports(&raw) {
            Some(Value::Array(items)) => items,
            _ => Vec::new(),
        },
        Err(_) => Vec::new(),
    };
    // (`round(time.time(), 3)`: the nearest of three decimals to the float itself)
    let at: f64 = format!("{:.3}", super::now()).parse().unwrap_or_default();
    loose.push(json!({"card": got, "anchor": anchor, "at": at}));
    let from = loose.len().saturating_sub(MAX_LOOSE);
    if let Err(e) = write_json(&k, &Value::Array(loose.split_off(from))).await {
        eprintln!("chat extras: a loose card was not kept - session={sid}: {e}");
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_pool_lock_is_zlib_s() {
        // zlib.crc32(b"study_pool") & 0x7FFFFFFF, as Python computes it (checked against CPython 3.12)
        assert_eq!(pool_lock() & !0x7FFF_FFFF, 0);
        assert_eq!(stamp().len(), 20);
    }
}
