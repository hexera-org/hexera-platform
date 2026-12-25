//! The publish of one message as Celery 5.4's `apply_async` publishes it on kombu 5.4.2's Redis transport with redis-py
//! 5.2.1: `Producer.publish(retry=True, retry_policy=task_publish_retry_policy)`, that is kombu's `Connection.ensure`
//! around `_publish` (the queue declared once per connection, then LPUSH). celery_app sets no policy, so Celery's
//! default stands (`max_retries` 3, `interval_start` 0, `interval_step` 0.2, `interval_max` 1).
//!
//! What `ensure` retries is the transport's `recoverable_connection_errors`, which kombu's Redis transport does not
//! define: it falls back to `connection_errors + channel_errors`, which hold every redis-py error a publish meets (error
//! replies such as READONLY, WRONGTYPE, OOM or LOADING included, timeouts, a closed or refused connection). The rule:
//! - a try that fails drops the connection (`collect()`, its declarations forgotten) and makes a new one
//!   (`_ensure_connection(max_retries=3)`: a new connection and the channel's PING, up to four times, waiting 0 s,
//!   0.2 s and 0.4 s between them); when all four fail, the last connection error is raised;
//! - the publish is then tried once more on the new connection, the queue declared again; when that try fails too it
//!   is raised (the transport cannot tell a recoverable error from another, so `ensure` gives up after one new
//!   connection, `max_retries` notwithstanding);
//! - a connection not made yet (the first publish of the process, or the next one after a new connection failed) is
//!   made first as `default_channel` makes it (`_ensure_connection(timeout=broker_connection_timeout)`: tried until
//!   10 s have passed, waiting 2 s, 4 s, 6 s, ... between tries), its failure raised at once.
//!
//! What is raised is kombu's `OperationalError(str(exc))`, which the callers write as Python's
//! `f"{type(exc).__name__}: {exc}"`: `OperationalError: ` and redis-py's text of the error (`str(exc)`).
//! rust/tools/check_queue.sh compares the outcome, the commands and the waits with Celery's own `apply_async` against a
//! scripted Redis.
//!
//! The producers are pooled as Celery pools them (up to `broker_pool_limit`, the last given back taken first), each with
//! its own connection, made, kept and closed as kombu's channel keeps its socket, and its own declarations.
//!
//! Left different (rust/HANDOFF.md):
//! - Celery's result backend is not touched. Python's `send_task` first SUBSCRIBEs to the task's result key
//!   (`backend.on_task_call`), its connection made again up to 20 times, 1 s apart, when it fails; so with Redis
//!   unreachable Python waits about 19 s before it fails (with the same `OperationalError` text), and a Redis back within
//!   that window lets the publish succeed where this one fails after its own 0.6 s of new connections.
//! - A kept connection the server closed while idle fails the first try here (then the new connection and the second
//!   try, the queue declared again), where redis-py notices it (`can_read`) and connects again inside the first try:
//!   the same outcome, other commands. redis_client exposes no closed flag of a connection of its own.
//! - redis-py's PING when it connects (`health_check_interval`): when it fails with a connection error or the server
//!   closes the socket, redis-py connects again inside itself, over and over, and with no password set the publish
//!   raises `RecursionError: maximum recursion depth exceeded` at once; here the PING is not sent, and the failure is
//!   an `OperationalError` after the retries.
//! - Errors while redis-rs sets a connection up (AUTH, SELECT, TLS) carry redis-rs's or rustls's words (a refused AUTH
//!   reads `Password authentication failed- AuthenticationFailed`, where redis-py gives the server's text).

use std::collections::BTreeSet;
use std::io;
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::{Duration, Instant};

use model_inference::settings::bool_env;
use redis::aio::ConnectionLike as _;
use redis::{RedisError, Value as Reply};

use crate::python_api::optional_env;
use crate::redis_client::{Addr, BROKER, Client, Conn};

