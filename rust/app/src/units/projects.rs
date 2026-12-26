//! Glue from the front door to `projects-rs`: `GET /api/v1/projects` (`api/v1/projects.py`
//! `list_projects` -> `application/projects.py` `list_projects` / `group` / `run_item`), with the
//! repository's two queries as SQLAlchemy compiles them (`project_repository.parts` / `runs`).

use std::collections::HashMap;

use axum::extract::{Request, State};
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use chrono::{DateTime, Timelike, Utc};
use py_compat::{to_str, truthy};
use serde_json::{Map, Value, json};
use sqlx::Row;

use crate::auth::{self, Credential};

#[path = "cancel_read.rs"]
pub(in crate::units) mod cancel_read;
#[path = "engine_tables.rs"]
pub(super) mod engine_tables;
#[path = "finished_face.rs"]
mod finished_face;
#[path = "geometry_files.rs"]
mod geometry_files;
#[path = "job_status.rs"]
pub(super) mod job_status;
#[path = "review_decision.rs"]
mod review_decision;
#[path = "review_read.rs"]
mod review_read;
#[path = "review_run.rs"]
mod review_run;
use crate::original;
use crate::python_api::{self, json as respond};

const PROJECTS_MAX: i64 = 500;
const RUNS_MAX: i64 = 3000;

const PARTS_SQL: &str = "SELECT chat_sessions.id::text, chat_sessions.name, chat_sessions.domain, chat_sessions.created_at, \
    chat_sessions.updated_at, geometry_sources.original_filename AS file FROM chat_sessions \
    LEFT OUTER JOIN geometry_sources ON geometry_sources.id = chat_sessions.geometry_source_id \
    WHERE {scope} AND (chat_sessions.geometry_source_id IS NOT NULL OR chat_sessions.name IS NOT NULL) \
    ORDER BY chat_sessions.updated_at DESC, chat_sessions.id DESC LIMIT $2";

const RUNS_SQL: &str = "SELECT simulation_jobs.id::text, simulation_jobs.status::text, simulation_jobs.created_at, \
    simulation_jobs.ended_at, simulation_jobs.current_attempt, simulation_jobs.failed_reason::text, \
    simulation_jobs.dispute_operation_key IS NOT NULL AS is_rerun, simulation_jobs.dispatch_payload ->> 'session_id' AS session_id, \
    simulation_jobs.dispatch_payload ->> 'purpose' AS purpose, jsonb_build_object('status', simulation_jobs.final_result -> 'status', \
    'reviewer_verdict', simulation_jobs.final_result -> 'reviewer_verdict', 'requirement_caveats', simulation_jobs.final_result -> 'requirement_caveats', \
    'failure_category', simulation_jobs.final_result -> 'failure_category', 'purpose', simulation_jobs.final_result -> 'purpose', \
    'mesh_size', simulation_jobs.final_result -> 'mesh_size') AS final, geometry_sources.original_filename AS file, \
    coalesce(chat_sessions.domain, nullif(simulation_jobs.dispatch_payload ->> 'domain', '')) AS label, part_builds.number AS build_number, \
    CASE WHEN part_builds.number IS NOT NULL AND part_builds.study_id IS NULL THEN \
    (SELECT count(*) FROM part_builds AS other WHERE other.session_id = part_builds.session_id AND other.study_id IS NULL AND other.number <= part_builds.number) + \
    (SELECT count(DISTINCT other.study_id) FROM part_builds AS other WHERE other.session_id = part_builds.session_id AND other.study_id IS NOT NULL \
    AND other.number < part_builds.number) END AS build_k \
    FROM simulation_jobs LEFT OUTER JOIN geometry_sources ON geometry_sources.id = simulation_jobs.geometry_source_id \
    LEFT OUTER JOIN chat_sessions ON chat_sessions.job_id = simulation_jobs.id LEFT OUTER JOIN part_builds ON part_builds.job_id = simulation_jobs.id \
    WHERE {scope} ORDER BY simulation_jobs.created_at DESC, simulation_jobs.id DESC LIMIT $2";

