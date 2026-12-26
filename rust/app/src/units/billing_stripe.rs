//! The billing routes that reach Stripe, answered in Rust over `stripe_gateway`:
//! `api/v1/billing.py` (`POST /billing/checkout`, `/billing/credits/checkout`, `/billing/plan`,
//! `/billing/portal`; `application/billing_service.py`), `api/v1/stripe_webhook.py` (the event
//! handlers of `billing_service.handle_event`), and `api/v1/admin_billing.py` (`GET`/`POST
//! .../invoices`, `POST /meter/sweep`: `metering_service.report_pending_usage`). Writes are the
//! repositories' (`attach_customer`, `set_subscription`, `credit_service.grant`, the `stripe_events`
//! claim, the meter stamp), each in the transaction Python's `get_db` holds for it. The four customer routes are the
//! organisation owner's, from a console session (`_require_billing_owner`, main #699: `billing_owner` below); since
//! main #703 the credit checkout is any member's, still from a console session.

use axum::body::Body;
use axum::extract::Request;
use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use chrono::{DateTime, Utc};
use serde_json::{Map, Value, json};
use std::collections::HashMap;

use super::stripe_gateway::{self, Gateway, IntText, Verified};
use super::{Admin, admin_check, admin_refused, limits_for, parse_org, price_for, to_python};
use crate::auth::{self, Credential};
use crate::python_api::{self, json as respond, optional_env};

const PLANS: [&str; 3] = ["starter", "team", "enterprise"];
/// `stripe_webhook.MAX_WEBHOOK_BODY_BYTES`.
const MAX_WEBHOOK_BODY_BYTES: usize = 256 * 1024;

/// One answer: a body, an HTTPException, or an unhandled exception (the blameless 500).
enum Answer {
    Body(Value),
    Refuse(StatusCode, String),
    Error(String),
}

fn refuse(status: StatusCode, detail: &str) -> Answer {
    Answer::Refuse(status, detail.to_owned())
}

fn not_configured() -> Answer {
    refuse(StatusCode::SERVICE_UNAVAILABLE, "billing is not configured")
}

fn reply(route: &str, answer: Answer) -> Response {
    match answer {
        Answer::Body(body) => respond(StatusCode::OK, &body),
        Answer::Refuse(status, detail) => respond(status, &json!({ "detail": detail })),
        Answer::Error(e) => python_api::server_error(route, e),
    }
}

fn db_error(e: sqlx::Error) -> String {
    e.to_string()
}

/// `extra_credit_pack()`: (the price, stripped; credits per pack).
fn extra_credit_pack() -> Result<(String, i64), String> {
    let amount = optional_env("EXTRA_CREDITS_AMOUNT", "1000");
    let amount = if amount.is_empty() {
        "1000".to_owned()
    } else {
        amount
    };
    let credits = crate::python_api::py_int(&amount)?;
    let price = optional_env("STRIPE_PRICE_EXTRA_CREDITS", "");
    Ok((py_compat::strip(&price).to_owned(), credits))
}

/// `_has_live_subscription`.
fn live(subscription_id: Option<&str>, status: Option<&str>) -> bool {
    subscription_id.is_some_and(|s| !s.is_empty())
        && ["active", "trialing", "past_due", "unpaid", "incomplete"].contains(
            &py_compat::strip(status.unwrap_or(""))
                .to_lowercase()
                .as_str(),
        )
}

/// The organisation columns the billing service reads.
struct Org {
    name: String,
    plan: String,
    status: Option<String>,
    customer: Option<String>,
    subscription: Option<String>,
}

const ORG_COLUMNS: &str = "SELECT name, plan, subscription_status, stripe_customer_id, stripe_subscription_id FROM organizations WHERE id = $1";

fn org_of(
    row: (
        String,
        String,
        Option<String>,
        Option<String>,
        Option<String>,
    ),
) -> Org {
    Org {
        name: row.0,
        plan: row.1,
        status: row.2,
        customer: row.3,
        subscription: row.4,
    }
}

/// `attach_customer`: the column takes the id stripped and cut to 255 characters (a missing row is
/// left alone).
async fn attach_customer(
    tx: &mut sqlx::PgConnection,
    organization: uuid::Uuid,
    customer_id: &str,
) -> Result<(), sqlx::Error> {
    sqlx::query("UPDATE organizations SET stripe_customer_id = $1 WHERE id = $2")
        .bind(py_compat::head(py_compat::strip(customer_id), 255))
        .bind(organization)
        .execute(tx)
        .await
        .map(|_| ())
}

// ---------------------------------------------------------------------------------------------
// Customer routes (`api/v1/billing.py`)
// ---------------------------------------------------------------------------------------------

/// `billing.BILLING_ROLE`: the one membership role that may spend or change the organisation's billing.
const BILLING_ROLE: &str = "owner";
/// `billing._KEY_CANNOT_BILL`.
const KEY_CANNOT_BILL: &str = "API keys cannot change billing. Sign in to the console as the organisation's owner to \
                               change it.";
/// `billing._OWNER_ONLY`.
const OWNER_ONLY: &str = "Only the organisation's owner can change its billing.";

