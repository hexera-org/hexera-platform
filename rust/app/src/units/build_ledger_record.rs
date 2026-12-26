//! Glue from the front door to `build-ledger-record-rs`: a part's builds
//! (`api/v1/workspace/builds.py` `list_builds`, `get_build`), read through the ledger's sync
//! (`build_ledger_db.sync`: every job of the part numbered into the ledger, run on every read and
//! written in the read's transaction), `to_build`, and the Build contract's dump
//! (`contracts/workspace.Build`). A list read also asks for the 3D view of a delivered study build
//! that never kept one (`build_mesh.prefetch_soon`), in the background.

use std::collections::{HashMap, HashSet};
use std::sync::{Mutex, OnceLock};

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use build_ledger_record_rs::port as rules;
use chrono::{DateTime, Utc};
use py_compat::{to_str, truthy};
use serde_json::{Map, Value, json};
use sqlx::Row;
use sqlx::postgres::PgRow;

use super::projects::{canonical_param, scope, to_python, unreachable_proxy};

/// A build's stored view and what is served from it.
#[path = "build_views.rs"]
mod build_views;
/// The workspace contract's shapes, shared with the other workspace glue.
#[path = "contract.rs"]
pub(super) mod contract;
#[path = "studies.rs"]
pub(super) mod studies;
use super::version_service::py_eq;
use crate::auth::{self, Credential};
use crate::python_api::{self, json_dumps as respond};

const NO_PART: &str = "This part was not found.";
const NO_BUILD: &str = "This part has no such build.";
/// `_FULL_ONLY`: the fields the list leaves out.
const FULL_ONLY: [&str; 3] = ["steps", "tries", "pictures"];
pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // the routes with an `int` path parameter (`n`, `build`) judge it with the part's id
    let (route, req, spec) = match plot_spec(route, req).await {
        Ok(read) => read,
        Err(answer) => return answer,
    };
    let numbered = route.contains("/builds/{n}") || route.ends_with("/{name}");
    let (params, req, number) = if numbered {
        match int_path(route, params, req).await {
            Ok(checked) => checked,
            Err(answer) => return answer,
        }
    } else {
        match crate::validation::ids_alone(&req, &params, &["sid"], &[]) {
            Ok(canonical) => (canonical, req, None),
            Err(Some(items)) => return crate::validation::refused_for_owner(req, items).await,
            Err(None) => return to_python(req).await,
        }
    };
    if route.contains("/studies") {
        return studies::handle(route, params, req).await;
    }
    let Some(sid) = canonical_param(&params, "sid") else {
        return to_python(req).await;
    };
    // a view past the light grid's size is thinned by the geometry service
    let thins = route.ends_with("/grid-surface") && !crate::geometry::configured();
    if thins || auth::left_to_python(req.headers()) {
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
    if let (Some(n), Some(last)) = (number, route.split("/builds/{n}/").nth(1))
        && last != "outputs"
    {
        match studies::owns_part(&principal, sid).await {
            Ok(true) => {}
            Ok(false) => return respond(StatusCode::NOT_FOUND, &json!({ "detail": NO_PART })),
            Err(e) => return python_api::server_error("build_views", e),
        }
        let said = |k: &str| params.get(k).map_or("", String::as_str);
        if matches!(last, "surface" | "grid-surface") {
            // `_sent`: `in_pieces(request, held.pieces(with_regions(out)))` (main #658)
            let got = if last == "surface" {
                build_views::surface(sid, n).await
            } else {
                build_views::grid(sid, n).await
            };
            return match got {
                Ok((body, held)) => match held.pieces(&crate::stored_json::from_port(body)) {
                    Ok(bytes) => python_api::in_pieces(
                        python_api::accepts_gzip(&headers),
                        bytes,
                        "application/json",
                        &[],
                    ),
                    Err(e) => python_api::server_error("build_views", e),
                },
                Err(refusal) => build_views::refused(refusal),
            };
        }
        return build_views::answer(match last {
            "spreads" => build_views::spreads(sid, n).await,
            "histogram" => build_views::histogram(&principal, sid, n, said("measure")).await,
            "details" => build_views::details(&principal, sid, n, said("vs")).await,
            "graph" => build_views::graph(&principal, sid, n).await,
            "quality" => build_views::quality(sid, n, said("metric")).await,
            "stage-views/{build_id}/{name}" => {
                return build_views::stage_view(sid, n, said("build_id"), said("name"))
                    .await
                    .unwrap_or_else(build_views::refused);
            }
            _ => {
                return build_views::picture(sid, n, said("name"))
                    .await
                    .unwrap_or_else(build_views::refused);
            }
        });
    }
    if route == "GET /api/v1/parts/{sid}/pictures/{name}.png" {
        match studies::owns_part(&principal, sid).await {
            Ok(true) => {}
            Ok(false) => return respond(StatusCode::NOT_FOUND, &json!({ "detail": NO_PART })),
            Err(e) => return python_api::server_error("build_views", e),
        }
        let name = params.get("name").map_or("", String::as_str);
        return build_views::part_picture(sid, name)
            .await
            .unwrap_or_else(build_views::refused);
    }
    let answer = match (route, number) {
        ("GET /api/v1/parts/{sid}/fields" | "POST /api/v1/parts/{sid}/series", _) => {
            plotted(&principal, sid, spec).await
        }
        ("GET /api/v1/parts/{sid}/builds/{n}/outputs", Some(n)) => {
            outputs(&principal, sid, n).await
        }
        _ => read(&principal, sid, number).await,
    };
    match answer {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("build_ledger_record", e),
    }
}