/// `_ensure_connection(max_retries=3, interval_start=0, interval_step=0.2, interval_max=1)` after a failed try: the
/// waits between its four connections (`fxrange(0, 1, 0.2)`; the fourth failure is raised).
const RECONNECT_WAITS_MS: [u64; 3] = [0, 200, 400];
/// celery_app's `broker_connection_timeout` (BROKER_CONNECT_TIMEOUT_SECONDS), kombu's `connect_timeout`: how long a
/// connection not made yet is tried for.
const CONNECT_FOR: Duration = Duration::from_secs(10);
/// The errnos only a connect returns (ECONNREFUSED, EHOSTUNREACH, ENETUNREACH, EADDRNOTAVAIL; ETIMEDOUT as well while
/// connecting).
const CONNECT_ERRNOS: [i32; 4] = [111, 113, 101, 99];
/// kombu's Redis `priority_steps` (a priority's own key is `queue + "\x06\x16" + priority`, 0 the queue's own).
const PRIORITY_STEPS: [u8; 4] = [0, 3, 6, 9];

/// One of Celery's pooled producers (`amqp.producer_pool`), that is one kombu `Connection` with its state: its
/// connection of its own (None until made, and again after a new connection failed) with when it last answered, the
/// queues declared on it (`declared_entities`, kept once a declare succeeded) and the queues its transport holds a
/// binding of (the virtual channel's `BrokerState`, kept before the binding is written, so a binding that failed to be
/// written is not written again on that transport).
#[derive(Default)]
struct Producer {
    conn: Option<(Conn, Instant)>,
    declared: BTreeSet<&'static str>,
    bound: BTreeSet<&'static str>,
}

/// The pool's idle producers, the last given back taken first (kombu's `Resource` keeps a LIFO queue).
static IDLE: Mutex<Vec<Producer>> = Mutex::new(Vec::new());
/// `broker_pool_limit` (Celery's default 10): a publish past it waits for a producer (`acquire(block=True)`).
static LIMIT: tokio::sync::Semaphore = tokio::sync::Semaphore::const_new(10);

fn idle() -> MutexGuard<'static, Vec<Producer>> {
    IDLE.lock().unwrap_or_else(PoisonError::into_inner)
}

/// What a step raised, as redis-py's `str(exc)`: `Kombu` for an error of the transport's `connection_errors +
/// channel_errors` (`ensure` tries again after it; raised as `OperationalError`), `Other` for one it does not know
/// (redis-py's `WatchError`), raised as it is (`Class: text`).
#[derive(Debug, PartialEq)]
pub(super) enum Fault {
    Kombu(String),
    Other(String),
}

impl Fault {
    /// `f"{type(exc).__name__}: {exc}"` of what `apply_async` raises.
    pub(super) fn raised(self) -> String {
        match self {
            Fault::Kombu(text) => format!("OperationalError: {text}"),
            Fault::Other(text) => text,
        }
    }
}

/// `producer.publish(..., retry=True, retry_policy=...)` of `payload` onto `queue`, on a producer of the pool (given
/// back whatever the outcome, as `producer_or_acquire`'s `with` gives it back).
pub(super) async fn publish(queue: &'static str, payload: &str) -> Result<(), Fault> {
    // (a URL Rust does not read as Python does never reaches here: `python_when_unsupported` hands the request over)
    let client =
        crate::redis_client::open_profile(BROKER).map_err(|e| Fault::Other(e.to_string()))?;
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    let _turn = LIMIT
        .acquire()
        .await
        .map_err(|e| Fault::Other(e.to_string()))?;
    let taken = idle().pop();
    let mut producer = taken.unwrap_or_default();
    let got = producer.publish(&client, &prefix, queue, payload).await;
    idle().push(producer);
    got
}

