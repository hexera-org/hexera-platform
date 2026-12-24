//! `WS /api/v1/ws/chat/{session_id}/stream` (api/v1/ws.chat_stream): one conversation's chat pushes, live, for a ticket
//! scoped `chat:<session>`; nothing is replayed (the page's poll catches up). Each message read off `chat:<sid>:live`
//! is sent as chat-push-frame-rs's `frame_of` makes it (contracts/chat_push_frame, the page's fields only), the session
//! cap closes with 1012 `resume`, and what raises in Python (a message that is no UTF-8, `json.loads` past the digit
//! or recursion limit, the push channel lost) ends the socket with Python's `websocket.close()`: 1000.
//!
//! Before the socket is accepted a refusal is Starlette's, as websockets writes it (HTTP 403, no body, `text/plain`,
//! `Connection: close`, no CORS header): a malformed session id, no ticket, an unknown or used one, one scoped to
//! anything else (a job, another conversation), or the ticket store down. `chat_push.listener` is always bound in the
//! API (runtime/composition), so Python's "not available" refusal does not arise.
//!
//! Left to Python, decided before anything is read or consumed: raw non-ASCII bytes in the query, a session id with a
//! newline (its regex `$` reads one), and every handshake uvicorn or websockets would answer otherwise than a plain
//! accept (uvicorn hands the request to websockets, which checks it after the app has answered): an absolute-form
//! target, not HTTP/1.1, the Connection, Upgrade, Sec-WebSocket-Key or Sec-WebSocket-Version headers other than one
//! plain value each, an extension offer `parse_extension` refuses (or one with a quoted value), many or long header
//! lines.
//!
//! After accepting, the socket behaves as uvicorn's websockets (legacy) protocol with its defaults: a ping of four
//! random bytes 20 s after the open and 20 s after each pong, the connection failed with 1011 `keepalive ping timeout`
//! when its pong is 20 s late; client messages never read by the app (at most 32 are queued: past the 33rd nothing more
//! is read, pongs and a close included); a message over 16 MiB fails it with 1009, a text that is no UTF-8 with 1007, a
//! protocol error with 1002 (each with no reason), a connection dropped with no close frame gets none; a client's close
//! frame is echoed; after its own close the server reads up to 10 s for the client's.
//!
//! Not the same (transport): per-message deflate (websockets accepts a browser's offer, so Python's frames are
//! compressed and these are not: the same messages); no `server: uvicorn` header on the 101; a client close code
//! tungstenite holds forbidden and websockets allows (1014: echoed by Python, answered 1002 "Protocol violation" here)
//! or both forbid (1002 "Protocol violation" here, 1002 with no reason there); hyper drops trailing blanks of a header
//! value that uvicorn keeps (`Upgrade: websocket ` is plain HTTP to uvicorn: 404); bytes a client sends with the
//! handshake before the 101 (uvicorn drops them, hyper keeps them); pushes buffered for a client that stops reading
//! (Redis cuts Python's subscriber off at its output-buffer limit; redis-rs buffers them). The recursion limit is the
//! one measured below: a Python whose stack under the handler differs reads one level more or less.

use std::collections::HashMap;
use std::time::Duration;

use axum::body::Body;
use axum::extract::ws::{CloseFrame, Message, WebSocket, WebSocketUpgrade};
use axum::extract::{FromRequestParts, Request};
use axum::http::{HeaderValue, StatusCode, Version, header};
use axum::response::{IntoResponse, Response};
use base64::Engine as _;
use futures_util::{SinkExt, StreamExt};
use tokio::time::{Instant, sleep_until, timeout};

use super::projects::to_python;
use super::trace_policy::uuid_like;
use crate::python_api::optional_env;

/// uvicorn's `ws_max_size`, `ws_max_queue`, `ws_ping_interval` and `ws_ping_timeout`.
pub(super) const MAX_SIZE: usize = 16 * 1024 * 1024;
const MAX_QUEUE: usize = 32;
const PING_INTERVAL: Duration = Duration::from_secs(20);
const PING_TIMEOUT: Duration = Duration::from_secs(20);
/// `listen.next(timeout=5.0)`.
const POLL: Duration = Duration::from_secs(5);
/// A message with more brackets than this is framed on a thread with a stack for ten thousand levels.
pub(super) const DEEP: usize = 200;