pub async fn handle(route: &str, params: HashMap<String, String>, mut req: Request) -> Response {
    // routes with a query or a body of their own: every parameter judged as FastAPI judges it
    if matches!(
        route,
        "GET /api/v1/projects"
            | "GET /api/v1/simulation"
            | "PATCH /api/v1/projects/{session_id}"
            | "GET /api/v1/simulation/{job_id}/signoff.html"
    ) {
        let (req, v) = match crate::validation::values_for_owner(route, req, &params).await {
            Ok(checked) => checked,
            Err(answer) => return answer,
        };
        let limit = v.int("limit").unwrap_or_default();
        let cursor = v.str("cursor").map(str::to_owned);
        return match (route, v.uuid("session_id"), v.uuid("job_id")) {
            ("GET /api/v1/projects", _, _) => list(req, limit).await,
            ("GET /api/v1/simulation", _, _) => list_runs(req, limit, cursor).await,
            (_, Some(session_id), _) => {
                let name = v.str("name").unwrap_or_default().to_owned();
                one(session_id, Some(name), req).await
            }
            (_, _, Some(job)) => {
                let check = v.str("check").map(str::to_owned);
                stored_route(route, job, check, req).await
            }
            _ => to_python(req).await,
        };
    }
    // the `uuid.UUID` path parameters, read as FastAPI reads them before any handler runs
    let ids: &[&str] = match route {
        "GET /api/v1/chat/attachments/{session_id}/{attachment_id}" => &["session_id"],
        "GET /api/v1/simulation/{job_id}/artifacts/{artifact_id}/download" => {
            &["job_id", "artifact_id"]
        }
        "GET /api/v1/projects/{session_id}" | "PATCH /api/v1/projects/{session_id}" => {
            &["session_id"]
        }
        r if r.starts_with("GET /api/v1/simulation/{job_id}") => &["job_id"],
        r if r.starts_with("GET /api/v1/geometry/{session_id}") => &["session_id"],
        _ => &[],
    };
    let params = match crate::validation::path_uuids(&params, ids) {
        Ok(canonical) => canonical,
        Err(_) if auth::left_to_python(req.headers()) => return to_python(req).await,
        Err(items) => return crate::validation::refused_for_owner(req, items).await,
    };
    if route == "POST /api/v1/simulation/{job_id}/faces/at" {
        // the face computed here (finished_face.rs); the geometry service, when deployed, only for what Rust leaves
        if auth::left_to_python(req.headers()) {
            return to_python(req).await;
        }
        let Some(job_id) = canonical_param(&params, "job_id") else {
            return to_python(req).await;
        };
        return finished_face::handle(job_id, req).await;
    }
    if route == "POST /api/v1/geometry/{session_id}/check/faces/at" {
        // the face computed here (geometry_files.rs `face_at`); the geometry service, when deployed, only for what Rust
        // leaves
        if auth::left_to_python(req.headers()) {
            return to_python(req).await;
        }
        let Some(session_id) = canonical_param(&params, "session_id") else {
            return to_python(req).await;
        };
        return geometry_files::face_at(session_id, req).await;
    }
    // the writes whose whole signature the validator models: a refused id or body is FastAPI's 422 (after the
    // credential), answered here; a valid one goes on with its ids canonical
    let mut checked = None;
    let params = match route {
        "POST /api/v1/simulation/{job_id}/cancel"
        | "POST /api/v1/simulation/{job_id}/review/decision"
        | "POST /api/v1/simulation/{job_id}/review/run"
        | "POST /api/v1/geometry/{session_id}/check/retry" => {
            // (key callers served: their 422 comes after the credential, as for a header caller)
            if auth::left_to_python(req.headers()) {
                return to_python(req).await;
            }
            let id = if route.starts_with("POST /api/v1/geometry") {
                "session_id"
            } else {
                "job_id"
            };
            req = match crate::validation::values_for_owner(route, req, &params).await {
                Ok((req, values)) => {
                    checked = Some(values);
                    req
                }
                Err(answer) => return answer,
            };
            match crate::validation::path_uuids(&params, &[id]) {
                Ok(canonical) => canonical,
                Err(_) => return to_python(req).await,
            }
        }
        _ => params,
    };
    if route.starts_with("POST /api/v1/geometry/{session_id}/check/retry") {
        // ADR-012: answered through the geometry service when one is deployed (units/check_retry.rs); Python's otherwise
        return match (
            crate::geometry::configured(),
            canonical_param(&params, "session_id"),
            &checked,
        ) {
            (true, Some(sid), Some(values)) => {
                let asked = values.str("step").map(str::to_owned);
                super::check_retry::handle(sid, asked, req).await
            }
            _ => to_python(req).await,
        };
    }
    if route.starts_with("GET /api/v1/geometry/{session_id}") {
        if auth::left_to_python(req.headers()) {
            return to_python(req).await;
        }
        let by_service = route.ends_with("{session_id}/check")
            || route.ends_with("/plan-sizes")
            || route.ends_with("/thickness");
        if by_service {
            let Some(session_id) = canonical_param(&params, "session_id") else {
                return to_python(req).await;
            };
            // through the geometry service (ADR-012) when one is deployed
            if route.ends_with("/thickness") && crate::geometry::configured() {
                return geometry_files::thickness(session_id, req).await;
            }
            if route.ends_with("/plan-sizes") && crate::geometry::configured() {
                return geometry_files::plan_sizes(session_id, req).await;
            }
            if route.ends_with("{session_id}/check") && crate::geometry::configured() {
                return geometry_files::stage_check(session_id, req).await;
            }
            return to_python(req).await;
        }
        let Some(session_id) = canonical_param(&params, "session_id") else {
            return to_python(req).await;
        };
        return geometry_files::handle(route, session_id, req).await;
    }
    if route == "POST /api/v1/simulation/{job_id}/review/decision"
        || route == "POST /api/v1/simulation/{job_id}/review/run"
    {
        let job_id = canonical_param(&params, "job_id");
        if auth::left_to_python(req.headers()) || job_id.is_none() {
            return to_python(req).await;
        }
        if review_read::review_off() {
            return review_read::write_while_off(route, req).await;
        }
        // with review on, the decision on one item (its redirect asks the model) is answered here
        if let (Some(job_id), Some(values), true) = (job_id, &checked, route.ends_with("/decision"))
            && review_decision::review_on()
        {
            return review_decision::handle(job_id, values, req).await;
        }
        // with review on, the re-run (an enqueue of the parked job) is answered here
        if let (Some(job_id), true) = (job_id, route.ends_with("/run"))
            && review_decision::review_on()
        {
            return review_run::handle(job_id, req).await;
        }
        return to_python(req).await;
    }
    if route == "POST /api/v1/simulation/{job_id}/cancel" {
        if auth::left_to_python(req.headers()) {
            return to_python(req).await;
        }
        let Some(job_id) = canonical_param(&params, "job_id") else {
            return to_python(req).await;
        };
        return cancel_read::handle(job_id, req).await;
    }
    if route == "GET /api/v1/simulation/{job_id}/review" {
        if auth::left_to_python(req.headers()) {
            return to_python(req).await;
        }
        let Some(job_id) = canonical_param(&params, "job_id") else {
            return to_python(req).await;
        };
        return review_read::handle(job_id, req).await;
    }
    match route {
        "GET /api/v1/chat/attachments/{session_id}/{attachment_id}" => {
            attachment(params, req).await
        }
        "GET /api/v1/simulation/{job_id}/artifacts/{artifact_id}/download" => {
            download_link(params, req).await
        }
        "GET /api/v1/simulation/{job_id}" => job_status_route(params, req).await,
        "GET /api/v1/simulation/{job_id}/surface"
        | "GET /api/v1/simulation/{job_id}/repair/surfaces"
        | "GET /api/v1/simulation/{job_id}/repair/report.json"
        | "GET /api/v1/simulation/{job_id}/section.bin"
        | "GET /api/v1/simulation/{job_id}/repair/report.html"
        | "GET /api/v1/simulation/{job_id}/report.html"
        | "GET /api/v1/simulation/{job_id}/surface.vtk" => match canonical_param(&params, "job_id")
        {
            Some(job) => stored_route(route, job, None, req).await,
            None => to_python(req).await,
        },
        _ => match canonical_id(&params) {
            Some(session_id) => one(session_id, None, req).await,
            None => to_python(req).await,
        },
    }
}

