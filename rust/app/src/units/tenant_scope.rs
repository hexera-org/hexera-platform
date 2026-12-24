//! Glue from the front door to `tenant-scope-rs`: the organisation routes (`api/v1/organization.py`)
//! `GET /api/v1/organization`, `GET` and `PUT /api/v1/organization/repair-settings`
//! (`account_service.organization_view`, `application/repair_settings.py`), and the account export
//! `GET /api/v1/account/export` (`privacy_service.export_account`, in `account_export.rs`), and the
//! console's sign-in `POST /auth/session` (`api/auth.py`, in `auth_session.rs` over `firebase_token.rs`).

use std::collections::HashMap;

use axum::extract::{Request, State};
use axum::http::StatusCode;
use axum::response::Response;
use serde_json::{Value, json};
use sqlx::Row;

use crate::auth::{self, Credential, Principal};

#[path = "account_erasure.rs"]
mod account_erasure;
#[path = "account_export.rs"]
mod account_export;
#[path = "auth_session.rs"]
mod auth_session;
#[path = "export_columns.rs"]
mod export_columns;
#[path = "firebase_token.rs"]
mod firebase_token;
#[path = "standard_reading.rs"]
mod standard_reading;
use crate::original;
use crate::python_api::{self, json as respond};

const NO_ORGANISATION: &str = "No organisation to hold a meshing standard.";
const ADMIN_ROLE: &str = "owner";

async fn to_python(req: Request) -> Response {
    match python_api::original() {
        Some(o) => original::proxy(State(o), req).await,
        None => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": "the original is not running" }),
        ),
    }
}

pub async fn handle(route: &str, params: HashMap<String, String>, req: Request) -> Response {
    if route == "POST /auth/session" {
        // the console's sign-in seam: no credential dependency, its own gate
        return auth_session::handle(req).await;
    }
    if auth::needs_python(req.headers()) {
        return to_python(req).await;
    }
    if route == "PUT /api/v1/organization/meshing-standard" {
        // `MeshingStandardIn` is read by `standard_body` (a Literal switch the validator does not model)
        return save_standard(req).await;
    }
    // the routes with a body: `RepairSettingsIn`, `_TicketIn`, `_ChatTicketIn`, `confirm_email`
    let (v, req) = if route.starts_with("PUT") || route.starts_with("POST") {
        match crate::validation::values_for_owner(route, req, &params).await {
            Ok((req, v)) => (v, req),
            Err(answer) => return answer,
        }
    } else {
        (crate::validation::Values::default(), req)
    };
    if route == "POST /api/v1/account/erasure" {
        let confirm = v.str("confirm_email").unwrap_or_default().to_owned();
        return account_erasure::handle(req, confirm).await;
    }
    if route == "POST /api/v1/ws/ticket" || route == "POST /api/v1/ws/chat-ticket" {
        let (kind, field) = if route.ends_with("/chat-ticket") {
            (Ticket::Chat, "session_id")
        } else {
            (Ticket::Job, "job_id")
        };
        let id = v.str(field).unwrap_or_default().to_owned();
        return ws_ticket(req, kind, id).await;
    }
    if route == "GET /api/v1/organization/meshing-standard" {
        return meshing_standard(req).await;
    }
    let allowed = route
        .starts_with("PUT")
        .then(|| v.bool("auto_accept_repairs"));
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
            return python_api::server_error("tenant_scope", "unexpected credential");
        }
    };
    if route == "GET /api/v1/account/export" {
        return match account_export::export(&principal).await {
            Ok(res) => res,
            Err(e) => python_api::server_error("account_export", e),
        };
    }
    let got = match (route, allowed) {
        ("GET /api/v1/organization", _) => {
            organization(&principal).await.map(|b| (StatusCode::OK, b))
        }
        (_, None) => repair_view(&principal).await.map(|v| match v {
            Some(b) => (StatusCode::OK, b),
            None => (StatusCode::NOT_FOUND, json!({ "detail": NO_ORGANISATION })),
        }),
        (_, Some(allowed)) => save_repair(&principal, allowed).await,
    };
    match got {
        Ok((status, body)) => respond(status, &body),
        Err(e) => python_api::server_error("tenant_scope", e),
    }
}