pub async fn handle(_route: &str, params: HashMap<String, String>, req: Request) -> Response {
    let sid = params.get("session_id").cloned().unwrap_or_default();
    // Starlette's QueryParams (the last of a repeated name wins); raw non-ASCII bytes are Python's to read
    let Some(pairs) = crate::validation::query_params(req.uri().query()) else {
        return to_python(req).await;
    };
    let ticket = pairs
        .into_iter()
        .rev()
        .find(|(k, _)| k == "ticket")
        .map(|(_, v)| v)
        .unwrap_or_default();
    // an absolute-form target is no path Starlette routes (websockets hands it on whole): its 403, nothing read
    if req.uri().scheme().is_some() || req.uri().authority().is_some() {
        return refused();
    }
    // Starlette routes the percent-decoded path (`scope["path"]`), the router here the path as sent: an escaped one
    // (`/ws/chat/<a>%2F<b>/stream` is no route in Python) is Python's
    if escaped(&req) {
        return to_python(req).await;
    }
    if sid.contains('\n') || !plain_handshake(&req) {
        return to_python(req).await;
    }
    let (mut parts, _body) = req.into_parts();
    let Ok(upgrade) = WebSocketUpgrade::from_request_parts(&mut parts, &()).await else {
        return to_python(Request::from_parts(parts, Body::empty())).await;
    };
    if !uuid_like(&sid) {
        return refused();
    }
    match consume(&ticket).await {
        Ok(Some((_, scope))) if scope == format!("chat:{sid}") => {}
        // none, an unknown or used ticket, another scope, or the ticket store down (1013): refused before accepting
        _ => return refused(),
    }
    upgrade
        .max_message_size(MAX_SIZE)
        .max_frame_size(MAX_SIZE)
        .on_upgrade(move |mut socket| async move {
            let opened = Instant::now();
            if let Err(e) = pushes(&mut socket, &sid, opened).await {
                eprintln!("chat socket ended - session={sid}: {e}");
            }
            // `websocket.close()` in the `finally`: code 1000, nothing when the socket is already closed
            let _ = socket.send(close(1000, "")).await;
            linger(&mut socket).await;
        })
}

/// Whether the request's path holds a percent escape: Starlette matches routes against the decoded path, which may
/// name another route than the one the path as sent reached here (or none).
pub(super) fn escaped(req: &Request) -> bool {
    req.uri().path().contains('%')
}

/// Starlette's refusal of a socket closed before it was accepted, as websockets writes it: 403, no body, plain text,
/// the connection closed. Python's middleware skips a socket's scope, so no CORS header either (not marked as
/// answered here, which is what the CORS layer goes by).
pub(super) fn refused() -> Response {
    let mut res = (StatusCode::FORBIDDEN, Body::empty()).into_response();
    let h = res.headers_mut();
    h.insert(header::CONTENT_TYPE, HeaderValue::from_static("text/plain"));
    h.insert(header::CONNECTION, HeaderValue::from_static("close"));
    res
}

/// websockets' closing handshake after the app's close (`close_timeout`, 10 s): the client's close frame is read
/// before the connection is dropped, so the client sees a clean close.
pub(super) async fn linger(socket: &mut WebSocket) {
    let _ = timeout(Duration::from_secs(10), async {
        while let Some(Ok(m)) = socket.recv().await {
            if matches!(m, Message::Close(_)) {
                break;
            }
        }
    })
    .await;
    let _ = socket.flush().await;
}

/// Whether uvicorn hands the request to websockets as a socket and websockets' `check_request` (with its request
/// reader and `parse_extension`) takes the handshake as it is: an origin-form target, HTTP/1.1, one `Connection` header
/// (uvicorn reads the last) whose tokens hold `upgrade`, one `Upgrade: websocket`, one Sec-WebSocket-Key of 16 bytes in
/// base64, one `Sec-WebSocket-Version: 13`, extension offers that parse, and headers few and short enough, every value
/// ASCII (websockets' legacy reader decodes a value with `surrogateescape` and its `Headers` refuses the surrogates, so
/// a byte past 0x7F in any header drops the connection with no answer at all). Stricter than websockets is safe: Python
/// answers the rest.
pub(super) fn plain_handshake(req: &Request) -> bool {
    let h = req.headers();
    let one = |name: &str| {
        let mut all = h.get_all(name).iter();
        match (all.next(), all.next()) {
            (Some(v), None) => v.to_str().ok(),
            _ => None,
        }
    };
    let connection: Vec<&str> = one("connection")
        .map(|v| v.split(',').map(|t| t.trim_matches([' ', '\t'])).collect())
        .unwrap_or_default();
    let key = one("sec-websocket-key")
        .and_then(|k| base64::engine::general_purpose::STANDARD.decode(k).ok());
    let ascii = h.values().all(|v| v.as_bytes().is_ascii());
    let short = h.len() <= 100
        && h.iter().all(|(n, v)| n.as_str().len() + v.len() < 8000)
        && req.uri().to_string().len() < 8000;
    let offers = h.get_all("sec-websocket-extensions").iter();
    req.version() == Version::HTTP_11
        && req.uri().scheme().is_none()
        && req.uri().authority().is_none()
        && short
        && ascii
        && connection.iter().all(|t| is_token(t))
        && connection.iter().any(|t| t.eq_ignore_ascii_case("upgrade"))
        && one("upgrade").is_some_and(|u| u.eq_ignore_ascii_case("websocket"))
        && key.is_some_and(|k| k.len() == 16)
        && one("sec-websocket-version") == Some("13")
        && offers
            .into_iter()
            .all(|v| v.to_str().is_ok_and(extension_offer))
}

