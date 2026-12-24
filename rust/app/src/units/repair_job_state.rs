//! Glue from the front door to `repair-job-state-rs`: the admin repair queue, its throughput, one
//! job, and the operator's writes on it (`api/v1/admin_repair.py` `read_queue`, `read_throughput`,
//! `read_job`, `assign_job`, `decide_job`, and `run_standalone`, with `RepairJobRepository`'s SQL). Cross-tenant: the
//! admin key is the gate.
//!
//! `run_standalone` with `CAD_REPAIR_STANDALONE_JOBS=live`: the goal parsed (repair-goal-rs `parsed_data`, gated
//! against `pipeline/repair_goal.parse`), the job's dispatch payload read, the status compare-and-set to pending and the
//! payload with its goal kept in one commit, then `pipeline_run.dispatch` (units/run_dispatch.rs, the Celery message
//! byte for byte). Python's, foreseen before anything is counted: a launcher other than Celery, a job id only Python
//! parses, a stored payload that is truthy and no dict (or JSON not read here, or holding a value queue.rs's `saferepr`
//! does not write as Celery does: `run_dispatch::celery_writes`); a payload that reads so only after
//! counting (it changed in between) is handed back with the count given back and nothing written.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, Utc};
use repair_job_state_rs::port as rs;
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::billing_service::{Admin, admin_check, admin_refused};
use super::projects::to_python;
use crate::python_api::{self, json as respond};

/// Every `RepairJobStatus` value, in declaration order.
const STATUSES: [&str; 19] = [
    "received",
    "inspecting",
    "awaiting_strategy",
    "repairing",
    "repair_review",
    "meshing",
    "mesh_review",
    "manual_cleanup",
    "retrying",
    "escalated",
    "waiting_customer",
    "customer_blocked",
    "service_failed",
    "delivered",
    "repair_delivered",
    "delivery_disputed",
    "dead_lettered",
    "expired",
    "cancelled",
];

/// `IN_FLIGHT`, `AWAITING_HUMAN` and `BLOCKED` are read through the port, member by member.
const IN_FLIGHT: [&str; 5] = ["received", "inspecting", "repairing", "meshing", "retrying"];

struct Queue {
    status: String,
    operator: String,
    unassigned: bool,
    limit: i64,
    offset: i64,
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if route.starts_with("POST ") {
        return write(route, params, req).await;
    }
    let job = if route == "GET /api/v1/admin/repair/jobs/{job_id}" {
        // `_parse`: uuid.UUID as the stdlib reads it (its refusal is the 404, after the admin check)
        match job_param(&params, &req) {
            Some(id) => Some(id),
            None => return to_python(req).await,
        }
    } else {
        None
    };
    let (queue, req) = if route == "GET /api/v1/admin/repair/queue" {
        let (req, v) = match super::billing_service::admin_values(route, req, &params).await {
            Ok(checked) => checked,
            Err(answer) => return answer,
        };
        let q = Queue {
            status: v.str("status").unwrap_or_default().to_owned(),
            operator: v.str("operator").unwrap_or_default().to_owned(),
            unassigned: v.bool("unassigned"),
            limit: v.int("limit").unwrap_or(50),
            offset: v.int("offset").unwrap_or_default(),
        };
        (Some(q), req)
    } else {
        (None, req)
    };
    let counted = crate::rate_limit::plan(&req);
    let check = admin_check(req.headers());
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    if let Some(refused) = admin_refused(check) {
        return refused;
    }
    let got = match (job, queue) {
        (Some(Some(id)), _) => read_job(id).await,
        (Some(None), _) => Ok(not_found()),
        (None, Some(q)) => read_queue(&q).await,
        (None, None) => throughput()
            .await
            .map(|t| (StatusCode::OK, json!({ "throughput": t }))),
    };
    match got {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("repair_job_state", e),
    }
}

fn iso(t: Option<DateTime<Utc>>) -> Value {
    super::projects::iso(t)
}

/// `admin_repair._job_row`.
fn job_row(r: &sqlx::postgres::PgRow) -> Result<Value, String> {
    let col = |e: sqlx::Error| e.to_string();
    let status: String = r.try_get("status").map_err(col)?;
    let s = json!(status);
    Ok(json!({
        "id": r.try_get::<String, _>("id").map_err(col)?,
        "owner_id": r.try_get::<String, _>("owner_id").map_err(col)?,
        "organization_id": r.try_get::<Option<String>, _>("organization_id").map_err(col)?,
        "status": status,
        "target_engine": r.try_get::<String, _>("target_engine").map_err(col)?,
        "simulation_job_id": r.try_get::<Option<String>, _>("simulation_job_id").map_err(col)?,
        "service_priority": r.try_get::<i32, _>("service_priority").map_err(col)?,
        "repair_status": r.try_get::<String, _>("repair_status").map_err(col)?,
        "current_strategy": r.try_get::<String, _>("current_strategy").map_err(col)?,
        "assigned_operator": r.try_get::<Option<String>, _>("assigned_operator").map_err(col)?,
        "blocked_reason": r.try_get::<Option<String>, _>("blocked_reason").map_err(col)?,
        "awaiting_human": rs::awaits_human(s.clone())?,
        "blocked": rs::is_blocked(s.clone())?,
        "settled": rs::is_terminal(s)?,
        "created_at": iso(r.try_get("created_at").map_err(col)?),
        "updated_at": iso(r.try_get("updated_at").map_err(col)?),
        "assigned_at": iso(r.try_get("assigned_at").map_err(col)?),
    }))
}

