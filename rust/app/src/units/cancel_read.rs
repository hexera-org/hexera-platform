//! `POST /api/v1/simulation/{job_id}/cancel` (`api/v1/simulation.py` `cancel_job`,
//! `application/job_cancel.py`), the outcomes that change nothing: no such job for this owner (404), a
//! job already cancelled (the same answer as the cancel, `already_cancelled`), a job that finished
//! first (409). A job still going is cancelled by Python (the eviction, the terminal record, the
//! outbox, the revoke, the follow-up and the workspace hooks); that is decided before counting, from
//! the row as the cancel's lock reads it (the owner's own, within their tenant).

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};
use crate::python_api;

/// `CancelIn | None` as FastAPI reads it: no body, or an object whose `reason` is absent or a string
/// of at most 500 characters. Anything else is Python's to judge.
fn body_ok(headers: &axum::http::HeaderMap, body: &[u8]) -> bool {
    if body.is_empty() {
        return true;
    }
    let json_body = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    json_body
        && match serde_json::from_slice::<Value>(body) {
            Ok(Value::Object(m)) => match m.get("reason") {
                None => true,
                Some(Value::String(s)) => s.chars().count() <= 500,
                Some(_) => false,
            },
            _ => false,
        }
}

/// The job as `JobRepository.lock_for_owner` finds it: `(status, cancel_reason)`.
async fn peek(
    p: &Principal,
    job_id: uuid::Uuid,
) -> Result<Option<(String, Option<String>)>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = super::scope("simulation_jobs", p);
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.cancel_reason FROM simulation_jobs \
         WHERE simulation_jobs.id = $2::uuid AND simulation_jobs.owner_id = $3 AND {where_}"
    ))
    .bind(arg)
    .bind(job_id)
    .bind(&p.owner_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    row.map(|r| {
        Ok((
            r.try_get("status").map_err(col)?,
            r.try_get("cancel_reason").map_err(col)?,
        ))
    })
    .transpose()
}

pub async fn handle(job_id: uuid::Uuid, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        return python_api::json(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let req_back = |parts, bytes| Request::from_parts(parts, axum::body::Body::from(bytes));
    if !body_ok(&parts.headers, &bytes) {
        return super::to_python(req_back(parts, bytes)).await;
    }
    // decided before counting: a job still going is cancelled by Python
    let peeked = match auth::resolve(&parts.headers).await {
        Credential::Resolved(p) => match peek(&p, job_id).await {
            Ok(Some((status, _)))
                if !matches!(status.as_str(), "succeeded" | "failed" | "cancelled") =>
            {
                return super::to_python(req_back(parts, bytes)).await;
            }
            Ok(found) => Some(found),
            Err(_) => return super::to_python(req_back(parts, bytes)).await,
        },
        _ => None,
    };
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    match auth::resolve(&headers).await {
        Credential::Resolved(_) => {}
        Credential::Refused(res) => return res,
        Credential::Proxy => {
            return python_api::server_error("cancel_read", "unexpected credential");
        }
    }
    let Some(found) = peeked else {
        return python_api::server_error(
            "cancel_read",
            "the credential resolved only after counting",
        );
    };
    match found {
        None => {
            python_api::json_dumps(StatusCode::NOT_FOUND, &json!({ "detail": "Job not found" }))
        }
        Some((status, reason)) if status == "cancelled" => python_api::json(
            StatusCode::OK,
            &json!({
                "job_id": job_id.hyphenated().to_string(),
                "status": status,
                "cancel_reason": reason,
                "already_cancelled": true,
            }),
        ),
        Some((status, _)) => python_api::json_dumps(
            StatusCode::CONFLICT,
            &json!({ "detail": format!("This job has already {status}; there is nothing to cancel") }),
        ),
    }
}
