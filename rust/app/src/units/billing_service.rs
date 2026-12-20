//! Glue from the front door to `billing-service-rs`: `GET /api/v1/billing/plans` and
//! `GET /api/v1/billing` (`api/v1/billing.py` `read_plans`, `read_subscription`), from the settings
//! `settings/plans.py` and `settings/billing.py` read and the organisation's subscription row; the
//! admin reads and writes beside them; and the routes that reach Stripe (`billing_stripe.rs`, over
//! the gateway in `stripe_gateway.rs`).

use std::collections::HashMap;

use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, Timelike, Utc};
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential};
use crate::original;
use crate::python_api::{self, int_env, json as respond, optional_env};

#[path = "admin_repair_trace.rs"]
mod admin_repair_trace;
#[path = "admin_run_log.rs"]
mod admin_run_log;
#[path = "admin_why.rs"]
mod admin_why;
#[path = "billing_stripe.rs"]
mod billing_stripe;
#[path = "stripe_gateway.rs"]
mod stripe_gateway;

async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => original::proxy(State(o), req).await,
        None => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

/// `plans.limits_for(plan)`: (max_jobs_per_owner, max_concurrent_jobs, rate_limit_per_minute,
/// included_credits), each plan's override over the deployment's defaults.
fn limits_for(plan: &str) -> Result<[i64; 4], String> {
    let base = [
        int_env("MAX_JOBS_PER_OWNER", "5")?,
        int_env("MAX_CONCURRENT_JOBS", "20")?,
        int_env("RATE_LIMIT_PER_MINUTE", "240")?,
        0,
    ];
    let over: [Option<i64>; 4] = match py_compat::strip(plan).to_lowercase().as_str() {
        "starter" => [Some(50), Some(3), None, Some(1_000)],
        "team" => [Some(500), Some(10), Some(600), Some(10_000)],
        "enterprise" => [Some(10_000), Some(50), Some(3_000), Some(100_000)],
        _ => [None; 4],
    };
    Ok([0, 1, 2, 3].map(|i| over[i].unwrap_or(base[i])))
}

/// `billing.enabled()`.
fn billing_enabled() -> bool {
    !py_compat::strip(&optional_env("STRIPE_API_KEY", "")).is_empty()
        && !py_compat::strip(&optional_env("STRIPE_WEBHOOK_SECRET", "")).is_empty()
}

/// `billing.price_for(plan)`: (subscription price, overage price).
fn price_for(plan: &str) -> (String, String) {
    match py_compat::strip(plan).to_lowercase().as_str() {
        "starter" => (
            optional_env("STRIPE_PRICE_STARTER", ""),
            optional_env("STRIPE_PRICE_STARTER_OVERAGE", ""),
        ),
        "team" => (
            optional_env("STRIPE_PRICE_TEAM", ""),
            optional_env("STRIPE_PRICE_TEAM_OVERAGE", ""),
        ),
        _ => (String::new(), String::new()),
    }
}

/// `read_plans`.
fn read_plans() -> Result<Value, String> {
    let mut plans = Vec::new();
    for name in ["starter", "team", "enterprise"] {
        let [jobs, concurrent, rate, credits] = limits_for(name)?;
        let (price, overage) = price_for(name);
        plans.push(json!({
            "name": name, "max_jobs_per_owner": jobs, "max_concurrent_jobs": concurrent,
            "rate_limit_per_minute": rate, "included_credits": credits,
            "purchasable": !price.is_empty(), "overage_billed": !overage.is_empty(),
        }));
    }
    // int(optional_env("EXTRA_CREDITS_AMOUNT", "1000") or "1000"): an empty setting reads as 1000
    let amount = optional_env("EXTRA_CREDITS_AMOUNT", "1000");
    let per_pack = int_env_value(if amount.is_empty() { "1000" } else { &amount })?;
    let extra_price = optional_env("STRIPE_PRICE_EXTRA_CREDITS", "");
    let enabled = billing_enabled();
    Ok(json!({
        "plans": plans,
        "billing_enabled": enabled,
        "extra_credits": {
            "credits_per_pack": per_pack,
            "purchasable": enabled && !py_compat::strip(&extra_price).is_empty() && per_pack > 0,
        },
    }))
}

fn int_env_value(text: &str) -> Result<i64, String> {
    text.trim()
        .replace('_', "")
        .parse::<i64>()
        .map_err(|_| format!("ValueError: invalid literal for int() with base 10: '{text}'"))
}

