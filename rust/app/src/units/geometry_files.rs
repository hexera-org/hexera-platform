//! The stored files of a session's geometry check that the stage reads as they are
//! (`api/v1/geometry.py` `get_check_skin`, `get_check_edge_health`, `get_check_shell_surface`,
//! `get_check_parts_model`): nothing about the CAD is read here, the bytes the worker stored are
//! handed through. Behind the owner credential; the session must be the caller's
//! (`_owned_session`).

use axum::extract::Request;
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use serde_json::json;

use super::super::message_runs::face_map;
use crate::auth::{self, Credential};
use crate::python_api;

/// `geometry_check.check_object_key`.
fn check_key(session_id: uuid::Uuid, name: &str) -> String {
    format!("sessions/{session_id}/geometry_check/{name}")
}

fn refused(status: StatusCode, detail: &str) -> Response {
    python_api::json(status, &json!({ "detail": detail }))
}

fn bytes(body: Vec<u8>, media_type: &'static str, cached: bool) -> Response {
    let mut res = (StatusCode::OK, axum::body::Body::from(body)).into_response();
    let h = res.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static(media_type));
    if cached {
        h.insert(
            header::CACHE_CONTROL,
            HeaderValue::from_static("private, max-age=3600"),
        );
    }
    res.extensions_mut().insert(python_api::AnsweredHere);
    python_api::with_security_headers(res)
}

/// `_owned_session`: whether the session is the caller's (tenant scoped).
async fn owned(p: &auth::Principal, session_id: uuid::Uuid) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = super::scope("chat_sessions", p);
    sqlx::query(&format!(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(session_id)
    .fetch_optional(pool)
    .await
    .map(|row| row.is_some())
    .map_err(|e| e.to_string())
}

pub async fn handle(route: &str, session_id: uuid::Uuid, req: Request) -> Response {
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
            return python_api::server_error("geometry_files", "unexpected credential");
        }
    };
    let checked = route.ends_with("/skin")
        || route.ends_with("/edge-health")
        || route.ends_with("/shell-surface");
    match owned(&p, session_id).await {
        Ok(true) => {}
        Ok(false) => return refused(StatusCode::NOT_FOUND, "Session not found"),
        Err(e) => return python_api::server_error("geometry_files", e),
    }
    if checked {
        let (file, missing) = if route.ends_with("/skin") {
            (
                "skin.json",
                "No skin has been stored for this session's geometry check",
            )
        } else if route.ends_with("/shell-surface") {
            // `get_check_shell_surface`: the mid-surface overlay cad/shell_preview stored
            (
                "shell/overlay.json",
                "No mid-surface has been stored for this session's part",
            )
        } else {
            (
                "edge_health.json",
                "No edge health has been stored for this session's geometry check",
            )
        };
        // ObjectNotFound is the 404; any other store failure is unhandled (the blameless 500)
        return match crate::storage::read_object(&check_key(session_id, file)).await {
            Ok(raw) if file == "edge_health.json" => bytes(
                health_shown(session_id, raw).await,
                "application/json",
                false,
            ),
            Ok(raw) => bytes(raw, "application/json", false),
            Err(crate::storage::ReadError::NotFound) => refused(StatusCode::NOT_FOUND, missing),
            Err(e) => python_api::server_error("geometry_files", e.class()),
        };
    }
    // `card_picture` / `model_bytes`: any failure reads as absent
    if route.ends_with("/parts/model") {
        return match crate::storage::read_object(&check_key(session_id, "parts/model.json")).await {
            Ok(raw) => bytes(raw, "application/json", true),
            Err(_) => refused(StatusCode::NOT_FOUND, "No parts model for this session"),
        };
    }
    python_api::server_error("geometry_files", "a route no file is stored for")
}

/// `_health_shown`: the stored Health payload with an assembly's own findings left out; the bytes as they are for a
/// single part, or when the check or the payload cannot be read.
async fn health_shown(session_id: uuid::Uuid, raw: Vec<u8>) -> Vec<u8> {
    let stored = crate::storage::read_object(&check_key(session_id, "scout.json")).await;
    let filtered = || {
        let check = crate::stored_json::loads(&stored.ok()?)?;
        let check = if py_compat::truthy(&check) {
            check
        } else {
            json!({})
        };
        let facts = crate::stored_json::dict(&check)?.get("facts").cloned();
        let facts = facts.filter(py_compat::truthy).unwrap_or_else(|| json!({}));
        let codes = fea_check_rs::port::own_codes(&facts).ok()?;
        if codes.is_empty() {
            return None;
        }
        let mut payload = crate::stored_json::loads(&raw)?;
        crate::stored_json::dict(&payload)?;
        let left_out = edge_health_rs::port::without_codes(&mut payload, codes).ok()?;
        left_out.then(|| crate::stored_json::dumps(&payload).into_bytes())
    };
    filtered().unwrap_or(raw)
}

