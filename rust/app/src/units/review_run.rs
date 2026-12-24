//! `POST /api/v1/simulation/{job_id}/review/run` with per-defect review on (`api/v1/repair_review.py` `run_review`):
//! the engineer's "run it" on a parked repair run. It is the same job resumed, not a new one (never admitted or charged
//! again): under the park's row lock the answers are read, an approval of a held repair checks the repair is still in
//! the store (`repair_held.present`: 410 when gone, 503 when the store cannot say), the directives are built (the
//! park's kept operations replayed, each answer's directives, a leave for every waiting change not accepted:
//! review-rerun-rs, gated against `application/review_rerun.py`), the status moves pending_review -> pending (the
//! compare-and-set of two racing runs), the parked execution's lease, execution id, deadline and billed span are reset
//! (`job_repository.review_rerun_reset`), the unanswered items become `unreviewed`, the park closes and the re-run's
//! payload is kept on the job, all in one commit. Then the dispatch (`pipeline_run.dispatch`: the payload checked
//! against the run contract, kept again, the Celery message on `simulation_jobs` as `run_simulation.apply_async` writes
//! it, the submission recorded) and the release mark cleared (`lease.confirm_requeued`). A dispatch that fails puts the
//! job back where the engineer left it (`_compensate`: parked, the park open, the unanswered items open) and answers 503.
//!
//! Python's, foreseen from reads before anything is counted: a launcher other than Celery, a run whose stored JSON
//! (items, the park's kept operations, the dispatch payload) this model does not read exactly or nests past 200 levels,
//! a dispatch payload that is neither a dict nor empty (`dict(...)` of it is Python's), and directives the port refuses
//! (where Python raises). Under the lock, a run that reads so otherwise than foreseen is handed back, the count given
//! back and nothing written, and so is an approval whose held repair the store could not be asked about (minio-py
//! tries a failing store again; this asks once): Python asks it. The whole route runs in its own task, the hand-back
//! included, so a client that goes away does not cut it short; the park's lock is let go (rolled back) before an
//! answer goes out. No model is asked on this route.
//! Checked against Python by rust/tools/check_review_run.sh.

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, SubsecRound, Utc};
use py_compat::truthy;
use review_rerun_rs::port as rerun;
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::auth::{self, Credential};
use crate::{python_api, stored_json};

const UNIT: &str = "review_run";
const NOT_WAITING: &str = "This run is not waiting for a review";
const NO_LONGER: &str = "This run is no longer waiting for a review";
const DELIVERED: &str =
    "This run was delivered; its review is an offer. To apply it, run it again from the chat.";
const NOT_RESUMED: &str =
    "The repair run could not be resumed just now. Your decisions are kept; try again in a moment.";
/// `repair_held.LOST_TEXT`.
const LOST_TEXT: &str = "The repaired part you reviewed is no longer stored, so we can't apply it. Your original \
                         file is unchanged. Run the repair again to get a fresh result to review.";
/// `repair_result.LEAVE_OP`, `REVIEW_ORIGIN`.
const LEAVE_OP: &str = "leave_change";
const REVIEW_ORIGIN: &str = "change_review";
/// `run_simulation`'s time limits (`time_limit`, `soft_time_limit`).
const TIME_LIMITS: (i64, i64) = (90000, 86400);
/// How deep a stored document may nest to be read here.
const DEPTH_MAX: usize = 200;
const OPEN_PARKS: &str = "SELECT repair_review_parks.id FROM repair_review_parks WHERE repair_review_parks.status = 'open'";
const PARK_SQL: &str = "SELECT repair_review_parks.id, repair_review_parks.kept_operations::text AS kept \
     FROM repair_review_parks WHERE repair_review_parks.job_id = $1 AND repair_review_parks.status = 'open' \
     ORDER BY repair_review_parks.created_at DESC LIMIT 1";
const ITEMS_SQL: &str = "SELECT id, state, decision::text AS decision, proposal::text AS proposal, fingerprint, \
     defect_code, origin, decided_at FROM repair_review_items WHERE repair_review_items.job_id = $1 \
     AND repair_review_items.park_id = $2 \
     ORDER BY repair_review_items.group_key, repair_review_items.entity_index, repair_review_items.id";