struct View {
    /// (id, name, slug, repair_auto_accept_allowed) when the caller belongs to the organisation.
    organization: Option<(String, Option<String>, Option<String>, bool)>,
    /// (email, name, role)
    members: Vec<(String, String, String)>,
}

/// `account_service.organization_view`.
async fn view(p: &Principal) -> Result<View, String> {
    let degraded = || View {
        organization: None,
        members: vec![(p.owner_id.clone(), p.owner_id.clone(), ADMIN_ROLE.into())],
    };
    let parsed = tenant_scope_rs::port::parsed_organization_id(p.organization_id.clone())?;
    let Some(parsed) = parsed.and_then(|v| {
        v["$uuid"]
            .as_str()
            .and_then(|s| uuid::Uuid::parse_str(s).ok())
    }) else {
        return Ok(degraded());
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let own: Option<(uuid::Uuid,)> = sqlx::query_as(
        "SELECT memberships.organization_id FROM memberships JOIN users ON users.id = memberships.user_id \
         WHERE users.email = lower($1) ORDER BY memberships.created_at ASC LIMIT 1",
    )
    .bind(p.owner_id.trim())
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    if own.map(|(o,)| o) != Some(parsed) {
        return Ok(degraded());
    }
    let row = sqlx::query(
        "SELECT id, name, slug, repair_auto_accept_allowed FROM organizations WHERE id = $1",
    )
    .bind(parsed)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    let organization = match row {
        Some(r) => Some((
            r.try_get::<uuid::Uuid, _>("id").map_err(col)?.to_string(),
            r.try_get::<Option<String>, _>("name").map_err(col)?,
            r.try_get::<Option<String>, _>("slug").map_err(col)?,
            r.try_get::<Option<bool>, _>("repair_auto_accept_allowed")
                .map_err(col)?
                .unwrap_or(false),
        )),
        None => None,
    };
    let rows = sqlx::query(
        "SELECT users.email, users.name, memberships.role::text AS role FROM users JOIN memberships ON memberships.user_id = users.id \
         WHERE memberships.organization_id = $1::uuid ORDER BY memberships.created_at ASC",
    )
    .bind(parsed)
    .fetch_all(pool)
    .await
    .map_err(|e| e.to_string())?;
    let mut members = Vec::with_capacity(rows.len());
    for r in rows {
        let email: String = r.try_get("email").map_err(col)?;
        let name: Option<String> = r.try_get("name").map_err(col)?;
        let name = name
            .filter(|n| !n.is_empty())
            .unwrap_or_else(|| email.clone());
        members.push((email, name, r.try_get::<String, _>("role").map_err(col)?));
    }
    Ok(View {
        organization,
        members,
    })
}

/// `read_organization`.
async fn organization(p: &Principal) -> Result<Value, String> {
    let v = view(p).await?;
    let organization = v.organization.map_or(
        Value::Null,
        |(id, name, slug, _)| json!({ "id": id, "name": name, "slug": slug }),
    );
    let members: Vec<Value> = v
        .members
        .into_iter()
        .map(|(email, name, role)| json!({ "email": email, "name": name, "role": role }))
        .collect();
    Ok(json!({ "organization": organization, "members": members }))
}

/// `repair_settings.view`.
async fn repair_view(p: &Principal) -> Result<Option<Value>, String> {
    let v = view(p).await?;
    let Some((_, _, _, allowed)) = v.organization else {
        return Ok(None);
    };
    let owner = p.owner_id.to_lowercase();
    let role = v
        .members
        .iter()
        .find(|(email, _, _)| email.to_lowercase() == owner)
        .map_or("", |(_, _, r)| r.as_str());
    Ok(Some(
        json!({ "auto_accept_repairs": allowed, "can_change": role == ADMIN_ROLE }),
    ))
}

/// `save_repair_settings` (`repair_settings.set_bypass_allowed`, then the audit line).
async fn save_repair(p: &Principal, allowed: bool) -> Result<(StatusCode, Value), String> {
    let Some(current) = repair_view(p).await? else {
        return Ok((StatusCode::NOT_FOUND, json!({ "detail": NO_ORGANISATION })));
    };
    if current["can_change"] != json!(true) {
        return Ok((
            StatusCode::FORBIDDEN,
            json!({ "detail": "only the organisation's owner can change its repair settings" }),
        ));
    }
    let org = uuid::Uuid::parse_str(&p.organization_id).map_err(|e| e.to_string())?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    sqlx::query(
        "UPDATE organizations SET repair_auto_accept_allowed=$1 WHERE organizations.id = $2",
    )
    .bind(allowed)
    .bind(org)
    .execute(pool)
    .await
    .map_err(|e| e.to_string())?;
    crate::audit::record_with(
        "repair_settings.saved",
        "console",
        &p.organization_id,
        "",
        &json!({ "auto_accept_repairs": allowed }),
    );
    Ok((
        StatusCode::OK,
        json!({ "auto_accept_repairs": allowed, "can_change": current["can_change"] }),
    ))
}

/// `_UUID_RE` (version-4 UUID, any letter case) without the trailing newline Python's `$` also lets
/// through: such an id is Python's to answer.
fn v4_uuid(s: &str) -> bool {
    let b = s.as_bytes();
    let hex = |i: usize| b[i].is_ascii_hexdigit();
    b.len() == 36
        && [8, 13, 18, 23].iter().all(|&i| b[i] == b'-')
        && (0..36).filter(|i| ![8, 13, 18, 23].contains(i)).all(hex)
        && b[14] == b'4'
        && matches!(b[19].to_ascii_lowercase(), b'8' | b'9' | b'a' | b'b')
}

/// What a live-updates ticket is for.
#[derive(Clone, Copy, PartialEq)]
enum Ticket {
    /// `issue_ws_ticket`: one job's stream.
    Job,
    /// `issue_chat_ticket`: one conversation's chat pushes (`contracts/chat_push`), scoped
    /// `chat:<session>` so it never opens a job's stream. The API runtime always binds the push
    /// (`runtime/composition.py`), so its "not available here" refusal is not reached.
    Chat,
}

/// `POST /api/v1/ws/ticket` and `/ws/chat-ticket` (`api/v1/ws.py`): a one-use, 30-second ticket,
/// stored as `adapters/ws_ticket/redis.py` stores it.
async fn ws_ticket(req: Request, kind: Ticket, job_id: String) -> Response {
    let (field, table, missing, unavailable) = match kind {
        Ticket::Job => (
            "job_id",
            "simulation_jobs",
            "Job not found or access denied",
            "Live updates are temporarily unavailable - please retry shortly.",
        ),
        Ticket::Chat => (
            "session_id",
            "chat_sessions",
            "Session not found or access denied",
            "Live updates are temporarily unavailable.",
        ),
    };
    // a trailing newline passes `v4_uuid`'s pattern in Python (`$`): left to it
    if job_id.ends_with('\n') {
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
        Credential::Proxy => {
            return python_api::server_error("tenant_scope", "unexpected credential");
        }
    };
    if !v4_uuid(&job_id) {
        return respond(
            StatusCode::UNPROCESSABLE_ENTITY,
            &json!({ "detail": format!("Invalid {field} format") }),
        );
    }
    let Some(pool) = crate::db::pool() else {
        return python_api::server_error("tenant_scope", "database settings unreadable");
    };
    let (where_, arg) = match uuid::Uuid::parse_str(&p.organization_id) {
        Ok(org) => (
            format!("{table}.organization_id = $1::uuid"),
            org.to_string(),
        ),
        Err(_) => (format!("{table}.owner_id = $1"), p.owner_id.clone()),
    };
    let found: Result<Option<(uuid::Uuid,)>, _> = sqlx::query_as(&format!(
        "SELECT {table}.id FROM {table} WHERE {table}.id = $2::uuid AND {where_}"
    ))
    .bind(arg)
    .bind(job_id.to_lowercase())
    .fetch_optional(pool)
    .await;
    match found {
        Ok(Some(_)) => {}
        Ok(None) => {
            return respond(StatusCode::NOT_FOUND, &json!({ "detail": missing }));
        }
        Err(e) => {
            return python_api::server_error("tenant_scope", e);
        }
    }
    let scope = match kind {
        Ticket::Job => job_id,
        Ticket::Chat => format!("chat:{job_id}"),
    };
    match issue_ticket(&p.owner_id, &scope).await {
        Ok(ticket) => respond(
            StatusCode::OK,
            &json!({ "ticket": ticket, "expires_in_seconds": 30 }),
        ),
        Err(_) => respond(
            StatusCode::SERVICE_UNAVAILABLE,
            &json!({ "detail": unavailable }),
        ),
    }
}

/// `RedisWsTicketStore.issue`: `secrets.token_urlsafe(32)` under `<prefix>wsticket:<ticket>`, value
/// `owner\0job`, expiring after 30 seconds.
async fn issue_ticket(owner_id: &str, job_id: &str) -> Result<String, String> {
    let mut raw = [0u8; 32];
    getrandom::fill(&mut raw).map_err(|e| e.to_string())?;
    const A: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_";
    let mut ticket = String::new();
    for chunk in raw.chunks(3) {
        let n = chunk
            .iter()
            .enumerate()
            .fold(0u32, |n, (i, &b)| n | u32::from(b) << (16 - 8 * i));
        for i in 0..=chunk.len() {
            ticket.push(char::from(A[(n >> (18 - 6 * i) & 63) as usize]));
        }
    }
    let prefix = crate::python_api::optional_env("REDIS_KEY_PREFIX", "");
    let client = redis::Client::open(crate::python_api::optional_env(
        "REDIS_URL",
        "redis://localhost:6379/0",
    ))
    .map_err(|e| e.to_string())?;
    let mut conn = client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())?;
    let _: () = redis::cmd("SET")
        .arg(format!("{prefix}wsticket:{ticket}"))
        .arg(format!("{owner_id}\0{job_id}"))
        .arg("EX")
        .arg(30)
        .query_async(&mut conn)
        .await
        .map_err(|e| e.to_string())?;
    Ok(ticket)
}

