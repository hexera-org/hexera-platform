//! Glue from the front door to `version-service-rs`: the workspace versions reads
//! (`api/v1/workspace/versions.py`): a part's versions, one version, the diff between two and a
//! fresh signed bundle link, with `SqlStore`'s reads of `mesh_versions` as SQL, and the soft delete
//! (`delete_route`), which writes the build ledger's label.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;
use version_service_rs::port as vs;

use super::projects::{canonical_param, scope, to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api::{self, json as respond};

const NO_PART: &str = "This part was not found.";
const NO_VERSION: &str = "That version is not there. It may have been deleted.";
/// `version_service.LINK_LIFE`: six hours.
const LINK_LIFE_S: i64 = 6 * 3600;

const COLUMNS: &str = "id, session_id::text AS session_id, name, major, minor, build_number, follows_id, note, \
    bundle_key, bundle, key_numbers, facts, family, created_by, created_at, deleted_at";

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    let params = match crate::validation::ids_alone(&req, &params, &["sid"], &[]) {
        Ok(canonical) => canonical,
        Err(Some(items)) => return crate::validation::refused_for_owner(req, items).await,
        Err(None) => return to_python(req).await,
    };
    let version_id = params.get("version_id").cloned();
    // a `/` in the decoded id: Starlette routes the decoded path, so the original decides
    if version_id.as_deref().is_some_and(|v| v.contains('/')) {
        return to_python(req).await;
    }
    let from = if route.ends_with("/diff") {
        let Some(pairs) = super::pagination::query_pairs(req.uri().query()) else {
            return to_python(req).await;
        };
        match super::pagination::single(&pairs, "from") {
            Ok(v) => v.map(str::to_owned),
            Err(()) => return to_python(req).await,
        }
    } else {
        None
    };
    let part = if route.starts_with("GET /api/v1/parts/") {
        match canonical_param(&params, "sid") {
            Some(sid) => Some(sid),
            None => return to_python(req).await,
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
    let answered = match (part, version_id) {
        (Some(sid), _) => part_versions(&principal, sid).await,
        (None, Some(id)) if route.ends_with("/diff") => diff_route(&principal, &id, from).await,
        (None, Some(id)) if route.ends_with("/bundle") => bundle_route(&principal, &id).await,
        (None, Some(id)) if route.starts_with("DELETE") => delete_route(&principal, &id).await,
        (None, Some(id)) => version_route(&principal, &id).await,
        (None, None) => Err("a versions route without its parameter".into()),
    };
    match answered {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("version_service", e),
    }
}

type Answer = Result<(StatusCode, Value), String>;

fn not_found(detail: &str) -> Answer {
    Ok((StatusCode::NOT_FOUND, json!({ "detail": detail })))
}

/// `version_service._iso` for a stored datetime.
fn iso(at: Option<DateTime<Utc>>) -> Value {
    at.map_or(Value::Null, |t| {
        Value::String(t.format("%Y-%m-%dT%H:%M:%SZ").to_string())
    })
}

/// A `mesh_versions` row as `SqlStore._row` gives it (session_id as text, datetimes as `_iso`
/// renders them, which is all `shape` and the reads here do with them).
fn record(r: &sqlx::postgres::PgRow) -> Result<Map<String, Value>, String> {
    let col = |e: sqlx::Error| e.to_string();
    let mut m = Map::new();
    for key in [
        "id",
        "session_id",
        "name",
        "follows_id",
        "note",
        "bundle_key",
        "created_by",
    ] {
        let v: Option<String> = r.try_get(key).map_err(col)?;
        m.insert(key.into(), v.map_or(Value::Null, Value::String));
    }
    for key in ["major", "minor", "build_number"] {
        let v: i32 = r.try_get(key).map_err(col)?;
        m.insert(key.into(), json!(v));
    }
    for key in ["bundle", "key_numbers", "facts", "family"] {
        let v: Option<Value> = r.try_get(key).map_err(col)?;
        m.insert(key.into(), v.unwrap_or(Value::Null));
    }
    m.insert(
        "created_at".into(),
        iso(r.try_get("created_at").map_err(col)?),
    );
    m.insert(
        "deleted_at".into(),
        iso(r.try_get("deleted_at").map_err(col)?),
    );
    Ok(m)
}

/// `SqlStore.get_version`.
async fn get_version(id: &str) -> Result<Option<Map<String, Value>>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(&format!(
        "SELECT {COLUMNS} FROM mesh_versions WHERE id = $1"
    ))
    .bind(id)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    row.as_ref().map(record).transpose()
}

/// `SqlStore.list_versions` (live rows, oldest first).
async fn list_rows(session_id: &str) -> Result<Vec<Map<String, Value>>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let sid = uuid::Uuid::parse_str(session_id).map_err(|e| e.to_string())?;
    let rows = sqlx::query(&format!(
        "SELECT {COLUMNS} FROM mesh_versions WHERE session_id = $1 AND deleted_at IS NULL \
         ORDER BY created_at, id"
    ))
    .bind(sid)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    rows.iter().map(record).collect()
}