type R<T> = Result<T, String>;

fn col(e: sqlx::Error) -> String {
    e.to_string()
}

/// `provcfg.PIPELINE_BACKEND == "celery"`.
fn celery() -> bool {
    python_api::optional_env("PIPELINE_BACKEND", "celery") == "celery"
}

/// How deep a JSON text nests (brackets outside strings).
fn depth(text: &str) -> usize {
    let (mut deepest, mut now, mut quoted, mut escaped) = (0, 0usize, false, false);
    for c in text.chars() {
        match (quoted, escaped, c) {
            (true, true, _) => escaped = false,
            (true, false, '\\') => escaped = true,
            (_, false, '"') => quoted = !quoted,
            (false, _, '[' | '{') => {
                now += 1;
                deepest = deepest.max(now);
            }
            (false, _, ']' | '}') => now = now.saturating_sub(1),
            _ => {}
        }
    }
    deepest
}

/// A stored JSON column as `json.loads` reads it for the ports (SQL NULL and JSON null alike are None); Err for one
/// not read here.
fn loaded(raw: Option<String>) -> R<Value> {
    match raw {
        None => Ok(Value::Null),
        Some(t) if depth(&t) > DEPTH_MAX => Err("stored JSON nested too deep".into()),
        Some(t) => stored_json::loads_for_ports(t.as_bytes())
            .ok_or_else(|| "stored JSON not read here".into()),
    }
}

/// One review item of the park, as the route reads it.
struct Item {
    id: uuid::Uuid,
    state: String,
    fingerprint: String,
    origin: String,
    decided_at: Option<DateTime<Utc>>,
    /// The columns the directives read, as review-rerun-rs takes them.
    fields: Value,
}

fn read_item(r: &sqlx::postgres::PgRow) -> R<Item> {
    let id: uuid::Uuid = r.try_get("id").map_err(col)?;
    let state: String = r.try_get("state").map_err(col)?;
    let fingerprint: String = r.try_get("fingerprint").map_err(col)?;
    let origin: String = r.try_get("origin").map_err(col)?;
    let fields = json!({
        "id": id.to_string(), "state": state, "decision": loaded(r.try_get("decision").map_err(col)?)?,
        "proposal": loaded(r.try_get("proposal").map_err(col)?)?, "fingerprint": fingerprint,
        "defect_code": r.try_get::<String, _>("defect_code").map_err(col)?, "origin": origin,
    });
    Ok(Item {
        id,
        state,
        fingerprint,
        origin,
        decided_at: r.try_get("decided_at").map_err(col)?,
        fields,
    })
}

/// The run as read (under the lock or not): the job's columns the route reads, its open park and the park's items.
struct Run {
    status: String,
    started_at: Option<DateTime<Utc>>,
    ended_at: Option<DateTime<Utc>>,
    /// The raw dispatch payload, read when the re-run's payload is made.
    payload: Option<String>,
    park: Option<(uuid::Uuid, Option<String>)>,
    items: Vec<sqlx::postgres::PgRow>,
}

/// What the re-run sends, decided from the reads alone (review-rerun-rs and the route's own lines); Err where Python
/// raises or reads what is not read here.
struct Plan {
    /// Every waiting change accepted: the held repair the approval names (None: no complete reference).
    approval: Option<Option<Value>>,
    directives: Vec<Value>,
    unanswered: Vec<uuid::Uuid>,
    payload: Value,
}

