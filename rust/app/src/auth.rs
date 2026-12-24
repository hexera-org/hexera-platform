//! Who is calling: `api/security.py` `resolve_principal`, for header credentials (`X-User-Id`,
//! `X-User-Sig`, `X-API-Key`) and for a bearer API key (`Authorization: Bearer hx_live_...`:
//! `_principal_from_key`, `api_key_service.authenticate` with its `last_used_at` stamp, and
//! `_enforce_plan_rate`).
//!
//! A unit serves key callers once it decides with `left_to_python` instead of `needs_python`
//! (which still hands every bearer credential to Python, for the units that have not been read for
//! key callers yet), and reads the credential once, after counting, with `resolve` (a read made
//! before counting, or a second read, is `peek`: no stamp, no plan count). A unit that may hand the
//! request to Python after it resolved the credential reads it with `resolve_counted` and, before it
//! hands over, gives back what it counted (`give_back`): Python counts the request again, and the
//! original counts each request once. The last-used stamp needs no giving back: Python stamps at
//! most once a minute (`LAST_USED_RESOLUTION_SECONDS`), so its own stamp after Rust's, milliseconds
//! later, is the no-op it would have made itself, and the row holds one stamp of the request's use
//! (Python alone stamps at its own moment, a few milliseconds later: the same minute's stamp).

use axum::http::{HeaderMap, StatusCode};
use axum::response::Response;
use hmac::{Hmac, Mac};
use sha2::Sha256;

use crate::python_api::{int_env, json, optional_env};

/// The resolved caller.
pub struct Principal {
    pub owner_id: String,
    pub organization_id: String,
}

pub enum Credential {
    Resolved(Principal),
    /// An HTTPException the original raises, as its response.
    Refused(Response),
    /// A credential only the Python API handles yet (no longer made by `resolve`: kept for the
    /// units' matches).
    #[expect(
        dead_code,
        reason = "every unit matches it; `resolve` answers a bearer key itself since 2026-12-23"
    )]
    Proxy,
}

pub(crate) fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

/// A header as Starlette reads it (latin-1), `None` when absent.
pub(crate) fn header(h: &HeaderMap, name: &str) -> Option<String> {
    h.get(name)
        .map(|v| v.as_bytes().iter().map(|&b| char::from(b)).collect())
}

fn refuse(detail: &str) -> Credential {
    Credential::Refused(json(
        StatusCode::UNAUTHORIZED,
        &serde_json::json!({ "detail": detail }),
    ))
}

/// `security.secrets_equal(presented, expected)` (pen test C-08): `hmac.compare_digest` over
/// `.encode("utf-8", "surrogateescape")` of each, so it never raises. A header is the latin-1 reading of
/// its bytes (`header`), whose UTF-8 is what Python encodes (a raw 0xE9 is C3 A9). A setting is read
/// here as `optional_env` reads it (a byte that is not UTF-8 becomes U+FFFD), and the verdict is still
/// Python's: Python's bytes for such a setting hold a byte that is not UTF-8, these hold EF BF BD, and
/// the UTF-8 of a latin-1 reading holds neither (only ASCII and C2/C3-led pairs), so neither matches any
/// header. (Python reads the environment as UTF-8: PEP 538/540 under the C locale; the images set no
/// locale.) The lengths show, as in CPython's `_tscmp`; the bytes are compared in constant time.
pub(crate) fn secrets_equal(presented: &str, expected: &str) -> bool {
    use subtle::ConstantTimeEq;
    let (a, b) = (presented.as_bytes(), expected.as_bytes());
    a.len() == b.len() && bool::from(a.ct_eq(b))
}

fn expected_user_sig(secret: &str, user_id: &str) -> String {
    let Ok(mut mac) = Hmac::<Sha256>::new_from_slice(secret.as_bytes()) else {
        return String::new();
    };
    mac.update(user_id.as_bytes());
    mac.finalize()
        .into_bytes()
        .iter()
        .map(|b| format!("{b:02x}"))
        .collect()
}

