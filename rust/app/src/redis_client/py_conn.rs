//! One redis-py 5.2.1 connection object on its own socket: `AbstractConnection.connect` (`_connect`, retried once after a
//! socket timeout where `retry_on_timeout` is set), `on_connect` (AUTH, CLIENT SETINFO LIB-NAME and LIB-VER, SELECT; the
//! asyncio client pipelines the last three), `check_health` (a PING when `health_check_interval` has passed since the
//! last reply, `Retry(NoBackoff(), retries)` around it, the second try connecting again inside it), `send_packed_command`
//! and `read_response` (the RESP2 parser without hiredis, which the venv does not hold), with redis-py's error classes
//! and words. The pool (`Pool::connect`) hands the socket to redis-rs once set up; Celery's result backend
//! (`queue/backend.rs`) keeps the object and writes on it as redis-py's `PubSub` does.
//!
//! The health PING inside `on_connect`: the SETINFO is sent with `check_health=True`, so a connection whose last reply is
//! older than the interval (a new one: `next_health_check` 0) PINGs first, unless AUTH's reply just moved the clock on.
//! When that PING meets a connection error or the server closing the socket, redis-py's `Retry` drops the socket and
//! PINGs again, which connects again, which PINGs inside its own `on_connect`: against a server that keeps closing the
//! socket at PING this recurses until Python raises `RecursionError: maximum recursion depth exceeded` (measured: about
//! `MAX_CONNECTS` sockets from the check's caller, fewer from a deeper stack). The first reply that is not PONG raises
//! `Bad response from PING health check`; an error reply such as `-ERR` is a `ResponseError`, which `on_connect`'s
//! `except ResponseError: pass` around the SETINFO swallows (that SETINFO is then not sent).

use std::fmt;
use std::io;
use std::sync::Arc;
use std::task::{Context, Poll, Waker};
use std::time::{Duration, Instant};

use rustls::{CertificateError, InvalidMessage};
use tokio::io::{AsyncWriteExt, ReadBuf};

use super::{Addr, Io, Profile, Target};

/// redis-py's `lib_name` and `lib_version` (`get_lib_version()` of the venv's redis 5.2.1).
const LIB_NAME: &str = "redis-py";
const LIB_VER: &str = "5.2.1";
/// The `_ssl.c` lines the venv's CPython 3.12 names in an `SSLError` (a handshake's, and `load_verify_locations`').
const SSL_LINE: &str = "_ssl.c:1010";
const SSL_LOAD_LINE: &str = "_ssl.c:4106";
/// How many sockets redis-py opens before `RecursionError` when every connect-time health PING fails (measured from
/// rust/tools/check_queue.sh's caller of `apply_async`: 109 or 110).
pub(crate) const MAX_CONNECTS: usize = 109;

// ------------------------------------------------------------------------------------------------------- the errors

/// redis-py's error classes as a caller meets them.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PyClass {
    /// `ConnectionError` and its subclasses (`AuthenticationError`, `BusyLoadingError`): `Retry` tries again after one,
    /// and kombu and Celery's result backend count it among their connection errors.
    Connection,
    /// `TimeoutError` (and an OSError with ETIMEDOUT, which Python 3 raises as `TimeoutError`, the class
    /// `socket.timeout` names): as a `ConnectionError` to `Retry` and to kombu.
    Timeout,
    /// `ResponseError` (an error reply): one of kombu's channel errors; neither `Retry` nor Celery's result consumer
    /// tries again after one, and `on_connect` swallows one around CLIENT SETINFO.
    Response,
    /// `InvalidResponse` (a reply the parser cannot read: `Protocol Error: ...`): a `RedisError` but not a
    /// `ResponseError`, so kombu's channel errors hold it and nothing swallows or retries it.
    Invalid,
    /// Python's `ValueError` (an integer reply that is not one), which no Redis layer catches.
    Value,
    /// Python's `RecursionError`, which no Redis layer catches.
    Recursion,
}

/// A redis-py exception: its class as the layers above treat it, its Python class name (`type(exc).__name__`) and
/// `str(exc)`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub struct PyError {
    pub class: PyClass,
    pub name: &'static str,
    pub text: String,
}

impl PyError {
    /// The class's own name (`ConnectionError`, `TimeoutError`, `ResponseError`, ...).
    pub(crate) fn new(class: PyClass, text: impl Into<String>) -> Self {
        let name = match class {
            PyClass::Connection => "ConnectionError",
            PyClass::Timeout => "TimeoutError",
            PyClass::Response => "ResponseError",
            PyClass::Invalid => "InvalidResponse",
            PyClass::Value => "ValueError",
            PyClass::Recursion => "RecursionError",
        };
        PyError::named(class, name, text)
    }

    fn named(class: PyClass, name: &'static str, text: impl Into<String>) -> Self {
        PyError {
            class,
            name,
            text: text.into(),
        }
    }

    /// Whether `Retry` tries again after it (`supported_errors`: ConnectionError, TimeoutError, socket.timeout).
    pub(crate) fn retried(&self) -> bool {
        matches!(self.class, PyClass::Connection | PyClass::Timeout)
    }

    fn recursion() -> Self {
        PyError::new(PyClass::Recursion, "maximum recursion depth exceeded")
    }
}

impl fmt::Display for PyError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.text)
    }
}

impl std::error::Error for PyError {}