/// `deps.part_session`'s read: the part, when it is the caller's.
async fn owns_part(p: &auth::Principal, sid: uuid::Uuid) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = scope("chat_sessions", p);
    let row = sqlx::query(&format!(
        "SELECT 1 FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok(row.is_some())
}

fn text<'a>(m: &'a Map<String, Value>, key: &str) -> &'a str {
    m.get(key).and_then(Value::as_str).unwrap_or("")
}

fn int(m: &Map<String, Value>, key: &str) -> i64 {
    m.get(key).and_then(Value::as_i64).unwrap_or(0)
}

/// `str(r["name"]).strip().casefold()`: the key versions of one name share.
fn name_key(m: &Map<String, Value>) -> String {
    vs::casefold(vs::strip(text(m, "name")))
}

fn number(m: &Map<String, Value>) -> String {
    format!("{}.{}", int(m, "major"), int(m, "minor"))
}

/// `version_service._latest_ids`.
fn latest_ids(rows: &[Map<String, Value>]) -> Vec<String> {
    let mut best: HashMap<String, (i64, i64)> = HashMap::new();
    let live: Vec<_> = rows.iter().filter(|r| r["deleted_at"].is_null()).collect();
    for r in &live {
        let n = (int(r, "major"), int(r, "minor"));
        let b = best.entry(name_key(r)).or_insert((-1, -1));
        *b = (*b).max(n);
    }
    live.iter()
        .filter(|r| best.get(&name_key(r)) == Some(&(int(r, "major"), int(r, "minor"))))
        .map(|r| text(r, "id").to_owned())
        .collect()
}

fn shaped(row: &Map<String, Value>, latest: &[String]) -> Result<Value, String> {
    vs::shape(
        Value::Object(row.clone()),
        latest.iter().any(|id| id == text(row, "id")),
    )
}

/// `GET /api/v1/parts/{sid}/versions` (`version_service.list_versions`).
async fn part_versions(p: &auth::Principal, sid: uuid::Uuid) -> Answer {
    if !owns_part(p, sid).await? {
        return not_found(NO_PART);
    }
    let mut rows = list_rows(&sid.hyphenated().to_string()).await?;
    let latest = latest_ids(&rows);
    let mut first_seen: HashMap<String, usize> = HashMap::new();
    for (i, r) in rows.iter().enumerate() {
        first_seen.entry(name_key(r)).or_insert(i);
    }
    let role = |r: &Map<String, Value>| -> String {
        // str((r.get("family") or {}).get("role") or "")
        match r.get("family") {
            Some(Value::Object(f)) => match f.get("role") {
                Some(v) if py_compat::truthy(v) => py_compat::to_str(v),
                _ => String::new(),
            },
            _ => String::new(),
        }
    };
    rows.sort_by(|a, b| {
        (
            first_seen[&name_key(a)],
            -int(a, "major"),
            -int(a, "minor"),
            role(a),
        )
            .cmp(&(
                first_seen[&name_key(b)],
                -int(b, "major"),
                -int(b, "minor"),
                role(b),
            ))
    });
    let versions = rows
        .iter()
        .map(|r| shaped(r, &latest))
        .collect::<Result<Vec<_>, _>>()?;
    Ok((StatusCode::OK, json!({ "versions": versions })))
}

