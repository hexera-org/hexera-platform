//! Celery 5.4's Redis result backend as `send_task` meets it around every publish from the API (celery/app/base.py
//! 797-801: `backend.on_task_call(P, task_id)` before `send_task_message`; no task here ignores its result, and the API
//! never blocks on a join): its `ResultConsumer` (celery/backends/redis.py 80-205) with redis-py 5.2.1's `PubSub` and
//! the backend client's pool, on `redis_client::BACKEND` connections (`RedisBackend.connparams`).
//!
//! Before the publish, `consume_from(task_id)`: the first task makes the `PubSub` (`start`); the task's key
//! (`{REDIS_KEY_PREFIX}_celery-task-meta-{id}`, `celery-task-meta-{id}` without a prefix) is added to `subscribed_to`
//! and SUBSCRIBEd on the PubSub's connection (taken from the pool and set up the first time, then kept for good; the
//! replies are never read, as the API never waits on a result). A connection error there (the connect refused, a
//! write to a socket the server closed) runs `ensure(_reconnect_pubsub)`: `retry_over_time` with the backend's
//! `retry_policy` (`max_retries` 20, waits 0 s then 1 s: 21 tries over about 19 s), each try dropping the PubSub,
//! resetting the pool, reading every key of `subscribed_to` back (MGET on a new connection; a READY result's key
//! dropped) and SUBSCRIBEing them all on that same connection (popped back from the pool). The last error is raised
//! (as kombu's `OperationalError`, through `_reraise_as_library_errors`) and the broker is never tried. Any other
//! error (an error reply such as a refused SELECT, `RecursionError`) is raised at once.
//!
//! After a publish that succeeded, the `AsyncResult` the caller drops (`__del__` -> `remove_pending_result` ->
//! `cancel_for`): the key leaves `subscribed_to` and is UNSUBSCRIBEd (a connection error there runs the same `ensure`;
//! Python's `__del__` swallows what it raises, but the time is spent). A publish that failed leaves its key in
//! `subscribed_to`, so it is read back and subscribed again at the next reconnect, as Python does.
//!
//! Left different: Python's backend is per thread (`result_backend_thread_safe` False: `app.backend` lives on
//! `app._local`), so each thread that publishes (the event loop, each `asyncio.to_thread` worker) has its own
//! ResultConsumer, `subscribed_to`, PubSub connection and pool, and stalls on its own; here there is one for the
//! process, each step (a SUBSCRIBE, one `_reconnect_pubsub` try, an UNSUBSCRIBE) holding it alone, the waits between
//! tries not (so after a restart only the first publish overall, not each thread's first, writes to the stale socket;
//! a read-back covers every key; publishes in flight during a stall wait for one another). A Python set's order (its
//! hashes') orders the keys of an MGET or a SUBSCRIBE of several; here the order they were added. A stored result that
//! does not decode (kombu's `DecodeError`, raised) or an exception result Celery cannot rebuild is read here as not
//! ready. The sends run on a task of their own (queue.rs), as Python's thread finishes them whatever its caller does.

use std::time::Duration;

use serde_json::Value;

use crate::python_api::optional_env;
use crate::redis_client::{self, Client, PyClass, PyError, py_conn::PyConn, py_conn::Reply};

/// The backend's `retry_policy`: `max_retries` 20, `interval_start` 0, `interval_step` 1, `interval_max` 1.
const MAX_RETRIES: u32 = 20;

/// The ResultConsumer and the backend client's pool.
#[derive(Default)]
struct Consumer {
    /// `_pubsub`: None before the first task and once `_reconnect_pubsub` began.
    pubsub: Option<PubSub>,
    /// `subscribed_to`, in the order the keys were added.
    subscribed_to: Vec<String>,
    /// The pool's available connection objects (`_available_connections`, the last released taken first).
    available: Vec<PyConn>,
}

/// One redis-py `PubSub`: its connection (taken from the pool at its first command, never given back), the channels
/// it sent SUBSCRIBE for (never forgotten: the UNSUBSCRIBE replies are never read), and `subscribed`.
#[derive(Default)]
struct PubSub {
    conn: Option<PyConn>,
    channels: Vec<String>,
    subscribed: bool,
}

static CONSUMER: tokio::sync::Mutex<Option<Consumer>> = tokio::sync::Mutex::const_new(None);

/// `get_key_for_task(task_id)` under `result_backend_transport_options`' `global_keyprefix`.
fn task_key(task_id: &str) -> String {
    match optional_env("REDIS_KEY_PREFIX", "") {
        prefix if prefix.is_empty() => format!("celery-task-meta-{task_id}"),
        prefix => format!("{prefix}_celery-task-meta-{task_id}"),
    }
}

/// Whether the result consumer's `reconnect_on_error` (and `ensure`) catch it: the backend's `connection_errors`.
fn connection_error(e: &PyError) -> bool {
    matches!(e.class, PyClass::Connection | PyClass::Timeout)
}

