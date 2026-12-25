//! The one Redis client every Rust site uses: `REDIS_URL` read as the Python client that site mirrors reads it, and
//! pooled as that client pools.
//!
//! - `Profile::Sync`/`Profile::Async` are `adapters/_shared/redis_client.sync_client(**kwargs)` and
//!   `async_client(**kwargs)`: redis-py 5.2.1's `ConnectionPool.from_url` (`parse_url`, then the connection class's
//!   own defaults), with the kwargs' `socket_connect_timeout`/`socket_timeout`.
//! - `Profile::Broker` is Celery's broker connection: kombu 5.4.2's URL reading (`kombu.utils.url.url_to_parts` and
//!   `parse_url`, `Connection._init_params`, `redis.Channel._connparams`) with celery_app's transport options
//!   (10 s connect, 30 s socket, TCP keepalive 60/15/4, a PING before using a connection idle 25 s, a command that
//!   times out sent again once on a new connection, as `retry_on_timeout=True` does).
//! - `Profile::Backend` is Celery's Redis result backend (`parse_backend`: kombu's pieces of the URL, `localhost` where
//!   it names no host, `redis_backend_use_ssl` overridden key by key by a `rediss` URL's own `ssl_*`; 10 s connect,
//!   Celery's 120 s socket timeout, the kernel's keepalive, a 25 s health check, `retry_on_timeout`), which
//!   queue/backend.rs drives as Celery's result consumer does before every publish.
//!
//! Every connection is set up as redis-py 5.2.1 sets it up (`py_conn`): AUTH (again with the password alone after
//! `wrong number of arguments for 'auth'`), the health PING where it is due (Celery's profiles: a new connection
//! without a password; against a server that closes the socket at that PING, redis-py's recursion, raised as
//! `RecursionError` past `py_conn::MAX_CONNECTS` sockets), CLIENT SETINFO LIB-NAME redis-py and LIB-VER 5.2.1 (the
//! asyncio client pipelines them with SELECT), SELECT; then the socket goes to redis-rs, which sends nothing of its own
//! (`disable-client-setinfo`). A failure there, and a failed connect or TLS handshake, carries redis-py's class and
//! words (`py_error`: `Error 111 connecting to host:port. Connection refused.`, `invalid username-password pair ...`,
//! `Invalid Database`, `Error 1 connecting to host:port. [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed:
//! self-signed certificate (_ssl.c:1010).` and the rest of OpenSSL's reasons webpki's refusals map to). A connection
//! taken again whose server closed it is connected again as the same connection object (`Conn::prepare`, its health
//! clock carried over), and `Conn::check_health` is redis-py's `check_health` with its `Retry`.
//!
//! A URL either reads exactly as Python reads it, or it is refused here: `unsupported()` names why, and
//! `python_when_unsupported` then hands every request to the Python API, so nothing Rust answers runs on settings
//! Python would not use (or on a URL Python itself fails on). Tabs, carriage returns and newlines are deleted first, as
//! `urlsplit` deletes them. Refused: any other character outside printable ASCII, query
//! parameters other than `db`, `username`, `password`, `ssl_cert_reqs`, `ssl_check_hostname`, `ssl_ca_certs`,
//! `ssl_certfile` with `ssl_keyfile`, and `socket_keepalive`/`retry_on_timeout`/`health_check_interval` at their
//! defaults (redis-py), or other than `ssl_cert_reqs`, `ssl_ca_certs`, `ssl_certfile` with `ssl_keyfile` (kombu, which
//! refuses every other key itself); a negative db, a username with no password, a host with a zone id, a unix socket
//! with no path (and any unix socket for the broker); `ssl_cert_reqs=none` with the host checked (Python's
//! `ssl.SSLContext` raises on every connect); a `rediss` URL with no valid `ssl_cert_reqs` (Celery's result backend
//! raises on it, so Python dispatches no task).
//!
//! The URL every client dials is settings/providers.py's `redis_connection_url()` (pen test B-08): `REDIS_URL` with
//! `REDIS_PASSWORD` (stripped as `str.strip` strips) put in its authority unless it carries credentials, and under
//! `REDIS_TLS` the `rediss` scheme, built by rust/redis-connection-rs (`connection_url`, gated exact against
//! settings/redis_connection.py; urlsplit's normalising included, so `"  REDIS://h"` with a password dials). Under
//! `REDIS_TLS` the TLS keyword arguments (`ssl_options`: CERT_REQUIRED, `REDIS_TLS_CHECK_HOSTNAME`, and
//! `REDIS_TLS_CA_CERT_FILE` when set) go where Python sends them: redis-py's `from_url` kwargs, each overridden by the
//! URL's own query key; kombu's `broker_use_ssl`, which a URL with any `ssl_*` key replaces whole; Celery's
//! `redis_backend_use_ssl`, whose CERT_REQUIRED satisfies the result backend's `ssl_cert_reqs` rule unless the URL's
//! own `ssl_cert_reqs` stands. The asyncio client is given `ssl_cert_reqs` as its string (`async_ssl_options()`, main
//! #698: redis-py 5.2.1's asyncio `RedisSSLContext` sets `cert_reqs` only from a str), so it connects as the blocking
//! client does. The CA file is added to the platform's roots, as
//! `ssl.create_default_context()` then `load_verify_locations` add it. A setting `bool_env` refuses, a value that is
//! not UTF-8 or a URL `connection_url` raises on is refused here. `REDIS_TLS` without a CA file is
//! runtime/startup.py's ConfigurationError: the Python API never listens, so the front door (original.rs) does not
//! start either; nothing more is checked here (the startup checks are a lift item, REMAINING.md).
//!
//! The pool is redis-py's: connections are taken last-released-first, a new one made when none is free; one whose
//! server closed it while it sat in the pool is replaced on taking (`ConnectionPool.get_connection`'s `can_read`
//! check); one that failed (a transport error or a timeout, not an error reply) or whose command was abandoned is never
//! put back, so the next use connects again (an error reply redis-py raises as a ConnectionError, such as LOADING or
//! NOAUTH, drops it too). Sites whose Python makes a new client at every call (`fence.revoke`, `talk_order`) take
//! `get_unpooled_connection`, a connection of their own. Left different, by structure: a socket the server closed is
//! seen through the connection's task (a scheduling delay after the FIN, where the blocking client's `can_read` reads
//! the socket itself; the asyncio pool has the same window); a command's timeout bounds its whole reply, where the
//! blocking client's `settimeout` bounds each read (the set-up's reads are bounded one by one); the pooled broker
//! connection (control.rs) checks its health at checkout, not before each command (queue/publish.rs checks before
//! each); rustls' certificate checks are webpki's (a self-signed CA:TRUE server certificate, a v1 certificate or a CN-only name are
//! refused where OpenSSL accepts them; an intermediate-only `ssl_ca_certs` is accepted where OpenSSL refuses it; no
//! DHE or CBC suites). TLS is rustls with the platform's roots plus `ssl_ca_certs`, checking the
//! chain unless `ssl_cert_reqs=none` and the host name only with `ssl_check_hostname=true` (redis-py's default is not
//! to check it).

use std::collections::HashMap;
use std::io;
use std::pin::Pin;
use std::sync::atomic::{AtomicBool, AtomicI32, Ordering};
use std::sync::{Arc, Mutex, OnceLock};
use std::task::{Context, Poll};
use std::time::{Duration, Instant};

use axum::extract::{Request, State};
use axum::middleware::Next;
use axum::response::Response;
use redis::aio::{ConnectionLike, MultiplexedConnection};
use redis::{Cmd, ErrorKind, RedisError, RedisFuture, RedisResult, Value};
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::CryptoProvider;
use rustls::pki_types::pem::PemObject;
use rustls::pki_types::{CertificateDer, PrivateKeyDer, ServerName, UnixTime};
use rustls::{CertificateError, DigitallySignedStruct, RootCertStore, SignatureScheme};
use tokio::io::{AsyncRead, AsyncWrite, ReadBuf};

use crate::original::{self, Original};
use crate::python_api::optional_env;
use model_inference::settings::bool_env;
use redis_connection_rs::port as redis_connection;

// ------------------------------------------------------------------------------------------------------ profiles

/// Which Python client a site mirrors, with that client's timeouts (milliseconds; `None` waits for ever).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash)]
pub enum Profile {
    /// `sync_client(socket_connect_timeout=.., socket_timeout=..)`: redis-py's blocking connection.
    Sync {
        connect_ms: Option<u64>,
        socket_ms: Option<u64>,
    },
    /// `async_client(socket_connect_timeout=.., socket_timeout=..)`: redis-py's asyncio connection.
    Async {
        connect_ms: Option<u64>,
        socket_ms: Option<u64>,
    },
    /// Celery's broker (kombu's Redis transport with celery_app's transport options).
    Broker,
    /// Celery's Redis result backend (`RedisBackend.connparams`: celery_app's `redis_socket_connect_timeout` 10 s,
    /// Celery's `redis_socket_timeout` 120 s, `redis_socket_keepalive` with the kernel's own probes,
    /// `redis_retry_on_timeout`, `redis_backend_health_check_interval` 25 s).
    Backend,
}

/// `sync_client()`: no timeouts.
pub const SYNC: Profile = Profile::Sync {
    connect_ms: None,
    socket_ms: None,
};
/// `async_client()`: no timeouts.
pub const ASYNC: Profile = Profile::Async {
    connect_ms: None,
    socket_ms: None,
};
/// Celery's broker connection.
pub const BROKER: Profile = Profile::Broker;
/// Celery's result backend connection.
pub const BACKEND: Profile = Profile::Backend;

/// `sync_client(socket_connect_timeout=connect_s, socket_timeout=socket_s)`.
pub const fn sync_timeouts(connect_s: u64, socket_s: u64) -> Profile {
    Profile::Sync {
        connect_ms: Some(connect_s * 1000),
        socket_ms: Some(socket_s * 1000),
    }
}