fn plan(payload: Option<&str>, kept: Option<String>, rows: &[sqlx::postgres::PgRow]) -> R<Plan> {
    let items = rows.iter().map(read_item).collect::<R<Vec<_>>>()?;
    let fields = |pick: &dyn Fn(&Item) -> bool| {
        Value::Array(
            items
                .iter()
                .filter(|i| pick(i))
                .map(|i| i.fields.clone())
                .collect(),
        )
    };
    let change = |i: &Item| i.origin == REVIEW_ORIGIN;
    let changes = items.iter().filter(|i| change(i)).count();
    // `_approved_repair_or_410`: an approval only when every waiting change was accepted
    let approving = changes > 0
        && items
            .iter()
            .filter(|i| change(i))
            .all(|i| i.state == "accepted");
    let approval = if approving {
        Some(rerun::held_ref_of(fields(&change))?)
    } else {
        None
    };
    let all = fields(&|_: &Item| true);
    let held = rerun::held_ref_of(all.clone())?;
    let mut decided: Vec<usize> = (0..items.len())
        .filter(|&k| matches!(items[k].state.as_str(), "accepted" | "redirected"))
        .collect();
    decided.sort_by_key(|&k| (items[k].decided_at.is_none(), items[k].decided_at));
    let mut directives = rerun::_replay_directives(loaded(kept)?)?;
    for k in decided {
        directives.extend(rerun::engineer_directives_of(
            i64::try_from(k).map_err(|e| e.to_string())?,
            all.clone(),
        )?);
    }
    for i in items.iter().filter(|i| change(i) && i.state != "accepted") {
        let mut leave = json!({ "op": LEAVE_OP, "targets": [i.fingerprint], "item_id": i.id.to_string(), "source": "engineer" });
        if let Some(held) = &held {
            leave["candidate"] = held.clone();
        }
        directives.push(leave);
    }
    // `{**dict(job.dispatch_payload or {}), "repair_directives": ..., "review_continuation": True}`
    let mut payload = match loaded(payload.map(str::to_owned))? {
        // (a dict of its own that reads like a marker is Python's too)
        Value::Object(m)
            if stored_json::dict(&Value::Object(m.clone())).is_some()
                && !m.contains_key("$object") =>
        {
            m
        }
        v if !truthy(&v) => Map::new(),
        _ => return Err("a dispatch payload that is no dict".into()),
    };
    payload.insert("repair_directives".into(), Value::Array(directives.clone()));
    payload.insert("review_continuation".into(), Value::Bool(true));
    let unanswered = items
        .iter()
        .filter(|i| i.state == "open")
        .map(|i| i.id)
        .collect();
    Ok(Plan {
        approval,
        directives,
        unanswered,
        payload: Value::Object(payload),
    })
}

/// The job (`scope`: the caller's, as `get_for_owner` reads it; None: any, for the foresight), its open park and its
/// items; the park row-locked when `lock`.
async fn read_run(
    conn: &mut sqlx::PgConnection,
    job_id: uuid::Uuid,
    scope: Option<(String, String)>,
    lock: bool,
) -> R<Option<Run>> {
    let columns = "simulation_jobs.status::text AS status, simulation_jobs.started_at, simulation_jobs.ended_at, \
                   simulation_jobs.dispatch_payload::text AS payload FROM simulation_jobs";
    let job = match &scope {
        Some((where_, arg)) => {
            sqlx::query(&format!(
                "SELECT {columns} WHERE simulation_jobs.id = $2::uuid AND {where_}"
            ))
            .bind(arg)
            .bind(job_id)
            .fetch_optional(&mut *conn)
            .await
        }
        None => {
            sqlx::query(&format!("SELECT {columns} WHERE simulation_jobs.id = $1"))
                .bind(job_id)
                .fetch_optional(&mut *conn)
                .await
        }
    }
    .map_err(col)?;
    let Some(job) = job else { return Ok(None) };
    let status: String = job.try_get("status").map_err(col)?;
    let park = if status == "pending_review" {
        let sql = if lock {
            format!("{PARK_SQL} FOR UPDATE")
        } else {
            PARK_SQL.to_owned()
        };
        let row = sqlx::query(&sql)
            .bind(job_id)
            .fetch_optional(&mut *conn)
            .await
            .map_err(col)?;
        match row {
            Some(r) => Some((
                r.try_get("id").map_err(col)?,
                r.try_get("kept").map_err(col)?,
            )),
            None => None,
        }
    } else {
        None
    };
    let items = match &park {
        Some((id, _)) => sqlx::query(ITEMS_SQL)
            .bind(job_id)
            .bind(id)
            .fetch_all(&mut *conn)
            .await
            .map_err(col)?,
        None => Vec::new(),
    };
    Ok(Some(Run {
        status,
        started_at: job.try_get("started_at").map_err(col)?,
        ended_at: job.try_get("ended_at").map_err(col)?,
        payload: job.try_get("payload").map_err(col)?,
        park,
        items,
    }))
}

