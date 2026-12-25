//! The Python API's rate limiter (`api/middleware/hardening.py` `RateLimitMiddleware`), for the
//! routes Rust answers. Requests the front door hands to Python are counted by Python's own
//! middleware, so each request is counted once, in the same Redis counters (ADR-003): the key
//! `<REDIS_KEY_PREFIX>rl:<identity>:<minute>` (`adapters/rate_limit/redis.py`), expiring after 90 s.
//!
//! Buckets are counted narrowest first and counting stops at the first one over its limit, so a request refused by its
//! own bucket never spends the shared ceilings. Sign-in (`/auth/session`) is counted per END-USER address at
//! `RATE_LIMIT_AUTH_PER_MINUTE` (the address the console forwards in `x-hexera-client-ip`, believed only alongside the
//! service key), and fails closed (503) when the store errors; every other route fails open.

use std::net::SocketAddr;
use std::os::unix::ffi::OsStringExt;
use std::sync::{Arc, Mutex, OnceLock};
use std::time::{Duration, SystemTime, UNIX_EPOCH};

use axum::extract::{ConnectInfo, Request};
use axum::http::{HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

use crate::python_api::{int_env, json, optional_env};

const WINDOW_TTL_SECONDS: i64 = 90;
/// `hardening._AUTH_PATHS`: the sign-in route, limited per end-user address and failing closed.
const AUTH_PATHS: [&str; 1] = ["/auth/session"];
/// `hardening.FORWARDED_CLIENT_HEADER`: the console's caller's address, believed only with the service key.
const FORWARDED_CLIENT_HEADER: &str = "x-hexera-client-ip";
const EXEMPT_PATHS: [&str; 6] = [
    "/health",
    "/readyz",
    "/metrics",
    "/static",
    "/ui",
    "/api/v1/webhooks/stripe",
];

/// The settings the middleware reads at import (`settings/runtime.py`, `policy.py`, `providers.py`).
struct Settings {
    per_caller: i64,
    auth_per_minute: i64,
    global: i64,
    address_ceiling: i64,
    trusted_hops: i64,
    user_token_secret: String,
    /// `polcfg.MESH_API_KEY.encode("utf-8", "surrogateescape")`: the environment's own bytes.
    mesh_api_key: Vec<u8>,
    key_prefix: String,
    redis: Option<crate::redis_client::Client>,
}

fn settings() -> Result<&'static Settings, String> {
    static S: OnceLock<Result<Settings, String>> = OnceLock::new();
    S.get_or_init(|| {
        Ok(Settings {
            per_caller: int_env("RATE_LIMIT_PER_MINUTE", "240")?,
            auth_per_minute: int_env("RATE_LIMIT_AUTH_PER_MINUTE", "20")?,
            global: int_env("RATE_LIMIT_GLOBAL_PER_MINUTE", "12000")?,
            address_ceiling: int_env("RATE_LIMIT_ADDRESS_CEILING_PER_MINUTE", "2400")?,
            trusted_hops: int_env("RATE_LIMIT_TRUSTED_PROXY_HOPS", "1")?,
            user_token_secret: optional_env("USER_TOKEN_SECRET", ""),
            mesh_api_key: std::env::var_os("MESH_API_KEY")
                .map(OsStringExt::into_vec)
                .unwrap_or_default(),
            key_prefix: optional_env("REDIS_KEY_PREFIX", ""),
            redis: crate::redis_client::open_profile(STORE).ok(),
        })
    })
    .as_ref()
    .map_err(Clone::clone)
}

/// A header as `client_address` reads it: the raw bytes of the FIRST one of that name (its loop over
/// `scope["headers"]` breaks there), decoded as latin-1.
fn latin1(headers: &HeaderMap, name: &str) -> String {
    headers
        .get(name)
        .map(|v| v.as_bytes().iter().map(|&b| char::from(b)).collect())
        .unwrap_or_default()
}

