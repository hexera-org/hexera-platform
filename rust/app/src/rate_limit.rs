//! The Python API's rate limiter (`api/middleware/hardening.py` `RateLimitMiddleware`), for the
//! routes Rust answers. Requests the front door hands to Python are counted by Python's own
//! middleware, so each request is counted once, in the same Redis counters (ADR-003): the key
//! `<REDIS_KEY_PREFIX>rl:<identity>:<minute>` (`adapters/rate_limit/redis.py`), expiring after 90 s.

use std::net::SocketAddr;
use std::sync::OnceLock;
use std::time::{SystemTime, UNIX_EPOCH};

use axum::extract::{ConnectInfo, Request};
use axum::http::{HeaderMap, HeaderValue, StatusCode};
use axum::response::Response;
use hmac::{Hmac, Mac};
use sha2::{Digest, Sha256};

use crate::python_api::{int_env, json, optional_env};

const WINDOW_TTL_SECONDS: i64 = 90;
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
    global: i64,
    address_ceiling: i64,
    trusted_hops: i64,
    user_token_secret: String,
    key_prefix: String,
    redis: Option<redis::Client>,
}

fn settings() -> Result<&'static Settings, String> {
    static S: OnceLock<Result<Settings, String>> = OnceLock::new();
    S.get_or_init(|| {
        Ok(Settings {
            per_caller: int_env("RATE_LIMIT_PER_MINUTE", "240")?,
            global: int_env("RATE_LIMIT_GLOBAL_PER_MINUTE", "12000")?,
            address_ceiling: int_env("RATE_LIMIT_ADDRESS_CEILING_PER_MINUTE", "2400")?,
            trusted_hops: int_env("RATE_LIMIT_TRUSTED_PROXY_HOPS", "1")?,
            user_token_secret: optional_env("USER_TOKEN_SECRET", ""),
            key_prefix: optional_env("REDIS_KEY_PREFIX", ""),
            redis: redis::Client::open(optional_env("REDIS_URL", "redis://localhost:6379/0")).ok(),
        })
    })
    .as_ref()
    .map_err(Clone::clone)
}

/// A header as Python reads it: the raw bytes decoded as latin-1.
fn latin1(headers: &HeaderMap, name: &str) -> String {
    headers
        .get(name)
        .map(|v| v.as_bytes().iter().map(|&b| char::from(b)).collect())
        .unwrap_or_default()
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
    let auth = latin1(req.headers(), "authorization");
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
    let user = latin1(req.headers(), "x-user-id");
    let user = py_strip(&user);
    if !user.is_empty() {
        if s.user_token_secret.is_empty() {
            return (format!("user:{user}"), false);
        }
        let sig = req
            .headers()
            .get("x-user-sig")
            .map(|v| v.as_bytes().trim_ascii())
            .unwrap_or_default();
        if let Ok(mut mac) = Hmac::<Sha256>::new_from_slice(s.user_token_secret.as_bytes()) {
            mac.update(user.as_bytes());
            if !sig.is_empty() && hex(&mac.finalize().into_bytes()).as_bytes() == sig {
                return (format!("user:{user}"), true);
            }
        }
    }
    (format!("addr:{}", client_address(req, s)), false)
}

/// What one request is counted against: `(Redis key, ceiling)` per bucket, in the original's order.
pub struct Plan {
    buckets: Vec<(String, i64)>,
    now: f64,
}

/// Decide the buckets from the request alone (no I/O), so the request is not held across awaits.
/// `None` when the request is not limited (exempt path, limits off, settings unreadable).
pub fn plan(req: &Request) -> Option<Plan> {
    let s = settings().ok()?;
    let limits = [s.per_caller, s.global, s.address_ceiling];
    let path = req.uri().path();
    if limits.iter().all(|&c| c <= 0)
        || EXEMPT_PATHS
            .iter()
            .any(|p| path == *p || path.starts_with(&format!("{p}/")))
    {
        return None;
    }
    let (ident, proven) = caller_identity(req, s);
    let mut buckets = vec![("global".to_owned(), s.global)];
    if ident.starts_with("addr:") {
        let on: Vec<i64> = [s.per_caller, s.address_ceiling]
            .into_iter()
            .filter(|&c| c > 0)
            .collect();
        buckets.push((ident, on.into_iter().min().unwrap_or(0)));
    } else {
        if !proven {
            buckets.push((
                format!("addr:{}", client_address(req, s)),
                s.address_ceiling,
            ));
        }
        buckets.push((ident, s.per_caller));
    }
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .ok()?
        .as_secs_f64();
    let window = (now / 60.0).floor() as i64;
    let buckets = buckets
        .into_iter()
        .map(|(bucket, ceiling)| (format!("{}rl:{bucket}:{window}", s.key_prefix), ceiling))
        .collect();
    Some(Plan { buckets, now })
}

/// Count the request: `Some(429 response)` when it is over a limit, `None` to go on. Fails open, as
/// the original does, when Redis cannot be reached.
pub async fn enforce(plan: Option<Plan>) -> Option<Response> {
    let Plan { buckets, now } = plan?;
    let s = settings().ok()?;
    let mut conn = s
        .redis
        .as_ref()?
        .get_multiplexed_async_connection()
        .await
        .ok()?;
    for (key, ceiling) in buckets {
        if ceiling <= 0 {
            continue;
        }
        let n: i64 = redis::cmd("INCR")
            .arg(&key)
            .query_async(&mut conn)
            .await
            .ok()?;
        if n == 1 {
            let _: () = redis::cmd("EXPIRE")
                .arg(&key)
                .arg(WINDOW_TTL_SECONDS)
                .query_async(&mut conn)
                .await
                .ok()?;
        }
        if n > ceiling {
            let retry = 60 - (now % 60.0) as i64;
            let body = serde_json::json!({"detail": "Rate limit exceeded, retry shortly"});
            let mut res = json(StatusCode::TOO_MANY_REQUESTS, &body);
            if let Ok(v) = HeaderValue::from_str(&retry.to_string()) {
                res.headers_mut().insert("retry-after", v);
            }
            return Some(res);
        }
    }
    None
}

/// Give back the count `enforce` made for a request a unit hands to the original only after counting it (the original's
/// middleware counts every request it receives: one request, one count). The request's buckets as `plan` names them
/// now; every one with a ceiling was counted when `enforce` let the request through.
pub async fn refund(plan: Option<Plan>) {
    let Some(Plan { buckets, .. }) = plan else {
        return;
    };
    let Some(s) = settings().ok() else { return };
    let Some(client) = s.redis.as_ref() else {
        return;
    };
    let Ok(mut conn) = client.get_multiplexed_async_connection().await else {
        return;
    };
    for (key, ceiling) in buckets {
        if ceiling > 0 {
            let _: Result<i64, _> = redis::cmd("DECR").arg(&key).query_async(&mut conn).await;
        }
    }
}