fn iso(t: DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

/// `read_subscription` (`billing_service.read_subscription`, or `unsubscribed`).
async fn read_subscription(organization_id: &str) -> Result<Value, String> {
    let Ok(org) = uuid::Uuid::parse_str(organization_id) else {
        return billing_service_rs::port::unsubscribed();
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT plan, subscription_status, current_period_end, stripe_customer_id FROM organizations WHERE id = $1",
    )
    .bind(org)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else {
        return billing_service_rs::port::unsubscribed();
    };
    let col = |e: sqlx::Error| e.to_string();
    let plan: String = r.try_get("plan").map_err(col)?;
    let end: Option<DateTime<Utc>> = r.try_get("current_period_end").map_err(col)?;
    let customer: Option<String> = r.try_get("stripe_customer_id").map_err(col)?;
    Ok(json!({
        "plan": plan,
        "status": r.try_get::<String, _>("subscription_status").map_err(col)?,
        "current_period_end": end.map(iso),
        "included_credits": limits_for(&plan)?[3],
        "has_billing_account": customer.is_some_and(|c| !c.is_empty()),
    }))
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    match route {
        "POST /api/v1/webhooks/stripe" => return billing_stripe::webhook(req).await,
        "POST /api/v1/billing/checkout"
        | "POST /api/v1/billing/credits/checkout"
        | "POST /api/v1/billing/plan"
        | "POST /api/v1/billing/portal" => return billing_stripe::customer_route(route, req).await,
        "GET /api/v1/admin/billing/organizations/{organization_id}/invoices"
        | "POST /api/v1/admin/billing/organizations/{organization_id}/invoices"
        | "POST /api/v1/admin/billing/meter/sweep" => {
            return billing_stripe::admin_route(route, params, req).await;
        }
        _ => {}
    }
    if route.starts_with("POST /api/v1/admin/") {
        return admin_write(route, params, req).await;
    }
    if route.starts_with("GET /api/v1/admin/") {
        return admin(route, params, req).await;
    }
    if auth::needs_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let got = if route == "GET /api/v1/billing/plans" {
        read_plans() // no caller dependency on this route
    } else {
        match auth::resolve(&headers).await {
            Credential::Resolved(p) => read_subscription(&p.organization_id).await,
            Credential::Refused(res) => return res,
            Credential::Proxy => Err("unexpected credential".into()),
        }
    };
    match got {
        Ok(body) => respond(StatusCode::OK, &body),
        Err(e) => python_api::server_error("billing_service", e),
    }
}

// ---------------------------------------------------------------------------------------------
// Admin (`api/v1/admin_ops.py`, `api/v1/admin_billing.py`)
// ---------------------------------------------------------------------------------------------

/// What `admin_dep` will answer, decided without its side effect (the audit line), so a caller can
/// decide before counting and refuse after the limiter, as Python's middleware runs first.
#[derive(Clone, Copy, PartialEq, Eq)]
pub(super) enum Admin {
    Allowed,
    NotConfigured,
    Wrong,
}

pub(super) fn admin_check(headers: &axum::http::HeaderMap) -> Admin {
    let configured = optional_env("ADMIN_API_KEY", "");
    let configured = configured.trim();
    if configured.is_empty() {
        return Admin::NotConfigured;
    }
    let given: String = headers
        .get("x-admin-key")
        .map(|v| v.as_bytes().iter().map(|&b| char::from(b)).collect())
        .unwrap_or_default();
    let given =
        given.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    let same = given.len() == configured.len()
        && given
            .bytes()
            .zip(configured.bytes())
            .fold(0u8, |a, (x, y)| a | (x ^ y))
            == 0;
    if same { Admin::Allowed } else { Admin::Wrong }
}

/// `admin_dep`'s refusal: 404 with no admin key configured, 403 with the audit line for a wrong one.
pub(super) fn admin_refused(check: Admin) -> Option<Response> {
    match check {
        Admin::Allowed => None,
        Admin::NotConfigured => Some(respond(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "not found" }),
        )),
        Admin::Wrong => {
            crate::audit::record_outcome(
                "admin.authenticate",
                "refused",
                "admin",
                "",
                "",
                &json!({}),
            );
            Some(respond(
                StatusCode::FORBIDDEN,
                &json!({ "detail": "admin credential required" }),
            ))
        }
    }
}

/// One integer query parameter as FastAPI reads it: `Ok(default)` when absent, `Err` (Python
/// answers) when it is anything but plain digits with an optional minus.
fn int_query(req: &Request, name: &str, default: i64) -> Result<i64, ()> {
    let Some(pairs) = super::pagination::query_pairs(req.uri().query()) else {
        return Err(());
    };
    match super::pagination::single(&pairs, name)? {
        None => Ok(default),
        Some(v) => {
            let digits = v.strip_prefix('-').unwrap_or(v);
            if digits.is_empty() || !digits.bytes().all(|b| b.is_ascii_digit()) {
                return Err(());
            }
            v.parse().map_err(|_| ())
        }
    }
}