/// Whether a unit that has not been read for key callers hands this request to Python: any bearer
/// credential, and a request whose credential check raises in Python (`compare_raises`). Decided from
/// the headers alone, before anything is counted, so a request handed to Python is counted once.
pub fn needs_python(h: &HeaderMap) -> bool {
    key_presented(h) || left_to_python(h)
}

/// Whether a unit that serves key callers hands this request to Python: one whose credential check
/// raises in Python (`compare_raises`: only a `USER_TOKEN_SECRET` that is not UTF-8, since pen test
/// C-08). A credential header beyond ASCII is served: it is a wrong credential (the 401) unless its
/// bytes are the configured value's. A credential header sent twice is served: the transport limiter
/// (`hardening.caller_identity`, `dict(scope["headers"])`) counts the LAST `Authorization`,
/// `X-User-Id` and `X-User-Sig`, as `rate_limit.rs` does, and the dependency (`Header()`, Starlette's
/// `Headers.get`) reads the first, as `header` does here.
pub fn left_to_python(h: &HeaderMap) -> bool {
    compare_raises(h)
}

/// `security._bearer_credential(authorization)`: the presented key, "" when the request carries no
/// bearer credential (then the header credentials are read).
fn bearer(h: &HeaderMap) -> String {
    bearer_rs::port::_bearer_credential(header(h, "authorization")).unwrap_or_default()
}

/// Whether `resolve_principal` takes the key path (`Credential.api_key` once it resolves): what
/// `principal.credential is Credential.api_key` reads after a successful `resolve`.
pub fn key_presented(h: &HeaderMap) -> bool {
    !bearer(h).is_empty()
}

/// Whether Python raises while it checks the header credentials (its blameless 500), so the request
/// is Python's. Since pen test C-08 `verify_identity` compares as bytes (`secrets_equal`), so no
/// credential header raises there, whatever bytes it holds, and no configured key does either. What
/// still raises is `expected_user_sig`: `USER_TOKEN_SECRET.encode()` is strict UTF-8, and a setting
/// whose bytes are not UTF-8 is read by Python with surrogates it cannot encode. The signature is made
/// once a request names a user and carries a signature: in `verify_identity` (the first X-User-Id),
/// and before it in the transport limiter (`hardening.caller_identity`, the last), so any X-User-Id
/// that is not blank counts here. A route that reads the header credentials alone, whatever
/// `Authorization` holds (the job socket: `ws._authenticate_ws` calls `verify_identity` directly),
/// hands over on this too. Wider than Python's raise, never narrower, for the units that decide with
/// it (`left_to_python`, `needs_python`); a unit that counts without asking it (`auth_session`, the
/// admin routes, a 422 counted before any credential) answers such a request itself, as it did
/// before C-08: that setting is a misconfiguration no check runs.
pub fn compare_raises(h: &HeaderMap) -> bool {
    std::env::var_os("USER_TOKEN_SECRET").is_some_and(|v| v.to_str().is_none())
        && h.get_all("x-user-id").iter().any(|v| {
            let text: String = v.as_bytes().iter().map(|&b| char::from(b)).collect();
            !py_strip(&text).is_empty()
        })
        && h.contains_key("x-user-sig")
}

/// `resolve_principal`, as the route's dependency runs it: once, after the transport limiter
/// counted the request. A valid key's use is stamped and counted against its plan's rate here.
pub async fn resolve(h: &HeaderMap) -> Credential {
    principal(h, Effects::Commit).await
}

/// `resolve`, and what it counted against the key's plan (`_enforce_plan_rate`'s window), for a unit
/// that may still hand the request to Python once the credential is resolved: it gives that count
/// back (`give_back`) before it does.
pub async fn resolve_counted(h: &HeaderMap) -> (Credential, PlanCount) {
    let presented = bearer(h);
    if presented.is_empty() {
        return (principal(h, Effects::Commit).await, PlanCount::default());
    }
    principal_from_key(&presented, Effects::Commit).await
}