/// A header as `caller_identity` reads it: `dict(scope["headers"])` keeps the LAST one of that name, its
/// raw bytes (`b""` when there is none).
fn last_raw<'h>(headers: &'h HeaderMap, name: &str) -> &'h [u8] {
    headers
        .get_all(name)
        .iter()
        .next_back()
        .map(HeaderValue::as_bytes)
        .unwrap_or_default()
}

/// `last_raw` decoded as latin-1.
fn last_latin1(headers: &HeaderMap, name: &str) -> String {
    last_raw(headers, name)
        .iter()
        .map(|&b| char::from(b))
        .collect()
}

fn py_strip(s: &str) -> &str {
    s.trim_matches(|c: char| c.is_whitespace() || ('\u{1c}'..='\u{1f}').contains(&c))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

/// `client_address`: the X-Forwarded-For entry `trusted_hops` from the right, else the socket.
fn client_address(req: &Request, s: &Settings) -> String {
    let hops = usize::try_from(s.trusted_hops.max(1)).unwrap_or(1);
    if req.headers().contains_key("x-forwarded-for") {
        let raw = latin1(req.headers(), "x-forwarded-for");
        let chain: Vec<&str> = raw
            .split(',')
            .map(py_strip)
            .filter(|p| !p.is_empty())
            .collect();
        if !chain.is_empty() {
            return if chain.len() >= hops {
                chain[chain.len() - hops]
            } else {
                chain[0]
            }
            .to_owned();
        }
    }
    req.extensions()
        .get::<ConnectInfo<SocketAddr>>()
        .map_or_else(
            || "unknown".to_owned(),
            |ConnectInfo(addr)| addr.ip().to_string(),
        )
}

/// `api_key.parse(token) is not None`.
fn is_api_key(token: &str) -> bool {
    let Some(rest) = py_strip(token).strip_prefix("hx_live_") else {
        return false;
    };
    match rest.split_once('_') {
        Some((identifier, secret)) => {
            !identifier.is_empty()
                && !secret.is_empty()
                && identifier.bytes().all(|c| c.is_ascii_alphanumeric())
        }
        None => false,
    }
}

/// `caller_identity`: the bucket a request is counted in, and whether the caller proved it.
fn caller_identity(req: &Request, s: &Settings) -> (String, bool) {
    let auth = last_latin1(req.headers(), "authorization");
    let (scheme, presented) = py_strip(&auth)
        .split_once(' ')
        .unwrap_or((py_strip(&auth), ""));
    if scheme.to_lowercase() == "bearer" {
        let token = py_strip(presented);
        if is_api_key(token) {
            let bytes: Vec<u8> = token
                .chars()
                .map(|c| u8::try_from(c as u32).unwrap_or(b'?'))
                .collect();
            return (
                format!("key:{}", &hex(&Sha256::digest(&bytes))[..32]),
                false,
            );
        }
    }
    let user = last_latin1(req.headers(), "x-user-id");
    let user = py_strip(&user);
    if !user.is_empty() {
        if s.user_token_secret.is_empty() {
            return (format!("user:{user}"), false);
        }
        // `bytes.strip()`: ASCII whitespace (a header value holds no vertical tab, the one byte `trim_ascii` keeps)
        let sig = last_raw(req.headers(), "x-user-sig").trim_ascii();
        if let Ok(mut mac) = Hmac::<Sha256>::new_from_slice(s.user_token_secret.as_bytes()) {
            mac.update(user.as_bytes());
            if !sig.is_empty() && hex(&mac.finalize().into_bytes()).as_bytes() == sig {
                return (format!("user:{user}"), true);
            }
        }
    }
    (format!("addr:{}", client_address(req, s)), false)
}

/// `forwarded_client_address`: the end-user address the console forwarded, or `None` when the request is not from a
/// caller holding the service key. The LAST `x-api-key` and `x-hexera-client-ip` (`dict(scope["headers"])`); the key
/// compared as raw bytes against the setting's (`hmac.compare_digest`), the address read as latin-1 and `str.strip`ped,
/// and refused when blank, a list (a comma) or longer than 64 characters.
fn forwarded_client_address(req: &Request, s: &Settings) -> Option<String> {
    use subtle::ConstantTimeEq;
    if s.mesh_api_key.is_empty() {
        return None;
    }
    let presented = last_raw(req.headers(), "x-api-key");
    if presented.is_empty()
        || presented.len() != s.mesh_api_key.len()
        || !bool::from(presented.ct_eq(&s.mesh_api_key))
    {
        return None;
    }
    let raw = last_latin1(req.headers(), FORWARDED_CLIENT_HEADER);
    let value = py_strip(&raw);
    // one address, no list: the console sends the single entry it chose, and anything else is bad
    if value.is_empty() || value.contains(',') || value.chars().count() > 64 {
        return None;
    }
    Some(value.to_owned())
}

/// `RateLimitMiddleware._buckets`: an ordinary request's buckets, narrowest first (its own, its address's when it has
/// not proven who it is, then every caller's together).
fn ordinary_buckets(req: &Request, s: &Settings) -> Vec<(String, i64)> {
    let (ident, proven) = caller_identity(req, s);
    let mut buckets = Vec::new();
    if ident.starts_with("addr:") {
        // an anonymous caller IS its address: one bucket, held to the lower of the two
        let on: Vec<i64> = [s.per_caller, s.address_ceiling]
            .into_iter()
            .filter(|&c| c > 0)
            .collect();
        buckets.push((ident, on.into_iter().min().unwrap_or(0)));
    } else {
        buckets.push((ident, s.per_caller));
        if !proven {
            buckets.push((
                format!("addr:{}", client_address(req, s)),
                s.address_ceiling,
            ));
        }
    }
    buckets.push(("global".to_owned(), s.global));
    buckets
}

/// `RateLimitMiddleware._auth_buckets`: a sign-in's buckets, the END USER's address at the sign-in rate. From the
/// console (the service key) the address it forwards, with no address ceiling (its own address is everyone's); from
/// anybody else their own address, under the address ceiling too.
fn auth_buckets(req: &Request, s: &Settings) -> Vec<(String, i64)> {
    let mut buckets = match forwarded_client_address(req, s) {
        Some(forwarded) => vec![(format!("auth:{forwarded}"), s.auth_per_minute)],
        None => {
            let addr = client_address(req, s);
            vec![
                (format!("auth:{addr}"), s.auth_per_minute),
                (format!("addr:{addr}"), s.address_ceiling),
            ]
        }
    };
    buckets.push(("global".to_owned(), s.global));
    buckets
}

/// What one request is counted against: `(Redis key, ceiling)` per bucket, narrowest first as the original counts
/// them. A clone shares what `enforce` counted (`counted`), so a unit that keeps a clone gives back exactly those
/// counts (`refund`).
#[derive(Clone)]
pub struct Plan {
    buckets: Vec<(String, i64)>,
    /// A sign-in: refused with a 503 when the store errors, where every other request fails open.
    auth: bool,
    /// The keys `enforce` incremented, once it ran: none when Redis failed before (fail-open), part when it failed
    /// part way. `None` until then.
    counted: Arc<Mutex<Option<Vec<String>>>>,
}

/// Decide the buckets from the request alone (no I/O), so the request is not held across awaits.
/// `None` when the request is not limited (exempt path, limits off, settings unreadable).
pub fn plan(req: &Request) -> Option<Plan> {
    let s = settings().ok()?;
    // `scope["path"]`: percent-decoded, invalid UTF-8 replaced, as Starlette hands it to the middleware
    let decoded = percent_encoding::percent_decode_str(req.uri().path()).decode_utf8_lossy();
    let path: &str = &decoded;
    if EXEMPT_PATHS
        .iter()
        .any(|p| path == *p || path.starts_with(&format!("{p}/")))
    {
        return None;
    }
    let auth = AUTH_PATHS.contains(&path);
    // each limit is its own switch: the request's own rate at 0 leaves the safety ceilings running
    let own_rate = if auth {
        s.auth_per_minute
    } else {
        s.per_caller
    };
    if [own_rate, s.global, s.address_ceiling]
        .iter()
        .all(|&c| c <= 0)
    {
        return None;
    }
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .ok()?
        .as_secs_f64();
    let window = (now / 60.0).floor() as i64;
    let buckets = if auth {
        auth_buckets(req, s)
    } else {
        ordinary_buckets(req, s)
    };
    let buckets = buckets
        .into_iter()
        .map(|(bucket, ceiling)| (format!("{}rl:{bucket}:{window}", s.key_prefix), ceiling))
        .collect();
    Some(Plan {
        buckets,
        auth,
        counted: Arc::default(),
    })
}

/// The store's client (`adapters/rate_limit/redis.py`: `async_client(socket_connect_timeout=1, socket_timeout=1)`):
/// pooled as redis-py pools it, a new connection's connect and TLS handshake within a second and each of its handshake
/// commands within another (`redis_client`), and each command within a second, else the store is unavailable and the
/// limiter fails open.
pub(crate) const STORE: crate::redis_client::Profile = crate::redis_client::async_timeouts(1, 1);
const STORE_TIMEOUT: Duration = Duration::from_secs(1);

async fn timed<T>(
    step: impl std::future::Future<Output = redis::RedisResult<T>>,
) -> Result<T, String> {
    match tokio::time::timeout(STORE_TIMEOUT, step).await {
        Ok(Ok(got)) => Ok(got),
        Ok(Err(e)) => Err(e.to_string()),
        Err(_) => Err("Timeout reading from socket".to_owned()),
    }
}

/// Count the request: `Some(429 response)` when it is over a limit, `None` to go on. When Redis cannot be reached or
/// does not answer within the store's timeouts a sign-in is refused (`Some(503 response)`) and every other request
/// fails open, as the original does. (The original fails closed only when runtime composition bound a store,
/// `store_configured()`; the API's composition always binds one, so every failure here is a failing store.)
pub async fn enforce(plan: Option<Plan>) -> Option<Response> {
    let Plan {
        buckets,
        auth,
        counted,
    } = plan?;
    if let Ok(mut c) = counted.lock() {
        *c = Some(Vec::new());
    }
    let s = settings().ok()?;
    match count(s, buckets, &counted).await {
        Ok(false) => None,
        Ok(true) => Some(refuse(
            StatusCode::TOO_MANY_REQUESTS,
            "Rate limit exceeded, retry shortly",
        )),
        Err(e) if auth => {
            // FAIL CLOSED for sign-in: an unthrottled sign-in route is the thing this limit exists to prevent
            eprintln!("WARNING rate limiter unavailable - refusing sign-in: {e}");
            Some(refuse(
                StatusCode::SERVICE_UNAVAILABLE,
                "Sign-in is temporarily unavailable, retry shortly",
            ))
        }
        Err(e) => {
            eprintln!("WARNING rate limiter unavailable - failing open: {e}");
            None
        }
    }
}

/// Each bucket with a ceiling counted in turn, narrowest first, stopping at the first one over its ceiling: whether
/// one was over, or the store's error. The keys incremented go into `counted` as they are.
async fn count(
    s: &Settings,
    buckets: Vec<(String, i64)>,
    counted: &Mutex<Option<Vec<String>>>,
) -> Result<bool, String> {
    // a bucket at 0 is off: with none on, the store is never asked (nor can it fail)
    if buckets.iter().all(|(_, ceiling)| *ceiling <= 0) {
        return Ok(false);
    }
    let client = s.redis.as_ref().ok_or("no rate-limit store".to_owned())?;
    let mut conn = client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())?;
    for (key, ceiling) in buckets {
        if ceiling <= 0 {
            continue;
        }
        let n: i64 = timed(redis::cmd("INCR").arg(&key).query_async(&mut conn)).await?;
        if let Ok(mut c) = counted.lock()
            && let Some(keys) = c.as_mut()
        {
            keys.push(key.clone());
        }
        if n == 1 {
            let _: () = timed(
                redis::cmd("EXPIRE")
                    .arg(&key)
                    .arg(WINDOW_TTL_SECONDS)
                    .query_async(&mut conn),
            )
            .await?;
        }
        if n > ceiling {
            return Ok(true);
        }
    }
    Ok(false)
}