/// Whether Rust answers this run's re-run whatever the caller turns out to be (a read only: nothing counted).
async fn foreseen(pool: &sqlx::PgPool, job_id: uuid::Uuid) -> bool {
    let Ok(mut conn) = pool.acquire().await else {
        return false;
    };
    match read_run(&mut conn, job_id, None, false).await {
        Ok(None) => true,
        Ok(Some(run)) => match &run.park {
            Some((_, kept)) => plan(run.payload.as_deref(), kept.clone(), &run.items).is_ok(),
            None => true,
        },
        Err(_) => false,
    }
}

/// The route with review on. All of it runs in its own task, the hand-back to Python included: a client that goes
/// away does not stop it half way (uvicorn carries a request that arrived to its end).
pub async fn handle(job_id: uuid::Uuid, req: Request) -> Response {
    match tokio::spawn(answer(job_id, req)).await {
        Ok(res) => res,
        Err(e) => python_api::server_error(UNIT, e),
    }
}

async fn answer(job_id: uuid::Uuid, req: Request) -> Response {
    let Some(pool) = crate::db::pool() else {
        return super::to_python(req).await;
    };
    if !celery() || !foreseen(pool, job_id).await {
        return super::to_python(req).await;
    }
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, usize::MAX).await else {
        return python_api::server_error(UNIT, "the request body could not be read");
    };
    let req = Request::from_parts(parts, axum::body::Body::empty());
    // the buckets counted, and a clone of them for a count given back (exactly the keys `enforce` incremented)
    let counted = crate::rate_limit::plan(&req);
    let to_give_back = counted.clone();
    let (parts, _) = req.into_parts();
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let (p, plan_count) = match auth::resolve_counted(&parts.headers).await {
        (Credential::Resolved(p), plan_count) => (p, plan_count),
        (Credential::Refused(res), _) => return res,
        (Credential::Proxy, _) => return python_api::server_error(UNIT, "unexpected credential"),
    };
    match run(pool, job_id, &p).await {
        Ok(Some((status, body))) => python_api::json_dumps(status, &body),
        Ok(None) => {
            // Python counts it again: the transport's count and a key's plan count given back first
            auth::give_back(to_give_back, plan_count).await;
            super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await
        }
        Err(e) => python_api::server_error(UNIT, e),
    }
}

fn detail(status: StatusCode, text: &str) -> Step {
    Step::Answer(status, json!({ "detail": text }))
}

/// What the locked part of the route came to.
enum Step {
    /// An answer, nothing written (the transaction is rolled back).
    Answer(StatusCode, Value),
    /// Handed back to Python, nothing written.
    Python,
    /// Written: the commit, then the dispatch.
    Commit {
        plan: Plan,
        park: uuid::Uuid,
        released_at: DateTime<Utc>,
    },
}

/// `run_review` after the credential: the answer, or None for a run handed back to Python with nothing written.
async fn run(
    pool: &sqlx::PgPool,
    job_id: uuid::Uuid,
    p: &auth::Principal,
) -> R<Option<(StatusCode, Value)>> {
    let mut tx = pool.begin().await.map_err(col)?;
    let step = locked(&mut tx, job_id, p).await;
    let (plan, park, released_at) = match step {
        Ok(Step::Commit {
            plan,
            park,
            released_at,
        }) => {
            tx.commit().await.map_err(col)?;
            (plan, park, released_at)
        }
        // the park's lock let go before the answer goes out, as `get_db` closes the session first
        other => {
            tx.rollback().await.map_err(col)?;
            return match other? {
                Step::Answer(status, body) => Ok(Some((status, body))),
                _ => Ok(None),
            };
        }
    };
    dispatched(pool, job_id, plan, park, released_at).await
}

