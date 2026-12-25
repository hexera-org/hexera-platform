//! The publish of one message as Celery 5.4's `apply_async` publishes it on kombu 5.4.2's Redis transport with redis-py
//! 5.2.1: `Producer.publish(retry=True, retry_policy=task_publish_retry_policy)`, that is kombu's `Connection.ensure`
//! around `_publish` (the queue declared once per connection, then LPUSH). celery_app sets no policy, so Celery's
//! default stands (`max_retries` 3, `interval_start` 0, `interval_step` 0.2, `interval_max` 1). Before it, inside the
//! same acquired producer, Celery's result backend subscribes to the task's result (`backend.rs`), which can fail the
//! send before the broker is touched.
//!
//! What `ensure` retries is the transport's `recoverable_connection_errors`, which kombu's Redis transport does not
//! define: it falls back to `connection_errors + channel_errors`, which hold every redis-py error a publish meets (error
//! replies such as READONLY, WRONGTYPE, OOM or LOADING included, timeouts, a closed or refused connection). The rule:
//! - a try that fails drops the connection (`collect()`, its declarations forgotten) and makes a new one
//!   (`_ensure_connection(max_retries=3)`: `_connection_factory`, a new transport whose first channel PINGs on a
//!   connection of its own, up to four times, waiting 0 s, 0.2 s and 0.4 s between them); when all four fail, the last
//!   connection error is raised;
//! - the publish is then tried once more on the new connection, the queue declared again; when that try fails too it
//!   is raised (the transport cannot tell a recoverable error from another, so `ensure` gives up after one new
//!   connection, `max_retries` notwithstanding);
//! - a connection not made yet (the first publish of the process, or the next one after a new connection failed) is
//!   made first as `default_channel` makes it (`_ensure_connection(timeout=broker_connection_timeout)`: tried until
//!   10 s have passed, waiting 2 s, 4 s, 6 s, ... between tries), its failure raised at once.
//!
//! The channel keeps two connections, as kombu's does: the one its `__init__` PINGs (its asynchronous pool's, never
//! used again) and the one its commands go out on (its pool's), made at the first command. Before each command that
//! one is taken as `ConnectionPool.get_connection` takes it (connected again inside the try when the server closed it
//! while idle) and its health checked (a PING when it has not answered for 25 s, `redis_client::Conn::check_health`).
//! Connections are set up as redis-py sets them up (`redis_client::py_conn`: AUTH, the health PING when due, CLIENT
//! SETINFO, SELECT), so a refused AUTH or SELECT, a TLS failure, or a server that closes the socket at every set-up
//! PING (`RecursionError: maximum recursion depth exceeded`, raised at once) read as Python raises them.
//!
//! What is raised is kombu's `OperationalError(str(exc))`, which the callers write as Python's
//! `f"{type(exc).__name__}: {exc}"`: `OperationalError: ` and redis-py's text of the error (`str(exc)`).
//! rust/tools/check_queue.sh compares the outcome, the commands and the waits with Celery's own `apply_async` against a
//! scripted Redis.
//!
//! The producers are pooled as Celery pools them (up to `broker_pool_limit`, the last given back taken first), each with
//! its own connections, made, kept and closed as kombu's channel keeps its sockets, and its own declarations.

use std::collections::BTreeSet;
use std::io;
use std::sync::{Mutex, MutexGuard, PoisonError};
use std::time::Duration;

use redis::aio::ConnectionLike as _;
use redis::{RedisError, Value as Reply};

use crate::python_api::optional_env;
use crate::redis_client::py_conn::{parse_error, strerror};
use crate::redis_client::{BROKER, Client, Conn, PyClass, PyError};

