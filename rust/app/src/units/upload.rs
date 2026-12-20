//! Glue from the front door to `upload-rs`: `POST /api/v1/upload/direct` (`api/v1/upload_direct.py`
//! `begin_direct_upload`): check the name and size, the caller's quotas, record the cleanup intent and
//! hand out a presigned PUT URL. Finishing the upload reads the bytes with the geometry core and stays
//! with Python.

use std::collections::HashMap;

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{Duration, Timelike, Utc};
use serde_json::{Value, json};

use crate::auth::{self, Credential, Principal};
use crate::original;
use crate::python_api::{self, int_env, json as respond};

const MAX_FILE_BYTES: i64 = 500 * 1024 * 1024;
const UPLOAD_URL_TTL_SECONDS: i64 = 30 * 60;
const STORE_DOWN: &str = "Storage is unavailable - the upload was not saved.";

async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => original::proxy(State(o), req).await,
        None => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

/// `DirectUploadIn`: a JSON object with `filename` (1 to 1024 characters) and `size_bytes` (an integer,
/// at least 0). Anything else is Python's to refuse (it answers, 422 included).
fn begin_body(headers: &axum::http::HeaderMap, body: &[u8]) -> Option<(String, i64)> {
    let content_type = headers
        .get("content-type")?
        .to_str()
        .ok()?
        .to_ascii_lowercase();
    if content_type.split(';').next()?.trim() != "application/json" {
        return None;
    }
    let Value::Object(m) = serde_json::from_slice::<Value>(body).ok()? else {
        return None;
    };
    let filename = m.get("filename")?.as_str()?;
    let raw = m.get("size_bytes")?;
    if !(raw.is_i64() || raw.is_u64()) {
        return None; // a float, string or bool: pydantic's lax rules, Python's to read
    }
    let size = raw.as_i64().filter(|n| *n >= 0)?;
    let chars = filename.chars().count();
    ((1..=1024).contains(&chars)).then(|| (filename.to_owned(), size))
}

