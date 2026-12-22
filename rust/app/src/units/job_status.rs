//! `GET /api/v1/simulation/{job_id}` (`api/v1/simulation.py` `get_job`): one run as the console
//! polls it. The job and its artifacts (the caller's own, tenant-scoped), the viewer payload's
//! engine and review from the store, the downloads with fresh signed links, the durable record's
//! verdict, closing message, parcel and review readers (`final-result-rs`, `delivery-manifest-rs`),
//! and the run's repair section and change lineage (`repair-goal-rs`, `change-request-rs`).

use std::collections::HashMap;
use std::sync::{Mutex, OnceLock};

use chrono::{DateTime, Timelike, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::engine_tables::{
    DEFAULT_ENGINE, ENGINES, Engine, FEA_EXPORTS, FLOW_ENGINES, FLOW_EXPORTS,
};
use crate::auth::Principal;
use crate::stored_json::dict;

/// `cleanup.RERUN_MARK`: the reaper's mark on a job it started again.
const RERUN_MARK: &str = "rerun_worker_lost";
/// `delivery_manifest._CUSTOMER_VISIBLE`.
const CUSTOMER_VISIBLE: [&str; 7] = [
    "mesh_bundle",
    "mesh",
    "repaired_cad",
    "returned_cad",
    "mesh_hints",
    "repair_report",
    "signoff_report",
];
/// `_SERVED_VERDICT`.
const SERVED_VERDICT: [(&str, &str); 2] = [("passed", "PASS"), ("failed", "FAIL")];

/// A datetime as pydantic writes it in JSON (`2026-03-05T10:00:00Z`, microseconds when any).
fn pydantic_time(t: DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%SZ").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6fZ").to_string()
    }
}

fn opt_time(t: Option<DateTime<Utc>>) -> Value {
    t.map_or(Value::Null, |t| json!(pydantic_time(t)))
}

fn object(v: Option<&Value>) -> Option<&Map<String, Value>> {
    v.and_then(dict)
}

/// `registry.get_spec(engine)`: the name stripped and lowered, an empty one the default.
fn spec(engine: &str) -> Option<&'static Engine> {
    let key = py_compat::strip(engine).to_lowercase();
    let key = if key.is_empty() {
        DEFAULT_ENGINE.to_owned()
    } else {
        key
    };
    ENGINES.iter().find(|e| e.name == key)
}

/// `_artifact_label`.
pub fn artifact_label(kind: &str, engine: &str, logical_key: &str) -> String {
    if let Some((_, _, label)) = FEA_EXPORTS
        .iter()
        .chain(FLOW_EXPORTS)
        .find(|(k, _, _)| *k == logical_key)
    {
        return (*label).to_owned();
    }
    match kind {
        "mesh" => "Full mesh, gmsh format (.msh)".into(),
        "repair_report" => "CAD inspection report (.json)".into(),
        "repaired_cad" => "Repaired geometry (.step)".into(),
        "returned_cad" => "Your geometry, unchanged (.step)".into(),
        "mesh_hints" => "Mesh-size hints (.json)".into(),
        "signoff_report" => "Sign-off report (.html)".into(),
        "mesh_bundle" => match spec(engine) {
            Some(e) => format!("{} (.tar.gz)", e.deliverable),
            None => "Mesh case (.tar.gz)".into(),
        },
        other => capitalize(&other.replace('_', " ")),
    }
}

/// `str.capitalize()` for the artifact type names (ASCII).
fn capitalize(s: &str) -> String {
    let lower = s.to_lowercase();
    let mut chars = lower.chars();
    chars.next().map_or_else(String::new, |c| {
        c.to_uppercase().collect::<String>() + chars.as_str()
    })
}

/// `_menu_rank`: the bundle first, then the solver files in their table's order, then the rest.
fn menu_rank(kind: &str, logical_key: &str) -> usize {
    if kind == "mesh_bundle" {
        return 0;
    }
    FLOW_EXPORTS
        .iter()
        .chain(FEA_EXPORTS)
        .position(|(k, _, _)| *k == logical_key)
        .map_or(1000, |i| 1 + i)
}

/// `served_review`: the review the status serves, by the durable record once there is one.
fn served_review(
    fr: Option<&Map<String, Value>>,
    review: Map<String, Value>,
) -> Map<String, Value> {
    match fr.filter(|f| !f.is_empty()) {
        None => {
            if matches!(
                review.get("verdict").and_then(Value::as_str),
                Some("PASS" | "FAIL")
            ) {
                review
            } else {
                let mut r = review;
                r.insert("verdict".into(), Value::Null);
                r
            }
        }
        Some(f) => {
            let word = f
                .get("reviewer_verdict")
                .filter(|v| py_compat::truthy(v))
                .map_or_else(String::new, py_compat::to_str);
            let verdict = SERVED_VERDICT
                .iter()
                .find(|(k, _)| *k == word)
                .map(|(_, v)| *v);
            match verdict {
                Some(v) if f.get("review_execution") == Some(&json!("completed")) => {
                    let mut r = review;
                    r.insert("verdict".into(), json!(v));
                    r
                }
                _ => Map::new(),
            }
        }
    }
}