/// `RateLimitMiddleware._refuse`: the status, `{"detail": ...}`, and the seconds left in this minute as `retry-after`
/// (read when refusing, as the original reads the clock there).
fn refuse(status: StatusCode, detail: &str) -> Response {
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64());
    let retry = 60 - (now % 60.0) as i64;
    let mut res = json(status, &serde_json::json!({ "detail": detail }));
    if let Ok(v) = HeaderValue::from_str(&retry.to_string()) {
        res.headers_mut().insert("retry-after", v);
    }
    res
}

/// Give back the count `enforce` made for a request a unit hands to the original only after counting it (the original's
/// middleware counts every request it receives: one request, one count; it never gives one back). A clone of the plan
/// `enforce` counted with gives back exactly the keys it incremented: none when it failed open, and in the minute it
/// counted in. A plan made again (`plan` called a second time) names the request's buckets as of now, every one with a
/// ceiling, which can miss: a count made in the minute before, or never made (Redis down when counting). Either way a
/// key is only decremented while it holds a count (`GIVE_BACK`): a window that expired meanwhile, or one never
/// counted in, is not made again as a negative key with no expiry, which the original's counters never hold.
pub async fn refund(plan: Option<Plan>) {
    let Some(Plan {
        buckets, counted, ..
    }) = plan
    else {
        return;
    };
    give_back(given_back(&buckets, &counted)).await;
}