/// The body of `POST .../series` as `PlotSpec` keeps it. Read here only when every field has its own JSON type and the
/// contract knows it: anything pydantic would convert or refuse is Python's, decided before anything is counted.
async fn plot_spec(route: &str, req: Request) -> Result<(&str, Request, Option<Value>), Response> {
    if route != "POST /api/v1/parts/{sid}/series" {
        return Ok((route, req, None));
    }
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        let detail = json!({ "detail": "body too large" });
        return Err(respond(StatusCode::PAYLOAD_TOO_LARGE, &detail));
    };
    let spec = plain_spec(&parts.headers, &bytes);
    let req = Request::from_parts(parts, axum::body::Body::from(bytes));
    match spec {
        Some(spec) => Ok((route, req, Some(spec))),
        None => Err(to_python(req).await),
    }
}

/// `PlotSpec.model_validate(body).model_dump()` of a body whose fields all have their own JSON type.
fn plain_spec(headers: &axum::http::HeaderMap, body: &[u8]) -> Option<Value> {
    let kind = headers.get("content-type")?.to_str().ok()?;
    if !kind
        .split(';')
        .next()?
        .trim()
        .eq_ignore_ascii_case("application/json")
    {
        return None;
    }
    let given: Value = serde_json::from_slice(body).ok()?;
    let given = given.as_object()?;
    let mut out = json!({ "kind": null, "x": null, "y": null, "colour_by": null, "lines_by": null, "builds": [],
                          "checks": true, "measure": null });
    for (k, v) in given {
        let fits = match k.as_str() {
            "kind" => matches!(v.as_str(), Some("scatter" | "line" | "histogram" | "bar")),
            "x" | "y" | "colour_by" | "lines_by" | "measure" => v.is_string() || v.is_null(),
            "builds" => v.as_array()?.iter().all(Value::is_i64),
            "checks" => v.is_boolean(),
            _ => false,
        };
        if !fits {
            return None;
        }
        out[k] = v.clone();
    }
    given.contains_key("kind").then_some(out)
}

/// `part_fields` (no `spec`) and `part_series`: what plots can use on this part, and one plot's points.
async fn plotted(
    p: &auth::Principal,
    sid: uuid::Uuid,
    spec: Option<Value>,
) -> Result<(StatusCode, Value), String> {
    if !studies::owns_part(p, sid).await? {
        return Ok((StatusCode::NOT_FOUND, json!({ "detail": NO_PART })));
    }
    let builds = Value::Array(placed(sid, builds(sid).await?).await?);
    let body = match spec {
        Some(spec) => build_ledger_data_rs::port::series_of(spec, builds)?,
        None => json!({ "fields": build_ledger_data_rs::port::fields_of(builds)? }),
    };
    Ok((StatusCode::OK, body))
}

/// `build_outputs`: this build's downloads, each with a fresh signed link.
async fn outputs(
    p: &auth::Principal,
    sid: uuid::Uuid,
    n: i64,
) -> Result<(StatusCode, Value), String> {
    let (status, build) = read(p, sid, Some(n)).await?;
    if status != StatusCode::OK {
        return Ok((status, build));
    }
    let out = if let Some(job) = build["job_id"].as_str().filter(|j| !j.is_empty()) {
        let job = uuid::Uuid::parse_str(job).map_err(|e| e.to_string())?;
        crate::units::projects::job_status::outputs(p, job).await?
    } else if let Some(study) = build["study_id"].as_str().filter(|s| !s.is_empty()) {
        study_outputs(study, n).await?
    } else {
        json!([])
    };
    Ok((StatusCode::OK, json!({ "outputs": out })))
}

/// `study_workers.study_outputs`, offered: a study build's downloads, as its worker kept them, each signed.
async fn study_outputs(study: &str, n: i64) -> Result<Value, String> {
    let (engine, rows) = study_files(study, n).await?;
    crate::units::projects::job_status::offered(&engine, rows.into_iter())
}

/// `study_workers.study_outputs`: (the engine, the stored files) a study build's worker kept; nothing kept, none.
async fn study_files(
    study: &str,
    n: i64,
) -> Result<(String, Vec<crate::units::projects::job_status::Stored>), String> {
    use crate::units::projects::job_status::Stored;
    let key = format!("studies/{study}/b{n}/outputs.json");
    let stored = crate::storage::read_object(&key).await.ok();
    let Some(rec) = stored.and_then(|raw| crate::stored_json::loads(&raw)) else {
        return Ok((String::new(), Vec::new())); // no record: nothing was kept
    };
    let said = |v: Option<&Value>| v.filter(|v| truthy(v)).map_or_else(String::new, to_str);
    let rec = mapping(Some(&rec)).ok_or("AttributeError: the record is not a dict")?;
    let mut rows = Vec::new();
    let kept = rec.get("outputs").filter(|o| truthy(o));
    for r in kept.map_or(Ok(Vec::new()), py_compat::iterate)? {
        let Some(r) = mapping(Some(&r)).filter(|r| r.get("storage_key").is_some_and(truthy)) else {
            continue;
        };
        rows.push(Stored {
            kind: said(r.get("artifact_type")),
            key: said(r.get("logical_key")),
            storage_key: said(r.get("storage_key")),
            size: r.get("size_bytes").and_then(Value::as_i64),
        });
    }
    Ok((said(rec.get("engine")), rows))
}