/// `admin_repair.read_queue` over `operator_queue`.
async fn read_queue(q: &Queue) -> Result<(StatusCode, Value), String> {
    // `_statuses`: an unknown name is a 422, never silently ignored
    let mut wanted = Vec::new();
    for name in q.status.split(',').map(py_compat::strip) {
        if name.is_empty() {
            continue;
        }
        if !STATUSES.contains(&name) {
            return Ok((
                StatusCode::UNPROCESSABLE_ENTITY,
                json!({ "detail": format!("unknown repair status: {name}") }),
            ));
        }
        wanted.push(name.to_owned());
    }
    let bounded = q.limit.clamp(1, 200);
    let start = q.offset.max(0);
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    // one statement whatever the filter, so every parameter is used: the status filter when
    // there is one, then unassigned-only over a named operator (`elif` in the original)
    let sql = "SELECT cad_repair_jobs.id::text AS id, owner_id, organization_id::text AS organization_id, \
         status::text AS status, target_engine, simulation_job_id::text AS simulation_job_id, \
         service_priority, repair_status, current_strategy, assigned_operator, blocked_reason, \
         created_at, updated_at, assigned_at FROM cad_repair_jobs \
         WHERE (cardinality($1::text[]) = 0 OR cad_repair_jobs.status::text = ANY($1::text[])) \
         AND (NOT $5::bool OR cad_repair_jobs.assigned_operator IS NULL) \
         AND ($5::bool OR $2::text = '' OR cad_repair_jobs.assigned_operator = $2::text) \
         ORDER BY cad_repair_jobs.service_priority ASC, cad_repair_jobs.created_at ASC, cad_repair_jobs.id ASC \
         LIMIT $3 OFFSET $4";
    let rows = sqlx::query(sql)
        .bind(&wanted)
        .bind(&q.operator)
        .bind(bounded + 1)
        .bind(start)
        .bind(q.unassigned)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    let has_more = i64::try_from(rows.len()).unwrap_or(i64::MAX) > bounded;
    let page = &rows[..rows
        .len()
        .min(usize::try_from(bounded).unwrap_or(usize::MAX))];
    let jobs = page.iter().map(job_row).collect::<Result<Vec<_>, _>>()?;
    let returned = jobs.len();
    Ok((
        StatusCode::OK,
        json!({
            "jobs": jobs,
            "page": {
                "offset": start, "limit": bounded, "returned": returned, "has_more": has_more,
                "next_offset": if has_more { json!(start + bounded) } else { Value::Null },
            },
            "filter": {
                "status": wanted, "operator": q.operator, "unassigned": q.unassigned,
                "limit": bounded, "offset": start,
            },
        }),
    ))
}

/// Python's `round(x, n)` for a float: the nearest float to the correctly rounded decimal.
fn round_to(x: f64, places: usize) -> Value {
    let text = format!("{x:.places$}");
    text.parse::<f64>()
        .ok()
        .and_then(serde_json::Number::from_f64)
        .map_or(Value::Null, Value::Number)
}

