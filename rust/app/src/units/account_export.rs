//! `GET /api/v1/account/export` (`api/v1/account.py` `export_account` ->
//! `privacy_service.export_account`): every row the service holds about the caller and their
//! organisation, each column made JSON as `_jsonable` makes it, tables cut at `EXPORT_ROW_LIMIT`.

use axum::http::{HeaderValue, StatusCode, header};
use axum::response::Response;
use chrono::{DateTime, NaiveDateTime, Timelike, Utc};
use serde_json::{Map, Value, json};
use sqlx::Row;
use sqlx::postgres::PgRow;

use super::export_columns::{Kind, TABLES};
use crate::auth::Principal;

/// `privacy_service.EXPORT_ROW_LIMIT`.
const EXPORT_ROW_LIMIT: i64 = 5000;

/// `privacy_service.OWNER_SCOPED`, in order.
const OWNER_SCOPED: [&str; 11] = [
    "geometry_sources",
    "simulation_jobs",
    "chat_sessions",
    "cad_repair_jobs",
    "geometry_interpretations",
    "capture_operations",
    "artifact_reconciliations",
    "source_object_cleanups",
    "api_keys",
    "part_builds",
    "part_check_lists",
];

fn columns(table: &str) -> Result<&'static [(&'static str, Kind)], String> {
    TABLES
        .iter()
        .find(|(t, _)| *t == table)
        .map(|(_, c)| *c)
        .ok_or_else(|| format!("no export columns for {table}"))
}

/// The SELECT list: each column cast to the one type its value is read as.
fn select_list(table: &str) -> Result<String, String> {
    Ok(columns(table)?
        .iter()
        .map(|(name, kind)| {
            let col = format!("{table}.\"{name}\"");
            match kind {
                Kind::Time { .. } | Kind::Bool | Kind::Json => col,
                Kind::Uuid | Kind::Enum(_) | Kind::Text => format!("{col}::text AS \"{name}\""),
                Kind::Float => format!("{col}::float8 AS \"{name}\""),
                Kind::Int => format!("{col}::bigint AS \"{name}\""),
            }
        })
        .collect::<Vec<_>>()
        .join(", "))
}

/// `datetime.isoformat()`: microseconds only when there are any.
fn isoformat(naive: NaiveDateTime, zone: bool) -> String {
    let base = if naive.nanosecond() / 1000 == 0 {
        naive.format("%Y-%m-%dT%H:%M:%S").to_string()
    } else {
        naive.format("%Y-%m-%dT%H:%M:%S%.6f").to_string()
    };
    if zone { format!("{base}+00:00") } else { base }
}

/// `privacy_service._row`: the mapper's columns, each through `_jsonable`.
fn row_json(table: &str, r: &PgRow) -> Result<Value, String> {
    let col = |e: sqlx::Error| format!("{table}: {e}");
    let mut m = Map::new();
    for (name, kind) in columns(table)? {
        let v = match kind {
            Kind::Time { zone: true } => r
                .try_get::<Option<DateTime<Utc>>, _>(*name)
                .map_err(col)?
                .map_or(Value::Null, |t| {
                    Value::String(isoformat(t.naive_utc(), true))
                }),
            Kind::Time { zone: false } => r
                .try_get::<Option<NaiveDateTime>, _>(*name)
                .map_err(col)?
                .map_or(Value::Null, |t| Value::String(isoformat(t, false))),
            Kind::Enum(pairs) => match r.try_get::<Option<String>, _>(*name).map_err(col)? {
                None => Value::Null,
                Some(stored) => {
                    let value = pairs
                        .iter()
                        .find(|(s, _)| *s == stored)
                        .map(|(_, v)| *v)
                        .ok_or_else(|| format!("{table}.{name}: no member stored as {stored:?}"))?;
                    Value::String(value.to_owned())
                }
            },
            Kind::Uuid | Kind::Text => r
                .try_get::<Option<String>, _>(*name)
                .map_err(col)?
                .map_or(Value::Null, Value::String),
            Kind::Float => {
                r.try_get::<Option<f64>, _>(*name)
                    .map_err(col)?
                    .map_or(Ok(Value::Null), |f| {
                        // json.dumps(allow_nan=False) raises on these: a 500, as in Python
                        serde_json::Number::from_f64(f)
                            .map(Value::Number)
                            .ok_or_else(|| format!("{table}.{name}: out of range float value"))
                    })?
            }
            Kind::Int => r
                .try_get::<Option<i64>, _>(*name)
                .map_err(col)?
                .map_or(Value::Null, |i| json!(i)),
            Kind::Bool => r
                .try_get::<Option<bool>, _>(*name)
                .map_err(col)?
                .map_or(Value::Null, Value::Bool),
            Kind::Json => r
                .try_get::<Option<Value>, _>(*name)
                .map_err(col)?
                .unwrap_or(Value::Null),
        };
        m.insert((*name).to_owned(), v);
    }
    Ok(Value::Object(m))
}

/// `privacy_service._rows`: at most `EXPORT_ROW_LIMIT` rows, and whether there were more.
async fn rows(
    table: &str,
    where_: &str,
    order: &str,
    arg: Option<String>,
) -> Result<(Vec<Value>, bool), String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let sql = format!(
        "SELECT {} FROM {table} WHERE {where_}{order} LIMIT {}",
        select_list(table)?,
        EXPORT_ROW_LIMIT + 1
    );
    let mut q = sqlx::query(&sql);
    if let Some(a) = arg {
        q = q.bind(a);
    }
    let found = q
        .fetch_all(pool)
        .await
        .map_err(|e| format!("{table}: {e}"))?;
    let cut = i64::try_from(found.len()).unwrap_or(i64::MAX) > EXPORT_ROW_LIMIT;
    let keep = usize::try_from(EXPORT_ROW_LIMIT).unwrap_or(usize::MAX);
    let out = found
        .iter()
        .take(keep)
        .map(|r| row_json(table, r))
        .collect::<Result<Vec<_>, _>>()?;
    Ok((out, cut))
}