/// `FaceAtIn` as pydantic reads it, for the plain bodies: `point_m` three JSON numbers, `normal` absent, null or three
/// JSON numbers. Anything else (strings pydantic would convert, other lengths) is Python's to judge.
fn face_at_body(
    headers: &axum::http::HeaderMap,
    body: &[u8],
) -> Option<(Vec<f64>, Option<Vec<f64>>)> {
    let json_body = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    let serde_json::Value::Object(m) = json_body
        .then(|| serde_json::from_slice::<serde_json::Value>(body).ok())
        .flatten()?
    else {
        return None;
    };
    let three = |v: &serde_json::Value| -> Option<Vec<f64>> {
        let items = v.as_array().filter(|a| a.len() == 3)?;
        items
            .iter()
            .map(|x| x.is_number().then(|| x.as_f64()).flatten())
            .collect()
    };
    let point = three(m.get("point_m")?)?;
    let normal = match m.get("normal") {
        None | Some(serde_json::Value::Null) => None,
        Some(v) => Some(three(v)?),
    };
    Some((point, normal))
}

/// The session as `_owned_session` reads it: `Some(job_id)` (the run it started, if any) when it is the caller's.
async fn owned_job(
    p: &auth::Principal,
    session_id: uuid::Uuid,
) -> Result<Option<Option<String>>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = super::scope("chat_sessions", p);
    let row: Option<(Option<String>,)> = sqlx::query_as(&format!(
        "SELECT chat_sessions.job_id::text FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(session_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok(row.map(|(job,)| job))
}

/// `POST /api/v1/geometry/{session_id}/check/faces/at` (`check_face_at`): the face under a click on the settled stage
/// (`face_pick.face_at`), computed here (face_map.rs `face_at`: rust/face-hits-rs over the stored map, OpenBLAS's
/// Haswell order) whatever the geometry service. Decided before counting, for a caller whose session it is and whose
/// run has not started: a map Rust does not read, or an answer FastAPI cannot write, goes to the geometry service when
/// one is configured (after counting, as before), else to Python before counting.
pub async fn face_at(session_id: uuid::Uuid, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let bytes = match face_map::read_body(body).await {
        Ok(bytes) => bytes,
        Err(whole) => return super::to_python(Request::from_parts(parts, whole)).await,
    };
    let Some((point, normal)) = face_at_body(&parts.headers, &bytes) else {
        return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    };
    let (Ok(point), Ok(normal)) = (
        <[f64; 3]>::try_from(point.as_slice()),
        normal
            .map(|n| <[f64; 3]>::try_from(n.as_slice()))
            .transpose(),
    ) else {
        return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    };
    let sid = session_id.hyphenated().to_string();
    // the face, read before counting for a caller whose session it is and whose run has not started (the answer
    // after counting uses it: the map is kept under a new token each time, never rewritten)
    let mut hit = None;
    if let Credential::Resolved(p) = auth::peek(&parts.headers).await
        && let Ok(Some(None)) = owned_job(&p, session_id).await
    {
        match face_map::face_at(&sid, point, normal).await {
            Ok(face_map::Hit::Python) | Err(_) => {
                if !crate::geometry::configured() {
                    return super::to_python(Request::from_parts(
                        parts,
                        axum::body::Body::from(bytes),
                    ))
                    .await;
                }
            }
            Ok(found) => hit = Some(found),
        }
    }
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
            return python_api::server_error("geometry_files", "unexpected credential");
        }
    };
    match owned_job(&p, session_id).await {
        Ok(Some(None)) => {}
        Ok(Some(Some(_))) => {
            return python_api::json_dumps(
                StatusCode::CONFLICT,
                &json!({ "detail": "The run has already started, so faces cannot be picked for it." }),
            );
        }
        Ok(None) => {
            return python_api::json_dumps(
                StatusCode::NOT_FOUND,
                &json!({ "detail": "Session not found" }),
            );
        }
        Err(e) => return python_api::server_error("geometry_files", e),
    }
    let no_map = || {
        python_api::json_dumps(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "Faces cannot be picked on this part." }),
        )
    };
    // (read now when the session became the caller's, or its run unstarted, only after the first read)
    let hit = match hit {
        Some(hit) => hit,
        None => face_map::face_at(&sid, point, normal)
            .await
            .unwrap_or(face_map::Hit::Python),
    };
    match hit {
        face_map::Hit::Answer(found) => return python_api::json(StatusCode::OK, &found),
        face_map::Hit::NoMap => return no_map(),
        face_map::Hit::Python => {}
    }
    if !crate::geometry::configured() {
        // nothing was written: the count is given back and Python answers
        let (method, uri, headers, bytes) = again;
        let mut req = Request::new(axum::body::Body::from(bytes));
        *req.method_mut() = method;
        *req.uri_mut() = uri;
        *req.headers_mut() = headers;
        auth::give_back(given_back, plan_count).await;
        return super::to_python(req).await;
    }
    let args = json!({ "session_id": sid, "point_m": point, "normal": normal });
    match crate::geometry::call("face_at", &args).await {
        Ok(serde_json::Value::Null) => no_map(),
        Ok(found) => python_api::json(StatusCode::OK, &found),
        Err(e) => python_api::server_error("geometry_files", e),
    }
}