/// `RepairJobRepository.service_throughput`.
async fn throughput() -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let states = sqlx::query(
        "SELECT cad_repair_jobs.status::text AS status, count(*) AS n FROM cad_repair_jobs GROUP BY cad_repair_jobs.status",
    )
    .fetch_all(pool)
    .await
    .map_err(col)?;
    let mut by_state = Map::new();
    for r in &states {
        let n: i64 = r.try_get("n").map_err(col)?;
        by_state.insert(r.try_get("status").map_err(col)?, json!(n));
    }
    let count = |s: &str| by_state.get(s).and_then(Value::as_i64).unwrap_or(0);
    let delivered = count("delivered");
    let repair_only = count("repair_delivered");
    let total: i64 = by_state.values().filter_map(Value::as_i64).sum();
    let mut awaiting = 0;
    let mut blocked = 0;
    for s in STATUSES {
        if rs::awaits_human(json!(s))? {
            awaiting += count(s);
        }
        if rs::is_blocked(json!(s))? {
            blocked += count(s);
        }
    }
    let in_flight: i64 = IN_FLIGHT.iter().map(|s| count(s)).sum();
    let elapsed = sqlx::query(
        "SELECT count(*) AS n, avg(EXTRACT(epoch FROM cad_repair_jobs.updated_at - cad_repair_jobs.created_at))::float8 AS mean \
         FROM cad_repair_jobs WHERE cad_repair_jobs.status::text IN ('delivered', 'repair_delivered')",
    )
    .fetch_one(pool)
    .await
    .map_err(col)?;
    let mean: Option<f64> = elapsed.try_get("mean").map_err(col)?;
    let attempts = sqlx::query(
        "SELECT count(*) AS n, count(DISTINCT cad_repair_attempts.repair_job_id) AS jobs FROM cad_repair_attempts",
    )
    .fetch_one(pool)
    .await
    .map_err(col)?;
    let decisions = sqlx::query(
        "SELECT count(*) AS n, count(DISTINCT cad_repair_decisions.repair_job_id) AS jobs, \
         coalesce(sum(CASE WHEN (cad_repair_decisions.decision = 'retry') THEN 1 ELSE 0 END), 0)::bigint AS retries \
         FROM cad_repair_decisions",
    )
    .fetch_one(pool)
    .await
    .map_err(col)?;
    let rate = |n: i64| {
        if total == 0 {
            Value::Null
        } else {
            // Python's int / int: a float division, exact for counts below 2**53
            let r = n as f64 / total as f64;
            round_to(r, 4)
        }
    };
    let get = |r: &sqlx::postgres::PgRow, k: &str| -> Result<i64, String> {
        r.try_get::<i64, _>(k).map_err(col)
    };
    Ok(json!({
        "jobs_total": total,
        "by_state": by_state,
        "delivered_with_mesh": delivered,
        "delivered_repair_only": repair_only,
        "mesh_delivery_rate": rate(delivered),
        "any_delivery_rate": rate(delivered + repair_only),
        "blocked_rate": rate(blocked),
        "awaiting_human": awaiting,
        "in_flight": in_flight,
        "blocked": blocked,
        "mean_seconds_to_delivery": mean.map_or(Value::Null, |m| round_to(m, 1)),
        "attempts_total": get(&attempts, "n")?,
        "jobs_with_attempts": get(&attempts, "jobs")?,
        "operator_decisions_total": get(&decisions, "n")?,
        "jobs_touched_by_an_operator": get(&decisions, "jobs")?,
        "retry_decisions": get(&decisions, "retries")?,
    }))
}

/// `admin_repair._DECISIONS`: a decision's name -> the state it moves the job to.
const DECISIONS: [(&str, &str); 13] = [
    ("inspect", "inspecting"),
    ("choose_strategy", "awaiting_strategy"),
    ("repair", "repairing"),
    ("review_repair", "repair_review"),
    ("mesh", "meshing"),
    ("review_mesh", "mesh_review"),
    ("manual_cleanup", "manual_cleanup"),
    ("retry", "retrying"),
    ("escalate", "escalated"),
    ("ask_customer", "waiting_customer"),
    ("block", "customer_blocked"),
    ("deliver", "delivered"),
    ("deliver_repair", "repair_delivered"),
];

const JOB_COLUMNS: &str = "cad_repair_jobs.id::text AS id, owner_id, organization_id::text AS organization_id, \
    status::text AS status, target_engine, simulation_job_id::text AS simulation_job_id, \
    service_priority, repair_status, current_strategy, assigned_operator, blocked_reason, \
    created_at, updated_at, assigned_at";