async fn admin(route: &str, _params: HashMap<String, String>, req: Request) -> Response {
    let limit = match route {
        "GET /api/v1/admin/ops/activity" => int_query(&req, "limit", 50),
        "GET /api/v1/admin/ops/organizations" => int_query(&req, "limit", 250),
        "GET /api/v1/admin/billing/organizations" => int_query(&req, "limit", 100),
        "GET /api/v1/admin/billing/organizations/{organization_id}/ledger" => {
            int_query(&req, "limit", 50)
        }
        "GET /api/v1/admin/billing/usage" => int_query(&req, "months", 6),
        // `_parse_job`: uuid.UUID reads other spellings too; Python answers those
        "GET /api/v1/admin/ops/jobs/{job_id}/why"
        | "GET /api/v1/admin/ops/jobs/{job_id}/repair-trace" => {
            if super::projects::canonical_param(&_params, "job_id").is_some() {
                Ok(0)
            } else {
                Err(())
            }
        }
        // `after` here; `limit` is read below the same way
        "GET /api/v1/admin/ops/jobs/{job_id}/run-log" => {
            match (
                super::projects::canonical_param(&_params, "job_id"),
                int_query(&req, "limit", 500),
            ) {
                (Some(_), Ok(_)) => int_query(&req, "after", 0),
                _ => Err(()),
            }
        }
        "GET /api/v1/admin/billing/plans"
        | "GET /api/v1/admin/ops/organizations/{organization_id}"
        | "GET /api/v1/admin/billing/organizations/{organization_id}" => Ok::<i64, ()>(0),
        _ => return to_python(req).await,
    };
    let run_log_limit = int_query(&req, "limit", 500).ok();
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    let limit_known = limit.is_ok();
    // admin_dep runs before the query is validated: a refusal wins over a bad `limit`
    let check = admin_check(&headers);
    if check == Admin::Allowed && !limit_known {
        return to_python(req).await;
    }
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    if let Some(refused) = admin_refused(check) {
        return refused;
    }
    let n = limit.unwrap_or(0);
    let got = match route {
        "GET /api/v1/admin/ops/organizations" => list_organizations(n).await,
        "GET /api/v1/admin/billing/organizations" => billing_organizations(n).await,
        "GET /api/v1/admin/billing/plans" => read_plans(),
        "GET /api/v1/admin/billing/usage" => read_usage(n).await,
        "GET /api/v1/admin/billing/organizations/{organization_id}" => {
            billing_organization(_params.get("organization_id").map_or("", String::as_str)).await
        }
        "GET /api/v1/admin/ops/organizations/{organization_id}" => {
            ops_organization(_params.get("organization_id").map_or("", String::as_str)).await
        }
        "GET /api/v1/admin/billing/organizations/{organization_id}/ledger" => {
            read_ledger(_params.get("organization_id").map_or("", String::as_str), n).await
        }
        "GET /api/v1/admin/ops/jobs/{job_id}/repair-trace" => {
            match super::projects::canonical_param(&_params, "job_id") {
                Some(job) => admin_repair_trace::read(job).await.and_then(|b| {
                    b.ok_or_else(|| "__404__no investigation trace for this run".to_owned())
                }),
                None => Err("a trace read without its job".to_owned()),
            }
        }
        "GET /api/v1/admin/ops/jobs/{job_id}/why" => {
            match super::projects::canonical_param(&_params, "job_id") {
                Some(job) => admin_why::read(job)
                    .await
                    .and_then(|b| b.ok_or_else(|| "__404__no why record for this run".to_owned())),
                None => Err("a why read without its job".to_owned()),
            }
        }
        "GET /api/v1/admin/ops/jobs/{job_id}/run-log" => {
            match (
                super::projects::canonical_param(&_params, "job_id"),
                run_log_limit,
            ) {
                (Some(job), Some(limit)) => admin_run_log::read(job, n, limit)
                    .await
                    .and_then(|b| b.ok_or_else(|| "__404__job not found".to_owned())),
                _ => Err("a run-log read without its job".to_owned()),
            }
        }
        _ => read_activity(n).await,
    };
    match got {
        Ok(body) => respond(StatusCode::OK, &body),
        Err(e) if e.starts_with("__404__") => {
            respond(StatusCode::NOT_FOUND, &json!({ "detail": &e[7..] }))
        }
        Err(e) => python_api::server_error("billing_service", e),
    }
}

fn iso_opt(t: Option<DateTime<Utc>>) -> Value {
    t.map_or(Value::Null, |t| Value::String(iso(t)))
}

/// `_duration_seconds`: start to end (or last update), whole seconds, never negative.
fn duration_seconds(
    started: Option<DateTime<Utc>>,
    ended: Option<DateTime<Utc>>,
    updated: Option<DateTime<Utc>>,
) -> Value {
    let (Some(s), Some(f)) = (started, ended.or(updated)) else {
        return Value::Null;
    };
    let micros = (f - s).num_microseconds().unwrap_or(0);
    json!(((micros as f64) / 1e6).trunc().max(0.0) as i64)
}

/// `job_repo.list_recent_admin` rows rendered by `_run` (no charges: `charged_credits` 0).
async fn read_activity(limit: i64) -> Result<Value, String> {
    Ok(json!({ "runs": recent_runs(None, limit, false).await? }))
}

