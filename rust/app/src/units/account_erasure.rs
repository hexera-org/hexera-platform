//! `POST /api/v1/account/erasure` (`api/v1/account.py` `request_erasure`, `privacy_service.request_erasure`):
//! the owner erases their organisation. Everything that names a person goes in one transaction; the
//! stored bytes go later, in the maintenance sweep (still Python). The audit line is written after the
//! commit, as the original writes it. A caller with an API key is Python's (its 403), decided before
//! this runs.

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, SubsecRound, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};
use crate::python_api;

/// `privacy_service.ERASED_ORGANIZATION_NAME`.
const ERASED_ORGANIZATION_NAME: &str = "Erased organisation";

/// `privacy_service.OWNER_SCOPED` with whether each model's `updated_at` moves on an update
/// (`onupdate=func.now()`), in the original's order.
const OWNER_SCOPED: [(&str, bool); 11] = [
    ("geometry_sources", false),
    ("simulation_jobs", true),
    ("chat_sessions", true),
    ("cad_repair_jobs", true),
    ("geometry_interpretations", false),
    ("capture_operations", false),
    ("artifact_reconciliations", true),
    ("source_object_cleanups", true),
    ("api_keys", false),
    ("part_builds", true),
    ("part_check_lists", true),
];

/// `chat_attachments._ERASED_KEEPS`.
const ERASED_KEEPS: [&str; 2] = ["object_key", "text_key"];

/// The JSON body `Body(embed=True)` reads: `Some(confirm_email)` for no body, or an object whose
/// `confirm_email` is absent or a string; `None` for anything pydantic would read otherwise.
fn confirm_email(headers: &axum::http::HeaderMap, body: &[u8]) -> Option<String> {
    if body.is_empty() {
        return Some(String::new());
    }
    let json_body = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    if !json_body {
        return None;
    }
    match serde_json::from_slice::<Value>(body).ok()? {
        Value::Object(m) => match m.get("confirm_email") {
            None => Some(String::new()),
            Some(Value::String(s)) => Some(s.clone()),
            Some(_) => None,
        },
        _ => None,
    }
}

fn refused(status: StatusCode, detail: &str) -> Response {
    python_api::json_dumps(status, &json!({ "detail": detail }))
}

/// Python's `datetime.isoformat()` of an aware UTC time.
fn isoformat(t: DateTime<Utc>) -> String {
    use chrono::Timelike;
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

pub async fn handle(req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        return refused(StatusCode::PAYLOAD_TOO_LARGE, "body too large");
    };
    let Some(confirm) = confirm_email(&parts.headers, &bytes) else {
        return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    };
    let req = Request::from_parts(parts, axum::body::Body::empty());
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
            return python_api::server_error("account_erasure", "unexpected credential");
        }
    };
    // typed confirmation, compared as `str.strip().lower()` on both sides
    if py_compat::strip(&confirm).to_lowercase()
        != py_compat::strip(&principal.owner_id).to_lowercase()
    {
        return refused(
            StatusCode::BAD_REQUEST,
            "Type your account's email address to confirm deletion",
        );
    }
    match erase(&principal).await {
        Ok(Ok((body, audit))) => {
            if let Some((actor, detail)) = audit {
                crate::audit::record_with(
                    "privacy.erasure_requested",
                    &actor,
                    &principal.organization_id,
                    "",
                    &detail,
                );
            }
            python_api::json_dumps(StatusCode::ACCEPTED, &body)
        }
        Ok(Err(detail)) => refused(StatusCode::CONFLICT, detail),
        Err(e) => python_api::server_error("account_erasure", e),
    }
}