/// `GET .../builds/{n}` and the study build picture: `sid` (read by `part_session`) and the `int`
/// as FastAPI validates them. The part's dependency runs before the endpoint's own parameters, so a
/// refused `n` alone answers after the credential and the part's lookup (its 404 wins). `Ok` the
/// params in canonical spelling (`build` too) and `n`.
async fn int_path(
    route: &str,
    mut params: HashMap<String, String>,
    req: Request,
) -> Result<(HashMap<String, String>, Request, Option<i64>), Response> {
    use crate::validation::{self, Checked};
    let Some(spec) = validation::spec(route) else {
        return Err(to_python(req).await);
    };
    let (req, checked) = validation::check_request(req, spec, &params).await?;
    if auth::left_to_python(req.headers()) {
        return Err(to_python(req).await);
    }
    match checked {
        Checked::Valid(v) if v.ints_fit() => {
            let sid = v.uuid("sid").map(|u| u.hyphenated().to_string());
            params.insert("sid".into(), sid.unwrap_or_default());
            let number = v.int("n");
            if let Some(measure) = v.str("measure") {
                params.insert("measure".into(), measure.to_owned());
            }
            if let Some(metric) = v.str("metric") {
                params.insert("metric".into(), metric.to_owned());
            }
            if let Some(vs) = v.str("vs") {
                // (`str.isdigit` takes digits `int` then refuses, "²": Python's own 500 for those)
                if !vs.is_ascii() {
                    return Err(to_python(req).await);
                }
                params.insert("vs".into(), vs.to_owned());
            }
            if let Some(build) = v.int("build") {
                params.insert("build".into(), build.to_string());
            }
            Ok((params, req, number))
        }
        Checked::Refused(r)
            if r.early || r.items.iter().any(|i| i["loc"] == json!(["path", "sid"])) =>
        {
            Err(validation::refused_behind_owner(req, r).await)
        }
        Checked::Refused(r) => {
            let Ok(canonical) = validation::path_uuids(&params, &["sid"]) else {
                return Err(to_python(req).await);
            };
            let Some(sid) = canonical_param(&canonical, "sid") else {
                return Err(to_python(req).await);
            };
            let counted = crate::rate_limit::plan(&req);
            let headers = req.headers().clone();
            drop(req);
            if let Some(limited) = crate::rate_limit::enforce(counted).await {
                return Err(limited);
            }
            let principal = match auth::resolve(&headers).await {
                Credential::Resolved(p) => p,
                Credential::Refused(res) => return Err(res),
                Credential::Proxy => unreachable_proxy(),
            };
            Err(match studies::owns_part(&principal, sid).await {
                Ok(true) => validation::refused(r.items),
                Ok(false) => respond(StatusCode::NOT_FOUND, &json!({ "detail": NO_PART })),
                Err(e) => python_api::server_error("build_ledger_record", e),
            })
        }
        _ => Err(to_python(req).await),
    }
}

async fn read(
    p: &auth::Principal,
    sid: uuid::Uuid,
    number: Option<i64>,
) -> Result<(StatusCode, Value), String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    let owned = sqlx::query(&format!(
        "SELECT 1 FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    if owned.is_none() {
        return Ok((StatusCode::NOT_FOUND, json!({ "detail": NO_PART })));
    }
    let builds = placed(sid, builds(sid).await?).await?;
    match number {
        None => {
            prefetch_soon(&builds);
            let listed: Vec<Value> = builds
                .iter()
                .map(|b| {
                    let mut m = b.as_object().cloned().unwrap_or_default();
                    for k in FULL_ONLY {
                        m.shift_remove(k);
                    }
                    Value::Object(m)
                })
                .collect();
            Ok((StatusCode::OK, json!({ "builds": listed })))
        }
        Some(n) => Ok(match builds.into_iter().find(|b| b["number"] == json!(n)) {
            Some(b) => (StatusCode::OK, b),
            None => (StatusCode::NOT_FOUND, json!({ "detail": NO_BUILD })),
        }),
    }
}

// ------------------------------------------------------------------------------------------- the sync

/// One `part_builds` row as the sync holds it, with what it changed.
#[derive(Clone)]
pub(crate) struct Ledger {
    pub(crate) id: uuid::Uuid,
    pub(crate) number: i64,
    pub(crate) job_id: Option<uuid::Uuid>,
    pub(crate) parent_build_id: Option<uuid::Uuid>,
    pub(crate) study_id: Option<String>,
    pub(crate) round: Option<i64>,
    pub(crate) version: Option<String>,
    pub(crate) status: String,
    pub(crate) engine: String,
    pub(crate) started_by: String,
    pub(crate) worker_mode: Option<String>,
    pub(crate) started_at: Option<DateTime<Utc>>,
    pub(crate) ended_at: Option<DateTime<Utc>>,
    pub(crate) facts: Value,
    pub(crate) checks: Value,
    pub(crate) steps: Value,
    pub(crate) tries: Value,
    pub(crate) pictures: Value,
    pub(crate) summary: String,
    pub(crate) final_: bool,
    pub(crate) new: bool,
    pub(crate) dirty: HashSet<&'static str>,
}

fn ledger(r: &PgRow) -> Result<Ledger, String> {
    let col = |e: sqlx::Error| e.to_string();
    Ok(Ledger {
        id: r.try_get("id").map_err(col)?,
        number: i64::from(r.try_get::<i32, _>("number").map_err(col)?),
        job_id: r.try_get("job_id").map_err(col)?,
        parent_build_id: r.try_get("parent_build_id").map_err(col)?,
        study_id: r.try_get("study_id").map_err(col)?,
        round: r
            .try_get::<Option<i32>, _>("round")
            .map_err(col)?
            .map(i64::from),
        version: r.try_get("version").map_err(col)?,
        status: r.try_get("status").map_err(col)?,
        engine: r.try_get("engine").map_err(col)?,
        started_by: r.try_get("started_by").map_err(col)?,
        worker_mode: r.try_get("worker_mode").map_err(col)?,
        started_at: r.try_get("started_at").map_err(col)?,
        ended_at: r.try_get("ended_at").map_err(col)?,
        facts: r.try_get("facts").map_err(col)?,
        checks: r.try_get("checks").map_err(col)?,
        steps: r.try_get("steps").map_err(col)?,
        tries: r.try_get("tries").map_err(col)?,
        pictures: r.try_get("pictures").map_err(col)?,
        summary: r.try_get("summary").map_err(col)?,
        final_: r.try_get("final").map_err(col)?,
        new: false,
        dirty: HashSet::new(),
    })
}

/// `maintenance/cleanup.RERUN_MARK`: the job runs again after its machine was lost.
const RERUN_MARK: &str = "rerun_worker_lost";