/// `BaseParser.parse_error(line)`: the exception an error reply is read as (`EXCEPTION_CLASSES`), and whether it is
/// `AuthenticationWrongNumberOfArgsError` (AUTH is then sent again with the password alone).
pub(crate) fn parse_error(line: &str) -> (PyError, bool) {
    use PyClass::{Connection, Response};
    let code = line.split(' ').next().unwrap_or_default();
    // `response[len(error_code) + 1:]` (past the end: empty)
    let rest = line.get(code.len() + 1..).unwrap_or_default();
    let (class, name) = match code {
        "OOM" => (Response, "OutOfMemoryError"),
        "WRONGPASS" | "NOAUTH" => (Connection, "AuthenticationError"),
        "EXECABORT" => (Response, "ExecAbortError"),
        "LOADING" => (Connection, "BusyLoadingError"),
        "NOSCRIPT" => (Response, "NoScriptError"),
        "READONLY" => (Response, "ReadOnlyError"),
        "NOPERM" => (Response, "NoPermissionError"),
        "ERR" => match rest {
            "max number of clients reached" => (Connection, "ConnectionError"),
            "invalid password"
            | "AUTH <password> called without any password configured for the default user. Are you sure your \
               configuration is correct?"
            | "Client sent AUTH, but no password is set" => (Connection, "AuthenticationError"),
            "wrong number of arguments for 'auth' command"
            | "wrong number of arguments for 'AUTH' command" => {
                let e = PyError::named(Response, "AuthenticationWrongNumberOfArgsError", rest);
                return (e, true);
            }
            "Error loading the extension. Please check the server logs."
            | "Error unloading module: the module exports one or more module-side data types, can't unload"
            | "Error unloading module: no such module with that name"
            | "Error unloading module: operation not possible." => (Response, "ModuleError"),
            _ => (Response, "ResponseError"),
        },
        _ => return (PyError::new(Response, line), false),
    };
    (PyError::named(class, name, rest), false)
}

/// Python 3's `TimeoutError` among OSErrors: a timeout of ours, or ETIMEDOUT (`socket.timeout` is `TimeoutError`, and
/// `OSError(110, ...)` is constructed as one).
fn timed_out(e: &io::Error) -> bool {
    match e.raw_os_error() {
        Some(n) => n == 110,
        None => matches!(
            e.kind(),
            io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock
        ),
    }
}

/// `os.strerror(n)`.
pub(crate) fn strerror(n: i32) -> String {
    let text = io::Error::from_raw_os_error(n).to_string();
    let tail = format!(" (os error {n})");
    text.strip_suffix(&tail).map(str::to_owned).unwrap_or(text)
}

/// `format_error_message(host_error, exc)` of an OSError met while connecting (`ConnectionError`), or
/// `Timeout connecting to server`.
fn connect_error(host: &str, e: &io::Error) -> PyError {
    if timed_out(e) {
        return PyError::new(PyClass::Timeout, "Timeout connecting to server");
    }
    let text = match e.raw_os_error() {
        Some(n) => format!("Error {n} connecting to {host}. {}.", strerror(n)),
        None => match lookup_failure(&e.to_string()) {
            Some((n, reason)) => format!("Error {n} connecting to {host}. {reason}."),
            None if e.to_string() == "socket.getaddrinfo returned an empty list" => {
                format!("Error socket.getaddrinfo returned an empty list connecting to {host}.")
            }
            None => format!("Error connecting to {host}. {e}."),
        },
    };
    PyError::new(PyClass::Connection, text)
}

/// A host name that did not resolve (`socket.gaierror(code, gai_strerror(code))`), as the standard library words it.
fn lookup_failure(text: &str) -> Option<(i32, &str)> {
    let reason = text.strip_prefix("failed to lookup address information: ")?;
    let code = match reason {
        "Name or service not known" => -2,
        "Temporary failure in name resolution" => -3,
        "Non-recoverable failure in name resolution" => -4,
        "No address associated with hostname" => -5,
        _ => return None,
    };
    Some((code, reason))
}

/// What the TLS set-up met: the CA file not read, or the handshake failing.
pub(super) enum TlsFault {
    /// `load_verify_locations` / `load_cert_chain`: an OSError (errno) or OpenSSL's refusal of the file's contents.
    File(io::Error),
    NoCertificate,
    Handshake(io::Error),
}

/// Why the chain was not trusted, as OpenSSL names it (rustls says UnknownIssuer for each).
#[derive(Debug)]
pub(super) struct Untrusted(pub &'static str);

impl fmt::Display for Untrusted {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.0)
    }
}

impl std::error::Error for Untrusted {}