/// `admin_repair.read_job`: the job, its attempts and decisions, the shadow advice from the latest
/// report, and the decisions the transition table allows from its state.
async fn read_job(id: uuid::Uuid) -> Result<(StatusCode, Value), String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let Some(job) = sqlx::query(&format!(
        "SELECT {JOB_COLUMNS} FROM cad_repair_jobs WHERE cad_repair_jobs.id = $1"
    ))
    .bind(id)
    .fetch_optional(pool)
    .await
    .map_err(col)?
    else {
        return Ok((
            StatusCode::NOT_FOUND,
            json!({ "detail": "repair job not found" }),
        ));
    };
    let attempts = sqlx::query(
        "SELECT attempt_no, mode, profile, tool_version, input_sha256, output_sha256, status, report, caps, \
         measurements, created_at FROM cad_repair_attempts WHERE cad_repair_attempts.repair_job_id = $1 \
         ORDER BY cad_repair_attempts.attempt_no ASC",
    )
    .bind(id)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    let decisions = sqlx::query(DECISIONS_SQL)
        .bind(id)
        .fetch_all(pool)
        .await
        .map_err(col)?;
    let mut attempt_rows = Vec::with_capacity(attempts.len());
    let mut latest_report = json!({});
    for a in &attempts {
        let report: Option<Value> = a.try_get("report").map_err(col)?;
        // `_latest_report`: the most recent attempt's report that is a non-empty dict
        if let Some(Value::Object(m)) = &report
            && !m.is_empty()
        {
            latest_report = Value::Object(m.clone());
        }
        attempt_rows.push(json!({
            "attempt_no": a.try_get::<i32, _>("attempt_no").map_err(col)?,
            "mode": a.try_get::<String, _>("mode").map_err(col)?,
            "profile": a.try_get::<String, _>("profile").map_err(col)?,
            "tool_version": a.try_get::<String, _>("tool_version").map_err(col)?,
            "input_sha256": a.try_get::<String, _>("input_sha256").map_err(col)?,
            "output_sha256": a.try_get::<Option<String>, _>("output_sha256").map_err(col)?,
            "status": a.try_get::<String, _>("status").map_err(col)?,
            "report": report,
            "caps": a.try_get::<Option<Value>, _>("caps").map_err(col)?,
            "measurements": a.try_get::<Option<Value>, _>("measurements").map_err(col)?,
            "created_at": iso(a.try_get("created_at").map_err(col)?),
        }));
    }
    let decision_rows = decisions
        .iter()
        .map(decision_row)
        .collect::<Result<Vec<_>, String>>()?;
    let status: String = job.try_get("status").map_err(col)?;
    let recommendation = triage_rs::port::recommend_dict(
        job.try_get("repair_status").map_err(col)?,
        Some(latest_report),
        job.try_get("target_engine").map_err(col)?,
        None,
        None,
    )?;
    let mut available = Vec::new();
    for (name, target) in DECISIONS {
        if rs::is_legal(json!(status), json!(target))? {
            available.push(name);
        }
    }
    available.sort_unstable();
    Ok((
        StatusCode::OK,
        json!({
            "job": job_row(&job)?,
            "attempts": attempt_rows,
            "decisions": decision_rows,
            "recommendation": recommendation,
            "available_decisions": available,
        }),
    ))
}

/// `RepairJobRepository.decisions_for_job`.
const DECISIONS_SQL: &str = "SELECT decision, from_status, actor, reason, notes, created_at FROM cad_repair_decisions \
     WHERE cad_repair_decisions.repair_job_id = $1 ORDER BY cad_repair_decisions.created_at ASC";

/// `admin_repair._decision_row`.
fn decision_row(d: &sqlx::postgres::PgRow) -> Result<Value, String> {
    let col = |e: sqlx::Error| e.to_string();
    Ok(json!({
        "decision": d.try_get::<String, _>("decision").map_err(col)?,
        "from_status": d.try_get::<String, _>("from_status").map_err(col)?,
        "actor": d.try_get::<String, _>("actor").map_err(col)?,
        "reason": d.try_get::<Option<String>, _>("reason").map_err(col)?,
        "notes": d.try_get::<Option<String>, _>("notes").map_err(col)?,
        "created_at": iso(d.try_get("created_at").map_err(col)?),
    }))
}

/// `admin_repair._NEEDS_REASON`: decisions that stop or refuse a customer's job.
const NEEDS_REASON: [&str; 4] = ["block", "ask_customer", "escalate", "manual_cleanup"];

/// `RepairProfile` values, sorted as `sorted(allowed)` prints them.
const PROFILES: [&str; 3] = ["conservative", "manual_review", "mesh_ready"];

/// The first `n` characters, as Python's `s[:n]` takes them.
fn cut(s: &str, n: usize) -> String {
    s.chars().take(n).collect()
}

/// Whether the body is a `StandaloneIn` whose every field is a value pydantic takes as it is (a
/// string within its length, a JSON number or null); anything else is Python's to answer.
fn read_body(b: &Map<String, Value>) -> bool {
    let text = |name: &str, max: usize| match b.get(name) {
        None => true,
        Some(Value::String(s)) => s.chars().count() <= max,
        Some(_) => false,
    };
    let deviation = matches!(
        b.get("auto_accept_deviation_mm"),
        None | Some(Value::Null | Value::Number(_))
    );
    text("goal", 32) && text("actor", 256) && deviation
}

/// `_parse(job_id)`'s reading of the path's id (`validation::stdlib_uuid`): `Some(None)` its 404, `None` a
/// string only Python judges (non-ASCII, or an escaped path, whose decoding is Python's).
fn job_param(params: &HashMap<String, String>, req: &Request) -> Option<Option<uuid::Uuid>> {
    if req.uri().path().contains('%') {
        return None;
    }
    crate::validation::stdlib_uuid(params.get("job_id")?)
}