/// The route under the park's lock, up to the commit.
async fn locked(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    job_id: uuid::Uuid,
    p: &auth::Principal,
) -> R<Step> {
    let Some(run) = read_run(tx, job_id, Some(super::scope("simulation_jobs", p)), true).await?
    else {
        return Ok(detail(StatusCode::NOT_FOUND, "Job not found"));
    };
    if run.status == "succeeded" {
        return Ok(detail(StatusCode::CONFLICT, DELIVERED));
    }
    let Some((park, kept)) = run.park.clone() else {
        return Ok(detail(StatusCode::CONFLICT, NOT_WAITING));
    };
    let Ok(plan) = plan(run.payload.as_deref(), kept, &run.items) else {
        return Ok(Step::Python);
    };
    // an approval checks the repair it approves is still held BEFORE anything changes
    if let Some(held) = &plan.approval {
        match present(held.as_ref()).await {
            Held::There => {}
            Held::Gone => return Ok(detail(StatusCode::GONE, LOST_TEXT)),
            Held::Refused(e) => {
                eprintln!("review run: the held repair could not be checked ({e})");
                return Ok(detail(StatusCode::SERVICE_UNAVAILABLE, NOT_RESUMED));
            }
            // the store failed: minio-py tries again where this asks once, so Python asks it
            Held::Unsure => return Ok(Step::Python),
        }
    }
    // the status CAS first: of two racing runs only one wins, and only it closes the park
    let moved = sqlx::query(
        "UPDATE simulation_jobs SET status = 'pending', updated_at = $2 WHERE simulation_jobs.id = $1 \
         AND simulation_jobs.status IN ('running', 'pending_review')",
    )
    .bind(job_id)
    .bind(Utc::now())
    .execute(&mut **tx)
    .await
    .map_err(col)?;
    if moved.rows_affected() != 1 {
        return Ok(detail(StatusCode::CONFLICT, NO_LONGER));
    }
    // `review_rerun_reset`: the lease released (its mark left), the execution id and deadline cleared, the billed span
    // moved on by exactly the parked wait
    let released_at = Utc::now().trunc_subsecs(6);
    let started_at = match (run.started_at, run.ended_at) {
        (Some(s), Some(e)) if released_at > e => Some(s + (released_at - e)),
        _ => None,
    };
    sqlx::query(
        "UPDATE simulation_jobs SET active_worker_token = NULL, lease_expires_at = $2, pipeline_execution_id = NULL, \
         pipeline_deadline_at = NULL, ended_at = NULL, started_at = CASE WHEN $3 THEN $4 ELSE started_at END, \
         updated_at = $2 WHERE simulation_jobs.id = $1 AND simulation_jobs.status IN ('pending')",
    )
    .bind(job_id)
    .bind(released_at)
    .bind(started_at.is_some())
    .bind(started_at)
    .execute(&mut **tx)
    .await
    .map_err(col)?;
    for id in &plan.unanswered {
        if !record_unreviewed(tx, *id).await? {
            return Ok(detail(StatusCode::CONFLICT, NO_LONGER));
        }
    }
    sqlx::query(
        "UPDATE repair_review_parks SET status = 'closed', closed_by = 'run', closed_at = $2 \
         WHERE repair_review_parks.id = $1 AND repair_review_parks.status IN ('open')",
    )
    .bind(park)
    .bind(Utc::now())
    .execute(&mut **tx)
    .await
    .map_err(col)?;
    // the re-run's payload is written in this transaction: a reaper relaunch after a crash carries the directives
    set_payload(tx, job_id, &plan.payload).await?;
    Ok(Step::Commit {
        plan,
        park,
        released_at,
    })
}