/// `format_error_message` of the `ssl.SSLError` (an OSError: errno, then OpenSSL's text) Python's `wrap_socket` raises.
fn tls_error(host: &str, name: &str, fault: &TlsFault) -> PyError {
    let verify = |reason: &str| {
        format!(
            "Error 1 connecting to {host}. [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: {reason} \
             ({SSL_LINE})."
        )
    };
    let text = match fault {
        TlsFault::File(e) => match e.raw_os_error() {
            Some(n) => format!("Error {n} connecting to {host}. {}.", strerror(n)),
            None => format!("Error connecting to {host}. {e}."),
        },
        TlsFault::NoCertificate => format!(
            "Error 136 connecting to {host}. [X509: NO_CERTIFICATE_OR_CRL_FOUND] no certificate or crl found \
             ({SSL_LOAD_LINE})."
        ),
        TlsFault::Handshake(e) if e.kind() == io::ErrorKind::UnexpectedEof => format!(
            "Error 8 connecting to {host}. [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol \
             ({SSL_LINE})."
        ),
        TlsFault::Handshake(e) if e.kind() == io::ErrorKind::TimedOut => {
            return PyError::new(PyClass::Timeout, "Timeout connecting to server");
        }
        TlsFault::Handshake(e) => match e.get_ref().and_then(|i| i.downcast_ref::<rustls::Error>())
        {
            Some(rustls::Error::InvalidCertificate(c)) => match c {
                CertificateError::Other(other) => match other.0.downcast_ref::<Untrusted>() {
                    Some(why) => verify(why.0),
                    None => verify(&c.to_string()),
                },
                CertificateError::UnknownIssuer => verify("unable to get local issuer certificate"),
                CertificateError::Expired | CertificateError::ExpiredContext { .. } => {
                    verify("certificate has expired")
                }
                CertificateError::NotValidYet | CertificateError::NotValidYetContext { .. } => {
                    verify("certificate is not yet valid")
                }
                CertificateError::NotValidForName
                | CertificateError::NotValidForNameContext { .. } => {
                    if name.parse::<std::net::IpAddr>().is_ok() {
                        verify(&format!(
                            "IP address mismatch, certificate is not valid for '{name}'."
                        ))
                    } else {
                        verify(&format!(
                            "Hostname mismatch, certificate is not valid for '{name}'."
                        ))
                    }
                }
                CertificateError::BadSignature => verify("certificate signature failure"),
                other => verify(&other.to_string()),
            },
            Some(rustls::Error::AlertReceived(alert)) if alert_reason(*alert).is_some() => format!(
                "Error 1 connecting to {host}. {} ({SSL_LINE}).",
                alert_reason(*alert).unwrap_or_default()
            ),
            Some(rustls::Error::InvalidMessage(InvalidMessage::InvalidContentType)) => format!(
                "Error 1 connecting to {host}. [SSL: WRONG_VERSION_NUMBER] wrong version number ({SSL_LINE})."
            ),
            _ => match e.raw_os_error() {
                Some(n) => format!("Error {n} connecting to {host}. {}.", strerror(n)),
                None => format!("Error connecting to {host}. {e}."),
            },
        },
    };
    PyError::new(PyClass::Connection, text)
}

/// OpenSSL's reason for an alert the server sent (`SSL_R_*_ALERT_*`).
fn alert_reason(alert: rustls::AlertDescription) -> Option<&'static str> {
    use rustls::AlertDescription as A;
    Some(match alert {
        A::HandshakeFailure => "[SSL: SSLV3_ALERT_HANDSHAKE_FAILURE] sslv3 alert handshake failure",
        A::CertificateRequired => {
            "[SSL: TLSV13_ALERT_CERTIFICATE_REQUIRED] tlsv13 alert certificate required"
        }
        A::ProtocolVersion => "[SSL: TLSV1_ALERT_PROTOCOL_VERSION] tlsv1 alert protocol version",
        A::BadCertificate => "[SSL: SSLV3_ALERT_BAD_CERTIFICATE] sslv3 alert bad certificate",
        A::UnknownCA => "[SSL: TLSV1_ALERT_UNKNOWN_CA] tlsv1 alert unknown ca",
        A::InternalError => "[SSL: TLSV1_ALERT_INTERNAL_ERROR] tlsv1 alert internal error",
        _ => return None,
    })
}

// ------------------------------------------------------------------------------------------------------ the replies

/// One RESP2 reply as redis-py's `_RESP2Parser` returns it (an error reply only as an element or a `ResponseError`).
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum Reply {
    Status(Vec<u8>),
    Int(i64),
    Bulk(Option<Vec<u8>>),
    Array(Option<Vec<Reply>>),
    Error(String),
}

impl Reply {
    /// `str_if_bytes(reply) == word`.
    fn is(&self, word: &str) -> bool {
        matches!(self, Reply::Status(b) | Reply::Bulk(Some(b)) if b == word.as_bytes())
    }
}

/// Python's `repr(bytes)`.
fn bytes_repr(b: &[u8]) -> String {
    let quote = if b.contains(&b'\'') && !b.contains(&b'"') {
        '"'
    } else {
        '\''
    };
    let mut out = format!("b{quote}");
    for &c in b {
        match c {
            b'\\' => out.push_str("\\\\"),
            b'\t' => out.push_str("\\t"),
            b'\n' => out.push_str("\\n"),
            b'\r' => out.push_str("\\r"),
            c if char::from(c) == quote => {
                out.push('\\');
                out.push(quote);
            }
            0x20..=0x7e => out.push(char::from(c)),
            c => out.push_str(&format!("\\x{c:02x}")),
        }
    }
    out.push(quote);
    out
}

// ------------------------------------------------------------------------------------------------------ the socket

/// How the first part of a set-up ended when it did not finish.
enum Head {
    /// The health PING failed with a connection error: redis-py connects again inside it.
    Again,
    Raised(PyError),
}

/// The stream and the bytes read past the replies taken so far (redis-py's `SocketBuffer`).
pub(super) struct Sock {
    pub io: Box<dyn Io>,
    pub buf: Vec<u8>,
}

/// One redis-py connection object: its socket while connected and `next_health_check` (None: 0, never answered).
pub(crate) struct PyConn {
    target: Arc<Target>,
    profile: Profile,
    sock: Option<Sock>,
    next_health: Option<Instant>,
}