/// `_failed_concerns`: the engine's words for each review axis that failed.
fn failed_concerns(review: &Map<String, Value>, engine: &str) -> Vec<String> {
    let findings = match review.get("axis_findings").filter(|f| py_compat::truthy(f)) {
        None => return Vec::new(),
        Some(Value::Array(items)) => items,
        Some(_) => return Vec::new(),
    };
    let failed: Vec<String> = findings
        .iter()
        .filter_map(|f| object(Some(f)))
        .filter(|f| {
            f.get("passed") == Some(&Value::Bool(false))
                && f.get("axis_key").is_some_and(py_compat::truthy)
        })
        .map(|f| {
            f.get("axis_key")
                .map_or_else(String::new, py_compat::to_str)
        })
        .collect();
    let axes = spec(engine).map_or(&[][..], |e| e.rubric);
    failed
        .iter()
        .map(|name| match axes.iter().find(|(a, _)| a == name) {
            Some((_, concern)) if !concern.is_empty() => (*concern).to_owned(),
            _ => "The reviewer found a problem it could not put in words here".to_owned(),
        })
        .collect()
}

/// `JobService.signed_url`'s per-process cache: a link is reused while half its life remains.
fn link_cache() -> &'static Mutex<HashMap<String, (String, std::time::Instant)>> {
    static CACHE: OnceLock<Mutex<HashMap<String, (String, std::time::Instant)>>> = OnceLock::new();
    CACHE.get_or_init(|| Mutex::new(HashMap::new()))
}

/// `JobService.signed_url`: an attachment link for one stored artifact, its life scaled by size.
fn signed_url(storage_key: &str, size: Option<i64>) -> Result<String, String> {
    let now = std::time::Instant::now();
    if let Ok(cache) = link_cache().lock()
        && let Some((url, until)) = cache.get(storage_key)
        && now < *until
    {
        return Ok(url.clone());
    }
    let ttl = super::download_link_ttl(size.unwrap_or(0))?;
    let key = crate::storage::normalize_key(storage_key)
        .map_err(|e| format!("minio signed url failed for {storage_key}: {e}"))?;
    let url = crate::storage::presigned_with(
        "GET",
        &key,
        ttl,
        Utc::now(),
        &[(
            "response-content-disposition",
            super::attachment_disposition(&super::download_name(storage_key)),
        )],
    );
    if let Ok(mut cache) = link_cache().lock() {
        if cache.len() >= 2048 {
            cache.clear();
        }
        let half = std::time::Duration::from_secs(u64::try_from(ttl).unwrap_or(0) / 2);
        cache.insert(storage_key.to_owned(), (url.clone(), now + half));
    }
    Ok(url)
}