/// `_ensure_connection(max_retries=3, interval_start=0, interval_step=0.2, interval_max=1)` after a failed try: the
/// waits between its four connections (`fxrange(0, 1, 0.2)`; the fourth failure is raised).
const RECONNECT_WAITS_MS: [u64; 3] = [0, 200, 400];
/// celery_app's `broker_connection_timeout` (BROKER_CONNECT_TIMEOUT_SECONDS), kombu's `connect_timeout`: how long a
/// connection not made yet is tried for.
const CONNECT_FOR: Duration = Duration::from_secs(10);
/// kombu's Redis `priority_steps` (a priority's own key is `queue + "\x06\x16" + priority`, 0 the queue's own).
const PRIORITY_STEPS: [u8; 4] = [0, 3, 6, 9];

/// One of Celery's pooled producers (`amqp.producer_pool`), that is one kombu `Connection` with its state: whether its
/// transport and default channel stand (not until made, and not again after a new connection failed), the channel's
/// two connections (the one its `__init__` PINGed, and the one its commands use, made at the first), the queues
/// declared on it (`declared_entities`, kept once a declare succeeded) and the queues its transport holds a binding of
/// (the virtual channel's `BrokerState`, kept before the binding is written, so a binding that failed to be written is
/// not written again on that transport).
#[derive(Default)]
struct Producer {
    channel: bool,
    pinged: Option<Conn>,
    conn: Option<Conn>,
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
/// (redis-py's `WatchError`, Python's `RecursionError`), raised as it is (`Class: text`).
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

impl From<PyError> for Fault {
    /// A redis-py exception as `_reraise_as_library_errors` / `ensure` meet it.
    fn from(e: PyError) -> Self {
        match e.class {
            PyClass::Recursion | PyClass::Value => Fault::Other(format!("{}: {}", e.name, e.text)),
            _ => Fault::Kombu(e.text),
        }
    }
}

/// `send_task`'s `with producer_or_acquire() as P`: the result backend's `on_task_call` (`backend.rs`), then
/// `producer.publish(..., retry=True, retry_policy=...)` of `payload` onto `queue`, on a producer of the pool (given
/// back whatever the outcome, as the `with` gives it back).
pub(super) async fn publish(
    queue: &'static str,
    payload: &str,
    task_id: &str,
) -> Result<(), Fault> {
    // (a URL Rust does not read as Python does never reaches here: `python_when_unsupported` hands the request over)
    let client =
        crate::redis_client::open_profile(BROKER).map_err(|e| Fault::Other(e.to_string()))?;
    let prefix = optional_env("REDIS_KEY_PREFIX", "");
    let _turn = LIMIT
        .acquire()
        .await
        .map_err(|e| Fault::Other(e.to_string()))?;
    super::backend::on_task_call(task_id).await?;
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
        if !self.channel {
            // `default_channel`: a connection not made yet is made first, its failure raised as it is
            let pinged = connect_within(client).await?;
            self.made(pinged);
        }
        match self.try_publish(client, prefix, queue, payload).await {
            Err(Fault::Kombu(e)) => {
                eprintln!("celery: the publish to {queue} failed ({e}) - connecting again")
            }
            done => return done,
        }
        // `collect()` (the channel's connections closed), then a new connection
        self.collect();
        let pinged = reconnect(client).await?;
        self.made(pinged);
        self.try_publish(client, prefix, queue, payload).await
    }

    /// `_connection_factory` succeeded: a new transport, its channel's PINGed connection kept, nothing declared or
    /// bound.
    fn made(&mut self, pinged: Conn) {
        self.collect();
        self.channel = true;
        self.pinged = Some(pinged);
    }

    /// `collect()`: the transport and its connections dropped (closed), its declarations forgotten.
    fn collect(&mut self) {
        self.channel = false;
        self.pinged = None;
        self.conn = None;
        self.declared.clear();
        self.bound.clear();
    }