/// `list_recent_admin` (all runs, or one organisation's) rendered by `_run`, with each run's
/// charged credits (`ledger_repo.charges_by_job_id`) when `charges` is asked for.
async fn recent_runs(
    organization: Option<uuid::Uuid>,
    limit: i64,
    charges: bool,
) -> Result<Vec<Value>, String> {
    let bounded = 1.max(limit.min(250));
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let filter = if organization.is_some() {
        "WHERE simulation_jobs.organization_id = $2::uuid "
    } else {
        ""
    };
    let rows = sqlx::query(&format!(
        "SELECT simulation_jobs.id, simulation_jobs.owner_id, simulation_jobs.organization_id, simulation_jobs.status::text AS status, \
         simulation_jobs.created_at, simulation_jobs.updated_at, simulation_jobs.started_at, simulation_jobs.ended_at, \
         simulation_jobs.current_attempt, simulation_jobs.failed_reason::text AS failed_reason, simulation_jobs.pipeline_backend, \
         simulation_jobs.pipeline_dispatch_state, simulation_jobs.pipeline_execution_id, simulation_jobs.pipeline_submitted_at, \
         simulation_jobs.pipeline_launch_error, simulation_jobs.lease_heartbeat_at, \
         coalesce(chat_sessions.domain, nullif(jsonb_extract_path_text(simulation_jobs.dispatch_payload, 'domain'), '')) AS task_label, \
         organizations.name AS organization_name \
         FROM simulation_jobs LEFT OUTER JOIN chat_sessions ON chat_sessions.job_id = simulation_jobs.id \
         LEFT OUTER JOIN organizations ON organizations.id = simulation_jobs.organization_id {filter}\
         ORDER BY simulation_jobs.created_at DESC, simulation_jobs.id DESC LIMIT $1"
    ))
    .bind(bounded)
    .bind(organization)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let text = |r: &sqlx::postgres::PgRow, c: &str| -> Result<String, String> {
        Ok(r.try_get::<Option<String>, _>(c)
            .map_err(col)?
            .unwrap_or_default())
    };
    let mut runs = Vec::with_capacity(rows.len());
    for r in &rows {
        let started: Option<DateTime<Utc>> = r.try_get("started_at").map_err(col)?;
        let ended: Option<DateTime<Utc>> = r.try_get("ended_at").map_err(col)?;
        let updated: Option<DateTime<Utc>> = r.try_get("updated_at").map_err(col)?;
        let org: Option<uuid::Uuid> = r.try_get("organization_id").map_err(col)?;
        runs.push(json!({
            "attempts": r.try_get::<Option<i32>, _>("current_attempt").map_err(col)?,
            "charged_credits": 0,
            "created_at": iso_opt(r.try_get("created_at").map_err(col)?),
            "duration_seconds": duration_seconds(started, ended, updated),
            "ended_at": iso_opt(ended),
            "failed_reason": r.try_get::<Option<String>, _>("failed_reason").map_err(col)?,
            "id": r.try_get::<uuid::Uuid, _>("id").map_err(col)?.to_string(),
            "lease_heartbeat_at": iso_opt(r.try_get("lease_heartbeat_at").map_err(col)?),
            "organization_id": org.map(|o| o.to_string()).unwrap_or_default(),
            "organization_name": text(r, "organization_name")?,
            "owner_id": r.try_get::<String, _>("owner_id").map_err(col)?,
            "pipeline_backend": text(r, "pipeline_backend")?,
            "pipeline_dispatch_state": text(r, "pipeline_dispatch_state")?,
            "pipeline_execution_id": text(r, "pipeline_execution_id")?,
            "pipeline_launch_error": text(r, "pipeline_launch_error")?,
            "pipeline_submitted_at": iso_opt(r.try_get("pipeline_submitted_at").map_err(col)?),
            "started_at": iso_opt(started),
            "status": r.try_get::<Option<String>, _>("status").map_err(col)?,
            "task_label": text(r, "task_label")?,
            "updated_at": iso_opt(updated),
        }));
    }
    if charges && let Some(org) = organization {
        // charges_by_job_id: debits whose reason is "mesh job <id>", summed per job
        let reasons: Vec<String> = runs
            .iter()
            .filter_map(|r| r["id"].as_str().map(|id| format!("mesh job {id}")))
            .collect();
        let charged: Vec<(String, i64)> = sqlx::query_as(
            "SELECT credit_ledger.reason, coalesce(sum(-credit_ledger.amount), 0)::bigint FROM credit_ledger \
             WHERE credit_ledger.organization_id = $1::uuid AND credit_ledger.entry_type = 'debit' \
             AND credit_ledger.reason = ANY($2) GROUP BY credit_ledger.reason",
        )
        .bind(org)
        .bind(&reasons)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
        for run in &mut runs {
            let reason = format!("mesh job {}", run["id"].as_str().unwrap_or(""));
            if let Some((_, n)) = charged.iter().find(|(r, _)| *r == reason) {
                run["charged_credits"] = json!(n);
            }
        }
    }
    Ok(runs)
}