/// `GET /api/v1/geometry/{session_id}/check/thickness` (`get_check_thickness`) with the check on: the wall measured
/// under every face, from the stored FEA measurement on the kept face map, computed by the geometry service
/// (`wall_map.payload`). The caller has checked the switch is on and a service is configured.
pub async fn thickness(session_id: uuid::Uuid, req: Request) -> Response {
    stage_view(
        session_id,
        req,
        "wall_map",
        "No wall thickness was measured for this part.",
    )
    .await
}

/// `GET /api/v1/geometry/{session_id}/check/plan-sizes` (`get_check_plan_sizes`): the route's own body, run by the
/// geometry service for the caller; what it refuses (a part Opus plans, a part with no plan yet) is its 404.
pub async fn plan_sizes(session_id: uuid::Uuid, req: Request) -> Response {
    let p = match owned_caller(session_id, req).await {
        Ok(p) => p,
        Err(res) => return res,
    };
    let args = json!({ "session_id": session_id.hyphenated().to_string(), "owner_id": p.owner_id,
                       "organization_id": p.organization_id });
    match crate::geometry::call("plan_sizes", &args).await {
        Ok(got) => match got["refused"].as_str() {
            Some(why) => refused(StatusCode::NOT_FOUND, why),
            None => python_api::json(StatusCode::OK, &got),
        },
        Err(e) => python_api::server_error("geometry_files", e),
    }
}

/// The prelude of a route the geometry service answers: the rate limit, the credential, then the session must be the
/// caller's (`_owned_session`'s 404). The caller's principal, or the response that ends the request.
async fn owned_caller(session_id: uuid::Uuid, req: Request) -> Result<auth::Principal, Response> {
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return Err(limited);
    }
    let p = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return Err(res),
        Credential::Proxy => {
            return Err(python_api::server_error(
                "geometry_files",
                "unexpected credential",
            ));
        }
    };
    match owned(&p, session_id).await {
        Ok(true) => Ok(p),
        Ok(false) => Err(refused(StatusCode::NOT_FOUND, "Session not found")),
        Err(e) => Err(python_api::server_error("geometry_files", e)),
    }
}

/// A stage view the geometry service computes for an owned session: its value, or the route's 404 for None.
async fn stage_view(
    session_id: uuid::Uuid,
    req: Request,
    function: &str,
    missing: &str,
) -> Response {
    if let Err(res) = owned_caller(session_id, req).await {
        return res;
    }
    let args = json!({ "session_id": session_id.hyphenated().to_string() });
    match crate::geometry::call(function, &args).await {
        Ok(serde_json::Value::Null) => refused(StatusCode::NOT_FOUND, missing),
        Ok(view) => python_api::json(StatusCode::OK, &view),
        Err(e) => python_api::server_error("geometry_files", e),
    }
}

/// `GET /api/v1/geometry/{session_id}/check` (`get_check`): the stage's main read, as the geometry
/// service builds it for the caller (the stored check, its time box, the FEA view, the live line, the repair choice).
/// The caller has checked a service is configured.
pub async fn stage_check(session_id: uuid::Uuid, req: Request) -> Response {
    let p = match owned_caller(session_id, req).await {
        Ok(p) => p,
        Err(res) => return res,
    };
    let args = json!({ "session_id": session_id.hyphenated().to_string(), "owner_id": p.owner_id,
                       "organization_id": p.organization_id });
    match crate::geometry::call("stage_check", &args).await {
        Ok(payload) => python_api::json(StatusCode::OK, &payload),
        Err(e) => python_api::server_error("geometry_files", e),
    }
}
