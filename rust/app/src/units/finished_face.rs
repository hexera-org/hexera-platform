//! `POST /api/v1/simulation/{job_id}/faces/at` (`api/v1/simulation.py` `finished_face_at`): the CAD face under a click
//! on a finished run's mesh, so a face can be picked for "Send change". The body is read and the run's ownership and
//! part decided here; the face itself is computed by the geometry service (ADR-012, `finished_face`). Without a
//! configured service the route is Python's, decided before counting.

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};
use crate::python_api;

const THREE_NUMBERS: &str = "point_m and normal are three numbers";

/// `_vec`: `None` for no value, `Some(Ok(xyz))`, or `Some(Err(()))` for the route's 422. `Err(())` at the top: a value
/// Python's `float()` would read by its own rules (a string), left to Python.
fn vec3(v: Option<&Value>) -> Result<Option<Result<Vec<f64>, ()>>, ()> {
    let Some(v) = v.filter(|v| !v.is_null()) else {
        return Ok(None);
    };
    let Some(items) = v.as_array().filter(|a| a.len() == 3) else {
        return Ok(Some(Err(())));
    };
    let mut out = Vec::with_capacity(3);
    for x in items {
        let f = match x {
            Value::Number(n) => match n.as_f64() {
                Some(f) => f,
                None => return Err(()),
            },
            Value::Bool(b) => f64::from(u8::from(*b)),
            // float("1.5"), float("nan"): Python's own parse
            Value::String(_) => return Err(()),
            // TypeError: not a number
            _ => return Ok(Some(Err(()))),
        };
        if !f.is_finite() {
            return Ok(Some(Err(())));
        }
        out.push(f);
    }
    Ok(Some(Ok(out)))
}

/// What a click asks: the point, the normal, and the drawn patch it landed on (as sent).
type Asked = (Vec<f64>, Option<Vec<f64>>, Value);

/// What the body asks, or the route's 422 text; `Err(None)` when Python must read it.
fn read(body: &[u8], headers: &axum::http::HeaderMap) -> Result<Asked, Option<&'static str>> {
    let json_body = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    let Some(Value::Object(m)) = json_body
        .then(|| serde_json::from_slice::<Value>(body).ok())
        .flatten()
    else {
        return Err(None);
    };
    // `point, normal = _vec(point), _vec(normal)`: the point first
    let point = vec3(m.get("point_m")).map_err(|()| None)?;
    let point = match point {
        Some(Err(())) => return Err(Some(THREE_NUMBERS)),
        p => p,
    };
    let normal = match vec3(m.get("normal")).map_err(|()| None)? {
        Some(Err(())) => return Err(Some(THREE_NUMBERS)),
        Some(Ok(n)) => Some(n),
        None => None,
    };
    let Some(Ok(point)) = point else {
        return Err(Some("point_m is required"));
    };
    Ok((
        point,
        normal,
        m.get("patch").cloned().unwrap_or(Value::Null),
    ))
}

/// The run as `svc.get_job` reads it (tenant scoped), and its part's session: the session linked to the run, else
/// the run's own dispatch payload's (`_parent_intake`). `Ok(None)` for a run that is not the caller's.
async fn intake_session(p: &Principal, job_id: uuid::Uuid) -> Result<Option<String>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let (where_, arg) = super::scope("simulation_jobs", p);
    let Some(job) = sqlx::query(&format!(
        "SELECT simulation_jobs.dispatch_payload FROM simulation_jobs WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(arg)
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(col)?
    else {
        return Ok(None);
    };
    // `get_by_job_id`: scalar_one_or_none raises when two sessions name the run
    let linked: Vec<String> = sqlx::query_scalar(
        "SELECT chat_sessions.id::text FROM chat_sessions WHERE chat_sessions.job_id = $1 LIMIT 2",
    )
    .bind(job_id)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    if linked.len() > 1 {
        return Err("MultipleResultsFound: two sessions name the run".into());
    }
    if let Some(sid) = linked.into_iter().next() {
        return Ok(Some(sid));
    }
    let payload: Option<Value> = job.try_get("dispatch_payload").map_err(col)?;
    // `str(payload.get("session_id") or "")` over `dict(dispatch_payload or {})`
    let sid = match payload.filter(py_compat::truthy) {
        None => String::new(),
        Some(Value::Object(m)) => m
            .get("session_id")
            .filter(|v| py_compat::truthy(v))
            .map(py_compat::to_str)
            .unwrap_or_default(),
        Some(_) => return Err("dict() of a dispatch payload that is not a mapping".into()),
    };
    Ok(Some(sid))
}

pub async fn handle(job_id: uuid::Uuid, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        return python_api::json(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let asked = match read(&bytes, &parts.headers) {
        Err(None) => {
            return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes)))
                .await;
        }
        other => other,
    };
    let req = Request::from_parts(parts, axum::body::Body::empty());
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
            return python_api::server_error("finished_face", "unexpected credential");
        }
    };
    let (point, normal, patch) = match asked {
        Ok(a) => a,
        Err(Some(text)) => {
            return python_api::json_dumps(
                StatusCode::UNPROCESSABLE_ENTITY,
                &json!({ "detail": text }),
            );
        }
        Err(None) => return python_api::server_error("finished_face", "unreachable"),
    };
    let sid = match intake_session(&p, job_id).await {
        Ok(Some(sid)) => sid,
        Ok(None) => {
            return python_api::json_dumps(
                StatusCode::NOT_FOUND,
                &json!({ "detail": "Job not found" }),
            );
        }
        Err(e) => return python_api::server_error("finished_face", e),
    };
    if sid.is_empty() {
        return python_api::json_dumps(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "Faces cannot be picked on this part." }),
        );
    }
    let args = json!({
        "session_id": sid, "job_id": job_id.hyphenated().to_string(),
        "point_m": point, "normal": normal, "patch": patch,
    });
    match crate::geometry::call("finished_face", &args).await {
        Ok(Value::Null) => python_api::json_dumps(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "Faces cannot be picked on this part." }),
        ),
        Ok(found) => python_api::json(StatusCode::OK, &found),
        Err(e) => python_api::server_error("finished_face", e),
    }
}