/// `list_organizations` (`organization_repo.list_with_billing`, `job_repo.stats_by_organization`,
/// each organisation rendered by `_organization`).
async fn list_organizations(limit: i64) -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let base = "SELECT organizations.id, organizations.name, organizations.slug, organizations.created_at, organizations.stripe_customer_id, \
        organizations.plan, organizations.subscription_status, organizations.current_period_end, coalesce(anon_1.balance, 0)::bigint AS balance \
        FROM organizations LEFT OUTER JOIN (SELECT credit_ledger.organization_id AS org, coalesce(sum(credit_ledger.amount), 0) AS balance \
        FROM credit_ledger GROUP BY credit_ledger.organization_id) AS anon_1 ON anon_1.org = organizations.id ORDER BY organizations.created_at DESC";
    // bounded = None if limit <= 0 else max(1, min(limit, 500))
    let rows = if limit <= 0 {
        sqlx::query(base).fetch_all(pool).await
    } else {
        sqlx::query(&format!("{base} LIMIT $1"))
            .bind(1.max(limit.min(500)))
            .fetch_all(pool)
            .await
    }
    .map_err(|e| e.to_string())?;
    let stats_rows = sqlx::query(
        "SELECT simulation_jobs.organization_id, count(*) AS run_count, \
         coalesce(sum(CASE WHEN (simulation_jobs.status IN ('pending', 'queued', 'running')) THEN 1 ELSE 0 END), 0)::bigint AS active_runs, \
         max(simulation_jobs.created_at) AS last_run_at FROM simulation_jobs WHERE simulation_jobs.organization_id IS NOT NULL \
         GROUP BY simulation_jobs.organization_id",
    )
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let mut stats: HashMap<uuid::Uuid, (i64, i64, Option<DateTime<Utc>>)> = HashMap::new();
    for r in &stats_rows {
        stats.insert(
            r.try_get("organization_id").map_err(col)?,
            (
                r.try_get("run_count").map_err(col)?,
                r.try_get("active_runs").map_err(col)?,
                r.try_get("last_run_at").map_err(col)?,
            ),
        );
    }
    let mut organizations = Vec::with_capacity(rows.len());
    for r in &rows {
        let id: uuid::Uuid = r.try_get("id").map_err(col)?;
        let (run_count, active_runs, last_run_at) = stats.get(&id).cloned().unwrap_or((0, 0, None));
        let plan: String = r
            .try_get::<Option<String>, _>("plan")
            .map_err(col)?
            .unwrap_or_default();
        let customer: Option<String> = r.try_get("stripe_customer_id").map_err(col)?;
        organizations.push(json!({
            "active_runs": active_runs,
            "balance": r.try_get::<i64, _>("balance").map_err(col)?,
            "created_at": iso_opt(r.try_get("created_at").map_err(col)?),
            "current_period_end": iso_opt(r.try_get("current_period_end").map_err(col)?),
            "has_billing_account": customer.as_deref().is_some_and(|c| !c.is_empty()),
            "id": id.to_string(),
            "included_credits": limits_for(&plan)?[3],
            "last_run_at": iso_opt(last_run_at),
            "name": r.try_get::<Option<String>, _>("name").map_err(col)?,
            "plan": plan,
            "run_count": run_count,
            "slug": r.try_get::<Option<String>, _>("slug").map_err(col)?,
            "status": r.try_get::<Option<String>, _>("subscription_status").map_err(col)?,
            "stripe_customer_id": customer.unwrap_or_default(),
        }));
    }
    Ok(json!({ "billing_enabled": billing_enabled(), "organizations": organizations }))
}

/// `admin_billing.list_organizations`.
async fn billing_organizations(limit: i64) -> Result<Value, String> {
    let all = list_organizations(1.max(limit.min(500))).await?;
    let organizations: Vec<Value> = all["organizations"]
        .as_array()
        .map(|orgs| {
            orgs.iter()
                .map(|o| {
                    json!({
                        "id": o["id"], "name": o["name"], "slug": o["slug"], "plan": o["plan"], "status": o["status"],
                        "included_credits": o["included_credits"], "balance": o["balance"],
                        "has_billing_account": o["has_billing_account"], "stripe_customer_id": o["stripe_customer_id"],
                        "current_period_end": o["current_period_end"], "created_at": o["created_at"],
                    })
                })
                .collect()
        })
        .unwrap_or_default();
    Ok(json!({ "organizations": organizations, "billing_enabled": billing_enabled() }))
}

/// `read_usage` (`ledger_repo.usage_by_period`, `ledger_repo.unmetered_total`).
async fn read_usage(months: i64) -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query(
        "SELECT date_trunc('month', credit_ledger.created_at) AS period, \
         coalesce(sum(CASE WHEN (credit_ledger.entry_type = 'grant') THEN credit_ledger.amount ELSE 0 END), 0)::bigint AS granted, \
         coalesce(sum(CASE WHEN (credit_ledger.entry_type = 'debit') THEN -credit_ledger.amount ELSE 0 END), 0)::bigint AS spent, \
         count(*) AS entries FROM credit_ledger GROUP BY date_trunc('month', credit_ledger.created_at) ORDER BY period DESC LIMIT $1",
    )
    .bind(1.max(months.min(36)))
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let mut periods = Vec::with_capacity(rows.len());
    for r in &rows {
        periods.push(json!({
            "period": iso_opt(r.try_get("period").map_err(col)?),
            "granted": r.try_get::<i64, _>("granted").map_err(col)?,
            "spent": r.try_get::<i64, _>("spent").map_err(col)?,
            "entries": r.try_get::<i64, _>("entries").map_err(col)?,
        }));
    }
    let (entries, credits): (i64, i64) = sqlx::query_as(
        "SELECT count(*), coalesce(sum(credit_ledger.overage), 0)::bigint FROM credit_ledger \
         WHERE credit_ledger.metered_at IS NULL AND credit_ledger.overage > 0",
    )
    .fetch_one(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok(json!({ "periods": periods, "pending_meter": { "entries": entries, "credits": credits } }))
}

