//! Glue from the front door to `api-key-rs`: `api/v1/api_keys.py` — list, create (mint) and
//! revoke the caller's API keys, with the queries `api_key_repository` compiles to and the
//! audit lines `application/audit.py` writes.

use std::collections::HashMap;

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, Utc};
use serde_json::{Value, json};
use sqlx::Row;

use super::pagination::{canonical_cursor, cursor_for, iso, query_pairs, single};
use crate::auth::{self, Credential, Principal};
use crate::original;
use crate::python_api::{self, json as respond};

const DEFAULT_LIMIT: i64 = 25;
const NAME_MAX: usize = 128;
const IDENTIFIER_ALPHABET: &[u8] =
    b"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789";

async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => original::proxy(State(o), req).await,
        None => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

/// What one request asks for, decided before anything is counted.
enum Ask {
    List {
        limit: i64,
        before: Option<(DateTime<Utc>, uuid::Uuid)>,
    },
    Create {
        name: String,
    },
    Revoke {
        key_id: uuid::Uuid,
    },
}

/// `CreateKeyIn` as FastAPI reads it: a JSON object whose `name` is absent or a string of at most
/// 128 characters; `None` for anything Python would refuse (it answers, 422 included).
fn create_body(headers: &axum::http::HeaderMap, body: &[u8]) -> Option<String> {
    let content_type = headers
        .get("content-type")?
        .to_str()
        .ok()?
        .to_ascii_lowercase();
    if content_type.split(';').next()?.trim() != "application/json" {
        return None;
    }
    match serde_json::from_slice::<Value>(body).ok()? {
        Value::Object(m) => match m.get("name") {
            None => Some(String::new()),
            Some(Value::String(s)) if s.chars().count() <= NAME_MAX => Some(s.clone()),
            Some(_) => None,
        },
        _ => None,
    }
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if auth::needs_python(req.headers()) {
        return to_python(req).await;
    }
    let params = match crate::validation::ids_alone(&req, &params, &["key_id"], &[]) {
        Ok(canonical) => canonical,
        Err(Some(items)) => return crate::validation::refused_for_owner(req, items).await,
        Err(None) => return to_python(req).await,
    };
    let (ask, req) = match route {
        "GET /api/v1/api-keys" => {
            let Some(pairs) = query_pairs(req.uri().query()) else {
                return to_python(req).await;
            };
            let (Ok(limit), Ok(cursor)) = (single(&pairs, "limit"), single(&pairs, "cursor"))
            else {
                return to_python(req).await;
            };
            let limit = match limit {
                None => DEFAULT_LIMIT,
                Some(v) if !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()) => {
                    match v.parse() {
                        Ok(n) => n,
                        Err(_) => return to_python(req).await,
                    }
                }
                Some(_) => return to_python(req).await,
            };
            let before = match cursor.filter(|c| !c.is_empty()) {
                None => None,
                Some(c) => match canonical_cursor(c) {
                    Some(b) => Some(b),
                    None => return to_python(req).await,
                },
            };
            (Ask::List { limit, before }, req)
        }
        "POST /api/v1/api-keys" => {
            let (parts, body) = req.into_parts();
            let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
                return respond(
                    StatusCode::PAYLOAD_TOO_LARGE,
                    &json!({ "detail": "body too large" }),
                );
            };
            match create_body(&parts.headers, &bytes) {
                Some(name) => (
                    Ask::Create { name },
                    Request::from_parts(parts, Body::empty()),
                ),
                None => return to_python(Request::from_parts(parts, Body::from(bytes))).await,
            }
        }
        _ => {
            let canonical = params.get("key_id").and_then(|raw| {
                uuid::Uuid::parse_str(raw)
                    .ok()
                    .filter(|u| u.hyphenated().to_string() == *raw)
            });
            match canonical {
                Some(key_id) => (Ask::Revoke { key_id }, req),
                None => return to_python(req).await,
            }
        }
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
            return python_api::server_error("api_key", "unexpected credential");
        }
    };
    let got = match ask {
        Ask::List { limit, before } => list_keys(&principal, limit, before)
            .await
            .map(|b| (StatusCode::OK, b)),
        Ask::Create { name } => create_key(&principal, &name)
            .await
            .map(|b| (StatusCode::CREATED, b)),
        Ask::Revoke { key_id } => revoke_key(&principal, key_id)
            .await
            .map(|b| (StatusCode::OK, b)),
    };
    match got {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("api_key", e),
    }
}

/// `tenant_scope.scope` on `api_keys`: `$1` is the organisation when it is a UUID, else the owner.
fn scope(p: &Principal) -> (&'static str, String) {
    match uuid::Uuid::parse_str(&p.organization_id) {
        Ok(org) => ("api_keys.organization_id = $1::uuid", org.to_string()),
        Err(_) => ("api_keys.owner_id = $1", p.owner_id.clone()),
    }
}

fn iso_or_null(t: Option<DateTime<Utc>>) -> Value {
    t.map_or(Value::Null, |t| Value::String(iso(t)))
}