/// `build_slots.aplace`: each family's or study's mesh with its slot and try, from the part's studies and its families'
/// plans. A record that cannot be read leaves its rows unplaced (the list is the answer).
pub(crate) async fn placed(sid: uuid::Uuid, builds: Vec<Value>) -> Result<Vec<Value>, String> {
    let (mut studies, mut plans) = (json!([]), Map::new());
    if builds.iter().any(|b| truthy(&b["study_id"]))
        && let Err(e) = places(sid, &mut studies, &mut plans).await
    {
        eprintln!("builds list: the slots were not read: {e}");
    }
    let rows = build_slots_rs::port::place(Value::Array(builds), studies, Value::Object(plans))?;
    match rows {
        Value::Array(rows) => Ok(rows),
        _ => Err("place gave no list".into()),
    }
}

/// The part's studies as the API sends them, and each family's plan by its study id, as far as they can be read.
async fn places(
    sid: uuid::Uuid,
    studies: &mut Value,
    plans: &mut Map<String, Value>,
) -> Result<(), String> {
    let col = |e: sqlx::Error| e.to_string();
    *studies = studies::list(sid).await?["studies"].take();
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    for study in studies.as_array().into_iter().flatten() {
        let Some(id) = study["id"].as_str().filter(|_| study["kind"] == "family") else {
            continue;
        };
        // `store().find_proposals(study_id=…, kind="family")`, the newest that was started
        let found = sqlx::query(
            "SELECT status, payload FROM version_proposals WHERE study_id = $1 AND kind = 'family' ORDER BY created_at, id",
        )
        .bind(id)
        .fetch_all(pool)
        .await
        .map_err(col)?;
        let mut payload = None;
        for row in &found {
            let status: String = row.try_get("status").map_err(col)?;
            if status == "started" || status == "done" {
                payload = Some(row.try_get::<Option<Value>, _>("payload").map_err(col)?);
            }
        }
        if let Some(payload) = payload {
            let plan = match payload.filter(truthy) {
                None => json!([]),
                Some(Value::Object(mut pay)) => pay
                    .get_mut("plan")
                    .map(Value::take)
                    .filter(truthy)
                    .unwrap_or_else(|| json!([])),
                Some(_) => return Err("AttributeError: a proposal's payload is no dict".into()),
            };
            plans.insert(id.into(), Value::Array(py_compat::iterate(&plan)?));
        }
    }
    Ok(())
}

/// What a job alone says of its ledger row (`build_ledger_db.job_fields`).
pub(crate) struct JobFields {
    pub(crate) status: String,
    pub(crate) engine: String,
    pub(crate) started_at: Option<DateTime<Utc>>,
    pub(crate) ended_at: Option<DateTime<Utc>>,
    pub(crate) facts: Map<String, Value>,
    /// None: the row keeps the line it has.
    pub(crate) summary: Option<String>,
    pub(crate) study_id: Option<String>,
    pub(crate) round: Option<i64>,
    pub(crate) worker_mode: Option<String>,
    pub(crate) opus: bool,
    pub(crate) build: Option<i64>,
}

fn mapping(v: Option<&Value>) -> Option<&Map<String, Value>> {
    match v {
        Some(Value::Object(m)) if py_compat::marker(v.unwrap_or(&Value::Null)).is_none() => Some(m),
        _ => None,
    }
}

/// A dict the bridge wrapped because its keys read like a marker, unwrapped.
fn unwrap_object(v: Value) -> Value {
    match v {
        Value::Object(mut m) if m.len() == 1 && m.contains_key("$object") => {
            m.remove("$object").unwrap_or_default()
        }
        other => other,
    }
}

pub(crate) fn job_fields(r: &PgRow) -> Result<JobFields, String> {
    let col = |e: sqlx::Error| e.to_string();
    let payload: Option<Value> = r.try_get("dispatch_payload").map_err(col)?;
    let final_result: Option<Value> = r.try_get("final_result").map_err(col)?;
    let fr = final_result.filter(|v| mapping(Some(v)).is_some());
    let status = rules::status_of(
        json!(r.try_get::<String, _>("status").map_err(col)?),
        fr.clone(),
    )?;
    let frm = mapping(fr.as_ref()).cloned().unwrap_or_default();
    let ladder = mapping(frm.get("engine_ladder"))
        .cloned()
        .unwrap_or_default();
    let pm = mapping(payload.as_ref()).cloned().unwrap_or_default();
    // str(ladder.get("delivered_engine") or fr.get("engine") or payload.get("mesh_engine") or "")[:32]
    let engine = [
        ladder.get("delivered_engine"),
        frm.get("engine"),
        pm.get("mesh_engine"),
    ]
    .into_iter()
    .flatten()
    .find(|v| truthy(v))
    .map_or_else(String::new, to_str)
    .chars()
    .take(32)
    .collect();
    // one clock, from Proceed: a build's time counts from the press that made its job, never from when a worker took it
    let started: Option<DateTime<Utc>> = r
        .try_get::<Option<DateTime<Utc>>, _>("created_at")
        .map_err(col)?
        .or(r.try_get("started_at").map_err(col)?);
    let ended: Option<DateTime<Utc>> = r.try_get("ended_at").map_err(col)?;
    let seconds = match (started, ended) {
        (Some(s), Some(e)) => {
            let d = e - s;
            // timedelta.total_seconds(): microseconds over 10**6
            let micros = d
                .num_microseconds()
                .ok_or("a run longer than timedelta holds")?;
            #[expect(
                clippy::cast_precision_loss,
                reason = "total_seconds is a float in Python too"
            )]
            Some(micros as f64 / 1e6)
        }
        _ => None,
    };
    let facts = if status == "building" {
        Map::new()
    } else {
        match unwrap_object(rules::facts_of(
            None,
            fr.clone(),
            None,
            seconds.map(|s| json!(s)),
        )?) {
            Value::Object(m) => m,
            _ => Map::new(),
        }
    };
    let st = unwrap_object(rules::study_of(payload.clone())?);
    let st = st.as_object().cloned().unwrap_or_default();
    // the reaper's "machine taken back" line stays on the row while the job runs again
    let restarted = r
        .try_get::<Option<String>, _>("pipeline_dispatch_state")
        .map_err(col)?
        .is_some_and(|s| s == RERUN_MARK);
    let summary = if status == "building" && restarted {
        None
    } else {
        Some(rules::summary_of(
            status.clone(),
            Value::Object(facts.clone()),
            fr,
        )?)
    };
    Ok(JobFields {
        status,
        engine,
        started_at: started,
        ended_at: ended,
        facts,
        summary,
        study_id: st.get("id").and_then(Value::as_str).map(str::to_owned),
        round: st.get("round").and_then(Value::as_i64),
        worker_mode: st
            .get("worker_mode")
            .and_then(Value::as_str)
            .map(str::to_owned),
        opus: !st.is_empty(),
        build: st.get("build").and_then(Value::as_i64),
    })
}