    /// `Producer._publish`: the queue declared when this connection has not declared it (`maybe_declare`), then the
    /// message pushed (`basic_publish`, priority 0: the queue's own key).
    async fn try_publish(
        &mut self,
        client: &Client,
        prefix: &str,
        queue: &'static str,
        payload: &str,
    ) -> Result<(), Fault> {
        if !self.declared.contains(queue) {
            self.declare(client, prefix, queue).await?;
            self.declared.insert(queue);
        }
        self.single(
            client,
            redis::cmd("LPUSH")
                .arg(format!("{prefix}{queue}"))
                .arg(payload),
        )
        .await
    }

    /// The channel pool's connection for the next command (`ConnectionPool.get_connection`: made at the first, connected
    /// again when its server closed it), its health checked as `send_packed_command` checks it.
    async fn ready(&mut self, client: &Client) -> Result<&mut Conn, Fault> {
        let host = client.host_error();
        let conn = match self.conn.take() {
            Some(mut conn) => match conn.prepare().await {
                Ok(()) => conn,
                Err(e) => {
                    let f = fault(&e, conn.write_errno(), &host);
                    self.conn = Some(conn);
                    return Err(f);
                }
            },
            None => client
                .get_unpooled_connection()
                .await
                .map_err(|e| fault(&e, None, &host))?,
        };
        let conn = self.conn.insert(conn);
        conn.check_health()
            .await
            .map_err(|e| fault(&e, conn.write_errno(), &host))?;
        Ok(conn)
    }

    /// One command: its error reply raised as redis-py raises it.
    async fn single(&mut self, client: &Client, cmd: &redis::Cmd) -> Result<(), Fault> {
        let host = client.host_error();
        let conn = self.ready(client).await?;
        match conn.req_packed_command(cmd).await {
            Ok(Reply::ServerError(e)) => Err(Fault::Kombu(reply_text(e.code(), e.details()))),
            Ok(_) => Ok(()),
            Err(e) => Err(fault(&e, conn.write_errno(), &host)),
        }
    }

    /// `Queue.declare` on the Redis channel: `queue_declare` (its message count, `_size`: LLEN of each priority's key in
    /// one transaction), then `queue_bind` unless the transport holds the binding (it is held from then on, and written
    /// in `_kombu.binding.<queue>`).
    async fn declare(
        &mut self,
        client: &Client,
        prefix: &str,
        queue: &'static str,
    ) -> Result<(), Fault> {
        let host = client.host_error();
        let keys = priority_keys(prefix, queue);
        let mut pipe = redis::pipe();
        pipe.cmd("MULTI");
        for key in &keys {
            pipe.cmd("LLEN").arg(key);
        }
        pipe.cmd("EXEC");
        let conn = self.ready(client).await?;
        let replies = conn
            .req_packed_commands(&pipe, 0, keys.len() + 2)
            .await
            .map_err(|e| fault(&e, conn.write_errno(), &host))?;
        transaction(&keys, &replies)?;
        if !self.bound.insert(queue) {
            return Ok(());
        }
        self.single(
            client,
            redis::cmd("SADD")
                .arg(format!("{prefix}_kombu.binding.{queue}"))
                .arg(format!("{queue}\x06\x16\x06\x16{queue}")),
        )
        .await
    }
}

/// kombu's `_connection_factory`: a new transport whose first channel PINGs (`Channel.__init__`: `client.ping()` on a
/// connection of its asynchronous pool, set up first).
async fn connection(client: &Client) -> Result<Conn, Fault> {
    let host = client.host_error();
    let mut conn = client
        .get_unpooled_connection()
        .await
        .map_err(|e| fault(&e, None, &host))?;
    conn.check_health()
        .await
        .map_err(|e| fault(&e, conn.write_errno(), &host))?;
    match conn.req_packed_command(&redis::cmd("PING")).await {
        Ok(Reply::ServerError(e)) => Err(Fault::Kombu(reply_text(e.code(), e.details()))),
        Ok(_) => Ok(conn),
        Err(e) => Err(fault(&e, conn.write_errno(), &host)),
    }
}