/// The standard's row: (text, reading, updated_by, updated_at, shell_elements, shell_elements_set).
type StandardRow = (
    String,
    Option<Value>,
    String,
    chrono::DateTime<chrono::Utc>,
    String,
    bool,
);

/// `meshing_standard_service._own`: the caller's organisation when they belong to it.
async fn own_organization(p: &Principal) -> Result<Option<uuid::Uuid>, String> {
    let parsed = tenant_scope_rs::port::parsed_organization_id(p.organization_id.clone())?
        .and_then(|v| {
            v["$uuid"]
                .as_str()
                .and_then(|s| uuid::Uuid::parse_str(s).ok())
        });
    let Some(parsed) = parsed.filter(|_| !p.owner_id.is_empty()) else {
        return Ok(None);
    };
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let own: Option<(uuid::Uuid,)> = sqlx::query_as(
        "SELECT memberships.organization_id FROM memberships JOIN users ON users.id = memberships.user_id \
         WHERE users.email = lower($1) ORDER BY memberships.created_at ASC LIMIT 1",
    )
    .bind(py_compat::strip(&p.owner_id))
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    Ok((own.map(|(o,)| o) == Some(parsed)).then_some(parsed))
}

async fn standard_row(org: uuid::Uuid) -> Result<Option<StandardRow>, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let row = sqlx::query(
        "SELECT text, reading, updated_by, updated_at, shell_elements, shell_elements_set \
         FROM organization_meshing_standards WHERE organization_id = $1",
    )
    .bind(org)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let col = |e: sqlx::Error| e.to_string();
    row.map(|r| {
        Ok((
            r.try_get("text").map_err(col)?,
            r.try_get("reading").map_err(col)?,
            r.try_get("updated_by").map_err(col)?,
            r.try_get("updated_at").map_err(col)?,
            r.try_get("shell_elements").map_err(col)?,
            r.try_get("shell_elements_set").map_err(col)?,
        ))
    })
    .transpose()
}