/// `BuildRepository._lock_key`: `zlib.crc32(b"part_builds:" + str(session_id)) & 0x7FFFFFFF`.
pub(super) fn lock_key(sid: uuid::Uuid) -> i64 {
    let mut crc: u32 = 0xFFFF_FFFF;
    for b in format!("part_builds:{}", sid.hyphenated()).bytes() {
        crc ^= u32::from(b);
        for _ in 0..8 {
            crc = if crc & 1 == 1 {
                (crc >> 1) ^ 0xEDB8_8320
            } else {
                crc >> 1
            };
        }
    }
    i64::from(!crc & 0x7FFF_FFFF)
}

/// `build_ledger_db.sync`, then `to_build` and the contract's dump for every row (`alist_builds`).
pub(crate) async fn builds(sid: uuid::Uuid) -> Result<Vec<Value>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let mut tx = pool.begin().await.map_err(col)?;
    let rows = sync_in(&mut tx, sid).await?;
    tx.commit().await.map_err(col)?;
    let rows = rows.unwrap_or_default();
    let numbers: HashMap<uuid::Uuid, i64> = rows.iter().map(|r| (r.id, r.number)).collect();
    rows.iter()
        .map(|r| dumped(to_build(r, &numbers)?))
        .collect()
}

/// `build_ledger_db.sync` in the caller's transaction, its flush included: the part's rows in number order as flushed
/// (nothing new or changed left in them), None when there is no such part.
pub(crate) async fn sync_in(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    sid: uuid::Uuid,
) -> Result<Option<Vec<Ledger>>, String> {
    let col = |e: sqlx::Error| e.to_string();
    let part = sqlx::query(
        "SELECT owner_id, organization_id FROM chat_sessions WHERE chat_sessions.id = $1",
    )
    .bind(sid)
    .fetch_optional(&mut **tx)
    .await
    .map_err(col)?;
    let Some(part) = part else {
        return Ok(None);
    };
    let owner: String = part.try_get("owner_id").map_err(col)?;
    let organization: Option<uuid::Uuid> = part.try_get("organization_id").map_err(col)?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)")
        .bind(lock_key(sid))
        .execute(&mut **tx)
        .await
        .map_err(col)?;
    let mut rows: Vec<Ledger> = sqlx::query(
        "SELECT * FROM part_builds WHERE part_builds.session_id = $1 ORDER BY part_builds.number",
    )
    .bind(sid)
    .fetch_all(&mut **tx)
    .await
    .map_err(col)?
    .iter()
    .map(ledger)
    .collect::<Result<_, _>>()?;
    let jobs = sqlx::query(
        "SELECT simulation_jobs.id, simulation_jobs.status::text AS status, simulation_jobs.dispatch_payload, \
         simulation_jobs.final_result, simulation_jobs.started_at, simulation_jobs.created_at, simulation_jobs.ended_at, simulation_jobs.pipeline_dispatch_state \
         FROM simulation_jobs WHERE (simulation_jobs.dispatch_payload ->> 'session_id') = $1 AND simulation_jobs.owner_id = $2 \
         ORDER BY simulation_jobs.created_at, simulation_jobs.id",
    )
    .bind(sid.hyphenated().to_string())
    .bind(&owner)
    .fetch_all(&mut **tx)
    .await
    .map_err(col)?;
    // indexes into `rows`
    let mut by_job: HashMap<uuid::Uuid, usize> = rows
        .iter()
        .enumerate()
        .filter_map(|(i, r)| r.job_id.map(|j| (j, i)))
        .collect();
    let mut by_number: HashMap<i64, usize> = rows
        .iter()
        .enumerate()
        .map(|(i, r)| (r.number, i))
        .collect();
    let mut top = rows.iter().map(|r| r.number).max().unwrap_or(0).max(0);
    for job in &jobs {
        let job_id: uuid::Uuid = job.try_get("id").map_err(col)?;
        let f = job_fields(job)?;
        let mut at = by_job.get(&job_id).copied();
        if at.is_none()
            && let Some(i) = f.build.and_then(|b| by_number.get(&b).copied())
            && rows[i].job_id.is_none()
        {
            // a study point: the number reserved for this job
            rows[i].job_id = Some(job_id);
            rows[i].dirty.insert("job_id");
            at = Some(i);
        }
        let i = match at {
            Some(i) => i,
            None => {
                top += 1;
                rows.push(Ledger {
                    id: uuid::Uuid::new_v4(),
                    number: top,
                    job_id: Some(job_id),
                    parent_build_id: None,
                    study_id: None,
                    round: None,
                    version: None,
                    status: "building".into(),
                    engine: String::new(),
                    started_by: "user".into(),
                    worker_mode: None,
                    started_at: None,
                    ended_at: None,
                    facts: json!({}),
                    checks: json!([]),
                    steps: json!([]),
                    tries: json!([]),
                    pictures: json!([]),
                    summary: String::new(),
                    final_: false,
                    new: true,
                    dirty: HashSet::new(),
                });
                by_number.insert(top, rows.len() - 1);
                rows.len() - 1
            }
        };
        by_job.insert(job_id, i);
        let payload: Option<Value> = job.try_get("dispatch_payload").map_err(col)?;
        let parent = rules::parent_job_of(payload, Some(json!(job_id.hyphenated().to_string())))?;
        let prow = parent
            .and_then(|p| {
                uuid::Uuid::parse_str(&p)
                    .ok()
                    .filter(|u| u.hyphenated().to_string() == p)
            })
            .and_then(|p| by_job.get(&p).copied());
        if let Some(pi) = prow
            && rows[pi].id != rows[i].id
            && rows[i].parent_build_id.is_none()
        {
            rows[i].parent_build_id = Some(rows[pi].id);
            rows[i].dirty.insert("parent_build_id");
        }
        let row = &mut rows[i];
        if !row.final_ {
            if row.status != f.status {
                row.status.clone_from(&f.status);
                row.dirty.insert("status");
            }
            if row.engine != f.engine {
                row.engine.clone_from(&f.engine);
                row.dirty.insert("engine");
            }
            if f.started_at.is_some() && row.started_at != f.started_at {
                row.started_at = f.started_at;
                row.dirty.insert("started_at");
            }
            if f.ended_at.is_some() && row.ended_at != f.ended_at {
                row.ended_at = f.ended_at;
                row.dirty.insert("ended_at");
            }
            if let Some(said) = f.summary.filter(|s| row.summary != *s) {
                row.summary = said;
                row.dirty.insert("summary");
            }
            if f.study_id.is_some() && row.study_id.is_none() {
                row.study_id.clone_from(&f.study_id);
                row.dirty.insert("study_id");
            }
            if f.round.is_some() && row.round.is_none() {
                row.round = f.round;
                row.dirty.insert("round");
            }
            if f.worker_mode.is_some() && row.worker_mode.is_none() {
                row.worker_mode.clone_from(&f.worker_mode);
                row.dirty.insert("worker_mode");
            }
            if f.opus && row.started_by != "opus" {
                row.started_by = "opus".into();
                row.dirty.insert("started_by");
            }
            // merged = {**(row.facts or {}), **f["facts"]}; written when it differs (Python's ==)
            let mut merged = match &row.facts {
                Value::Object(m) => m.clone(),
                _ => Map::new(),
            };
            for (k, v) in &f.facts {
                merged.insert(k.clone(), v.clone());
            }
            let old = if truthy(&row.facts) {
                row.facts.clone()
            } else {
                json!({})
            };
            if !py_eq(&Value::Object(merged.clone()), &old) {
                row.facts = Value::Object(merged);
                row.dirty.insert("facts");
            }
        } else if f.status == "stopped" && row.status != "stopped" {
            row.status = "stopped".into();
            row.dirty.insert("status");
        }
    }
    flush(tx, sid, &owner, organization, &rows).await?;
    rows.sort_by_key(|r| r.number);
    for r in &mut rows {
        r.new = false;
        r.dirty.clear();
    }
    Ok(Some(rows))
}