const NOT_FOUND: &str = "This project was not found.";

/// The path's session id when it is a canonical (lowercase, hyphenated) UUID; any other spelling
/// goes to Python, whose parser decides what it accepts and how it refuses.
fn canonical_id(params: &HashMap<String, String>) -> Option<uuid::Uuid> {
    canonical_param(params, "session_id")
}

/// `GET` and `PATCH /api/v1/projects/{session_id}` (`rename`: `RenameIn.name`, as validated).
async fn one(session_id: uuid::Uuid, rename: Option<String>, req: Request) -> Response {
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    let got = match rename {
        Some(raw) => rename_project(&principal, session_id, &raw).await,
        None => read_project(&principal, session_id).await,
    };
    match got {
        Ok(Some(body)) => respond(StatusCode::OK, &body),
        Ok(None) => respond(StatusCode::NOT_FOUND, &json!({ "detail": NOT_FOUND })),
        Err(e) => python_api::server_error("projects", e),
    }
}

const PART_SQL: &str = "SELECT chat_sessions.id::text, chat_sessions.name, chat_sessions.domain, \
    geometry_sources.original_filename AS file FROM chat_sessions \
    LEFT OUTER JOIN geometry_sources ON geometry_sources.id = chat_sessions.geometry_source_id \
    WHERE chat_sessions.id = $2 AND {scope}";

/// `projects.read_project`.
async fn read_project(
    p: &auth::Principal,
    session_id: uuid::Uuid,
) -> Result<Option<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    let row = sqlx::query(&PART_SQL.replace("{scope}", &where_))
        .bind(arg)
        .bind(session_id)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
    let Some(row) = row else { return Ok(None) };
    let col = |e: sqlx::Error| e.to_string();
    let id: String = row.try_get("id").map_err(col)?;
    let name: Option<String> = row.try_get("name").map_err(col)?;
    let file: Option<String> = row.try_get("file").map_err(col)?;
    let domain: Option<String> = row.try_get("domain").map_err(col)?;
    let title = projects_rs::port::project_title(name.clone(), file.clone(), domain)?;
    Ok(Some(
        json!({ "id": id, "session_id": id, "name": name, "file": file, "title": title }),
    ))
}

/// `projects.rename_project`: the new name (or NULL, called after its file again), keeping its
/// place in the list (`updated_at` written back as it was); `None` when the part is not the caller's.
async fn rename_project(
    p: &auth::Principal,
    session_id: uuid::Uuid,
    raw: &str,
) -> Result<Option<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let name = projects_rs::port::clean_name(Value::String(raw.to_owned()))?;
    let (where_, arg) = scope("chat_sessions", p);
    let sql = format!(
        "UPDATE chat_sessions SET name=$3, updated_at=chat_sessions.updated_at WHERE chat_sessions.id = $2 AND {where_}"
    );
    let done = sqlx::query(&sql)
        .bind(arg)
        .bind(session_id)
        .bind(name)
        .execute(pool)
        .await
        .map_err(|e| e.to_string())?;
    if done.rows_affected() == 0 {
        return Ok(None);
    }
    read_project(p, session_id).await
}

async fn list(req: Request, limit: i64) -> Response {
    // Requests Python answers are counted by Python's limiter: decide before counting here.
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    match list_projects(&principal, limit).await {
        Ok(body) => respond(StatusCode::OK, &body),
        Err(e) => python_api::server_error("projects", e),
    }
}

pub(super) async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => original::proxy(State(o), req).await,
        None => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

/// For `Credential::Proxy`, which `auth::resolve` no longer makes (it answers a bearer key itself since 2026-12-23).
pub(super) fn unreachable_proxy() -> auth::Principal {
    auth::Principal {
        owner_id: String::new(),
        organization_id: String::new(),
    }
}

/// `tenant_scope.scope` for one table: the organisation when it is a UUID, else the owner.
pub(super) fn scope(table: &str, p: &auth::Principal) -> (String, String) {
    match uuid::Uuid::parse_str(&p.organization_id) {
        Ok(org) => (
            format!("{table}.organization_id = $1::uuid"),
            org.to_string(),
        ),
        Err(_) => (format!("{table}.owner_id = $1"), p.owner_id.clone()),
    }
}

/// `application/projects.py` `list_projects`.
async fn list_projects(p: &auth::Principal, limit: i64) -> Result<Value, String> {
    // max(1, min(PROJECTS_MAX, int(limit or PROJECTS_MAX))): a limit of 0 reads as PROJECTS_MAX
    let bounded = 1.max(PROJECTS_MAX.min(if limit == 0 { PROJECTS_MAX } else { limit }));
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (part_where, part_arg) = scope("chat_sessions", p);
    let parts = sqlx::query(&PARTS_SQL.replace("{scope}", &part_where))
        .bind(part_arg)
        .bind(bounded + 1)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    let (run_where, run_arg) = scope("simulation_jobs", p);
    let runs = sqlx::query(&RUNS_SQL.replace("{scope}", &run_where))
        .bind(run_arg)
        .bind(RUNS_MAX + 1)
        .fetch_all(pool)
        .await
        .map_err(|e| e.to_string())?;
    let more_parts = i64::try_from(parts.len()).unwrap_or(i64::MAX) > bounded;
    let more_runs = i64::try_from(runs.len()).unwrap_or(i64::MAX) > RUNS_MAX;
    let take = |n: i64| usize::try_from(n).unwrap_or(usize::MAX);
    let projects = group(
        &parts[..parts.len().min(take(bounded))],
        &runs[..runs.len().min(take(RUNS_MAX))],
    )?;
    let more = more_parts || more_runs || projects.len() > take(bounded);
    let items: Vec<Value> = projects.into_iter().take(take(bounded)).collect();
    Ok(json!({ "items": items, "more": more }))
}