/// `_require_billing_owner(db, principal, owner_id, organization)` (main #699): None when the caller is the
/// organisation's owner from a console session, else its 403. A key (`principal.credential is Credential.api_key`:
/// the request resolved through its bearer key) is refused before anything is read; then
/// `account_service.organization_view(db, owner_id=owner_id, organization_id=str(organization))`: the degraded view
/// (the caller's own first membership, `membership_repo.organization_id_for_email`, is not this organisation, or the
/// organisation has no row) is refused, and so is any role but the owner's of the member whose address, lowercased, is
/// the caller's lowercased (`str.lower` on both, no strip; the membership lookup strips and lowercases in SQL).
/// `any_member` (main #703, the credit checkout): any role at all is let through (`if any_member and role`).
async fn billing_owner(
    headers: &HeaderMap,
    owner_id: &str,
    organization: uuid::Uuid,
    any_member: bool,
) -> Result<Option<Answer>, String> {
    if auth::key_presented(headers) {
        return Ok(Some(refuse(StatusCode::FORBIDDEN, KEY_CANNOT_BILL)));
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    // `organization_view`: `parsed_organization_id(str(organization))` is the organisation itself (a canonical uuid)
    let own: Option<(uuid::Uuid,)> = sqlx::query_as(
        "SELECT memberships.organization_id FROM memberships JOIN users ON users.id = memberships.user_id \
         WHERE users.email = lower($1) ORDER BY memberships.created_at ASC LIMIT 1",
    )
    .bind(auth::py_strip(owner_id))
    .fetch_optional(pool)
    .await
    .map_err(db_error)?;
    if own.map(|(o,)| o) != Some(organization) {
        return Ok(Some(refuse(StatusCode::FORBIDDEN, OWNER_ONLY)));
    }
    let row: Option<(uuid::Uuid,)> =
        sqlx::query_as("SELECT organizations.id FROM organizations WHERE organizations.id = $1")
            .bind(organization)
            .fetch_optional(pool)
            .await
            .map_err(db_error)?;
    if row.is_none() {
        return Ok(Some(refuse(StatusCode::FORBIDDEN, OWNER_ONLY)));
    }
    // `membership_repo.list_members`, oldest membership first; `next(m.role for m in members if ...)`
    let members: Vec<(String, String)> = sqlx::query_as(
        "SELECT users.email, memberships.role::text FROM users JOIN memberships ON memberships.user_id = users.id \
         WHERE memberships.organization_id = $1 ORDER BY memberships.created_at ASC",
    )
    .bind(organization)
    .fetch_all(pool)
    .await
    .map_err(db_error)?;
    let caller = display_names_rs::port::lower(owner_id);
    let role = members
        .iter()
        .find(|(email, _)| display_names_rs::port::lower(email) == caller)
        .map_or("", |(_, role)| role.as_str());
    if any_member && !role.is_empty() {
        return Ok(None);
    }
    Ok((role != BILLING_ROLE).then(|| refuse(StatusCode::FORBIDDEN, OWNER_ONLY)))
}

enum Ask {
    Checkout(String),
    Credits(i64),
    Plan(String),
    Portal,
}

pub(super) async fn customer_route(route: &str, req: Request) -> Response {
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let (ask, req) = if route == "POST /api/v1/billing/portal" {
        (Ask::Portal, req)
    } else {
        // `CheckoutRequest` / `CreditCheckoutRequest`, judged as FastAPI judges them
        let (req, v) = match crate::validation::values_for_owner(route, req, &HashMap::new()).await
        {
            Ok(checked) => checked,
            Err(answer) => return answer,
        };
        let plan = v.str("plan").unwrap_or_default().to_owned();
        let ask = match route {
            "POST /api/v1/billing/credits/checkout" => Ask::Credits(v.int("quantity").unwrap_or(1)),
            "POST /api/v1/billing/plan" => Ask::Plan(plan),
            _ => Ask::Checkout(plan),
        };
        (ask, req)
    };
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => {
            return python_api::server_error("billing_service", "unexpected credential");
        }
    };
    // `_organization`: no organisation (or one that is not a uuid) is nobody to bill
    let Some(organization) = uuid::Uuid::parse_str(&principal.organization_id).ok() else {
        return reply(
            "billing_service",
            refuse(
                StatusCode::CONFLICT,
                "this caller has no organisation to bill",
            ),
        );
    };
    // `_require_billing_owner`, first thing inside `get_db()`: before any of billing_service's own refusals
    // (buying credits is any member's: `any_member=True` on the credit checkout alone)
    let any_member = matches!(ask, Ask::Credits(_));
    match billing_owner(&headers, &principal.owner_id, organization, any_member).await {
        Ok(None) => {}
        Ok(Some(refused)) => return reply("billing_service", refused),
        Err(e) => return reply("billing_service", Answer::Error(e)),
    }
    let answer = match ask {
        Ask::Checkout(plan) => start_checkout(organization, &plan, &principal.owner_id).await,
        Ask::Credits(quantity) => {
            start_credit_checkout(organization, quantity, &principal.owner_id).await
        }
        Ask::Plan(plan) => change_plan(organization, &plan).await,
        Ask::Portal => portal_url(organization).await,
    };
    reply("billing_service", answer.unwrap_or_else(Answer::Error))
}

fn url(u: String) -> Answer {
    Answer::Body(json!({ "url": u }))
}

