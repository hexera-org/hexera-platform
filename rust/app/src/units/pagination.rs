//! Glue from the front door to `pagination-rs`: the credit routes (`api/v1/credits.py`)
//! `GET /api/v1/credits` (balance) and `GET /api/v1/credits/history` (the ledger, one page),
//! with the queries `credit_ledger_repository` compiles to and `api/schemas/listing.page`.

use std::collections::HashMap;

use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use chrono::{DateTime, Timelike, Utc};
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential};
use crate::original;
use crate::python_api::{self, json as respond};

const DEFAULT_LIMIT: i64 = 25;

/// A query string's pairs, raw. `None` when a key or value is percent- or plus-encoded: FastAPI
/// decodes those, and Python then answers the request.
pub(crate) fn query_pairs(query: Option<&str>) -> Option<Vec<(&str, &str)>> {
    let mut out = Vec::new();
    for pair in query.unwrap_or("").split('&').filter(|p| !p.is_empty()) {
        let (k, v) = pair.split_once('=').unwrap_or((pair, ""));
        if k.contains(['%', '+']) || v.contains(['%', '+']) {
            return None;
        }
        out.push((k, v));
    }
    Some(out)
}

/// The one value of `name`, `Ok(None)` when absent, `Err` when repeated.
pub(crate) fn single<'a>(pairs: &[(&'a str, &'a str)], name: &str) -> Result<Option<&'a str>, ()> {
    let mut found = pairs.iter().filter(|(k, _)| *k == name).map(|(_, v)| *v);
    let first = found.next();
    if found.next().is_some() {
        Err(())
    } else {
        Ok(first)
    }
}