/// `_viewer_data_or_empty`: the viewer payload, `{}` when it is absent, unreadable or not JSON.
async fn viewer_data(job: uuid::Uuid, cancelled: bool) -> Result<Value, String> {
    if cancelled {
        return Ok(json!({}));
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query("SELECT artifacts.storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = 'viewer_data'")
        .bind(job)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    if rows.len() > 1 {
        // `scalar_one_or_none` refuses two rows: not a viewer problem, an unhandled error
        return Err(
            "MultipleResultsFound: Multiple rows were found when one or none was required".into(),
        );
    }
    let Some(row) = rows.first() else {
        return Ok(json!({}));
    };
    let key: String = row.try_get("storage_key").map_err(|e| e.to_string())?;
    let Ok(raw) = crate::storage::read_object(&key).await else {
        return Ok(json!({}));
    };
    Ok(crate::stored_json::loads(&raw).unwrap_or_else(|| json!({})))
}

/// The answer: `Ok(None)` is the 404 (not the caller's job).
pub async fn read(p: &Principal, job: uuid::Uuid) -> Result<Option<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let (where_, arg) = super::scope("simulation_jobs", p);
    let Some(j) = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.current_attempt, simulation_jobs.created_at, \
         simulation_jobs.updated_at, simulation_jobs.started_at, simulation_jobs.ended_at, simulation_jobs.final_result, \
         simulation_jobs.cancel_reason, simulation_jobs.dispatch_payload, simulation_jobs.pipeline_dispatch_state, \
         geometry_sources.original_filename FROM simulation_jobs \
         LEFT OUTER JOIN geometry_sources ON geometry_sources.id = simulation_jobs.geometry_source_id \
         WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(arg)
    .bind(job)
    .fetch_optional(pool)
    .await
    .map_err(col)?
    else {
        return Ok(None);
    };
    let status: String = j.try_get("status").map_err(col)?;
    let cancelled = status == "cancelled";
    let vdata = viewer_data(job, cancelled).await?;
    let vmap = object(Some(&vdata))
        .cloned()
        .ok_or("AttributeError: the viewer payload is not a dict")?;
    let engine = vmap
        .get("engine")
        .filter(|e| py_compat::truthy(e))
        .map_or_else(String::new, py_compat::to_str);
    // the artifacts, as the relationship loads them (no order), then the menu's order (stable)
    let rows = sqlx::query(
        "SELECT artifacts.id, artifacts.artifact_type::text AS artifact_type, artifacts.logical_key, artifacts.storage_key, \
         artifacts.size_bytes, artifacts.checksum, artifacts.created_at, artifacts.delivery_attempt, artifacts.execution_generation \
         FROM artifacts WHERE artifacts.job_id IN ($1)",
    )
    .bind(job)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    let mut menu: Vec<(usize, &sqlx::postgres::PgRow)> = Vec::new();
    for r in &rows {
        let kind: String = r.try_get("artifact_type").map_err(col)?;
        let key: Option<String> = r.try_get("logical_key").map_err(col)?;
        menu.push((menu_rank(&kind, key.as_deref().unwrap_or("")), r));
    }
    menu.sort_by_key(|(rank, _)| *rank);
    let mut artifacts_out = Vec::new();
    if !cancelled {
        for (_, r) in &menu {
            let kind: String = r.try_get("artifact_type").map_err(col)?;
            let key = r
                .try_get::<Option<String>, _>("logical_key")
                .map_err(col)?
                .unwrap_or_default();
            if kind == "viewer_data" || kind == "repair_viewer" {
                continue;
            }
            // `_surface_preview_hidden`: a flow mesh's boundary .msh is the viewer's own file
            if FLOW_ENGINES.contains(&engine.as_str()) && key == "mesh" && kind == "mesh" {
                continue;
            }
            let size: Option<i64> = r.try_get("size_bytes").map_err(col)?;
            let storage_key: String = r.try_get("storage_key").map_err(col)?;
            let created: DateTime<Utc> = r.try_get("created_at").map_err(col)?;
            artifacts_out.push(json!({
                "id": r.try_get::<uuid::Uuid, _>("id").map_err(col)?.hyphenated().to_string(),
                "artifact_type": kind,
                "download_url": signed_url(&storage_key, size)?,
                "size_bytes": size.ok_or("validation error: size_bytes")?,
                "created_at": pydantic_time(created),
                "label": artifact_label(&kind, &engine, &key),
            }));
        }
    }
    let final_result: Option<Value> = j.try_get("final_result").map_err(col)?;
    let fr = final_result.filter(|f| matches!(f, Value::Object(_)));
    let frm = object(fr.as_ref());
    let review = served_review(
        frm,
        object(vmap.get("review").filter(|r| py_compat::truthy(r)))
            .cloned()
            .unwrap_or_default(),
    );
    let final_message = match &fr {
        Some(f) if !f.as_object().is_some_and(Map::is_empty) => {
            final_result_rs::port::render_message_dict(f.clone())
                .ok()
                .map(Value::String)
                .unwrap_or(Value::Null)
        }
        _ => Value::Null,
    };
    // the parcel, only once there is a terminal record; guarded like the message
    let manifest = match &fr {
        Some(f) if !f.as_object().is_some_and(Map::is_empty) => {
            let mut entries = Vec::new();
            if !cancelled {
                for r in &rows {
                    let kind: String = r.try_get("artifact_type").map_err(col)?;
                    let created: DateTime<Utc> = r.try_get("created_at").map_err(col)?;
                    entries.push(json!({
                        "class": kind,
                        "logical_key": r.try_get::<Option<String>, _>("logical_key").map_err(col)?,
                        "storage_key": r.try_get::<String, _>("storage_key").map_err(col)?,
                        "checksum": r.try_get::<Option<String>, _>("checksum").map_err(col)?,
                        "size_bytes": r.try_get::<Option<i64>, _>("size_bytes").map_err(col)?.unwrap_or(0),
                        "customer_visible": CUSTOMER_VISIBLE.contains(&kind.as_str()),
                        "delivered_at": isoformat(created),
                        "attempt": r.try_get::<Option<i32>, _>("delivery_attempt").map_err(col)?.unwrap_or(0),
                        "execution_generation": r.try_get::<Option<i32>, _>("execution_generation").map_err(col)?.unwrap_or(0),
                    }));
                }
            }
            delivery_manifest_rs::port::build_from_entries(
                job.hyphenated().to_string(),
                Value::Array(entries),
                Some(f.clone()),
            )
            .unwrap_or(Value::Null)
        }
        _ => Value::Null,
    };
    let reasoning = match review.get("reasoning") {
        None => String::new(),
        Some(Value::String(s)) => final_result_rs::port::engineering_text::plain(s),
        Some(_) => return Err("validation error: reviewer_reasoning".into()),
    };
    let verdict = match review.get("verdict") {
        None | Some(Value::Null) => Value::Null,
        Some(Value::String(s)) => json!(s),
        Some(_) => return Err("validation error: reviewer_verdict".into()),
    };
    let mark_results: Vec<Value> = match frm.and_then(|f| f.get("mark_results")) {
        Some(Value::Array(items)) => items
            .iter()
            .filter(|r| matches!(r, Value::Object(_)))
            .cloned()
            .collect(),
        _ => Vec::new(),
    };
    let payload: Option<Value> = j.try_get("dispatch_payload").map_err(col)?;
    let pm = object(payload.as_ref());
    let started: Option<DateTime<Utc>> = j.try_get("started_at").map_err(col)?;
    let wake = if matches!(status.as_str(), "pending" | "queued") && started.is_none() {
        let minutes = crate::python_api::int_env("WORKER_WAKE_MINUTES", "8")?;
        if minutes > 0 {
            json!(minutes)
        } else {
            Value::Null
        }
    } else {
        Value::Null
    };
    let restarts = i64::from(
        j.try_get::<Option<String>, _>("pipeline_dispatch_state")
            .map_err(col)?
            .as_deref()
            == Some(RERUN_MARK),
    );
    let filename = j
        .try_get::<Option<String>, _>("original_filename")
        .map_err(col)?
        .filter(|f| !f.is_empty());
    let session_id = pm
        .and_then(|m| m.get("session_id"))
        .filter(|s| py_compat::truthy(s))
        .map(py_compat::to_str);
    let repair = repair_section(pm, frm);
    let cancel_reason: Option<String> = j.try_get("cancel_reason").map_err(col)?;
    let fr_some = fr.clone();
    Ok(Some(json!({
        "id": job.hyphenated().to_string(),
        "status": status,
        "current_attempt": j.try_get::<i32, _>("current_attempt").map_err(col)?,
        "created_at": opt_time(j.try_get("created_at").map_err(col)?),
        "updated_at": opt_time(j.try_get("updated_at").map_err(col)?),
        "started_at": opt_time(started),
        "ended_at": opt_time(j.try_get("ended_at").map_err(col)?),
        "artifacts": artifacts_out,
        "mesh_available": vmap.get("mesh_available").is_some_and(py_compat::truthy),
        "reviewer_verdict": verdict,
        "reviewer_reasoning": reasoning,
        "reviewer_findings": failed_concerns(&review, &engine),
        "final_message": final_message,
        "delivery_manifest": manifest,
        "final_result": fr_some,
        "review_outcome": final_result_rs::port::review_outcome_of(fr.clone()).ok().flatten(),
        "review_concerns": final_result_rs::port::review_concerns_of(fr.clone()).unwrap_or_default(),
        "review_asks": final_result_rs::port::asks_of(fr.clone()).ok().flatten(),
        "review_notes": final_result_rs::port::review_notes_of(fr.clone()).unwrap_or_default(),
        "mark_results": mark_results,
        "cancel_reason": cancel_reason,
        "worker_wake_minutes": wake,
        "restarts": restarts,
        "geometry_filename": filename,
        "session_id": session_id,
        "repair": repair,
    })))
}