impl PyConn {
    pub(crate) fn new(target: Arc<Target>, profile: Profile) -> Self {
        PyConn {
            target,
            profile,
            sock: None,
            next_health: None,
        }
    }

    /// A connection object whose `next_health_check` is carried over (the same object connecting again).
    pub(super) fn with_health(
        target: Arc<Target>,
        profile: Profile,
        next_health: Option<Instant>,
    ) -> Self {
        PyConn {
            next_health,
            ..PyConn::new(target, profile)
        }
    }

    pub(crate) fn next_health(&self) -> Option<Instant> {
        self.next_health
    }

    /// The socket and what was read past the replies, for redis-rs (None when not connected).
    pub(super) fn into_sock(self) -> Option<Sock> {
        self.sock
    }

    /// `_host_error()`.
    pub(crate) fn host_error(&self) -> String {
        host_error(&self.target)
    }

    /// `disconnect()`: the socket closed (shut down both ways first, as redis-py does).
    pub(crate) fn disconnect(&mut self) {
        self.sock = None;
    }

    fn socket_timeout(&self) -> Option<Duration> {
        self.profile.socket()
    }

    fn health_interval(&self) -> Option<Duration> {
        self.profile.health()
    }

    /// `Retry(NoBackoff(), n)`'s n: 1 where `retry_on_timeout` is set.
    fn retries(&self) -> u32 {
        self.profile.retries()
    }

    /// `connect()`: nothing when connected; else the socket (`_connect`, a socket timeout tried again `retries` times),
    /// then `on_connect`, the socket dropped again when that raises a redis error.
    ///
    /// redis-py recurses where the set-up's health PING fails with a connection error: that level's `Retry` drops the
    /// socket and connects again (the next level, which PINGs inside its own set-up), then PINGs on the new socket and
    /// goes on with its own set-up there. Here the levels are counted, not nested: the sockets are opened in turn until
    /// one's set-up PING does not fail that way, its set-up finished, then each level above it PINGs and finishes its
    /// own on that socket; any error is raised from the top, `RecursionError` past `MAX_CONNECTS` sockets.
    pub(crate) async fn connect(&mut self) -> Result<(), PyError> {
        if self.sock.is_some() {
            return Ok(());
        }
        if self.profile.asyncio() {
            self.open().await?;
            let set_up = self.on_connect_asyncio().await;
            return set_up.inspect_err(|_| self.disconnect());
        }
        let mut levels = 0;
        let skip_name = loop {
            self.open().await?;
            match self.set_up_head().await {
                Ok(skip_name) => break skip_name,
                Err(Head::Again) => {
                    levels += 1;
                    if levels >= MAX_CONNECTS {
                        return Err(PyError::recursion());
                    }
                }
                Err(Head::Raised(e)) => {
                    self.disconnect();
                    return Err(e);
                }
            }
        };
        let mut set_up = self.set_up_tail(skip_name).await;
        for _ in 0..levels {
            if set_up.is_err() {
                break;
            }
            // the level above: its health check's second try PINGs on this socket, then its set-up goes on
            set_up = match self.send_ping().await {
                Ok(()) => self.set_up_tail(false).await,
                Err(e) if e.class == PyClass::Response => self.set_up_tail(true).await,
                Err(e) => Err(e),
            };
        }
        set_up.inspect_err(|_| self.disconnect())
    }

    /// The socket (`_connect` under `Retry`: a socket timeout tried again `retries` times).
    async fn open(&mut self) -> Result<(), PyError> {
        let mut failures = 0;
        let io = loop {
            match super::open_py(&self.target, self.profile).await {
                Ok(io) => break io,
                Err(e) if e.class == PyClass::Timeout && failures < self.retries() => failures += 1,
                Err(e) => return Err(e),
            }
        };
        self.sock = Some(Sock {
            io,
            buf: Vec::new(),
        });
        Ok(())
    }

    /// The credentials `UsernamePasswordCredentialProvider.get_credentials()` gives (None without any).
    fn auth_args(&self) -> Option<Vec<Vec<u8>>> {
        let t = &self.target;
        let username = t.username.as_deref().filter(|u| !u.is_empty());
        let password = t.password.as_deref().filter(|p| !p.is_empty());
        if username.is_none() && password.is_none() {
            return None;
        }
        let password = t.password.clone().unwrap_or_default().into_bytes();
        Some(match username {
            Some(u) => vec![u.as_bytes().to_vec(), password],
            None => vec![password],
        })
    }

    /// AUTH as `on_connect` sends it (`check_health=False`), again with the password alone after
    /// `AuthenticationWrongNumberOfArgsError`; anything but OK is `Invalid Username or Password`.
    async fn auth(&mut self, args: &[Vec<u8>]) -> Result<(), PyError> {
        let mut cmd: Vec<&[u8]> = vec![b"AUTH"];
        cmd.extend(args.iter().map(Vec::as_slice));
        self.send_command(&cmd, false).await?;
        let reply = match self.read_reply().await? {
            Err(e) if e.1 => {
                let last = args.last().map(Vec::as_slice).unwrap_or_default();
                self.send_command(&[b"AUTH", last], false).await?;
                self.read_response().await?
            }
            Err((e, _)) => return Err(e),
            Ok(reply) => reply,
        };
        if !reply.is("OK") {
            return Err(PyError::named(
                PyClass::Connection,
                "AuthenticationError",
                "Invalid Username or Password",
            ));
        }
        Ok(())
    }