/// `resolve_principal`'s answer without the key's side effects (no `last_used_at` stamp, no plan
/// count, so no plan 429): for a read made before counting, or a second read of the same request
/// (FastAPI resolves the dependency once). A header credential has no side effects either way.
pub async fn peek(h: &HeaderMap) -> Credential {
    principal(h, Effects::None).await
}

/// The count `resolve_counted` made in the key owner's plan window: the window's Redis key, when it
/// was incremented and the request went on (none for a header credential, a key refused, a plan
/// with no rate, or a counter that failed open; a count over the rate is the 429, never handed over).
#[derive(Default)]
pub struct PlanCount(Option<String>);

/// Give back what a unit counted for a request it now hands to Python, which counts it again: the
/// transport limiter's buckets (`counted`, a clone of the plan `rate_limit::enforce` counted with) and
/// the key's plan window (`plan`). Python never gives a count back, and counts each request once; so
/// does the pair, once this ran. The plan window is given back as `rate_limit::refund` gives back a
/// bucket (`GIVE_BACK`): in the window it was counted in, and only while it holds a count, so a window
/// that expired meanwhile is not made again as a negative key with no expiry.
pub async fn give_back(counted: Option<crate::rate_limit::Plan>, plan: PlanCount) {
    crate::rate_limit::refund(counted).await;
    let Some(key) = plan.0 else {
        return;
    };
    if let Err(e) = give_back_window(&key).await {
        // (as the counter fails open: a count not given back holds the owner a request nearer its rate for the
        // rest of the minute; the key's name carries the owner, so only the failure is written)
        eprintln!("WARNING plan rate count not given back: {e}");
    }
}

async fn give_back_window(key: &str) -> Result<(), String> {
    let (client, _) = rate_store().ok_or("no rate-limit store configured")?;
    let mut conn = store_connection(client).await?;
    let _: Option<i64> = timed(
        redis::cmd("EVAL")
            .arg(crate::rate_limit::GIVE_BACK)
            .arg(1)
            .arg(key)
            .query_async(&mut conn),
    )
    .await?;
    Ok(())
}

/// The plan of the key the request presents, read only: `Some` when the key resolves (`peek`), with
/// its row's `plan or ""`; `None` for a header credential or a key that is refused.
pub async fn key_plan(h: &HeaderMap) -> Option<String> {
    let presented = bearer(h);
    if presented.is_empty() {
        return None;
    }
    match key_row(&presented).await {
        Ok(Some(row)) => Some(row.plan),
        _ => None,
    }
}