/// `headers._token_re`.
fn is_token(t: &str) -> bool {
    !t.is_empty()
        && t.bytes()
            .all(|c| c.is_ascii_alphanumeric() || b"-!#$%&'*+.^_`|~".contains(&c))
}

/// `headers.parse_extension` takes the value: a comma list (empty elements skipped) of `token *(";" token ["="
/// token])` with blanks between. A quoted parameter value is left to Python (no client this page has sends one).
fn extension_offer(v: &str) -> bool {
    let items = v.split(',').map(|i| i.trim_matches([' ', '\t']));
    let mut any = false;
    for item in items {
        if item.is_empty() {
            continue;
        }
        any = true;
        let mut parts = item.split(';').map(|p| p.trim_matches([' ', '\t']));
        if !parts.next().is_some_and(is_token) {
            return false;
        }
        for param in parts {
            let (name, value) = param.split_once('=').unwrap_or((param, "x"));
            if !is_token(name.trim_end_matches([' ', '\t']))
                || !is_token(value.trim_start_matches([' ', '\t']))
            {
                return false;
            }
        }
    }
    any
}

/// `RedisWsTicketStore.consume` (1 s to connect, 1 s to answer): (owner, scope) of a ticket used once, none for an
/// unknown one or for a ticket that is empty or longer than 128 characters (no store call).
pub(super) async fn consume(ticket: &str) -> Result<Option<(String, String)>, String> {
    if ticket.is_empty() || ticket.chars().count() > 128 {
        return Ok(None);
    }
    let second = Duration::from_secs(1);
    // pooled, a new connection under the store's timeouts (`redis_client`)
    let client = crate::redis_client::open_profile(crate::redis_client::async_timeouts(1, 1))
        .map_err(|e| e.to_string())?;
    let mut conn = client
        .get_multiplexed_async_connection()
        .await
        .map_err(|e| e.to_string())?;
    let key = format!("{}wsticket:{ticket}", optional_env("REDIS_KEY_PREFIX", ""));
    let raw: Option<String> = timeout(second, redis::cmd("GETDEL").arg(key).query_async(&mut conn))
        .await
        .map_err(|e| e.to_string())?
        .map_err(|e| e.to_string())?;
    Ok(raw.and_then(|r| {
        r.split_once('\0')
            .map(|(owner, scope)| (owner.to_owned(), scope.to_owned()))
    }))
}

pub(super) fn close(code: u16, reason: &'static str) -> Message {
    Message::Close(Some(CloseFrame {
        code,
        reason: reason.into(),
    }))
}

/// `int(WS_MAX_SESSION_SECONDS)` from now (Python's `int()` of the text: blanks, a sign, underscores); a cap at or
/// below zero ends the stream at its first look, one too far for the clock never.
pub(super) fn session_deadline(from: Instant) -> Option<Instant> {
    let text = optional_env("WS_MAX_SESSION_SECONDS", "3000");
    let secs = turn_rs::port::py_int(&serde_json::json!(text))
        .ok()
        .map_or(3000, |n| {
            n.to_string().parse::<i128>().unwrap_or(i128::MAX).max(0)
        });
    let secs = u64::try_from(secs).unwrap_or(u64::MAX);
    from.checked_add(Duration::from_secs(secs))
}