/// `versions._version`: the live record when its part is the caller's; `Err(detail)` is the 404.
async fn owned_record(
    p: &auth::Principal,
    id: &str,
) -> Result<Result<Map<String, Value>, &'static str>, String> {
    let Some(row) = get_version(id).await?.filter(|r| r["deleted_at"].is_null()) else {
        return Ok(Err(NO_VERSION));
    };
    let sid = uuid::Uuid::parse_str(text(&row, "session_id")).map_err(|e| e.to_string())?;
    if !owns_part(p, sid).await? {
        return Ok(Err(NO_VERSION));
    }
    Ok(Ok(row))
}

/// `GET /api/v1/versions/{version_id}` (`version_service.get_version` -> `_shaped`).
async fn version_route(p: &auth::Principal, id: &str) -> Answer {
    let row = match owned_record(p, id).await? {
        Ok(r) => r,
        Err(detail) => return not_found(detail),
    };
    let rows = list_rows(text(&row, "session_id")).await?;
    Ok((StatusCode::OK, shaped(&row, &latest_ids(&rows))?))
}

/// `version_service.FIELDS`'s settings (`is_setting` with no ledger fields).
fn is_setting(key: &str) -> bool {
    matches!(key, "base_size_mm" | "growth" | "layers" | "first_layer_mm")
}

/// `version_service.FIELDS`, in order.
const FIELDS: [&str; 15] = [
    "base_size_mm",
    "growth",
    "layers",
    "first_layer_mm",
    "cells",
    "nodes",
    "worst_shape",
    "under_floor",
    "size_min_mm",
    "size_median_mm",
    "size_max_mm",
    "layer_cover_pct",
    "y_plus_est_max",
    "cad_gap_max_mm",
    "cells_across_min",
];

/// Python's `==` on JSON values: numbers by value (`True == 1 == 1.0`), dicts by their items
/// whatever the order, lists item by item.
pub(super) fn py_eq(a: &Value, b: &Value) -> bool {
    fn num(v: &Value) -> Option<Value> {
        match v {
            Value::Bool(b) => Some(json!(i64::from(*b))),
            Value::Number(_) => Some(v.clone()),
            _ => None,
        }
    }
    match (num(a), num(b)) {
        (Some(Value::Number(x)), Some(Value::Number(y))) => {
            match (x.as_i64(), y.as_i64(), x.as_u64(), y.as_u64()) {
                (Some(i), Some(j), _, _) => i == j,
                (_, _, Some(i), Some(j)) => i == j,
                _ => match (x.as_f64(), y.as_f64()) {
                    (Some(f), Some(g)) => int_float_eq(&x, f, &y, g),
                    _ => false,
                },
            }
        }
        (Some(_), _) | (_, Some(_)) => false,
        _ => match (a, b) {
            (Value::Object(x), Value::Object(y)) => {
                x.len() == y.len() && x.iter().all(|(k, v)| y.get(k).is_some_and(|w| py_eq(v, w)))
            }
            (Value::Array(x), Value::Array(y)) => {
                x.len() == y.len() && x.iter().zip(y).all(|(v, w)| py_eq(v, w))
            }
            _ => a == b,
        },
    }
}

/// An int and a float compare exactly in Python (not through the int's nearest float).
fn int_float_eq(x: &serde_json::Number, f: f64, y: &serde_json::Number, g: f64) -> bool {
    let exact = |n: &serde_json::Number| {
        n.as_i64()
            .map(i128::from)
            .or_else(|| n.as_u64().map(i128::from))
    };
    match (exact(x), exact(y)) {
        (Some(i), None) => g.fract() == 0.0 && g.abs() < 1.7e38 && i == g as i128,
        (None, Some(j)) => f.fract() == 0.0 && f.abs() < 1.7e38 && j == f as i128,
        _ => f == g,
    }
}

/// `version_service._num`: a number that is not a bool, as a finite float.
fn as_num(v: &Value) -> Option<f64> {
    match v {
        Value::Number(n) => n.as_f64().filter(|x| x.is_finite()),
        _ => None,
    }
}

/// `math.isclose(x, y, rel_tol=1e-12, abs_tol=0.0)`.
fn is_close(x: f64, y: f64) -> bool {
    x == y || (x - y).abs() <= 1e-12 * x.abs().max(y.abs())
}