/// Give a count back, in advance, for a request about to go to the original that is already counted here (a unit's
/// own read of Python's answer after its request was counted): the plan's buckets with a ceiling that hold a count.
/// The keys given back, for `refund_except` once the original has counted, or `put_back` if it never got the request.
pub async fn take_back(plan: Option<Plan>) -> Vec<String> {
    let Some(Plan {
        buckets, counted, ..
    }) = plan
    else {
        return Vec::new();
    };
    give_back(given_back(&buckets, &counted)).await
}

/// `refund` of the plan's buckets except those already given back (`take_back`).
pub async fn refund_except(plan: Option<Plan>, taken: &[String]) {
    let Some(Plan {
        buckets, counted, ..
    }) = plan
    else {
        return;
    };
    let keys = given_back(&buckets, &counted)
        .into_iter()
        .filter(|k| !taken.contains(k))
        .collect();
    give_back(keys).await;
}

/// The counts `take_back` gave back, made again (the original never received the request).
pub async fn put_back(taken: &[String]) {
    let Some(mut conn) = connection().await else {
        return;
    };
    for key in taken {
        let _: Result<i64, _> = timed(redis::cmd("INCR").arg(key).query_async(&mut conn)).await;
    }
}

/// A connection for giving counts back, under the store's timeouts (the original never gives one back: a store that
/// does not answer leaves the count, as a failed count leaves none).
async fn connection() -> Option<crate::redis_client::Conn> {
    settings()
        .ok()?
        .redis
        .as_ref()?
        .get_multiplexed_async_connection()
        .await
        .ok()
}