/// The deepest nesting `json.loads` reads inside the API's socket handler: CPython 3.12's C recursion guard (10000)
/// less the levels already on the stack there (uvicorn's loop, the handler), measured through the API under uvicorn
/// with one worker and with two (rust/tools/check_chat_stream.sh sweeps the depths around it). held-payload-rs stops
/// at 9997, the depth of a direct call.
const DEEPEST_HERE: usize = 9986;

/// How many containers are open at byte `upto` of `got` (brackets inside texts not counted), and the byte where
/// `json.loads(got)` would open its container number `DEEPEST_HERE + 1`, if it gets that deep before `upto`.
fn depth(got: &str, upto: usize) -> (usize, Option<usize>) {
    let (mut open, mut text, mut escaped) = (0usize, false, false);
    for (i, b) in got.bytes().enumerate().take(upto) {
        match (text, escaped, b) {
            (true, true, _) => escaped = false,
            (true, false, b'\\') => escaped = true,
            (true, false, b'"') => text = false,
            (true, ..) => {}
            (false, _, b'"') => text = true,
            (false, _, b'[' | b'{') if open == DEEPEST_HERE => return (open, Some(i)),
            (false, _, b'[' | b'{') => open += 1,
            (false, _, b']' | b'}') => open = open.saturating_sub(1),
            _ => {}
        }
    }
    (open, None)
}

/// `json.loads` of a `str` refuses it before its scanner starts (`JSONDecodeError`): a BOM first, or NUL first or
/// second (held-payload-rs, reading bytes, would take another encoding there).
pub(super) fn refused_unscanned(got: &str) -> bool {
    let b = got.as_bytes();
    got.starts_with('\u{feff}') || b.first() == Some(&0) || b.get(1) == Some(&0)
}

/// Python's `RecursionError` where its scanner runs out of C stack: entering a container past `DEEPEST_HERE` (it
/// gets to that bracket when nothing before it is refused, which is when `json.loads` of the text before it stops
/// right there wanting a value), or raising its `JSONDecodeError` from too deep, since making the error calls the
/// Python class: "Expecting value" (raised after the value's StopIteration) from inside `DEEPEST_HERE` containers,
/// every other refusal from inside `DEEPEST_HERE - 3` (CPython 3.12.14, measured: a direct call reads 9997 levels,
/// "Expecting value" fails from 9997, the others from 9994).
pub(super) fn recursion_error(got: &str) -> Option<String> {
    let b = got.as_bytes();
    if refused_unscanned(got) {
        return None; // refused before the scanner starts (chat-push-frame-rs reads it so)
    }
    if b.iter().filter(|c| matches!(c, b'[' | b'{')).count() < DEEPEST_HERE - 3 {
        return None;
    }
    let deep = depth(got, got.len()).1;
    let read = deep.map_or(got, |at| &got[..at]);
    let stop = held_payload_rs::port::loads(read.as_bytes()).err()?;
    let refusal = stop.strip_prefix("json.decoder.JSONDecodeError: ")?;
    let at_char: usize = refusal
        .rsplit_once("(char ")?
        .1
        .strip_suffix(')')?
        .parse()
        .ok()?;
    let at = got
        .char_indices()
        .nth(at_char)
        .map_or(got.len(), |(i, _)| i);
    let entering = deep.is_some_and(|d| at == d) && refusal.starts_with("Expecting value: ");
    let what = if b.get(at) == Some(&b'[') {
        "array"
    } else {
        "object"
    };
    if entering {
        return Some(format!(
            "RecursionError: maximum recursion depth exceeded while decoding a JSON {what} from a unicode string"
        ));
    }
    let limit = if refusal.starts_with("Expecting value: ") {
        DEEPEST_HERE
    } else {
        DEEPEST_HERE - 3
    };
    (depth(got, at).0 >= limit).then(|| {
        "RecursionError: maximum recursion depth exceeded while calling a Python object".to_owned()
    })
}

/// `f()` here, or on a thread with a stack for ten thousand levels when `deep` (a document's `dumps` recurses once per
/// level, and so does dropping it).
pub(super) async fn on_big_stack<T: Send + 'static>(
    deep: bool,
    f: impl FnOnce() -> T + Send + 'static,
) -> Result<T, String> {
    if !deep {
        return Ok(f());
    }
    let (tx, rx) = tokio::sync::oneshot::channel();
    std::thread::Builder::new()
        .stack_size(256 << 20)
        .spawn(move || {
            let _ = tx.send(f());
        })
        .map_err(|e| e.to_string())?;
    rx.await.map_err(|e| e.to_string())
}