/// `datetime.isoformat()` of an aware UTC value.
pub(crate) fn iso(t: DateTime<Utc>) -> String {
    if t.nanosecond() / 1000 == 0 {
        t.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        t.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

pub(crate) fn cursor_for(t: DateTime<Utc>, id: uuid::Uuid) -> Result<String, String> {
    pagination_rs::port::encode_cursor(
        json!({ "$datetime": iso(t) }),
        json!({ "$uuid": id.to_string() }),
    )
}

/// `decode_cursor` for a cursor in the exact form this API mints (UTC `isoformat`, `|`, a UUID):
/// `Some` only when re-encoding gives the same string; every other cursor is Python's to read.
pub(crate) fn canonical_cursor(cursor: &str) -> Option<(DateTime<Utc>, uuid::Uuid)> {
    const A: &str = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let digits: Vec<u32> = cursor
        .trim_end_matches('=')
        .chars()
        .map(|c| A.find(c).map(|i| i as u32))
        .collect::<Option<_>>()?;
    let mut bytes = Vec::new();
    for chunk in digits.chunks(4) {
        let n = chunk
            .iter()
            .enumerate()
            .fold(0u32, |n, (i, d)| n | d << (18 - 6 * i));
        for i in 0..chunk.len().saturating_sub(1) {
            bytes.push((n >> (16 - 8 * i) & 0xff) as u8);
        }
    }
    let raw = String::from_utf8(bytes).ok()?;
    let (head, tail) = raw.split_once('|')?;
    let t = DateTime::parse_from_rfc3339(head).ok()?.with_timezone(&Utc);
    let id = uuid::Uuid::parse_str(tail).ok()?;
    (cursor_for(t, id).ok()? == cursor).then_some((t, id))
}

pub async fn handle(route: &str, _params: HashMap<String, String>, req: Request) -> Response {
    let Some(pairs) = query_pairs(req.uri().query()) else {
        return to_python(req).await;
    };
    // limit (FastAPI int) and cursor (str | None), decided before anything is counted
    let history = route.ends_with("/history");
    let (limit, before) = if history {
        let Ok(limit) = single(&pairs, "limit") else {
            return to_python(req).await;
        };
        let Ok(cursor) = single(&pairs, "cursor") else {
            return to_python(req).await;
        };
        let limit = match limit {
            None => DEFAULT_LIMIT,
            Some(v) if !v.is_empty() && v.bytes().all(|b| b.is_ascii_digit()) => match v.parse() {
                Ok(n) => n,
                Err(_) => return to_python(req).await,
            },
            Some(_) => return to_python(req).await,
        };
        let before = match cursor.filter(|c| !c.is_empty()) {
            None => None,
            Some(c) => match canonical_cursor(c) {
                Some(b) => Some(b),
                None => return to_python(req).await,
            },
        };
        (limit, before)
    } else {
        (DEFAULT_LIMIT, None)
    };
    if auth::needs_python(req.headers()) {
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
        Credential::Proxy => {
            return respond(
                StatusCode::INTERNAL_SERVER_ERROR,
                &json!({ "detail": "unexpected credential" }),
            );
        }
    };
    let got = if history {
        read_history(&principal.organization_id, limit, before).await
    } else {
        read_balance(&principal.organization_id).await
    };
    match got {
        Ok(body) => respond(StatusCode::OK, &body),
        Err(e) => respond(StatusCode::INTERNAL_SERVER_ERROR, &json!({ "detail": e })),
    }
}

async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => original::proxy(State(o), req).await,
        None => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

/// `read_balance`.
async fn read_balance(organization_id: &str) -> Result<Value, String> {
    let Ok(org) = uuid::Uuid::parse_str(organization_id) else {
        return Ok(json!({ "balance": 0, "unit": "credits" }));
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (balance,): (i64,) =
        sqlx::query_as("SELECT coalesce(sum(credit_ledger.amount), 0)::bigint FROM credit_ledger WHERE credit_ledger.organization_id = $1::uuid")
            .bind(org)
            .fetch_one(pool)
            .await
            .map_err(|e| e.to_string())?;
    Ok(json!({ "balance": balance, "unit": "credits" }))
}

/// `read_history` with `listing.page`.
async fn read_history(
    organization_id: &str,
    limit: i64,
    before: Option<(DateTime<Utc>, uuid::Uuid)>,
) -> Result<Value, String> {
    let Ok(org) = uuid::Uuid::parse_str(organization_id) else {
        return Ok(json!({ "items": [], "next_cursor": null }));
    };
    let bounded = pagination_rs::port::clamp_limit(limit)?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let base = "SELECT credit_ledger.id, credit_ledger.entry_type::text AS entry_type, credit_ledger.amount, credit_ledger.reason, \
                credit_ledger.created_at FROM credit_ledger WHERE credit_ledger.organization_id = $1::uuid";
    let order = " ORDER BY credit_ledger.created_at DESC, credit_ledger.id DESC";
    let rows = match before {
        None => sqlx::query(&format!("{base}{order} LIMIT $2")).bind(org).bind(bounded + 1).fetch_all(pool).await,
        Some((t, id)) => {
            sqlx::query(&format!("{base} AND (credit_ledger.created_at, credit_ledger.id) < ($2, $3::uuid){order} LIMIT $4"))
                .bind(org)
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
    let mut items = Vec::with_capacity(window.len());
    for r in window {
        let created: DateTime<Utc> = r.try_get("created_at").map_err(col)?;
        items.push(json!({
            "id": r.try_get::<uuid::Uuid, _>("id").map_err(col)?.to_string(),
            "entry_type": r.try_get::<String, _>("entry_type").map_err(col)?,
            "amount": r.try_get::<i64, _>("amount").map_err(col)?,
            "reason": r.try_get::<String, _>("reason").map_err(col)?,
            "created_at": iso(created),
        }));
    }
    let next_cursor = match window.last() {
        Some(last) if has_more => Value::String(cursor_for(
            last.try_get("created_at").map_err(col)?,
            last.try_get("id").map_err(col)?,
        )?),
        _ => Value::Null,
    };
    Ok(json!({ "items": items, "next_cursor": next_cursor }))
}