/// `ConnectionPool.get_connection`: the last connection released (else a new one), connected, and connected again
/// when it can be read (`Connection has data`, or the server closed it); a failure gives it back and is raised.
async fn get_connection(available: &mut Vec<PyConn>, client: &Client) -> Result<PyConn, PyError> {
    let mut conn = available.pop().unwrap_or_else(|| client.py_conn());
    if let Err(e) = conn.connect().await {
        available.push(conn);
        return Err(e);
    }
    // (`Connection has data`, or `can_read` raising: connected again, then checked once more)
    if !matches!(conn.can_read(), Ok(false)) {
        conn.disconnect();
        if let Err(e) = conn.connect().await {
            available.push(conn);
            return Err(e);
        }
        let again = match conn.can_read() {
            Ok(false) => Ok(()),
            Ok(true) => Err(PyError::new(PyClass::Connection, "Connection not ready")),
            Err(e) => Err(e),
        };
        if let Err(e) = again {
            available.push(conn);
            return Err(e);
        }
    }
    Ok(conn)
}

impl PubSub {
    /// `PubSub.execute_command(*args)`: the connection taken when there is none, then `_execute(conn,
    /// conn.send_command, *args, check_health=not self.subscribed)` under the connection's `Retry(NoBackoff(), 1)`:
    /// a failure drops the socket and is raised (`_disconnect_raise_connect`), unless a timeout, after which the
    /// connection connects again (its `on_connect` callback SUBSCRIBEing every channel again) and the command is sent
    /// once more.
    async fn execute(
        &mut self,
        args: &[&[u8]],
        available: &mut Vec<PyConn>,
        client: &Client,
    ) -> Result<(), PyError> {
        if self.conn.is_none() {
            self.conn = Some(get_connection(available, client).await?);
        }
        let check_health = !self.subscribed;
        let packed = redis_client::py_conn::pack(args);
        let channels: Vec<Vec<u8>> = self
            .channels
            .iter()
            .map(|c| c.clone().into_bytes())
            .collect();
        let Some(conn) = self.conn.as_mut() else {
            return Ok(());
        };
        let mut failures = 0;
        loop {
            let e = match conn.send_packed_checked(&packed, check_health).await {
                Ok(()) => return Ok(()),
                Err(e) if e.retried() => e,
                Err(e) => return Err(e),
            };
            failures += 1;
            conn.disconnect();
            if e.class != PyClass::Timeout {
                return Err(e);
            }
            conn.connect().await?;
            if !channels.is_empty() {
                let mut again: Vec<&[u8]> = vec![b"SUBSCRIBE"];
                again.extend(channels.iter().map(Vec::as_slice));
                conn.send_command(&again, false).await?;
            }
            if failures > 1 {
                return Err(e);
            }
        }
    }

    /// `PubSub.subscribe(*keys)`: SUBSCRIBE, then the channels kept and `subscribed` set.
    async fn subscribe(
        &mut self,
        keys: &[String],
        available: &mut Vec<PyConn>,
        client: &Client,
    ) -> Result<(), PyError> {
        let mut args: Vec<&[u8]> = vec![b"SUBSCRIBE"];
        args.extend(keys.iter().map(String::as_bytes));
        self.execute(&args, available, client).await?;
        for key in keys {
            if !self.channels.contains(key) {
                self.channels.push(key.clone());
            }
        }
        self.subscribed = true;
        Ok(())
    }
}

/// Whether a stored result is in a READY state (`SUCCESS`, `FAILURE`, `REVOKED`), and its task id.
fn ready_task(meta: &[u8]) -> Option<String> {
    let meta: Value = serde_json::from_slice(meta).ok()?;
    let status = meta.get("status")?.as_str()?;
    if !matches!(status, "SUCCESS" | "FAILURE" | "REVOKED") {
        return None;
    }
    meta.get("task_id")?.as_str().map(str::to_owned)
}

impl Consumer {
    /// `client.mget(subscribed_to)` on a connection of the pool (`Redis.execute_command`: a timeout sends it once more
    /// on a new socket), the connection given back after; each READY result's key dropped (`cancel_for` while
    /// `_pubsub` is None: no UNSUBSCRIBE).
    async fn read_back(&mut self, client: &Client) -> Result<(), PyError> {
        let mut conn = get_connection(&mut self.available, client).await?;
        let mut args: Vec<&[u8]> = vec![b"MGET"];
        args.extend(self.subscribed_to.iter().map(String::as_bytes));
        let packed = redis_client::py_conn::pack(&args);
        let mut failures = 0;
        let got = loop {
            let sent = match conn.send_packed_checked(&packed, true).await {
                Ok(()) => conn.read_response().await,
                Err(e) => Err(e),
            };
            match sent {
                Err(e) if e.retried() => {
                    failures += 1;
                    conn.disconnect();
                    if e.class != PyClass::Timeout || failures > 1 {
                        break Err(e);
                    }
                }
                got => break got,
            }
        };
        self.available.push(conn);
        if let Reply::Array(Some(metas)) = got? {
            for meta in metas {
                if let Reply::Bulk(Some(meta)) = meta
                    && let Some(task_id) = ready_task(&meta)
                {
                    let key = task_key(&task_id);
                    self.subscribed_to.retain(|k| *k != key);
                }
            }
        }
        Ok(())
    }