/// Whether a unit whose route takes `plan_dep` and reads no plan (it holds every caller to the
/// deployment's own limits, the answer for `plan == ""`) hands this request to Python: as
/// `needs_python` for a unit not read for key callers, else a key that names a plan.
pub async fn plan_needs_python(h: &HeaderMap) -> bool {
    left_to_python(h) || key_plan(h).await.is_some_and(|plan| !plan.is_empty())
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Effects {
    Commit,
    None,
}

async fn principal(h: &HeaderMap, effects: Effects) -> Credential {
    let presented = bearer(h);
    if !presented.is_empty() {
        return principal_from_key(&presented, effects).await.0;
    }
    let owner_id = match verify_identity(h) {
        Ok(owner_id) => owner_id,
        Err(words) => return refuse(words),
    };
    let secret = optional_env("USER_TOKEN_SECRET", "");
    let organization_id = organization_for(&owner_id).await;
    if organization_id.is_empty() && !secret.is_empty() && account_missing(&owner_id).await {
        return refuse("Invalid or expired session");
    }
    Credential::Resolved(Principal {
        owner_id,
        organization_id,
    })
}

// ---------------------------------------------------------------------------------------------
// A bearer API key (`security._principal_from_key`, `api_key_service.authenticate`)
// ---------------------------------------------------------------------------------------------

/// One refusal for every cause: malformed, unknown, forged, revoked or expired.
const KEY_REFUSED: &str = "Invalid, revoked or expired API key";
/// `api_key_service.LAST_USED_RESOLUTION_SECONDS`.
const LAST_USED_RESOLUTION_SECONDS: i64 = 60;
/// `security._WINDOW_TTL_SECONDS`.
const WINDOW_TTL_SECONDS: i64 = 90;

/// The `api_keys` row `get_by_prefix` reads, as far as `authenticate` looks at it.
struct KeyRow {
    id: uuid::Uuid,
    owner_id: String,
    organization_id: Option<uuid::Uuid>,
    key_prefix: String,
    key_hash: String,
    plan: String,
    last_used_at: Option<chrono::DateTime<chrono::Utc>>,
    revoked_at: Option<chrono::DateTime<chrono::Utc>>,
    expires_at: Option<chrono::DateTime<chrono::Utc>>,
    /// `authenticate`'s one `at`: the expiry is judged, and the use stamped, at this moment.
    at: chrono::DateTime<chrono::Utc>,
}

/// `api_key.DECOY_HASH`: a well-formed hash of a secret nobody holds (32 random bytes, drawn once
/// per process), compared when a prefix names no row so an unknown prefix costs what a known one does.
fn decoy_hash() -> &'static str {
    static DECOY: std::sync::OnceLock<String> = std::sync::OnceLock::new();
    DECOY.get_or_init(|| {
        let mut bytes = [0u8; 32];
        // a failed draw leaves the zero bytes: still the hash of no `token_urlsafe` secret, and the
        // comparison it costs is the same
        let _ = getrandom::fill(&mut bytes);
        let secret: String = bytes.iter().map(|b| format!("{b:02x}")).collect();
        api_key_rs::port::hash_secret(secret).unwrap_or_default()
    })
}

/// What `authenticate` decides from the row, read only: `Ok(Some(row))` for a key that is valid now,
/// `Ok(None)` for one it refuses, `Err` where Python raises (the database, or a stored hash
/// `compare_digest` refuses: its 500).
async fn key_row(presented: &str) -> Result<Option<KeyRow>, String> {
    // shape first, and refuse on shape alone: a bearer token that is not one of ours costs no query
    let Some(parsed) = bearer_rs::port::parsed_key(Some(presented.to_owned()))? else {
        return Ok(None);
    };
    let [prefix, secret]: [String; 2] = parsed
        .try_into()
        .map_err(|_| "parsed_key gave no [prefix, secret] pair".to_owned())?;
    let pool = crate::db::pool().ok_or("database settings unreadable")?;
    // the public half is the whole predicate: the secret never reaches SQL
    let row: Option<KeyRowTuple> = sqlx::query_as(
        "SELECT api_keys.id, api_keys.owner_id, api_keys.organization_id, api_keys.key_prefix, \
         api_keys.key_hash, api_keys.plan, api_keys.last_used_at, api_keys.revoked_at, api_keys.expires_at \
         FROM api_keys WHERE api_keys.key_prefix = $1",
    )
    .bind(&prefix)
    .fetch_optional(pool)
    .await
    .map_err(|e| e.to_string())?;
    let at = chrono::Utc::now();
    let Some(row) = row.map(|r| KeyRow::from((r, at))) else {
        let _ = api_key_rs::port::secret_matches(secret, decoy_hash().to_owned());
        return Ok(None);
    };
    // the secret is checked before the row's state is trusted (constant time, as compare_digest)
    if !api_key_rs::port::secret_matches(secret, row.key_hash.clone())? {
        return Ok(None);
    }
    if row.revoked_at.is_some() || row.expires_at.is_some_and(|e| e <= at) {
        return Ok(None);
    }
    Ok(Some(row))
}

type KeyRowTuple = (
    uuid::Uuid,
    String,
    Option<uuid::Uuid>,
    String,
    String,
    String,
    Option<chrono::DateTime<chrono::Utc>>,
    Option<chrono::DateTime<chrono::Utc>>,
    Option<chrono::DateTime<chrono::Utc>>,
);