pub async fn handle(_route: &str, _params: HashMap<String, String>, req: Request) -> Response {
    if auth::needs_python(req.headers()) {
        return to_python(req).await;
    }
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        return respond(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let Some((filename, size)) = begin_body(&parts.headers, &bytes) else {
        return to_python(Request::from_parts(parts, Body::from(bytes))).await;
    };
    let req = Request::from_parts(parts, Body::empty());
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
    match begin(&principal, &filename, size).await {
        Ok((status, body)) => respond(status, &body),
        Err(e) => respond(StatusCode::INTERNAL_SERVER_ERROR, &json!({ "detail": e })),
    }
}

/// `_too_large`: "This file is N MB" with `round` (halves to even).
fn too_large(size: i64) -> String {
    let mb = (size as f64 / (1024.0 * 1024.0)).round_ties_even().max(1.0) as i64;
    format!(
        "This file is {mb} MB. The largest file accepted is {} MB - export only the bodies you want meshed, or a lighter surface, and upload that.",
        MAX_FILE_BYTES / (1024 * 1024)
    )
}

fn iso(t: chrono::DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

/// `JobService.check_quotas`: `Some(message)` when a limit is reached (the route's 429).
async fn quota_refusal(
    tx: &mut sqlx::PgConnection,
    owner_id: &str,
) -> Result<Option<String>, sqlx::Error> {
    // the count-then-create is serialised per owner, as the original does
    sqlx::query("SELECT pg_advisory_xact_lock(hashtext($1))")
        .bind(owner_id)
        .execute(&mut *tx)
        .await?;
    let per_owner = int_env("MAX_JOBS_PER_OWNER", "5").unwrap_or(5);
    let concurrent = int_env("MAX_CONCURRENT_JOBS", "20").unwrap_or(20);
    let active = "simulation_jobs.status IN ('pending', 'queued', 'running')";
    let (mine,): (i64,) = sqlx::query_as(&format!(
        "SELECT count(*) FROM simulation_jobs WHERE simulation_jobs.owner_id = $1 AND {active}"
    ))
    .bind(owner_id)
    .fetch_one(&mut *tx)
    .await?;
    if mine >= per_owner {
        return Ok(Some(format!(
            "You already have {mine} active job(s). Wait for one to complete before submitting a new one (limit: {per_owner} per user)."
        )));
    }
    let (all,): (i64,) = sqlx::query_as(&format!(
        "SELECT count(*) FROM simulation_jobs WHERE {active}"
    ))
    .fetch_one(&mut *tx)
    .await?;
    if all >= concurrent {
        return Ok(Some(format!(
            "The system is at capacity ({all} active jobs). Please try again in a few minutes."
        )));
    }
    Ok(None)
}

/// `begin_direct_upload`.
async fn begin(p: &Principal, filename: &str, size: i64) -> Result<(StatusCode, Value), String> {
    // _checked_name: the name the upload is recorded under, and what the name alone refuses
    let named = upload_rs::port::sanitised_upload_name(filename.to_owned())?;
    let (cleaned, suffix) = (
        named["$tuple"][0].as_str().unwrap_or(""),
        named["$tuple"][1].as_str().unwrap_or(""),
    );
    let accepted = intake_formats_rs::port::is_cad(json!(suffix))?
        || intake_formats_rs::port::is_surface(json!(suffix))?;
    if !(accepted && suffix.starts_with('.') && suffix == suffix.to_lowercase()) {
        let said = intake_formats_rs::port::refusal_suffix(cleaned.to_owned())?;
        if !said.is_empty() {
            return Ok((
                StatusCode::UNPROCESSABLE_ENTITY,
                json!({ "detail": intake_formats_rs::port::unsupported_message(said)? }),
            ));
        }
    }
    if size == 0 {
        return Ok((
            StatusCode::UNPROCESSABLE_ENTITY,
            json!({ "detail": "Uploaded file is empty" }),
        ));
    }
    if size > MAX_FILE_BYTES {
        return Ok((
            StatusCode::PAYLOAD_TOO_LARGE,
            json!({ "detail": too_large(size) }),
        ));
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let quota = async {
        let mut tx = pool.begin().await?;
        let refusal = quota_refusal(&mut tx, &p.owner_id).await?;
        tx.commit().await?;
        Ok::<_, sqlx::Error>(refusal)
    }
    .await;
    match quota {
        Ok(Some(message)) => {
            return Ok((StatusCode::TOO_MANY_REQUESTS, json!({ "detail": message })));
        }
        Ok(None) => {}
        Err(_) => {
            return Ok((
                StatusCode::SERVICE_UNAVAILABLE,
                json!({ "detail": "The upload could not be started - try again in a moment." }),
            ));
        }
    }
    let source_id = uuid::Uuid::new_v4();
    let object_key = format!("sources/{source_id}");
    let organization = uuid::Uuid::parse_str(&p.organization_id).ok();
    let intent = sqlx::query(
        "INSERT INTO source_object_cleanups (id, source_id, object_key, state, owner_id, organization_id, next_attempt_at) \
         VALUES ($1, $2, $3, 'pending', $4, $5, now() + interval '6 hours') ON CONFLICT (object_key) DO NOTHING",
    )
    .bind(uuid::Uuid::new_v4())
    .bind(source_id)
    .bind(&object_key)
    .bind(&p.owner_id)
    .bind(organization)
    .execute(pool)
    .await;
    if intent.is_err() {
        return Ok((
            StatusCode::SERVICE_UNAVAILABLE,
            json!({ "detail": STORE_DOWN }),
        ));
    }
    let now = Utc::now();
    let url = crate::storage::presigned("PUT", &object_key, UPLOAD_URL_TTL_SECONDS, now);
    Ok((
        StatusCode::OK,
        json!({
            "upload_id": source_id.to_string(),
            "upload_url": url,
            "method": "PUT",
            "headers": {"Content-Type": "application/octet-stream"},
            "expires_at": iso(now + Duration::seconds(UPLOAD_URL_TTL_SECONDS)),
            "max_bytes": MAX_FILE_BYTES,
            "finalize_url": format!("/api/v1/upload/direct/{source_id}/finalize"),
        }),
    ))
}