/// `datetime.isoformat()` of an aware UTC time (the parcel's `delivered_at`).
fn isoformat(t: DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

/// `repair_section_of`: the terminal record's repair section, or the dispatched choice.
fn repair_section(payload: Option<&Map<String, Value>>, fr: Option<&Map<String, Value>>) -> Value {
    if let Some(Value::Object(stored)) = fr.and_then(|f| f.get("repair"))
        && !stored.is_empty()
    {
        return Value::Object(stored.clone());
    }
    let state = payload.map_or_else(|| json!({}), |m| Value::Object(m.clone()));
    let choice = repair_goal_rs::port::choice_of(state).unwrap_or_else(|_| "meshing".into());
    let bypass = match payload.and_then(|m| m.get("repair_goal")) {
        Some(Value::Object(g)) => g.get("auto_accept_repairs").is_some_and(py_compat::truthy),
        _ => false,
    };
    json!({ "choice": choice, "ran": false, "needs_review": false, "auto_accepted": false, "review_bypass": bypass })
}

/// What a stored-payload route refuses with, word for word (`_viewer_data`, `_repair_viewer`).
pub struct Refusals {
    pub logical_key: &'static str,
    pub cancelled: &'static str,
    pub missing: &'static str,
    pub unavailable: &'static str,
    pub corrupt: &'static str,
    /// `_repair_viewer` also refuses a payload that is not a dict
    pub dict_only: bool,
}

pub const VIEWER: Refusals = Refusals {
    logical_key: "viewer_data",
    cancelled: "This run was cancelled; it has no delivered mesh",
    missing: "Viewer data not available for this job",
    unavailable: "Viewer data is temporarily unavailable",
    corrupt: "Viewer data is corrupt",
    dict_only: false,
};

pub const REPAIR_VIEWER: Refusals = Refusals {
    logical_key: "repair_viewer",
    cancelled: "This run was cancelled; it has no repair to show",
    missing: "No repair view was stored for this job",
    unavailable: "The repair view is temporarily unavailable",
    corrupt: "The repair view is corrupt",
    dict_only: true,
};

/// An answer the route gives as an HTTP refusal: status and detail.
pub type Refused = (u16, String);

/// The caller's job (status and dispatch payload), or `None` when it is not theirs.
async fn own_job(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<Option<(String, Option<Value>, Option<Value>)>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = super::scope("simulation_jobs", p);
    let row = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status, simulation_jobs.dispatch_payload, simulation_jobs.final_result \
         FROM simulation_jobs WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(arg)
    .bind(job)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    row.map(|r| {
        Ok((
            r.try_get("status").map_err(col)?,
            r.try_get("dispatch_payload").map_err(col)?,
            r.try_get("final_result").map_err(col)?,
        ))
    })
    .transpose()
}

/// The stored bytes of one of the caller's job's payloads (the job, not cancelled, its row, the store).
pub async fn stored_bytes(
    p: &Principal,
    job: uuid::Uuid,
    r: &Refusals,
) -> Result<Result<Vec<u8>, Refused>, String> {
    let Some((status, _, _)) = own_job(p, job).await? else {
        return Ok(Err((404, "Job not found".into())));
    };
    if status == "cancelled" {
        return Ok(Err((404, r.cancelled.into())));
    }
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query("SELECT artifacts.storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = $2")
        .bind(job)
        .bind(r.logical_key)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    if rows.len() > 1 {
        return Err(
            "MultipleResultsFound: Multiple rows were found when one or none was required".into(),
        );
    }
    let Some(row) = rows.first() else {
        return Ok(Err((404, r.missing.into())));
    };
    let key: String = row.try_get("storage_key").map_err(|e| e.to_string())?;
    Ok(crate::storage::read_object(&key)
        .await
        .map_err(|_| (503, r.unavailable.into())))
}

/// A stored payload of the caller's job, read as `_viewer_data` / `_repair_viewer` read it.
pub async fn stored_payload(
    p: &Principal,
    job: uuid::Uuid,
    r: &Refusals,
) -> Result<Result<Value, Refused>, String> {
    let raw = match stored_bytes(p, job, r).await? {
        Ok(raw) => raw,
        Err(refused) => return Ok(Err(refused)),
    };
    match crate::stored_json::loads(&raw) {
        Some(v) if !r.dict_only || dict(&v).is_some() => Ok(Ok(v)),
        _ => Ok(Err((500, r.corrupt.into()))),
    }
}

/// `get_section_volume`'s refusals (an FEA solid's inside, stored gzipped).
pub const SECTION: Refusals = Refusals {
    logical_key: "viewer_section",
    cancelled: "This run was cancelled; it has no delivered mesh",
    missing: "No section view was stored for this job",
    unavailable: "The section view is temporarily unavailable",
    corrupt: "",
    dict_only: false,
};

/// `stored_up_axis`: what the user confirmed on the geometry check, else what it proposed.
pub async fn stored_up_axis(session_id: &str) -> Option<String> {
    const UP_AXES: [&str; 6] = ["+z", "-z", "+y", "-y", "+x", "-x"];
    for name in ["confirmed.json", "scout.json"] {
        let raw = match crate::storage::read_object(&format!(
            "sessions/{session_id}/geometry_check/{name}"
        ))
        .await
        {
            Ok(raw) => raw,
            Err(crate::storage::ReadError::NotFound) => continue,
            // any other failure: the view opens z-up (`_up_axis_of` never breaks the read)
            Err(crate::storage::ReadError::Storage) => return None,
        };
        let stored = crate::stored_json::loads(&raw)?;
        let Some(stored) = dict(&stored) else {
            continue;
        };
        let axis = if name == "confirmed.json" {
            stored.get("up_axis").cloned()
        } else {
            match stored.get("proposal").filter(|p| py_compat::truthy(p)) {
                None => None,
                // `.get` on anything but a dict raises, and the read says nothing about up
                Some(prop) => dict(prop)?.get("up_axis").cloned(),
            }
        };
        if let Some(Value::String(a)) = axis
            && UP_AXES.contains(&a.as_str())
        {
            return Some(a);
        }
    }
    None
}

/// `GET /{job_id}/surface`: the delivered surface for the viewer, and which way is up.
/// The payload held once (`_viewer_read(job_id, owner_id, Held)`): its long texts left as stored, put back by
/// `Held::pieces`.
pub async fn surface(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<Result<(Value, crate::stored_json::Held), Refused>, String> {
    let raw = match stored_bytes(p, job, &VIEWER).await? {
        Ok(raw) => raw,
        Err(refused) => return Ok(Err(refused)),
    };
    let held = match crate::stored_json::Held::new(raw) {
        Ok(held) => held,
        Err(_) => return Ok(Err((500, VIEWER.corrupt.into()))),
    };
    let data = dict(&held.data).ok_or("AttributeError: the viewer payload is not a dict")?;
    let surface = match data.get("surface").filter(|s| py_compat::truthy(s)) {
        None => {
            return Ok(Err((
                404,
                "No renderable surface was delivered for this job".into(),
            )));
        }
        Some(s) => dict(s).ok_or("AttributeError: the surface is not a dict")?,
    };
    // (main #635: the further colour-by measures are the workspace's /quality route's, never loaded whole here)
    let stripped = quality_metrics_rs::port::surface_without_more(Value::Object(surface.clone()))?;
    let surface = dict(&stripped).ok_or("AttributeError: the surface is not a dict")?;
    let mut out = Map::new();
    out.insert("job_id".into(), json!(job.hyphenated().to_string()));
    for (k, v) in surface {
        if k != "place_index" {
            out.insert(k.clone(), v.clone());
        }
    }
    let session = own_job(p, job)
        .await
        .ok()
        .flatten()
        .and_then(|(_, payload, _)| {
            object(payload.as_ref())
                .and_then(|m| m.get("session_id"))
                .filter(|s| py_compat::truthy(s))
                .map(py_compat::to_str)
        });
    if let Some(sid) = session
        && let Some(up) = stored_up_axis(&sid).await
    {
        out.insert("up_axis".into(), json!(up));
    }
    Ok(Ok((Value::Object(out), held)))
}

/// `GET /{job_id}/repair/surfaces`: the repair view's two parts.
pub async fn repair_surfaces(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<Result<Value, Refused>, String> {
    let data = match stored_payload(p, job, &REPAIR_VIEWER).await? {
        Ok(d) => d,
        Err(refused) => return Ok(Err(refused)),
    };
    let d = dict(&data).cloned().unwrap_or_default();
    if !d.get("original").is_some_and(py_compat::truthy) {
        return Ok(Err((404, "No repair view was stored for this job".into())));
    }
    let get = |k: &str| d.get(k).cloned().unwrap_or(Value::Null);
    let or = |k: &str, e: Value| {
        d.get(k)
            .filter(|v| py_compat::truthy(v))
            .cloned()
            .unwrap_or(e)
    };
    Ok(Ok(json!({
        "job_id": job.hyphenated().to_string(), "version": get("version"), "original": get("original"),
        "repaired": get("repaired"), "pins": or("pins", json!([])), "deviation": or("deviation", json!({})),
    })))
}

/// `_repair_of`: the job's repair section, when a repair ran.
async fn repair_of(p: &Principal, job: uuid::Uuid) -> Result<Result<Value, Refused>, String> {
    let Some((_, payload, fr)) = own_job(p, job).await? else {
        return Ok(Err((404, "Job not found".into())));
    };
    let section = repair_section(object(payload.as_ref()), object(fr.as_ref()));
    if !section.get("ran").is_some_and(py_compat::truthy) {
        return Ok(Err((404, "This job has no repair report".into())));
    }
    Ok(Ok(section))
}

/// `GET /{job_id}/repair/report.html`: the repair report page.
pub async fn repair_report_page(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<Result<Download, Refused>, String> {
    let section = match repair_of(p, job).await? {
        Ok(section) => section,
        Err(refused) => return Ok(Err(refused)),
    };
    let id = job.hyphenated().to_string();
    let body = repair_report_rs::port::repair_report_html(section, id)?;
    Ok(Ok(Download {
        body: body.into_bytes(),
        media_type: "text/html; charset=utf-8",
        filename: format!("repair_report_{}.html", short(job)),
    }))
}

/// `GET /{job_id}/repair/report.json`: the same section as data.
pub async fn repair_report(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<Result<Value, Refused>, String> {
    let section = match repair_of(p, job).await? {
        Ok(section) => section,
        Err(refused) => return Ok(Err(refused)),
    };
    let mut out = Map::new();
    out.insert("job_id".into(), json!(job.hyphenated().to_string()));
    if let Value::Object(s) = section {
        for (k, v) in s {
            out.insert(k, v);
        }
    }
    Ok(Ok(Value::Object(out)))
}

/// `builds.build_outputs` for a build a job made: its offered downloads, none for a cancelled run.
/// `builds._outputs_and_result` for a job's build: its offered downloads and the job's stored final result (none for a
/// job that is not the caller's or was cancelled; `{}` when what is stored is no dict).
pub async fn outputs_and_result(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<(Value, Option<Value>), String> {
    let Some((status, _, fr)) = own_job(p, job).await? else {
        return Ok((json!([]), None));
    };
    if status == "cancelled" {
        return Ok((json!([]), None));
    }
    let fr = fr.filter(Value::is_object).unwrap_or_else(|| json!({}));
    Ok((outputs(p, job).await?, Some(fr)))
}

pub async fn outputs(p: &Principal, job: uuid::Uuid) -> Result<Value, String> {
    let Some((status, _, fr)) = own_job(p, job).await? else {
        return Ok(json!([]));
    };
    if status == "cancelled" {
        return Ok(json!([]));
    }
    offered(&engine_of(fr.as_ref()), stored(job).await?.into_iter())
}

/// `builds._job_records` for a job's build: (the job's repair section, its offered files - each with a fresh signed
/// link when `links`, else only labelled -, the logical keys of its stored files). Nothing for a job that is not the
/// caller's; only the repair section for a cancelled one.
pub async fn job_records(
    p: &Principal,
    job: uuid::Uuid,
    links: bool,
) -> Result<(Option<Value>, Value, Vec<String>), String> {
    let Some((status, _, fr)) = own_job(p, job).await? else {
        return Ok((None, json!([]), Vec::new()));
    };
    let fr = fr.filter(Value::is_object).unwrap_or_else(|| json!({}));
    let repair = fr.get("repair").filter(|r| r.is_object()).cloned();
    if status == "cancelled" {
        return Ok((repair, json!([]), Vec::new()));
    }
    let engine = engine_of(Some(&fr));
    let rows = stored(job).await?;
    let keys = rows
        .iter()
        .filter(|s| !s.key.is_empty())
        .map(|s| s.key.clone())
        .collect();
    let files = if links {
        offered(&engine, rows.into_iter())?
    } else {
        labelled(&engine, rows.into_iter())?
    };
    Ok((repair, files, keys))
}

/// `str(final_result.get("engine") or "")`.
fn engine_of(fr: Option<&Value>) -> String {
    let engine = object(fr).and_then(|f| f.get("engine"));
    engine
        .filter(|e| py_compat::truthy(e))
        .map_or_else(String::new, py_compat::to_str)
}

/// The job's stored files, in the downloads menu's order (`sorted(job.artifacts, key=_menu_rank)`).
async fn stored(job: uuid::Uuid) -> Result<Vec<Stored>, String> {
    let col = |e: sqlx::Error| e.to_string();
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query(
        "SELECT artifacts.artifact_type::text AS artifact_type, artifacts.logical_key, artifacts.storage_key, artifacts.size_bytes \
         FROM artifacts WHERE artifacts.job_id IN ($1)",
    )
    .bind(job)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    let mut menu = Vec::new();
    for r in &rows {
        let kind: String = r.try_get("artifact_type").map_err(col)?;
        let key: Option<String> = r.try_get("logical_key").map_err(col)?;
        let size: Option<i64> = r.try_get("size_bytes").map_err(col)?;
        let key = key.unwrap_or_default();
        let storage_key: String = r.try_get("storage_key").map_err(col)?;
        menu.push((
            menu_rank(&kind, &key),
            Stored {
                kind,
                key,
                storage_key,
                size,
            },
        ));
    }
    menu.sort_by_key(|(rank, _)| *rank);
    Ok(menu.into_iter().map(|(_, s)| s).collect())
}

/// A stored file a build may offer.
pub struct Stored {
    pub kind: String,
    pub key: String,
    pub storage_key: String,
    pub size: Option<i64>,
}

/// `builds._outputs`: the offered downloads among stored files, each with its label and a signed link.
pub fn offered(engine: &str, stored: impl Iterator<Item = Stored>) -> Result<Value, String> {
    let mut out = Vec::new();
    for s in stored {
        let kind = build_ledger_data_rs::port::output_kind(s.kind.clone(), s.key.clone())?;
        if let Some(kind) = kind {
            out.push(json!({
                "kind": kind,
                "label": artifact_label(&s.kind, engine, &s.key),
                "name": s.storage_key.rsplit('/').next().filter(|n| !n.is_empty()),
                "bytes": s.size,
                "url": signed_url(&s.storage_key, s.size)?,
            }));
        }
    }
    Ok(Value::Array(out))
}

/// `builds._labelled`: the offered downloads among stored files, each with its label and size (no link: the graph
/// only names them).
pub fn labelled(engine: &str, stored: impl Iterator<Item = Stored>) -> Result<Value, String> {
    let mut out = Vec::new();
    for s in stored {
        if let Some(kind) = build_ledger_data_rs::port::output_kind(s.kind.clone(), s.key.clone())?
        {
            let mut one = Map::new();
            one.insert("kind".into(), json!(kind));
            one.insert(
                "label".into(),
                json!(artifact_label(&s.kind, engine, &s.key)),
            );
            if !s.storage_key.is_empty() {
                let name = s.storage_key.rsplit('/').next().unwrap_or_default();
                one.insert("name".into(), json!(name));
            }
            if let Some(size) = s.size {
                one.insert("bytes".into(), json!(size));
            }
            out.push(Value::Object(one));
        }
    }
    Ok(Value::Array(out))
}

/// A download answered as Python's `Response(content, media_type, headers)` with an attachment name.
pub struct Download {
    pub body: Vec<u8>,
    pub media_type: &'static str,
    pub filename: String,
}

fn short(job: uuid::Uuid) -> String {
    job.hyphenated().to_string()[..8].to_owned()
}

/// `GET /{job_id}/report.html`: the mesh report page from the stored viewer payload.
pub async fn mesh_report(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<Result<Download, Refused>, String> {
    let data = match stored_payload(p, job, &VIEWER).await? {
        Ok(d) => d,
        Err(refused) => return Ok(Err(refused)),
    };
    let m = dict(&data).ok_or("AttributeError: the viewer payload is not a dict")?;
    if !m.get("surface").is_some_and(py_compat::truthy) {
        return Ok(Err((
            404,
            "No delivered mesh was stored for this job".into(),
        )));
    }
    let body = mesh_report_rs::port::mesh_report_html(Some(data.clone()))?;
    Ok(Ok(Download {
        body: body.into_bytes(),
        media_type: "text/html; charset=utf-8",
        filename: format!("mesh_report_{}.html", short(job)),
    }))
}

/// `GET /{job_id}/surface.vtk`: the delivered boundary as a legacy VTK file.
pub async fn surface_vtk(
    p: &Principal,
    job: uuid::Uuid,
) -> Result<Result<Download, Refused>, String> {
    let data = match stored_payload(p, job, &VIEWER).await? {
        Ok(d) => d,
        Err(refused) => return Ok(Err(refused)),
    };
    let m = dict(&data).ok_or("AttributeError: the viewer payload is not a dict")?;
    let none = || {
        Ok(Err((
            404,
            "No delivered mesh surface was stored for this job".into(),
        )))
    };
    let surface = match m.get("surface").filter(|s| py_compat::truthy(s)) {
        None => return none(),
        Some(s) => dict(s).ok_or("AttributeError: the surface is not a dict")?,
    };
    let kind = surface.get("kind");
    let delivered = kind == Some(&json!("polymesh"))
        || (kind == Some(&json!("stl")) && surface.get("is_mesh") == Some(&json!(true)));
    if !delivered {
        return none();
    }
    match vtk_export_rs::port::surface_to_vtk(crate::stored_json::plain_texts(Value::Object(
        surface.clone(),
    ))) {
        Ok(body) => Ok(Ok(Download {
            body,
            media_type: "application/octet-stream",
            filename: format!("mesh_quality_{}.vtk", short(job)),
        })),
        // `except ValueError as exc: raise HTTPException(404, str(exc))`
        Err(e) if e.starts_with("ValueError: ") => {
            Ok(Err((404, e["ValueError: ".len()..].to_owned())))
        }
        Err(e) => Err(e),
    }
}

/// `GET /{job_id}/signoff.html?check=`: the stored sign-off page with one solver's table shown.
pub async fn signoff(
    p: &Principal,
    job: uuid::Uuid,
    check: &str,
) -> Result<Result<Download, Refused>, String> {
    let Some((_, name)) = super::engine_tables::SOLVERS
        .iter()
        .find(|(k, _)| *k == check)
    else {
        return Ok(Err((404, "No such solver".into())));
    };
    let refusals = Refusals {
        logical_key: super::engine_tables::SIGNOFF_LOGICAL_KEY,
        cancelled: "",
        missing: "No sign-off report was stored for this job",
        unavailable: "The report is temporarily unavailable",
        corrupt: "",
        dict_only: false,
    };
    // the sign-off read does not refuse a cancelled run: only the job and its row
    let Some(_) = own_job(p, job).await? else {
        return Ok(Err((404, "Job not found".into())));
    };
    let raw = match stored_bytes_any(job, &refusals).await? {
        Ok(raw) => raw,
        Err(refused) => return Ok(Err(refused)),
    };
    let page = String::from_utf8_lossy(&raw).into_owned();
    let body = signoff_report_rs::port::with_check(page, check.to_owned(), (*name).to_owned())?;
    Ok(Ok(Download {
        body: body.into_bytes(),
        media_type: "text/html; charset=utf-8",
        filename: format!("signoff_{}_{check}.html", short(job)),
    }))
}

/// The stored bytes of a payload row, whatever the job's status (the caller has checked the job).
async fn stored_bytes_any(
    job: uuid::Uuid,
    r: &Refusals,
) -> Result<Result<Vec<u8>, Refused>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let rows = sqlx::query("SELECT artifacts.storage_key FROM artifacts WHERE artifacts.job_id = $1 AND artifacts.logical_key = $2")
        .bind(job)
        .bind(r.logical_key)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    if rows.len() > 1 {
        return Err(
            "MultipleResultsFound: Multiple rows were found when one or none was required".into(),
        );
    }
    let Some(row) = rows.first() else {
        return Ok(Err((404, r.missing.into())));
    };
    let key: String = row.try_get("storage_key").map_err(|e| e.to_string())?;
    Ok(crate::storage::read_object(&key)
        .await
        .map_err(|_| (503, r.unavailable.into())))
}