/// The unit of work's flush as SQLAlchemy 2.0's `persistence.save_obj` emits it for one table: first each changed
/// row's changed columns (with `updated_at`, the column's `onupdate`), the rows in primary-key order
/// (`_sort_states`: persistent states by identity), then the new rows inserted in the order they were made. (The
/// order shows: a read with no ORDER BY - the account export - lists the rows as the heap holds them.)
async fn flush(
    tx: &mut sqlx::Transaction<'_, sqlx::Postgres>,
    sid: uuid::Uuid,
    owner: &str,
    organization: Option<uuid::Uuid>,
    rows: &[Ledger],
) -> Result<(), String> {
    let col = |e: sqlx::Error| e.to_string();
    let mut changed: Vec<&Ledger> = rows
        .iter()
        .filter(|r| !r.new && !r.dirty.is_empty())
        .collect();
    changed.sort_by_key(|r| r.id);
    for r in changed {
        let mut sets = Vec::new();
        let mut n = 1;
        let order = [
            "job_id",
            "parent_build_id",
            "study_id",
            "round",
            "status",
            "engine",
            "started_by",
            "worker_mode",
            "started_at",
            "ended_at",
            "facts",
            "summary",
        ];
        for c in order.iter().filter(|c| r.dirty.contains(**c)) {
            n += 1;
            sets.push(format!("{c} = ${n}"));
        }
        let sql = format!(
            "UPDATE part_builds SET {}, updated_at = now() WHERE part_builds.id = $1",
            sets.join(", ")
        );
        let mut q = sqlx::query(&sql).bind(r.id);
        for c in order.iter().filter(|c| r.dirty.contains(**c)) {
            q = match *c {
                "job_id" => q.bind(r.job_id),
                "parent_build_id" => q.bind(r.parent_build_id),
                "study_id" => q.bind(r.study_id.clone()),
                "round" => q.bind(
                    r.round
                        .map(i32::try_from)
                        .transpose()
                        .map_err(|e| e.to_string())?,
                ),
                "status" => q.bind(r.status.clone()),
                "engine" => q.bind(r.engine.clone()),
                "started_by" => q.bind(r.started_by.clone()),
                "worker_mode" => q.bind(r.worker_mode.clone()),
                "started_at" => q.bind(r.started_at),
                "ended_at" => q.bind(r.ended_at),
                "facts" => q.bind(r.facts.clone()),
                _ => q.bind(r.summary.clone()),
            };
        }
        q.execute(&mut **tx).await.map_err(col)?;
    }
    for r in rows.iter().filter(|r| r.new) {
        sqlx::query(
            "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, parent_build_id, study_id, \
             round, version, status, engine, started_by, worker_mode, started_at, ended_at, facts, checks, steps, tries, \
             pictures, summary, final) VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13, $14, $15, $16, \
             $17, $18, $19, $20, $21, $22, $23)",
        )
        .bind(r.id)
        .bind(sid)
        .bind(owner)
        .bind(organization)
        .bind(i32::try_from(r.number).map_err(|e| e.to_string())?)
        .bind(r.job_id)
        .bind(r.parent_build_id)
        .bind(&r.study_id)
        .bind(r.round.map(i32::try_from).transpose().map_err(|e| e.to_string())?)
        .bind(&r.version)
        .bind(&r.status)
        .bind(&r.engine)
        .bind(&r.started_by)
        .bind(&r.worker_mode)
        .bind(r.started_at)
        .bind(r.ended_at)
        .bind(&r.facts)
        .bind(&r.checks)
        .bind(&r.steps)
        .bind(&r.tries)
        .bind(&r.pictures)
        .bind(&r.summary)
        .bind(r.final_)
        .execute(&mut **tx)
        .await
        .map_err(col)?;
    }
    Ok(())
}