/// `datetime.isoformat()` of an aware UTC value.
pub(super) fn iso(t: Option<DateTime<Utc>>) -> Value {
    match t {
        None => Value::Null,
        Some(t) if t.nanosecond() / 1000 == 0 => {
            Value::String(t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string())
        }
        Some(t) => Value::String(t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()),
    }
}

fn get<'a>(m: &'a Map<String, Value>, k: &str) -> &'a Value {
    m.get(k).unwrap_or(&Value::Null)
}

/// Python `int(x or 0)` on a JSON value.
fn py_int(v: &Value) -> Result<i64, String> {
    if !truthy(v) {
        return Ok(0);
    }
    match v {
        Value::Bool(b) => Ok(i64::from(*b)),
        Value::Number(n) => n
            .as_i64()
            .or_else(|| n.as_f64().map(|f| f.trunc() as i64))
            .ok_or_else(|| "int".into()),
        Value::String(s) => s
            .trim()
            .replace('_', "")
            .parse()
            .map_err(|_| format!("invalid literal for int(): {s:?}")),
        _ => Err("int() argument must be a string or a number".into()),
    }
}

/// `final_result.review_outcome_of` of a stored record.
pub(crate) fn review_outcome_of(fr: &Map<String, Value>) -> Result<Option<String>, String> {
    final_result_rs::port::review_outcome_of(Some(Value::Object(fr.clone())))
}

/// `api/v1/simulation.py` `mesh_kind_of` for a lean run row.
pub(crate) fn mesh_kind(purpose: Option<&str>, fr: &Map<String, Value>) -> Option<&'static str> {
    let from_final = get(fr, "purpose");
    let purpose = match purpose.filter(|p| !p.is_empty()) {
        Some(p) => p.to_owned(),
        None if truthy(from_final) => to_str(from_final),
        None => String::new(),
    };
    match purpose.as_str() {
        "external_cfd" => return Some("cfd_external"),
        "internal_cfd" => return Some("cfd_internal"),
        "structural" => {}
        _ => return None,
    }
    let noun = match get(fr, "mesh_size") {
        Value::Object(size) if truthy(get(size, "noun")) => to_str(get(size, "noun")),
        _ => String::new(),
    };
    Some(if noun == "shell elements" {
        "shell"
    } else if noun.is_empty() {
        "fea"
    } else {
        "fea_solid"
    })
}

fn kind_words(kind: Option<&str>) -> &'static str {
    match kind.unwrap_or("") {
        "cfd_external" => "CFD external",
        "cfd_internal" => "CFD internal",
        "fea_solid" => "FEA solid",
        "shell" => "Shell",
        "mixed" => "Shell and solid",
        "fea" => "FEA",
        _ => "",
    }
}

/// `projects.run_item`.
fn run_item(r: &sqlx::postgres::PgRow) -> Result<Value, String> {
    let col = |e: sqlx::Error| e.to_string();
    let final_value: Value = r.try_get("final").map_err(col)?;
    let empty = Map::new();
    let fr = final_value.as_object().unwrap_or(&empty);
    let status: String = r
        .try_get::<Option<String>, _>("status")
        .map_err(col)?
        .unwrap_or_default();
    let purpose: Option<String> = r.try_get("purpose").map_err(col)?;
    let outcome = review_outcome_of(fr)?;
    let kind = mesh_kind(purpose.as_deref(), fr);
    let mark = projects_rs::port::mark(Some(status.clone()), outcome.clone())?;
    let k: Option<i64> = r.try_get("build_k").map_err(col)?;
    Ok(json!({
        "id": r.try_get::<String, _>("id").map_err(col)?,
        "status": status,
        "review_outcome": outcome,
        "tone": mark["tone"], "status_words": mark["status_words"], "verdict": mark["verdict"],
        "mesh_kind": kind,
        "kind_words": kind_words(kind),
        "created_at": iso(r.try_get("created_at").map_err(col)?),
        "ended_at": iso(r.try_get("ended_at").map_err(col)?),
        "attempts": r.try_get::<Option<i32>, _>("current_attempt").map_err(col)?,
        "failed_reason": r.try_get::<Option<String>, _>("failed_reason").map_err(col)?,
        "is_rerun": r.try_get::<Option<bool>, _>("is_rerun").map_err(col)?.unwrap_or(false),
        "build_number": r.try_get::<Option<i32>, _>("build_number").map_err(col)?,
        "build_name": k.filter(|k| *k != 0).map(|k| format!("Build {k}")),
        "label": r.try_get::<Option<String>, _>("label").map_err(col)?,
    }))
}

struct Project {
    id: String,
    session_id: Option<String>,
    name: Option<String>,
    file: Option<String>,
    label: Option<String>,
    created: Option<DateTime<Utc>>,
    updated: Option<DateTime<Utc>>,
    runs: Vec<Value>,
}

fn touch(p: &mut Project, created: Option<DateTime<Utc>>, updated: Option<DateTime<Utc>>) {
    if let Some(c) = created
        && p.created.is_none_or(|x| c < x)
    {
        p.created = Some(c);
    }
    if let Some(u) = updated
        && p.updated.is_none_or(|x| u > x)
    {
        p.updated = Some(u);
    }
}

