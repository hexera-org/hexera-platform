//! `GET /api/v1/simulation/{job_id}/review` (`api/v1/repair_review.py` `get_review`): a run's
//! per-defect repair review, read only. The items of its latest park (or, for a delivered run or
//! one never parked, the offered items minted without a park), grouped as the console shows them:
//! blocking groups first, then the largest, then by key.

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use py_compat::truthy;
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::auth::{self, Credential};
use crate::python_api;

/// `repair_review._BLOCKING`.
const BLOCKING: [&str; 2] = ["error", "fatal"];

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

pub async fn handle(job_id: uuid::Uuid, req: Request) -> Response {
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
            return python_api::server_error("review_read", "unexpected credential");
        }
    };
    match bool_env("CAD_REPAIR_REVIEW_ENABLED", "false") {
        Some(true) => {}
        Some(false) => {
            return python_api::json_dumps(
                StatusCode::CONFLICT,
                &json!({ "detail": "Per-defect repair review is not enabled" }),
            );
        }
        None => return python_api::server_error("review_read", "CAD_REPAIR_REVIEW_ENABLED"),
    }
    match review(&p, job_id).await {
        Ok(Some(body)) => python_api::json_dumps(StatusCode::OK, &body),
        Ok(None) => {
            python_api::json_dumps(StatusCode::NOT_FOUND, &json!({ "detail": "Job not found" }))
        }
        Err(e) => python_api::server_error("review_read", e),
    }
}

/// `_item_dict`.
fn item(r: &sqlx::postgres::PgRow) -> Result<Value, String> {
    let col = |e: sqlx::Error| e.to_string();
    // `x or {}` / `x or []` / `x or ""`: a falsy stored value reads as the empty one
    let or = |v: Option<Value>, empty: Value| v.filter(truthy).unwrap_or(empty);
    Ok(json!({
        "id": r.try_get::<String, _>("id").map_err(col)?,
        "group_key": r.try_get::<String, _>("group_key").map_err(col)?,
        "defect_code": r.try_get::<String, _>("defect_code").map_err(col)?,
        "severity": r.try_get::<String, _>("severity").map_err(col)?,
        "entity_type": r.try_get::<String, _>("entity_type").map_err(col)?,
        "entity_index": r.try_get::<i32, _>("entity_index").map_err(col)?,
        "fingerprint": r.try_get::<String, _>("fingerprint").map_err(col)?,
        "measurements": or(r.try_get("measurements").map_err(col)?, json!({})),
        "message": r.try_get::<String, _>("message").map_err(col)?,
        "origin": r.try_get::<String, _>("origin").map_err(col)?,
        "pairing_key": r.try_get::<Option<String>, _>("pairing_key").map_err(col)?.unwrap_or_default(),
        "proposal": r.try_get::<Option<Value>, _>("proposal").map_err(col)?,
        "camera": or(r.try_get("camera").map_err(col)?, json!({})),
        "state": r.try_get::<String, _>("state").map_err(col)?,
        "decision": r.try_get::<Option<Value>, _>("decision").map_err(col)?,
        "decision_history": or(r.try_get("decision_history").map_err(col)?, json!([])),
        "decided_at": super::iso(r.try_get("decided_at").map_err(col)?),
    }))
}

/// `_groups`: the items by group key in the order read, each group's sample and proposal.
fn groups(items: &[Value]) -> Result<Vec<Value>, String> {
    let size = usize::try_from(python_api::int_env("CAD_REPAIR_REVIEW_SAMPLE_SIZE", "3")?.max(0))
        .unwrap_or(0);
    let mut keys: Vec<String> = Vec::new();
    let mut by_key: Map<String, Value> = Map::new();
    for it in items {
        let key = it["group_key"].as_str().unwrap_or_default().to_owned();
        if !by_key.contains_key(&key) {
            keys.push(key.clone());
            by_key.insert(key.clone(), json!([]));
        }
        if let Some(Value::Array(members)) = by_key.get_mut(&key) {
            members.push(it.clone());
        }
    }
    let mut out: Vec<(bool, usize, String, Value)> = Vec::new();
    for key in keys {
        let members = by_key[&key].as_array().cloned().unwrap_or_default();
        // the first proposal naming an op (any truthy value), else ""
        let proposed = members
            .iter()
            .filter_map(|m| m["proposal"].as_object())
            .filter_map(|p| p.get("op"))
            .find(|op| truthy(op))
            .cloned()
            .unwrap_or_else(|| json!(""));
        let blocking = members
            .iter()
            .any(|m| BLOCKING.contains(&m["severity"].as_str().unwrap_or_default()));
        let group = json!({
            "group_key": key,
            "defect_code": members[0]["defect_code"],
            "proposed_op": proposed,
            "count": members.len(),
            "sampled_item_ids": members.iter().take(size).map(|m| m["id"].clone()).collect::<Vec<_>>(),
            "apply_all_allowed": !members.iter().any(|m| truthy(&m["pairing_key"])),
            "items": members,
        });
        out.push((blocking, members.len(), key, group));
    }
    // (not blocking, -count, key): Python compares the key by code point, as Rust's byte order does
    out.sort_by(|a, b| {
        (!a.0, std::cmp::Reverse(a.1), &a.2).cmp(&(!b.0, std::cmp::Reverse(b.1), &b.2))
    });
    Ok(out.into_iter().map(|(_, _, _, g)| g).collect())
}