/// `POST .../assign` and `/decide`: the body validated as FastAPI validates it (after the admin
/// check), then the job id the handler parses (`_parse`; its refusal is the 404).
async fn validated_write(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    let (req, v) = match super::billing_service::admin_values(route, req, &params).await {
        Ok(checked) => checked,
        Err(answer) => return answer,
    };
    let Some(id) = job_param(&params, &req) else {
        return to_python(req).await;
    };
    let text = |name: &str| v.str(name).unwrap_or_default().to_owned();
    let counted = crate::rate_limit::plan(&req);
    let check = admin_check(req.headers());
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    if let Some(refused) = admin_refused(check) {
        return refused;
    }
    let Some(id) = id else {
        let (status, body) = not_found();
        return respond(status, &body);
    };
    let got = if route.ends_with("/assign") {
        assign(id, &text("operator"), v.bool("claim"), &text("holder")).await
    } else {
        decide(
            id,
            &text("decision"),
            &text("actor"),
            &text("reason"),
            &text("notes"),
            &text("strategy"),
        )
        .await
    };
    match got {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("repair_job_state", e),
    }
}

/// `POST /api/v1/admin/repair/jobs/{job_id}/assign`, `/decide` and `/standalone`.
async fn write(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if !route.ends_with("/standalone") {
        return validated_write(route, params, req).await;
    }
    // with the route off the id is not read: `run_standalone` answers its 409 before `_parse`
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 16 * 1024 * 1024).await else {
        return respond(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let json_body = parts
        .headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    // A body that is not a JSON object is refused before the admin check (FastAPI parses the
    // JSON first); Python answers it, as it does a field pydantic would convert or refuse.
    let object = json_body
        .then(|| serde_json::from_slice::<Value>(&bytes).ok())
        .flatten()
        .and_then(|v| match v {
            Value::Object(m) => Some(m),
            _ => None,
        });
    let Some(object) = object else {
        return to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    };
    let valid = read_body(&object);
    let check = admin_check(&parts.headers);
    // `posture() == "live"`: the re-dispatch
    if valid && python_api::optional_env("CAD_REPAIR_STANDALONE_JOBS", "off") == "live" {
        return match tokio::spawn(standalone(params, parts, bytes, object, check)).await {
            Ok(res) => res,
            Err(e) => python_api::server_error("repair_job_state", e),
        };
    }
    if check == Admin::Allowed && !valid {
        return to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    }
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    // the admin dependency runs before the body's fields are validated
    if let Some(refused) = admin_refused(check) {
        return refused;
    }
    if !valid {
        return python_api::server_error("repair_job_state", "unreachable");
    }
    respond(
        StatusCode::CONFLICT,
        &json!({ "detail": "standalone repair jobs are not enabled in this deployment (CAD_REPAIR_STANDALONE_JOBS)" }),
    )
}

/// The job's stored dispatch payload (`get_dispatch_payload`) as text.
async fn raw_payload(
    conn: &mut sqlx::PgConnection,
    id: uuid::Uuid,
) -> Result<Option<String>, String> {
    let raw: Option<Option<String>> = sqlx::query_scalar(
        "SELECT simulation_jobs.dispatch_payload::text FROM simulation_jobs WHERE simulation_jobs.id = $1",
    )
    .bind(id)
    .fetch_optional(conn)
    .await
    .map_err(|e| e.to_string())?;
    Ok(raw.flatten())
}

/// What the live route comes to, decided before anything is counted.
enum Foreseen {
    /// Python's.
    Python,
    /// An answer: the goal's 422 or the id's 404 (after the admin check).
    Answer(StatusCode, Value),
    /// The re-dispatch of this job, with the goal's state, word and threshold.
    Run(uuid::Uuid, Value, Value, Value),
}

/// `run_standalone`'s reads before the transaction: the goal (`parse`), the id (`_parse`), the payload's shape.
async fn foreseen_standalone(
    params: &HashMap<String, String>,
    uri: &axum::http::Uri,
    object: &Map<String, Value>,
) -> Foreseen {
    if !super::run_dispatch::celery() {
        return Foreseen::Python;
    }
    // `StandaloneIn`: goal defaults to "standalone"; the threshold a float (an int read as one)
    let goal = object
        .get("goal")
        .and_then(Value::as_str)
        .unwrap_or("standalone");
    let deviation = match object.get("auto_accept_deviation_mm") {
        None | Some(Value::Null) => Value::Null,
        // (serde reads the integer `-0` as the float -0.0 where `json.loads` reads 0: a negative zero is Python's)
        Some(n) => match n
            .as_f64()
            .filter(|x| x.is_finite() && !(*x == 0.0 && x.is_sign_negative()))
        {
            Some(x) => Value::from(x),
            None => return Foreseen::Python,
        },
    };
    let request = json!({ "goal": py_compat::strip(goal), "auto_accept_deviation_mm": deviation });
    let asked = match repair_goal_rs::port::parsed_data(request) {
        Ok(asked) => asked,
        Err(e) => {
            return match e.strip_prefix("meshpipeline.pipeline.repair_goal.GoalRequestError: ") {
                Some(text) => {
                    Foreseen::Answer(StatusCode::UNPROCESSABLE_ENTITY, json!({ "detail": text }))
                }
                None => Foreseen::Python,
            };
        }
    };
    // a threshold of -0.0 crosses as its marker
    let plain = |v: &Value| match v.get("$num").and_then(Value::as_str) {
        Some("-0") => Value::from(-0.0_f64),
        _ => v.clone(),
    };
    let mut state = asked["state"].clone();
    state["auto_accept_deviation_mm"] = plain(&state["auto_accept_deviation_mm"]);
    let (word, threshold) = (asked["goal"].clone(), plain(&asked["auto_accept_mm"]));
    if uri.path().contains('%') {
        return Foreseen::Python;
    }
    let id = match params
        .get("job_id")
        .map(|t| crate::validation::stdlib_uuid(t))
    {
        Some(Some(Some(id))) => id,
        Some(Some(None)) => return Foreseen::Answer(not_found().0, not_found().1),
        _ => return Foreseen::Python,
    };
    let Some(pool) = crate::db::pool() else {
        return Foreseen::Python;
    };
    let Ok(mut conn) = pool.acquire().await else {
        return Foreseen::Python;
    };
    match raw_payload(&mut conn, id)
        .await
        .map(|raw| super::run_dispatch::kept_payload(raw.as_deref()))
    {
        Ok(Ok(payload))
            if payload
                .as_ref()
                .is_none_or(|m| super::run_dispatch::celery_writes(&Value::Object(m.clone()))) =>
        {
            Foreseen::Run(id, state, word, threshold)
        }
        _ => Foreseen::Python,
    }
}

/// `run_standalone` with the route live, in its own task (a client that goes away does not cut the writes short).
async fn standalone(
    params: HashMap<String, String>,
    parts: axum::http::request::Parts,
    bytes: axum::body::Bytes,
    object: Map<String, Value>,
    check: Admin,
) -> Response {
    let foreseen = if check == Admin::Allowed {
        foreseen_standalone(&params, &parts.uri, &object).await
    } else {
        // the admin dependency refuses first
        Foreseen::Answer(StatusCode::OK, Value::Null)
    };
    if matches!(foreseen, Foreseen::Python) {
        return to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    }
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    let to_give_back = counted.clone();
    let (parts, _) = req.into_parts();
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    if let Some(refused) = admin_refused(check) {
        return refused;
    }
    let (id, state, word, threshold) = match foreseen {
        Foreseen::Run(id, state, word, threshold) => (id, state, word, threshold),
        Foreseen::Answer(status, body) => return respond(status, &body),
        Foreseen::Python => return python_api::server_error("repair_job_state", "unreachable"),
    };
    let actor = object
        .get("actor")
        .and_then(Value::as_str)
        .unwrap_or_default()
        .to_owned();
    match rerun_standalone(id, state).await {
        Ok(Ok(())) => respond(
            StatusCode::OK,
            &json!({
                "job_id": id.to_string(), "status": "pending", "goal": word,
                "auto_accept_deviation_mm": threshold, "actor": actor,
            }),
        ),
        Ok(Err(Some((status, body)))) => respond(status, &body),
        Ok(Err(None)) => {
            // read otherwise than foreseen: Python counts it again
            crate::rate_limit::refund(to_give_back).await;
            to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await
        }
        Err(e) => python_api::server_error("repair_job_state", e),
    }
}

/// The transaction (payload read, status CAS, payload kept, commit) and the dispatch: `Ok(Err(None))` for a payload
/// that reads as Python's after all (nothing written), `Ok(Err(Some(answer)))` for a refusal.
async fn rerun_standalone(
    id: uuid::Uuid,
    state: Value,
) -> Result<Result<(), Option<(StatusCode, Value)>>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let raw = raw_payload(&mut tx, id).await?;
    let read = super::run_dispatch::kept_payload(raw.as_deref());
    let writes = |p: &Option<Map<String, Value>>| {
        p.as_ref()
            .is_none_or(|m| super::run_dispatch::celery_writes(&Value::Object(m.clone())))
    };
    let Some(payload) = read.ok().filter(writes) else {
        tx.rollback().await.map_err(col)?;
        return Ok(Err(None));
    };
    let Some(mut payload) = payload else {
        tx.rollback().await.map_err(col)?;
        return Ok(Err(Some(conflict(
            "this job carries no dispatch payload, so there is nothing to re-run as a repair job"
                .into(),
        ))));
    };
    payload.insert("repair_goal".into(), state);
    let payload = Value::Object(payload);
    // the status CAS first (`transition(db, jid, JobStatus.pending)`), then the payload, in one commit
    let moved = sqlx::query(
        "UPDATE simulation_jobs SET status = 'pending', updated_at = $2 WHERE simulation_jobs.id = $1 \
         AND simulation_jobs.status IN ('running', 'pending_review')",
    )
    .bind(id)
    .bind(Utc::now())
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    if moved.rows_affected() != 1 {
        tx.rollback().await.map_err(col)?;
        return Ok(Err(Some(conflict(
            "this job cannot be re-run from its current state - re-read it".into(),
        ))));
    }
    sqlx::query(
        "UPDATE simulation_jobs SET dispatch_payload = $2::text::jsonb, updated_at = now() WHERE simulation_jobs.id = $1",
    )
    .bind(id)
    .bind(crate::stored_json::dumps(&crate::stored_json::from_port(payload.clone())))
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    // `start_gate.pressed(OPERATOR)`: the operator's own button; a failing dispatch is Python's 500, the job left
    // pending with its goal
    super::run_dispatch::dispatch(id, &payload).await?;
    Ok(Ok(()))
}