    /// The blocking client's `on_connect` up to the first SETINFO's health check: AUTH, then (when due) the PING's first
    /// try. `Ok(true)` when the PING raised a `ResponseError` (swallowed with that SETINFO), `Err(Again)` when it failed
    /// with a connection error (the socket dropped: the next level connects).
    async fn set_up_head(&mut self) -> Result<bool, Head> {
        if let Some(args) = self.auth_args() {
            self.auth(&args).await.map_err(Head::Raised)?;
        }
        if !self.health_due() {
            return Ok(false);
        }
        match self.send_ping().await {
            Ok(()) => Ok(false),
            Err(e) if e.class == PyClass::Response => Ok(true),
            Err(e) if e.retried() => {
                self.disconnect();
                Err(Head::Again)
            }
            Err(e) => Err(Head::Raised(e)),
        }
    }

    /// The rest of the blocking client's `on_connect`: CLIENT SETINFO LIB-NAME (unless its health check raised a
    /// `ResponseError`) and LIB-VER, each under `except ResponseError: pass`, then SELECT (anything but OK is
    /// `Invalid Database`).
    async fn set_up_tail(&mut self, skip_name: bool) -> Result<(), PyError> {
        let infos = [("LIB-NAME", LIB_NAME), ("LIB-VER", LIB_VER)];
        for (key, value) in infos.into_iter().skip(usize::from(skip_name)) {
            let cmd: [&[u8]; 4] = [b"CLIENT", b"SETINFO", key.as_bytes(), value.as_bytes()];
            let sent = match self.send_command(&cmd, true).await {
                Ok(()) => self.read_response().await.map(drop),
                Err(e) => Err(e),
            };
            match sent {
                Err(e) if e.class == PyClass::Response => {}
                Err(e) => return Err(e),
                Ok(()) => {}
            }
        }
        if self.target.db != 0 {
            let db = self.target.db.to_string();
            self.send_command(&[b"SELECT", db.as_bytes()], true).await?;
            if !self.read_response().await?.is("OK") {
                return Err(PyError::new(PyClass::Connection, "Invalid Database"));
            }
        }
        Ok(())
    }

    /// The asyncio client's `on_connect`: AUTH, then the two SETINFOs and SELECT sent together and their replies read
    /// in turn (no health check: its interval is 0).
    async fn on_connect_asyncio(&mut self) -> Result<(), PyError> {
        if let Some(args) = self.auth_args() {
            self.auth(&args).await?;
        }
        let db = self.target.db.to_string();
        let mut packed = Vec::new();
        packed.extend(pack(&[
            b"CLIENT",
            b"SETINFO",
            b"LIB-NAME",
            LIB_NAME.as_bytes(),
        ]));
        packed.extend(pack(&[
            b"CLIENT",
            b"SETINFO",
            b"LIB-VER",
            LIB_VER.as_bytes(),
        ]));
        if self.target.db != 0 {
            packed.extend(pack(&[b"SELECT", db.as_bytes()]));
        }
        self.send_packed(&packed).await?;
        for _ in 0..2 {
            match self.read_response().await {
                Err(e) if e.class == PyClass::Response => {}
                Err(e) => return Err(e),
                Ok(_) => {}
            }
        }
        if self.target.db != 0 && !self.read_response().await?.is("OK") {
            return Err(PyError::new(PyClass::Connection, "Invalid Database"));
        }
        Ok(())
    }

    /// `check_health()`: when the interval has passed since the last reply, `Retry.call_with_retry(_send_ping,
    /// _ping_failed)`.
    pub(crate) async fn check_health(&mut self) -> Result<(), PyError> {
        if !self.health_due() {
            return Ok(());
        }
        let mut failures = 0;
        loop {
            match Box::pin(self.send_ping()).await {
                Ok(()) => return Ok(()),
                Err(e) if e.retried() => {
                    failures += 1;
                    self.disconnect();
                    if failures > self.retries() {
                        return Err(e);
                    }
                }
                Err(e) => return Err(e),
            }
        }
    }

    pub(crate) fn health_due(&self) -> bool {
        self.health_interval().is_some() && self.next_health.is_none_or(|at| Instant::now() > at)
    }

    /// `_send_ping`: PING sent without a health check (connecting first when not connected), anything but PONG a
    /// `ConnectionError`.
    async fn send_ping(&mut self) -> Result<(), PyError> {
        self.send_command(&[b"PING"], false).await?;
        if !self.read_response().await?.is("PONG") {
            return Err(PyError::new(
                PyClass::Connection,
                "Bad response from PING health check",
            ));
        }
        Ok(())
    }

    /// `send_command(*args, check_health=..)`.
    pub(crate) async fn send_command(
        &mut self,
        args: &[&[u8]],
        check_health: bool,
    ) -> Result<(), PyError> {
        self.send_packed_checked(&pack(args), check_health).await
    }

    /// `send_packed_command(command, check_health)`: connected first, the health checked, then written.
    pub(crate) async fn send_packed_checked(
        &mut self,
        packed: &[u8],
        check_health: bool,
    ) -> Result<(), PyError> {
        if self.sock.is_none() {
            Box::pin(self.connect()).await?;
        }
        if check_health {
            self.check_health().await?;
        }
        self.send_packed(packed).await
    }