/// `async_client(socket_connect_timeout=connect_s, socket_timeout=socket_s)`.
pub const fn async_timeouts(connect_s: u64, socket_s: u64) -> Profile {
    Profile::Async {
        connect_ms: Some(connect_s * 1000),
        socket_ms: Some(socket_s * 1000),
    }
}

/// celery_app's BROKER_CONNECT_TIMEOUT_SECONDS, BROKER_SOCKET_TIMEOUT_SECONDS and BROKER_HEALTH_CHECK_SECONDS.
const BROKER_CONNECT: Duration = Duration::from_secs(10);
const BROKER_SOCKET: Duration = Duration::from_secs(30);
const BROKER_HEALTH: Duration = Duration::from_secs(25);
/// Celery's `redis_socket_timeout` default, which celery_app keeps for the result backend.
const BACKEND_SOCKET: Duration = Duration::from_secs(120);
/// celery_app's `_keepalive_options()`: TCP_KEEPIDLE 60, TCP_KEEPINTVL 15, TCP_KEEPCNT 4.
const KEEPALIVE: (u64, u64, u32) = (60, 15, 4);

/// TCP keepalive as a profile's connection sets it.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Keepalive {
    Off,
    /// SO_KEEPALIVE with the kernel's probe timings (`socket_keepalive=True`, no options).
    Kernel,
    /// SO_KEEPALIVE with celery_app's `_keepalive_options()`.
    Celery,
}

impl Profile {
    fn kombu(self) -> bool {
        matches!(self, Profile::Broker)
    }

    /// Celery's (the broker's or the result backend's): `retry_on_timeout` and a 25 s health check.
    fn celery(self) -> bool {
        matches!(self, Profile::Broker | Profile::Backend)
    }

    /// redis-py's `health_check_interval` (0 for redis_client's own clients).
    fn health(self) -> Option<Duration> {
        self.celery().then_some(BROKER_HEALTH)
    }

    /// `Retry(NoBackoff(), n)`'s n: 1 with `retry_on_timeout`, else 0.
    fn retries(self) -> u32 {
        u32::from(self.celery())
    }

    fn keepalive(self) -> Keepalive {
        match self {
            Profile::Broker => Keepalive::Celery,
            Profile::Backend => Keepalive::Kernel,
            _ => Keepalive::Off,
        }
    }

    /// `socket_connect_timeout`, which redis-py takes from `socket_timeout` when it is not given.
    fn connect(self) -> Option<Duration> {
        match self {
            Profile::Sync {
                connect_ms,
                socket_ms,
            }
            | Profile::Async {
                connect_ms,
                socket_ms,
            } => connect_ms.or(socket_ms).map(Duration::from_millis),
            Profile::Broker | Profile::Backend => Some(BROKER_CONNECT),
        }
    }

    fn socket(self) -> Option<Duration> {
        match self {
            Profile::Sync { socket_ms, .. } | Profile::Async { socket_ms, .. } => {
                socket_ms.map(Duration::from_millis)
            }
            Profile::Broker => Some(BROKER_SOCKET),
            Profile::Backend => Some(BACKEND_SOCKET),
        }
    }

    /// asyncio's `open_connection` (address tries and the TLS handshake together) runs under the connect timeout; the
    /// blocking connection bounds each address's TCP connect by it and the handshake by the socket timeout.
    fn asyncio(self) -> bool {
        matches!(self, Profile::Async { .. })
    }
}

// --------------------------------------------------------------------------------------------------- the target

/// Where and how to connect, as the Python client would.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Target {
    pub addr: Addr,
    pub tls: Option<Tls>,
    pub db: i64,
    pub username: Option<String>,
    pub password: Option<String>,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Addr {
    Tcp { host: String, port: u16 },
    Unix(String),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum CertReqs {
    None,
    Optional,
    Required,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct Tls {
    pub reqs: CertReqs,
    pub check_hostname: bool,
    pub ca_certs: Option<String>,
    /// `ssl_certfile` and `ssl_keyfile`.
    pub client: Option<(String, String)>,
}

/// The URL's pieces as Python 3.12's `urllib.parse.urlsplit` cuts them (the URL already known to be printable ASCII
/// and to start with `<scheme>://`).
struct Split<'u> {
    netloc: &'u str,
    path: &'u str,
    query: &'u str,
}

fn split(rest: &str) -> Result<Split<'_>, String> {
    // `_splitnetloc`: the netloc runs to the first '/', '?' or '#'
    let end = rest.find(['/', '?', '#']).unwrap_or(rest.len());
    let (netloc, mut tail) = rest.split_at(end);
    if netloc.contains('[') != netloc.contains(']') {
        return Err("Invalid IPv6 URL".to_owned());
    }
    if let Some((before, _)) = tail.split_once('#') {
        tail = before;
    }
    let (path, query) = tail.split_once('?').unwrap_or((tail, ""));
    Ok(Split {
        netloc,
        path,
        query,
    })
}

/// `SplitResult`'s `username`, `password`, `hostname` and `port` properties (with `_check_bracketed_netloc`): the
/// hostname lowercased up to a '%', a bracketed one an IPv6 address; `Err` where Python raises (or for a bracket in
/// the credentials or an IPv6 zone, which are refused here).
type Netloc = (Option<String>, Option<String>, Option<String>, Option<u16>);

fn netloc(netloc: &str) -> Result<Netloc, String> {
    let (userinfo, hostinfo) = match netloc.rsplit_once('@') {
        Some((u, h)) => (Some(u), h),
        None => (None, netloc),
    };
    let (username, password) = match userinfo {
        Some(u) => match u.split_once(':') {
            Some((name, pw)) => (Some(name.to_owned()), Some(pw.to_owned())),
            None => (Some(u.to_owned()), None),
        },
        None => (None, None),
    };
    if userinfo.is_some_and(|u| u.contains(['[', ']'])) {
        return Err("a bracket in the URL's credentials".to_owned());
    }
    let (hostname, port) = match hostinfo.split_once('[') {
        Some((before, bracketed)) => {
            if !before.is_empty() {
                return Err("Invalid IPv6 URL".to_owned());
            }
            let (inside, after) = bracketed
                .split_once(']')
                .ok_or_else(|| "Invalid IPv6 URL".to_owned())?;
            if !after.is_empty() && !after.starts_with(':') {
                return Err("Invalid IPv6 URL".to_owned());
            }
            if inside.parse::<std::net::Ipv6Addr>().is_err() {
                return Err(format!(
                    "a bracketed host that is not a plain IPv6 address: {inside:?}"
                ));
            }
            let port = after.strip_prefix(':').unwrap_or_default();
            (inside.to_owned(), port)
        }
        None => match hostinfo.split_once(':') {
            Some((h, p)) => (h.to_owned(), p),
            None => (hostinfo.to_owned(), ""),
        },
    };
    let hostname = if hostname.is_empty() {
        None
    } else {
        match hostname.split_once('%') {
            Some((left, right)) => Some(format!("{}%{right}", left.to_ascii_lowercase())),
            None => Some(hostname.to_ascii_lowercase()),
        }
    };
    let port = if port.is_empty() {
        None
    } else if port.bytes().all(|b| b.is_ascii_digit()) {
        let digits = port.trim_start_matches('0');
        match digits.parse::<u32>() {
            Ok(n) if n <= 65_535 => Some(n as u16),
            _ if digits.is_empty() => Some(0),
            _ => return Err("Port out of range 0-65535".to_owned()),
        }
    } else {
        return Err(format!(
            "Port could not be cast to integer value as {port:?}"
        ));
    };
    Ok((username, password, hostname, port))
}

/// `urllib.parse.unquote_to_bytes` of an ASCII run.
fn unquote_bytes(s: &str) -> Vec<u8> {
    let mut parts = s.split('%');
    let mut out = parts.next().unwrap_or_default().as_bytes().to_vec();
    for item in parts {
        let b = item.as_bytes();
        let hex = |c: u8| char::from(c).to_digit(16);
        match (
            b.first().copied().and_then(hex),
            b.get(1).copied().and_then(hex),
        ) {
            (Some(hi), Some(lo)) => {
                out.push((hi * 16 + lo) as u8);
                out.extend_from_slice(&b[2..]);
            }
            _ => {
                out.push(b'%');
                out.extend_from_slice(b);
            }
        }
    }
    out
}

/// `urllib.parse.unquote(s)` (utf-8, errors='replace'): each ASCII run unquoted and decoded, other text as it is.
pub(crate) fn unquote(s: &str) -> String {
    if !s.contains('%') {
        return s.to_owned();
    }
    let mut out = String::new();
    let mut run = String::new();
    for c in s.chars() {
        if c.is_ascii() {
            run.push(c);
        } else {
            if !run.is_empty() {
                out.push_str(&String::from_utf8_lossy(&unquote_bytes(&run)));
                run.clear();
            }
            out.push(c);
        }
    }
    if !run.is_empty() {
        out.push_str(&String::from_utf8_lossy(&unquote_bytes(&run)));
    }
    out
}

/// `urllib.parse.parse_qsl(query)` (blank values dropped, '+' a space, names and values unquoted once).
fn parse_qsl(query: &str) -> Vec<(String, String)> {
    let mut out = Vec::new();
    for piece in query.split('&') {
        let Some((name, value)) = piece.split_once('=') else {
            continue;
        };
        if value.is_empty() {
            continue;
        }
        out.push((
            unquote(&name.replace('+', " ")),
            unquote(&value.replace('+', " ")),
        ));
    }
    out
}

/// Python's `int(s)` (base 10) on a str.
#[derive(Debug, PartialEq, Eq)]
enum PyInt {
    Int(i64),
    /// `int()` raises ValueError.
    Invalid,
    /// Text `int()` may read but this does not (non-ASCII digits or spaces, or past 64 bits).
    Unread,
}