/// `view_of`'s `read`: the reading holds the reader's arguments.
fn was_read(reading: Option<&Value>) -> bool {
    matches!(reading, Some(Value::Object(m)) if m.get("arguments").is_some_and(Value::is_string))
}

/// `engines/meshing_standard.pick_of`.
fn pick_of(value: &str) -> &'static str {
    match py_compat::strip(value).to_lowercase().as_str() {
        "quads" => "quads",
        "triangles" => "triangles",
        _ => "",
    }
}

/// `GET /api/v1/organization/meshing-standard` (`meshing_standard_service.view`). A standard that
/// was read and has words shows the reader's own understanding (`MS.understood`), drawn before counting: in Rust
/// when the model layer is installed (units/standard_reading.rs), else by the geometry service. Lines Rust does not
/// draw exactly, and lines Python's response cannot encode (a lone surrogate), are Python's, as is a read standard
/// with words and neither the model layer nor the service; decided before counting.
async fn meshing_standard(req: Request) -> Response {
    let mut drawn = None;
    let peeked = match auth::resolve(req.headers()).await {
        Credential::Resolved(p) => match own_organization(&p).await {
            Ok(Some(org)) => match standard_row(org).await {
                Ok(Some(row))
                    if was_read(row.1.as_ref()) && !py_compat::strip(&row.0).is_empty() =>
                {
                    if crate::models::ready() {
                        match row
                            .1
                            .as_ref()
                            .map(|r| standard_reading::understood(&row.0, r))
                        {
                            Some(Ok(standard_reading::Drawn::Lines(lines)))
                                if !standard_reading::held_in(&lines.to_string()) =>
                            {
                                drawn = Some(lines);
                            }
                            _ => return to_python(req).await,
                        }
                    } else if !crate::geometry::configured() {
                        return to_python(req).await;
                    }
                    Some(Some(row))
                }
                Ok(row) => Some(row),
                Err(_) => return to_python(req).await,
            },
            Ok(None) => None,
            Err(_) => return to_python(req).await,
        },
        _ => None,
    };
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
            return python_api::server_error("tenant_scope", "unexpected credential");
        }
    };
    let row = match peeked {
        Some(row) => row,
        // the read decided before counting found no organisation of the caller's
        None => match own_organization(&principal).await {
            Ok(None) => {
                return respond(StatusCode::NOT_FOUND, &json!({ "detail": NO_ORGANISATION }));
            }
            Ok(Some(org)) => match standard_row(org).await {
                Ok(r) => r,
                Err(e) => return python_api::server_error("tenant_scope", e),
            },
            Err(e) => return python_api::server_error("tenant_scope", e),
        },
    };
    let Some((text, reading, updated_by, updated_at, shell, shell_set)) = row else {
        return respond(
            StatusCode::OK,
            &json!({ "text": "", "lines": [], "status": "empty", "shell_elements": "quads",
                     "shell_elements_set": false, "updated_by": null, "updated_at": null }),
        );
    };
    match standard_view(
        &text,
        reading.as_ref(),
        &updated_by,
        updated_at,
        &shell,
        shell_set,
        drawn,
    )
    .await
    {
        Ok(view) => respond(StatusCode::OK, &view),
        Err(e) => python_api::server_error("tenant_scope", e),
    }
}