    /// The write (`sendall`); a failure drops the socket.
    async fn send_packed(&mut self, packed: &[u8]) -> Result<(), PyError> {
        let limit = self.socket_timeout();
        let Some(sock) = self.sock.as_mut() else {
            return Err(PyError::new(
                PyClass::Connection,
                "Connection closed by server.",
            ));
        };
        let wrote = super::within(limit, async {
            sock.io.write_all(packed).await?;
            sock.io.flush().await
        })
        .await;
        match wrote {
            Ok(()) => Ok(()),
            Err(e) => {
                self.disconnect();
                Err(write_error(&e))
            }
        }
    }

    /// `read_response()`: an error reply raised (a `ResponseError` after the health clock moved on; a
    /// `ConnectionError` one at once, the socket dropped).
    pub(crate) async fn read_response(&mut self) -> Result<Reply, PyError> {
        self.read_reply().await?.map_err(|(e, _)| e)
    }

    /// `read_response()` with an error reply's `AuthenticationWrongNumberOfArgsError` flag.
    async fn read_reply(&mut self) -> Result<Result<Reply, (PyError, bool)>, PyError> {
        let host = self.host_error();
        let asyncio = self.profile.asyncio();
        let limit = self.socket_timeout();
        let Some(sock) = self.sock.as_mut() else {
            return Err(PyError::new(
                PyClass::Connection,
                "Connection closed by server.",
            ));
        };
        let got = Box::pin(parse(sock, limit)).await;
        let reply = match got {
            Ok(reply) => reply,
            Err(Read::Io(e)) => {
                self.disconnect();
                return Err(read_error(&e, &host, asyncio));
            }
            Err(Read::Raised(e)) => {
                self.disconnect();
                return Err(e);
            }
        };
        if let Some(every) = self.health_interval() {
            self.next_health = Some(Instant::now() + every);
        }
        Ok(match reply {
            Reply::Error(line) => Err(parse_error(&line)),
            reply => Ok(reply),
        })
    }

    /// `Connection.can_read()` on a connected socket: whether data waits (kept as redis-py's buffer keeps it); the
    /// server's close raises `Connection closed by server.`, a socket error `Error while reading from ...`.
    pub(crate) fn can_read(&mut self) -> Result<bool, PyError> {
        let host = self.host_error();
        let Some(sock) = self.sock.as_mut() else {
            return Ok(false);
        };
        if !sock.buf.is_empty() {
            return Ok(true);
        }
        let mut cx = Context::from_waker(Waker::noop());
        let mut room = [0u8; 4096];
        let mut buf = ReadBuf::new(&mut room);
        match std::pin::Pin::new(&mut *sock.io).poll_read(&mut cx, &mut buf) {
            // (`SocketBuffer._read_from_socket`: an empty read is the server's close)
            Poll::Ready(Ok(())) if buf.filled().is_empty() => Err(PyError::new(
                PyClass::Connection,
                "Connection closed by server.",
            )),
            Poll::Ready(Ok(())) => {
                sock.buf.extend_from_slice(buf.filled());
                Ok(true)
            }
            // (a timeout is "nothing to read"; another OSError drops the socket)
            Poll::Ready(Err(e)) if timed_out(&e) => Ok(false),
            Poll::Ready(Err(e)) => {
                self.disconnect();
                let args = match e.raw_os_error() {
                    Some(n) => format!("({n}, '{}')", strerror(n)),
                    None => format!("('{e}',)"),
                };
                Err(PyError::new(
                    PyClass::Connection,
                    format!("Error while reading from {host}: {args}"),
                ))
            }
            Poll::Pending => Ok(false),
        }
    }
}

/// `host:port` (or the socket's path) as redis-py's `_host_error()` gives it.
pub(crate) fn host_error(target: &Target) -> String {
    match &target.addr {
        Addr::Tcp { host, port } => format!("{host}:{port}"),
        Addr::Unix(path) => path.clone(),
    }
}

/// The RESP2 packing of a command (`PythonRespSerializer`).
pub(crate) fn pack(args: &[&[u8]]) -> Vec<u8> {
    let mut out = format!("*{}\r\n", args.len()).into_bytes();
    for a in args {
        out.extend_from_slice(format!("${}\r\n", a.len()).as_bytes());
        out.extend_from_slice(a);
        out.extend_from_slice(b"\r\n");
    }
    out
}

/// `send_packed_command`'s words: `Timeout writing to socket`, or `Error {errno} while writing to socket. {strerror}.`.
pub(crate) fn write_error(e: &io::Error) -> PyError {
    if timed_out(e) {
        return PyError::new(PyClass::Timeout, "Timeout writing to socket");
    }
    let text = match e.raw_os_error() {
        Some(n) => format!("Error {n} while writing to socket. {}.", strerror(n)),
        None => format!("Error UNKNOWN while writing to socket. {e}."),
    };
    PyError::new(PyClass::Connection, text)
}

/// `read_response`'s words: the blocking `SocketBuffer`'s `Timeout reading from socket` (the asyncio client's
/// `Timeout reading from {host}`), `Error while reading from {host} : {e.args}`, or the parser's
/// `Connection closed by server.`.
fn read_error(e: &io::Error, host: &str, asyncio: bool) -> PyError {
    if timed_out(e) {
        let text = if asyncio {
            format!("Timeout reading from {host}")
        } else {
            "Timeout reading from socket".to_owned()
        };
        return PyError::new(PyClass::Timeout, text);
    }
    let text = match e.raw_os_error() {
        Some(n) => format!("Error while reading from {host} : ({n}, '{}')", strerror(n)),
        None => "Connection closed by server.".to_owned(),
    };
    PyError::new(PyClass::Connection, text)
}