/// `projects.group`.
fn group(
    parts: &[sqlx::postgres::PgRow],
    runs: &[sqlx::postgres::PgRow],
) -> Result<Vec<Value>, String> {
    let col = |e: sqlx::Error| e.to_string();
    let mut order: Vec<Project> = Vec::new();
    let mut index: HashMap<String, usize> = HashMap::new();
    let mut project =
        |key: String, session_id: Option<String>, order: &mut Vec<Project>| -> usize {
            *index.entry(key.clone()).or_insert_with(|| {
                order.push(Project {
                    id: key,
                    session_id,
                    name: None,
                    file: None,
                    label: None,
                    created: None,
                    updated: None,
                    runs: Vec::new(),
                });
                order.len() - 1
            })
        };
    for s in parts {
        let id: String = s.try_get("id").map_err(col)?;
        let i = project(id.clone(), Some(id), &mut order);
        let p = &mut order[i];
        p.name = s.try_get("name").map_err(col)?;
        p.file = s.try_get("file").map_err(col)?;
        p.label = s.try_get("domain").map_err(col)?;
        touch(
            p,
            s.try_get("created_at").map_err(col)?,
            s.try_get("updated_at").map_err(col)?,
        );
    }
    for r in runs {
        let sid: Option<String> = r
            .try_get::<Option<String>, _>("session_id")
            .map_err(col)?
            .filter(|s| !s.is_empty());
        let rid: String = r.try_get("id").map_err(col)?;
        let key = sid.clone().unwrap_or_else(|| format!("run:{rid}"));
        let i = project(key, sid, &mut order);
        let item = run_item(r)?;
        let p = &mut order[i];
        p.runs.push(item);
        if p.file.as_deref().is_none_or(str::is_empty) {
            p.file = r.try_get("file").map_err(col)?;
        }
        if p.label.as_deref().is_none_or(str::is_empty) {
            p.label = r.try_get("label").map_err(col)?;
        }
        let when: Option<DateTime<Utc>> = r.try_get("created_at").map_err(col)?;
        touch(p, when, when);
    }
    let mut out: Vec<(Option<DateTime<Utc>>, String, Value)> = Vec::new();
    for p in order {
        let latest = p.runs.first();
        let pick = |k: &str| latest.map_or(Value::Null, |l| l[k].clone());
        let title =
            projects_rs::port::project_title(p.name.clone(), p.file.clone(), p.label.clone())?;
        let (tone, words, verdict) = match latest {
            Some(l) => (
                l["tone"].clone(),
                l["status_words"].clone(),
                l["verdict"].clone(),
            ),
            None => (json!(""), json!("No run yet"), json!("No run yet")),
        };
        let body = json!({
            "id": p.id, "session_id": p.session_id, "title": title, "name": p.name, "file": p.file,
            "created_at": iso(p.created), "updated_at": iso(p.updated),
            "status": pick("status"), "review_outcome": pick("review_outcome"),
            "tone": tone, "status_words": words, "verdict": verdict,
            "mesh_kind": pick("mesh_kind"),
            "kind_words": latest.map_or(json!(""), |l| l["kind_words"].clone()),
            "latest_run_id": pick("id"),
            "run_count": p.runs.len(),
            "runs": p.runs,
        });
        out.push((p.updated, p.id, body));
    }
    // sort by (updated or datetime.min, id), newest first; stable for ties like Python's
    out.sort_by(|a, b| {
        (b.0.unwrap_or(DateTime::<Utc>::MIN_UTC), &b.1)
            .cmp(&(a.0.unwrap_or(DateTime::<Utc>::MIN_UTC), &a.1))
    });
    Ok(out.into_iter().map(|(_, _, v)| v).collect())
}