fn py_int(s: &str) -> PyInt {
    if !s.is_ascii() {
        return PyInt::Unread;
    }
    // (CPython's `int()` strips only these from ASCII text, not the \x1c-\x1f that `str.isspace` names)
    let t = s.trim_matches([' ', '\t', '\n', '\x0b', '\x0c', '\r']);
    let (negative, digits) = match t.as_bytes().first() {
        Some(b'-') => (true, &t[1..]),
        Some(b'+') => (false, &t[1..]),
        _ => (false, t),
    };
    let b = digits.as_bytes();
    let well_formed = !b.is_empty()
        && b.first().is_some_and(u8::is_ascii_digit)
        && b.last().is_some_and(u8::is_ascii_digit)
        && b.iter().all(|c| c.is_ascii_digit() || *c == b'_')
        && !digits.contains("__");
    if !well_formed {
        return PyInt::Invalid;
    }
    let plain: String = digits.chars().filter(|c| *c != '_').collect();
    match plain.parse::<i64>() {
        Ok(n) if negative => PyInt::Int(-n),
        Ok(n) => PyInt::Int(n),
        Err(_) => PyInt::Unread,
    }
}

/// redis-py's `to_bool` of a value that is not blank.
fn to_bool(value: &str) -> Result<bool, String> {
    if !value.is_ascii() {
        return Err("a non-ASCII boolean".to_owned());
    }
    Ok(!matches!(
        value.to_ascii_uppercase().as_str(),
        "0" | "F" | "FALSE" | "N" | "NO"
    ))
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum Scheme {
    Redis,
    Rediss,
    Unix,
}

/// The scheme (redis-py's `startswith` test on the URL as given) and what follows `//`, with the tabs, carriage
/// returns and newlines Python 3.12's `urlsplit` deletes wherever they stand (a secret written with `echo` ends in
/// one); any other character outside printable ASCII is refused.
fn scheme(url: &str) -> Result<(Scheme, String), String> {
    for (prefix, scheme) in [
        ("redis://", Scheme::Redis),
        ("rediss://", Scheme::Rediss),
        ("unix://", Scheme::Unix),
    ] {
        if let Some(rest) = url.strip_prefix(prefix) {
            let rest: String = rest
                .chars()
                .filter(|c| !matches!(c, '\t' | '\r' | '\n'))
                .collect();
            if let Some(bad) = rest.chars().find(|c| !('!'..='~').contains(c)) {
                return Err(format!(
                    "REDIS_URL holds {bad:?}, a character outside printable ASCII"
                ));
            }
            return Ok((scheme, rest));
        }
    }
    Err(
        "Redis URL must specify one of the following schemes (redis://, rediss://, unix://)"
            .to_owned(),
    )
}

/// A host the connect and the TLS name can take as Python gives it (letters, digits, '-', '.', '_', or an IPv6
/// address).
fn checked_host(host: String, tls: bool) -> Result<String, String> {
    let plain = !host.is_empty()
        && host
            .bytes()
            .all(|b| b.is_ascii_alphanumeric() || matches!(b, b'-' | b'.' | b'_'));
    if !plain && host.parse::<std::net::Ipv6Addr>().is_err() {
        return Err(format!(
            "a host this client does not resolve as Python does: {host:?}"
        ));
    }
    if tls && ServerName::try_from(host.clone()).is_err() {
        return Err(format!("a TLS host name rustls refuses: {host:?}"));
    }
    Ok(host)
}

fn finish(
    addr: Addr,
    tls: Option<Tls>,
    db: i64,
    username: Option<String>,
    password: Option<String>,
) -> Result<Target, String> {
    if db < 0 {
        return Err(format!(
            "db {db}: Redis refuses a negative SELECT on every connect"
        ));
    }
    if username.is_some() && password.is_none() {
        return Err("a username with no password (redis-py sends AUTH <user> None)".to_owned());
    }
    if let Some(t) = &tls
        && t.reqs == CertReqs::None
        && t.check_hostname
    {
        return Err(
            "ssl_cert_reqs=none with the host name checked: ssl.SSLContext raises on every connect"
                .to_owned(),
        );
    }
    Ok(Target {
        addr,
        tls,
        db,
        username,
        password,
    })
}

/// redis-py 5.2.1's `ConnectionPool.from_url(url)` with the connection class's defaults (the same in the blocking
/// and the asyncio client for every URL read here).
pub(crate) fn parse_redis_py(url: &str, ssl: Option<&SslOptions>) -> Result<Target, String> {
    let (scheme, rest) = scheme(url)?;
    if ssl.is_some() && scheme != Scheme::Rediss {
        // the TLS keyword arguments reach a plain or unix connection, which takes none of them
        return Err(
            "AbstractConnection.__init__() got an unexpected keyword argument 'ssl_cert_reqs'"
                .to_owned(),
        );
    }
    let s = split(&rest)?;
    let (url_user, url_password, hostname, port) = netloc(s.netloc)?;
    let mut seen: Vec<String> = Vec::new();
    let mut db = None;
    let (mut username, mut password) = (None, None);
    // `from_url(url, **kwargs)`: the TLS keyword arguments first, each overridden by the URL's own query key
    let (mut reqs, mut check_hostname, mut ca_certs, mut certfile, mut keyfile) = match ssl {
        Some(o) => (o.reqs, o.check_hostname, o.ca_certs.clone(), None, None),
        None => (CertReqs::Required, false, None, None, None),
    };
    let tls_only = |name: &str| {
        if scheme == Scheme::Rediss {
            Ok(())
        } else {
            Err(format!(
                "AbstractConnection.__init__() got an unexpected keyword argument '{name}'"
            ))
        }
    };
    for (name, value) in parse_qsl(s.query) {
        // `parse_qs` keeps every value; `parse_url` reads the first, unquoted once more
        if seen.contains(&name) {
            continue;
        }
        seen.push(name.clone());
        let value = unquote(&value);
        match name.as_str() {
            "db" => match py_int(&value) {
                PyInt::Int(n) => db = Some(n),
                PyInt::Invalid => {
                    return Err("Invalid value for 'db' in connection URL.".to_owned());
                }
                PyInt::Unread => {
                    return Err(format!("a db this does not read as int() does: {value:?}"));
                }
            },
            "socket_keepalive" | "retry_on_timeout" => {
                if to_bool(&value)? {
                    return Err(format!("{name}={value}"));
                }
            }
            "health_check_interval" => match py_int(&value) {
                PyInt::Int(0) => {}
                PyInt::Invalid => {
                    return Err(
                        "Invalid value for 'health_check_interval' in connection URL.".to_owned(),
                    );
                }
                _ => return Err(format!("health_check_interval={value}")),
            },
            "username" => username = Some(value),
            "password" => password = Some(value),
            "ssl_cert_reqs" => {
                tls_only(&name)?;
                reqs = match value.as_str() {
                    "none" => CertReqs::None,
                    "optional" => CertReqs::Optional,
                    "required" => CertReqs::Required,
                    _ => {
                        return Err(format!(
                            "Invalid SSL Certificate Requirements Flag: {value}"
                        ));
                    }
                };
            }
            "ssl_check_hostname" => {
                tls_only(&name)?;
                check_hostname = to_bool(&value)?;
            }
            "ssl_ca_certs" => {
                tls_only(&name)?;
                ca_certs = Some(value);
            }
            "ssl_certfile" => {
                tls_only(&name)?;
                certfile = Some(value);
            }
            "ssl_keyfile" => {
                tls_only(&name)?;
                keyfile = Some(value);
            }
            _ => {
                return Err(format!(
                    "the query parameter {name:?}, which this client does not model"
                ));
            }
        }
    }
    // `if url.username:` / `if url.password:` (the URL's, when not empty, over the query's)
    if let Some(u) = url_user.filter(|u| !u.is_empty()) {
        username = Some(unquote(&u));
    }
    if let Some(p) = url_password.filter(|p| !p.is_empty()) {
        password = Some(unquote(&p));
    }
    if scheme == Scheme::Unix {
        if s.path.is_empty() {
            return Err("a unix socket with no path".to_owned());
        }
        return finish(
            Addr::Unix(unquote(s.path)),
            None,
            db.unwrap_or(0),
            username,
            password,
        );
    }
    let host = match hostname {
        Some(h) => unquote(&h),
        None => "localhost".to_owned(),
    };
    let host = checked_host(host, scheme == Scheme::Rediss)?;
    let port = port.filter(|p| *p != 0).unwrap_or(6379);
    // the path's digits when the query named no db, and nothing when int() refuses them
    let db = match db {
        Some(n) => n,
        None if !s.path.is_empty() => match py_int(&unquote(s.path).replace('/', "")) {
            PyInt::Int(n) => n,
            PyInt::Invalid => 0,
            PyInt::Unread => {
                return Err(format!(
                    "a path db this does not read as int() does: {:?}",
                    s.path
                ));
            }
        },
        None => 0,
    };
    let tls = match scheme {
        Scheme::Rediss => {
            let client = match (certfile, keyfile) {
                (Some(c), Some(k)) => Some((c, k)),
                (None, None) => None,
                _ => return Err("ssl_certfile without ssl_keyfile, or the reverse".to_owned()),
            };
            Some(Tls {
                reqs,
                check_hostname,
                ca_certs,
                client,
            })
        }
        _ => None,
    };
    finish(Addr::Tcp { host, port }, tls, db, username, password)
}

/// kombu 5.4.2 as Celery's broker reads the URL: `url_to_parts` (the URL re-read as `http://`, every part unquoted
/// once), `parse_url`'s `ssl_*` keys, `Connection._init_params` (a `rediss` URL with no `ssl_*` key connects with
/// `ssl_cert_reqs=CERT_NONE`) and `redis.Channel._connparams` (host `127.0.0.1` and port 6379 when none,
/// `_prepare_virtual_host`'s db).
pub(crate) fn parse_kombu(url: &str, ssl: Option<&SslOptions>) -> Result<Target, String> {
    let (scheme, rest) = scheme(url)?;
    if scheme == Scheme::Unix {
        return Err("KeyError: 'No such transport: unix'".to_owned());
    }
    if url.contains(';') {
        return Err("a ';' (kombu reads the URL as a list of failover hosts)".to_owned());
    }
    let s = split(&rest)?;
    let (user, password, hostname, port) = netloc(s.netloc)?;
    let some = |v: Option<String>| v.map(|v| unquote(&v)).filter(|v| !v.is_empty());
    // `dict(parse_qsl(query))`: the last value of a name wins
    let mut query: Vec<(String, String)> = Vec::new();
    for (name, value) in parse_qsl(s.query) {
        query.retain(|(n, _)| *n != name);
        query.push((name, value));
    }
    let mut ssl_keys = false;
    let (mut reqs, mut ca_certs, mut certfile, mut keyfile) =
        (CertReqs::Required, None, None, None);
    for (name, value) in query {
        if !name.starts_with("ssl_") {
            return Err(format!(
                "Connection._init_params() got an unexpected keyword argument '{name}'"
            ));
        }
        ssl_keys = true;
        match name.as_str() {
            "ssl_cert_reqs" => {
                reqs = match value.as_str() {
                    "CERT_REQUIRED" | "required" => CertReqs::Required,
                    "CERT_OPTIONAL" | "optional" => CertReqs::Optional,
                    "CERT_NONE" | "none" => CertReqs::None,
                    _ => return Err(format!("KeyError: '{value}'")),
                }
            }
            "ssl_ca_certs" => ca_certs = Some(value),
            "ssl_certfile" => certfile = Some(value),
            "ssl_keyfile" => keyfile = Some(value),
            _ => {
                return Err(format!(
                    "the broker's {name}, which this client does not model"
                ));
            }
        }
    }
    let host = some(hostname).unwrap_or_else(|| "127.0.0.1".to_owned());
    let tls = scheme == Scheme::Rediss || ssl_keys || ssl.is_some();
    let host = checked_host(host, tls)?;
    let port = port.filter(|p| *p != 0).unwrap_or(6379);
    let path = s.path.strip_prefix('/').unwrap_or(s.path);
    let vhost = unquote(path);
    let db = if vhost.is_empty() || vhost == "/" {
        0
    } else {
        let v = vhost.strip_prefix('/').unwrap_or(&vhost);
        match py_int(v) {
            PyInt::Int(n) => n,
            PyInt::Invalid => {
                return Err(format!("Database is int between 0 and limit - 1, not {v}"));
            }
            PyInt::Unread => {
                return Err(format!(
                    "a broker db this does not read as int() does: {v:?}"
                ));
            }
        }
    };
    let tls = if tls {
        let client = match (certfile, keyfile) {
            (Some(c), Some(k)) => Some((c, k)),
            (None, None) => None,
            _ => return Err("ssl_certfile without ssl_keyfile, or the reverse".to_owned()),
        };
        // the URL's `ssl_*` keys replace `broker_use_ssl` whole (`params.update(dictfilter(url_params))`); with
        // neither, a `rediss` URL connects with CERT_NONE (`_init_params`)
        Some(match ssl {
            Some(o) if !ssl_keys => Tls {
                reqs: o.reqs,
                check_hostname: o.check_hostname,
                ca_certs: o.ca_certs.clone(),
                client,
            },
            _ => Tls {
                reqs: if ssl_keys { reqs } else { CertReqs::None },
                check_hostname: false,
                ca_certs,
                client,
            },
        })
    } else {
        None
    };
    finish(
        Addr::Tcp { host, port },
        tls,
        db,
        some(user),
        some(password),
    )
}

/// Celery's Redis result backend as it reads the URL (`RedisBackend._params_from_url` over `connparams`): kombu's
/// `url_to_parts` pieces (so kombu's reading's address, db and credentials, except that a URL with no host dials
/// `localhost`, Celery's `redis_host` default, where kombu dials 127.0.0.1), and on a `rediss` URL `SSLConnection` with
/// `redis_backend_use_ssl`'s keyword arguments, each overridden by the URL's own `ssl_*` key (unquoted once more).
pub(crate) fn parse_backend(url: &str, ssl: Option<&SslOptions>) -> Result<Target, String> {
    let kombu = parse_kombu(url, ssl)?;
    let (scheme, rest) = scheme(url)?;
    let s = split(&rest)?;
    let hostname = netloc(s.netloc)?.2;
    let addr = match (
        &kombu.addr,
        hostname.map(|h| unquote(&h)).filter(|h| !h.is_empty()),
    ) {
        (Addr::Tcp { port, .. }, None) => Addr::Tcp {
            host: "localhost".to_owned(),
            port: *port,
        },
        (addr, _) => addr.clone(),
    };
    let tls = if scheme == Scheme::Rediss {
        let mut query: Vec<(String, String)> = Vec::new();
        for (name, value) in parse_qsl(s.query) {
            query.retain(|(n, _)| *n != name);
            query.push((name, value));
        }
        let key = |name: &str| {
            query
                .iter()
                .find(|(n, v)| n == name && !v.is_empty())
                .map(|(_, v)| unquote(v))
        };
        let reqs = match key("ssl_cert_reqs").as_deref() {
            Some("CERT_REQUIRED" | "required") => CertReqs::Required,
            Some("CERT_OPTIONAL" | "optional") => CertReqs::Optional,
            Some("CERT_NONE" | "none") => CertReqs::None,
            Some(other) => return Err(format!("the backend's ssl_cert_reqs {other:?}")),
            None => match ssl {
                Some(o) => o.reqs,
                None => return Err("a rediss URL with no ssl_cert_reqs".to_owned()),
            },
        };
        let client = match (key("ssl_certfile"), key("ssl_keyfile")) {
            (Some(c), Some(k)) => Some((c, k)),
            (None, None) => None,
            _ => return Err("ssl_certfile without ssl_keyfile, or the reverse".to_owned()),
        };
        let tls = Tls {
            reqs,
            check_hostname: ssl.is_some_and(|o| o.check_hostname),
            ca_certs: key("ssl_ca_certs").or_else(|| ssl.and_then(|o| o.ca_certs.clone())),
            client,
        };
        if tls.reqs == CertReqs::None && tls.check_hostname {
            return Err(
                "ssl_cert_reqs=none with the host name checked: ssl.SSLContext raises on every connect"
                    .to_owned(),
            );
        }
        Some(tls)
    } else {
        None
    };
    Ok(Target { addr, tls, ..kombu })
}

/// `redis_ssl_options()` (`ssl_options` of settings/redis_connection.py, rust/redis-connection-rs): the TLS keyword
/// arguments redis-py's clients, kombu's `broker_use_ssl` and Celery's `redis_backend_use_ssl` are given.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct SslOptions {
    pub reqs: CertReqs,
    pub check_hostname: bool,
    pub ca_certs: Option<String>,
}

