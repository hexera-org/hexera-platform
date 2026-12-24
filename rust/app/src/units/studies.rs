//! A part's studies (`api/v1/workspace/studies.py`): `GET /parts/{sid}/studies` (every study of the
//! part, oldest first, as `study_service.list_studies` shapes it from the `studies` and
//! `study_rounds` rows), one study, the stop of a study already over, and a study build's picture.
//! A read of a running study reaps its workers and a stop of a live one ends them (writes, pushes,
//! queued work): those are decided before counting, from the study's row, and go to Python.

use std::collections::HashMap;

use axum::body::Body;
use axum::extract::Request;
use axum::http::{HeaderValue, StatusCode, header};
use axum::response::{IntoResponse, Response};
use chrono::{DateTime, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;

use super::super::projects::{canonical_param, scope, to_python, unreachable_proxy};
use super::contract::{STUDY, shaped};
use crate::auth::{self, Credential};
use crate::python_api::{self, json as respond};

const NO_PART: &str = "This part was not found.";
const STUDY_NOT_FOUND: &str = "This study was not found.";
const NO_PICTURE: &str = "This picture was not found.";

/// `_PICTURE`: `^[A-Za-z0-9_.\-]{1,120}\.png$` with `re.match` (`$` also before a final newline).
fn picture_name(name: &str) -> bool {
    let name = name.strip_suffix('\n').unwrap_or(name);
    name.strip_suffix(".png").is_some_and(|stem| {
        (1..=120).contains(&stem.len())
            && stem
                .bytes()
                .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'_' | b'.' | b'-'))
    })
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    let Some(sid) = canonical_param(&params, "sid") else {
        return to_python(req).await;
    };
    let study = params.get("study_id").cloned();
    // the study's graph reads it as `get_study` does (which reaps a running study): the same as the study itself
    let one = route.ends_with("/studies/{study_id}") || route.ends_with("/graph");
    let graph = route.ends_with("/graph");
    let stop = route.ends_with("/stop");
    if one || stop {
        match peek(study.as_deref().unwrap_or("")).await {
            // `get_study` reaps a running study; `stop_study` ends a live one: Python's
            Ok(Some((status, working)))
                if (one && (status == "running" || working))
                    || (stop && status != "stopped" && status != "ended") =>
            {
                return to_python(req).await;
            }
            Ok(_) => {}
            Err(_) => return to_python(req).await,
        }
    }
    let picture = if route.ends_with("/pictures/{name}") {
        // `build: int`: plain digits only; Python reads (and refuses) the rest
        match (
            params.get("study_id"),
            params.get("build"),
            params.get("name"),
        ) {
            (Some(study), Some(b), Some(name))
                if !b.is_empty() && b.bytes().all(|c| c.is_ascii_digit()) =>
            {
                match b.parse::<i64>() {
                    Ok(n) => Some((study.clone(), n, name.clone())),
                    Err(_) => return to_python(req).await,
                }
            }
            _ => return to_python(req).await,
        }
    } else {
        None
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
    let not_found = |detail: &str| respond(StatusCode::NOT_FOUND, &json!({ "detail": detail }));
    match owns_part(&principal, sid).await {
        Ok(true) => {}
        Ok(false) => return not_found(NO_PART),
        Err(e) => return python_api::server_error("studies", e),
    }
    let answered = match (picture, study) {
        (Some((study, build, name)), _) => picture_route(sid, &study, build, &name).await,
        (None, Some(study)) if graph => one_study(&principal, sid, &study, Ask::Graph).await,
        (None, Some(study)) if one || stop => {
            let ask = if stop { Ask::Stop } else { Ask::Study };
            one_study(&principal, sid, &study, ask).await
        }
        _ => list(sid).await.map(|body| respond(StatusCode::OK, &body)),
    };
    answered.unwrap_or_else(|e| python_api::server_error("studies", e))
}