/// `GET /api/v1/simulation` (`api/v1/simulation.py` `list_jobs`): the caller's runs, one page.
async fn list_runs(req: Request, limit: i64, cursor: Option<String>) -> Response {
    let before = match cursor.as_deref().filter(|c| !c.is_empty()) {
        None => None,
        Some(c) => match super::pagination::canonical_cursor(c) {
            Some(b) => Some(b),
            None => return to_python(req).await,
        },
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    match runs_page(&principal, limit, before).await {
        Ok(body) => respond(StatusCode::OK, &body),
        Err(e) => python_api::server_error("projects", e),
    }
}

/// `svc.list_runs` with `listing.page`, each row as `list_jobs` renders it.
async fn runs_page(
    p: &auth::Principal,
    limit: i64,
    before: Option<(DateTime<Utc>, uuid::Uuid)>,
) -> Result<Value, String> {
    let bounded = pagination_rs::port::clamp_limit(limit)?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("simulation_jobs", p);
    let base = format!(
        "SELECT simulation_jobs.id::text AS id, simulation_jobs.status::text AS status, simulation_jobs.created_at, simulation_jobs.ended_at, \
         simulation_jobs.current_attempt, simulation_jobs.failed_reason::text AS failed_reason, \
         simulation_jobs.dispute_operation_key IS NOT NULL AS is_rerun, simulation_jobs.dispatch_payload, simulation_jobs.final_result, \
         coalesce(chat_sessions.domain, nullif(jsonb_extract_path_text(simulation_jobs.dispatch_payload, 'domain'), '')) AS task_label, \
         geometry_sources.original_filename \
         FROM simulation_jobs LEFT OUTER JOIN chat_sessions ON chat_sessions.job_id = simulation_jobs.id \
         LEFT OUTER JOIN geometry_sources ON geometry_sources.id = simulation_jobs.geometry_source_id WHERE {where_}"
    );
    let order = " ORDER BY simulation_jobs.created_at DESC, simulation_jobs.id DESC";
    let rows = match before {
        None => sqlx::query(&format!("{base}{order} LIMIT $2")).bind(arg).bind(bounded + 1).fetch_all(pool).await,
        Some((t, id)) => {
            sqlx::query(&format!("{base} AND (simulation_jobs.created_at, simulation_jobs.id) < ($2, $3::uuid){order} LIMIT $4"))
                .bind(arg)
                .bind(t)
                .bind(id)
                .bind(bounded + 1)
                .fetch_all(pool)
                .await
        }
    }
    .map_err(|e| e.to_string())?;
    let has_more = i64::try_from(rows.len()).unwrap_or(i64::MAX) > bounded;
    let window = &rows[..rows
        .len()
        .min(usize::try_from(bounded).unwrap_or(usize::MAX))];
    let col = |e: sqlx::Error| e.to_string();
    let empty = Map::new();
    let mut items = Vec::with_capacity(window.len());
    for r in window {
        let payload: Option<Value> = r.try_get("dispatch_payload").map_err(col)?;
        let final_result: Option<Value> = r.try_get("final_result").map_err(col)?;
        let fr = final_result
            .as_ref()
            .and_then(Value::as_object)
            .unwrap_or(&empty);
        // mesh_kind_of reads the payload's purpose (str(x or "")), then the record's
        let purpose = payload
            .as_ref()
            .and_then(Value::as_object)
            .and_then(|m| m.get("purpose"))
            .filter(|v| truthy(v))
            .map(to_str);
        // `_review_outcome` never breaks a read: an error reads as None
        let outcome = final_result
            .as_ref()
            .and_then(Value::as_object)
            .map(|m| review_outcome_of(m).ok().flatten())
            .unwrap_or(None);
        let filename: Option<String> = r.try_get("original_filename").map_err(col)?;
        items.push(json!({
            "id": r.try_get::<String, _>("id").map_err(col)?,
            "status": r.try_get::<Option<String>, _>("status").map_err(col)?,
            "task_label": r.try_get::<Option<String>, _>("task_label").map_err(col)?,
            "is_rerun": r.try_get::<Option<bool>, _>("is_rerun").map_err(col)?.unwrap_or(false),
            "created_at": iso(r.try_get("created_at").map_err(col)?),
            "ended_at": iso(r.try_get("ended_at").map_err(col)?),
            "attempts": r.try_get::<Option<i32>, _>("current_attempt").map_err(col)?,
            "failed_reason": r.try_get::<Option<String>, _>("failed_reason").map_err(col)?,
            "review_outcome": outcome,
            "geometry_filename": filename.filter(|f| !f.is_empty()),
            "mesh_kind": mesh_kind(purpose.as_deref(), fr),
        }));
    }
    let next_cursor = match window.last() {
        Some(last) if has_more => {
            let t: DateTime<Utc> = last.try_get("created_at").map_err(col)?;
            let id: uuid::Uuid =
                uuid::Uuid::parse_str(&last.try_get::<String, _>("id").map_err(col)?)
                    .map_err(|e| e.to_string())?;
            Value::String(super::pagination::cursor_for(t, id)?)
        }
        _ => Value::Null,
    };
    Ok(json!({ "items": items, "next_cursor": next_cursor }))
}

/// A path parameter when it is a canonical (lowercase, hyphenated) UUID; FastAPI reads other
/// spellings too, so those go to Python.
pub(super) fn canonical_param(params: &HashMap<String, String>, name: &str) -> Option<uuid::Uuid> {
    let raw = params.get(name)?;
    uuid::Uuid::parse_str(raw)
        .ok()
        .filter(|u| u.hyphenated().to_string() == *raw)
}

/// `job_service.DOWNLOAD_LINK_SLOW_BYTES_PER_S` and `DOWNLOAD_LINK_MAX_TTL_S`.
const DOWNLOAD_LINK_SLOW_BYTES_PER_S: i64 = 125_000;
const DOWNLOAD_LINK_MAX_TTL_S: i64 = 12 * 3600;

/// `job_service.download_link_ttl`.
fn download_link_ttl(size_bytes: i64) -> Result<i64, String> {
    let floor = python_api::int_env("MINIO_SIGNED_URL_TTL", "900")?.max(1);
    let size = size_bytes.max(0);
    let needed = size / DOWNLOAD_LINK_SLOW_BYTES_PER_S
        + i64::from(size % DOWNLOAD_LINK_SLOW_BYTES_PER_S != 0);
    Ok(floor.max(needed).min(floor.max(DOWNLOAD_LINK_MAX_TTL_S)))
}

/// `job_service.download_name`.
fn download_name(storage_key: &str) -> String {
    let trimmed = storage_key.trim_end_matches('/');
    let last = trimmed.rsplit('/').next().unwrap_or("");
    if last.is_empty() {
        "download".into()
    } else {
        last.into()
    }
}

/// `minio.attachment_disposition`: an ASCII fallback plus the RFC 5987 UTF-8 form, the latter
/// `urllib.parse.quote(raw, safe='')` (unreserved `A-Za-z0-9_.-~` kept, every other byte `%XX`).
pub(super) fn attachment_disposition(name: &str) -> String {
    let raw = if name.is_empty() { "download" } else { name };
    let ascii: String = raw
        .chars()
        .map(|c| {
            if (32..127).contains(&u32::from(c)) && c != '"' && c != '\\' {
                c
            } else {
                '_'
            }
        })
        .collect();
    let quoted: String = raw
        .bytes()
        .map(|b| match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'_' | b'.' | b'-' | b'~' => {
                char::from(b).to_string()
            }
            _ => format!("%{b:02X}"),
        })
        .collect();
    format!("attachment; filename=\"{ascii}\"; filename*=UTF-8''{quoted}")
}

