//! Glue from the front door to `tenant-scope-rs`: the organisation routes (`api/v1/organization.py`)
//! `GET /api/v1/organization`, `GET` and `PUT /api/v1/organization/repair-settings`
//! (`account_service.organization_view`, `application/repair_settings.py`).

use std::collections::HashMap;

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};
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
            return respond(
                StatusCode::INTERNAL_SERVER_ERROR,
                &json!({ "detail": "unexpected credential" }),
            );
        }
    };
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
        Err(e) => respond(StatusCode::INTERNAL_SERVER_ERROR, &json!({ "detail": e })),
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