pub(super) async fn owns_part(p: &auth::Principal, sid: uuid::Uuid) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    Ok(sqlx::query(&format!(
        "SELECT 1 FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?
    .is_some())
}

/// `study_store._to_iso`.
fn iso(t: Option<DateTime<Utc>>) -> Value {
    t.map_or(Value::Null, |t| {
        json!(t.format("%Y-%m-%dT%H:%M:%SZ").to_string())
    })
}

/// `study_service.public_worker`: the contract's Worker from the round's row.
fn public_worker(w: &Value) -> Value {
    let get = |k: &str| w.get(k).cloned().unwrap_or(Value::Null);
    let or = |k: &str, d: Value| {
        w.get(k)
            .filter(|v| py_compat::truthy(v))
            .cloned()
            .unwrap_or(d)
    };
    let numbers = match w.get("numbers") {
        Some(Value::Object(m)) => Value::Object(m.clone()),
        _ => json!({}),
    };
    json!({
        "build": get("build"), "state": or("state", json!("waiting")), "doing": or("doing", json!("")),
        "step": get("step"), "of": get("of"), "status": get("status"), "numbers": numbers, "since": get("since"),
    })
}

/// `list(x or [])` of a JSONB list.
fn list_of(v: Option<&Value>) -> Value {
    match v {
        Some(Value::Array(a)) => Value::Array(a.clone()),
        _ => json!([]),
    }
}

/// `study_service.list_studies`: each study as `_study_dict` makes it, through the Study model.
pub(in crate::units) async fn list(sid: uuid::Uuid) -> Result<Value, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let col = |e: sqlx::Error| e.to_string();
    let studies = sqlx::query(
        "SELECT id, kind, name, status, aim, limits, vary, worker_mode, plan, budget_builds, used_builds, estimate, \
         card_numbers, best, started_at, ended_at FROM studies WHERE studies.session_id = $1 ORDER BY studies.created_at, studies.id",
    )
    .bind(sid)
    .fetch_all(pool)
    .await
    .map_err(col)?;
    let mut out = Vec::with_capacity(studies.len());
    for st in &studies {
        out.push(study_json(pool, st).await?);
    }
    Ok(json!({ "studies": out }))
}

/// `_study_dict` for one `studies` row, through the Study model (`_as_study` then `dump`).
async fn study_json(pool: &sqlx::PgPool, st: &sqlx::postgres::PgRow) -> Result<Value, String> {
    let col = |e: sqlx::Error| e.to_string();
    let id: String = st.try_get("id").map_err(col)?;
    let rounds = sqlx::query("SELECT n, why, workers FROM study_rounds WHERE study_rounds.study_id = $1 ORDER BY study_rounds.n")
            .bind(&id)
            .fetch_all(pool)
            .await
            .map_err(col)?;
    let mut shaped_rounds = Vec::with_capacity(rounds.len());
    for r in &rounds {
        let workers: Option<Value> = r.try_get("workers").map_err(col)?;
        let workers: Vec<Value> = match workers {
            Some(Value::Array(ws)) => ws.iter().map(public_worker).collect(),
            _ => Vec::new(),
        };
        shaped_rounds.push(json!({
            "n": r.try_get::<i32, _>("n").map_err(col)?,
            "why": r.try_get::<Option<String>, _>("why").map_err(col)?.unwrap_or_default(),
            "workers": workers,
        }));
    }
    let estimate: Option<Value> = st.try_get("estimate").map_err(col)?;
    let estimate = match estimate {
        Some(Value::Object(e)) if e.get("seconds").is_some_and(|s| !s.is_null()) => {
            let at_once = e.get("at_once").cloned().ok_or("KeyError: 'at_once'")?;
            json!({ "seconds": e["seconds"], "at_once": at_once })
        }
        _ => Value::Null,
    };
    let mut d = Map::new();
    d.insert("id".into(), json!(id));
    d.insert(
        "kind".into(),
        json!(st.try_get::<String, _>("kind").map_err(col)?),
    );
    d.insert(
        "name".into(),
        json!(
            st.try_get::<Option<String>, _>("name")
                .map_err(col)?
                .unwrap_or_default()
        ),
    );
    d.insert(
        "status".into(),
        json!(st.try_get::<String, _>("status").map_err(col)?),
    );
    d.insert(
        "aim".into(),
        st.try_get::<Option<Value>, _>("aim")
            .map_err(col)?
            .unwrap_or(Value::Null),
    );
    d.insert(
        "limits".into(),
        list_of(
            st.try_get::<Option<Value>, _>("limits")
                .map_err(col)?
                .as_ref(),
        ),
    );
    d.insert(
        "vary".into(),
        list_of(
            st.try_get::<Option<Value>, _>("vary")
                .map_err(col)?
                .as_ref(),
        ),
    );
    d.insert(
        "worker_mode".into(),
        json!(st.try_get::<String, _>("worker_mode").map_err(col)?),
    );
    d.insert(
        "plan".into(),
        json!(
            st.try_get::<Option<String>, _>("plan")
                .map_err(col)?
                .unwrap_or_default()
        ),
    );
    d.insert(
        "budget".into(),
        json!({
            "builds": st.try_get::<i32, _>("budget_builds").map_err(col)?,
            "used": st.try_get::<Option<i32>, _>("used_builds").map_err(col)?.unwrap_or(0),
        }),
    );
    d.insert("estimate".into(), estimate);
    d.insert(
        "card_numbers".into(),
        list_of(
            st.try_get::<Option<Value>, _>("card_numbers")
                .map_err(col)?
                .as_ref(),
        ),
    );
    d.insert(
        "best".into(),
        st.try_get::<Option<Value>, _>("best")
            .map_err(col)?
            .unwrap_or(Value::Null),
    );
    d.insert("rounds".into(), Value::Array(shaped_rounds));
    d.insert(
        "started_at".into(),
        iso(st.try_get("started_at").map_err(col)?),
    );
    d.insert("ended_at".into(), iso(st.try_get("ended_at").map_err(col)?));
    shaped(&Value::Object(d), STUDY, "Study")
}