/// What every client dials (pen test B-08): `redis_connection_url()` and `redis_ssl_options()` of
/// settings/providers.py, `None` when TLS is off (`ssl_options(...) or None`).
#[derive(Clone, Debug)]
pub(crate) struct Settings {
    pub url: String,
    pub ssl: Option<SslOptions>,
}

/// `connection_url(url, password, tls)` and `ssl_options(tls, ca_cert_file, check_hostname)` through the gated port.
pub(crate) fn compose(
    url: &str,
    password: &str,
    tls: bool,
    ca_cert_file: &str,
    check_hostname: bool,
) -> Result<Settings, String> {
    let composed = redis_connection::connection_url(url.to_owned(), Some(password.to_owned()), tls)
        .map_err(|e| {
            // (the message may quote the URL's netloc, credentials included: only its class is told)
            let class = e.split(':').next().unwrap_or_default();
            format!("connection_url raises {class} on REDIS_URL")
        })?;
    let options =
        redis_connection::ssl_options(tls, Some(ca_cert_file.to_owned()), check_hostname)?;
    // (`ssl.VerifyMode` crosses as its int: CERT_NONE 0, CERT_OPTIONAL 1, CERT_REQUIRED 2)
    let ssl = options
        .get("ssl_cert_reqs")
        .and_then(serde_json::Value::as_i64)
        .map(|reqs| SslOptions {
            reqs: match reqs {
                0 => CertReqs::None,
                1 => CertReqs::Optional,
                _ => CertReqs::Required,
            },
            check_hostname: options["ssl_check_hostname"] == serde_json::Value::Bool(true),
            ca_certs: options
                .get("ssl_ca_certs")
                .and_then(serde_json::Value::as_str)
                .map(str::to_owned),
        });
    Ok(Settings { url: composed, ssl })
}

/// A setting whose value is not UTF-8: Python reads it (surrogate escapes) where this client could not repeat it.
fn utf8(name: &str) -> Result<(), String> {
    match std::env::var_os(name) {
        Some(v) if v.to_str().is_none() => Err(format!("{name} is not UTF-8")),
        _ => Ok(()),
    }
}

/// settings/providers.py's reading: `REDIS_URL`, `REDIS_PASSWORD` stripped (`str.strip`), `REDIS_TLS` and
/// `REDIS_TLS_CHECK_HOSTNAME` through `bool_env` (its ConfigurationError the reason here; the Python API does not
/// start on one, and the front door with it), `REDIS_TLS_CA_CERT_FILE` as it is.
fn read_settings() -> Result<Settings, String> {
    for name in [
        "REDIS_URL",
        "REDIS_PASSWORD",
        "REDIS_TLS",
        "REDIS_TLS_CA_CERT_FILE",
        "REDIS_TLS_CHECK_HOSTNAME",
    ] {
        utf8(name)?;
    }
    let flag = |name: &str| bool_env(name, "false").map_err(|e| e.to_string());
    compose(
        &optional_env("REDIS_URL", "redis://localhost:6379/0"),
        py_compat::strip(&optional_env("REDIS_PASSWORD", "")),
        flag("REDIS_TLS")?,
        &optional_env("REDIS_TLS_CA_CERT_FILE", ""),
        flag("REDIS_TLS_CHECK_HOSTNAME")?,
    )
}

