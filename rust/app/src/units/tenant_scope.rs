//! Glue from the front door to `tenant-scope-rs`: the organisation routes (`api/v1/organization.py`)
//! `GET /api/v1/organization`, `GET` and `PUT /api/v1/organization/repair-settings`
//! (`account_service.organization_view`, `application/repair_settings.py`), and the account export
//! `GET /api/v1/account/export` (`privacy_service.export_account`, in `account_export.rs`).

use std::collections::HashMap;

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};

#[path = "account_export.rs"]
mod account_export;
#[path = "export_columns.rs"]
mod export_columns;
use crate::original;
use crate::python_api::{self, json as respond};

const NO_ORGANISATION: &str = "No organisation to hold a meshing standard.";
const ADMIN_ROLE: &str = "owner";

async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => original::proxy(State(o), req).await,
        None => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

/// `RepairSettingsIn`: a JSON object whose `auto_accept_repairs` is a JSON boolean. Anything else
/// (missing, `"yes"`, `1`: pydantic's lax forms) goes to Python, which answers it.
fn repair_body(headers: &axum::http::HeaderMap, body: &[u8]) -> Option<bool> {
    let content_type = headers
        .get("content-type")?
        .to_str()
        .ok()?
        .to_ascii_lowercase();
    if content_type.split(';').next()?.trim() != "application/json" {
        return None;
    }
    match serde_json::from_slice::<Value>(body).ok()? {
        Value::Object(m) => m.get("auto_accept_repairs")?.as_bool(),
        _ => None,
    }
}

pub async fn handle(route: &str, _params: HashMap<String, String>, req: Request) -> Response {
    if auth::needs_python(req.headers()) {
        return to_python(req).await;
    }
    if route == "POST /api/v1/ws/ticket" {
        return ws_ticket(req).await;
    }
    let (allowed, req) = if route.starts_with("PUT") {
        let (parts, body) = req.into_parts();
        let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
            return respond(
                StatusCode::PAYLOAD_TOO_LARGE,
                &json!({ "detail": "body too large" }),
            );
        };
        match repair_body(&parts.headers, &bytes) {
            Some(allowed) => (Some(allowed), Request::from_parts(parts, Body::empty())),
            None => return to_python(Request::from_parts(parts, Body::from(bytes))).await,
        }
    } else {
        (None, req)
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
            return python_api::server_error("tenant_scope", "unexpected credential");
        }
    };
    if route == "GET /api/v1/account/export" {
        return match account_export::export(&principal).await {
            Ok(res) => res,
            Err(e) => python_api::server_error("account_export", e),
        };
    }
    let got = match (route, allowed) {
        ("GET /api/v1/organization", _) => {
            organization(&principal).await.map(|b| (StatusCode::OK, b))
        }
        (_, None) => repair_view(&principal).await.map(|v| match v {
            Some(b) => (StatusCode::OK, b),
            None => (StatusCode::NOT_FOUND, json!({ "detail": NO_ORGANISATION })),
        }),
        (_, Some(allowed)) => save_repair(&principal, allowed).await,
    };
    match got {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("tenant_scope", e),
    }
}

struct View {
    /// (id, name, slug, repair_auto_accept_allowed) when the caller belongs to the organisation.
    organization: Option<(String, Option<String>, Option<String>, bool)>,
    /// (email, name, role)
    members: Vec<(String, String, String)>,
}