impl Producer {
    /// `ensure(producer, _publish)` as kombu's Redis transport makes it.
    async fn publish(
        &mut self,
        client: &Client,
        prefix: &str,
        queue: &'static str,
        payload: &str,
    ) -> Result<(), Fault> {
        let first = match self.conn.take() {
            Some((conn, answered)) => match healthy(client, conn, answered).await {
                Ok(conn) => self.try_on(conn, prefix, queue, payload, false).await,
                Err(e) => Err(e),
            },
            None => {
                // `default_channel`: a connection not made yet is made first, its failure raised as it is
                let conn = connect_within(client).await?;
                self.forget();
                self.try_on(conn, prefix, queue, payload, false).await
            }
        };
        match first {
            Err(Fault::Kombu(e)) => {
                eprintln!("celery: the publish to {queue} failed ({e}) - connecting again")
            }
            done => return done,
        }
        // `collect()` (the connection that failed is closed: `try_on` dropped it), then a new one
        self.forget();
        let conn = reconnect(client).await?;
        self.try_on(conn, prefix, queue, payload, true).await
    }

    /// `_publish` on `conn`, kept as this producer's connection unless a first try failed with an error `ensure`
    /// recovers from (then it is dropped, which closes it: it is the producer's own). After the second try it is kept
    /// whatever the outcome: `ensure` raises without `collect()`.
    async fn try_on(
        &mut self,
        mut conn: Conn,
        prefix: &str,
        queue: &'static str,
        payload: &str,
        last: bool,
    ) -> Result<(), Fault> {
        let got = publish_on(
            &mut conn,
            &mut self.declared,
            &mut self.bound,
            prefix,
            queue,
            payload,
        )
        .await;
        if last || !matches!(got, Err(Fault::Kombu(_))) {
            self.conn = Some((conn, Instant::now()));
        }
        got
    }

    /// A new connection (`_connection_factory`; after `collect()`, on a new transport): nothing declared or bound.
    fn forget(&mut self) {
        self.declared.clear();
        self.bound.clear();
    }
}

/// redis-py's `health_check_interval` (celery_app's BROKER_HEALTH_CHECK_SECONDS).
const HEALTH: Duration = Duration::from_secs(25);

/// redis-py's `check_health` before a command on a connection that has not answered for `HEALTH`: a PING, and when it
/// fails the connection made again and pinged (the declarations stand: kombu does not see it).
async fn healthy(client: &Client, mut conn: Conn, answered: Instant) -> Result<Conn, Fault> {
    if answered.elapsed() <= HEALTH || health_ping(&mut conn).await.is_ok() {
        return Ok(conn);
    }
    let mut conn = client
        .get_unpooled_connection()
        .await
        .map_err(|e| fault(&e, Phase::Connect))?;
    health_ping(&mut conn).await?;
    Ok(conn)
}

/// `_send_ping`: anything but PONG is a `ConnectionError`.
async fn health_ping(conn: &mut Conn) -> Result<(), Fault> {
    match conn.req_packed_command(&redis::cmd("PING")).await {
        Ok(Reply::SimpleString(s)) if s == "PONG" => Ok(()),
        Ok(Reply::ServerError(e)) => Err(Fault::Kombu(reply_text(e.code(), e.details()))),
        Ok(_) => Err(Fault::Kombu("Bad response from PING health check".into())),
        Err(e) => Err(fault(&e, Phase::Command)),
    }
}

/// kombu's `_connection_factory`: a new connection and the channel's PING (`Channel.__init__`).
async fn connection(client: &Client) -> Result<Conn, Fault> {
    let mut conn = client
        .get_unpooled_connection()
        .await
        .map_err(|e| fault(&e, Phase::Connect))?;
    single(&mut conn, &redis::cmd("PING")).await?;
    Ok(conn)
}

/// `_ensure_connection(max_retries=3, ...)` inside `ensure`: up to four connections.
async fn reconnect(client: &Client) -> Result<Conn, Fault> {
    let mut waits = RECONNECT_WAITS_MS.iter();
    loop {
        match connection(client).await {
            Ok(conn) => return Ok(conn),
            Err(e) => match waits.next() {
                Some(&ms) => tokio::time::sleep(Duration::from_millis(ms)).await,
                None => return Err(e),
            },
        }
    }
}