/// The settings, read once per process.
fn settings() -> Result<&'static Settings, String> {
    static SETTINGS: OnceLock<Result<Settings, String>> = OnceLock::new();
    SETTINGS
        .get_or_init(read_settings)
        .as_ref()
        .map_err(String::clone)
}

/// Who reads the URL: redis-py's `from_url`, kombu's broker transport, or Celery's result backend.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Reader {
    RedisPy,
    Kombu,
    Backend,
}

impl Profile {
    fn reader(self) -> Reader {
        match self {
            Profile::Broker => Reader::Kombu,
            Profile::Backend => Reader::Backend,
            _ => Reader::RedisPy,
        }
    }
}

/// The URL read for one reader, once per process.
fn target(reader: Reader) -> Result<Arc<Target>, String> {
    static REDIS_PY: OnceLock<Result<Arc<Target>, String>> = OnceLock::new();
    static KOMBU: OnceLock<Result<Arc<Target>, String>> = OnceLock::new();
    static BACKEND: OnceLock<Result<Arc<Target>, String>> = OnceLock::new();
    let parse = |reader: Reader| {
        let s = settings()?;
        match reader {
            Reader::RedisPy => parse_redis_py(&s.url, s.ssl.as_ref()),
            Reader::Kombu => parse_kombu(&s.url, s.ssl.as_ref()),
            Reader::Backend => parse_backend(&s.url, s.ssl.as_ref()),
        }
        .map(Arc::new)
    };
    let cell = match reader {
        Reader::RedisPy => &REDIS_PY,
        Reader::Kombu => &KOMBU,
        Reader::Backend => &BACKEND,
    };
    cell.get_or_init(|| parse(reader)).clone()
}

/// Celery's Redis result backend (`RedisBackend.__init__`, on the same URL, `redis_backend_use_ssl` = the TLS keyword
/// arguments when TLS is on): on a `rediss` URL the last `ssl_cert_reqs` of the query (unquoted once more, as
/// `_params_from_url` does) overrides the keyword argument's CERT_REQUIRED, and when the one that stands is not one
/// of the six spellings (or there is none: TLS off and no query key) it raises ValueError
/// (E_REDIS_SSL_CERT_REQS_MISSING_INVALID). Every `apply_async` touches the backend, so Python then dispatches
/// nothing. A `redis` URL with TLS keyword arguments raises E_REDIS_SSL_PARAMS_AND_SCHEME_MISMATCH.
pub(crate) fn celery_backend(url: &str, ssl: Option<&SslOptions>) -> Result<(), String> {
    let (scheme, rest) = scheme(url)?;
    if scheme == Scheme::Redis && ssl.is_some() {
        return Err(
            "SSL connection parameters on a redis:// URL, which Celery's result backend refuses"
                .to_owned(),
        );
    }
    let s = split(&rest)?;
    // `_params_from_url`: the port as the URL gives it (`dictfilter` keeps a 0, where kombu and redis-py take 6379: every
    // `apply_async` subscribes there first), and `int(db.strip('/'))` of the path (a `//` path raises)
    if netloc(s.netloc)?.3 == Some(0) {
        return Err("port 0, which Celery's result backend dials as it is".to_owned());
    }
    let path = unquote(s.path.strip_prefix('/').unwrap_or(s.path));
    if !path.is_empty() && !matches!(py_int(path.trim_matches('/')), PyInt::Int(_)) {
        return Err(format!(
            "a db path Celery's result backend refuses: {:?}",
            s.path
        ));
    }
    if scheme != Scheme::Rediss {
        return Ok(());
    }
    let last = parse_qsl(s.query)
        .into_iter()
        .rfind(|(name, _)| name == "ssl_cert_reqs")
        .map(|(_, v)| unquote(&v));
    match last.as_deref() {
        Some(
            "CERT_REQUIRED" | "CERT_OPTIONAL" | "CERT_NONE" | "required" | "optional" | "none",
        ) => Ok(()),
        None if ssl.is_some() => Ok(()),
        _ => Err(
            "a rediss URL without a valid ssl_cert_reqs, which Celery's result backend refuses"
                .to_owned(),
        ),
    }
}

/// Celery's own environment overrides (`celery.app.utils.Settings`: a non-empty value wins over the URL celery_app
/// passes), which Python then dials without the B-08 composition and this client does not follow.
fn celery_env() -> Option<String> {
    [
        "CELERY_BROKER_URL",
        "CELERY_BROKER_WRITE_URL",
        "CELERY_BROKER_READ_URL",
        "CELERY_RESULT_BACKEND",
    ]
    .into_iter()
    .find(|name| std::env::var_os(name).is_some_and(|v| !v.is_empty()))
    .map(|name| format!("{name} is set: Celery dials it instead of REDIS_URL"))
}

/// Why `REDIS_URL` is not one this client connects with exactly as Python would; `None` when it is.
pub fn unsupported() -> Option<&'static str> {
    static WHY: OnceLock<Option<String>> = OnceLock::new();
    WHY.get_or_init(|| {
        let why = match (settings(), target(Reader::RedisPy), target(Reader::Kombu)) {
            (Err(e), _, _) => Some(format!("the Redis settings: {e}")),
            (_, Err(e), _) => Some(format!("redis-py's reading: {e}")),
            (_, _, Err(e)) => Some(format!("Celery's broker reading: {e}")),
            (Ok(s), _, _) => celery_env()
                .or_else(|| celery_backend(&s.url, s.ssl.as_ref()).err())
                .or_else(|| {
                    target(Reader::Backend)
                        .err()
                        .map(|e| format!("Celery's result backend reading: {e}"))
                }),
        };
        if let Some(why) = &why {
            eprintln!(
                "WARNING REDIS_URL is handed to Python: {why}; every request goes to the Python API"
            );
        }
        why
    })
    .as_deref()
}

/// Every request to the Python API while `REDIS_URL` is one this client does not read exactly as Python does.
pub async fn python_when_unsupported(
    State(original): State<Original>,
    req: Request,
    next: Next,
) -> Response {
    if unsupported().is_some() {
        return original::proxy(State(original), req).await;
    }
    next.run(req).await
}

// ---------------------------------------------------------------------------------------------------- the stream

trait Io: AsyncRead + AsyncWrite + Send + Unpin {}
impl<T: AsyncRead + AsyncWrite + Send + Unpin> Io for T {}

/// The connection's stream, marked closed once a read sees the end (or any read or write fails): the connection's
/// task reads all the time, so a server that closes a pooled connection is seen as redis-py's `can_read` sees it. A
/// write's failure keeps its errno (redis-py words a failed write apart from a failed read). The bytes the set-up read
/// past its replies are read first.
struct Watched {
    io: Box<dyn Io>,
    pending: Vec<u8>,
    closed: Arc<AtomicBool>,
    write_errno: Arc<AtomicI32>,
}

impl Watched {
    fn new(sock: py_conn::Sock) -> Self {
        Watched {
            io: sock.io,
            pending: sock.buf,
            closed: Arc::new(AtomicBool::new(false)),
            write_errno: Arc::new(AtomicI32::new(0)),
        }
    }
}

impl AsyncRead for Watched {
    fn poll_read(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &mut ReadBuf<'_>,
    ) -> Poll<io::Result<()>> {
        if !self.pending.is_empty() {
            let n = self.pending.len().min(buf.remaining());
            buf.put_slice(&self.pending[..n]);
            self.pending.drain(..n);
            return Poll::Ready(Ok(()));
        }
        let before = buf.filled().len();
        let room = buf.remaining() > 0;
        let got = Pin::new(&mut *self.io).poll_read(cx, buf);
        match &got {
            Poll::Ready(Ok(())) if room && buf.filled().len() == before => {
                self.closed.store(true, Ordering::Release);
            }
            Poll::Ready(Err(_)) => self.closed.store(true, Ordering::Release),
            _ => {}
        }
        got
    }
}

impl Watched {
    fn mark<T>(&self, got: Poll<io::Result<T>>) -> Poll<io::Result<T>> {
        if let Poll::Ready(Err(e)) = &got {
            self.closed.store(true, Ordering::Release);
            let _ = self.write_errno.compare_exchange(
                0,
                e.raw_os_error().unwrap_or(-1),
                Ordering::AcqRel,
                Ordering::Acquire,
            );
        }
        got
    }
}

impl AsyncWrite for Watched {
    fn poll_write(
        mut self: Pin<&mut Self>,
        cx: &mut Context<'_>,
        buf: &[u8],
    ) -> Poll<io::Result<usize>> {
        let got = Pin::new(&mut *self.io).poll_write(cx, buf);
        self.mark(got)
    }

    fn poll_flush(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let got = Pin::new(&mut *self.io).poll_flush(cx);
        self.mark(got)
    }

    fn poll_shutdown(mut self: Pin<&mut Self>, cx: &mut Context<'_>) -> Poll<io::Result<()>> {
        let got = Pin::new(&mut *self.io).poll_shutdown(cx);
        self.mark(got)
    }
}

fn timed_out() -> io::Error {
    io::Error::new(io::ErrorKind::TimedOut, "timed out")
}

async fn within<T>(
    limit: Option<Duration>,
    step: impl std::future::Future<Output = io::Result<T>>,
) -> io::Result<T> {
    match limit {
        Some(limit) => tokio::time::timeout(limit, step)
            .await
            .map_err(|_| timed_out())?,
        None => step.await,
    }
}

/// One TCP connection, as `Connection._connect` makes it: each address `getaddrinfo` gives tried in turn
/// (TCP_NODELAY, and keepalive where the profile sets it, before the connect), the last failure raised. `per_try`
/// bounds each address's connect (the blocking client's `socket_connect_timeout`).
async fn tcp(
    host: &str,
    port: u16,
    per_try: Option<Duration>,
    keepalive: Keepalive,
) -> io::Result<tokio::net::TcpStream> {
    match tcp_tries(host, port, per_try, keepalive).await {
        Ok(stream) => Ok(stream),
        Err(Tries::Lookup(e)) => Err(e),
        Err(Tries::Failed(mut tries)) => Err(tries.pop().map_or_else(
            || io::Error::other("socket.getaddrinfo returned an empty list"),
            |(_, e)| e,
        )),
    }
}