/// `GET /api/v1/simulation/{job_id}/artifacts/{artifact_id}/download` (`api/v1/simulation.py`
/// `download_link`): a newly signed link for one deliverable the job read lists.
async fn download_link(params: HashMap<String, String>, req: Request) -> Response {
    let (Some(job_id), Some(artifact_id)) = (
        canonical_param(&params, "job_id"),
        canonical_param(&params, "artifact_id"),
    ) else {
        return to_python(req).await;
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    match fresh_link(&principal, job_id, artifact_id).await {
        Ok(Ok(body)) => respond(StatusCode::OK, &body),
        Ok(Err(detail)) => respond(StatusCode::NOT_FOUND, &json!({ "detail": detail })),
        Err(e) => python_api::server_error("projects download_link", e),
    }
}

/// The job read (`get_for_owner`), the row the job read would list (never on a cancelled job, never
/// the viewer's payload), then `fresh_download_link`. `Ok(Err(detail))` is a 404.
async fn fresh_link(
    p: &auth::Principal,
    job_id: uuid::Uuid,
    artifact_id: uuid::Uuid,
) -> Result<Result<Value, &'static str>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("simulation_jobs", p);
    let job = sqlx::query(&format!(
        "SELECT simulation_jobs.status::text AS status FROM simulation_jobs \
         WHERE simulation_jobs.id = $2::uuid AND {where_}"
    ))
    .bind(arg)
    .bind(job_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(job) = job else {
        return Ok(Err("Job not found"));
    };
    let status: Option<String> = job.try_get("status").map_err(|e| e.to_string())?;
    if status.as_deref() == Some("cancelled") {
        return Ok(Err("Download not found"));
    }
    let row = sqlx::query(
        "SELECT artifacts.storage_key, artifacts.size_bytes FROM artifacts \
         WHERE artifacts.job_id = $1 AND artifacts.id = $2 AND artifacts.artifact_type::text <> 'viewer_data'",
    )
    .bind(job_id)
    .bind(artifact_id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(row) = row else {
        return Ok(Err("Download not found"));
    };
    let storage_key: String = row.try_get("storage_key").map_err(|e| e.to_string())?;
    let size_bytes: Option<i64> = row.try_get("size_bytes").map_err(|e| e.to_string())?;
    let recorded = size_bytes.unwrap_or(0);
    // a row whose size was never recorded is measured in the store; an unmeasured file still gets
    // a link (`_stored_size` logs and answers 0)
    let measured = if recorded == 0 {
        crate::storage::stat_size(&storage_key)
            .await
            .unwrap_or_else(|e| {
                eprintln!("download link: could not measure {storage_key} ({e})");
                0
            })
    } else {
        recorded
    };
    let ttl = download_link_ttl(measured)?;
    let key = crate::storage::normalize_key(&storage_key)
        .map_err(|e| format!("minio signed url failed for {storage_key}: {e}"))?;
    let url = crate::storage::presigned_with(
        "GET",
        &key,
        ttl,
        Utc::now(),
        &[(
            "response-content-disposition",
            attachment_disposition(&download_name(&storage_key)),
        )],
    );
    Ok(Ok(json!({
        "artifact_id": artifact_id.hyphenated().to_string(),
        "download_url": url,
        "expires_in_seconds": ttl,
        "size_bytes": recorded,
    })))
}

/// `GET /api/v1/simulation/{job_id}` (`units/job_status.rs`).
async fn job_status_route(params: HashMap<String, String>, req: Request) -> Response {
    let Some(job) = canonical_param(&params, "job_id") else {
        return to_python(req).await;
    };
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    match job_status::read(&principal, job).await {
        Ok(Some(body)) => respond(StatusCode::OK, &body),
        Ok(None) => respond(StatusCode::NOT_FOUND, &json!({ "detail": "Job not found" })),
        Err(e) => python_api::server_error("job_status", e),
    }
}

/// The job's stored-payload reads (`units/job_status.rs`): unannotated routes, `json.dumps` floats.
/// `check`: `/signoff.html`'s required query parameter, as validated.
async fn stored_route(
    route: &str,
    job: uuid::Uuid,
    check: Option<String>,
    req: Request,
) -> Response {
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    let download = if route.ends_with("/repair/report.html") {
        Some(job_status::repair_report_page(&principal, job).await)
    } else if route.ends_with("/report.html") {
        Some(job_status::mesh_report(&principal, job).await)
    } else if route.ends_with("/surface.vtk") {
        Some(job_status::surface_vtk(&principal, job).await)
    } else if let Some(check) = &check {
        Some(job_status::signoff(&principal, job, check).await)
    } else {
        None
    };
    if let Some(got) = download {
        return match got {
            // `get_surface_vtk`: `pieces.in_pieces(request, [body], ...)` (main #658)
            Ok(Ok(d)) if route.ends_with("/surface.vtk") => python_api::in_pieces(
                python_api::accepts_gzip(&headers),
                d.body,
                d.media_type,
                &[(
                    header::CONTENT_DISPOSITION,
                    format!("attachment; filename=\"{}\"", d.filename),
                )],
            ),
            Ok(Ok(d)) => {
                let mut res = (StatusCode::OK, axum::body::Body::from(d.body)).into_response();
                let h = res.headers_mut();
                h.insert(header::CONTENT_TYPE, HeaderValue::from_static(d.media_type));
                if let Ok(v) =
                    HeaderValue::from_str(&format!("attachment; filename=\"{}\"", d.filename))
                {
                    h.insert(header::CONTENT_DISPOSITION, v);
                }
                res.extensions_mut().insert(python_api::AnsweredHere);
                python_api::with_security_headers(res)
            }
            Ok(Err((status, detail))) => python_api::json_dumps(
                StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
                &json!({ "detail": detail }),
            ),
            Err(e) => python_api::server_error("job_status", e),
        };
    }
    if route.ends_with("/section.bin") {
        return match job_status::stored_bytes(&principal, job, &job_status::SECTION).await {
            Ok(Ok(raw)) => {
                // served gzipped as stored (the browser unpacks it), streamed from the store: no Content-Length
                let mut res = (StatusCode::OK, python_api::in_pieces_body(raw)).into_response();
                let h = res.headers_mut();
                h.insert(
                    header::CONTENT_TYPE,
                    HeaderValue::from_static("application/octet-stream"),
                );
                h.insert(header::CONTENT_ENCODING, HeaderValue::from_static("gzip"));
                h.insert(
                    header::CACHE_CONTROL,
                    HeaderValue::from_static("private, max-age=3600"),
                );
                res.extensions_mut().insert(python_api::AnsweredHere);
                python_api::with_security_headers(res)
            }
            Ok(Err((status, detail))) => python_api::json_dumps(
                StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
                &json!({ "detail": detail }),
            ),
            Err(e) => python_api::server_error("job_status", e),
        };
    }
    if route.ends_with("/surface") {
        // `get_surface`: `in_pieces(request, held.pieces(out))` (main #658)
        return match job_status::surface(&principal, job).await {
            Ok(Ok((body, held))) => match held.pieces(&crate::stored_json::from_port(body)) {
                Ok(bytes) => python_api::in_pieces(
                    python_api::accepts_gzip(&headers),
                    bytes,
                    "application/json",
                    &[],
                ),
                Err(e) => python_api::server_error("job_status", e),
            },
            Ok(Err((status, detail))) => python_api::json_dumps(
                StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
                &json!({ "detail": detail }),
            ),
            Err(e) => python_api::server_error("job_status", e),
        };
    }
    let got = if route.ends_with("/repair/surfaces") {
        job_status::repair_surfaces(&principal, job).await
    } else {
        job_status::repair_report(&principal, job).await
    };
    match got {
        Ok(Ok(body)) => python_api::json_dumps(StatusCode::OK, &body),
        Ok(Err((status, detail))) => python_api::json_dumps(
            StatusCode::from_u16(status).unwrap_or(StatusCode::INTERNAL_SERVER_ERROR),
            &json!({ "detail": detail }),
        ),
        Err(e) => python_api::server_error("job_status", e),
    }
}

/// `chat_attachments._SERVED`: the types a kept file is served as; anything else is plain text.
const SERVED: [&str; 4] = ["image/png", "image/jpeg", "image/webp", "application/pdf"];

/// `GET /api/v1/chat/attachments/{session_id}/{attachment_id}` (`chat_attachment_file`): one
/// attached file as kept, for its owner only (`chat_attachments.open_for_owner`).
async fn attachment(params: HashMap<String, String>, req: Request) -> Response {
    let Some(sid) = canonical_param(&params, "session_id") else {
        return to_python(req).await;
    };
    let id = params.get("attachment_id").cloned().unwrap_or_default();
    if auth::left_to_python(req.headers()) {
        return to_python(req).await;
    }
    let counted = crate::rate_limit::plan(&req);
    let headers = req.headers().clone();
    drop(req);
    if let Some(limited) = crate::rate_limit::enforce(counted).await {
        return limited;
    }
    let principal = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    let not_found = || {
        respond(
            StatusCode::NOT_FOUND,
            &json!({ "detail": "Attachment not found" }),
        )
    };
    let entry = match attachment_entry(&principal, sid, &id).await {
        Ok(Some(e)) => e,
        Ok(None) => return not_found(),
        Err(e) => return python_api::server_error("projects", e),
    };
    // `entry["object_key"]`: an entry without one is an unhandled KeyError, as in Python
    let Some(key) = entry.get("object_key").map(py_compat::to_str) else {
        return python_api::server_error("projects", "KeyError: 'object_key'");
    };
    let data = match crate::storage::read_object(&key).await {
        Ok(d) => d,
        Err(crate::storage::ReadError::NotFound) => return not_found(),
        Err(crate::storage::ReadError::Storage) => {
            return python_api::server_error("projects", "StorageError");
        }
    };
    let mime = entry
        .get("mime")
        .filter(|m| py_compat::truthy(m))
        .map_or_else(String::new, py_compat::to_str);
    let served = if SERVED.contains(&mime.as_str()) {
        mime.as_str()
    } else {
        "text/plain; charset=utf-8"
    };
    let name = entry
        .get("name")
        .filter(|n| py_compat::truthy(n))
        .map_or_else(|| "file".to_owned(), py_compat::to_str);
    let shown: String = name
        .chars()
        .map(|c| {
            if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ' ' | '-') {
                c
            } else {
                '_'
            }
        })
        .take(120)
        .collect();
    let how = if served == "application/pdf" {
        "attachment"
    } else {
        "inline"
    };
    let mut res = (StatusCode::OK, axum::body::Body::from(data)).into_response();
    let h = res.headers_mut();
    let mut set = |k: header::HeaderName, v: String| {
        if let Ok(v) = HeaderValue::from_str(&v) {
            h.insert(k, v);
        }
    };
    set(header::CONTENT_TYPE, served.to_owned());
    set(
        header::CONTENT_DISPOSITION,
        format!("{how}; filename=\"{shown}\""),
    );
    set(
        header::CONTENT_SECURITY_POLICY,
        "default-src 'none'; img-src 'self'; style-src 'unsafe-inline'; sandbox".to_owned(),
    );
    set(header::CACHE_CONTROL, "private, max-age=3600".to_owned());
    res.extensions_mut().insert(python_api::AnsweredHere);
    python_api::with_security_headers(res)
}

/// `chat_attachments.stored`: the index entry of an attachment this session holds, by a
/// 16-hex-digit id (`re.match` with `$`: a final newline passes too).
async fn attachment_entry(
    p: &auth::Principal,
    sid: uuid::Uuid,
    id: &str,
) -> Result<Option<Map<String, Value>>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    let row = sqlx::query(&format!("SELECT chat_sessions.attachments FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"))
        .bind(arg)
        .bind(sid)
        .fetch_optional(pool)
        .await
        .map_err(|e| e.to_string())?;
    let Some(row) = row else { return Ok(None) };
    let index: Option<Value> = row.try_get("attachments").map_err(|e| e.to_string())?;
    let well_formed = {
        let bare = id.strip_suffix('\n').unwrap_or(id);
        bare.len() == 16 && bare.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
    };
    Ok(match index {
        Some(Value::Object(m)) if well_formed => match m.get(id) {
            Some(Value::Object(e)) => Some(e.clone()),
            _ => None,
        },
        _ => None,
    })
}
