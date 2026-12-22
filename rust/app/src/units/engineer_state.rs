//! `POST /api/v1/chat/engineer/{session_id}/stop` (api/v1/chat.engineer_stop, application/chat_extras.request_stop):
//! the talk turn running now ends before Opus's next call. The turn to stop is the worker's running one, else the
//! newest message's turn being answered and any turn nobody typed that has not ended (engineer-state-rs,
//! chat-extras-view-rs); the ask is `extras/stop.json` in the conversation's engineer folder, read by the worker
//! between its calls. `GET .../engineer/{session_id}/{key}` stays Python's: it draws the live card and the brief.

use std::collections::HashMap;

use axum::extract::Request;
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Map, Value, json};

use super::projects::{to_python, unreachable_proxy};
use crate::auth::{self, Credential};
use crate::python_api::{self, json as respond};
use crate::stored_json;

const STOP_FAILED: &str = "Opus could not be stopped just now. Please try Stop again.";

pub async fn handle(_route: &str, params: HashMap<String, String>, req: Request) -> Response {
    // the `uuid.UUID` path parameter, read as FastAPI reads it before the handler runs
    let params = match crate::validation::path_uuids(&params, &["session_id"]) {
        Ok(canonical) => canonical,
        Err(_) if auth::needs_python(req.headers()) => return to_python(req).await,
        Err(items) => return crate::validation::refused_for_owner(req, items).await,
    };
    let Some(sid) = params
        .get("session_id")
        .and_then(|s| uuid::Uuid::parse_str(s).ok())
    else {
        return to_python(req).await;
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
    let p = match auth::resolve(&headers).await {
        Credential::Resolved(p) => p,
        Credential::Refused(res) => return res,
        Credential::Proxy => unreachable_proxy(),
    };
    match owned(&p, sid).await {
        Ok(true) => {}
        Ok(false) => {
            return respond(
                StatusCode::NOT_FOUND,
                &json!({ "detail": "Session not found" }),
            );
        }
        Err(e) => return python_api::server_error("engineer_state", e),
    }
    match request_stop(&sid.hyphenated().to_string()).await {
        Ok(stopping) => respond(StatusCode::OK, &json!({ "ok": true, "stopping": stopping })),
        Err(e) => {
            eprintln!("engineer stop: not asked - session={sid}: {e}");
            respond(
                StatusCode::SERVICE_UNAVAILABLE,
                &json!({ "detail": STOP_FAILED }),
            )
        }
    }
}

/// `SessionRepository.get_for_owner`: the caller's own session (its tenant's scope).
async fn owned(p: &auth::Principal, sid: uuid::Uuid) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (where_, arg) = super::projects::scope("chat_sessions", p);
    sqlx::query(&format!(
        "SELECT chat_sessions.id FROM chat_sessions WHERE chat_sessions.id = $2 AND {where_}"
    ))
    .bind(arg)
    .bind(sid)
    .fetch_optional(pool)
    .await
    .map(|row| row.is_some())
    .map_err(|e| e.to_string())
}

/// `artifact_keys.engineer_chat_key`: the engineer's chat state for one conversation.
fn key(sid: &str, name: &str) -> String {
    format!("sessions/{sid}/engineer/{name}")
}

/// `json.loads` of a stored object, none when it is not there or not JSON (`chat_extras._read`).
async fn read(sid: &str, name: &str) -> Option<Value> {
    let raw = crate::storage::get_bytes(&key(sid, name)).await.ok()?;
    stored_json::loads(&raw)
}

/// `engineer_chat._read_json`: the stored object when it is a dict.
async fn read_dict(sid: &str, name: &str) -> Option<Value> {
    read(sid, name)
        .await
        .filter(|v| stored_json::dict(v).is_some())
}

/// A string holding half of a surrogate pair (`$utf16` from the store, `$codepoints` from a port).
fn half_pair(v: &Value) -> bool {
    v.as_object().is_some_and(|m| {
        m.len() == 1 && (m.contains_key("$utf16") || m.contains_key("$codepoints"))
    })
}