/// Why no address connected: the lookup failed, or each address's connect did (in order).
enum Tries {
    Lookup(io::Error),
    Failed(Vec<(std::net::SocketAddr, io::Error)>),
}

async fn tcp_tries(
    host: &str,
    port: u16,
    per_try: Option<Duration>,
    keepalive: Keepalive,
) -> Result<tokio::net::TcpStream, Tries> {
    // (an address `getaddrinfo` returns as it is, without the resolver's thread)
    let addrs: Vec<std::net::SocketAddr> = match host.parse::<std::net::IpAddr>() {
        Ok(ip) => vec![std::net::SocketAddr::new(ip, port)],
        Err(_) => tokio::net::lookup_host((host, port))
            .await
            .map_err(Tries::Lookup)?
            .collect(),
    };
    let mut failed = Vec::new();
    for addr in addrs {
        let socket = async {
            let socket = if addr.is_ipv4() {
                tokio::net::TcpSocket::new_v4()?
            } else {
                tokio::net::TcpSocket::new_v6()?
            };
            socket.set_nodelay(true)?;
            match keepalive {
                Keepalive::Off => {}
                Keepalive::Kernel => socket.set_keepalive(true)?,
                Keepalive::Celery => {
                    let (idle, interval, count) = KEEPALIVE;
                    socket2::SockRef::from(&socket).set_tcp_keepalive(
                        &socket2::TcpKeepalive::new()
                            .with_time(Duration::from_secs(idle))
                            .with_interval(Duration::from_secs(interval))
                            .with_retries(count),
                    )?;
                }
            }
            within(per_try, socket.connect(addr)).await
        };
        match socket.await {
            Ok(stream) => return Ok(stream),
            Err(e) => failed.push((addr, e)),
        }
    }
    Err(Tries::Failed(failed))
}

/// The OSError asyncio's `create_connection` raises when no address connected (`sock_connect`'s
/// `OSError(errno, f"Connect call failed {address}")`; several that differ joined as `Multiple exceptions: ...`).
fn asyncio_connect_fault(tries: Tries) -> OpenFault {
    let mut tries = match tries {
        Tries::Lookup(e) => return OpenFault::Connect(e),
        Tries::Failed(tries) => tries,
    };
    let call = |addr: &std::net::SocketAddr| match addr {
        std::net::SocketAddr::V4(a) => format!("Connect call failed ('{}', {})", a.ip(), a.port()),
        std::net::SocketAddr::V6(a) => format!(
            "Connect call failed ('{}', {}, {}, {})",
            a.ip(),
            a.port(),
            a.flowinfo(),
            a.scope_id()
        ),
    };
    let one = |addr: &std::net::SocketAddr, e: io::Error| match e.raw_os_error() {
        Some(n) if n != 110 => OpenFault::Asyncio {
            errno: Some(n),
            text: call(addr),
        },
        _ => OpenFault::Connect(e),
    };
    let words: Vec<String> = tries
        .iter()
        .map(|(addr, e)| match e.raw_os_error() {
            Some(n) => format!("[Errno {n}] {}", call(addr)),
            None => e.to_string(),
        })
        .collect();
    if words.iter().all(|w| Some(w) == words.first()) {
        return match tries.drain(..).next() {
            Some((addr, e)) => one(&addr, e),
            None => OpenFault::Connect(io::Error::other(
                "socket.getaddrinfo returned an empty list",
            )),
        };
    }
    OpenFault::Asyncio {
        errno: None,
        text: format!("Multiple exceptions: {}", words.join(", ")),
    }
}

/// `ssl_cert_reqs=none`: no certificate is checked (the handshake's signatures still are, as OpenSSL checks them).
#[derive(Debug)]
struct Unchecked(Arc<CryptoProvider>);

impl ServerCertVerifier for Unchecked {
    fn verify_server_cert(
        &self,
        _end_entity: &CertificateDer<'_>,
        _intermediates: &[CertificateDer<'_>],
        _server_name: &ServerName<'_>,
        _ocsp_response: &[u8],
        _now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        Ok(ServerCertVerified::assertion())
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls12_signature(
            message,
            cert,
            dss,
            &self.0.signature_verification_algorithms,
        )
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        rustls::crypto::verify_tls13_signature(
            message,
            cert,
            dss,
            &self.0.signature_verification_algorithms,
        )
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.0.signature_verification_algorithms.supported_schemes()
    }
}

/// `check_hostname=False` with the chain checked: a certificate for another name is accepted.
#[derive(Debug)]
struct AnyName(Arc<rustls::client::WebPkiServerVerifier>);

impl ServerCertVerifier for AnyName {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        intermediates: &[CertificateDer<'_>],
        server_name: &ServerName<'_>,
        ocsp_response: &[u8],
        now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        match self
            .0
            .verify_server_cert(end_entity, intermediates, server_name, ocsp_response, now)
        {
            Err(rustls::Error::InvalidCertificate(
                CertificateError::NotValidForName | CertificateError::NotValidForNameContext { .. },
            )) => Ok(ServerCertVerified::assertion()),
            got => got,
        }
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        self.0.verify_tls12_signature(message, cert, dss)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        self.0.verify_tls13_signature(message, cert, dss)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.0.supported_verify_schemes()
    }
}

/// The issuer and the subject of a DER certificate (`Certificate` -> `tbsCertificate` -> its fourth and sixth fields,
/// after an explicit version), each as its encoded Name.
fn issuer_and_subject(der: &[u8]) -> Option<(&[u8], &[u8])> {
    /// One DER element: its tag, its contents and what follows it.
    fn element(b: &[u8]) -> Option<(u8, &[u8], &[u8])> {
        let (&tag, rest) = b.split_first()?;
        let (&first, rest) = rest.split_first()?;
        let (len, rest) = if first < 0x80 {
            (usize::from(first), rest)
        } else {
            let n = usize::from(first & 0x7f);
            if n == 0 || n > 4 || rest.len() < n {
                return None;
            }
            let len = rest[..n]
                .iter()
                .fold(0usize, |acc, &b| (acc << 8) | usize::from(b));
            (len, &rest[n..])
        };
        (rest.len() >= len).then(|| (tag, &rest[..len], &rest[len..]))
    }
    let (_, cert, _) = element(der)?;
    let (_, tbs, _) = element(cert)?;
    let (tag, _, mut rest) = element(tbs)?;
    if tag == 0xa0 {
        rest = element(rest)?.2; // (the version: the serial follows)
    }
    let (_, _, rest) = element(rest)?; // signature algorithm
    let (_, issuer, rest) = element(rest)?;
    let (_, _, rest) = element(rest)?; // validity
    let (_, subject, _) = element(rest)?;
    Some((issuer, subject))
}

fn self_issued(der: &[u8]) -> bool {
    issuer_and_subject(der).is_some_and(|(issuer, subject)| issuer == subject)
}

/// OpenSSL's reasons for a chain nobody trusts, where webpki says UnknownIssuer for each: a self-signed server
/// certificate (`self-signed certificate`), a self-signed certificate among those sent (`self-signed certificate in
/// certificate chain`), else `unable to get local issuer certificate`.
#[derive(Debug)]
struct OpenSslReasons(Arc<dyn ServerCertVerifier>);

impl ServerCertVerifier for OpenSslReasons {
    fn verify_server_cert(
        &self,
        end_entity: &CertificateDer<'_>,
        intermediates: &[CertificateDer<'_>],
        server_name: &ServerName<'_>,
        ocsp_response: &[u8],
        now: UnixTime,
    ) -> Result<ServerCertVerified, rustls::Error> {
        let got =
            self.0
                .verify_server_cert(end_entity, intermediates, server_name, ocsp_response, now);
        let why = if self_issued(end_entity) {
            "self-signed certificate"
        } else if intermediates.iter().any(|c| self_issued(c)) {
            "self-signed certificate in certificate chain"
        } else {
            return got;
        };
        match got {
            // (webpki refuses a self-signed CA:TRUE certificate sent as the server's as CaUsedAsEndEntity)
            Err(rustls::Error::InvalidCertificate(
                CertificateError::UnknownIssuer | CertificateError::Other(_),
            )) => Err(rustls::Error::InvalidCertificate(CertificateError::Other(
                rustls::OtherError(Arc::new(py_conn::Untrusted(why))),
            ))),
            got => got,
        }
    }

    fn verify_tls12_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        self.0.verify_tls12_signature(message, cert, dss)
    }

    fn verify_tls13_signature(
        &self,
        message: &[u8],
        cert: &CertificateDer<'_>,
        dss: &DigitallySignedStruct,
    ) -> Result<HandshakeSignatureValid, rustls::Error> {
        self.0.verify_tls13_signature(message, cert, dss)
    }

    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.0.supported_verify_schemes()
    }
}

/// A PEM file's refusal as `load_verify_locations` / `load_cert_chain` meet it: its OSError, else no certificate.
fn pem_fault(e: rustls::pki_types::pem::Error) -> py_conn::TlsFault {
    match e {
        rustls::pki_types::pem::Error::Io(e) => py_conn::TlsFault::File(e),
        _ => py_conn::TlsFault::NoCertificate,
    }
}