/// `version_service._changes`.
fn changes(old: &Map<String, Value>, new: &Map<String, Value>, keys: &[&String]) -> Vec<Value> {
    let mut out = Vec::new();
    for k in keys {
        let a = old.get(k.as_str()).unwrap_or(&Value::Null);
        let b = new.get(k.as_str()).unwrap_or(&Value::Null);
        if py_eq(a, b) {
            continue;
        }
        if let (Some(x), Some(y)) = (as_num(a), as_num(b))
            && is_close(x, y)
        {
            continue;
        }
        out.push(json!({ "field": k, "old": a, "new": b }));
    }
    out
}

/// `version_service._ordered_keys`: the contract's keys in order, then the rest sorted.
fn ordered_keys(of: &Map<String, Value>, nf: &Map<String, Value>) -> Vec<String> {
    let mut extra: Vec<String> = of
        .keys()
        .chain(nf.keys())
        .filter(|k| !FIELDS.contains(&k.as_str()))
        .cloned()
        .collect();
    extra.sort();
    extra.dedup();
    FIELDS
        .iter()
        .map(|k| (*k).to_owned())
        .chain(extra)
        .filter(|k| of.contains_key(k) || nf.contains_key(k))
        .collect()
}

fn facts(m: &Map<String, Value>) -> Map<String, Value> {
    match m.get("facts") {
        Some(Value::Object(f)) => f.clone(),
        _ => Map::new(),
    }
}

/// `GET /api/v1/versions/{version_id}/diff` (`version_service.diff`).
async fn diff_route(p: &auth::Principal, id: &str, from: Option<String>) -> Answer {
    let new = match owned_record(p, id).await? {
        Ok(r) => r,
        Err(detail) => return not_found(detail),
    };
    let from_id = match from.filter(|f| !f.is_empty()) {
        Some(f) => f,
        None => match new
            .get("follows_id")
            .and_then(Value::as_str)
            .filter(|f| !f.is_empty())
        {
            Some(f) => f.to_owned(),
            None => {
                return not_found(&format!(
                    "{} v{} is the first of its name; there is no earlier version to compare with.",
                    text(&new, "name"),
                    number(&new)
                ));
            }
        },
    };
    let old = get_version(&from_id).await?;
    let Some(old) = old
        .filter(|o| o["deleted_at"].is_null() && text(o, "session_id") == text(&new, "session_id"))
    else {
        return not_found("The version to compare with is not there.");
    };
    let (of, nf) = (facts(&old), facts(&new));
    let keys = ordered_keys(&of, &nf);
    let settings: Vec<&String> = keys.iter().filter(|k| is_setting(k)).collect();
    let numbers: Vec<&String> = keys.iter().filter(|k| !is_setting(k)).collect();
    Ok((
        StatusCode::OK,
        json!({
            "from": number(&old),
            "to": number(&new),
            "settings": changes(&of, &nf, &settings),
            "numbers": changes(&of, &nf, &numbers),
        }),
    ))
}

/// `version_service._safe`: `re.sub(r"[^A-Za-z0-9._ -]+", "_", text).strip(" .") or "version"`.
fn safe(name: &str) -> String {
    let mut out = String::new();
    let mut in_run = false;
    for c in name.chars() {
        if c.is_ascii_alphanumeric() || matches!(c, '.' | '_' | ' ' | '-') {
            out.push(c);
            in_run = false;
        } else if !in_run {
            out.push('_');
            in_run = true;
        }
    }
    let trimmed = out.trim_matches([' ', '.']);
    if trimmed.is_empty() {
        "version".into()
    } else {
        trimmed.into()
    }
}

/// `GET /api/v1/versions/{version_id}/bundle` (`version_service.bundle_link`).
async fn bundle_route(p: &auth::Principal, id: &str) -> Answer {
    let row = match owned_record(p, id).await? {
        Ok(r) => r,
        Err(detail) => return not_found(detail),
    };
    let key = text(&row, "bundle_key");
    if key.is_empty() {
        return not_found("This version has no bundle to download.");
    }
    let Ok(key) = crate::storage::normalize_key(key) else {
        // the store's own words are not the user's
        return Ok((
            StatusCode::SERVICE_UNAVAILABLE,
            json!({ "detail": "The download link could not be made just now. Try again in a minute." }),
        ));
    };
    let name = format!("{} v{}.zip", safe(text(&row, "name")), number(&row));
    let url = crate::storage::presigned_with(
        "GET",
        &key,
        LINK_LIFE_S,
        Utc::now(),
        &[(
            "response-content-disposition",
            super::projects::attachment_disposition(&name),
        )],
    );
    let bytes = match row.get("bundle") {
        Some(Value::Object(b)) => b.get("bytes").cloned().unwrap_or(Value::Null),
        _ => Value::Null,
    };
    Ok((StatusCode::OK, json!({ "url": url, "bytes": bytes })))
}