fn not_found() -> (StatusCode, Value) {
    (
        StatusCode::NOT_FOUND,
        json!({ "detail": "repair job not found" }),
    )
}

fn conflict(detail: String) -> (StatusCode, Value) {
    (StatusCode::CONFLICT, json!({ "detail": detail }))
}

/// `RepairJobRepository.operator_job`, inside the caller's transaction.
async fn operator_job(
    db: &mut sqlx::PgConnection,
    id: uuid::Uuid,
) -> Result<Option<sqlx::postgres::PgRow>, String> {
    sqlx::query(&format!(
        "SELECT {JOB_COLUMNS} FROM cad_repair_jobs WHERE cad_repair_jobs.id = $1"
    ))
    .bind(id)
    .fetch_optional(db)
    .await
    .map_err(|e| e.to_string())
}

/// The job as read after the commit (`operator_job` in a new transaction).
async fn job_after(id: uuid::Uuid) -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut db = pool.acquire().await.map_err(|e| e.to_string())?;
    match operator_job(&mut db, id).await? {
        Some(job) => job_row(&job),
        // deleted between the commit and the read: `_job_row(None)` raises
        None => Err("the repair job was gone after the commit".into()),
    }
}

/// `admin_repair.assign_job` over `RepairJobRepository.assign`.
async fn assign(
    id: uuid::Uuid,
    operator: &str,
    claim: bool,
    holder: &str,
) -> Result<(StatusCode, Value), String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let Some(job) = operator_job(&mut tx, id).await? else {
        return Ok(not_found());
    };
    // the holder is read only for a release, and the operator is tested as sent (unstripped)
    let holder = if operator.is_empty() {
        py_compat::strip(holder)
    } else {
        ""
    };
    let claim_only = claim && !operator.is_empty();
    let who = cut(py_compat::strip(operator), 256);
    let took = sqlx::query(
        "UPDATE cad_repair_jobs SET assigned_operator = $2, \
         assigned_at = CASE WHEN $2::varchar IS NULL THEN NULL ELSE now() END, updated_at = now() \
         WHERE cad_repair_jobs.id = $1 AND (NOT $3::bool OR cad_repair_jobs.assigned_operator IS NULL) \
         AND ($4::varchar = '' OR cad_repair_jobs.assigned_operator = $4::varchar) \
         RETURNING cad_repair_jobs.id",
    )
    .bind(id)
    .bind((!who.is_empty()).then_some(who))
    .bind(claim_only)
    .bind(cut(holder, 256))
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    if took.is_none() {
        let held: Option<String> = job.try_get("assigned_operator").map_err(col)?;
        return Ok(conflict(format!(
            "already assigned to {}",
            held.as_deref().unwrap_or("None")
        )));
    }
    tx.commit().await.map_err(col)?;
    Ok((StatusCode::OK, json!({ "job": job_after(id).await? })))
}