impl From<(KeyRowTuple, chrono::DateTime<chrono::Utc>)> for KeyRow {
    fn from(
        (
            (
                id,
                owner_id,
                organization_id,
                key_prefix,
                key_hash,
                plan,
                last_used_at,
                revoked_at,
                expires_at,
            ),
            at,
        ): (KeyRowTuple, chrono::DateTime<chrono::Utc>),
    ) -> Self {
        Self {
            id,
            owner_id,
            organization_id,
            key_prefix,
            key_hash,
            plan,
            last_used_at,
            revoked_at,
            expires_at,
            at,
        }
    }
}

/// `_principal_from_key`: the 401 for every refusal, the use stamped (`_record_use`), then the plan's
/// rate (`_enforce_plan_rate`), unless `effects` is `None`; with the plan window counted.
async fn principal_from_key(presented: &str, effects: Effects) -> (Credential, PlanCount) {
    let row = match key_row(presented).await {
        Ok(Some(row)) => row,
        Ok(None) => return (refuse(KEY_REFUSED), PlanCount::default()),
        Err(e) => {
            return (
                Credential::Refused(crate::python_api::server_error("api key", e)),
                PlanCount::default(),
            );
        }
    };
    let mut counted = PlanCount::default();
    if effects == Effects::Commit {
        record_use(&row).await;
        match enforce_plan_rate(&row.owner_id, &row.plan).await {
            Ok(window) => counted = PlanCount(window),
            Err(limited) => return (Credential::Refused(limited), PlanCount::default()),
        }
    }
    (
        Credential::Resolved(Principal {
            owner_id: row.owner_id,
            organization_id: row
                .organization_id
                .map(|o| o.hyphenated().to_string())
                .unwrap_or_default(),
        }),
        counted,
    )
}

/// `api_key_service._record_use`: `last_used_at` advanced at most once a minute; a failed write is
/// logged (the public prefix only) and never refuses the caller.
async fn record_use(row: &KeyRow) {
    let at = row.at;
    if row
        .last_used_at
        .is_some_and(|last| at - last < chrono::TimeDelta::seconds(LAST_USED_RESOLUTION_SECONDS))
    {
        return;
    }
    let Some(pool) = crate::db::pool() else {
        return;
    };
    if let Err(e) = sqlx::query("UPDATE api_keys SET last_used_at = $1 WHERE api_keys.id = $2")
        .bind(at)
        .bind(row.id)
        .execute(pool)
        .await
    {
        eprintln!(
            "WARNING api key {}: could not record use ({e})",
            row.key_prefix
        );
    }
}

/// `plans.limits_for(plan)`: (max_jobs_per_owner, max_concurrent_jobs, rate_limit_per_minute,
/// included_credits), each plan's override (`plans.PLANS`) over the deployment's defaults; an unknown
/// plan is the defaults.
pub(crate) fn plan_limits(plan: &str) -> Result<[i64; 4], String> {
    let base = [
        int_env("MAX_JOBS_PER_OWNER", "5")?,
        int_env("MAX_CONCURRENT_JOBS", "20")?,
        int_env("RATE_LIMIT_PER_MINUTE", "240")?,
        0,
    ];
    let over: [Option<i64>; 4] = match py_compat::strip(plan).to_lowercase().as_str() {
        "starter" => [Some(50), Some(3), None, Some(1_500)],
        "team" => [Some(500), Some(10), Some(600), Some(4_500)],
        "enterprise" => [Some(10_000), Some(50), Some(3_000), Some(100_000)],
        _ => [None; 4],
    };
    Ok([0, 1, 2, 3].map(|i| over[i].unwrap_or(base[i])))
}

/// The Redis client `adapters/rate_limit/redis.py` counts with (`REDIS_URL`, pooled: `redis_client`), and the key
/// prefix (`redis_keys.k`).
fn rate_store() -> Option<&'static (crate::redis_client::Client, String)> {
    static STORE: std::sync::OnceLock<Option<(crate::redis_client::Client, String)>> =
        std::sync::OnceLock::new();
    STORE
        .get_or_init(|| {
            Some((
                crate::redis_client::open_profile(crate::rate_limit::STORE).ok()?,
                optional_env("REDIS_KEY_PREFIX", ""),
            ))
        })
        .as_ref()
}