/// `DELETE /api/v1/versions/{version_id}` (`version_service.delete`): the soft delete in its own
/// transaction, then the build's version label (`_label_build`: its newest live version's
/// "Name v1.2", none when every one is deleted) through the ledger's `set_version`.
async fn delete_route(p: &auth::Principal, id: &str) -> Answer {
    let row = match owned_record(p, id).await? {
        Ok(r) => r,
        Err(detail) => return not_found(detail),
    };
    // `delete` reads the record again: the same 404 if it went in between
    // (`version_service.NotFound` is not caught there: a 500, as in Python)
    let Some(row) = get_version(text(&row, "id"))
        .await?
        .filter(|r| r["deleted_at"].is_null())
    else {
        return Err(format!("NotFound: {NO_VERSION}"));
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    sqlx::query("UPDATE mesh_versions SET deleted_at = $2 WHERE mesh_versions.id = $1 AND mesh_versions.deleted_at IS NULL")
        .bind(text(&row, "id"))
        .bind(Utc::now())
        .execute(pool)
        .await
        .map_err(|e| e.to_string())?;
    let session = text(&row, "session_id").to_owned();
    let build = int(&row, "build_number");
    // newest by (created_at as _iso gives it, major, minor)
    let newest = list_rows(&session)
        .await?
        .into_iter()
        .filter(|r| int(r, "build_number") == build)
        .max_by(|a, b| {
            (text(a, "created_at"), int(a, "major"), int(a, "minor")).cmp(&(
                text(b, "created_at"),
                int(b, "major"),
                int(b, "minor"),
            ))
        });
    let label: Option<String> = newest.map(|n| {
        format!("{} v{}", text(&n, "name"), number(&n))
            .chars()
            .take(128)
            .collect()
    });
    if let Err(e) = set_version(&session, build, label).await {
        // the version stands; the chip on the build is only its label
        eprintln!("versions: build #{build}'s version label was not set ({e})");
    }
    Ok((StatusCode::OK, json!({ "ok": true })))
}

/// `DbLedger.aset_version`: under the part's ledger lock, the row's label; a row whose label is
/// already that is left alone (the unit of work writes nothing for it).
async fn set_version(session: &str, build: i64, label: Option<String>) -> Result<(), String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let sid = uuid::Uuid::parse_str(session).map_err(|e| e.to_string())?;
    let mut tx = pool.begin().await.map_err(|e| e.to_string())?;
    sqlx::query("SELECT pg_advisory_xact_lock($1)")
        .bind(super::build_ledger_record::lock_key(sid))
        .execute(&mut *tx)
        .await
        .map_err(|e| e.to_string())?;
    let found = sqlx::query("SELECT part_builds.id, part_builds.version FROM part_builds WHERE part_builds.session_id = $1 AND part_builds.number = $2")
        .bind(sid)
        .bind(i32::try_from(build).map_err(|e| e.to_string())?)
        .fetch_optional(&mut *tx)
        .await
        .map_err(|e| e.to_string())?;
    let Some(found) = found else {
        return Err(format!("part {session} has no build #{build}"));
    };
    let current: Option<String> = found.try_get("version").map_err(|e| e.to_string())?;
    if current != label {
        let id: uuid::Uuid = found.try_get("id").map_err(|e| e.to_string())?;
        sqlx::query(
            "UPDATE part_builds SET version = $2, updated_at = now() WHERE part_builds.id = $1",
        )
        .bind(id)
        .bind(&label)
        .execute(&mut *tx)
        .await
        .map_err(|e| e.to_string())?;
    }
    tx.commit().await.map_err(|e| e.to_string())
}
