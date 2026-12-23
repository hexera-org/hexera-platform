//! Who is calling: `api/security.py` `resolve_principal` for header credentials (`X-User-Id`,
//! `X-User-Sig`, `X-API-Key`). A bearer API key is not ported yet: `Credential::Proxy` tells the
//! route to hand the request to Python.

use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use hmac::{Hmac, Mac};
use sha2::Sha256;

use crate::python_api::{json, optional_env};

/// The resolved caller.
pub struct Principal {
    pub owner_id: String,
    pub organization_id: String,
}

pub enum Credential {
    Resolved(Principal),
    /// An HTTPException the original raises, as its response.
    Refused(Response),
    /// A credential only the Python API handles yet.
    Proxy,
}

pub(crate) fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// A header as Starlette reads it (latin-1), `None` when absent.
pub(crate) fn header(h: &HeaderMap, name: &str) -> Option<String> {
    h.get(name)
        .map(|v| v.as_bytes().iter().map(|&b| char::from(b)).collect())
}

fn refuse(detail: &str) -> Credential {
    Credential::Refused(json(
        StatusCode::UNAUTHORIZED,
        &serde_json::json!({ "detail": detail }),
    ))
}

/// `hmac.compare_digest` on two `str` (non-ASCII text never matches; Python raises, which the
/// framework turns into the same refusal path the caller sees as a mismatch).
fn same(a: &str, b: &str) -> bool {
    a.len() == b.len()
        && a.bytes()
            .zip(b.bytes())
            .fold(0u8, |acc, (x, y)| acc | (x ^ y))
            == 0
}

fn expected_user_sig(secret: &str, user_id: &str) -> String {
    let Ok(mut mac) = Hmac::<Sha256>::new_from_slice(secret.as_bytes()) else {
        return String::new();
    };
    mac.update(user_id.as_bytes());
    mac.finalize()
        .into_bytes()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// Whether the credential is one only the Python API handles yet (a bearer API key). Decided from
/// the headers alone, before anything is counted, so a request handed to Python is counted once.
pub fn needs_python(h: &HeaderMap) -> bool {
    let authorization = header(h, "authorization").unwrap_or_default();
    let (scheme, value) = py_strip(&authorization)
        .split_once(' ')
        .unwrap_or((py_strip(&authorization), ""));
    scheme.to_lowercase() == "bearer" && !py_strip(value).is_empty() || compare_raises(h)
}

/// `verify_identity` compares the key (and the signature) with `hmac.compare_digest`, which raises
/// on text that is not ASCII: Python answers those with its blameless 500, so they are Python's.
fn compare_raises(h: &HeaderMap) -> bool {
    let set = |name: &str| !crate::python_api::optional_env(name, "").is_empty();
    let non_ascii = |name: &str| header(h, name).is_some_and(|v| !v.is_empty() && !v.is_ascii());
    // a configured key that is not ASCII makes every compare raise
    let key = crate::python_api::optional_env("MESH_API_KEY", "");
    (!key.is_empty() && !key.is_ascii())
        || (set("MESH_API_KEY") && non_ascii("x-api-key"))
        || (set("USER_TOKEN_SECRET")
            && header(h, "x-user-id").is_some_and(|v| !py_strip(&v).is_empty())
            && non_ascii("x-user-sig"))
}

/// `resolve_principal`.
pub async fn resolve(h: &HeaderMap) -> Credential {
    let authorization = header(h, "authorization").unwrap_or_default();
    let (scheme, value) = py_strip(&authorization)
        .split_once(' ')
        .unwrap_or((py_strip(&authorization), ""));
    if scheme.to_lowercase() == "bearer" && !py_strip(value).is_empty() {
        return Credential::Proxy;
    }
    let owner_id = match verify_identity(h) {
        Ok(owner_id) => owner_id,
        Err(words) => return refuse(words),
    };
    let secret = optional_env("USER_TOKEN_SECRET", "");
    let organization_id = organization_for(&owner_id).await;
    if organization_id.is_empty() && !secret.is_empty() && account_missing(&owner_id).await {
        return refuse("Invalid or expired session");
    }
    Credential::Resolved(Principal {
        owner_id,
        organization_id,
    })
}

/// `api/security.verify_identity`: the caller's owner id from `X-API-Key`, `X-User-Id` and `X-User-Sig`, or the
/// refusal's words (its 401). A caller whose compare would raise in Python is Python's (`needs_python`).
pub fn verify_identity(h: &HeaderMap) -> Result<String, &'static str> {
    verify(
        header(h, "x-api-key"),
        header(h, "x-user-id"),
        header(h, "x-user-sig"),
    )
}

/// `verify_identity(x_api_key, x_user_id, x_user_sig)` over the three values as given (the job stream strips the id
/// and the signature first).
pub fn verify(
    x_api_key: Option<String>,
    x_user_id: Option<String>,
    x_user_sig: Option<String>,
) -> Result<String, &'static str> {
    let mesh_api_key = optional_env("MESH_API_KEY", "");
    if !mesh_api_key.is_empty()
        && !x_api_key
            .as_deref()
            .is_some_and(|k| !k.is_empty() && same(k, &mesh_api_key))
    {
        return Err("Invalid or missing X-API-Key header");
    }
    let user_id = x_user_id
        .map(|u| py_strip(&u).to_owned())
        .unwrap_or_default();
    let secret = optional_env("USER_TOKEN_SECRET", "");
    if !secret.is_empty() {
        if user_id.is_empty() {
            return Err("Missing X-User-Id header");
        }
        let sig = x_user_sig.unwrap_or_default();
        if sig.is_empty() || !same(&sig, &expected_user_sig(&secret, &user_id)) {
            return Err("Invalid or missing X-User-Sig for the given X-User-Id");
        }
        return Ok(user_id);
    }
    Ok(if !user_id.is_empty() {
        user_id
    } else {
        x_api_key
            .filter(|k| !k.is_empty())
            .unwrap_or_else(|| "dev-user".into())
    })
}

/// `security._organization_for`: `account_service.organization_id_for_owner`; "" when there is none, and "" (logged) when
/// the lookup fails, as Python fails open to owner scope.
async fn organization_for(owner_id: &str) -> String {
    let Some(pool) = crate::db::pool() else {
        return String::new();
    };
    if owner_id.is_empty() {
        return String::new();
    }
    let row: Result<Option<(uuid::Uuid,)>, _> = sqlx::query_as(
        "SELECT memberships.organization_id FROM memberships JOIN users ON users.id = memberships.user_id \
         WHERE users.email = lower($1) ORDER BY memberships.created_at ASC LIMIT 1",
    )
    .bind(py_strip(owner_id))
    .fetch_optional(pool)
    .await;
    match row {
        Ok(found) => found.map(|(id,)| id.to_string()).unwrap_or_default(),
        Err(_) => {
            // `security._organization_for`: fail open to owner scope, logged at error so it pages
            // somebody; neither the owner nor the error's text (it can carry a DSN) is written
            eprintln!(
                "ERROR could not resolve an organisation - scoping on owner alone, and any write in this \
                 request will be stamped with the owner only (DatabaseError)"
            );
            String::new()
        }
    }
}

/// `_refuse_unless_account_exists`: true only when the lookup ran and found no user.
async fn account_missing(owner_id: &str) -> bool {
    let Some(pool) = crate::db::pool() else {
        return false;
    };
    let row: Result<Option<(uuid::Uuid,)>, _> =
        sqlx::query_as("SELECT users.id FROM users WHERE users.email = lower($1)")
            .bind(py_strip(owner_id))
            .fetch_optional(pool)
            .await;
    matches!(row, Ok(None))
}