// ------------------------------------------------------------------------------------------- row -> Build

/// `build_ledger_db._iso`.
fn iso(t: Option<DateTime<Utc>>) -> Value {
    t.map_or(Value::Null, |t| {
        Value::String(t.format("%Y-%m-%dT%H:%M:%SZ").to_string())
    })
}

fn mappings(v: &Value) -> Vec<Value> {
    match v {
        Value::Array(items) => items
            .iter()
            .filter(|x| mapping(Some(x)).is_some())
            .cloned()
            .collect(),
        _ => Vec::new(),
    }
}

/// `build_ledger_db.to_build`.
fn to_build(r: &Ledger, numbers: &HashMap<uuid::Uuid, i64>) -> Result<Map<String, Value>, String> {
    let checks = mappings(&r.checks);
    let facts = match unwrap_object(rules::clean_facts(Some(r.facts.clone()))?) {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    let seconds = match facts.get("seconds") {
        Some(s) if !s.is_null() => s.clone(),
        _ => match (r.started_at, r.ended_at) {
            (Some(s), Some(e)) => {
                let micros = (e - s)
                    .num_microseconds()
                    .ok_or("a build longer than timedelta holds")?;
                // round(total_seconds()): half to even, an int
                #[expect(
                    clippy::cast_precision_loss,
                    reason = "total_seconds is a float in Python too"
                )]
                let secs = micros as f64 / 1e6;
                #[expect(
                    clippy::cast_possible_truncation,
                    reason = "round() of a float that came from an i64"
                )]
                let rounded = secs.round_ties_even() as i64;
                json!(rounded)
            }
            _ => Value::Null,
        },
    };
    let status = if r.status.is_empty() {
        "building".to_owned()
    } else {
        r.status.clone()
    };
    let words = rules::STATUS_WORDS
        .iter()
        .find(|(k, _)| *k == status)
        .map_or(status.as_str(), |(_, w)| *w)
        .to_owned();
    let fails = checks
        .iter()
        .filter(|c| c.get("result") == Some(&json!("failed")))
        .count();
    let mut m = Map::new();
    m.insert("number".into(), json!(r.number));
    m.insert(
        "id".into(),
        json!(format!("b_{}", &r.id.simple().to_string()[..12])),
    );
    m.insert(
        "job_id".into(),
        json!(
            r.job_id
                .map_or_else(String::new, |j| j.hyphenated().to_string())
        ),
    );
    m.insert(
        "parent".into(),
        r.parent_build_id
            .and_then(|p| numbers.get(&p))
            .map_or(Value::Null, |n| json!(n)),
    );
    m.insert("study_id".into(), json!(r.study_id));
    m.insert("round".into(), json!(r.round));
    m.insert(
        "version".into(),
        json!(r.version.clone().filter(|v| !v.is_empty())),
    );
    m.insert("status".into(), json!(status));
    m.insert("status_words".into(), json!(words));
    m.insert("engine".into(), json!(r.engine));
    // the engine in the words the user reads (never the key): the console maps no key itself
    let engine_words = build_ledger_record_rs::port::engine_words(json!(r.engine))?;
    m.insert("engine_words".into(), json!(engine_words));
    m.insert(
        "started_by".into(),
        json!(if r.started_by == "opus" {
            "opus"
        } else {
            "user"
        }),
    );
    m.insert("worker_mode".into(), json!(r.worker_mode));
    m.insert("started_at".into(), iso(r.started_at));
    m.insert("ended_at".into(), iso(r.ended_at));
    m.insert("seconds".into(), seconds);
    m.insert("facts".into(), Value::Object(facts));
    m.insert("checks".into(), Value::Array(checks));
    m.insert("fails".into(), json!(fails));
    m.insert("summary".into(), json!(r.summary));
    // set by `placed`, for a family's or study's mesh
    for k in ["slot", "try", "slot_name", "study_kind", "why"] {
        m.insert(k.into(), Value::Null);
    }
    m.insert("steps".into(), Value::Array(mappings(&r.steps)));
    m.insert("tries".into(), Value::Array(mappings(&r.tries)));
    m.insert("pictures".into(), Value::Array(mappings(&r.pictures)));
    Ok(m)
}

// ------------------------------------------------------------------------------------------- the contract

use contract::{BUILD_STATUS, CHECK, PICTURE, STEP, TRY, Ty, WORKER_MODES, shaped, valid};