enum Read {
    Io(io::Error),
    Raised(PyError),
}

impl From<io::Error> for Read {
    fn from(e: io::Error) -> Self {
        Read::Io(e)
    }
}

/// More bytes into the buffer (each read bounded by the socket timeout, as `settimeout` bounds each `recv`).
async fn fill(sock: &mut Sock, limit: Option<Duration>) -> Result<(), Read> {
    let mut room = [0u8; 4096];
    let n = super::within(
        limit,
        tokio::io::AsyncReadExt::read(&mut sock.io, &mut room),
    )
    .await?;
    if n == 0 {
        return Err(Read::Raised(PyError::new(
            PyClass::Connection,
            "Connection closed by server.",
        )));
    }
    sock.buf.extend_from_slice(&room[..n]);
    Ok(())
}

async fn line(sock: &mut Sock, limit: Option<Duration>) -> Result<Vec<u8>, Read> {
    loop {
        if let Some(at) = sock.buf.windows(2).position(|w| w == b"\r\n") {
            let line = sock.buf[..at].to_vec();
            sock.buf.drain(..at + 2);
            return Ok(line);
        }
        fill(sock, limit).await?;
    }
}

/// `_RESP2Parser._read_response`: one reply (an error reply that is a `ConnectionError` raised wherever it stands).
async fn parse(sock: &mut Sock, limit: Option<Duration>) -> Result<Reply, Read> {
    let raw = line(sock, limit).await?;
    let (byte, rest) = raw.split_first().map_or((0, &raw[..]), |(b, r)| (*b, r));
    let int = |r: &[u8]| -> Result<i64, Read> {
        std::str::from_utf8(r)
            .ok()
            .and_then(|s| s.trim().parse().ok())
            .ok_or_else(|| {
                Read::Raised(PyError::new(
                    PyClass::Value,
                    format!("invalid literal for int() with base 10: {}", bytes_repr(r)),
                ))
            })
    };
    match byte {
        b'-' => {
            let text = String::from_utf8_lossy(rest).into_owned();
            let (e, _) = parse_error(&text);
            if e.class == PyClass::Connection {
                return Err(Read::Raised(e));
            }
            Ok(Reply::Error(text))
        }
        b'+' => Ok(Reply::Status(rest.to_vec())),
        b':' => Ok(Reply::Int(int(rest)?)),
        b'$' if rest == b"-1" => Ok(Reply::Bulk(None)),
        b'$' => {
            let n = usize::try_from(int(rest)?).unwrap_or_default();
            while sock.buf.len() < n + 2 {
                fill(sock, limit).await?;
            }
            let data = sock.buf[..n].to_vec();
            sock.buf.drain(..n + 2);
            Ok(Reply::Bulk(Some(data)))
        }
        b'*' if rest == b"-1" => Ok(Reply::Array(None)),
        b'*' => {
            let n = int(rest)?;
            let mut items = Vec::new();
            for _ in 0..n {
                items.push(Box::pin(parse(sock, limit)).await?);
            }
            Ok(Reply::Array(Some(items)))
        }
        // (`readline()` returns the line without its CRLF)
        _ => Err(Read::Raised(PyError::new(
            PyClass::Invalid,
            format!("Protocol Error: {}", bytes_repr(&raw)),
        ))),
    }
}