/// `ssl.create_default_context()` as redis-py sets it up, built at each connect as the blocking client builds it: the
/// platform's roots (`SSL_CERT_FILE`/`SSL_CERT_DIR` honoured; unreadable ones skipped, as OpenSSL skips them) plus
/// `ssl_ca_certs`, and the client certificate when given.
fn client_config(tls: &Tls) -> Result<rustls::ClientConfig, py_conn::TlsFault> {
    let other =
        |e: &dyn std::fmt::Display| py_conn::TlsFault::File(io::Error::other(e.to_string()));
    let provider = Arc::new(rustls::crypto::ring::default_provider());
    let mut roots = RootCertStore::empty();
    roots.add_parsable_certificates(rustls_native_certs::load_native_certs().certs);
    if let Some(path) = &tls.ca_certs {
        let mut added = 0;
        for cert in CertificateDer::pem_file_iter(path).map_err(pem_fault)? {
            roots
                .add(cert.map_err(pem_fault)?)
                .map_err(|_| py_conn::TlsFault::NoCertificate)?;
            added += 1;
        }
        if added == 0 {
            return Err(py_conn::TlsFault::NoCertificate);
        }
    }
    let verifier: Arc<dyn ServerCertVerifier> = if tls.reqs == CertReqs::None {
        Arc::new(Unchecked(provider.clone()))
    } else {
        let webpki = rustls::client::WebPkiServerVerifier::builder_with_provider(
            Arc::new(roots),
            provider.clone(),
        )
        .build()
        .map_err(|e| other(&e))?;
        if tls.check_hostname {
            Arc::new(OpenSslReasons(webpki))
        } else {
            Arc::new(OpenSslReasons(Arc::new(AnyName(webpki))))
        }
    };
    let builder = rustls::ClientConfig::builder_with_provider(provider)
        .with_safe_default_protocol_versions()
        .map_err(|e| other(&e))?
        .dangerous()
        .with_custom_certificate_verifier(verifier);
    match &tls.client {
        Some((certfile, keyfile)) => {
            let chain = CertificateDer::pem_file_iter(certfile)
                .map_err(pem_fault)?
                .collect::<Result<Vec<_>, _>>()
                .map_err(pem_fault)?;
            let key = PrivateKeyDer::from_pem_file(keyfile).map_err(pem_fault)?;
            builder
                .with_client_auth_cert(chain, key)
                .map_err(|e| other(&e))
        }
        None => Ok(builder.with_no_client_auth()),
    }
}

async fn handshake(
    stream: tokio::net::TcpStream,
    host: &str,
    tls: &Tls,
    limit: Option<Duration>,
) -> Result<Box<dyn Io>, py_conn::TlsFault> {
    let config = client_config(tls)?;
    let name = ServerName::try_from(host.to_owned())
        .map_err(|e| py_conn::TlsFault::Handshake(io::Error::other(e.to_string())))?;
    let connect = tokio_rustls::TlsConnector::from(Arc::new(config)).connect(name, stream);
    let stream = within(limit, connect)
        .await
        .map_err(py_conn::TlsFault::Handshake)?;
    Ok(Box::new(stream))
}

/// Why a stream was not opened: the connect's failure (asyncio's own OSError where it words it apart), or the TLS
/// set-up's (the asyncio client's apart).
enum OpenFault {
    Connect(io::Error),
    Asyncio { errno: Option<i32>, text: String },
    Tls(py_conn::TlsFault),
    AsyncioTls(py_conn::TlsFault),
}

/// The stream up to the Redis handshake, under the profile's timeouts, its failure worded as redis-py's `connect()`
/// raises it.
async fn open_py(target: &Target, profile: Profile) -> Result<Box<dyn Io>, py_conn::PyError> {
    open(target, profile)
        .await
        .map_err(|e| py_conn::open_error(target, e))
}

async fn open(target: &Target, profile: Profile) -> Result<Box<dyn Io>, OpenFault> {
    let (connect, socket) = (profile.connect(), profile.socket());
    match &target.addr {
        Addr::Unix(path) => {
            let stream = within(connect, tokio::net::UnixStream::connect(path))
                .await
                .map_err(OpenFault::Connect)?;
            Ok(Box::new(stream))
        }
        Addr::Tcp { host, port } if profile.asyncio() => {
            let opened = async {
                let stream = tcp_tries(host, *port, None, Keepalive::Off)
                    .await
                    .map_err(asyncio_connect_fault)?;
                match &target.tls {
                    Some(tls) => handshake(stream, host, tls, None)
                        .await
                        .map_err(OpenFault::AsyncioTls),
                    None => Ok(Box::new(stream) as Box<dyn Io>),
                }
            };
            match connect {
                Some(limit) => tokio::time::timeout(limit, opened)
                    .await
                    .unwrap_or_else(|_| Err(OpenFault::Connect(timed_out()))),
                None => opened.await,
            }
        }
        Addr::Tcp { host, port } => {
            let stream = tcp(host, *port, connect, profile.keepalive())
                .await
                .map_err(OpenFault::Connect)?;
            match &target.tls {
                Some(tls) => handshake(stream, host, tls, socket)
                    .await
                    .map_err(OpenFault::Tls),
                None => Ok(Box::new(stream)),
            }
        }
    }
}

// ------------------------------------------------------------------------------------------------------ the pool

/// One connection with its task running.
struct Live {
    conn: MultiplexedConnection,
    closed: Arc<AtomicBool>,
    write_errno: Arc<AtomicI32>,
    /// redis-py's `next_health_check` (Celery's connections): a reply moves it on.
    next_health: Option<Instant>,
}

struct Pool {
    target: Arc<Target>,
    profile: Profile,
    idle: Mutex<Vec<Live>>,
}

fn io_error(e: io::Error) -> RedisError {
    RedisError::from(e)
}

/// A redis-py exception carried in a `RedisError`.
fn py_redis_error(e: py_conn::PyError) -> RedisError {
    io_error(io::Error::other(e))
}

/// The redis-py exception a connection's set-up (or a health check, or `Conn::prepare`) raised, as redis-py words it.
pub fn py_error(e: &RedisError) -> Option<&py_conn::PyError> {
    std::error::Error::source(e)
        .and_then(|s| s.downcast_ref::<io::Error>())
        .and_then(io::Error::get_ref)
        .and_then(|i| i.downcast_ref::<py_conn::PyError>())
}

/// What redis-rs is told of a connection redis_client already set up: nothing to send.
fn set_up_info() -> redis::RedisConnectionInfo {
    redis::RedisConnectionInfo {
        db: 0,
        username: None,
        password: None,
        protocol: redis::ProtocolVersion::RESP2,
    }
}

impl Pool {
    /// A new connection object, connected as redis-py connects it (`py_conn`), then handed to redis-rs.
    async fn connect(&self) -> RedisResult<Live> {
        self.connect_with(None).await
    }

    /// The same connection object connecting again: its `next_health_check` carried over (redis-py PINGs inside the
    /// set-up only when it is due).
    async fn connect_with(&self, next_health: Option<Instant>) -> RedisResult<Live> {
        let mut py = py_conn::PyConn::with_health(self.target.clone(), self.profile, next_health);
        py.connect().await.map_err(py_redis_error)?;
        let next_health = py.next_health();
        let sock = py
            .into_sock()
            .ok_or_else(|| io_error(io::Error::from(io::ErrorKind::NotConnected)))?;
        let watched = Watched::new(sock);
        let (closed, write_errno) = (watched.closed.clone(), watched.write_errno.clone());
        let mut config = redis::AsyncConnectionConfig::new();
        if let Some(limit) = self.profile.socket() {
            config = config.set_response_timeout(limit);
        }
        let (conn, driver) =
            MultiplexedConnection::new_with_config(&set_up_info(), watched, config).await?;
        tokio::spawn(driver);
        Ok(Live {
            conn,
            closed,
            write_errno,
            next_health,
        })
    }
}

/// Whether redis-py keeps the connection after this error: an error reply keeps it, unless redis-py raises it as a
/// ConnectionError (`BusyLoadingError`, `AuthenticationError`, the client limit); a transport error or a timeout drops
/// it.
fn keeps_connection(e: &RedisError) -> bool {
    e.code().is_some_and(|code| reply_keeps(code, e.detail()))
}

fn reply_keeps(code: &str, detail: Option<&str>) -> bool {
    match code {
        "LOADING" | "NOAUTH" | "WRONGPASS" => false,
        "ERR" => !matches!(
            detail,
            Some("max number of clients reached" | "invalid password")
        ),
        _ => true,
    }
}

/// An error reply comes back as `Ok(Value::ServerError)` (the caller's `query_async` raises it after): judged as
/// redis-py's parser judges it.
fn value_keeps(v: &Value) -> bool {
    match v {
        Value::ServerError(e) => reply_keeps(e.code(), e.details()),
        _ => true,
    }
}

/// The pooled client for one profile.
#[derive(Clone)]
pub struct Client {
    pool: Arc<Pool>,
}

/// The client for `profile` (one per process): `Err` when `REDIS_URL` is not one this client reads exactly as that
/// Python client does (`unsupported`), so the site fails as it fails when Redis cannot be reached.
pub fn open_profile(profile: Profile) -> RedisResult<Client> {
    static POOLS: OnceLock<Mutex<HashMap<Profile, Arc<Pool>>>> = OnceLock::new();
    let target = target(profile.reader()).map_err(|e| {
        RedisError::from((
            ErrorKind::InvalidClientConfig,
            "REDIS_URL is not read here as Python reads it",
            e,
        ))
    })?;
    let mut pools = POOLS.get_or_init(Mutex::default).lock().map_err(|_| {
        RedisError::from((ErrorKind::ClientError, "the Redis pool lock was poisoned"))
    })?;
    let pool = pools
        .entry(profile)
        .or_insert_with(|| {
            Arc::new(Pool {
                target,
                profile,
                idle: Mutex::default(),
            })
        })
        .clone();
    Ok(Client { pool })
}

impl Client {
    /// The db the URL selects (kombu's fanout channel names carry it).
    pub fn db(&self) -> i64 {
        self.pool.target.db
    }

    /// redis-py's `_host_error()` of this profile's connections: `host:port` as the Python client hands them to
    /// redis-py (or the unix socket's path).
    pub fn host_error(&self) -> String {
        py_conn::host_error(&self.pool.target)
    }

    /// A redis-py connection object of this profile, not connected yet, kept and written on by its caller (Celery's
    /// result backend in `queue/backend.rs`).
    pub(crate) fn py_conn(&self) -> py_conn::PyConn {
        py_conn::PyConn::new(self.pool.target.clone(), self.pool.profile)
    }