    /// `_reconnect_pubsub`: the PubSub dropped (its socket closed), the pool reset, the keys read back, a new PubSub
    /// subscribing them all (or, with none, holding a connection).
    async fn reconnect_pubsub(&mut self, client: &Client) -> Result<(), PyError> {
        self.pubsub = None;
        self.available.clear();
        if !self.subscribed_to.is_empty() {
            self.read_back(client).await?;
        }
        let pubsub = self.pubsub.insert(PubSub::default());
        if self.subscribed_to.is_empty() {
            pubsub.conn = Some(get_connection(&mut self.available, client).await?);
            return Ok(());
        }
        let keys = self.subscribed_to.clone();
        pubsub.subscribe(&keys, &mut self.available, client).await
    }
}

/// `ensure(_reconnect_pubsub, ())`: `retry_over_time` catching the backend's connection errors, up to 20 retries,
/// waiting 0 s after the first failure and 1 s after each other; the last error raised.
async fn ensure_reconnect(client: &Client) -> Result<(), PyError> {
    for retries in 0.. {
        let got = {
            let mut state = CONSUMER.lock().await;
            state
                .get_or_insert_with(Consumer::default)
                .reconnect_pubsub(client)
                .await
        };
        match got {
            Ok(()) => return Ok(()),
            Err(e) if connection_error(&e) && retries < MAX_RETRIES => {
                eprintln!(
                    "celery: the result backend's connection failed ({}) - trying again",
                    e.text
                );
                if retries > 0 {
                    tokio::time::sleep(Duration::from_secs(1)).await;
                }
            }
            Err(e) => {
                if connection_error(&e) {
                    eprintln!(
                        "celery: the result backend's connection failed for good ({})",
                        e.text
                    );
                }
                return Err(e);
            }
        }
    }
    unreachable!("the tries end at MAX_RETRIES")
}

/// `backend.on_task_call(producer, task_id)` before a publish: `consume_from(task_id)`.
pub(super) async fn on_task_call(task_id: &str) -> Result<(), PyError> {
    let client = backend_client()?;
    let key = task_key(task_id);
    let got = {
        let mut state = CONSUMER.lock().await;
        let Consumer {
            pubsub,
            subscribed_to,
            available,
        } = state.get_or_insert_with(Consumer::default);
        // (`start`: the first task, or the next one after a reconnect failed, makes the PubSub, even for a key
        // already in `subscribed_to`: its `cancel_for` then UNSUBSCRIBEs on a new connection)
        let pubsub = pubsub.get_or_insert_with(PubSub::default);
        if subscribed_to.contains(&key) {
            return Ok(());
        }
        subscribed_to.push(key.clone());
        pubsub.subscribe(&[key], available, &client).await
    };
    match got {
        Err(e) if connection_error(&e) => ensure_reconnect(&client).await,
        got => got,
    }
}

/// The `AsyncResult` of a task sent, dropped by its caller: `cancel_for(task_id)` (what it raises Python's `__del__`
/// swallows).
pub(super) async fn cancel_for(task_id: &str) {
    let Ok(client) = backend_client() else {
        return;
    };
    let key = task_key(task_id);
    let got = {
        let mut state = CONSUMER.lock().await;
        let consumer = state.get_or_insert_with(Consumer::default);
        consumer.subscribed_to.retain(|k| *k != key);
        let Consumer {
            pubsub, available, ..
        } = consumer;
        match pubsub {
            Some(pubsub) => {
                pubsub
                    .execute(&[b"UNSUBSCRIBE", key.as_bytes()], available, &client)
                    .await
            }
            None => Ok(()),
        }
    };
    if let Err(e) = got
        && connection_error(&e)
    {
        let _ = ensure_reconnect(&client).await;
    }
}

fn backend_client() -> Result<Client, PyError> {
    redis_client::open_profile(redis_client::BACKEND)
        .map_err(|e| PyError::new(PyClass::Connection, e.to_string()))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_ready_result_is_read_as_celery_reads_it() {
        assert_eq!(
            ready_task(br#"{"status": "SUCCESS", "result": 1, "task_id": "t-1"}"#),
            Some("t-1".to_owned())
        );
        assert_eq!(
            ready_task(br#"{"status": "PENDING", "task_id": "t-1"}"#),
            None
        );
        assert_eq!(
            ready_task(br#"{"status": "REVOKED", "task_id": "t-2"}"#),
            Some("t-2".to_owned())
        );
        assert_eq!(ready_task(b"not json"), None);
    }
}