/// Whether a document may nest past what a tokio thread's stack holds.
pub(super) fn deep(text: &str) -> bool {
    text.bytes().filter(|b| matches!(b, b'[' | b'{')).count() > DEEP
}

/// `frame_of(got)`, with the recursion limit of the API's handler first.
async fn frame(got: String) -> Result<Option<String>, String> {
    let deep = deep(&got);
    on_big_stack(deep, move || match recursion_error(&got) {
        Some(e) => Err(e),
        None => chat_push_frame_rs::port::frame_of(got),
    })
    .await?
}

/// The close code websockets fails the connection with for what the client sent, when it fails it (a connection the
/// client dropped without a close frame gets none: 1006).
fn failure(e: &axum::Error) -> Option<u16> {
    let text = e.to_string();
    if text.ends_with("Connection reset without closing handshake") {
        return None;
    }
    [
        ("UTF-8 encoding error", 1007),
        ("Space limit exceeded", 1009),
        ("WebSocket protocol error", 1002),
    ]
    .into_iter()
    .find_map(|(head, code)| text.starts_with(head).then_some(code))
}

/// Four random bytes (`struct.pack("!I", random.getrandbits(32))`).
fn ping_data() -> Result<Vec<u8>, String> {
    let mut data = vec![0; 4];
    getrandom::fill(&mut data).map_err(|e| e.to_string())?;
    Ok(data)
}

/// What one wait for a push came to.
pub(super) enum Heard {
    Push(redis::Msg),
    /// The poll's 5 s passed with nothing.
    Quiet,
    /// The connection is over: the client went away, or websockets failed it (its close sent where it sends one).
    Over,
}

/// The client's side of an accepted socket as uvicorn's websockets (legacy) protocol keeps it while the handler
/// waits: pings, pongs, the queue of messages the app never reads, the client's close and its protocol errors.
pub(super) struct Client {
    reading: bool,
    queued: usize,
    next_ping: Instant,
    waiting: Option<(Vec<u8>, Instant)>,
}

impl Client {
    pub(super) fn new(opened: Instant) -> Client {
        Client {
            reading: true,
            queued: 0,
            next_ping: opened + PING_INTERVAL,
            waiting: None,
        }
    }

    /// The next push off `live` before `poll_until` (`listen.next(timeout=5.0)`), the client answered meanwhile;
    /// Err when the channel is lost (redis-py raises).
    pub(super) async fn wait(
        &mut self,
        socket: &mut WebSocket,
        live: &mut (impl futures_util::Stream<Item = redis::Msg> + Unpin),
        poll_until: Instant,
        who: &str,
    ) -> Result<Heard, String> {
        loop {
            let ping_at = self
                .waiting
                .as_ref()
                .map_or(self.next_ping, |(_, until)| *until);
            tokio::select! {
                msg = live.next() => return Ok(Heard::Push(msg.ok_or("the push channel closed")?)),
                () = sleep_until(poll_until) => return Ok(Heard::Quiet),
                () = sleep_until(ping_at) => {
                    if self.waiting.take().is_some() {
                        let _ = socket.send(close(1011, "keepalive ping timeout")).await;
                        return Ok(Heard::Over);
                    }
                    let data = ping_data()?;
                    let _ = socket.send(Message::Ping(data.clone().into())).await;
                    self.waiting = Some((data, Instant::now() + PING_TIMEOUT));
                }
                incoming = socket.recv(), if self.reading => match incoming {
                    None => return Ok(Heard::Over), // the client went away
                    Some(Ok(Message::Close(_))) => {
                        // the client's close, echoed as websockets echoes it (tungstenite queued the reply)
                        let _ = socket.flush().await;
                        return Ok(Heard::Over);
                    }
                    Some(Err(e)) => {
                        eprintln!("socket: what the client sent ended it - {who}: {e}");
                        if let Some(code) = failure(&e) {
                            if let Err(e) = socket.send(close(code, "")).await {
                                eprintln!("socket: its close was not sent - {who}: {e}");
                            }
                            // websockets then waits (`close_timeout`) for the client to drop the connection; one
                            // dropped first with unread bytes would reset it before the client reads the close
                            tokio::time::sleep(Duration::from_secs(10)).await;
                        }
                        return Ok(Heard::Over);
                    }
                    Some(Ok(Message::Pong(p))) => {
                        if self.waiting.as_ref().is_some_and(|(data, _)| p.as_ref() == data.as_slice()) {
                            self.waiting = None;
                            self.next_ping = Instant::now() + PING_INTERVAL;
                        }
                    }
                    Some(Ok(Message::Ping(_))) => {}
                    Some(Ok(_)) => {
                        // a message the app never reads: queued, and past the queue's room nothing more is read
                        self.queued += 1;
                        self.reading = self.queued <= MAX_QUEUE;
                    }
                },
            }
        }
    }
}