/// `chat_attachments._ID` with `re.match`: 16 lowercase hex digits (`$` also matches before a final
/// newline).
fn attachment_id(id: &str) -> bool {
    let id = id.strip_suffix('\n').unwrap_or(id);
    id.len() == 16 && id.bytes().all(|b| matches!(b, b'0'..=b'9' | b'a'..=b'f'))
}

/// `chat_attachments.PUBLIC_KEYS`, after `id`.
const PUBLIC_KEYS: [&str; 9] = [
    "kind", "name", "mime", "bytes", "pages", "chars", "cut", "width", "height",
];

/// `chat_attachments.exported` for one session's index, each row led by the session id.
fn attached(session: &Value) -> Vec<Value> {
    let Some(Value::Object(index)) = session.get("attachments") else {
        return Vec::new();
    };
    let sid = session.get("id").cloned().unwrap_or(Value::Null);
    let mut out = Vec::new();
    for (aid, e) in index {
        let Value::Object(e) = e else { continue };
        if !attachment_id(aid) {
            continue;
        }
        let mut row = Map::new();
        row.insert("session_id".into(), sid.clone());
        row.insert("id".into(), Value::String(aid.clone()));
        for k in PUBLIC_KEYS {
            if let Some(v) = e.get(k).filter(|v| !v.is_null()) {
                row.insert(k.into(), v.clone());
            }
        }
        if let Some(at) = e.get("at").filter(|v| py_compat::truthy(v)) {
            row.insert("at".into(), at.clone());
        }
        out.push(Value::Object(row));
    }
    out
}

/// `privacy_service.export_account`, then the route's attachment response.
pub async fn export(p: &Principal) -> Result<Response, String> {
    let at = Utc::now();
    let parsed = uuid::Uuid::parse_str(&p.organization_id)
        .ok()
        .filter(|_| !p.organization_id.is_empty());
    let (where_owner, arg) = match parsed {
        Some(org) => ("organization_id = $1::uuid", org.to_string()),
        None => ("owner_id = $1", p.owner_id.clone()),
    };
    let email = py_compat::strip(&p.owner_id).to_lowercase();
    let (users, _) = rows("users", "users.email = $1", "", Some(email)).await?;
    let user = users.into_iter().next();
    let mut tables = Map::new();
    let mut truncated = Vec::new();
    for table in OWNER_SCOPED {
        let (found, cut) = rows(
            table,
            &format!("{table}.{where_owner}"),
            "",
            Some(arg.clone()),
        )
        .await?;
        tables.insert(table.into(), Value::Array(found));
        if cut {
            truncated.push(Value::String(table.into()));
        }
    }
    let mut organization = Value::Null;
    if let Some(org) = parsed {
        let org = org.to_string();
        let (orgs, _) = rows(
            "organizations",
            "organizations.id = $1::uuid",
            "",
            Some(org.clone()),
        )
        .await?;
        organization = orgs.into_iter().next().unwrap_or(Value::Null);
        for (table, where_, order) in [
            (
                "credit_ledger",
                "credit_ledger.organization_id = $1::uuid",
                " ORDER BY credit_ledger.created_at",
            ),
            (
                "artifacts",
                "artifacts.job_id IN (SELECT simulation_jobs.id FROM simulation_jobs WHERE simulation_jobs.organization_id = $1::uuid)",
                "",
            ),
            (
                "organization_meshing_standards",
                "organization_meshing_standards.organization_id = $1::uuid",
                "",
            ),
        ] {
            let (found, cut) = rows(table, where_, order, Some(org.clone())).await?;
            tables.insert(table.into(), Value::Array(found));
            if cut && table != "organization_meshing_standards" {
                truncated.push(Value::String(table.into()));
            }
        }
    }
    let attached_files: Vec<Value> = tables
        .get("chat_sessions")
        .and_then(Value::as_array)
        .map(|s| s.iter().flat_map(attached).collect())
        .unwrap_or_default();
    let actor = user
        .as_ref()
        .and_then(|u| u.get("id"))
        .and_then(Value::as_str)
        .unwrap_or("")
        .to_owned();
    crate::audit::record_with(
        "privacy.export",
        &actor,
        &p.organization_id,
        "",
        &json!({ "truncated": !truncated.is_empty() }),
    );
    let generated_at = isoformat(at.naive_utc(), true);
    let body = json!({
        "format": "hexera-account-export/v1",
        "generated_at": generated_at,
        "user": user.unwrap_or(Value::Null),
        "organization": organization,
        "tables": tables,
        "attached_files": attached_files,
        "truncated_tables": truncated,
        "not_included": {
            "stored_files": "listed by key in geometry_sources and artifacts, and the files attached in the chat or notes box in attached_files; download each from the console while the account is active",
            "identity_platform": "your sign-in record is held by Google Identity Platform on our behalf and is deleted with your account",
            "payment_details": "card details are held by Stripe, never by Hexera",
        },
    });
    let mut res = crate::python_api::json_dumps(StatusCode::OK, &body);
    let h = res.headers_mut();
    h.insert(
        header::CONTENT_DISPOSITION,
        HeaderValue::from_static("attachment; filename=\"hexera-account-export.json\""),
    );
    h.insert(header::CACHE_CONTROL, HeaderValue::from_static("no-store"));
    Ok(res)
}