/// `list_keys` with `listing.page`.
async fn list_keys(
    p: &Principal,
    limit: i64,
    before: Option<(DateTime<Utc>, uuid::Uuid)>,
) -> Result<Value, String> {
    let bounded = pagination_rs::port::clamp_limit(limit)?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope(p);
    let base = format!(
        "SELECT api_keys.id, api_keys.name, api_keys.key_prefix, api_keys.created_at, api_keys.last_used_at, \
         api_keys.revoked_at, api_keys.expires_at FROM api_keys WHERE {where_}"
    );
    let order = " ORDER BY api_keys.created_at DESC, api_keys.id DESC";
    let rows = match before {
        None => {
            sqlx::query(&format!("{base}{order} LIMIT $2"))
                .bind(arg)
                .bind(bounded + 1)
                .fetch_all(pool)
                .await
        }
        Some((t, id)) => {
            sqlx::query(&format!(
                "{base} AND (api_keys.created_at, api_keys.id) < ($2, $3::uuid){order} LIMIT $4"
            ))
            .bind(arg)
            .bind(t)
            .bind(id)
            .bind(bounded + 1)
            .fetch_all(pool)
            .await
        }
    }
    .map_err(|e| e.to_string())?;
    let has_more = i64::try_from(rows.len()).unwrap_or(i64::MAX) > bounded;
    let window = &rows[..rows
        .len()
        .min(usize::try_from(bounded).unwrap_or(usize::MAX))];
    let col = |e: sqlx::Error| e.to_string();
    let mut items = Vec::with_capacity(window.len());
    for r in window {
        let created: Option<DateTime<Utc>> = r.try_get("created_at").map_err(col)?;
        items.push(json!({
            "id": r.try_get::<uuid::Uuid, _>("id").map_err(col)?.to_string(),
            "name": r.try_get::<String, _>("name").map_err(col)?,
            "key_prefix": r.try_get::<String, _>("key_prefix").map_err(col)?,
            "created_at": iso_or_null(created),
            "last_used_at": iso_or_null(r.try_get("last_used_at").map_err(col)?),
            "revoked_at": iso_or_null(r.try_get("revoked_at").map_err(col)?),
            "expires_at": iso_or_null(r.try_get("expires_at").map_err(col)?),
        }));
    }
    let next_cursor = match window.last() {
        Some(last) if has_more => Value::String(cursor_for(
            last.try_get("created_at").map_err(col)?,
            last.try_get("id").map_err(col)?,
        )?),
        _ => Value::Null,
    };
    Ok(json!({ "items": items, "next_cursor": next_cursor }))
}

/// `secrets.token_urlsafe(32)` and `secrets.choice` over the identifier alphabet.
fn mint() -> Result<(String, String), String> {
    let mut picks = [0u8; 64];
    let mut secret = [0u8; 32];
    getrandom::fill(&mut picks).map_err(|e| e.to_string())?;
    getrandom::fill(&mut secret).map_err(|e| e.to_string())?;
    // rejection sampling so every character of the 62-letter alphabet is equally likely
    let identifier: String = picks
        .iter()
        .filter(|&&b| b < 248)
        .take(12)
        .map(|&b| char::from(IDENTIFIER_ALPHABET[usize::from(b) % IDENTIFIER_ALPHABET.len()]))
        .collect();
    if identifier.len() != 12 {
        return Err("not enough random bytes".into());
    }
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut token = String::new();
    for chunk in secret.chunks(3) {
        let n = chunk
            .iter()
            .enumerate()
            .fold(0u32, |n, (i, &b)| n | u32::from(b) << (16 - 8 * i));
        for i in 0..=chunk.len() {
            token.push(char::from(A[(n >> (18 - 6 * i) & 63) as usize]));
        }
    }
    Ok((identifier, token))
}

/// `create_key`: `api_key_service.issue` then the `api_key.created` audit line.
async fn create_key(p: &Principal, name: &str) -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (identifier, secret) = mint()?;
    let key_prefix = format!("hx_live_{identifier}");
    let key_hash = api_key_rs::port::hash_secret(secret.clone())?;
    let key_id = uuid::Uuid::new_v4();
    let organization = uuid::Uuid::parse_str(&p.organization_id).ok();
    sqlx::query(
        "INSERT INTO api_keys (id, owner_id, organization_id, name, key_prefix, key_hash, plan) VALUES ($1, $2, $3, $4, $5, $6, '')",
    )
    .bind(key_id)
    .bind(&p.owner_id)
    .bind(organization)
    .bind(name)
    .bind(&key_prefix)
    .bind(&key_hash)
    .execute(pool)
    .await
    .map_err(|e| e.to_string())?;
    crate::audit::record(
        "api_key.created",
        "console",
        &p.organization_id,
        &key_id.to_string(),
    );
    let presented = format!("{key_prefix}_{secret}");
    Ok(
        json!({ "id": key_id.to_string(), "name": name, "key_prefix": key_prefix, "presented": presented }),
    )
}

/// `revoke_key`: `api_key_service.revoke` then, when a key was revoked, the audit line.
async fn revoke_key(p: &Principal, key_id: uuid::Uuid) -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope(p);
    let sql = format!(
        "UPDATE api_keys SET revoked_at=$3 WHERE api_keys.id = $2::uuid AND {where_} AND api_keys.revoked_at IS NULL"
    );
    let done = sqlx::query(&sql)
        .bind(arg)
        .bind(key_id)
        .bind(Utc::now())
        .execute(pool)
        .await
        .map_err(|e| e.to_string())?;
    let revoked = done.rows_affected() > 0;
    if revoked {
        crate::audit::record(
            "api_key.revoked",
            "console",
            &p.organization_id,
            &key_id.to_string(),
        );
    }
    Ok(json!({ "revoked": revoked }))
}