/// The accepted socket's life: Ok when it ended as Python ends it on its own terms (the cap's 1012, the client gone,
/// websockets failing the connection), Err where Python's loop raises (then `websocket.close()`: 1000).
async fn pushes(socket: &mut WebSocket, sid: &str, opened: Instant) -> Result<(), String> {
    let deadline = session_deadline(Instant::now());
    // `RedisChatListener.open`: `async_client(decode_responses=True).pubsub()`, a connection of its own
    let mut pubsub = crate::redis_client::open_profile(crate::redis_client::ASYNC)
        .map_err(|e| e.to_string())?
        .get_async_pubsub()
        .await
        .map_err(|e| e.to_string())?;
    // `redis.chat_channel`: live only, nothing kept (no key prefix)
    pubsub
        .subscribe(format!("chat:{sid}:live"))
        .await
        .map_err(|e| e.to_string())?;
    let mut live = pubsub.into_on_message();
    let mut client = Client::new(opened);
    while deadline.is_none_or(|d| Instant::now() < d) {
        let poll_until = Instant::now() + POLL;
        let who = format!("session={sid}");
        let msg = match client.wait(socket, &mut live, poll_until, &who).await? {
            Heard::Push(msg) => msg,
            Heard::Quiet => continue,
            Heard::Over => return Ok(()),
        };

        // decode_responses=True: a message that is no UTF-8 raises in the listener
        let text = String::from_utf8(msg.get_payload_bytes().to_vec())
            .map_err(|e| format!("UnicodeDecodeError: {e}"))?;
        if let Some(body) = frame(text).await? {
            socket
                .send(Message::Text(body.into()))
                .await
                .map_err(|e| e.to_string())?;
        }
    }
    let _ = socket.send(close(1012, "resume")).await;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::{DEEPEST_HERE, depth, extension_offer, recursion_error};

    #[test]
    fn the_scanner_reaches_the_deep_bracket_only_through_a_good_prefix() {
        let deep = |n: usize| format!("{{\"card\": {}{}}}", "[".repeat(n - 1), "]".repeat(n - 1));
        assert_eq!(recursion_error(&deep(DEEPEST_HERE)), None);
        assert!(
            recursion_error(&deep(DEEPEST_HERE + 1))
                .is_some_and(|e| e.ends_with("JSON array from a unicode string"))
        );
        // brackets inside a text do not count; a refusal before the bracket is the refusal
        let quoted = format!("{{\"key\": \"{}\"}}", "[".repeat(DEEPEST_HERE + 5));
        assert_eq!(depth(&quoted, quoted.len()), (0, None));
        // a refusal raised inside the deepest container is a RecursionError too
        let inside = format!("{{\"card\": {} x", "[".repeat(DEEPEST_HERE - 1));
        assert!(recursion_error(&inside).is_some());
        let shallower = format!("{{\"card\": {} x", "[".repeat(DEEPEST_HERE - 2));
        assert_eq!(recursion_error(&shallower), None);
        // any other refusal costs three levels more
        let string = |n: usize| format!("{{\"card\": {}\"ab", "[".repeat(n));
        assert!(recursion_error(&string(DEEPEST_HERE - 4)).is_some());
        assert_eq!(recursion_error(&string(DEEPEST_HERE - 5)), None);
        let refused = format!("{{\"key\": 01, \"card\": {}", "[".repeat(DEEPEST_HERE + 5));
        assert_eq!(recursion_error(&refused), None);
        assert_eq!(
            recursion_error(&format!("\u{feff}{}", deep(DEEPEST_HERE + 1))),
            None
        );
    }

    #[test]
    fn extension_offers_websockets_parses() {
        for good in [
            "permessage-deflate; client_max_window_bits",
            "a, , b;c=d",
            "x ; y = z",
        ] {
            assert!(extension_offer(good), "{good}");
        }
        for bad in ["", "a;", "a b", "a;b=\"c\"", "a;=b"] {
            assert!(!extension_offer(bad), "{bad}");
        }
    }
}
