//! Glue from the front door to `upload-rs`: `POST /api/v1/upload/direct` (`api/v1/upload_direct.py`
//! `begin_direct_upload`): check the name and size, the caller's quotas, record the cleanup intent and
//! hand out a presigned PUT URL. Finishing the upload (`POST /api/v1/upload/direct/{upload_id}/finalize`)
//! is `upload_finalize.rs`, the multipart upload (`POST /api/v1/upload/step-file`) `upload_step_file.rs`: the bytes
//! are checked by the geometry service (ADR-012).

use std::collections::HashMap;

use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{Duration, Timelike, Utc};
use serde_json::{Value, json};

use crate::auth::{self, Credential, Principal};
use crate::original;
use crate::python_api::{self, int_env, json as respond};

#[path = "chat_attachments.rs"]
mod chat_attachments;
#[path = "upload_finalize.rs"]
mod upload_finalize;
#[path = "upload_step_file.rs"]
mod upload_step_file;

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

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // (the chat's attachments take `owner_dep`, not `plan_dep`; they share the step-file form's reader)
    if route == "POST /api/v1/chat/attachments" {
        return chat_attachments::handle(req).await;
    }
    // all three routes take `plan_dep`, and this glue holds every caller to the deployment's own limits
    // (`plan == ""`): a key that names a plan is Python's
    if auth::plan_needs_python(req.headers()).await {
        return to_python(req).await;
    }
    if route == "POST /api/v1/upload/direct/{upload_id}/finalize" {
        return upload_finalize::handle(route, params, req).await;
    }
    if route == "POST /api/v1/upload/step-file" {
        return upload_step_file::handle(req).await;
    }
    // `DirectUploadIn` (`filename`: 1 to 1024 characters, `size_bytes`: an int of at least 0)
    let (req, v) = match crate::validation::values_for_owner(route, req, &params).await {
        Ok(checked) => checked,
        Err(answer) => return answer,
    };
    let (Some(filename), Some(size)) = (v.str("filename").map(str::to_owned), v.int("size_bytes"))
    else {
        return to_python(req).await;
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
            return python_api::server_error("upload", "unexpected credential");
        }
    };
    match begin(&principal, &filename, size).await {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("upload", e),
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
    let per_owner = int_env("MAX_JOBS_PER_OWNER", "5").map_err(sqlx::Error::Protocol)?;
    let concurrent = int_env("MAX_CONCURRENT_JOBS", "20").map_err(sqlx::Error::Protocol)?;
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

/// `_checked_name`: the name the upload is recorded under and its suffix, or the 422 body for what the
/// name alone refuses (`name_gate`).
fn checked_name(filename: &str) -> Result<Result<(String, String), Value>, String> {
    let named = upload_rs::port::sanitised_upload_name(filename.to_owned())?;
    let (cleaned, suffix) = (
        named["$tuple"][0].as_str().unwrap_or(""),
        named["$tuple"][1].as_str().unwrap_or(""),
    );
    if !intake_formats_rs::port::accepts(suffix) {
        let said = intake_formats_rs::port::refusal_suffix(cleaned.to_owned())?;
        if !said.is_empty() {
            return Ok(Err(
                json!({ "detail": intake_formats_rs::port::unsupported_message(said)? }),
            ));
        }
    }
    Ok(Ok((cleaned.to_owned(), suffix.to_owned())))
}

/// `begin_direct_upload`.
async fn begin(p: &Principal, filename: &str, size: i64) -> Result<(StatusCode, Value), String> {
    if let Err(refusal) = checked_name(filename)? {
        return Ok((StatusCode::UNPROCESSABLE_ENTITY, refusal));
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