/// One count given back to each key that holds one (`GIVE_BACK`); the keys it was given back to.
async fn give_back(keys: Vec<String>) -> Vec<String> {
    if keys.is_empty() {
        return keys;
    }
    let Some(mut conn) = connection().await else {
        return Vec::new();
    };
    let mut done = Vec::new();
    for key in keys {
        let left: Result<Option<i64>, _> = timed(
            redis::cmd("EVAL")
                .arg(GIVE_BACK)
                .arg(1)
                .arg(&key)
                .query_async(&mut conn),
        )
        .await;
        if matches!(left, Ok(Some(_))) {
            done.push(key);
        }
    }
    done
}

/// The keys `refund` gives a count back to: those `enforce` incremented when it ran on this plan (or a clone), else
/// every bucket with a ceiling.
fn given_back(buckets: &[(String, i64)], counted: &Mutex<Option<Vec<String>>>) -> Vec<String> {
    match counted.lock().ok().and_then(|c| c.clone()) {
        Some(keys) => keys,
        None => buckets
            .iter()
            .filter(|(_, ceiling)| *ceiling > 0)
            .map(|(key, _)| key.clone())
            .collect(),
    }
}

/// `DECR` of a key that holds a positive count, else nothing (one step, so no other request's count comes between).
pub(crate) const GIVE_BACK: &str = "local n = tonumber(redis.call('GET', KEYS[1])) \
if n and n > 0 then return redis.call('DECR', KEYS[1]) end return nil";