/// `admin_repair.decide_job` over `RepairJobRepository.transition` and `record_decision`.
async fn decide(
    id: uuid::Uuid,
    decision: &str,
    actor: &str,
    reason: &str,
    notes: &str,
    strategy: &str,
) -> Result<(StatusCode, Value), String> {
    let unprocessable = |detail: String| {
        (
            StatusCode::UNPROCESSABLE_ENTITY,
            json!({ "detail": detail }),
        )
    };
    let name = py_compat::strip(decision);
    let Some(target) = DECISIONS.iter().find(|(n, _)| *n == name).map(|(_, t)| *t) else {
        return Ok(unprocessable(format!("unknown decision: {name}")));
    };
    let reason = py_compat::strip(reason);
    let needs_reason = NEEDS_REASON.contains(&name);
    if needs_reason && reason.is_empty() {
        return Ok(unprocessable(format!(
            "{name} must state a reason - it stops a customer's job"
        )));
    }
    let strategy = py_compat::strip(strategy);
    if name == "choose_strategy" {
        if !PROFILES.contains(&strategy) {
            let allowed = PROFILES.map(|p| format!("'{p}'")).join(", ");
            return Ok(unprocessable(format!(
                "choose_strategy needs one of [{allowed}]; got {}",
                py_compat::repr_str(strategy)
            )));
        }
    } else if !strategy.is_empty() {
        return Ok(unprocessable(format!("{name} does not take a strategy")));
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let Some(job) = operator_job(&mut tx, id).await? else {
        return Ok(not_found());
    };
    let was: String = job.try_get("status").map_err(col)?;
    // legality first, so the operator hears the move is unavailable before what the job lacks
    if !rs::is_legal(json!(was), json!(target))? {
        return Ok(conflict(format!(
            "{name} is not available from {was} - re-read the job"
        )));
    }
    let owed = match name {
        "deliver" => Some("mesh"),
        "deliver_repair" => Some("repaired geometry"),
        _ => None,
    };
    if let Some(owed) = owed {
        let produced = if name == "deliver" {
            job.try_get::<Option<String>, _>("simulation_job_id")
                .map_err(col)?
                .is_some()
        } else {
            let outputs: Vec<Option<String>> = sqlx::query_scalar(
                "SELECT output_sha256 FROM cad_repair_attempts \
                 WHERE cad_repair_attempts.repair_job_id = $1 ORDER BY cad_repair_attempts.attempt_no ASC",
            )
            .bind(id)
            .fetch_all(&mut *tx)
            .await
            .map_err(col)?;
            outputs
                .iter()
                .any(|o| o.as_deref().is_some_and(|o| !o.is_empty()))
        };
        if !produced {
            return Ok(conflict(format!(
                "{name} claims the customer received {owed}, and this job has none recorded"
            )));
        }
    }
    // the compare-and-set narrowed to the status this operator read; only the fields the
    // decision passes are written (a blocking reason, a chosen strategy)
    let moved = sqlx::query(
        "UPDATE cad_repair_jobs SET status = $2::repairjobstatus, \
         blocked_reason = CASE WHEN $4::bool THEN $3::text ELSE cad_repair_jobs.blocked_reason END, \
         current_strategy = CASE WHEN $6::varchar = '' THEN cad_repair_jobs.current_strategy ELSE $6::varchar END, \
         updated_at = now() \
         WHERE cad_repair_jobs.id = $1 AND cad_repair_jobs.status = $5::repairjobstatus RETURNING cad_repair_jobs.id",
    )
    .bind(id)
    .bind(target)
    .bind(reason)
    .bind(needs_reason)
    .bind(&was)
    .bind(cut(strategy, 32))
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    if moved.is_none() {
        let now: Option<String> = sqlx::query_scalar(
            "SELECT status::text FROM cad_repair_jobs WHERE cad_repair_jobs.id = $1",
        )
        .bind(id)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        let outcome = match now.as_deref() {
            None => return Ok(not_found()),
            Some(s) if s == target => "already_at_target",
            Some(_) => "rejected_current_state",
        };
        return Ok(conflict(format!(
            "{name} could not be applied from {was} - the job moved; re-read it ({outcome})"
        )));
    }
    // `record_decision` refuses an actor that is only whitespace; the transaction rolls back
    let actor = py_compat::strip(actor);
    if actor.is_empty() {
        return Err("actor is required - an unattributed decision is not an audit".into());
    }
    let notes = py_compat::strip(notes);
    sqlx::query(
        "INSERT INTO cad_repair_decisions (id, repair_job_id, decision, from_status, actor, reason, notes) \
         VALUES ($1, $2, $3, $4, $5, $6, $7)",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(id)
    .bind(cut(name, 32))
    .bind(cut(&was, 32))
    .bind(cut(actor, 256))
    .bind((!reason.is_empty()).then_some(reason))
    .bind((!notes.is_empty()).then_some(notes))
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    let decisions = sqlx::query(DECISIONS_SQL)
        .bind(id)
        .fetch_all(pool)
        .await
        .map_err(col)?
        .iter()
        .map(decision_row)
        .collect::<Result<Vec<_>, String>>()?;
    Ok((
        StatusCode::OK,
        json!({ "job": job_after(id).await?, "applied": "applied", "decisions": decisions }),
    ))
}