/// The route after the commit: the dispatch, put back when it fails, and the release mark cleared.
async fn dispatched(
    pool: &sqlx::PgPool,
    job_id: uuid::Uuid,
    plan: Plan,
    park: uuid::Uuid,
    released_at: DateTime<Utc>,
) -> R<Option<(StatusCode, Value)>> {
    // the status flip commits before the dispatch; a failed dispatch is put back instead
    if let Err(e) = dispatch(pool, job_id, &plan.payload).await {
        eprintln!("review re-run of job {job_id} could not be dispatched: {e}");
        if let Err(e) = compensate(pool, job_id, park, &plan.unanswered).await {
            eprintln!("review compensation for job {job_id} failed: {e}");
        }
        return Ok(Some((
            StatusCode::SERVICE_UNAVAILABLE,
            json!({ "detail": NOT_RESUMED }),
        )));
    }
    // the launcher took it: the release mark cleared so the reaper does not launch it a second time (best effort)
    let cleared = sqlx::query(
        "UPDATE simulation_jobs SET lease_expires_at = NULL, updated_at = now() WHERE simulation_jobs.id = $1 \
         AND simulation_jobs.status IN ('pending') AND simulation_jobs.active_worker_token IS NULL \
         AND simulation_jobs.lease_expires_at = $2",
    )
    .bind(job_id)
    .bind(released_at)
    .execute(pool)
    .await;
    if let Err(e) = cleared {
        eprintln!("review re-run of job {job_id}: release mark not cleared ({e})");
    }
    let n = plan.directives.len();
    Ok(Some((
        StatusCode::ACCEPTED,
        json!({ "job_id": job_id.to_string(), "status": "pending", "directives": n }),
    )))
}

/// What the store said of the held repair.
enum Held {
    There,
    Gone,
    /// A key the store refuses (`normalize_key`'s StorageError, raised before any request): Python's 503.
    Refused(String),
    /// The store could not be asked.
    Unsure,
}

/// `repair_held.present`: whether both held objects are still in the store (the record's first; the part's only when
/// the record is there).
async fn present(held: Option<&Value>) -> Held {
    let key = |k: &str| {
        held.and_then(|h| h.get(k))
            .and_then(Value::as_str)
            .map(str::to_owned)
    };
    let (Some(record), Some(step)) = (key("record_key"), key("step_key")) else {
        return Held::Gone;
    };
    for k in [record, step] {
        if let Err(e) = crate::storage::normalize_key(&k) {
            return Held::Refused(e);
        }
        match crate::storage::exists(&k).await {
            Ok(true) => {}
            Ok(false) => return Held::Gone,
            Err(_) => return Held::Unsure,
        }
    }
    Held::There
}

/// `record_decision(item, "unreviewed", {"action": "unreviewed"})`: false where the item's park has closed.
async fn record_unreviewed(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    id: uuid::Uuid,
) -> R<bool> {
    let done = sqlx::query(&format!(
        "UPDATE repair_review_items SET state = 'unreviewed', decision = $2::text::jsonb, decided_at = $3 \
         WHERE repair_review_items.id = $1 \
         AND (repair_review_items.park_id IS NULL OR repair_review_items.park_id IN ({OPEN_PARKS}))"
    ))
    .bind(id)
    .bind(stored_json::dumps(&json!({ "action": "unreviewed" })))
    .bind(Utc::now())
    .execute(&mut **tx)
    .await
    .map_err(col)?;
    let exists: Option<uuid::Uuid> = sqlx::query_scalar(
        "SELECT repair_review_items.id FROM repair_review_items WHERE repair_review_items.id = $1",
    )
    .bind(id)
    .fetch_optional(&mut **tx)
    .await
    .map_err(col)?;
    if exists.is_none() {
        return Err(format!("LookupError: no repair review item {id}"));
    }
    Ok(done.rows_affected() > 0)
}

/// `JobRepository.set_dispatch_payload`.
async fn set_payload(conn: &mut sqlx::PgConnection, job_id: uuid::Uuid, payload: &Value) -> R<()> {
    sqlx::query(
        "UPDATE simulation_jobs SET dispatch_payload = $2::text::jsonb, updated_at = now() WHERE simulation_jobs.id = $1",
    )
    .bind(job_id)
    .bind(stored_json::dumps(&stored_json::from_port(payload.clone())))
    .execute(conn)
    .await
    .map_err(col)?;
    Ok(())
}

