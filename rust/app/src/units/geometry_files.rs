//! The stored files of a session's geometry check that the stage reads as they are
//! (`api/v1/geometry.py` `get_check_skin`, `get_check_edge_health`, `get_check_shell_surface`,
//! `get_check_parts_picture`,
//! `get_check_parts_model`): nothing about the CAD is read here, the bytes the worker stored are
//! handed through. Behind the owner credential; the session must be the caller's
//! (`_owned_session`). The skin and the edge health answer only where the geometry check is on
//! (`GEOMETRY_CHECK_ENABLED`).

use axum::extract::Request;
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use serde_json::json;

use crate::auth::{self, Credential};
use crate::python_api;

/// `part_matches.CARD_PICTURES`: the console's card views, a shaded picture and its id picture each.
const CARD_PICTURES: [&str; 4] = ["card_a", "card_a_ids", "card_b", "card_b_ids"];

/// `settings/env.py` `bool_env`; `None` for a value that is no boolean (the app refuses to start).
fn bool_env(name: &str, default: &str) -> Option<bool> {
    let raw = python_api::optional_env(name, "");
    let raw = match py_compat::strip(&raw).to_lowercase() {
        s if s.is_empty() => py_compat::strip(default).to_lowercase(),
        s => s,
    };
    match raw.as_str() {
        "true" | "1" | "yes" | "on" => Some(true),
        "false" | "0" | "no" | "off" => Some(false),
        _ => None,
    }
}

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

pub async fn handle(
    route: &str,
    session_id: uuid::Uuid,
    name: Option<String>,
    req: Request,
) -> Response {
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
    if checked {
        match bool_env("GEOMETRY_CHECK_ENABLED", "false") {
            Some(true) => {}
            Some(false) => {
                return refused(
                    StatusCode::NOT_FOUND,
                    "The geometry check is not enabled on this deployment",
                );
            }
            None => return python_api::server_error("geometry_files", "GEOMETRY_CHECK_ENABLED"),
        }
    }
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
    let name = name.unwrap_or_default();
    let found = if CARD_PICTURES.contains(&name.as_str()) {
        crate::storage::read_object(&check_key(session_id, &format!("parts/{name}.png")))
            .await
            .ok()
    } else {
        None
    };
    match found {
        Some(raw) => bytes(raw, "image/png", true),
        None => refused(
            StatusCode::NOT_FOUND,
            "No such picture for this session's parts",
        ),
    }
}

/// The routes that read the switch before anything else, and what they answer with the check off.
const OFF_FIRST: [&str; 4] = [
    "/check",
    "/check/plan-sizes",
    "/check/thickness",
    "/check/retry",
];

/// Whether this route answers here with the geometry check off: it is one of `OFF_FIRST` and the
/// switch reads off. With it on, every one of them is Python's.
pub fn off_first(route: &str) -> bool {
    OFF_FIRST
        .iter()
        .any(|tail| route.ends_with(&format!("{{session_id}}{tail}")))
        && bool_env("GEOMETRY_CHECK_ENABLED", "false") == Some(false)
}

/// `RetryIn | None` as pydantic reads it: no body, or an object whose `step` is absent, null,
/// "scout" or "naming". Anything else is Python's to judge.
fn retry_body_ok(headers: &axum::http::HeaderMap, body: &[u8]) -> bool {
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
        && matches!(
            serde_json::from_slice::<serde_json::Value>(body),
            Ok(serde_json::Value::Object(m)) if matches!(
                m.get("step"),
                None | Some(serde_json::Value::Null)
            ) || matches!(m.get("step").and_then(serde_json::Value::as_str), Some("scout" | "naming"))
        )
}

/// The answer with the check off (`get_check`: `{"status": "off"}`; the others' 404), after the
/// credential, as every one of them reads the switch first.
pub async fn while_off(route: &str, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 16 * 1024 * 1024).await else {
        return refused(StatusCode::PAYLOAD_TOO_LARGE, "body too large");
    };
    if route.ends_with("/check/retry") && !retry_body_ok(&parts.headers, &bytes) {
        return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    }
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
            return python_api::server_error("geometry_files", "unexpected credential");
        }
    }
    if route.ends_with("{session_id}/check") {
        return python_api::json(StatusCode::OK, &json!({ "status": "off" }));
    }
    python_api::json_dumps(
        StatusCode::NOT_FOUND,
        &json!({ "detail": "The geometry check is not enabled on this deployment" }),
    )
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

/// `POST /api/v1/geometry/{session_id}/check/faces/at` (`check_face_at`): the face under a click on the settled stage,
/// computed by the geometry service (`face_pick.face_at`). The caller has checked a service is configured.
pub async fn face_at(session_id: uuid::Uuid, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        return refused(StatusCode::PAYLOAD_TOO_LARGE, "body too large");
    };
    let Some((point, normal)) = face_at_body(&parts.headers, &bytes) else {
        return super::to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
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
    let args = json!({ "session_id": session_id.hyphenated().to_string(), "point_m": point, "normal": normal });
    match crate::geometry::call("face_at", &args).await {
        Ok(serde_json::Value::Null) => python_api::json_dumps(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "Faces cannot be picked on this part." }),
        ),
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

/// `GET /api/v1/geometry/{session_id}/check/plan-sizes` (`get_check_plan_sizes`) with the check on: each face's size
/// from the plan the next run will mesh, computed by the geometry service (`plan_sizes.next_payload`).
pub async fn plan_sizes(session_id: uuid::Uuid, req: Request) -> Response {
    stage_view(
        session_id,
        req,
        "plan_sizes",
        "No planned sizes for this part yet.",
    )
    .await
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

/// `GET /api/v1/geometry/{session_id}/check/model` (`get_check_model`): the "Your model" panel, drawn by the geometry
/// service (`model_spec.view`, and `_panel_for`'s engineer rule). The caller has checked a service is configured.
pub async fn model_panel(session_id: uuid::Uuid, req: Request) -> Response {
    if let Err(res) = owned_caller(session_id, req).await {
        return res;
    }
    let args = json!({ "session_id": session_id.hyphenated().to_string() });
    match crate::geometry::call("model_panel", &args).await {
        Ok(panel) => python_api::json(StatusCode::OK, &panel),
        Err(e) => python_api::server_error("geometry_files", e),
    }
}

/// `GET /api/v1/geometry/{session_id}/check` with the check on (`get_check`): the stage's main read, as the geometry
/// service builds it for the caller (the stored check, its time box, the FEA view, the live line, the repair choice).
/// The caller has checked a service is configured and the switch is on.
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