/// A connection from the store's pool (`RedisRateLimitStore`: `socket_connect_timeout=1`, its handshake's reads
/// under `socket_timeout=1`): an unreachable or stalled store is an error, not a wait.
async fn store_connection(
    client: &crate::redis_client::Client,
) -> Result<crate::redis_client::Conn, String> {
    client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| {
            if e.is_timeout() {
                "Timeout connecting to server".to_owned()
            } else {
                e.to_string()
            }
        })
}

/// One command under the store's 1 s socket timeout (`socket_timeout=1`).
async fn timed<T>(
    command: impl std::future::Future<Output = redis::RedisResult<T>>,
) -> Result<T, String> {
    tokio::time::timeout(STORE_TIMEOUT, command)
        .await
        .map_err(|_| "Timeout reading from socket".to_owned())?
        .map_err(|e| e.to_string())
}

const STORE_TIMEOUT: std::time::Duration = std::time::Duration::from_secs(1);

/// `incr_window(identity, window, ttl)`: INCR, and the expiry set on the window's first count; the
/// count and the key counted in.
async fn incr_window(identity: &str, window: i64) -> Result<(i64, String), String> {
    let (client, prefix) = rate_store().ok_or("no rate-limit store configured")?;
    let mut conn = store_connection(client).await?;
    let key = format!("{prefix}rl:{identity}:{window}");
    let n: i64 = timed(redis::cmd("INCR").arg(&key).query_async(&mut conn)).await?;
    if n == 1 {
        let _: () = timed(
            redis::cmd("EXPIRE")
                .arg(&key)
                .arg(WINDOW_TTL_SECONDS)
                .query_async(&mut conn),
        )
        .await?;
    }
    Ok((n, key))
}

/// `_enforce_plan_rate`: the key's owner held to its plan's rate in `plan:<owner>`'s window; fails
/// open (logged) when the counter cannot be reached. `Err` the 429; `Ok` the window's key when it was
/// counted.
async fn enforce_plan_rate(owner_id: &str, plan: &str) -> Result<Option<String>, Response> {
    let limit = match plan_limits(plan) {
        Ok(limits) => limits[2],
        // a setting int() refuses stops Python's start; there is no answer to match
        Err(e) => return Err(crate::python_api::server_error("api key", e)),
    };
    if limit <= 0 {
        return Ok(None);
    }
    let now = || {
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map_or(0.0, |d| d.as_secs_f64())
    };
    let window = (now() / 60.0).floor() as i64;
    let (used, key) = match incr_window(&format!("plan:{owner_id}"), window).await {
        Ok(counted) => counted,
        Err(e) => {
            eprintln!("WARNING plan rate limiter unavailable - failing open: {e}");
            return Ok(None);
        }
    };
    if used <= limit {
        return Ok(Some(key));
    }
    let mut res = json(
        StatusCode::TOO_MANY_REQUESTS,
        &serde_json::json!({ "detail": "Rate limit exceeded, retry shortly" }),
    );
    let retry = 60 - (now() % 60.0) as i64;
    if let Ok(v) = axum::http::HeaderValue::from_str(&retry.to_string()) {
        res.headers_mut().insert("retry-after", v);
    }
    Err(res)
}

/// `api/security.verify_identity`: the caller's owner id from `X-API-Key`, `X-User-Id` and `X-User-Sig`, or the
/// refusal's words (its 401). Both compares are `secrets_equal` (bytes), so a value beyond ASCII is answered here; a
/// caller whose signature Python cannot make (`compare_raises`) is Python's.
pub fn verify_identity(h: &HeaderMap) -> Result<String, &'static str> {
    verify(
        header(h, "x-api-key"),
        header(h, "x-user-id"),
        header(h, "x-user-sig"),
    )
}