#[cfg(test)]
mod tests {
    use super::*;

    fn settings_with(secret: &str) -> Settings {
        Settings {
            per_caller: 5,
            auth_per_minute: 2,
            global: 10,
            address_ceiling: 10,
            trusted_hops: 1,
            user_token_secret: secret.into(),
            mesh_api_key: b"svc-key".to_vec(),
            key_prefix: String::new(),
            redis: None,
        }
    }

    #[test]
    fn credentials_are_read_as_dict_keeps_them_and_the_forwarded_hops_as_the_loop_meets_them() {
        let mut req = Request::new(axum::body::Body::empty());
        let h = req.headers_mut();
        for (name, value) in [
            ("x-user-id", "first@example.com"),
            ("x-user-id", "second@example.com"),
            ("x-forwarded-for", "203.0.113.1"),
            ("x-forwarded-for", "203.0.113.2"),
        ] {
            h.append(name, HeaderValue::from_static(value));
        }
        let open = settings_with("");
        assert_eq!(
            caller_identity(&req, &open),
            ("user:second@example.com".to_owned(), false)
        );
        assert_eq!(client_address(&req, &open), "203.0.113.1");
        // signed: the last id with the last signature proves the caller, the first signature does not
        let secret = "made-up-secret";
        let sig = |user: &str| {
            let mut mac = Hmac::<Sha256>::new_from_slice(secret.as_bytes()).expect("a key");
            mac.update(user.as_bytes());
            hex(&mac.finalize().into_bytes())
        };
        let signed = settings_with(secret);
        let h = req.headers_mut();
        h.append(
            "x-user-sig",
            HeaderValue::from_str(&sig("first@example.com")).expect("hex"),
        );
        assert_eq!(caller_identity(&req, &signed).0, "addr:203.0.113.1");
        req.headers_mut().append(
            "x-user-sig",
            HeaderValue::from_str(&format!(" {} ", sig("second@example.com"))).expect("hex"),
        );
        assert_eq!(
            caller_identity(&req, &signed),
            ("user:second@example.com".to_owned(), true)
        );
        // a key last: its bucket, whatever came first
        let mut req = Request::new(axum::body::Body::empty());
        req.headers_mut()
            .append("authorization", HeaderValue::from_static("Basic x"));
        req.headers_mut().append(
            "authorization",
            HeaderValue::from_static("Bearer hx_live_Ab3_s"),
        );
        assert!(caller_identity(&req, &open).0.starts_with("key:"));
    }

    fn request(headers: &[(&str, &[u8])]) -> Request {
        let mut req = Request::new(axum::body::Body::empty());
        for (name, value) in headers {
            req.headers_mut().append(
                axum::http::HeaderName::from_bytes(name.as_bytes()).expect("a name"),
                HeaderValue::from_bytes(value).expect("a value"),
            );
        }
        req
    }

    #[test]
    fn buckets_are_counted_narrowest_first() {
        let s = settings_with("");
        let anonymous = request(&[("x-forwarded-for", b"198.51.100.40")]);
        assert_eq!(
            ordinary_buckets(&anonymous, &s),
            [
                ("addr:198.51.100.40".to_owned(), 5),
                ("global".to_owned(), 10)
            ]
        );
        let user = request(&[("x-user-id", b"u1"), ("x-forwarded-for", b"198.51.100.40")]);
        assert_eq!(
            ordinary_buckets(&user, &s),
            [
                ("user:u1".to_owned(), 5),
                ("addr:198.51.100.40".to_owned(), 10),
                ("global".to_owned(), 10)
            ]
        );
    }