fn keys(names: &[&str]) -> Value {
    Value::Array(names.iter().map(|n| json!(n)).collect())
}

/// `pipeline_run.dispatch` (the review's own button opens the start gate): the payload validated, kept on the job
/// (committed), the run launched on Celery (`celery.launch`), then the submission recorded (best effort).
async fn dispatch(pool: &sqlx::PgPool, job_id: uuid::Uuid, payload: &Value) -> R<()> {
    use super::super::run_contract as contract;
    let job_text = job_id.to_string();
    let (accepted, required) = (keys(contract::ACCEPTED), keys(contract::REQUIRED));
    let where_ = format!("dispatch job {job_text}");
    dispatch_build_rs::port::validate_with(
        payload.clone(),
        where_,
        accepted.clone(),
        required.clone(),
    )?;
    set_payload(&mut *pool.acquire().await.map_err(col)?, job_id, payload).await?;
    let where_ = format!("celery launch job {job_text}");
    let kwargs =
        dispatch_build_rs::port::to_run_kwargs_with(payload.clone(), where_, accepted, required)?;
    let Value::Object(kwargs) = stored_json::from_port(kwargs) else {
        return Err("the run's kwargs are no dict".into());
    };
    let send = crate::queue::Send {
        task: "worker.tasks.run_simulation",
        args: vec![],
        kwargs,
        task_id: Some(job_text.clone()),
        soft_time_limit: Some(TIME_LIMITS.1),
        time_limit: Some(TIME_LIMITS.0),
        countdown: None,
    };
    crate::queue::apply_async_with(send, &[(contract::HEADER, json!(contract::RUN_CONTRACT))])
        .await?;
    eprintln!("pipeline dispatched via celery - job_id={job_text}");
    let marked = sqlx::query(
        "UPDATE simulation_jobs SET pipeline_dispatch_state = 'submitted', pipeline_backend = $2, \
         pipeline_submitted_at = $3, updated_at = $3 WHERE simulation_jobs.id = $1 AND \
         simulation_jobs.pipeline_submitted_at IS NULL",
    )
    .bind(job_id)
    .bind("celery")
    .bind(Utc::now())
    .execute(pool)
    .await;
    if let Err(e) = marked {
        eprintln!("dispatch: job {job_text} launched but its submission record failed: {e}");
    }
    Ok(())
}

/// `_compensate`: a job whose dispatch failed put back where the engineer left it - parked and decidable - but only the
/// job this route flipped and nothing claimed (`pending`).
async fn compensate(
    pool: &sqlx::PgPool,
    job_id: uuid::Uuid,
    park: uuid::Uuid,
    unanswered: &[uuid::Uuid],
) -> R<()> {
    let mut tx = pool.begin().await.map_err(col)?;
    let now = Utc::now();
    let back = sqlx::query(
        "UPDATE simulation_jobs SET status = 'pending_review', updated_at = $2, ended_at = $2 \
         WHERE simulation_jobs.id = $1 AND simulation_jobs.status IN ('pending')",
    )
    .bind(job_id)
    .bind(now)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    if back.rows_affected() == 1 {
        sqlx::query(
            "UPDATE repair_review_parks SET status = 'open', closed_by = NULL, closed_at = NULL \
             WHERE repair_review_parks.id = $1 AND repair_review_parks.status IN ('closed')",
        )
        .bind(park)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
        if !unanswered.is_empty() {
            sqlx::query(&format!(
                "UPDATE repair_review_items SET state = 'open', decision = 'null'::jsonb, decided_at = NULL \
                 WHERE repair_review_items.id = ANY($1) AND repair_review_items.state = 'unreviewed' \
                 AND repair_review_items.park_id IN ({OPEN_PARKS})"
            ))
            .bind(unanswered)
            .execute(&mut *tx)
            .await
            .map_err(col)?;
        }
    }
    tx.commit().await.map_err(col)
}