/// `verify_identity(x_api_key, x_user_id, x_user_sig)` over the three values as given (the job stream strips the id
/// and the signature first).
pub fn verify(
    x_api_key: Option<String>,
    x_user_id: Option<String>,
    x_user_sig: Option<String>,
) -> Result<String, &'static str> {
    verify_with(
        &optional_env("MESH_API_KEY", ""),
        &optional_env("USER_TOKEN_SECRET", ""),
        x_api_key,
        x_user_id,
        x_user_sig,
    )
}

/// `verify_identity` under these settings (`polcfg.MESH_API_KEY`, `polcfg.USER_TOKEN_SECRET`).
fn verify_with(
    mesh_api_key: &str,
    secret: &str,
    x_api_key: Option<String>,
    x_user_id: Option<String>,
    x_user_sig: Option<String>,
) -> Result<String, &'static str> {
    if !mesh_api_key.is_empty()
        && !x_api_key
            .as_deref()
            .is_some_and(|k| !k.is_empty() && secrets_equal(k, mesh_api_key))
    {
        return Err("Invalid or missing X-API-Key header");
    }
    let user_id = x_user_id
        .map(|u| py_strip(&u).to_owned())
        .unwrap_or_default();
    if !secret.is_empty() {
        if user_id.is_empty() {
            return Err("Missing X-User-Id header");
        }
        let sig = x_user_sig.unwrap_or_default();
        if sig.is_empty() || !secrets_equal(&sig, &expected_user_sig(secret, &user_id)) {
            return Err("Invalid or missing X-User-Sig for the given X-User-Id");
        }
        return Ok(user_id);
    }
    Ok(if !user_id.is_empty() {
        user_id
    } else {
        x_api_key
            .filter(|k| !k.is_empty())
            .unwrap_or_else(|| "dev-user".into())
    })
}

/// `security._organization_for`: `account_service.organization_id_for_owner`; "" when there is none, and "" (logged) when
/// the lookup fails, as Python fails open to owner scope.
async fn organization_for(owner_id: &str) -> String {
    let Some(pool) = crate::db::pool() else {
        return String::new();
    };
    if owner_id.is_empty() {
        return String::new();
    }
    let row: Result<Option<(uuid::Uuid,)>, _> = sqlx::query_as(
        "SELECT memberships.organization_id FROM memberships JOIN users ON users.id = memberships.user_id \
         WHERE users.email = lower($1) ORDER BY memberships.created_at ASC LIMIT 1",
    )
    .bind(py_strip(owner_id))
    .fetch_optional(pool)
    .await;
    match row {
        Ok(found) => found.map(|(id,)| id.to_string()).unwrap_or_default(),
        Err(_) => {
            // `security._organization_for`: fail open to owner scope, logged at error so it pages
            // somebody; neither the owner nor the error's text (it can carry a DSN) is written
            eprintln!(
                "ERROR could not resolve an organisation - scoping on owner alone, and any write in this \
                 request will be stamped with the owner only (DatabaseError)"
            );
            String::new()
        }
    }
}