/// `account_service.organization_view`.
async fn view(p: &Principal) -> Result<View, String> {
    let degraded = || View {
        organization: None,
        members: vec![(p.owner_id.clone(), p.owner_id.clone(), ADMIN_ROLE.into())],
    };
    let parsed = tenant_scope_rs::port::parsed_organization_id(p.organization_id.clone())?;
    let Some(parsed) = parsed.and_then(|v| {
        v["$uuid"]
            .as_str()
            .and_then(|s| uuid::Uuid::parse_str(s).ok())
    }) else {
        return Ok(degraded());
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let own: Option<(uuid::Uuid,)> = sqlx::query_as(
        "SELECT memberships.organization_id FROM memberships JOIN users ON users.id = memberships.user_id \
         WHERE users.email = lower($1) ORDER BY memberships.created_at ASC LIMIT 1",
    )
    .bind(p.owner_id.trim())
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    if own.map(|(o,)| o) != Some(parsed) {
        return Ok(degraded());
    }
    let row = sqlx::query(
        "SELECT id, name, slug, repair_auto_accept_allowed FROM organizations WHERE id = $1",
    )
    .bind(parsed)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let organization = match row {
        Some(r) => Some((
            r.try_get::<uuid::Uuid, _>("id").map_err(col)?.to_string(),
            r.try_get::<Option<String>, _>("name").map_err(col)?,
            r.try_get::<Option<String>, _>("slug").map_err(col)?,
            r.try_get::<Option<bool>, _>("repair_auto_accept_allowed")
                .map_err(col)?
                .unwrap_or(false),
        )),
        None => None,
    };
    let rows = sqlx::query(
        "SELECT users.email, users.name, memberships.role::text AS role FROM users JOIN memberships ON memberships.user_id = users.id \
         WHERE memberships.organization_id = $1::uuid ORDER BY memberships.created_at ASC",
    )
    .bind(parsed)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let mut members = Vec::with_capacity(rows.len());
    for r in rows {
        let email: String = r.try_get("email").map_err(col)?;
        let name: Option<String> = r.try_get("name").map_err(col)?;
        let name = name
            .filter(|n| !n.is_empty())
            .unwrap_or_else(|| email.clone());
        members.push((email, name, r.try_get::<String, _>("role").map_err(col)?));
    }
    Ok(View {
        organization,
        members,
    })
}

/// `read_organization`.
async fn organization(p: &Principal) -> Result<Value, String> {
    let v = view(p).await?;
    let organization = v.organization.map_or(
        Value::Null,
        |(id, name, slug, _)| json!({ "id": id, "name": name, "slug": slug }),
    );
    let members: Vec<Value> = v
        .members
        .into_iter()
        .map(|(email, name, role)| json!({ "email": email, "name": name, "role": role }))
        .collect();
    Ok(json!({ "organization": organization, "members": members }))
}

/// `repair_settings.view`.
async fn repair_view(p: &Principal) -> Result<Option<Value>, String> {
    let v = view(p).await?;
    let Some((_, _, _, allowed)) = v.organization else {
        return Ok(None);
    };
    let owner = p.owner_id.to_lowercase();
    let role = v
        .members
        .iter()
        .find(|(email, _, _)| email.to_lowercase() == owner)
        .map_or("", |(_, _, r)| r.as_str());
    Ok(Some(
        json!({ "auto_accept_repairs": allowed, "can_change": role == ADMIN_ROLE }),
    ))
}

/// `save_repair_settings` (`repair_settings.set_bypass_allowed`, then the audit line).
async fn save_repair(p: &Principal, allowed: bool) -> Result<(StatusCode, Value), String> {
    let Some(current) = repair_view(p).await? else {
        return Ok((StatusCode::NOT_FOUND, json!({ "detail": NO_ORGANISATION })));
    };
    if current["can_change"] != json!(true) {
        return Ok((
            StatusCode::FORBIDDEN,
            json!({ "detail": "only the organisation's owner can change its repair settings" }),
        ));
    }
    let org = uuid::Uuid::parse_str(&p.organization_id).map_err(|e| e.to_string())?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    sqlx::query(
        "UPDATE organizations SET repair_auto_accept_allowed=$1 WHERE organizations.id = $2",
    )
    .bind(allowed)
    .bind(org)
    .execute(pool)
    .await
    .map_err(|e| e.to_string())?;
    crate::audit::record_with(
        "repair_settings.saved",
        "console",
        &p.organization_id,
        "",
        &json!({ "auto_accept_repairs": allowed }),
    );
    Ok((
        StatusCode::OK,
        json!({ "auto_accept_repairs": allowed, "can_change": current["can_change"] }),
    ))
}

/// `_UUID_RE` (version-4 UUID, any letter case) without the trailing newline Python's `$` also lets
/// through: such an id is Python's to answer.
fn v4_uuid(s: &str) -> bool {
    let b = s.as_bytes();
    let hex = |i: usize| b[i].is_ascii_hexdigit();
    b.len() == 36
        && [8, 13, 18, 23].iter().all(|&i| b[i] == b'-')
        && (0..36).filter(|i| ![8, 13, 18, 23].contains(i)).all(hex)
        && b[14] == b'4'
        && matches!(b[19].to_ascii_lowercase(), b'8' | b'9' | b'a' | b'b')
}

/// `POST /api/v1/ws/ticket` (`api/v1/ws.py` `issue_ws_ticket`): a one-use, 30-second ticket for one
/// job's live stream, stored as `adapters/ws_ticket/redis.py` stores it.
async fn ws_ticket(req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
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
    let job_id = json_body
        .then(|| serde_json::from_slice::<Value>(&bytes).ok())
        .flatten()
        .and_then(|v| v.get("job_id").and_then(Value::as_str).map(str::to_owned))
        .filter(|j| !j.ends_with('\n'));
    let Some(job_id) = job_id else {
        return to_python(Request::from_parts(parts, Body::from(bytes))).await;
    };
    let req = Request::from_parts(parts, Body::empty());
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let p = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => {
            return python_api::server_error("tenant_scope", "unexpected credential");
        }
    };
    if !v4_uuid(&job_id) {
        return respond(
            StatusCode::UNPROCESSABLE_ENTITY,
            &json!({ "detail": "Invalid job_id format" }),
        );
    }
    let Some(pool) = crate::db::pool() else {
        return python_api::server_error("tenant_scope", "database settings unreadable");
    };
    let (where_, arg) = match uuid::Uuid::parse_str(&p.organization_id) {
        Ok(org) => (
            "simulation_jobs.organization_id = $1::uuid",
            org.to_string(),
        ),
        Err(_) => ("simulation_jobs.owner_id = $1", p.owner_id.clone()),
    };
    let found: Result<Option<(uuid::Uuid,)>, _> =
        sqlx::query_as(&format!("SELECT simulation_jobs.id FROM simulation_jobs WHERE simulation_jobs.id = $2::uuid AND {where_}"))
            .bind(arg)
            .bind(job_id.to_lowercase())
            .fetch_optional(pool)
            .await;
    match found {
        Ok(Some(_)) => {}
        Ok(None) => {
            return respond(
                StatusCode::NOT_FOUND,
                &json!({ "detail": "Job not found or access denied" }),
            );
        }
        Err(e) => {
            return python_api::server_error("tenant_scope", e);
        }
    }
    match issue_ticket(&p.owner_id, &job_id).await {
        Ok(ticket) => respond(
            StatusCode::OK,
            &json!({ "ticket": ticket, "expires_in_seconds": 30 }),
        ),
        Err(_) => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "Live updates are temporarily unavailable - please retry shortly." }),
        ),
    }
}