/// `billing_service.start_checkout`.
async fn start_checkout(
    organization: uuid::Uuid,
    plan: &str,
    email: &str,
) -> Result<Answer, String> {
    let (price_id, overage_price_id) = price_for(plan);
    if price_id.is_empty() {
        return Ok(Answer::Refuse(
            StatusCode::BAD_REQUEST,
            format!(
                "plan {} is not purchasable in this deployment",
                py_compat::repr_str(plan)
            ),
        ));
    }
    let Some(gateway) = stripe_gateway::gateway() else {
        return Ok(not_configured());
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(db_error)?;
    let row = sqlx::query_as(ORG_COLUMNS)
        .bind(organization)
        .fetch_optional(&mut *tx)
        .await
        .map_err(db_error)?;
    let Some(org) = row.map(org_of) else {
        return Ok(refuse(StatusCode::BAD_REQUEST, "organisation not found"));
    };
    if live(org.subscription.as_deref(), org.status.as_deref()) {
        return Ok(refuse(
            StatusCode::CONFLICT,
            "this organisation already has a subscription; switch plans from the Billing page",
        ));
    }
    let customer_id = customer_for(&gateway, &mut tx, organization, &org, email).await?;
    let wanted = py_compat::strip(plan).to_lowercase();
    let link = gateway
        .start_checkout(
            &customer_id,
            &price_id,
            &overage_price_id,
            &organization.to_string(),
            &wanted,
        )
        .await?;
    tx.commit().await.map_err(db_error)?;
    Ok(url(link))
}

/// The organisation's customer, created on first checkout and attached in the same transaction.
async fn customer_for(
    gateway: &Gateway,
    tx: &mut sqlx::PgConnection,
    organization: uuid::Uuid,
    org: &Org,
    email: &str,
) -> Result<String, String> {
    if let Some(c) = org.customer.as_deref().filter(|c| !c.is_empty()) {
        return Ok(c.to_owned());
    }
    let customer_id = gateway
        .ensure_customer(&organization.to_string(), email, &org.name)
        .await?;
    attach_customer(tx, organization, &customer_id)
        .await
        .map_err(db_error)?;
    Ok(customer_id)
}

/// `billing_service.start_credit_checkout`.
async fn start_credit_checkout(
    organization: uuid::Uuid,
    quantity: i64,
    email: &str,
) -> Result<Answer, String> {
    let (price_id, credits) = extra_credit_pack()?;
    if price_id.is_empty() || credits <= 0 {
        return Ok(refuse(
            StatusCode::BAD_REQUEST,
            "extra credits are not purchasable in this deployment",
        ));
    }
    let Some(gateway) = stripe_gateway::gateway() else {
        return Ok(not_configured());
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(db_error)?;
    let row = sqlx::query_as(ORG_COLUMNS)
        .bind(organization)
        .fetch_optional(&mut *tx)
        .await
        .map_err(db_error)?;
    let Some(org) = row.map(org_of) else {
        return Ok(refuse(StatusCode::BAD_REQUEST, "organisation not found"));
    };
    let customer_id = customer_for(&gateway, &mut tx, organization, &org, email).await?;
    let link = gateway
        .start_credit_checkout(
            &customer_id,
            &price_id,
            &organization.to_string(),
            quantity,
            credits,
        )
        .await?;
    tx.commit().await.map_err(db_error)?;
    Ok(url(link))
}

async fn read_org(organization: uuid::Uuid) -> Result<Option<Org>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query_as(ORG_COLUMNS)
        .bind(organization)
        .fetch_optional(pool)
        .await
        .map_err(db_error)?;
    Ok(row.map(org_of))
}

/// `billing_service.change_plan`: the hosted subscription-update flow, or "" for the plan held.
async fn change_plan(organization: uuid::Uuid, plan: &str) -> Result<Answer, String> {
    let wanted = py_compat::strip(plan).to_lowercase();
    if price_for(&wanted).0.is_empty() {
        return Ok(Answer::Refuse(
            StatusCode::BAD_REQUEST,
            format!(
                "plan {} is not purchasable in this deployment",
                py_compat::repr_str(plan)
            ),
        ));
    }
    let org = read_org(organization).await?;
    let Some(org) = org.filter(|o| live(o.subscription.as_deref(), o.status.as_deref())) else {
        return Ok(refuse(
            StatusCode::CONFLICT,
            "this organisation has no subscription to change; choose a plan",
        ));
    };
    if py_compat::strip(&org.plan).to_lowercase() == wanted {
        return Ok(url(String::new()));
    }
    let Some(gateway) = stripe_gateway::gateway() else {
        return Ok(not_configured());
    };
    // str(...) of a column that may be NULL
    let text = |v: &Option<String>| v.clone().unwrap_or_else(|| "None".to_owned());
    let link = gateway
        .plan_change_portal(&text(&org.customer), &text(&org.subscription))
        .await?;
    Ok(url(link))
}

/// `billing_service.portal_url`.
async fn portal_url(organization: uuid::Uuid) -> Result<Answer, String> {
    let Some(gateway) = stripe_gateway::gateway() else {
        return Ok(not_configured());
    };
    let org = read_org(organization).await?;
    let Some(customer) = org.and_then(|o| o.customer).filter(|c| !c.is_empty()) else {
        return Ok(refuse(
            StatusCode::CONFLICT,
            "this organisation has no billing account yet",
        ));
    };
    Ok(url(gateway.billing_portal(&customer).await?))
}

// ---------------------------------------------------------------------------------------------
// The webhook (`api/v1/stripe_webhook.py`, `billing_service.handle_event`)
// ---------------------------------------------------------------------------------------------

const HANDLED: [&str; 7] = [
    "checkout.session.async_payment_succeeded",
    "checkout.session.completed",
    "customer.subscription.created",
    "customer.subscription.updated",
    "customer.subscription.deleted",
    "invoice.paid",
    "invoice.payment_failed",
];

/// Why a handler cannot be applied here: Python raises (the route's "event could not be applied"),
/// or reads the value in a way this port leaves to Python.
enum Stop {
    Fail(String),
    Unmodelled,
}

/// What one verified event does to the rows, decided from its payload before anything is written.
enum Plan {
    Nothing,
    Checkout {
        organization: uuid::Uuid,
        customer: String,
        extra_credits: i128,
    },
    Subscription {
        organization: uuid::Uuid,
        subscription_id: String,
        plan: Option<String>,
        status: String,
        period_end: Option<DateTime<Utc>>,
    },
    InvoicePaid {
        customer: String,
        invoice_plan: Result<String, String>,
    },
}

fn truthy(v: Option<&Value>) -> Option<&Value> {
    v.filter(|x| py_compat::truthy(x))
}

/// `(value or {})` read with `.get`: `Ok(None)` for an absent or falsy value, the mapping, or the
/// AttributeError a truthy non-mapping raises.
fn mapping_or_empty(v: Option<&Value>) -> Result<Option<&Map<String, Value>>, Stop> {
    match truthy(v) {
        None => Ok(None),
        Some(Value::Object(m)) => Ok(Some(m)),
        Some(_) => Err(Stop::Fail(
            "AttributeError: a truthy non-mapping read with .get".into(),
        )),
    }
}

/// `str(value)` where the text is stored or looked up: a container's repr is left to Python.
fn exact_str(v: Option<&Value>, default: &str) -> Result<String, Stop> {
    match v {
        None => Ok(default.to_owned()),
        Some(Value::Array(_) | Value::Object(_)) => Err(Stop::Unmodelled),
        Some(x) => Ok(py_compat::to_str(x)),
    }
}

/// `str(value)` where the text is only compared with a fixed word: a container never matches.
fn compared_str(v: Option<&Value>, default: &str) -> String {
    v.map_or_else(|| default.to_owned(), py_compat::to_str)
}

/// `_organization_of`.
fn organization_of(obj: &Map<String, Value>) -> Result<Option<uuid::Uuid>, Stop> {
    let metadata = mapping_or_empty(obj.get("metadata"))?;
    let raw = match metadata.and_then(|m| m.get("organization_id")) {
        None => String::new(),
        // a container's repr is never a uuid
        Some(Value::Array(_) | Value::Object(_)) => return Ok(None),
        Some(v) => py_compat::to_str(v),
    };
    let raw = py_compat::strip(&raw);
    if raw.is_empty() {
        return Ok(None);
    }
    // `uuid.UUID` reads Unicode decimal digits through `int(hex, 16)`; the port reads ASCII only
    if !raw.is_ascii() {
        return Err(Stop::Unmodelled);
    }
    Ok(
        tenant_scope_rs::port::parsed_organization_id(raw.to_owned())
            .ok()
            .flatten()
            .and_then(|v| {
                v["$uuid"]
                    .as_str()
                    .and_then(|s| uuid::Uuid::parse_str(s).ok())
            }),
    )
}

/// `_id_of`: an id, or an expanded object's id.
fn id_of(v: Option<&Value>) -> Result<String, Stop> {
    match v {
        Some(Value::String(s)) => Ok(s.clone()),
        Some(Value::Object(m)) => match truthy(m.get("id")) {
            None => Ok(String::new()),
            some => exact_str(some, ""),
        },
        _ => Ok(String::new()),
    }
}

/// `_extra_credits_of_checkout`.
fn extra_credits_of_checkout(session: &Map<String, Value>) -> Result<i128, Stop> {
    let Some(Value::Object(metadata)) = truthy(session.get("metadata")) else {
        return Ok(0);
    };
    if metadata.get("credit_pack") != Some(&Value::String("one_off".into())) {
        return Ok(0);
    }
    let amount = match metadata.get("total_credits") {
        None => 0,
        Some(Value::String(s)) => match stripe_gateway::int_text(s) {
            IntText::Int(n) => n,
            IntText::Invalid => 0,
            IntText::Unmodelled => return Err(Stop::Unmodelled),
        },
        Some(Value::Number(n)) => match (n.as_i64(), n.as_u64()) {
            (Some(i), _) => i128::from(i),
            (None, Some(u)) => i128::from(u),
            _ => 0, // a float's repr is never an int literal
        },
        Some(_) => 0,
    };
    Ok(amount.max(0))
}

/// `_plan_of_subscription`: the flat price names the plan, else the metadata does.
fn plan_of_subscription(sub: &Map<String, Value>) -> Result<String, Stop> {
    let items = truthy(sub.get("items"));
    let data = match items {
        None => None,
        Some(Value::Object(m)) => truthy(m.get("data")),
        Some(_) => None,
    };
    let fail = |what: &str| Stop::Fail(format!("TypeError: {what} is not iterable"));
    let list: &[Value] = match data {
        None | Some(Value::String(_) | Value::Object(_)) => &[],
        Some(Value::Array(a)) => a,
        Some(_) => return Err(fail("items.data")),
    };
    for item in list {
        let Value::Object(item) = item else { continue };
        let price = match truthy(item.get("price")) {
            None => None,
            Some(Value::Object(p)) => Some(p),
            Some(_) => continue,
        };
        let price_id = compared_str(price.and_then(|p| p.get("id")), "");
        let price_id = py_compat::strip(&price_id);
        let recurring = mapping_or_empty(price.and_then(|p| p.get("recurring")))?;
        let usage = truthy(recurring.and_then(|r| r.get("usage_type")));
        if usage == Some(&Value::String("metered".into())) {
            continue;
        }
        for plan in PLANS {
            let configured = price_for(plan).0;
            if !configured.is_empty() && price_id == configured {
                return Ok(plan.to_owned());
            }
        }
    }
    let Some(Value::Object(metadata)) = truthy(sub.get("metadata")) else {
        return Ok(String::new());
    };
    let plan = py_compat::strip(&compared_str(metadata.get("plan"), "")).to_lowercase();
    Ok(if PLANS.contains(&plan.as_str()) {
        plan
    } else {
        String::new()
    })
}

/// `int(raw)` for a period end, then `datetime.fromtimestamp(..., tz=UTC)`.
fn period_end(sub: &Map<String, Value>) -> Result<Option<DateTime<Utc>>, Stop> {
    let Some(raw) = truthy(sub.get("current_period_end")) else {
        return Ok(None);
    };
    let fail = |e: &str| Stop::Fail(e.to_owned());
    let seconds: i128 = match raw {
        Value::Bool(_) => 1,
        Value::Number(n) => match (n.as_i64(), n.as_u64(), n.as_f64()) {
            (Some(i), _, _) => i128::from(i),
            (None, Some(u), _) => i128::from(u),
            (_, _, Some(f)) if f.is_finite() => {
                if f.abs() > 1e30 {
                    return Err(fail("OverflowError: timestamp out of range"));
                }
                f.trunc() as i128
            }
            _ => return Err(fail("int() of a non-finite float")),
        },
        Value::String(s) => match stripe_gateway::int_text(s) {
            IntText::Int(n) => n,
            IntText::Invalid => return Err(fail("ValueError: invalid literal for int()")),
            IntText::Unmodelled => return Err(Stop::Unmodelled),
        },
        _ => return Err(fail("TypeError: int() of a container")),
    };
    stripe_gateway::from_timestamp(seconds)
        .map(Some)
        .map_err(Stop::Fail)
}

/// `_plan_of_invoice`: the invoice's own snapshot of the subscription's metadata.
fn plan_of_invoice(invoice: &Map<String, Value>) -> Result<String, String> {
    let parent_details = match truthy(invoice.get("parent")) {
        Some(Value::Object(p)) => p.get("subscription_details"),
        _ => None,
    };
    for details in [parent_details, invoice.get("subscription_details")] {
        let Some(Value::Object(details)) = details else {
            continue;
        };
        let metadata = match truthy(details.get("metadata")) {
            None => None,
            Some(Value::Object(m)) => Some(m),
            Some(_) => return Err("AttributeError: metadata read with .get".to_owned()),
        };
        let plan = py_compat::strip(&compared_str(metadata.and_then(|m| m.get("plan")), ""))
            .to_lowercase();
        if PLANS.contains(&plan.as_str()) {
            return Ok(plan);
        }
    }
    Ok(String::new())
}

/// `handle_event`'s dispatch, as a plan of writes.
fn plan_event(kind: &str, obj: &Map<String, Value>) -> Result<Plan, Stop> {
    if kind.starts_with("customer.subscription.") {
        let Some(organization) = organization_of(obj)? else {
            return Ok(Plan::Nothing);
        };
        if kind.ends_with(".deleted") {
            return Ok(Plan::Subscription {
                organization,
                subscription_id: String::new(),
                plan: Some(String::new()),
                status: "canceled".to_owned(),
                period_end: None,
            });
        }
        let plan = plan_of_subscription(obj)?;
        let subscription_id = exact_str(obj.get("id"), "")?;
        let status = exact_str(obj.get("status"), "")?;
        let period_end = period_end(obj)?;
        return Ok(Plan::Subscription {
            organization,
            subscription_id,
            plan: (!plan.is_empty()).then_some(plan),
            status,
            period_end,
        });
    }
    match kind {
        "checkout.session.completed" | "checkout.session.async_payment_succeeded" => {
            let status = obj.get("payment_status");
            let paid = matches!(status, Some(Value::String(s)) if s == "paid" || s == "no_payment_required");
            if !paid {
                return Ok(Plan::Nothing);
            }
            let Some(organization) = organization_of(obj)? else {
                return Ok(Plan::Nothing);
            };
            let customer = id_of(obj.get("customer"))?;
            let extra_credits = extra_credits_of_checkout(obj)?;
            Ok(Plan::Checkout {
                organization,
                customer,
                extra_credits,
            })
        }
        "invoice.paid" => {
            let reason = compared_str(obj.get("billing_reason"), "");
            let reason = py_compat::strip(&reason);
            if reason != "subscription_create" && reason != "subscription_cycle" {
                return Ok(Plan::Nothing);
            }
            let customer = id_of(obj.get("customer"))?;
            if customer.is_empty() {
                return Ok(Plan::Nothing);
            }
            Ok(Plan::InvoicePaid {
                customer,
                invoice_plan: plan_of_invoice(obj),
            })
        }
        // invoice.payment_failed is recorded (a log line), never enforced
        _ => Ok(Plan::Nothing),
    }
}

/// `credit_service.grant` (a positive amount; zero writes nothing).
async fn grant(
    tx: &mut sqlx::PgConnection,
    organization: uuid::Uuid,
    amount: i128,
    reason: &str,
) -> Result<(), String> {
    if amount <= 0 {
        return Ok(());
    }
    let amount = i64::try_from(amount).map_err(|_| "value out of int64 range".to_owned())?;
    sqlx::query(
        "INSERT INTO credit_ledger (id, organization_id, entry_type, amount, reason, overage) VALUES ($1, $2, 'grant', $3, $4, 0)",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(organization)
    .bind(amount)
    .bind(py_compat::head(reason, 128))
    .execute(tx)
    .await
    .map(|_| ())
    .map_err(db_error)
}

async fn apply(tx: &mut sqlx::PgConnection, plan: Plan) -> Result<(), String> {
    match plan {
        Plan::Nothing => Ok(()),
        Plan::Checkout {
            organization,
            customer,
            extra_credits,
        } => {
            if !customer.is_empty() {
                attach_customer(&mut *tx, organization, &customer)
                    .await
                    .map_err(db_error)?;
            }
            grant(tx, organization, extra_credits, "extra credits").await
        }
        Plan::Subscription {
            organization,
            subscription_id,
            plan,
            status,
            period_end,
        } => {
            let subscription = py_compat::head(py_compat::strip(&subscription_id), 255);
            sqlx::query(
                "UPDATE organizations SET stripe_subscription_id = $1, plan = coalesce($2, plan), \
                 subscription_status = $3, current_period_end = $4 WHERE id = $5",
            )
            .bind((!subscription.is_empty()).then_some(subscription))
            .bind(plan.map(|p| py_compat::head(&py_compat::strip(&p).to_lowercase(), 64)))
            .bind(py_compat::head(py_compat::strip(&status), 32))
            .bind(period_end)
            .bind(organization)
            .execute(tx)
            .await
            .map(|_| ())
            .map_err(db_error)
        }
        Plan::InvoicePaid {
            customer,
            invoice_plan,
        } => {
            let row: Option<(uuid::Uuid, String)> = sqlx::query_as(
                "SELECT id, plan FROM organizations WHERE stripe_customer_id = $1 LIMIT 1",
            )
            .bind(py_compat::strip(&customer))
            .fetch_optional(&mut *tx)
            .await
            .map_err(db_error)?;
            let Some((organization, held)) = row else {
                eprintln!("invoice paid for unknown billing customer {customer}");
                return Ok(());
            };
            let plan = if held.is_empty() { invoice_plan? } else { held };
            let included = limits_for(&plan)?[3];
            grant(tx, organization, i128::from(included), "plan allowance").await
        }
    }
}

/// `Header(alias="Stripe-Signature")` as Starlette reads it (latin-1, the first one).
fn signature_header(headers: &HeaderMap) -> String {
    headers
        .get("stripe-signature")
        .map(|v| v.as_bytes().iter().map(|&b| char::from(b)).collect())
        .unwrap_or_default()
}

/// `stripe_webhook.receive`.
pub(super) async fn webhook(req: Request) -> Response {
    const ROUTE: &str = "stripe_webhook";
    let (parts, body) = req.into_parts();
    let counted = crate::rate_limit::plan(&Request::from_parts(parts.clone(), Body::empty()));
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let Some(gateway) = stripe_gateway::gateway() else {
        eprintln!("billing webhook received but no gateway is configured");
        return reply(ROUTE, not_configured());
    };
    let too_large = || {
        reply(
            ROUTE,
            refuse(StatusCode::PAYLOAD_TOO_LARGE, "payload too large"),
        )
    };
    let declared = parts
        .headers
        .get("content-length")
        .map(|v| v.as_bytes().to_vec())
        .unwrap_or_default();
    if !declared.is_empty()
        && declared.iter().all(u8::is_ascii_digit)
        && std::str::from_utf8(&declared)
            .ok()
            .and_then(|d| d.parse::<u64>().ok())
            .is_none_or(|n| n > MAX_WEBHOOK_BODY_BYTES as u64)
    {
        return too_large();
    }
    let Ok(payload) = axum::body::to_bytes(body, MAX_WEBHOOK_BODY_BYTES).await else {
        return too_large();
    };
    let to_original = |parts, payload| to_python(Request::from_parts(parts, Body::from(payload)));
    let event = match gateway.verify_event(&payload, &signature_header(&parts.headers)) {
        Verified::Event(e) => e,
        Verified::Refused => {
            eprintln!("rejected billing webhook: signature verification failed");
            return reply(
                ROUTE,
                refuse(StatusCode::BAD_REQUEST, "signature verification failed"),
            );
        }
        Verified::Unmodelled => return to_original(parts, payload).await,
    };
    // BillingEvent(id=str(event.id), type=str(event.type), payload=event.data.object), read outside
    // the adapter's try: a missing attribute is an unhandled AttributeError
    let (Some(id), Some(kind)) = (event.get("id"), event.get("type")) else {
        return python_api::server_error(ROUTE, "AttributeError: the event has no id or type");
    };
    let Some(Value::Object(data)) = event.get("data") else {
        return python_api::server_error(ROUTE, "AttributeError: the event's data has no object");
    };
    let obj = match data.get("object") {
        Some(Value::Object(o)) => o,
        None => return python_api::server_error(ROUTE, "AttributeError: object"),
        Some(_) => return to_original(parts, payload).await,
    };
    let Ok(id) = exact_str(Some(id), "") else {
        return to_original(parts, payload).await;
    };
    let kind = match kind {
        Value::String(s) => s.clone(),
        _ => String::new(), // str() of anything else is never a handled type
    };
    if !HANDLED.contains(&kind.as_str()) {
        return reply(
            ROUTE,
            Answer::Body(json!({ "received": true, "applied": false })),
        );
    }
    let plan = match plan_event(&kind, obj) {
        Ok(p) => Ok(p),
        Err(Stop::Unmodelled) => return to_original(parts, payload).await,
        Err(Stop::Fail(e)) => Err(e),
    };
    match handle_event(&id, &kind, plan).await {
        Ok(applied) => reply(
            ROUTE,
            Answer::Body(json!({ "received": true, "applied": applied })),
        ),
        Err(e) => {
            eprintln!("billing event {id} failed to apply; asking the provider to retry: {e}");
            reply(
                ROUTE,
                refuse(
                    StatusCode::INTERNAL_SERVER_ERROR,
                    "event could not be applied",
                ),
            )
        }
    }
}

/// The idempotency claim, then the effect, in one transaction; a duplicate is `false`.
async fn handle_event(id: &str, kind: &str, plan: Result<Plan, String>) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(db_error)?;
    let claimed = sqlx::query("INSERT INTO stripe_events (id, event_type) VALUES ($1, $2)")
        .bind(id)
        .bind(py_compat::head(kind, 128))
        .execute(&mut *tx)
        .await;
    match claimed {
        Ok(_) => {}
        Err(sqlx::Error::Database(e)) if e.code().is_some_and(|c| c.starts_with("23")) => {
            eprintln!("billing event {id} already handled; ignoring duplicate delivery");
            return Ok(false);
        }
        Err(e) => return Err(db_error(e)),
    }
    apply(&mut tx, plan?).await?;
    tx.commit().await.map_err(db_error)?;
    Ok(true)
}

// ---------------------------------------------------------------------------------------------
// Admin (`api/v1/admin_billing.py`)
// ---------------------------------------------------------------------------------------------

/// `InvoiceRequest` as pydantic accepts it; `None` for what Python would refuse (it answers).
struct InvoiceBody {
    amount: i64,
    currency: String,
    description: String,
    days_until_due: i64,
    operation_id: Option<uuid::Uuid>,
}

/// `InvoiceRequest` from the validated values; `None` when the request is Python's to send.
fn invoice_body(v: &crate::validation::Values) -> Option<InvoiceBody> {
    let description = v.str("description")?.to_owned();
    let operation_id = v.uuid("operation_id");
    // the key built from the description goes out as a header; control characters there leave
    // Python's http.client but are no HTTP header value this client can write
    if operation_id.is_none() && stripe_gateway::unsendable_in_header(&description) {
        return None;
    }
    Some(InvoiceBody {
        amount: v.int("amount")?,
        currency: v.str("currency")?.to_owned(),
        description,
        days_until_due: v.int("days_until_due")?,
        operation_id,
    })
}

enum AdminAsk {
    Invoices(i64),
    Raise(InvoiceBody),
    Sweep(i64),
}

pub(super) async fn admin_route(
    route: &str,
    params: HashMap<String, String>,
    req: Request,
) -> Response {
    const ROUTE: &str = "admin_billing";
    // the query or body judged as FastAPI judges it, after `admin_dep`
    let (req, v) = match super::admin_values(route, req, &params).await {
        Ok(checked) => checked,
        Err(answer) => return answer,
    };
    let ask = match route {
        "POST /api/v1/admin/billing/organizations/{organization_id}/invoices" => {
            invoice_body(&v).map(AdminAsk::Raise)
        }
        "POST /api/v1/admin/billing/meter/sweep" => v.int("limit").map(AdminAsk::Sweep),
        _ => v.int("limit").map(AdminAsk::Invoices),
    };
    let check = admin_check(req.headers());
    if check == Admin::Allowed && ask.is_none() {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    if let Some(refused) = admin_refused(check) {
        return refused;
    }
    let Some(ask) = ask else {
        return python_api::server_error(ROUTE, "unreachable");
    };
    let org_param = params.get("organization_id").map_or("", String::as_str);
    let answer = match ask {
        AdminAsk::Invoices(limit) => read_invoices(org_param, limit).await,
        AdminAsk::Raise(body) => raise_invoice(org_param, body).await,
        AdminAsk::Sweep(limit) => report_pending_usage(limit).await.map(Answer::Body),
    };
    reply(ROUTE, answer.unwrap_or_else(Answer::Error))
}

fn organization_param(organization_id: &str) -> Result<uuid::Uuid, Answer> {
    parse_org(organization_id).map_err(|(status, detail)| Answer::Refuse(status, detail))
}

/// `read_invoices`: the provider's record, or an empty list for an organisation with no customer.
async fn read_invoices(organization_id: &str, limit: i64) -> Result<Answer, String> {
    let organization = match organization_param(organization_id) {
        Ok(o) => o,
        Err(a) => return Ok(a),
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row: Option<(Option<String>,)> =
        sqlx::query_as("SELECT stripe_customer_id FROM organizations WHERE id = $1")
            .bind(organization)
            .fetch_optional(pool)
            .await
            .map_err(db_error)?;
    let Some(customer) = row.and_then(|r| r.0).filter(|c| !c.is_empty()) else {
        return Ok(Answer::Body(json!({
            "invoices": [], "reason": "this organisation has no billing account",
        })));
    };
    let Some(gateway) = stripe_gateway::gateway() else {
        return Ok(not_configured());
    };
    let invoices = gateway
        .list_invoices(&customer, 1.max(limit.min(100)))
        .await?;
    Ok(Answer::Body(json!({ "invoices": invoices })))
}

/// `raise_invoice`: a customer made (and committed) first when there is none, then the invoice.
async fn raise_invoice(organization_id: &str, body: InvoiceBody) -> Result<Answer, String> {
    let organization = match organization_param(organization_id) {
        Ok(o) => o,
        Err(a) => return Ok(a),
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(db_error)?;
    let row: Option<(String, Option<String>)> =
        sqlx::query_as("SELECT name, stripe_customer_id FROM organizations WHERE id = $1")
            .bind(organization)
            .fetch_optional(&mut *tx)
            .await
            .map_err(db_error)?;
    let Some((name, customer)) = row else {
        return Ok(refuse(StatusCode::NOT_FOUND, "organisation not found"));
    };
    let customer_id = match customer.filter(|c| !c.is_empty()) {
        Some(c) => c,
        None => {
            let Some(gateway) = stripe_gateway::gateway() else {
                return Ok(not_configured());
            };
            let created = gateway
                .ensure_customer(&organization.to_string(), "", &name)
                .await?;
            attach_customer(&mut tx, organization, &created)
                .await
                .map_err(db_error)?;
            created
        }
    };
    tx.commit().await.map_err(db_error)?;
    let Some(gateway) = stripe_gateway::gateway() else {
        return Ok(not_configured());
    };
    let invoice = gateway
        .create_invoice(
            &customer_id,
            body.amount,
            &body.currency.to_lowercase(),
            &body.description,
            body.days_until_due,
            body.operation_id.map(|o| o.to_string()),
        )
        .await?;
    Ok(Answer::Body(json!({ "invoice": invoice })))
}

/// `metering_service.report_pending_usage`: unmetered overage reported, then stamped.
async fn report_pending_usage(limit: i64) -> Result<Value, String> {
    let Some(gateway) = stripe_gateway::gateway() else {
        return Ok(json!({ "reported": 0, "skipped": 0, "billing": "unconfigured" }));
    };
    // SWEEP_BATCH when no limit is given
    let bounded = if limit <= 0 {
        200
    } else {
        1.max(limit.min(1000))
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let mut tx = pool.begin().await.map_err(db_error)?;
    let rows: Vec<(uuid::Uuid, uuid::Uuid, i64)> = sqlx::query_as(
        "SELECT credit_ledger.id, credit_ledger.organization_id, credit_ledger.overage FROM credit_ledger \
         JOIN organizations ON organizations.id = credit_ledger.organization_id \
         WHERE credit_ledger.metered_at IS NULL AND credit_ledger.overage > 0 \
         AND organizations.stripe_customer_id IS NOT NULL AND organizations.stripe_customer_id != '' \
         ORDER BY credit_ledger.created_at ASC LIMIT $1",
    )
    .bind(bounded)
    .fetch_all(&mut *tx)
    .await
    .map_err(db_error)?;
    let mut customers: HashMap<uuid::Uuid, Option<String>> = HashMap::new();
    let (mut reported, mut skipped) = (Vec::new(), 0);
    for (id, organization, overage) in rows {
        let customer = match customers.get(&organization) {
            Some(c) => c.clone(),
            None => {
                let row: Option<(Option<String>,)> =
                    sqlx::query_as("SELECT stripe_customer_id FROM organizations WHERE id = $1")
                        .bind(organization)
                        .fetch_optional(&mut *tx)
                        .await
                        .map_err(db_error)?;
                let c = row.and_then(|r| r.0);
                customers.insert(organization, c.clone());
                c
            }
        };
        let Some(customer) = customer.filter(|c| !c.is_empty()) else {
            skipped += 1;
            continue;
        };
        match gateway
            .report_usage(&customer, overage, &id.to_string())
            .await
        {
            Ok(()) => reported.push(id),
            Err(e) => {
                eprintln!("could not report ledger entry {id} to the meter: {e}");
                skipped += 1;
            }
        }
    }
    if !reported.is_empty() {
        sqlx::query("UPDATE credit_ledger SET metered_at = $1 WHERE id = ANY($2)")
            .bind(Utc::now())
            .bind(&reported)
            .execute(&mut *tx)
            .await
            .map_err(db_error)?;
    }
    tx.commit().await.map_err(db_error)?;
    Ok(json!({ "reported": reported.len(), "skipped": skipped, "billing": "configured" }))
}