/// `_ensure_connection(max_retries=3, ...)` inside `ensure`: up to four connections (an error it does not catch, such
/// as `RecursionError`, raised at once).
async fn reconnect(client: &Client) -> Result<Conn, Fault> {
    let mut waits = RECONNECT_WAITS_MS.iter();
    loop {
        match connection(client).await {
            Ok(conn) => return Ok(conn),
            Err(e @ Fault::Other(_)) => return Err(e),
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
    let end = std::time::Instant::now() + CONNECT_FOR;
    for n in 0.. {
        match connection(client).await {
            Ok(conn) => return Ok(conn),
            Err(e @ Fault::Other(_)) => return Err(e),
            Err(e) if std::time::Instant::now() > end => return Err(e),
            Err(_) => tokio::time::sleep(connect_wait(n)).await,
        }
    }
    unreachable!("the tries end at the deadline")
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

// ------------------------------------------------------------------------------------------------------ redis-py's errors

/// The error line redis-rs split into `code` and `detail` (at its first space, as redis-py splits it).
fn error_line(code: &str, detail: Option<&str>) -> String {
    match detail {
        Some(detail) => format!("{code} {detail}"),
        None => code.to_owned(),
    }
}

/// `str(parse_error(line))` of an error reply read as `code` and `detail`: the reply past its code when redis-py knows
/// the code, else the whole reply.
fn reply_text(code: &str, detail: Option<&str>) -> String {
    parse_error(&error_line(code, detail)).0.text
}

/// Whether redis-py reads the reply as a `ConnectionError` (raised by its RESP2 parser the moment it is read).
fn connection_class(code: &str, detail: Option<&str>) -> bool {
    parse_error(&error_line(code, detail)).0.class == PyClass::Connection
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
                if connection_class(e.code(), e.details()) {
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

/// redis-py's `str(exc)` of an error a command on a set-up connection met (a set-up's own errors, and a health check's,
/// are redis-py's already: `redis_client::py_error`).
fn fault(e: &RedisError, write_errno: Option<i32>, host: &str) -> Fault {
    if let Some(py) = crate::redis_client::py_error(e) {
        return Fault::from(py.clone());
    }
    let io = std::error::Error::source(e).and_then(|s| s.downcast_ref::<io::Error>());
    if write_errno.is_some() || io.is_some() {
        return Fault::Kombu(transport_text(io, write_errno, host));
    }
    match e.code() {
        Some(code) => Fault::Kombu(reply_text(code, e.detail())),
        None => Fault::Kombu("Connection closed by server.".into()),
    }
}

/// redis-py's text of a socket error on a command: `send_packed_command`'s (`Error N while writing to socket. ...`),
/// `read_response`'s (`Error while reading from ...`; the blocking `SocketBuffer`'s `Timeout reading from socket`) and
/// the parser's `Connection closed by server.`.
fn transport_text(e: Option<&io::Error>, write_errno: Option<i32>, host: &str) -> String {
    // (ETIMEDOUT is Python's `TimeoutError`, which is `socket.timeout`)
    match (write_errno, e.and_then(io::Error::raw_os_error)) {
        (Some(110), _) => return "Timeout writing to socket".into(),
        (_, Some(110)) => return "Timeout reading from socket".into(),
        (Some(n), _) if n > 0 => {
            return format!("Error {n} while writing to socket. {}.", strerror(n));
        }
        (_, Some(n @ 32)) => return format!("Error {n} while writing to socket. {}.", strerror(n)),
        (_, Some(n)) => {
            return format!("Error while reading from {host} : ({n}, '{}')", strerror(n));
        }
        _ => {}
    }
    match e.map(io::Error::kind) {
        Some(io::ErrorKind::TimedOut | io::ErrorKind::WouldBlock) => {
            "Timeout reading from socket".into()
        }
        _ => "Connection closed by server.".into(),
    }
}

#[cfg(test)]
mod tests;