/// `study_picture`: the study must be this part's, the name a picture's, the bytes kept.
async fn picture_route(
    sid: uuid::Uuid,
    study: &str,
    build: i64,
    name: &str,
) -> Result<Response, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let owner: Option<String> =
        sqlx::query("SELECT session_id::text AS session_id FROM studies WHERE studies.id = $1")
            .bind(study)
            .fetch_optional(pool)
            .await
            .map_err(|e| e.to_string())?
            .map(|r| r.try_get("session_id"))
            .transpose()
            .map_err(|e| e.to_string())?;
    let not_found = |detail: &str| respond(StatusCode::NOT_FOUND, &json!({ "detail": detail }));
    if owner.as_deref() != Some(sid.hyphenated().to_string().as_str()) {
        return Ok(not_found(STUDY_NOT_FOUND));
    }
    if !picture_name(name) {
        return Ok(not_found(NO_PICTURE));
    }
    let Ok(data) =
        crate::storage::read_object(&format!("studies/{study}/b{build}/pictures/{name}")).await
    else {
        return Ok(not_found(NO_PICTURE));
    };
    let mut res = (StatusCode::OK, Body::from(data)).into_response();
    let h = res.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static("image/png"));
    h.insert(
        header::CACHE_CONTROL,
        HeaderValue::from_static("private, max-age=3600"),
    );
    res.extensions_mut().insert(python_api::AnsweredHere);
    Ok(python_api::with_security_headers(res))
}

/// The study's status and whether any of its workers is working; `None` when there is no such study.
async fn peek(study: &str) -> Result<Option<(String, bool)>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT studies.status, EXISTS (SELECT 1 FROM study_rounds, jsonb_array_elements(CASE WHEN jsonb_typeof(study_rounds.workers) = 'array' \
         THEN study_rounds.workers ELSE '[]'::jsonb END) AS w WHERE study_rounds.study_id = studies.id AND w ->> 'state' = 'working') AS working \
         FROM studies WHERE studies.id = $1",
    )
    .bind(study)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    row.map(|r| {
        Ok((
            r.try_get("status")
                .map_err(|e: sqlx::Error| e.to_string())?,
            r.try_get("working")
                .map_err(|e: sqlx::Error| e.to_string())?,
        ))
    })
    .transpose()
}

/// What is asked of one study.
#[derive(PartialEq)]
enum Ask {
    Study,
    Stop,
    Graph,
}

/// `get_study` of a study at rest (the peek sent the others to Python), `stop_study` of one already over (a no-op),
/// or `study_graph`: `_own_study` first, the study must be this part's.
async fn one_study(
    p: &auth::Principal,
    sid: uuid::Uuid,
    study: &str,
    ask: Ask,
) -> Result<Response, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT id, session_id::text AS session_id, kind, name, status, aim, limits, vary, worker_mode, plan, budget_builds, \
         used_builds, estimate, card_numbers, best, started_at, ended_at FROM studies WHERE studies.id = $1",
    )
    .bind(study)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let owned = row
        .as_ref()
        .and_then(|r| r.try_get::<String, _>("session_id").ok())
        == Some(sid.hyphenated().to_string());
    let (Some(row), true) = (row, owned) else {
        return Ok(respond(
            StatusCode::NOT_FOUND,
            &json!({ "detail": STUDY_NOT_FOUND }),
        ));
    };
    if ask == Ask::Stop {
        return Ok(respond(StatusCode::OK, &json!({ "ok": true })));
    }
    let dumped = study_json(pool, &row).await?;
    if ask == Ask::Graph {
        return Ok(respond(
            StatusCode::OK,
            &family(p, sid, study, dumped).await?,
        ));
    }
    Ok(respond(StatusCode::OK, &dumped))
}

/// `study_graph`: one canvas for a family or a study - every stage its meshes ran (application/build_graph.family_of),
/// each mesh's graph read with the part's check read once, no check views and unsigned files.
async fn family(
    p: &auth::Principal,
    sid: uuid::Uuid,
    study: &str,
    dumped: Value,
) -> Result<Value, String> {
    let all = super::placed(sid, super::builds(sid).await?).await?;
    let said = |b: &Value| {
        b.get("study_id")
            .filter(|v| py_compat::truthy(v))
            .map_or_else(String::new, py_compat::to_str)
    };
    let rows: Vec<Value> = all.into_iter().filter(|b| said(b) == study).collect();
    let check = super::build_views::read_check(&sid.hyphenated().to_string()).await;
    let graphs = futures_util::future::try_join_all(
        rows.iter()
            .map(|b| super::build_views::graph_of(p, sid, b, Some(&check), false)),
    )
    .await?;
    let members: Vec<Value> = rows
        .into_iter()
        .zip(graphs)
        .map(|(row, graph)| json!([row, graph]))
        .collect();
    build_graph_rs::port::family_of(dumped, Value::Array(members))
}
