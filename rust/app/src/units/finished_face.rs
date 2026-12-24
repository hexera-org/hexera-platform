//! `POST /api/v1/simulation/{job_id}/faces/at` (`api/v1/simulation.py` `finished_face_at`): the CAD face under a click
//! on a finished run's mesh, so a face can be picked for "Send change". The body is read and the run's ownership and
//! part decided here, and the face computed here (face_map.rs `face_at`: rust/face-hits-rs over the part's stored map,
//! OpenBLAS's Haswell order), with the plain words beside the chip's label (`plain_label`), whatever the geometry
//! service. A click on a drawn mid-surface (`patch` Mid_k: the run's viewer payload names the faces it stands for), a
//! map Rust does not read and an answer FastAPI cannot write go to the geometry service when one is configured (ADR-012,
//! `finished_face`), else to Python, decided before counting.

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use super::super::message_runs::face_map::{self, Hit};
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
    let linked: Vec<(String, Option<Value>)> = sqlx::query_as(
        "SELECT chat_sessions.id::text, chat_sessions.intake_patches FROM chat_sessions WHERE chat_sessions.job_id = $1 \
         LIMIT 2",
    )
    .bind(job_id)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    if linked.len() > 1 {
        return Err("MultipleResultsFound: two sessions name the run".into());
    }
    // `parent.dispatch_payload if isinstance(parent.dispatch_payload, dict) else {}`
    let payload = match job
        .try_get::<Option<Value>, _>("dispatch_payload")
        .map_err(col)?
    {
        Some(Value::Object(m)) => m,
        _ => serde_json::Map::new(),
    };
    // `_parent_intake`'s `list(of("intake_patches", []))`: the payload's when it has the key, else the session's; a
    // truthy value list() refuses (a number, true) is Python's TypeError, a 500
    let patches = match payload.get("intake_patches") {
        Some(v) => Some(v.clone()),
        None => linked.first().and_then(|(_, v)| v.clone()),
    };
    if matches!(&patches, Some(v @ (Value::Number(_) | Value::Bool(_))) if py_compat::truthy(v)) {
        return Err("TypeError: list() of intake_patches that is no iterable".into());
    }
    if let Some((sid, _)) = linked.into_iter().next() {
        return Ok(Some(sid));
    }
    // `str(payload.get("session_id") or "")`
    let sid = payload
        .get("session_id")
        .filter(|v| py_compat::truthy(v))
        .map(py_compat::to_str)
        .unwrap_or_default();
    Ok(Some(sid))
}

/// Whether the click may be on a drawn mid-surface (`_MID_PATCH.match(str(patch or ""))`, `^Mid_\d+$`): every patch
/// spelled `Mid_...` is taken as one (its faces are read from the run's viewer payload, by Python or the service).
fn mid_patch(patch: &Value) -> bool {
    patch.as_str().is_some_and(|p| p.starts_with("Mid_"))
}

/// The face under the click, read before counting for a caller whose run it is: None when it is not read here (a
/// refused credential, a run not the caller's, no part); `Some(None)` when only Python or the service answers.
async fn foreseen(
    headers: &axum::http::HeaderMap,
    job_id: uuid::Uuid,
    asked: &Asked,
) -> Option<Option<(String, Hit)>> {
    let Credential::Resolved(p) = auth::peek(headers).await else {
        return None;
    };
    let (point, normal, patch) = asked;
    let Ok(Some(sid)) = intake_session(&p, job_id).await else {
        return None;
    };
    if sid.is_empty() {
        return None;
    }
    let (Ok(point), Ok(normal)) = (
        <[f64; 3]>::try_from(point.as_slice()),
        normal
            .as_ref()
            .map(|n| <[f64; 3]>::try_from(n.as_slice()))
            .transpose(),
    ) else {
        return Some(None);
    };
    if mid_patch(patch) {
        return Some(None);
    }
    match face_map::face_at(&sid, point, normal).await {
        Ok(Hit::Python) | Err(_) => Some(None),
        Ok(hit) => Some(Some((sid, hit))),
    }
}

pub async fn handle(job_id: uuid::Uuid, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let bytes = match face_map::read_body(body).await {
        Ok(bytes) => bytes,
        Err(whole) => return super::to_python(Request::from_parts(parts, whole)).await,
    };
    let asked = match read(&bytes, &parts.headers) {
        Err(None) => {
            return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes)))
                .await;
        }
        other => other,
    };
    // the face, read before counting (the answer after counting uses it: a map is never rewritten under its token)
    let hit = match &asked {
        Ok(a) => match foreseen(&parts.headers, job_id, a).await {
            Some(None) if !crate::geometry::configured() => {
                return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes)))
                    .await;
            }
            Some(found) => found,
            None => None,
        },
        Err(_) => None,
    };
    let again = (
        parts.method.clone(),
        parts.uri.clone(),
        parts.headers.clone(),
        bytes,
    );
    let req = Request::from_parts(parts, axum::body::Body::empty());
    let counted = crate::rate_limit::plan(&req);
    // (the plan counted with: a refund gives back exactly the keys it incremented)
    let given_back = counted.clone();
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    // (what the key's plan counted is given back with the transport's count when Python answers after all)
    let (credential, plan_count) = auth::resolve_counted(&headers).await;
    let p = match credential {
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
    let no_map = || {
        python_api::json_dumps(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "Faces cannot be picked on this part." }),
        )
    };
    match hit {
        Some((read_for, Hit::Answer(mut found))) if read_for == sid => {
            // VER-mark14: the plain words beside the chip's label
            if let Some(label) = found
                .get("label")
                .and_then(Value::as_str)
                .filter(|l| !l.is_empty())
            {
                let plain = face_hits_rs::port::plain(label);
                if let Value::Object(m) = &mut found {
                    m.insert("plain".into(), json!(plain));
                }
            }
            return python_api::json(StatusCode::OK, &found);
        }
        Some((read_for, Hit::NoMap)) if read_for == sid => return no_map(),
        _ => {}
    }
    if !crate::geometry::configured() {
        // (the run became the caller's, or its part another, only after the first read; nothing was written: the count
        // is given back and Python answers)
        let (method, uri, headers, bytes) = again;
        let mut req = Request::new(axum::body::Body::from(bytes));
        *req.method_mut() = method;
        *req.uri_mut() = uri;
        *req.headers_mut() = headers;
        auth::give_back(given_back, plan_count).await;
        return super::to_python(req).await;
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
