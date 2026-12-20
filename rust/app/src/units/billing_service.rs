//! Glue from the front door to `billing-service-rs`: `GET /api/v1/billing/plans` and
//! `GET /api/v1/billing` (`api/v1/billing.py` `read_plans`, `read_subscription`), from the settings
//! `settings/plans.py` and `settings/billing.py` read and the organisation's subscription row.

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
    let over: [Option<i64>; 4] = match plan.trim().to_lowercase().as_str() {
        "starter" => [Some(50), Some(3), None, Some(1_000)],
        "team" => [Some(500), Some(10), Some(600), Some(10_000)],
        "enterprise" => [Some(10_000), Some(50), Some(3_000), Some(100_000)],
        _ => [None; 4],
    };
    Ok([0, 1, 2, 3].map(|i| over[i].unwrap_or(base[i])))
}

/// `billing.enabled()`.
fn billing_enabled() -> bool {
    !optional_env("STRIPE_API_KEY", "").trim().is_empty()
        && !optional_env("STRIPE_WEBHOOK_SECRET", "").trim().is_empty()
}

/// `billing.price_for(plan)`: (subscription price, overage price).
fn price_for(plan: &str) -> (String, String) {
    match plan.trim().to_lowercase().as_str() {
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
            "purchasable": enabled && !extra_price.trim().is_empty() && per_pack > 0,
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

pub async fn handle(route: &str, _params: HashMap<String, String>, req: Request) -> Response {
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
        Err(e) => respond(StatusCode::INTERNAL_SERVER_ERROR, &json!({ "detail": e })),
    }
}
