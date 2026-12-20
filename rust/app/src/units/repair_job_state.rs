//! Glue from the front door to `repair-job-state-rs`: the admin repair queue and its throughput
//! (`api/v1/admin_repair.py` `read_queue`, `read_throughput`, with `RepairJobRepository`'s
//! `operator_queue` and `service_throughput` as SQL). Cross-tenant: the admin key is the gate.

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

/// The queue's query as FastAPI reads it; `None` for anything this glue does not read exactly
/// like it (Python answers, 422 included).
fn queue_query(req: &Request) -> Option<Queue> {
    let pairs = super::pagination::query_pairs(req.uri().query())?;
    let text = |name: &str| -> Option<String> {
        Some(
            super::pagination::single(&pairs, name)
                .ok()?
                .unwrap_or("")
                .to_owned(),
        )
    };
    let int = |name: &str, default: i64| -> Option<i64> {
        match super::pagination::single(&pairs, name).ok()? {
            None => Some(default),
            Some(v) if !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()) => v.parse().ok(),
            Some(_) => None,
        }
    };
    let unassigned = match super::pagination::single(&pairs, "unassigned").ok()? {
        None | Some("false" | "0") => false,
        Some("true" | "1") => true,
        Some(_) => return None,
    };
    Some(Queue {
        status: text("status")?,
        operator: text("operator")?,
        unassigned,
        limit: int("limit", 50)?,
        offset: int("offset", 0)?,
    })
}

pub async fn handle(route: &str, _params: HashMap<String, String>, req: Request) -> Response {
    let queue = if route == "GET /api/v1/admin/repair/queue" {
        match queue_query(&req) {
            Some(q) => Some(q),
            None => {
                if admin_check(req.headers()) == Admin::Allowed {
                    return to_python(req).await;
                }
                None
            }
        }
    } else {
        None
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
    let got = match queue {
        Some(q) => read_queue(&q).await,
        None => throughput()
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