/// `retry_over_time`'s wait before try `n + 2` of `default_channel`'s connection (`fxrange(2, 32, 2, repeatlast=True)`).
fn connect_wait(n: u64) -> Duration {
    Duration::from_secs((2 + 2 * n).min(32))
}

/// `default_channel`'s `_ensure_connection(timeout=connect_timeout)`: connections tried until `CONNECT_FOR` has passed
/// (judged after each failure).
async fn connect_within(client: &Client) -> Result<Conn, Fault> {
    let end = Instant::now() + CONNECT_FOR;
    for n in 0.. {
        match connection(client).await {
            Ok(conn) => return Ok(conn),
            Err(e) if Instant::now() > end => return Err(e),
            Err(_) => tokio::time::sleep(connect_wait(n)).await,
        }
    }
    unreachable!("the tries end at the deadline")
}

/// `Producer._publish`: the queue declared when this connection has not declared it (`maybe_declare`), then the
/// message pushed (`basic_publish`, priority 0: the queue's own key).
async fn publish_on(
    conn: &mut Conn,
    declared: &mut BTreeSet<&'static str>,
    bound: &mut BTreeSet<&'static str>,
    prefix: &str,
    queue: &'static str,
    payload: &str,
) -> Result<(), Fault> {
    if !declared.contains(queue) {
        declare(conn, bound, prefix, queue).await?;
        declared.insert(queue);
    }
    single(
        conn,
        redis::cmd("LPUSH")
            .arg(format!("{prefix}{queue}"))
            .arg(payload),
    )
    .await
}

/// `Queue.declare` on the Redis channel: `queue_declare` (its message count, `_size`: LLEN of each priority's key in
/// one transaction), then `queue_bind` unless the transport holds the binding (it is held from then on, and written
/// in `_kombu.binding.<queue>`).
async fn declare(
    conn: &mut Conn,
    bound: &mut BTreeSet<&'static str>,
    prefix: &str,
    queue: &'static str,
) -> Result<(), Fault> {
    let keys = priority_keys(prefix, queue);
    let mut pipe = redis::pipe();
    pipe.cmd("MULTI");
    for key in &keys {
        pipe.cmd("LLEN").arg(key);
    }
    pipe.cmd("EXEC");
    let replies = conn
        .req_packed_commands(&pipe, 0, keys.len() + 2)
        .await
        .map_err(|e| fault(&e, Phase::Command))?;
    transaction(&keys, &replies)?;
    if !bound.insert(queue) {
        return Ok(());
    }
    single(
        conn,
        redis::cmd("SADD")
            .arg(format!("{prefix}_kombu.binding.{queue}"))
            .arg(format!("{queue}\x06\x16\x06\x16{queue}")),
    )
    .await
}

/// `_q_for_pri` of each priority step, under the global key prefix.
fn priority_keys(prefix: &str, queue: &str) -> Vec<String> {
    PRIORITY_STEPS
        .iter()
        .map(|&p| match p {
            0 => format!("{prefix}{queue}"),
            p => format!("{prefix}{queue}\x06\x16{p}"),
        })
        .collect()
}

/// One command: its error reply raised as redis-py raises it.
async fn single(conn: &mut Conn, cmd: &redis::Cmd) -> Result<(), Fault> {
    match conn.req_packed_command(cmd).await {
        Ok(Reply::ServerError(e)) => Err(Fault::Kombu(reply_text(e.code(), e.details()))),
        Ok(_) => Ok(()),
        Err(e) => Err(fault(&e, Phase::Command)),
    }
}

// ------------------------------------------------------------------------------------------------------ redis-py's errors

/// redis-py's `BaseParser.EXCEPTION_CLASSES`: whether an error code is one of its keys (whose text is the reply past
/// the code), and whether the class it reads a reply as is a `ConnectionError` (raised at once by the RESP2 parser,
/// wherever it stands), not a `ResponseError`.
fn known_code(code: &str) -> bool {
    matches!(
        code,
        "ERR"
            | "OOM"
            | "WRONGPASS"
            | "EXECABORT"
            | "LOADING"
            | "NOSCRIPT"
            | "READONLY"
            | "NOAUTH"
            | "NOPERM"
    )
}