/// `admin_billing.read_ledger`: the organisation's newest entries (`_parse`: an id `uuid.UUID`
/// refuses is "organisation not found").
async fn read_ledger(organization_id: &str, limit: i64) -> Result<Value, String> {
    let parsed = tenant_scope_rs::port::parsed_organization_id(organization_id.to_owned())?;
    let Some(org) = parsed.and_then(|v| {
        v["$uuid"]
            .as_str()
            .and_then(|s| uuid::Uuid::parse_str(s).ok())
    }) else {
        return Err("__404__organisation not found".into());
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query(
        "SELECT credit_ledger.id, credit_ledger.entry_type::text AS entry_type, credit_ledger.amount, credit_ledger.reason, \
         credit_ledger.created_at, credit_ledger.metered_at, credit_ledger.overage FROM credit_ledger \
         WHERE credit_ledger.organization_id = $1::uuid ORDER BY credit_ledger.created_at DESC, credit_ledger.id DESC LIMIT $2",
    )
    .bind(org)
    .bind(1.max(limit.min(500)))
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let mut entries = Vec::with_capacity(rows.len());
    for r in &rows {
        entries.push(json!({
            "id": r.try_get::<uuid::Uuid, _>("id").map_err(col)?.to_string(),
            "entry_type": r.try_get::<String, _>("entry_type").map_err(col)?,
            "amount": r.try_get::<i64, _>("amount").map_err(col)?,
            "reason": r.try_get::<String, _>("reason").map_err(col)?,
            "created_at": iso_opt(r.try_get("created_at").map_err(col)?),
            "metered_at": iso_opt(r.try_get("metered_at").map_err(col)?),
            "overage": r.try_get::<i64, _>("overage").map_err(col)?,
        }));
    }
    Ok(json!({ "entries": entries }))
}

/// `admin_ops.read_organization`: one organisation's whole picture for the operator.
async fn ops_organization(organization_id: &str) -> Result<Value, String> {
    let parsed = tenant_scope_rs::port::parsed_organization_id(organization_id.to_owned())?;
    let Some(org) = parsed.and_then(|v| {
        v["$uuid"]
            .as_str()
            .and_then(|s| uuid::Uuid::parse_str(s).ok())
    }) else {
        return Err("__404__organisation not found".into());
    };
    let all = list_organizations(0).await?;
    let Some(organization) = all["organizations"]
        .as_array()
        .and_then(|o| o.iter().find(|x| x["id"] == json!(org.to_string())))
        .cloned()
    else {
        return Err("__404__organisation not found".into());
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let ledger = read_ledger(&org.to_string(), 50).await?;
    let usage = sqlx::query(
        "SELECT date_trunc('month', credit_ledger.created_at) AS period, \
         coalesce(sum(CASE WHEN (credit_ledger.entry_type = 'grant') THEN credit_ledger.amount ELSE 0 END), 0)::bigint AS granted, \
         coalesce(sum(CASE WHEN (credit_ledger.entry_type = 'debit') THEN -credit_ledger.amount ELSE 0 END), 0)::bigint AS spent, \
         count(*) AS entries FROM credit_ledger WHERE credit_ledger.organization_id = $1::uuid \
         GROUP BY date_trunc('month', credit_ledger.created_at) ORDER BY period DESC LIMIT 12",
    )
    .bind(org)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let mut usage_periods = Vec::with_capacity(usage.len());
    for r in &usage {
        usage_periods.push(json!({
            "period": iso_opt(r.try_get("period").map_err(col)?),
            "granted": r.try_get::<i64, _>("granted").map_err(col)?,
            "spent": r.try_get::<i64, _>("spent").map_err(col)?,
            "entries": r.try_get::<i64, _>("entries").map_err(col)?,
        }));
    }
    let member_rows = sqlx::query(
        "SELECT users.email, users.name, memberships.role::text AS role FROM users JOIN memberships ON memberships.user_id = users.id \
         WHERE memberships.organization_id = $1::uuid ORDER BY memberships.created_at ASC",
    )
    .bind(org)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let mut members = Vec::with_capacity(member_rows.len());
    for r in &member_rows {
        let email: String = r.try_get("email").map_err(col)?;
        let name: Option<String> = r.try_get("name").map_err(col)?;
        members.push(json!({ "email": email, "name": name.filter(|n| !n.is_empty()).unwrap_or_else(|| email.clone()), "role": r.try_get::<String, _>("role").map_err(col)? }));
    }
    let trace_rows = sqlx::query(
        "SELECT capture_operations.attempt, capture_operations.created_at, capture_operations.execution_generation, capture_operations.job_id, \
         capture_operations.kind, capture_operations.name, capture_operations.payload, capture_operations.record_type, capture_operations.seq \
         FROM capture_operations JOIN simulation_jobs ON simulation_jobs.id = capture_operations.job_id \
         WHERE simulation_jobs.organization_id = $1::uuid ORDER BY capture_operations.seq DESC LIMIT 75",
    )
    .bind(org)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let mut traces = Vec::with_capacity(trace_rows.len());
    for r in &trace_rows {
        traces.push(json!({
            "attempt": r.try_get::<Option<i32>, _>("attempt").map_err(col)?,
            "created_at": iso_opt(r.try_get("created_at").map_err(col)?),
            "execution_generation": r.try_get::<Option<i32>, _>("execution_generation").map_err(col)?,
            "job_id": r.try_get::<uuid::Uuid, _>("job_id").map_err(col)?.to_string(),
            "kind": r.try_get::<Option<String>, _>("kind").map_err(col)?,
            "name": r.try_get::<Option<String>, _>("name").map_err(col)?,
            "payload": r.try_get::<Option<Value>, _>("payload").map_err(col)?,
            "record_type": r.try_get::<Option<String>, _>("record_type").map_err(col)?,
            "seq": r.try_get::<i64, _>("seq").map_err(col)?,
        }));
    }
    Ok(json!({
        "billing_enabled": billing_enabled(),
        "organization": organization,
        "ledger": ledger["entries"],
        "members": members,
        "recent_runs": recent_runs(Some(org), 25, true).await?,
        "traces": traces,
        "usage_periods": usage_periods,
    }))
}

/// `admin_billing.read_organization`: the subscription answer for any organisation (`_parse`: an id
/// `uuid.UUID` refuses is "organisation not found").
async fn billing_organization(organization_id: &str) -> Result<Value, String> {
    let parsed = tenant_scope_rs::port::parsed_organization_id(organization_id.to_owned())?;
    let Some(org) = parsed.and_then(|v| v["$uuid"].as_str().map(str::to_owned)) else {
        return Err("__404__organisation not found".into());
    };
    read_subscription(&org).await
}

/// A canonical (hyphenated) UUID string; any other spelling is pydantic's to read (Python answers).
fn canonical_uuid(v: &Value) -> Option<uuid::Uuid> {
    let s = v.as_str()?;
    uuid::Uuid::parse_str(s)
        .ok()
        .filter(|u| u.hyphenated().to_string() == s.to_lowercase())
}

/// The admin writes: `POST .../credit-grants` and `POST .../manual-plan` (`api/v1/admin_ops.py`).
async fn admin_write(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        return respond(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let headers = parts.headers.clone();
    let json_body = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    let body: Option<serde_json::Map<String, Value>> = json_body
        .then(|| serde_json::from_slice::<Value>(&bytes).ok())
        .flatten()
        .and_then(|v| v.as_object().cloned());
    // The body as pydantic would accept it; anything else is Python's to answer (after admin_dep).
    let grant = route.ends_with("/credit-grants");
    let valid = body.as_ref().and_then(|b| {
        if grant {
            let amount = b
                .get("amount")
                .filter(|a| a.is_i64() || a.is_u64())?
                .as_i64()
                .filter(|a| (1..=10_000_000).contains(a))?;
            let op = canonical_uuid(b.get("operation_id")?)?;
            let reason = b
                .get("reason")?
                .as_str()
                .filter(|r| (1..=128).contains(&r.chars().count()))?;
            Some((amount, Some(op), reason.to_owned()))
        } else {
            let plan = b.get("plan")?.as_str()?; // required: ManualPlanRequest has no default
            (plan.chars().count() <= 64).then(|| (0, None, plan.to_owned()))
        }
    });
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    let check = admin_check(&headers);
    if check == Admin::Allowed && valid.is_none() {
        return to_python(Request::from_parts(
            req.into_parts().0,
            axum::body::Body::from(bytes),
        ))
        .await;
    }
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    if let Some(refused) = admin_refused(check) {
        return refused;
    }
    let Some((amount, op, text)) = valid else {
        return python_api::server_error("billing_service", "unreachable");
    };
    let org_param = params.get("organization_id").map_or("", String::as_str);
    let got = if grant {
        grant_credits(org_param, amount, op, &text).await
    } else {
        manual_plan(org_param, &text).await
    };
    match got {
        Ok(body) => respond(StatusCode::OK, &body),
        Err((StatusCode::INTERNAL_SERVER_ERROR, detail)) => {
            python_api::server_error("billing_service", detail)
        }
        Err((status, detail)) => respond(status, &json!({ "detail": detail })),
    }
}

type Refusal = (StatusCode, String);

fn parse_org(organization_id: &str) -> Result<uuid::Uuid, Refusal> {
    tenant_scope_rs::port::parsed_organization_id(organization_id.to_owned())
        .ok()
        .flatten()
        .and_then(|v| {
            v["$uuid"]
                .as_str()
                .and_then(|s| uuid::Uuid::parse_str(s).ok())
        })
        .ok_or((StatusCode::NOT_FOUND, "organisation not found".into()))
}

fn server_error(e: impl std::fmt::Display) -> Refusal {
    (StatusCode::INTERNAL_SERVER_ERROR, e.to_string())
}

/// `grant_credits` (`credit_service.grant`: idempotent on the operation id).
async fn grant_credits(
    organization_id: &str,
    amount: i64,
    op: Option<uuid::Uuid>,
    reason: &str,
) -> Result<Value, Refusal> {
    let org = parse_org(organization_id)?;
    let reason =
        reason.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c));
    if reason.is_empty() {
        return Err((
            StatusCode::UNPROCESSABLE_ENTITY,
            "reason is required".into(),
        ));
    }
    let pool = crate::db::pool().ok_or_else(|| server_error("database settings unreadable"))?;
    let mut tx = pool.begin().await.map_err(server_error)?;
    let exists: Option<(uuid::Uuid,)> =
        sqlx::query_as("SELECT id FROM organizations WHERE id = $1")
            .bind(org)
            .fetch_optional(&mut *tx)
            .await
            .map_err(server_error)?;
    if exists.is_none() {
        return Err((StatusCode::NOT_FOUND, "organisation not found".into()));
    }
    let existing: Option<(uuid::Uuid, String, i64, String)> = sqlx::query_as(
        "SELECT organization_id, entry_type::text, amount, reason FROM credit_ledger WHERE id = $1",
    )
    .bind(op)
    .fetch_optional(&mut *tx)
    .await
    .map_err(server_error)?;
    match existing {
        Some((o, t, a, r)) if o != org || t != "grant" || a != amount || r != reason => {
            return Err((
                StatusCode::CONFLICT,
                "credit grant operation id was already used".into(),
            ));
        }
        Some(_) => {}
        None => {
            let reason: String = reason.chars().take(128).collect();
            sqlx::query(
                "INSERT INTO credit_ledger (id, organization_id, entry_type, amount, reason, overage) VALUES ($1, $2, 'grant', $3, $4, 0)",
            )
            .bind(op.unwrap_or_else(uuid::Uuid::new_v4))
            .bind(org)
            .bind(amount)
            .bind(reason)
            .execute(&mut *tx)
            .await
            .map_err(server_error)?;
        }
    }
    let (balance,): (i64,) = sqlx::query_as("SELECT coalesce(sum(amount), 0)::bigint FROM credit_ledger WHERE organization_id = $1::uuid")
        .bind(org)
        .fetch_one(&mut *tx)
        .await
        .map_err(server_error)?;
    tx.commit().await.map_err(server_error)?;
    let target = op.map(|o| o.to_string()).unwrap_or_default();
    crate::audit::record_with(
        "admin.credit_grant",
        "admin",
        &org.to_string(),
        &target,
        &json!({ "amount": amount }),
    );
    Ok(json!({ "balance": balance }))
}

/// `set_manual_plan` (`organization_repo.set_manual_plan`): a known plan (or none), refused while a
/// provider subscription is live; the answer is the organisation as `_organization` renders it.
async fn manual_plan(organization_id: &str, plan: &str) -> Result<Value, Refusal> {
    let org = parse_org(organization_id)?;
    let plan = plan
        .trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
        .to_lowercase();
    if !plan.is_empty() && !["starter", "team", "enterprise"].contains(&plan.as_str()) {
        return Err((StatusCode::UNPROCESSABLE_ENTITY, "unknown plan".into()));
    }
    let pool = crate::db::pool().ok_or_else(|| server_error("database settings unreadable"))?;
    let row: Option<(Option<String>, Option<String>)> = sqlx::query_as(
        "SELECT stripe_subscription_id, subscription_status FROM organizations WHERE id = $1",
    )
    .bind(org)
    .fetch_optional(pool)
    .await
    .map_err(server_error)?;
    let Some((subscription, status)) = row else {
        return Err((StatusCode::NOT_FOUND, "organisation not found".into()));
    };
    let status = status.unwrap_or_default().trim().to_lowercase();
    let live =
        ["active", "trialing", "past_due", "unpaid", "incomplete"].contains(&status.as_str());
    if subscription.is_some_and(|s| !s.is_empty()) && live {
        return Err((
            StatusCode::CONFLICT,
            "cannot set a manual plan while a provider subscription is live".into(),
        ));
    }
    let stored: String = plan.chars().take(64).collect();
    sqlx::query("UPDATE organizations SET plan = $1, subscription_status = '', current_period_end = NULL WHERE id = $2")
        .bind(&stored)
        .bind(org)
        .execute(pool)
        .await
        .map_err(server_error)?;
    let all = list_organizations(0).await.map_err(server_error)?;
    let organization = all["organizations"]
        .as_array()
        .and_then(|o| o.iter().find(|x| x["id"] == json!(org.to_string())))
        .cloned()
        .ok_or((StatusCode::NOT_FOUND, "organisation not found".into()))?;
    Ok(json!({ "organization": organization }))
}