/// `RedisWsTicketStore.issue`: `secrets.token_urlsafe(32)` under `<prefix>wsticket:<ticket>`, value
/// `owner\0job`, expiring after 30 seconds.
async fn issue_ticket(owner_id: &str, job_id: &str) -> Result<String, String> {
    let mut raw = [0u8; 32];
    getrandom::fill(&mut raw).map_err(|e| e.to_string())?;
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut ticket = String::new();
    for chunk in raw.chunks(3) {
        let n = chunk
            .iter()
            .enumerate()
            .fold(0u32, |n, (i, &b)| n | u32::from(b) << (16 - 8 * i));
        for i in 0..=chunk.len() {
            ticket.push(char::from(A[(n >> (18 - 6 * i) & 63) as usize]));
        }
    }
    let prefix = crate::python_api::optional_env("REDIS_KEY_PREFIX", "");
    let client = redis::Client::open(crate::python_api::optional_env(
        "REDIS_URL",
        "redis://localhost:6379/0",
    ))
    .map_err(|e| e.to_string())?;
    let mut conn = client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())?;
    let _: () = redis::cmd("SET")
        .arg(format!("{prefix}wsticket:{ticket}"))
        .arg(format!("{owner_id}\0{job_id}"))
        .arg("EX")
        .arg(30)
        .query_async(&mut conn)
        .await
        .map_err(|e| e.to_string())?;
    Ok(ticket)
}