/// `Build.model_validate(b).model_dump(mode="json", by_alias=True)`.
fn dumped(b: Map<String, Value>) -> Result<Value, String> {
    let mut out = b;
    let check = |k: &str, ty: Ty, out: &mut Map<String, Value>| -> Result<(), String> {
        let v = valid(ty, out.get(k).unwrap_or(&Value::Null), k)?;
        out.insert(k.into(), v);
        Ok(())
    };
    check("worker_mode", Ty::OptLit(WORKER_MODES), &mut out)?;
    check("status", Ty::Lit(BUILD_STATUS), &mut out)?;
    check("seconds", Ty::OptNumber, &mut out)?;
    if let Some(facts) = out.get("facts").cloned() {
        out.insert("facts".into(), valid(Ty::Facts, &facts, "facts")?);
    }
    for (k, shape) in [
        ("checks", CHECK),
        ("steps", STEP),
        ("tries", TRY),
        ("pictures", PICTURE),
    ] {
        let items = out
            .get(k)
            .and_then(Value::as_array)
            .cloned()
            .unwrap_or_default();
        let done = items
            .iter()
            .map(|i| shaped(i, shape, k))
            .collect::<Result<Vec<_>, _>>()?;
        out.insert(k.into(), Value::Array(done));
    }
    Ok(Value::Object(out))
}

// ------------------------------------------------------------------------------------------- the backfill

/// `build_mesh._KNOWN`: the study builds seen with their view kept, in this process.
fn known() -> &'static Mutex<HashSet<String>> {
    static KNOWN: OnceLock<Mutex<HashSet<String>>> = OnceLock::new();
    KNOWN.get_or_init(|| Mutex::new(HashSet::new()))
}

/// `build_mesh.REMAKE_AGAIN_S`.
const REMAKE_AGAIN_S: f64 = 15.0 * 60.0;

/// `build_mesh.prefetch_soon`: every delivered study build in the list (no job of its own) whose
/// view was not yet seen is checked in the background, and asked to be made when it is missing.
fn prefetch_soon(builds: &[Value]) {
    let todo: Vec<(String, i64)> = builds
        .iter()
        .filter_map(|b| {
            let job = b.get("job_id").map_or_else(String::new, to_str);
            let study = b
                .get("study_id")
                .filter(|s| !s.is_null())
                .map_or_else(String::new, to_str);
            let status = b.get("status").and_then(Value::as_str).unwrap_or("");
            let n = b.get("number").and_then(Value::as_i64)?;
            (job.is_empty()
                && !study.is_empty()
                && matches!(status, "passed" | "notes" | "concerns" | "not_reviewed"))
            .then_some((study, n))
        })
        .filter(|(s, n)| {
            !known()
                .lock()
                .is_ok_and(|k| k.contains(&format!("study:{s}:b{n}")))
        })
        .collect();
    if todo.is_empty() {
        return;
    }
    tokio::spawn(async move {
        for (study, n) in todo {
            if let Err(e) = view_or_remake(&study, n).await {
                eprintln!("build mesh: the view of study:{study}:b{n} was not checked ({e})");
            }
        }
    });
}

/// `has_view`, then `ask_remake` (at most once per `REMAKE_AGAIN_S`, marked beside the build).
async fn view_or_remake(study: &str, n: i64) -> Result<(), String> {
    let prefix = format!("studies/{study}/b{n}");
    if crate::storage::exists(&format!("{prefix}/viewer_data.json")).await? {
        if let Ok(mut k) = known().lock() {
            k.insert(format!("study:{study}:b{n}"));
        }
        return Ok(());
    }
    ask_remake(study, n).await
}

/// `build_mesh._mark`: a remake asked for, or why the last one failed. One that cannot be read is no mark.
struct Remake(Value);

impl Remake {
    fn key(study: &str, n: i64) -> String {
        format!("studies/{study}/b{n}/viewer_data.asked.json")
    }

    async fn of(study: &str, n: i64) -> Self {
        let key = Self::key(study, n);
        let raw = match crate::storage::exists(&key).await {
            Ok(true) => crate::storage::get_bytes(&key).await.ok(),
            _ => None,
        };
        Self(
            raw.and_then(|b| crate::stored_json::loads(&b))
                .unwrap_or_default(),
        )
    }

    /// Asked for (or failed) within `REMAKE_AGAIN_S`.
    fn recent(&self) -> bool {
        now() - self.0.get("at").and_then(Value::as_f64).unwrap_or(0.0) < REMAKE_AGAIN_S
    }

    /// `_failed`: the reason a recent remake failed.
    fn failed(&self) -> Option<String> {
        let why = self.0.get("failed").filter(|_| self.recent())?;
        Some(if truthy(why) {
            to_str(why)
        } else {
            "it could not be drawn".into()
        })
    }
}

/// `time.time()`.
#[expect(clippy::cast_precision_loss, reason = "time.time() is a float")]
fn now() -> f64 {
    Utc::now().timestamp_micros() as f64 / 1e6
}

/// `ask_remake`: once per `REMAKE_AGAIN_S`, marked beside the build.
async fn ask_remake(study: &str, n: i64) -> Result<(), String> {
    if Remake::of(study, n).await.recent() {
        return Ok(());
    }
    let mark_key = Remake::key(study, n);
    let body = python_api::dumps(&json!({ "at": now() }));
    crate::storage::put_bytes(&mark_key, body.into_bytes(), "application/json").await?;
    let mut kwargs = Map::new();
    kwargs.insert("study_id".into(), json!(study));
    kwargs.insert("build".into(), json!(n));
    let tail: String = uuid::Uuid::new_v4()
        .simple()
        .to_string()
        .chars()
        .take(6)
        .collect();
    crate::queue::apply_async(crate::queue::Send {
        task: "worker.tasks.study_build_view",
        args: vec![],
        kwargs,
        task_id: Some(format!("study-view-{study}-b{n}-{tail}")),
        soft_time_limit: None,
        time_limit: None,
        countdown: None,
    })
    .await?;
    eprintln!(
        "build mesh: the 3D view of study:{study}:b{n} was asked to be made from its kept mesh"
    );
    Ok(())
}