    /// A connection from the pool (`ConnectionPool.get_connection`): the last one put back, connected again when its
    /// server closed it meanwhile, else a new one; for the broker, its health checked when it sat idle past the
    /// interval (at checkout, where redis-py checks before each command).
    pub async fn get_multiplexed_async_connection(&self) -> RedisResult<Conn> {
        let popped = self.pool.idle.lock().ok().and_then(|mut idle| idle.pop());
        let mut conn = Conn {
            live: popped,
            pool: self.pool.clone(),
            reusable: true,
            pooled: true,
            next_health: None,
            write_errno: 0,
        };
        if conn.live.is_none() {
            conn.live = Some(self.pool.connect().await?);
        }
        conn.prepare().await?;
        if self.pool.profile.kombu() {
            conn.check_health().await?;
        }
        Ok(conn)
    }

    /// A connection of its own, closed when dropped: for a site whose Python makes a new client (and so a new pool)
    /// at every call, as `fence.revoke` and `talk_order` do with `sync_client(...)`.
    pub async fn get_unpooled_connection(&self) -> RedisResult<Conn> {
        Ok(Conn {
            live: Some(self.pool.connect().await?),
            pool: self.pool.clone(),
            reusable: false,
            pooled: false,
            next_health: None,
            write_errno: 0,
        })
    }

    /// A connection of its own for SUBSCRIBE (redis-py's `PubSub` takes one from the pool and never gives it back while
    /// subscribed).
    pub async fn get_async_pubsub(&self) -> RedisResult<redis::aio::PubSub> {
        let mut py = self.py_conn();
        py.connect().await.map_err(py_redis_error)?;
        let sock = py
            .into_sock()
            .ok_or_else(|| io_error(io::Error::from(io::ErrorKind::NotConnected)))?;
        redis::aio::PubSub::new(&set_up_info(), Watched::new(sock)).await
    }
}

/// A connection taken from the pool, put back when dropped after its commands all answered (an error reply
/// included); dropped for good after a transport error, a timeout, or a command abandoned before its answer.
pub struct Conn {
    live: Option<Live>,
    pool: Arc<Pool>,
    reusable: bool,
    pooled: bool,
    /// `next_health_check` of a connection object whose socket was dropped (carried to its next connect).
    next_health: Option<Instant>,
    /// The errno of the write that failed on a socket since dropped.
    write_errno: i32,
}

impl Conn {
    /// After a command: a reply moves the health clock on; a failure redis-py disconnects on (a transport error, a
    /// timeout, an error reply it raises as a ConnectionError) drops the socket, the next command connecting again.
    fn settle(&mut self, reusable: bool) {
        self.reusable = reusable;
        let health = self.pool.profile.health();
        if !reusable {
            if let Some(live) = self.live.take() {
                self.next_health = live.next_health;
                self.write_errno = live.write_errno.load(Ordering::Acquire);
            }
            return;
        }
        if let (Some(live), Some(every)) = (&mut self.live, health) {
            live.next_health = Some(Instant::now() + every);
        }
    }

    /// The socket, connected again first when dropped (`send_packed_command`: `if not self._sock: self.connect()`).
    async fn live(&mut self) -> RedisResult<&mut MultiplexedConnection> {
        if self.live.is_none() {
            return self.reconnect().await;
        }
        self.live
            .as_mut()
            .map(|l| &mut l.conn)
            .ok_or_else(|| io_error(io::Error::from(io::ErrorKind::BrokenPipe)))
    }

    /// Whether the server closed this connection (or a read or write on it failed): what redis-py's `can_read()` sees
    /// when the connection is next taken.
    pub fn is_closed(&self) -> bool {
        self.live
            .as_ref()
            .is_none_or(|l| l.closed.load(Ordering::Acquire))
    }

    /// The errno of a failed write on this connection (`send_packed_command`'s `Error {errno} while writing to
    /// socket`, where a failed read is `Error while reading from ...`); -1 for a write error with none.
    pub fn write_errno(&self) -> Option<i32> {
        let n = match &self.live {
            Some(l) => l.write_errno.load(Ordering::Acquire),
            None => self.write_errno,
        };
        (n != 0).then_some(n)
    }

    /// The broker's `retry_on_timeout`: a command that timed out is sent once more, on a new connection.
    fn again<T>(&self, got: &RedisResult<T>) -> bool {
        self.pool.profile.celery() && matches!(got, Err(e) if e.is_timeout())
    }

    /// The same connection object connecting again (`connect()` after `disconnect()`).
    async fn reconnect(&mut self) -> RedisResult<&mut MultiplexedConnection> {
        let next_health = self.live.take().map_or(self.next_health, |l| l.next_health);
        self.next_health = next_health;
        self.write_errno = 0;
        let fresh = self.pool.connect_with(next_health).await?;
        Ok(&mut self.live.insert(fresh).conn)
    }

    /// `ConnectionPool.get_connection`'s check of a kept connection: one whose server closed it (`can_read()` raising
    /// `Connection closed by server.`) is connected again (the same connection object: a set-up PING only when its
    /// health check is due); its failure raised as redis-py raises it.
    pub async fn prepare(&mut self) -> RedisResult<()> {
        if self.is_closed() {
            self.reconnect().await?;
        }
        Ok(())
    }

    /// `check_health()` before a command (Celery's connections, `health_check_interval` 25 s): when no reply came for
    /// the interval, a PING; when it fails with a connection error, the socket dropped and PING sent again, which
    /// connects again first (`Retry(NoBackoff(), 1)`); the second failure raised. Errors read as redis-py raises them
    /// (`py_error`), a transport error on the PING as redis-rs gives it.
    pub async fn check_health(&mut self) -> RedisResult<()> {
        let Some(every) = self.pool.profile.health() else {
            return Ok(());
        };
        let due = self
            .live
            .as_ref()
            .map_or(self.next_health, |l| l.next_health)
            .is_none_or(|at| Instant::now() > at);
        if !due {
            return Ok(());
        }
        let mut failures = 0;
        loop {
            let got = match self.live.as_mut() {
                Some(live) => health_ping(&mut live.conn).await,
                None => match self.reconnect().await {
                    Ok(conn) => health_ping(conn).await,
                    Err(e) => Err(e),
                },
            };
            match got {
                Ok(()) => {
                    if let Some(live) = &mut self.live {
                        live.next_health = Some(Instant::now() + every);
                    }
                    return Ok(());
                }
                Err(e) if retried(&e) => {
                    failures += 1;
                    self.next_health = self.live.take().map_or(self.next_health, |l| l.next_health);
                    if failures > self.pool.profile.retries() {
                        self.reusable = false;
                        return Err(e);
                    }
                }
                Err(e) => {
                    self.reusable = false;
                    return Err(e);
                }
            }
        }
    }
}

/// Whether redis-py's `Retry` tries again after it: a ConnectionError or TimeoutError (a transport failure, not a reply
/// redis-rs could not read, which redis-py raises as `InvalidResponse`).
fn retried(e: &RedisError) -> bool {
    match py_error(e) {
        Some(py) => py.retried(),
        None => {
            e.is_io_error()
                || e.is_timeout()
                || e.is_connection_dropped()
                || e.is_connection_refusal()
        }
    }
}

/// `_send_ping`'s PING: PONG, or the error redis-py raises (an error reply read as its parser reads it, anything else
/// `Bad response from PING health check`).
async fn health_ping(conn: &mut MultiplexedConnection) -> RedisResult<()> {
    match conn.req_packed_command(&redis::cmd("PING")).await? {
        Value::SimpleString(s) if s == "PONG" => Ok(()),
        Value::BulkString(b) if b == b"PONG" => Ok(()),
        Value::ServerError(e) => {
            let line = match e.details() {
                Some(d) => format!("{} {d}", e.code()),
                None => e.code().to_owned(),
            };
            Err(py_redis_error(py_conn::parse_error(&line).0))
        }
        _ => Err(py_redis_error(py_conn::PyError::new(
            py_conn::PyClass::Connection,
            "Bad response from PING health check",
        ))),
    }
}

impl ConnectionLike for Conn {
    fn req_packed_command<'a>(&'a mut self, cmd: &'a Cmd) -> RedisFuture<'a, Value> {
        Box::pin(async move {
            self.reusable = false;
            let mut got = self.live().await?.req_packed_command(cmd).await;
            if self.again(&got) {
                got = match self.reconnect().await {
                    Ok(conn) => conn.req_packed_command(cmd).await,
                    Err(e) => Err(e),
                };
            }
            self.settle(match &got {
                Ok(v) => value_keeps(v),
                Err(e) => keeps_connection(e),
            });
            got
        })
    }

    fn req_packed_commands<'a>(
        &'a mut self,
        cmd: &'a redis::Pipeline,
        offset: usize,
        count: usize,
    ) -> RedisFuture<'a, Vec<Value>> {
        Box::pin(async move {
            self.reusable = false;
            let mut got = self
                .live()
                .await?
                .req_packed_commands(cmd, offset, count)
                .await;
            if self.again(&got) {
                got = match self.reconnect().await {
                    Ok(conn) => conn.req_packed_commands(cmd, offset, count).await,
                    Err(e) => Err(e),
                };
            }
            self.settle(match &got {
                Ok(vs) => vs.iter().all(value_keeps),
                Err(e) => keeps_connection(e),
            });
            got
        })
    }

    fn get_db(&self) -> i64 {
        self.pool.target.db
    }
}

impl Drop for Conn {
    fn drop(&mut self) {
        if !(self.reusable && self.pooled) {
            return;
        }
        if let Some(live) = self.live.take()
            && !live.closed.load(Ordering::Acquire)
            && let Ok(mut idle) = self.pool.idle.lock()
        {
            idle.push(live);
        }
    }
}

pub(crate) mod py_conn;
pub use py_conn::{PyClass, PyError};

#[cfg(test)]
mod tests;