/// The TCP connect's failure, or the TLS set-up's, worded as redis-py's `connect()` raises it.
pub(super) fn open_error(target: &Target, e: super::OpenFault) -> PyError {
    let host = host_error(target);
    match e {
        super::OpenFault::Connect(e) => connect_error(&host, &e),
        super::OpenFault::Tls(fault) => {
            let name = match &target.addr {
                Addr::Tcp { host, .. } => host.as_str(),
                Addr::Unix(path) => path.as_str(),
            };
            tls_error(&host, name, &fault)
        }
        super::OpenFault::Asyncio { errno, text } => PyError::new(
            PyClass::Connection,
            match errno {
                Some(n) => format!("Error {n} connecting to {host}. {text}."),
                None => format!("Error {text} connecting to {host}."),
            },
        ),
        // (asyncio's transport raises a bare exception for the server's close mid-handshake)
        super::OpenFault::AsyncioTls(TlsFault::Handshake(e))
            if e.kind() == io::ErrorKind::UnexpectedEof =>
        {
            PyError::new(PyClass::Connection, format!("Error connecting to {host}."))
        }
        super::OpenFault::AsyncioTls(fault) => {
            let name = match &target.addr {
                Addr::Tcp { host, .. } => host.as_str(),
                Addr::Unix(path) => path.as_str(),
            };
            tls_error(&host, name, &fault)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn error_lines_read_as_redis_py_reads_them() {
        // [line, str(parse_error(line)), the class, AuthenticationWrongNumberOfArgsError]
        let cases = [
            (
                "WRONGPASS invalid username-password pair",
                "invalid username-password pair",
                PyClass::Connection,
                false,
            ),
            (
                "ERR wrong number of arguments for 'auth' command",
                "wrong number of arguments for 'auth' command",
                PyClass::Response,
                true,
            ),
            (
                "ERR DB index is out of range",
                "DB index is out of range",
                PyClass::Response,
                false,
            ),
            (
                "NOAUTH Authentication required.",
                "Authentication required.",
                PyClass::Connection,
                false,
            ),
            (
                "MOVED 3999 127.0.0.1:6381",
                "MOVED 3999 127.0.0.1:6381",
                PyClass::Response,
                false,
            ),
            ("LOADING", "", PyClass::Connection, false),
        ];
        for (line, text, class, wrong) in cases {
            let (e, w) = parse_error(line);
            assert_eq!(
                (e.text.as_str(), e.class, w),
                (text, class, wrong),
                "{line:?}"
            );
        }
        // `type(parse_error(line)).__name__`
        for (line, name) in [
            ("WRONGPASS x", "AuthenticationError"),
            ("ERR invalid password", "AuthenticationError"),
            ("ERR max number of clients reached", "ConnectionError"),
            ("LOADING x", "BusyLoadingError"),
            ("OOM x", "OutOfMemoryError"),
            ("READONLY x", "ReadOnlyError"),
            (
                "ERR wrong number of arguments for 'auth' command",
                "AuthenticationWrongNumberOfArgsError",
            ),
            ("ERR DB index is out of range", "ResponseError"),
            ("MOVED 1 h:1", "ResponseError"),
        ] {
            assert_eq!(parse_error(line).0.name, name, "{line:?}");
        }
    }

    #[test]
    fn bytes_read_as_python_s_repr() {
        assert_eq!(bytes_repr(b"?x\r\n"), "b'?x\\r\\n'");
        assert_eq!(bytes_repr(b"it's"), "b\"it's\"");
        assert_eq!(bytes_repr(b"\x00\xff"), "b'\\x00\\xff'");
    }

    #[test]
    fn socket_errors_read_as_redis_py_words_them() {
        let host = "cache.example.com:6379";
        assert_eq!(
            connect_error(host, &io::Error::from_raw_os_error(111)).text,
            "Error 111 connecting to cache.example.com:6379. Connection refused."
        );
        assert_eq!(
            connect_error(host, &io::Error::from(io::ErrorKind::TimedOut)),
            PyError::new(PyClass::Timeout, "Timeout connecting to server")
        );
        assert_eq!(
            write_error(&io::Error::from_raw_os_error(104)).text,
            "Error 104 while writing to socket. Connection reset by peer."
        );
        assert_eq!(
            read_error(&io::Error::from(io::ErrorKind::TimedOut), host, false).text,
            "Timeout reading from socket"
        );
        assert_eq!(
            read_error(&io::Error::from(io::ErrorKind::TimedOut), host, true).text,
            "Timeout reading from cache.example.com:6379"
        );
        assert_eq!(
            read_error(&io::Error::from_raw_os_error(104), host, false).text,
            "Error while reading from cache.example.com:6379 : (104, 'Connection reset by peer')"
        );
    }

    /// The texts the venv's redis-py raised against local TLS servers (rust/tools/check_queue.sh's notes).
    #[test]
    fn tls_failures_read_as_python_s_ssl_words_them() {
        let host = "127.0.0.1:6390";
        let rustls_err =
            |e: rustls::Error| TlsFault::Handshake(io::Error::new(io::ErrorKind::InvalidData, e));
        let cases = [
            (
                rustls_err(rustls::Error::InvalidCertificate(
                    CertificateError::UnknownIssuer,
                )),
                "Error 1 connecting to 127.0.0.1:6390. [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: \
                 unable to get local issuer certificate (_ssl.c:1010).",
            ),
            (
                rustls_err(rustls::Error::InvalidCertificate(
                    CertificateError::NotValidForName,
                )),
                "Error 1 connecting to 127.0.0.1:6390. [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: \
                 IP address mismatch, certificate is not valid for '127.0.0.1'. (_ssl.c:1010).",
            ),
            (
                rustls_err(rustls::Error::InvalidMessage(
                    InvalidMessage::InvalidContentType,
                )),
                "Error 1 connecting to 127.0.0.1:6390. [SSL: WRONG_VERSION_NUMBER] wrong version number \
                 (_ssl.c:1010).",
            ),
            (
                TlsFault::Handshake(io::Error::from(io::ErrorKind::UnexpectedEof)),
                "Error 8 connecting to 127.0.0.1:6390. [SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in \
                 violation of protocol (_ssl.c:1010).",
            ),
            (
                TlsFault::File(io::Error::from_raw_os_error(2)),
                "Error 2 connecting to 127.0.0.1:6390. No such file or directory.",
            ),
            (
                TlsFault::NoCertificate,
                "Error 136 connecting to 127.0.0.1:6390. [X509: NO_CERTIFICATE_OR_CRL_FOUND] no certificate or crl \
                 found (_ssl.c:4106).",
            ),
        ];
        for (fault, want) in cases {
            assert_eq!(tls_error(host, "127.0.0.1", &fault).text, want);
        }
        let self_signed = rustls_err(rustls::Error::InvalidCertificate(CertificateError::Other(
            rustls::OtherError(Arc::new(Untrusted("self-signed certificate"))),
        )));
        assert_eq!(
            tls_error(host, "127.0.0.1", &self_signed).text,
            "Error 1 connecting to 127.0.0.1:6390. [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: \
             self-signed certificate (_ssl.c:1010)."
        );
        assert_eq!(
            tls_error(
                "cache.example.com:6390",
                "cache.example.com",
                &rustls_err(rustls::Error::InvalidCertificate(
                    CertificateError::NotValidForName
                ))
            )
            .text,
            "Error 1 connecting to cache.example.com:6390. [SSL: CERTIFICATE_VERIFY_FAILED] certificate verify \
             failed: Hostname mismatch, certificate is not valid for 'cache.example.com'. (_ssl.c:1010)."
        );
    }
}