/// `meshing_standard_service.view_of` for a stored row: a read standard with words has the reader's own
/// understanding (`MS.understood`): `drawn` when the caller drew it, else drawn now (`page_lines`).
async fn standard_view(
    text: &str,
    reading: Option<&Value>,
    updated_by: &str,
    updated_at: chrono::DateTime<chrono::Utc>,
    shell: &str,
    shell_set: bool,
    drawn: Option<Value>,
) -> Result<Value, String> {
    let read = was_read(reading);
    let words = !py_compat::strip(text).is_empty();
    let status = if !words {
        "empty"
    } else if read {
        "read"
    } else {
        "unread"
    };
    let lines = match (read && words, drawn) {
        (true, Some(lines)) => lines,
        (true, None) => page_lines(text, reading).await?,
        (false, _) => json!([]),
    };
    let pick = pick_of(shell);
    Ok(json!({
        "text": text,
        "lines": lines,
        "status": status,
        "shell_elements": if pick.is_empty() { "quads" } else { pick },
        "shell_elements_set": shell_set || pick == "triangles",
        "updated_by": if updated_by.is_empty() { Value::Null } else { json!(updated_by) },
        "updated_at": iso_utc(updated_at),
    }))
}

/// `MS.understood(text, reading)`: in Rust when the model layer is installed (units/standard_reading.rs), else, and
/// for lines Rust does not draw exactly, by the geometry service (an error without one: only a save reaches here
/// then, its reading made in Rust, and Python would have drawn them). Lines holding a lone surrogate's stand-in
/// are returned as they are: the save answers Python's 500 for them.
async fn page_lines(text: &str, reading: Option<&Value>) -> Result<Value, String> {
    if crate::models::ready() {
        if let Some(r) = reading
            && let standard_reading::Drawn::Lines(lines) = standard_reading::understood(text, r)?
        {
            return Ok(lines);
        }
        if !crate::geometry::configured() {
            return Err(
                "meshing standard: lines Rust does not draw exactly, and no geometry service"
                    .into(),
            );
        }
    }
    let args = json!({ "text": text, "reading": reading });
    Ok(crate::geometry::call("standard_lines", &args).await?)
}