/// `str(v)` of a stored value; none for text holding half of a surrogate pair, which no object key can hold (the
/// store's read of such a name fails, and `_read` answers None).
fn text(v: &Value) -> Result<Option<String>, String> {
    if half_pair(v) {
        return Ok(None);
    }
    turn_rs::port::py_str(v).map(Some)
}

/// `str(v or "")`.
fn text_or_empty(v: Option<&Value>) -> Result<Option<String>, String> {
    match v.filter(|v| vocabulary_rs::port::truthy(v)) {
        Some(v) => text(v),
        None => Ok(Some(String::new())),
    }
}

/// A port's `$codepoints` text as the store's `$utf16` (what `stored_json::dumps` writes as `json.dumps` does).
fn as_utf16(v: Value) -> Value {
    match v {
        Value::Object(m) if m.len() == 1 && m.contains_key("$codepoints") => {
            let mut units: Vec<u32> = Vec::new();
            for cp in m["$codepoints"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_u64)
            {
                match u32::try_from(cp) {
                    Ok(c) if c > 0xFFFF => {
                        let c = c - 0x1_0000;
                        units.extend([0xD800 + (c >> 10), 0xDC00 + (c & 0x3FF)]);
                    }
                    Ok(c) => units.push(c),
                    Err(_) => {}
                }
            }
            json!({ "$utf16": units })
        }
        Value::Array(items) => Value::Array(items.into_iter().map(as_utf16).collect()),
        other => other,
    }
}

/// `engineer_chat.owed`: the newest message's pointer with its slot read in, and the plan the conversation holds.
async fn owed(sid: &str) -> Result<Value, String> {
    let Some(pointer) = read_dict(sid, "owed.json").await else {
        return Ok(Value::Null);
    };
    let at = text_or_empty(stored_json::dict(&pointer).and_then(|p| p.get("key")))?;
    let own = match at.as_deref() {
        Some(at) if !at.is_empty() => read_dict(sid, &format!("reply/{at}.json")).await,
        _ => None,
    };
    let plan = read_dict(sid, "plan.json")
        .await
        .unwrap_or_else(|| json!({}));
    engineer_state_rs::port::latest_of(pointer, own, plan)
}

/// `chat_extras._unasked_rows`: every turn nobody typed, its slot with its key.
async fn unasked_rows(sid: &str) -> Result<Value, String> {
    let mut rows = Vec::new();
    let Some(Value::Array(keys)) = read(sid, "extras/unasked.json").await else {
        return Ok(json!(rows));
    };
    for k in keys {
        let Some(k) = text(&k)? else {
            continue; // (a name no object key can hold: `unasked` reads None)
        };
        if k.is_empty() {
            continue; // (`unasked(sid, "")` is None)
        }
        if let Some(Value::Object(got)) = read_dict(sid, &format!("extras/unasked-{k}.json")).await
        {
            let mut row: Map<String, Value> = got;
            row.insert("key".into(), json!(k));
            rows.push(Value::Object(row));
        }
    }
    Ok(json!(rows))
}

/// `chat_extras.request_stop`: whether a turn was running to stop; the ask kept for the worker.
async fn request_stop(sid: &str) -> Result<bool, String> {
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|e| e.to_string())?
        .as_secs_f64();
    let line = engineer_state_rs::port::turns_of(read_dict(sid, "turns.json").await)?;
    let running = engineer_state_rs::port::running_key_of(line, now)?;
    let mut keys = Vec::new();
    if vocabulary_rs::port::truthy(&running) {
        keys.push(running);
    } else {
        let got = chat_extras_view_rs::port::stop_keys(owed(sid).await?, unasked_rows(sid).await?)?;
        keys.extend(got.as_array().cloned().unwrap_or_default());
    }
    if keys.is_empty() {
        return Ok(false);
    }
    let at = (now * 1000.0).round() / 1000.0; // round(time.time(), 3)
    let body = stored_json::dumps(&json!({ "keys": as_utf16(Value::Array(keys)), "at": at }));
    crate::storage::put_bytes(
        &key(sid, "extras/stop.json"),
        body.into_bytes(),
        "application/json",
    )
    .await?;
    Ok(true)
}