fn connection_class(code: &str, text: &str) -> bool {
    match code {
        "LOADING" | "WRONGPASS" | "NOAUTH" => true,
        "ERR" => matches!(
            text,
            "max number of clients reached"
                | "invalid password"
                | "AUTH <password> called without any password configured for the default user. Are you sure your \
                   configuration is correct?"
                | "Client sent AUTH, but no password is set"
        ),
        _ => false,
    }
}

/// `str(parse_error(line))` of an error reply read as `code` and `detail` (redis-rs splits the line at its first space,
/// as redis-py does): the reply past its code when redis-py knows the code, else the whole reply.
fn reply_text(code: &str, detail: Option<&str>) -> String {
    match (known_code(code), detail) {
        (true, detail) => detail.unwrap_or_default().to_owned(),
        (false, Some(detail)) => format!("{code} {detail}"),
        (false, None) => code.to_owned(),
    }
}

/// redis-py's `Pipeline._execute_transaction` (raise_on_error) over the replies to MULTI, the LLENs and EXEC: an error
/// reply to MULTI kept as it is and one to a queued command kept annotated, an EXECABORT raising the first kept one, the
/// kept ones put among EXEC's results, and the first error among those raised annotated (`raise_first_error`). A
/// `ConnectionError` reply is raised as it is the moment it is read.
fn transaction(keys: &[String], replies: &[Reply]) -> Result<(), Fault> {
    /// One reply as redis-py's RESP2 parser reads it: Some(text) for a `ResponseError` it returns, None for a value; a
    /// `ConnectionError` it raises.
    fn parse(r: &Reply) -> Result<Option<String>, Fault> {
        match r {
            Reply::ServerError(e) => {
                let text = reply_text(e.code(), e.details());
                if connection_class(e.code(), &text) {
                    return Err(Fault::Kombu(text));
                }
                Ok(Some(text))
            }
            _ => Ok(None),
        }
    }
    let annotate = |n: usize, text: &str| {
        let key = keys.get(n - 1).map(String::as_str).unwrap_or_default();
        format!("Command # {n} (LLEN {key}) of pipeline caused error: {text}")
    };
    let wrong = || Fault::Kombu("Wrong number of response items from pipeline execution".into());
    let mut kept: Vec<(usize, String)> = Vec::new();
    let mut replies = replies.iter();
    if let Some(text) = parse(replies.next().ok_or_else(wrong)?)? {
        kept.push((0, text));
    }
    for i in 0..keys.len() {
        if let Some(text) = parse(replies.next().ok_or_else(wrong)?)? {
            kept.push((i, annotate(i + 1, &text)));
        }
    }
    let exec = replies.next().ok_or_else(wrong)?;
    let items = match exec {
        Reply::ServerError(e) if e.code() == "EXECABORT" => {
            let text = reply_text(e.code(), e.details());
            return Err(Fault::Kombu(
                kept.into_iter().next().map_or(text, |(_, t)| t),
            ));
        }
        Reply::ServerError(e) => return Err(Fault::Kombu(reply_text(e.code(), e.details()))),
        Reply::Nil => return Err(Fault::Other("WatchError: Watched variable changed.".into())),
        Reply::Array(items) => items,
        _ => return Err(wrong()),
    };
    let mut results: Vec<Option<String>> = Vec::with_capacity(items.len() + kept.len());
    for item in items {
        results.push(parse(item)?);
    }
    for (i, text) in kept {
        if i > results.len() {
            results.push(Some(text));
        } else {
            results.insert(i, Some(text));
        }
    }
    if results.len() != keys.len() {
        return Err(wrong());
    }
    match results.iter().position(Option::is_some) {
        Some(i) => Err(Fault::Kombu(annotate(
            i + 1,
            results[i].as_deref().unwrap_or_default(),
        ))),
        None => Ok(()),
    }
}

/// Where a transport error happened: making a connection, or on one made.
#[derive(Clone, Copy)]
enum Phase {
    Connect,
    Command,
}

