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
/// `account._console_session`'s refusal of a key caller.
const KEY_CANNOT_EXPORT: &str = "Sign in to the console to export or delete your account";
/// `organization._KEY_CANNOT_SET_STANDARD`.
const KEY_CANNOT_SET_STANDARD: &str =
    "API keys cannot change the meshing standard. Sign in to the console to change it.";
/// `organization._KEY_CANNOT_SET_REPAIR`.
const KEY_CANNOT_SET_REPAIR: &str = "API keys cannot change the repair settings. Sign in to the console as the \
                                     organisation's owner to change them.";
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
    // a key caller is served as Python serves it: the same principal (the key's owner and organisation), and the
    // routes that refuse a key (`_console_session`, `_KEY_CANNOT_SET_*`) refuse it here, where the handler does
    if auth::left_to_python(req.headers()) {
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
    // `principal.credential is Credential.api_key`: the key path resolved (`_console_session`, the handlers' first step)
    let by_key = auth::key_presented(&headers);
    if route == "GET /api/v1/account/export" {
        if by_key {
            return respond(
                StatusCode::FORBIDDEN,
                &json!({ "detail": KEY_CANNOT_EXPORT }),
            );
        }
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
        (_, Some(_)) if by_key => Ok((
            StatusCode::FORBIDDEN,
            json!({ "detail": KEY_CANNOT_SET_REPAIR }),
        )),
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
    // the model's read of the row raising is Python's 500 after counting: a row whose read raises or may (or that the
    // peek cannot read) is Python's, decided before counting (the credential peeked: a key's use is stamped and
    // counted once, after counting, below)
    if v4_uuid(&job_id)
        && let Credential::Resolved(p) = auth::peek(req.headers()).await
        && !matches!(read_may_raise(kind, &p, &job_id).await, Ok(false))
    {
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
    let (where_, arg) = scope_of(table, &p);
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

/// `tenant_scope.scope(Model, owner_id, organization_id)`: the row's organisation when the caller names one, else its
/// owner; the condition (its argument is `$1`) and the argument.
fn scope_of(table: &str, p: &Principal) -> (String, String) {
    match uuid::Uuid::parse_str(&p.organization_id) {
        Ok(org) => (
            format!("{table}.organization_id = $1::uuid"),
            org.to_string(),
        ),
        Err(_) => (format!("{table}.owner_id = $1"), p.owner_id.clone()),
    }
}

/// How deep a stored JSONB document may nest for the ticket routes to answer here: `json.loads` in the model's read
/// raises near its recursion limit (thousands of levels, moving with the stack), so a deeper one is Python's.
const TICKET_DEPTH: usize = 1000;

/// Whether `json.loads` may raise on a stored JSONB text (Postgres writes every number in full, so `1e5000` is an
/// int of 5001 digits): a run of more than 4300 digits (`int`'s digit limit; strings and fractions counted too) or
/// nesting past `TICKET_DEPTH`. Loose on purpose: a row it names is handed to Python, which is always its answer.
fn may_raise(text: &str) -> bool {
    text.as_bytes()
        .split(|b| !b.is_ascii_digit())
        .any(|run| run.len() > 4300)
        || standard_reading::depth(text) > TICKET_DEPTH
}

/// SQL: the JSONB column `col`'s text when `may_raise` could hold for it (a run of 250 digits, or more than
/// `TICKET_DEPTH` brackets), else null.
fn risky(col: &str) -> String {
    format!(
        "CASE WHEN {col}::text ~ '[0-9]{{250}}' \
         OR octet_length({col}::text) - octet_length(translate({col}::text, '[{{', '')) > {TICKET_DEPTH} \
         THEN {col}::text END"
    )
}

/// Whether the model's read of the row a ticket is asked for (`JobRepository.get_for_owner`: the job with its
/// artifacts and geometry source; `SessionRepository.get_for_owner`: the session with its geometry source) raises
/// or may: a date it cannot hold, or a JSONB column `may_raise` names. False when the caller has no such row.
async fn read_may_raise(kind: Ticket, p: &Principal, id: &str) -> Result<bool, String> {
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    let (table, columns, dates) = match kind {
        Ticket::Job => (
            "simulation_jobs",
            vec!["final_result", "dispatch_payload"],
            super::trace_policy::job_dates_out(),
        ),
        Ticket::Chat => (
            "chat_sessions",
            vec![
                "messages",
                "intake_patches",
                "engine_params",
                "intake_gate",
                "user_notes",
                "attachments",
                "llm_metadata",
            ],
            format!(
                "({} OR {} OR {})",
                super::trace_policy::date_out("chat_sessions.created_at"),
                super::trace_policy::date_out("chat_sessions.updated_at"),
                super::trace_policy::source_dates_out("chat_sessions")
            ),
        ),
    };
    let (where_, arg) = scope_of(table, p);
    let texts: Vec<String> = columns
        .iter()
        .map(|c| risky(&format!("{table}.{c}")))
        .collect();
    let row = sqlx::query(&format!(
        "SELECT {dates} AS dates_out, {} FROM {table} WHERE {table}.id = $2::uuid AND {where_}",
        texts.join(", ")
    ))
    .bind(arg)
    .bind(id.to_lowercase())
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let Some(r) = row else {
        return Ok(false);
    };
    let col = |e: sqlx::Error| e.to_string();
    if r.try_get::<bool, _>("dates_out").map_err(col)? {
        return Ok(true);
    }
    for i in 1..=columns.len() {
        if r.try_get::<Option<String>, _>(i)
            .map_err(col)?
            .is_some_and(|t| may_raise(&t))
        {
            return Ok(true);
        }
    }
    Ok(false)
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
    // `RedisWsTicketStore`'s client: `async_client(socket_connect_timeout=1, socket_timeout=1)`
    let client = crate::redis_client::open_profile(crate::redis_client::async_timeouts(1, 1))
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
/// was read and has words shows the reader's own understanding (`MS.understood`), drawn before counting
/// (`page_lines`: in Rust when the model layer is installed, else, and for lines Rust does not draw exactly, by the
/// geometry service). Lines neither draws (no service, or it failed), lines whose drawing raises in Python, and lines
/// Python's response cannot encode (a lone surrogate) are Python's, decided before counting.
async fn meshing_standard(req: Request) -> Response {
    let mut drawn = None;
    // (peeked: a key's use is stamped and counted once, after counting, below)
    let peeked = match auth::peek(req.headers()).await {
        Credential::Resolved(p) => match own_organization(&p).await {
            Ok(Some(org)) => match standard_row(org).await {
                Ok(Some(row))
                    if was_read(row.1.as_ref()) && !py_compat::strip(&row.0).is_empty() =>
                {
                    match page_lines(&row.0, row.1.as_ref()).await {
                        Ok(Some(lines)) if !standard_reading::held_in(&lines.to_string()) => {
                            drawn = Some(lines);
                        }
                        _ => return to_python(req).await,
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
        Ok(Some(view)) => respond(StatusCode::OK, &view),
        // lines no longer drawn here: the organisation was joined after the read before counting
        Ok(None) => python_api::server_error("tenant_scope", "lines not drawn here"),
        Err(e) => python_api::server_error("tenant_scope", e),
    }
}

/// `meshing_standard_service.view_of` for a stored row: a read standard with words has the reader's own
/// understanding (`MS.understood`): `drawn` when the caller drew it, else drawn now (`page_lines`). None when the
/// lines are not drawn here (Python's to draw).
async fn standard_view(
    text: &str,
    reading: Option<&Value>,
    updated_by: &str,
    updated_at: chrono::DateTime<chrono::Utc>,
    shell: &str,
    shell_set: bool,
    drawn: Option<Value>,
) -> Result<Option<Value>, String> {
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
        (true, None) => match page_lines(text, reading).await? {
            Some(lines) => lines,
            None => return Ok(None),
        },
        (false, _) => json!([]),
    };
    let pick = pick_of(shell);
    Ok(Some(json!({
        "text": text,
        "lines": lines,
        "status": status,
        "shell_elements": if pick.is_empty() { "quads" } else { pick },
        "shell_elements_set": shell_set || pick == "triangles",
        "updated_by": if updated_by.is_empty() { Value::Null } else { json!(updated_by) },
        "updated_at": iso_utc(updated_at),
    })))
}

/// `MS.understood(text, reading)`: in Rust when the model layer is installed (units/standard_reading.rs), else by the
/// geometry service. None when they are not drawn here: lines only Python draws exactly (`drawn_by_python`: arguments
/// nested past what Rust draws, where Python's own drawing raises at a depth that moves with its stack, so not the
/// service's either; or holding U+10F800..U+10FFFF), no service, or a call of it that failed (Python draws them in
/// process, so a failure of the service is no answer of Python's). Err where the port says Python's drawing raises.
/// Lines holding a lone surrogate's stand-in are returned as they are: Python's response cannot encode them (its 500).
async fn page_lines(text: &str, reading: Option<&Value>) -> Result<Option<Value>, String> {
    if reading.is_some_and(standard_reading::drawn_by_python) {
        return Ok(None);
    }
    if crate::models::ready()
        && let Some(r) = reading
        && let standard_reading::Drawn::Lines(lines) = standard_reading::understood(text, r)?
    {
        return Ok(Some(lines));
    }
    if !crate::geometry::configured() {
        return Ok(None);
    }
    let args = json!({ "text": text, "reading": reading });
    match crate::geometry::call("standard_lines", &args).await {
        Ok(lines) => Ok(Some(lines)),
        Err(e) => {
            eprintln!("meshing standard: the geometry service drew no lines ({e})");
            Ok(None)
        }
    }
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

/// The most of a meshing-standard body read here; a longer one goes to Python whole (pydantic reads any length:
/// extra keys are ignored, a text past 24,000 characters is its 422).
const STANDARD_BODY_MOST: usize = 1024 * 1024;

/// The body, read whole, when it is at most `most` bytes; else the request as it came, for Python: the bytes read so
/// far, then the rest as it arrives (never held whole here).
async fn body_within(
    parts: axum::http::request::Parts,
    body: axum::body::Body,
    most: usize,
) -> Result<(axum::http::request::Parts, axum::body::Bytes), Box<Request>> {
    use futures_util::StreamExt;
    let mut stream = body.into_data_stream();
    let mut read = Vec::new();
    while let Some(chunk) = stream.next().await {
        match chunk {
            Ok(chunk) => {
                read.extend_from_slice(&chunk);
                if read.len() > most {
                    let head = futures_util::stream::iter([Ok::<_, axum::Error>(
                        axum::body::Bytes::from(read),
                    )]);
                    let whole = axum::body::Body::from_stream(head.chain(stream));
                    return Err(Box::new(Request::from_parts(parts, whole)));
                }
            }
            // the client broke off: Python reads what came, and so meets the same end
            Err(e) => {
                let head = futures_util::stream::iter([
                    Ok(axum::body::Bytes::from(read)),
                    Err::<axum::body::Bytes, _>(e),
                ]);
                return Err(Box::new(Request::from_parts(
                    parts,
                    axum::body::Body::from_stream(head),
                )));
            }
        }
    }
    Ok((parts, axum::body::Bytes::from(read)))
}

/// `PUT /api/v1/organization/meshing-standard` (`meshing_standard_service.save`). No words: Quads clears the
/// standard, Triangles keeps the switch with no words and no reading (audited as cleared). Words: the reading kept
/// with the same words, else read now by the builder model (units/standard_reading.rs on rust/model-inference); the
/// model is asked outside any transaction and its answer never decides whether the words are saved. Words are
/// Python's, decided before counting, when the model layer is not installed (Python reads them in process: a reading
/// asked of the geometry service could fail where Python's does not), and when they hold U+10F800..U+10FFFF (the
/// notes ports carry lone surrogates there); so is a body past `STANDARD_BODY_MOST` bytes, streamed to it. The page's
/// lines for a read standard (`MS.understood`) are drawn in Rust (standard-lines-rs), else by the geometry service;
/// when neither draws them (a reading nested past what Rust draws, or holding those characters, and no service or a
/// failed call) they are Python's: once the row is written, Python's own view of it (`python_view`). Lines holding a
/// lone surrogate from the model's answer are Python's 500 after the row and the audit line are written (its response
/// cannot encode them). The save runs to its end in a task of its own, as uvicorn runs Python's handler to its end
/// when the client goes.
async fn save_standard(req: Request) -> Response {
    let (parts, body) = req.into_parts();
    let (parts, bytes) = match body_within(parts, body, STANDARD_BODY_MOST).await {
        Ok(read) => read,
        Err(whole) => return to_python(*whole).await,
    };
    let Some((words, kind, set)) = standard_body(&parts.headers, &bytes) else {
        return to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    };
    if !words.is_empty()
        && (!crate::models::ready() || words.chars().any(|c| u32::from(c) >= 0x10_F800))
    {
        return to_python(Request::from_parts(parts, axum::body::Body::from(bytes))).await;
    }
    let client = parts
        .extensions
        .get::<axum::extract::ConnectInfo<std::net::SocketAddr>>()
        .map_or_else(|| "unknown".to_owned(), |c| c.0.ip().to_string());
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
    // `principal.credential is Credential.api_key`: the handler's first step, after the body was judged (a body
    // pydantic refuses, or words read only when the model layer is installed, went to Python above)
    if auth::key_presented(&headers) {
        return respond(
            StatusCode::FORBIDDEN,
            &json!({ "detail": KEY_CANNOT_SET_STANDARD }),
        );
    }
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
            .map(|_| (json!({ "text": "", "lines": [], "status": "empty", "shell_elements": "quads",
                             "shell_elements_set": false, "updated_by": null, "updated_at": null }), false))
        } else {
            // (a view from Python is its own answer, already encoded: no stand-in for a lone surrogate is in it, and a
            // character in U+10F800..U+10FFFF there is that character)
            match save_words(pool, org, &owner_id, &words, kind, chosen).await {
                Ok(Some(view)) => Ok((view, false)),
                Ok(None) => python_view(&headers, &client).await.map(|v| (v, true)),
                Err(e) => Err(e),
            }
        };
        if let Ok((view, _)) = &got {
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
        // a lone surrogate in the lines drawn here: Python's response cannot encode it
        Ok(Ok((view, false))) if standard_reading::held_in(&view.to_string()) => {
            python_api::server_error("tenant_scope", "lines holding a lone surrogate")
        }
        Ok(Ok((view, _))) => respond(StatusCode::OK, &view),
        Ok(Err(e)) => python_api::server_error("tenant_scope", e),
        Err(e) => python_api::server_error("tenant_scope", e.to_string()),
    }
}

/// The settings page's view of the standard just saved, from Python (`read_meshing_standard`: `view_of` of the same
/// row, which is what `save` answers with), for lines not drawn here. Python's middleware counts the read: that
/// count is given back in the buckets it is counted in (before Python counts it, see below), so the save stays counted
/// once. Python is sent the save's headers (none about the body or its encoding; one X-Forwarded-For: the save's, else
/// the caller's address `client`), so its `client_address` and `rate_limit::plan` name the save's buckets. Err for any
/// answer but 200 (Python's drawing raised: its 500 with no audit line).
async fn python_view(headers: &axum::http::HeaderMap, client: &str) -> Result<Value, String> {
    use axum::http::{HeaderValue, header};
    let original = python_api::original().ok_or("the original is not running")?;
    let mut get = Request::new(axum::body::Body::empty());
    *get.uri_mut() = axum::http::Uri::from_static("/api/v1/organization/meshing-standard");
    let sent = get.headers_mut();
    for (name, value) in headers {
        if ![
            header::CONTENT_TYPE,
            header::CONTENT_LENGTH,
            header::CONTENT_ENCODING,
            header::TRANSFER_ENCODING,
            header::ACCEPT_ENCODING,
            header::EXPECT,
        ]
        .contains(name)
            && name.as_str() != "x-forwarded-for"
        {
            sent.append(name.clone(), value.clone());
        }
    }
    // the save's own forwarded hops when it had them, else its socket's address: Python's `client_address` then names
    // the address the save was counted under
    let hops = headers
        .get("x-forwarded-for")
        .map_or_else(|| client.as_bytes().to_vec(), |v| v.as_bytes().to_vec());
    sent.insert(
        "x-forwarded-for",
        HeaderValue::from_bytes(&hops).map_err(|e| e.to_string())?,
    );
    // the read's count is given back before Python makes it, where the save's own count holds it (the save was just
    // counted in these buckets), so a save at its ceiling is not refused its view; a bucket with nothing to give back
    // (a minute that turned during the model's reading) is given back once Python has counted it
    let lent = crate::rate_limit::plan(&get);
    let taken = crate::rate_limit::take_back(lent.clone()).await;
    let answer = original::proxy(State(original), get).await;
    let status = answer.status();
    if status == StatusCode::BAD_GATEWAY {
        // the front door's own answer: Python counted nothing, so what was taken back is put back
        crate::rate_limit::put_back(&taken).await;
    } else {
        crate::rate_limit::refund_except(lent, &taken).await;
    }
    let body = axum::body::to_bytes(answer.into_body(), 64 * 1024 * 1024)
        .await
        .map_err(|e| e.to_string())?;
    if status != StatusCode::OK {
        return Err(format!("meshing standard: Python's view answered {status}"));
    }
    crate::stored_json::loads(&body)
        .ok_or_else(|| "meshing standard: Python's view unreadable".into())
}

/// The words saved with their reading (`standard_repo.put`), and the page's view of the row as saved (None when its
/// lines are not drawn here). No words (Triangles set): no reading. Words reach here only with the model layer
/// installed (`save_standard`).
async fn save_words(
    pool: &sqlx::PgPool,
    org: uuid::Uuid,
    owner_id: &str,
    words: &str,
    kind: &str,
    chosen: bool,
) -> Result<Option<Value>, String> {
    let reading = if words.is_empty() {
        Value::Null
    } else {
        // read here on rust/model-inference (units/standard_reading.rs)
        let row = standard_row(org).await?;
        let kept = row.as_ref().map(|r| (r.0.as_str(), r.1.as_ref()));
        standard_reading::reading(words, owner_id, kept).await?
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