/// `datetime.isoformat()` of a UTC timestamp as Postgres hands it back (microseconds only when there are any).
fn iso_utc(at: chrono::DateTime<chrono::Utc>) -> String {
    if at.timestamp_subsec_micros() == 0 {
        at.format("%Y-%m-%dT%H:%M:%S+00:00").to_string()
    } else {
        at.format("%Y-%m-%dT%H:%M:%S%.6f+00:00").to_string()
    }
}

/// `MeshingStandardIn` as pydantic reads it: `Some((words, kind, set))` when the text is absent or a string
/// of at most 24,000 characters (`words` as `save` keeps them: `replace("\r\n", "\n").strip()`), the switch
/// "quads" or "triangles" (or absent) and its flag a boolean (or absent). Any other body is pydantic's to judge:
/// Python answers those.
fn standard_body(
    headers: &axum::http::HeaderMap,
    body: &[u8],
) -> Option<(String, &'static str, bool)> {
    let json_body = headers
        .get("content-type")
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| {
            v.split(';')
                .next()
                .is_some_and(|t| t.trim().eq_ignore_ascii_case("application/json"))
        });
    let Value::Object(m) = json_body
        .then(|| serde_json::from_slice::<Value>(body).ok())
        .flatten()?
    else {
        return None;
    };
    let text = match m.get("text") {
        None => String::new(),
        Some(Value::String(s)) if s.chars().count() <= 24_000 => {
            py_compat::strip(&s.replace("\r\n", "\n")).to_owned()
        }
        Some(_) => return None,
    };
    let kind = match m.get("shell_elements") {
        None => "quads",
        Some(Value::String(s)) if s == "quads" => "quads",
        Some(Value::String(s)) if s == "triangles" => "triangles",
        Some(_) => return None,
    };
    let set = match m.get("shell_elements_set") {
        None => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => return None,
    };
    Some((text, kind, set))
}