    #[test]
    fn a_forwarded_address_is_believed_only_with_the_service_key() {
        let s = settings_with("");
        let console = |key: &[u8], ip: &[u8]| {
            request(&[
                ("x-forwarded-for", b"34.0.0.10"),
                ("x-api-key", key),
                (FORWARDED_CLIENT_HEADER, ip),
            ])
        };
        assert_eq!(
            auth_buckets(&console(b"svc-key", b" 198.51.100.20 "), &s),
            [
                ("auth:198.51.100.20".to_owned(), 2),
                ("global".to_owned(), 10)
            ]
        );
        let own = [
            ("auth:34.0.0.10".to_owned(), 2),
            ("addr:34.0.0.10".to_owned(), 10),
            ("global".to_owned(), 10),
        ];
        for (key, ip) in [
            (&b"wrong"[..], &b"198.51.100.20"[..]),
            (b"svc-ke", b"198.51.100.20"),
            (b"", b"198.51.100.20"),
            (b"svc-key", b""),
            (b"svc-key", b" \t"),
            (b"svc-key", b"198.51.100.20, 198.51.100.21"),
            (b"svc-key", &[b'1'; 65]),
        ] {
            assert_eq!(auth_buckets(&console(key, ip), &s), own, "{key:?} {ip:?}");
        }
        // 64 characters is still one address; the LAST key and address are the ones read
        assert_eq!(
            auth_buckets(&console(b"svc-key", &[b'1'; 64]), &s)[0].0,
            format!("auth:{}", "1".repeat(64))
        );
        let twice = request(&[
            ("x-api-key", b"svc-key"),
            ("x-api-key", b"wrong"),
            (FORWARDED_CLIENT_HEADER, b"198.51.100.20"),
        ]);
        assert_eq!(forwarded_client_address(&twice, &s), None);
        // no service key configured: never believed
        let open = Settings {
            mesh_api_key: Vec::new(),
            ..settings_with("")
        };
        assert_eq!(
            forwarded_client_address(&console(b"", b"198.51.100.20"), &open),
            None
        );
    }

    #[tokio::test]
    async fn with_every_bucket_off_the_store_is_never_asked() {
        // no store at all: asking it would be an error (a sign-in's 503); the original skips every bucket at 0
        let s = settings_with("");
        let counted = Mutex::new(Some(Vec::new()));
        let off = vec![("rl:auth:a:7".to_owned(), 0), ("rl:global:7".to_owned(), 0)];
        assert_eq!(count(&s, off, &counted).await, Ok(false));
        let on = vec![("rl:auth:a:7".to_owned(), 0), ("rl:global:7".to_owned(), 3)];
        assert!(count(&s, on, &counted).await.is_err());
    }

    #[test]
    fn a_clone_gives_back_what_was_counted_and_a_plan_made_again_its_buckets() {
        let plan = Plan {
            buckets: vec![
                ("rl:global:7".into(), 10),
                ("rl:addr:a:7".into(), 0),
                ("rl:user:u:7".into(), 5),
            ],
            auth: false,
            counted: Arc::default(),
        };
        let kept = plan.clone();
        assert_eq!(
            given_back(&kept.buckets, &kept.counted),
            ["rl:global:7", "rl:user:u:7"],
            "never counted: the buckets with a ceiling"
        );
        // what `enforce` does when Redis fails after the first count, and when it fails before any
        *plan.counted.lock().expect("lock") = Some(vec!["rl:global:7".into()]);
        assert_eq!(given_back(&kept.buckets, &kept.counted), ["rl:global:7"]);
        *plan.counted.lock().expect("lock") = Some(Vec::new());
        assert!(given_back(&kept.buckets, &kept.counted).is_empty());
    }
}