/// `_refuse_unless_account_exists`: true only when the lookup ran and found no user.
async fn account_missing(owner_id: &str) -> bool {
    let Some(pool) = crate::db::pool() else {
        return false;
    };
    let row: Result<Option<(uuid::Uuid,)>, _> =
        sqlx::query_as("SELECT users.id FROM users WHERE users.email = lower($1)")
            .bind(py_strip(owner_id))
            .fetch_optional(pool)
            .await;
    matches!(row, Ok(None))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn with_authorization(value: &[u8]) -> HeaderMap {
        let mut h = HeaderMap::new();
        h.insert(
            "authorization",
            axum::http::HeaderValue::from_bytes(value).expect("a header value"),
        );
        h
    }

    #[test]
    fn a_bearer_credential_takes_the_key_path_as_python_reads_it() {
        assert!(key_presented(&with_authorization(b"Bearer hx_live_Ab3_s")));
        assert!(key_presented(&with_authorization(
            b"bEaReR  anything-at-all"
        )));
        // not one of ours, still the key path (its 401), never the header credentials
        assert!(key_presented(&with_authorization(b"Bearer x")));
        assert!(!key_presented(&with_authorization(b"Bearer ")));
        assert!(!key_presented(&with_authorization(b"Basic dXNlcjpwYXNz")));
        assert!(!key_presented(&HeaderMap::new()));
        // a latin-1 byte reads as its own character, as Starlette decodes it
        assert_eq!(
            bearer(&with_authorization(b"Bearer hx_live_A_s\xe9")),
            "hx_live_A_s\u{e9}"
        );
        // every bearer credential still goes to Python for a unit not read for key callers
        let mut h = with_authorization(b"Bearer hx_live_Ab3_s");
        assert!(needs_python(&h));
        assert!(!left_to_python(&h));
        // a second Authorization: the limiter counts the last (rate_limit.rs reads it too), the dependency
        // reads the first (`header`), so a key caller sending one twice is served as Python serves it
        h.append(
            "authorization",
            axum::http::HeaderValue::from_static("Basic x"),
        );
        assert!(!left_to_python(&h));
        assert!(needs_python(&h));
        assert_eq!(
            bearer(&h),
            "hx_live_Ab3_s",
            "the dependency reads the first"
        );
    }

    /// `test_admin_key_non_ascii.py`'s `secrets_equal` cases, and `verify_identity` over headers beyond ASCII
    /// (pen test C-08): a wrong credential, never a raise; a header whose UTF-8 is the setting's matches.
    #[test]
    fn credentials_beyond_ascii_are_compared_as_bytes() {
        assert!(secrets_equal("abc", "abc"));
        assert!(!secrets_equal("caf\u{e9}", "cafe"));
        assert!(!secrets_equal("", "x"));
        // the raw header byte 0xE9 reads as U+00E9 (latin-1) and is compared as C3 A9
        let mut h = HeaderMap::new();
        h.insert(
            "x-api-key",
            axum::http::HeaderValue::from_bytes(b"cl\xe9").expect("a header value"),
        );
        let key = header(&h, "x-api-key");
        assert_eq!(
            verify_with("cl\u{e9}", "", key.clone(), None, None),
            Ok("cl\u{e9}".into())
        );
        // the UTF-8 bytes sent raw read as two characters, compared as four bytes: wrong
        let utf8 = Some("cl\u{c3}\u{a9}".to_owned());
        assert_eq!(
            verify_with("cl\u{e9}", "", utf8, None, None),
            Err("Invalid or missing X-API-Key header")
        );
        assert_eq!(
            verify_with("check-gate-key", "", key, None, None),
            Err("Invalid or missing X-API-Key header")
        );
        // a signature beyond ASCII is a wrong one, under a secret beyond ASCII too
        let secret = "s\u{e9}cret-\u{2603}";
        let user = "r\u{e9}corder";
        let right = expected_user_sig(secret, user);
        let sig = |s: &str| Some(s.to_owned());
        assert_eq!(
            verify_with("", secret, None, sig(user), sig(&right)),
            Ok(user.to_owned())
        );
        for wrong in [
            format!("{}\u{e9}", &right[1..]),
            format!("{right}\u{a0}"),
            "\u{ff}".repeat(64),
        ] {
            assert_eq!(
                verify_with("", secret, None, sig(user), Some(wrong)),
                Err("Invalid or missing X-User-Sig for the given X-User-Id")
            );
        }
    }

    #[test]
    fn a_plan_moves_only_what_it_declares() {
        let base = plan_limits("").expect("defaults");
        assert_eq!(plan_limits("nonsense"), Ok(base));
        let team = plan_limits(" Team ").expect("team");
        assert_eq!(team[..2], [500, 10]);
        assert_eq!(team[2], 600);
        let starter = plan_limits("starter").expect("starter");
        assert_eq!(starter[2], base[2], "starter keeps the deployment's rate");
        assert_eq!(starter[3], 1_500);
        assert_eq!(plan_limits("ENTERPRISE").expect("enterprise")[2], 3_000);
    }
}