/// `chat_attachments.erased_index`: each file's object keys only; `None` (JSON null) with no files.
fn erased_index(index: &Value) -> Value {
    let Value::Object(m) = index else {
        return Value::Null;
    };
    if m.is_empty() {
        return Value::Null;
    }
    let mut out = Map::new();
    for (aid, entry) in m {
        let Value::Object(e) = entry else { continue };
        let kept: Map<String, Value> = ERASED_KEEPS
            .iter()
            .filter_map(|k| {
                e.get(*k)
                    .filter(|v| py_compat::truthy(v))
                    .map(|v| ((*k).to_owned(), v.clone()))
            })
            .collect();
        out.insert(aid.clone(), Value::Object(kept));
    }
    Value::Object(out)
}

type Erased = (Value, Option<(String, Value)>);

/// `privacy_service.request_erasure` in one transaction: `Ok(Err(text))` for an `ErasureRefused`.
async fn erase(p: &Principal) -> Result<Result<Erased, &'static str>, String> {
    let at = Utc::now().trunc_subsecs(6);
    let parsed = tenant_scope_rs::port::parsed_organization_id(p.organization_id.clone())?;
    let Some(org) = parsed
        .and_then(|v| v["$uuid"].as_str().map(str::to_owned))
        .and_then(|s| uuid::Uuid::parse_str(&s).ok())
    else {
        return Ok(Err(
            "This account has no organisation to erase. Contact support.",
        ));
    };
    let owner = py_compat::strip(&p.owner_id).to_lowercase();
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let member = sqlx::query(
        "SELECT users.id::text AS id, memberships.role::text AS role FROM users \
         JOIN memberships ON memberships.user_id = users.id \
         WHERE memberships.organization_id = $1 AND users.email = $2",
    )
    .bind(org)
    .bind(&owner)
    .fetch_optional(&mut *tx)
    .await
    .map_err(col)?;
    let user_id = match member {
        Some(row) if row.try_get::<String, _>("role").map_err(col)? == "owner" => {
            row.try_get::<String, _>("id").map_err(col)?
        }
        _ => return Ok(Err("Only the organisation's owner can delete it.")),
    };
    let org_row = sqlx::query(
        "SELECT erasure_requested_at, stripe_subscription_id, subscription_status FROM organizations \
         WHERE organizations.id = $1 FOR UPDATE",
    )
    .bind(org)
    .fetch_one(&mut *tx)
    .await
    .map_err(col)?;
    if let Some(requested) = org_row
        .try_get::<Option<DateTime<Utc>>, _>("erasure_requested_at")
        .map_err(col)?
    {
        tx.commit().await.map_err(col)?;
        return Ok(Ok((
            json!({ "status": "already_requested", "requested_at": isoformat(requested) }),
            None,
        )));
    }
    let subscription: Option<String> = org_row.try_get("stripe_subscription_id").map_err(col)?;
    let status: Option<String> = org_row.try_get("subscription_status").map_err(col)?;
    let live = subscription.is_some_and(|s| !s.is_empty())
        && ["active", "trialing", "past_due", "unpaid", "incomplete"].contains(
            &py_compat::strip(status.as_deref().unwrap_or(""))
                .to_lowercase()
                .as_str(),
        );
    if live {
        return Ok(Err(
            "Cancel your subscription under Billing before deleting the account.",
        ));
    }
    // one organisation's rows: its own, and the owner's rows written before organisations existed
    let belongs = |t: &str| {
        format!("({t}.organization_id = $1 OR ({t}.organization_id IS NULL AND {t}.owner_id = $2))")
    };
    let revoked = sqlx::query(&format!(
        "UPDATE api_keys SET revoked_at = $3 WHERE {} AND api_keys.revoked_at IS NULL",
        belongs("api_keys")
    ))
    .bind(org)
    .bind(&owner)
    .bind(at)
    .execute(&mut *tx)
    .await
    .map_err(col)?
    .rows_affected();
    // every user-written column emptied; a JSON column set to None holds JSON null (none_as_null off)
    let chats = sqlx::query(&format!(
        "UPDATE chat_sessions SET messages = '[]'::jsonb, request_txt = NULL, review_brief_txt = NULL, \
         intake_patches = 'null'::jsonb, user_notes = 'null'::jsonb, llm_metadata = '[]'::jsonb, \
         engine_params = 'null'::jsonb, intake_gate = 'null'::jsonb, domain = NULL, updated_at = now() WHERE {}",
        belongs("chat_sessions")
    ))
    .bind(org)
    .bind(&owner)
    .execute(&mut *tx)
    .await
    .map_err(col)?
    .rows_affected();
    let held = sqlx::query(&format!(
        "SELECT chat_sessions.id, chat_sessions.attachments FROM chat_sessions WHERE {} AND chat_sessions.attachments IS NOT NULL",
        belongs("chat_sessions")
    ))
    .bind(org)
    .bind(&owner)
    .fetch_all(&mut *tx)
    .await
    .map_err(col)?;
    for row in &held {
        let id: uuid::Uuid = row.try_get("id").map_err(col)?;
        let index: Value = row.try_get("attachments").map_err(col)?;
        sqlx::query("UPDATE chat_sessions SET attachments = $1, updated_at = now() WHERE chat_sessions.id = $2")
            .bind(erased_index(&index))
            .bind(id)
            .execute(&mut *tx)
            .await
            .map_err(col)?;
    }
    let pseudonym = format!("erased:{org}");
    for (table, moves) in OWNER_SCOPED {
        let touched = if moves { ", updated_at = now()" } else { "" };
        sqlx::query(&format!(
            "UPDATE {table} SET owner_id = $3{touched} WHERE {}",
            belongs(table)
        ))
        .bind(org)
        .bind(&owner)
        .bind(&pseudonym)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    }
    sqlx::query(&format!(
        "UPDATE geometry_sources SET original_filename = '' WHERE {}",
        belongs("geometry_sources")
    ))
    .bind(org)
    .bind(&owner)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    sqlx::query(&format!(
        "UPDATE simulation_jobs SET dispatch_payload = 'null'::jsonb, updated_at = now() WHERE {} \
         AND simulation_jobs.status::text IN ('cancelled', 'failed', 'succeeded')",
        belongs("simulation_jobs")
    ))
    .bind(org)
    .bind(&owner)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    sqlx::query("DELETE FROM organization_meshing_standards WHERE organization_meshing_standards.organization_id = $1")
        .bind(org)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    let users: Vec<uuid::Uuid> = sqlx::query_scalar(
        "SELECT users.id FROM users WHERE users.id IN (SELECT memberships.user_id FROM memberships WHERE memberships.organization_id = $1)",
    )
    .bind(org)
    .fetch_all(&mut *tx)
    .await
    .map_err(col)?;
    sqlx::query("DELETE FROM memberships WHERE memberships.organization_id = $1")
        .bind(org)
        .execute(&mut *tx)
        .await
        .map_err(col)?;
    for user in &users {
        // a person who also belongs to another organisation keeps their account there
        let elsewhere = sqlx::query(
            "SELECT memberships.id FROM memberships WHERE memberships.user_id = $1 LIMIT 1",
        )
        .bind(user)
        .fetch_optional(&mut *tx)
        .await
        .map_err(col)?;
        if elsewhere.is_none() {
            sqlx::query("DELETE FROM users WHERE users.id = $1")
                .bind(user)
                .execute(&mut *tx)
                .await
                .map_err(col)?;
        }
    }
    sqlx::query(
        "UPDATE organizations SET name = $2, slug = $3, erasure_requested_at = $4 WHERE organizations.id = $1",
    )
    .bind(org)
    .bind(ERASED_ORGANIZATION_NAME)
    .bind(format!("erased-{org}"))
    .bind(at)
    .execute(&mut *tx)
    .await
    .map_err(col)?;
    tx.commit().await.map_err(col)?;
    let detail = json!({ "api_keys_revoked": revoked, "conversations_scrubbed": chats, "users_removed": users.len() });
    Ok(Ok((
        json!({ "status": "requested", "requested_at": isoformat(at) }),
        Some((user_id, detail)),
    )))
}