/// redis-py's `str(exc)` of an error redis_client returned.
fn fault(e: &RedisError, phase: Phase) -> Fault {
    let io = std::error::Error::source(e).and_then(|s| s.downcast_ref::<io::Error>());
    if let Some(io) = io {
        return Fault::Kombu(transport_text(io, phase, &host_error()));
    }
    // an error reply met while connecting (AUTH, SELECT) or in redis_client's PING
    let from_server = e.kind() == redis::ErrorKind::ExtensionError
        || e.to_string()
            .starts_with("An error was signalled by the server");
    match e.code() {
        Some(code) if from_server => Fault::Kombu(reply_text(code, e.detail())),
        _ => Fault::Kombu(e.to_string()),
    }
}

/// redis-py's text of a socket error: `Connection.connect`'s (`Timeout connecting to server`, `format_error_message`),
/// `read_response`'s (`Timeout reading from ...`, `Error while reading from ...`), `send_packed_command`'s (`Error N
/// while writing to socket. ...`) and the parser's `Connection closed by server.`.
fn transport_text(e: &io::Error, phase: Phase, host: &str) -> String {
    let strerror = |n: i32| {
        let text = io::Error::from_raw_os_error(n).to_string();
        let tail = format!(" (os error {n})");
        text.strip_suffix(&tail).map(str::to_owned).unwrap_or(text)
    };
    let timed_out = matches!(
        e.kind(),
        io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock
    );
    let closed = matches!(
        e.kind(),
        io::ErrorKind::BrokenPipe
            | io::ErrorKind::UnexpectedEof
            | io::ErrorKind::ConnectionReset
            | io::ErrorKind::ConnectionAborted
    );
    // (a connect's own errnos, and a command's that timed out: it is sent again on a new connection, which may fail to
    // connect; past the connect, a connection's setup reads and writes as a command does)
    let connecting =
        |n: i32| CONNECT_ERRNOS.contains(&n) || (n == 110 && matches!(phase, Phase::Connect));
    match (phase, e.raw_os_error()) {
        (_, Some(n @ 32)) => format!("Error {n} while writing to socket. {}.", strerror(n)),
        (_, Some(n)) if connecting(n) => {
            format!("Error {n} connecting to {host}. {}.", strerror(n))
        }
        (_, Some(n)) => format!("Error while reading from {host} : ({n}, '{}')", strerror(n)),
        // (redis_client's own bounds and redis-rs's own errors: no errno)
        (Phase::Connect, None) if timed_out => "Timeout connecting to server".into(),
        (Phase::Command, None) if timed_out => format!("Timeout reading from {host}"),
        (_, None) if closed => "Connection closed by server.".into(),
        (Phase::Connect, None) => match lookup_failure(&e.to_string()) {
            Some((n, text)) => format!("Error {n} connecting to {host}. {text}."),
            None => e.to_string(),
        },
        (Phase::Command, None) => "Connection closed by server.".into(),
    }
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

/// redis-py's `_host_error()` of the broker's connection: `host:port` as kombu hands them to redis-py (the URL read as
/// redis_client reads it for the broker).
fn host_error() -> String {
    let flag = |name: &str| bool_env(name, "false").unwrap_or(false);
    let target = crate::redis_client::compose(
        &optional_env("REDIS_URL", "redis://localhost:6379/0"),
        py_compat::strip(&optional_env("REDIS_PASSWORD", "")),
        flag("REDIS_TLS"),
        &optional_env("REDIS_TLS_CA_CERT_FILE", ""),
        flag("REDIS_TLS_CHECK_HOSTNAME"),
    )
    .and_then(|s| crate::redis_client::parse_kombu(&s.url, s.ssl.as_ref()));
    match target.map(|t| t.addr) {
        Ok(Addr::Tcp { host, port }) => format!("{host}:{port}"),
        Ok(Addr::Unix(path)) => path,
        Err(_) => String::new(),
    }
}

#[cfg(test)]
mod tests;