/// `get_review` after the switch: `None` for a job the caller does not own.
async fn review(p: &auth::Principal, job_id: uuid::Uuid) -> Result<Option<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let (where_, arg) = super::scope("simulation_jobs", p);
    let Some(job) = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.dispatch_payload, simulation_jobs.final_result \
         FROM simulation_jobs WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(arg)
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(col)?
    else {
        return Ok(None);
    };
    let status: String = job.try_get("status").map_err(col)?;
    let park = sqlx::query(
        "SELECT repair_review_parks.id, repair_review_parks.status, repair_review_parks.geometry_session_id \
         FROM repair_review_parks WHERE repair_review_parks.job_id = $1 \
         ORDER BY repair_review_parks.created_at DESC LIMIT 1",
    )
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(col)?;
    let delivered = status == "succeeded";
    let offered = park.is_none() || delivered;
    let park_id: Option<uuid::Uuid> = match (&park, offered) {
        (Some(row), false) => Some(row.try_get("id").map_err(col)?),
        _ => None,
    };
    let rows = sqlx::query(
        "SELECT id::text AS id, group_key, defect_code, severity, entity_type, entity_index, fingerprint, \
         measurements, message, origin, pairing_key, proposal, camera, state, decision, decision_history, decided_at \
         FROM repair_review_items WHERE repair_review_items.job_id = $1 \
         AND (($2::uuid IS NULL AND repair_review_items.park_id IS NULL) OR repair_review_items.park_id = $2::uuid) \
         ORDER BY repair_review_items.group_key, repair_review_items.entity_index, repair_review_items.id",
    )
    .bind(job_id)
    .bind(park_id)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    let jid = job_id.hyphenated().to_string();
    if rows.is_empty() {
        return Ok(Some(json!({
            "job_id": jid, "status": "none", "geometry_session_id": "",
            "groups": [], "decided": 0, "open": 0, "truncated": 0, "total": 0,
        })));
    }
    let items = rows.iter().map(item).collect::<Result<Vec<_>, _>>()?;
    let session_id = match &park {
        Some(row) => row
            .try_get::<String, _>("geometry_session_id")
            .map_err(col)?,
        None => {
            // `str((payload or {}).get("session_id") or "")`: a stored payload that is no dict raises
            let payload: Option<Value> = job.try_get("dispatch_payload").map_err(col)?;
            let sid = match payload.filter(truthy) {
                None => json!(""),
                Some(Value::Object(m)) => m
                    .get("session_id")
                    .filter(|v| truthy(v))
                    .cloned()
                    .unwrap_or_else(|| json!("")),
                Some(_) => return Err("dispatch_payload is not a mapping".into()),
            };
            py_compat::to_str(&sid)
        }
    };
    let served = if offered {
        "offered"
    } else if park
        .as_ref()
        .map(|row| row.try_get::<String, _>("status"))
        .transpose()
        .map_err(col)?
        .as_deref()
        == Some("open")
        && status == "pending_review"
    {
        "open"
    } else {
        "closed"
    };
    let decided = items.iter().filter(|i| i["state"] != "open").count();
    let final_result: Option<Value> = job.try_get("final_result").map_err(col)?;
    let truncated = match final_result.filter(truthy) {
        None => 0,
        Some(Value::Object(fr)) => {
            super::py_int(fr.get("review_truncated").unwrap_or(&Value::Null))?.max(0)
        }
        // `(final_result or {}).get(...)` on a stored value that is no dict raises
        Some(_) => return Err("final_result is not a mapping".into()),
    };
    let total = i64::try_from(items.len()).unwrap_or(i64::MAX) + truncated;
    Ok(Some(json!({
        "job_id": jid,
        "status": served,
        "geometry_session_id": session_id,
        "groups": groups(&items)?,
        "decided": decided,
        "open": items.len() - decided,
        "truncated": truncated,
        "total": total,
    })))
}

/// `DecisionIn` as pydantic reads it, for the plain cases: an object whose `action` is one of the
/// four, and whose `item_id` (a UUID pydantic takes), `group_key` and `text` are absent, null or a
/// string. Anything else is Python's to judge.
fn decision_ok(headers: &axum::http::HeaderMap, body: &[u8]) -> bool {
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
        return false;
    };
    let text_or_null = |k: &str| matches!(m.get(k), None | Some(Value::Null | Value::String(_)));
    let id_ok = match m.get("item_id") {
        None | Some(Value::Null) => true,
        Some(Value::String(s)) => crate::validation::accepts_uuid(s),
        Some(_) => false,
    };
    matches!(
        m.get("action").and_then(Value::as_str),
        Some("accept" | "leave" | "redirect" | "apply_all")
    ) && id_ok
        && text_or_null("group_key")
        && text_or_null("text")
}

/// `POST .../review/decision` and `.../review/run` while per-defect review is switched off
/// (`_require_enabled`, the handler's first step): counted, the credential's refusal, else the 409.
/// With review on, the decision and the re-run are Python's.
/// Whether per-defect review is switched off (`CAD_REPAIR_REVIEW_ENABLED`, a boolean).
pub fn review_off() -> bool {
    bool_env("CAD_REPAIR_REVIEW_ENABLED", "false") == Some(false)
}

pub async fn write_while_off(route: &str, req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 16 * 1024 * 1024).await else {
        return python_api::json(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    if route.ends_with("/decision") && !decision_ok(&parts.headers, &bytes) {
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
        Credential::Resolved(_) => python_api::json_dumps(
            StatusCode::CONFLICT,
            &json!({ "detail": "Per-defect repair review is not enabled" }),
        ),
        Credential::Refused(res) => res,
        Credential::Proxy => python_api::server_error("review_read", "unexpected credential"),
    }
}