/// `PUT /api/v1/organization/meshing-standard` (`meshing_standard_service.save`). No words: Quads clears the
/// standard, Triangles keeps the switch with no words and no reading (audited as cleared). Words: the reading kept
/// with the same words, else read now by the builder model (units/standard_reading.rs on rust/model-inference; the
/// geometry service's own reading when the model layer is not installed); the model is asked outside any
/// transaction and its answer never decides whether the words are saved. The page's lines for a read standard
/// (`MS.understood`) are drawn in Rust too when the model layer is installed (standard-lines-rs), else by the
/// geometry service: with neither, words are Python's, and so are words holding U+10F800..U+10FFFF (the notes ports
/// carry lone surrogates there). Lines holding a lone surrogate from the model's answer are Python's 500 after the
/// row and the audit line are written (its response cannot encode them). The save runs to its end in a task of its
/// own, as uvicorn runs Python's handler to its end when the client goes.
async fn save_standard(req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let Ok(bytes) = axum::body::to_bytes(body, 1024 * 1024).await else {
        return respond(
            StatusCode::PAYLOAD_TOO_LARGE,
            &json!({ "detail": "body too large" }),
        );
    };
    let Some((words, kind, set)) = standard_body(&parts.headers, &bytes) else {
        return to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    };
    if !words.is_empty()
        && ((!crate::models::ready() && !crate::geometry::configured())
            || words.chars().any(|c| u32::from(c) >= 0x10_F800))
    {
        return to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    }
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
            return python_api::server_error("tenant_scope", "unexpected credential");
        }
    };
    let org = match own_organization(&p).await {
        Ok(Some(org)) => org,
        Ok(None) => {
            return python_api::json_dumps(
                StatusCode::NOT_FOUND,
                &json!({ "detail": NO_ORGANISATION }),
            );
        }
        Err(e) => return python_api::server_error("tenant_scope", e),
    };
    let Some(pool) = crate::db::pool() else {
        return python_api::server_error("tenant_scope", "database settings unreadable");
    };
    // STD-4: the switch counts as the user's when they set it (Triangles can only be set)
    let chosen = set || kind == "triangles";
    let (owner_id, organization_id) = (p.owner_id.clone(), p.organization_id.clone());
    let task = tokio::spawn(async move {
        let got = if words.is_empty() && kind == "quads" {
            sqlx::query("DELETE FROM organization_meshing_standards WHERE organization_meshing_standards.organization_id = $1")
            .bind(org)
            .execute(pool)
            .await
            .map_err(|e| e.to_string())
            .map(|_| json!({ "text": "", "lines": [], "status": "empty", "shell_elements": "quads",
                             "shell_elements_set": false, "updated_by": null, "updated_at": null }))
        } else {
            save_words(pool, org, &owner_id, &words, kind, chosen).await
        };
        if let Ok(view) = &got {
            let saved = view["status"] != "empty";
            crate::audit::record_with(
                if saved {
                    "meshing_standard.saved"
                } else {
                    "meshing_standard.cleared"
                },
                "console",
                &organization_id,
                "",
                &json!({ "chars": words.chars().count(), "read": view["status"] == "read",
                         "shell_elements": view["shell_elements"] }),
            );
        }
        got
    });
    match task.await {
        // a lone surrogate in the lines: Python's response cannot encode it
        Ok(Ok(view)) if standard_reading::held_in(&view.to_string()) => {
            python_api::server_error("tenant_scope", "lines holding a lone surrogate")
        }
        Ok(Ok(view)) => respond(StatusCode::OK, &view),
        Ok(Err(e)) => python_api::server_error("tenant_scope", e),
        Err(e) => python_api::server_error("tenant_scope", e.to_string()),
    }
}

/// The words saved with their reading (`standard_repo.put`), and the page's view of the row as saved. No words
/// (Triangles set): no reading.
async fn save_words(
    pool: &sqlx::PgPool,
    org: uuid::Uuid,
    owner_id: &str,
    words: &str,
    kind: &str,
    chosen: bool,
) -> Result<Value, String> {
    let reading = if words.is_empty() {
        Value::Null
    } else {
        let row = standard_row(org).await?;
        if crate::models::ready() {
            // read here on rust/model-inference (units/standard_reading.rs)
            let kept = row.as_ref().map(|r| (r.0.as_str(), r.1.as_ref()));
            standard_reading::reading(words, owner_id, kept).await?
        } else {
            let args = json!({ "text": words, "user_id": owner_id,
                               "row_text": row.as_ref().map(|r| r.0.clone()),
                               "row_reading": row.and_then(|r| r.1) });
            crate::geometry::call("standard_reading", &args).await?
        }
    };
    let updated_by: String = owner_id.chars().take(320).collect();
    let (text, saved, by, at, shell, shell_set) = sqlx::query_as::<
        _,
        (String, Option<Value>, String, chrono::DateTime<chrono::Utc>, String, bool),
    >(
        "INSERT INTO organization_meshing_standards (organization_id, text, reading, updated_by, shell_elements, shell_elements_set) \
         VALUES ($1, $2, $3, $4, $5, $6) \
         ON CONFLICT (organization_id) DO UPDATE SET text = excluded.text, reading = excluded.reading, \
         shell_elements = excluded.shell_elements, shell_elements_set = excluded.shell_elements_set, \
         updated_by = excluded.updated_by, updated_at = now() \
         RETURNING text, reading, updated_by, updated_at, shell_elements, shell_elements_set",
    )
    .bind(org)
    .bind(words)
    .bind(sqlx::types::Json(&reading))
    .bind(&updated_by)
    .bind(kind)
    .bind(chosen)
    .fetch_one(pool)
    .await
    .map_err(|e| e.to_string())?;
    standard_view(&text, saved.as_ref(), &by, at, &shell, shell_set, None).await
}
