use std::ffi::OsString;
use std::io::Write;
use std::net::{Ipv6Addr, SocketAddr, TcpListener};
use std::path::Path;
use std::process::{Child, Command, Stdio};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

use axum::body::Body;
use axum::extract::{Request, State};
use axum::http::{StatusCode, header};
use axum::response::{IntoResponse, Response};

const ROOT: &str = match option_env!("RUST_ANYTHING_REPO") {
    Some(root) => root,
    None => concat!(env!("CARGO_MANIFEST_DIR"), "/../.."),
};
const RUN: &[&str] = &["rust/tools/run_api.sh", "{port}"];
const FALLBACK_LOG: &str = "RUST_ANYTHING_FALLBACK_LOG";
const READY: Option<&str> = Some("GET /readyz");

fn resolve(word: &str, port: u16) -> OsString {
    let word = word.replace("{port}", &port.to_string());
    if word.starts_with('-') {
        return word.into();
    }
    let path = Path::new(ROOT).join(&word);
    let looks_like_path = word.contains('/') || word.contains('\\') || path.is_file();
    if looks_like_path && path.exists() {
        return std::path::absolute(&path).unwrap_or(path).into_os_string();
    }
    word.into()
}

fn log() -> Option<std::fs::File> {
    let path = std::env::var_os(FALLBACK_LOG)?;
    std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(path)
        .ok()
}

/// Tells `rust-anything app replay` this build counts its fallbacks, even when it makes none.
pub fn report_fallbacks() {
    let _ = log();
}

/// The original server, started on a free port of its own.
#[derive(Clone)]
pub struct Original {
    base: String,
    client: reqwest::Client,
    child: Arc<Running>,
}

/// The original's process and the processes it started, stopped when the last handle goes.
struct Running(Mutex<Option<Child>>);

impl Running {
    fn signal(&self, signal: &str) {
        if let Ok(slot) = self.0.lock()
            && let Some(child) = slot.as_ref()
        {
            #[cfg(unix)]
            let _ = Command::new("kill")
                .args([signal, "--", &format!("-{}", child.id())])
                .stderr(Stdio::null())
                .status();
            #[cfg(windows)]
            if signal == "-KILL" {
                let _ = Command::new("taskkill")
                    .args(["/T", "/F", "/PID", &child.id().to_string()])
                    .stdout(Stdio::null())
                    .stderr(Stdio::null())
                    .status();
            }
        }
    }

    fn exited(&self) -> Option<std::process::ExitStatus> {
        let mut slot = self.0.lock().ok()?;
        slot.as_mut()?.try_wait().ok().flatten()
    }

    fn stop(&self) {
        self.signal("-KILL");
        if let Ok(mut slot) = self.0.lock()
            && let Some(mut child) = slot.take()
        {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Drop for Running {
    fn drop(&mut self) {
        self.stop();
    }
}

/// Set by Ctrl-C or SIGTERM, which the original also gets: SIGTERM only while it starts, so
/// once it serves, the open requests finish before it stops.
static STOPPING: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);
static STARTED: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

/// A port free on both loopback addresses.
fn free_port() -> u16 {
    for _ in 0..16 {
        let v4 = TcpListener::bind("127.0.0.1:0").expect("a free port");
        let port = v4.local_addr().expect("a free port").port();
        match TcpListener::bind(SocketAddr::from((Ipv6Addr::LOCALHOST, port))) {
            Err(e) if e.kind() == std::io::ErrorKind::AddrInUse => continue,
            _ => return port,
        }
    }
    panic!("no free loopback port");
}

impl Original {
    pub async fn start() -> Self {
        let client = reqwest::Client::builder()
            .no_proxy()
            .connect_timeout(Duration::from_secs(10))
            .read_timeout(Duration::from_secs(60))
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .expect("an HTTP client");
        let (program, rest) = RUN.split_first().expect("the original's command");
        let mut attempt = 0;
        'start: loop {
            attempt += 1;
            let port = free_port();
            let mut command = Command::new(resolve(program, port));
            command
                .args(rest.iter().map(|w| resolve(w, port)))
                .args(std::env::args_os().skip(1))
                .current_dir(ROOT)
                .env("PORT", port.to_string())
                .env_remove(FALLBACK_LOG)
                .env_remove(journal::ENV)
                .stdin(Stdio::null());
            #[cfg(unix)]
            std::os::unix::process::CommandExt::process_group(&mut command, 0);
            #[cfg(unix)]
            let (mut interrupt, mut terminate) = {
                use tokio::signal::unix::{SignalKind, signal};
                (
                    signal(SignalKind::interrupt()).expect("a SIGINT handler"),
                    signal(SignalKind::terminate()).expect("a SIGTERM handler"),
                )
            };
            let running = Arc::new(Running(Mutex::new(Some(
                command.spawn().expect("starting the original"),
            ))));
            #[cfg(unix)]
            {
                let running = Arc::downgrade(&running);
                tokio::spawn(async move {
                    let signal = tokio::select! {
                        _ = interrupt.recv() => "-INT",
                        _ = terminate.recv() => "-TERM",
                    };
                    STOPPING.store(true, std::sync::atomic::Ordering::Relaxed);
                    if (signal == "-INT" || !STARTED.load(std::sync::atomic::Ordering::Relaxed))
                        && let Some(running) = running.upgrade()
                    {
                        running.signal(signal);
                    }
                });
            }
            let deadline = Instant::now().checked_add(Duration::from_secs(120));
            loop {
                let mut up = None;
                for host in ["127.0.0.1", "[::1]"] {
                    // Each attempt gets only the budget that is left, so a connect that never
                    // answers still honours `--ready-timeout`.
                    let left = deadline.map_or(Duration::from_secs(5), |d| {
                        d.saturating_duration_since(Instant::now())
                            .min(Duration::from_secs(5))
                    });
                    let answers = if let Some(request) = READY {
                        // A framework opens the port before its routes answer, so the configured
                        // request has to succeed: an open port alone is not ready.
                        let (method, path) = request.split_once(' ').unwrap_or(("GET", request));
                        let method = reqwest::Method::from_bytes(method.as_bytes())
                            .unwrap_or(reqwest::Method::GET);
                        let url = format!("http://{host}:{port}{path}");
                        left > Duration::ZERO
                            && tokio::time::timeout(left, client.request(method, url).send())
                                .await
                                .is_ok_and(|r| r.is_ok_and(|resp| resp.status().is_success()))
                    } else {
                        let ip = host.trim_matches(['[', ']']);
                        left > Duration::ZERO
                            && tokio::time::timeout(
                                left,
                                tokio::net::TcpStream::connect((ip, port)),
                            )
                            .await
                            .is_ok_and(|r| r.is_ok())
                    };
                    if answers {
                        up = Some(host);
                        break;
                    }
                }
                if STOPPING.load(std::sync::atomic::Ordering::Relaxed) {
                    panic!("stopped before the original listened on port {port}");
                }
                if let Some(status) = running.exited() {
                    let taken = std::net::TcpStream::connect(("127.0.0.1", port)).is_ok()
                        || std::net::TcpStream::connect((Ipv6Addr::LOCALHOST, port)).is_ok();
                    if taken && attempt < 3 {
                        continue 'start;
                    }
                    panic!("the original exited ({status}) before listening on port {port}");
                }
                if let Some(host) = up {
                    STARTED.store(true, std::sync::atomic::Ordering::Relaxed);
                    return Original {
                        base: format!("http://{host}:{port}"),
                        client,
                        child: running,
                    };
                }
                if !deadline.is_none_or(|d| Instant::now() < d) {
                    panic!("the original did not listen on port {port}");
                }
                tokio::time::sleep(Duration::from_millis(50)).await;
            }
        }
    }

    pub fn stop(&self) {
        self.child.stop();
    }
}

/// Writes the journal line off the async workers (the file system may be slow) and waits for it
/// before the answer goes out, so a client that has its answer finds the line written.
async fn journal_http(
    method: &str,
    target: &str,
    sent: &Option<axum::body::Bytes>,
    status: Option<u16>,
) {
    if let Some(sent) = sent {
        let (method, target, sent) = (method.to_string(), target.to_string(), sent.clone());
        let _ = tokio::task::spawn_blocking(move || {
            journal::record_http(&method, &target, &sent, status);
        })
        .await;
    }
}

/// Sends the request to the original and passes its answer through. Each call is one fallback.
pub async fn proxy(State(original): State<Original>, req: Request) -> Response {
    if is_websocket(&req) {
        return websocket(&original, req).await;
    }
    let (parts, body) = req.into_parts();
    let target = parts
        .uri
        .path_and_query()
        .map_or("/", |p| p.as_str())
        .to_string();
    if let Some(mut file) = log() {
        let _ = writeln!(file, "{} {target}", parts.method);
    }
    // The body streams through to the original (uploads up to the API's own 500 MB limit); it is
    // only collected when the fallback journal has to note it.
    let (body, sent) = if journal::enabled() {
        let Ok(bytes) = axum::body::to_bytes(body, 64 * 1024 * 1024).await else {
            return (
                StatusCode::PAYLOAD_TOO_LARGE,
                "front door: request body too large or unreadable",
            )
                .into_response();
        };
        (reqwest::Body::from(bytes.clone()), Some(bytes))
    } else {
        (reqwest::Body::wrap_stream(body.into_data_stream()), None)
    };
    let method = parts.method.to_string();
    let mut request = original
        .client
        .request(parts.method, format!("{}{target}", original.base))
        .body(body);
    let conn_headers: Vec<String> = parts
        .headers
        .get_all(header::CONNECTION)
        .iter()
        .filter_map(|v| v.to_str().ok())
        .flat_map(|s| s.split(','))
        .map(|h| h.trim().to_ascii_lowercase())
        .collect();
    for (name, value) in &parts.headers {
        let lower = name.as_str().to_ascii_lowercase();
        let hop = matches!(
            lower.as_str(),
            "host"
                | "connection"
                | "keep-alive"
                | "proxy-connection"
                | "proxy-authenticate"
                | "proxy-authorization"
                | "te"
                | "trailer"
                | "transfer-encoding"
                | "upgrade"
                | "content-length"
        ) || conn_headers.iter().any(|h| h == &lower);
        if !hop {
            request = request.header(name, value);
        }
    }
    match request.send().await {
        Ok(answer) => {
            let status = answer.status();
            let mut response = Response::builder().status(status);
            for (name, value) in answer.headers() {
                if name != header::TRANSFER_ENCODING && name != header::CONNECTION {
                    response = response.header(name, value);
                }
            }
            // The body is streamed through, so the journal notes the status the original
            // announced: a body that breaks off later reaches the client under that status too.
            journal_http(&method, &target, &sent, Some(status.as_u16())).await;
            response
                .body(Body::new(reqwest::Body::from(answer)))
                .unwrap_or_else(|_| StatusCode::BAD_GATEWAY.into_response())
        }
        Err(e) => {
            journal_http(&method, &target, &sent, None).await;
            (
                StatusCode::BAD_GATEWAY,
                format!("front door: the original did not answer: {e}"),
            )
                .into_response()
        }
    }
}

#[allow(dead_code)]
mod journal {
    // The fallback journal of a generated front door. This one file is the whole writer: it is pasted
    // into the CLI and the HTTP front door (`include_str!`) and also included by the strict reader of
    // `obligations fallbacks`, which takes its bounds (`MAX_FILE`, `MAX_LINE`, the status range) from
    // here, so the writer never produces a line the reader refuses.
    //
    // It stays out of the way: when `RUST_ANYTHING_FALLBACK_JOURNAL` names no file nothing happens, and
    // when it does, every error is swallowed. The line is written once the original's outcome is known
    // (a command's exit code; a request's status, before its body streams through), in one
    // `write_all`, to a file opened for appending. Never the content of a stdin or a body, nor a
    // header: a length and a FNV-1a 64 digest. No `serde_json`: the generated crate does not have it.

    use std::ffi::OsString;
    use std::io::Write;

    pub const ENV: &str = "RUST_ANYTHING_FALLBACK_JOURNAL";
    /// A journal that already holds this much takes no more lines.
    pub const MAX_FILE: u64 = 1024 * 1024;
    /// A line longer than this is replaced by a `skipped` line.
    pub const MAX_LINE: usize = 64 * 1024;
    /// The HTTP statuses a line carries (hyper accepts 100 to 999). Any other status is written as no
    /// answer. The reader of `obligations fallbacks` takes its bounds from here.
    pub const HTTP_STATUS_MIN: u16 = 100;
    pub const HTTP_STATUS_MAX: u16 = 999;

    /// FNV-1a 64 as 16 lowercase hexadecimal digits.
    pub fn fnv(bytes: &[u8]) -> String {
        let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
        for b in bytes {
            hash ^= u64::from(*b);
            hash = hash.wrapping_mul(0x0100_0000_01b3);
        }
        format!("{hash:016x}")
    }

    /// The file named by the variable, when it names one.
    fn target() -> Option<OsString> {
        std::env::var_os(ENV).filter(|path| !path.is_empty())
    }

    pub fn enabled() -> bool {
        target().is_some()
    }

    /// `text` as a JSON string: `"` and `\` escaped, characters below 0x20 as `\u00XX`, the rest as is.
    fn quote(text: &str, out: &mut String) {
        out.push('"');
        for c in text.chars() {
            match c {
                '"' => out.push_str("\\\""),
                '\\' => out.push_str("\\\\"),
                c if u32::from(c) < 0x20 => out.push_str(&format!("\\u{:04x}", u32::from(c))),
                c => out.push(c),
            }
        }
        out.push('"');
    }

    /// The line of one fallback of a command line. `stdin` is what the front door sent to the original,
    /// when it read it first.
    pub fn cli_line(args: &[OsString], stdin: Option<&[u8]>, status: u8) -> String {
        let mut lossy = false;
        let mut line = String::from("{\"v\":1,\"kind\":\"cli\",\"args\":[");
        for (i, arg) in args.iter().enumerate() {
            if i > 0 {
                line.push(',');
            }
            match arg.to_str() {
                Some(text) => quote(text, &mut line),
                None => {
                    lossy = true;
                    quote(&arg.to_string_lossy(), &mut line);
                }
            }
        }
        line.push(']');
        if lossy {
            line.push_str(",\"lossy\":true");
        }
        if let Some(input) = stdin {
            line.push_str(&format!(
                ",\"stdin_bytes\":{},\"stdin_fnv\":\"{}\"",
                input.len(),
                fnv(input)
            ));
        }
        line.push_str(&format!(",\"status\":{status}}}"));
        bounded(line)
    }

    /// The line of one fallback of an HTTP request. `status` is absent when the original did not answer.
    pub fn http_line(method: &str, path: &str, body: &[u8], status: Option<u16>) -> String {
        if !path.starts_with('/') {
            return skipped(path.len(), path.as_bytes());
        }
        let status = status.filter(|s| (HTTP_STATUS_MIN..=HTTP_STATUS_MAX).contains(s));
        let mut line = String::from("{\"v\":1,\"kind\":\"http\",\"method\":");
        quote(method, &mut line);
        line.push_str(",\"path\":");
        quote(path, &mut line);
        if !body.is_empty() {
            line.push_str(&format!(
                ",\"body_bytes\":{},\"body_fnv\":\"{}\"",
                body.len(),
                fnv(body)
            ));
        }
        if let Some(status) = status {
            line.push_str(&format!(",\"status\":{status}"));
        }
        line.push('}');
        bounded(line)
    }

    /// The line standing for what was not written: its size and the FNV-1a 64 digest of it, so that two
    /// different fallbacks of one size are two different entries to the reader.
    fn skipped(bytes: usize, what: &[u8]) -> String {
        format!(
            "{{\"v\":1,\"kind\":\"skipped\",\"bytes\":{bytes},\"fnv\":\"{}\"}}",
            fnv(what)
        )
    }

    fn bounded(line: String) -> String {
        if line.len() > MAX_LINE {
            skipped(line.len(), line.as_bytes())
        } else {
            line
        }
    }

    /// Whether `file` is the file behind this process's stdout or stderr (same device and inode): a
    /// journal named like the redirected output would add its line to what the program prints.
    #[cfg(unix)]
    fn is_standard_stream(file: &std::fs::File) -> bool {
        use std::os::fd::AsFd;
        use std::os::unix::fs::MetadataExt;
        let Ok(mine) = file.metadata() else {
            return true;
        };
        [
            std::io::stdout().as_fd().try_clone_to_owned(),
            std::io::stderr().as_fd().try_clone_to_owned(),
        ]
        .into_iter()
        .flatten()
        .any(|fd| {
            std::fs::File::from(fd)
                .metadata()
                .is_ok_and(|m| m.dev() == mine.dev() && m.ino() == mine.ino())
        })
    }

    #[cfg(not(unix))]
    fn is_standard_stream(_file: &std::fs::File) -> bool {
        false
    }

    /// Appends `line` and a newline in one write to the regular file `path`, unless the journal is
    /// already full. Never opens anything else: a named pipe with no reader would hold the process, and
    /// `/dev/stdout` would add the line to the output. Every failure is swallowed.
    pub fn append_to(path: &std::ffi::OsStr, line: &str) {
        match std::fs::metadata(path) {
            Ok(meta) if meta.is_file() => {}
            Err(e) if e.kind() == std::io::ErrorKind::NotFound => {}
            _ => return,
        }
        let mut options = std::fs::OpenOptions::new();
        options.create(true).append(true);
        #[cfg(unix)]
        {
            use std::os::unix::fs::OpenOptionsExt;
            options.mode(0o600);
        }
        let Ok(mut file) = options.open(path) else {
            return;
        };
        // The path may have changed between the two looks: judge what was opened.
        match file.metadata() {
            Ok(meta) if meta.is_file() && meta.len() < MAX_FILE => {}
            _ => return,
        }
        if is_standard_stream(&file) {
            return;
        }
        let mut bytes = Vec::with_capacity(line.len() + 1);
        bytes.extend_from_slice(line.as_bytes());
        bytes.push(b'\n');
        let _ = file.write_all(&bytes);
    }

    fn append(line: &str) {
        if let Some(path) = target() {
            append_to(&path, line);
        }
    }

    /// One fallback of a command line, after the original returned `status`.
    pub fn record_cli(args: &[OsString], stdin: Option<&[u8]>, status: u8) {
        if enabled() {
            append(&cli_line(args, stdin, status));
        }
    }

    /// One fallback of an HTTP request, after the original answered `status` (or did not).
    pub fn record_http(method: &str, path: &str, body: &[u8], status: Option<u16>) {
        if enabled() {
            append(&http_line(method, path, body, status));
        }
    }
}

/// Ctrl-C or SIGTERM: stop taking requests and finish the open ones.
pub async fn shutdown_signal() {
    #[cfg(unix)]
    {
        let mut term = tokio::signal::unix::signal(tokio::signal::unix::SignalKind::terminate())
            .expect("a SIGTERM handler");
        tokio::select! {
            _ = tokio::signal::ctrl_c() => {}
            _ = term.recv() => {}
        }
    }
    #[cfg(not(unix))]
    {
        let _ = tokio::signal::ctrl_c().await;
    }
}

/// Whether the request asks to become a WebSocket.
fn is_websocket(req: &Request) -> bool {
    req.headers()
        .get(header::UPGRADE)
        .and_then(|v| v.to_str().ok())
        .is_some_and(|v| v.eq_ignore_ascii_case("websocket"))
}

/// A WebSocket request for the original: its handshake is replayed to the original over a fresh
/// connection; when the original switches protocols the two connections are spliced byte for byte,
/// otherwise its refusal is answered as it is.
async fn websocket(original: &Original, mut req: Request) -> Response {
    use tokio::io::{AsyncReadExt, AsyncWriteExt};
    let addr = original.base.trim_start_matches("http://").to_owned();
    let Ok(mut upstream) = tokio::net::TcpStream::connect(&addr).await else {
        return (
            StatusCode::BAD_GATEWAY,
            "front door: the original did not answer",
        )
            .into_response();
    };
    let target = req
        .uri()
        .path_and_query()
        .map_or("/", |p| p.as_str())
        .to_owned();
    let mut head = format!("{} {target} HTTP/1.1\r\nHost: {addr}\r\n", req.method()).into_bytes();
    for (name, value) in req.headers() {
        if name != header::HOST {
            head.extend_from_slice(name.as_str().as_bytes());
            head.extend_from_slice(b": ");
            head.extend_from_slice(value.as_bytes());
            head.extend_from_slice(b"\r\n");
        }
    }
    head.extend_from_slice(b"\r\n");
    if upstream.write_all(&head).await.is_err() {
        return (
            StatusCode::BAD_GATEWAY,
            "front door: the original did not answer",
        )
            .into_response();
    }
    // the original's answer head, up to the blank line
    let mut buf = Vec::new();
    let end = loop {
        let mut chunk = [0u8; 4096];
        match upstream.read(&mut chunk).await {
            Ok(0) | Err(_) => {
                // the original dropped the handshake unanswered (uvicorn's websockets reader does for a header byte
                // past 0x7F): the client's connection is dropped unanswered too, where it can be
                if buf.is_empty()
                    && let Some(axum::extract::ConnectInfo(peer)) =
                        req.extensions()
                            .get::<axum::extract::ConnectInfo<SocketAddr>>()
                {
                    cut(*peer);
                }
                return (
                    StatusCode::BAD_GATEWAY,
                    "front door: the original closed the handshake",
                )
                    .into_response();
            }
            Ok(n) => buf.extend_from_slice(&chunk[..n]),
        }
        if let Some(i) = buf.windows(4).position(|w| w == b"\r\n\r\n") {
            break i + 4;
        }
        if buf.len() > 64 * 1024 {
            return (
                StatusCode::BAD_GATEWAY,
                "front door: handshake answer too large",
            )
                .into_response();
        }
    };
    let text = String::from_utf8_lossy(&buf[..end]).into_owned();
    let mut lines = text.split("\r\n");
    let status = lines
        .next()
        .and_then(|l| l.split(' ').nth(1))
        .and_then(|c| c.parse::<u16>().ok())
        .and_then(|c| StatusCode::from_u16(c).ok())
        .unwrap_or(StatusCode::BAD_GATEWAY);
    let mut response = Response::builder().status(status);
    for line in lines.filter(|l| !l.is_empty()) {
        if let Some((name, value)) = line.split_once(':') {
            response = response.header(name.trim(), value.trim());
        }
    }
    let rest = buf[end..].to_vec();
    if status != StatusCode::SWITCHING_PROTOCOLS {
        // a refusal: its body is what followed the head (the original closes after it)
        let mut body = rest;
        let _ = tokio::time::timeout(
            std::time::Duration::from_secs(5),
            upstream.read_to_end(&mut body),
        )
        .await;
        return response
            .body(Body::from(body))
            .unwrap_or_else(|_| StatusCode::BAD_GATEWAY.into_response());
    }
    let on_upgrade = hyper::upgrade::on(&mut req);
    tokio::spawn(async move {
        if let Ok(client) = on_upgrade.await {
            let mut client = hyper_util::rt::TokioIo::new(client);
            if client.write_all(&rest).await.is_ok() {
                let _ = tokio::io::copy_bidirectional(&mut client, &mut upstream).await;
            }
        }
    });
    response
        .body(Body::empty())
        .unwrap_or_else(|_| StatusCode::BAD_GATEWAY.into_response())
}

/// The open client connections a handler may end with no answer at all (`cut`), by the client's address.
static CUTTABLE: std::sync::LazyLock<
    Mutex<std::collections::HashMap<SocketAddr, Arc<AtomicBool>>>,
> = std::sync::LazyLock::new(Mutex::default);

/// The front door's listener: each connection it accepts can be cut (`cut`), so that the response its handler
/// returns is never written and the connection just closes.
pub struct Cuttable(pub tokio::net::TcpListener);

impl axum::serve::Listener for Cuttable {
    type Io = CutIo;
    type Addr = SocketAddr;

    async fn accept(&mut self) -> (CutIo, SocketAddr) {
        let (io, peer) = axum::serve::Listener::accept(&mut self.0).await;
        let cut = Arc::new(AtomicBool::new(false));
        if let Ok(mut open) = CUTTABLE.lock() {
            open.insert(peer, Arc::clone(&cut));
        }
        (CutIo { io, peer, cut }, peer)
    }

    fn local_addr(&self) -> std::io::Result<SocketAddr> {
        self.0.local_addr()
    }
}

/// An accepted connection: once cut, every write fails, so hyper drops it without a byte of the answer.
pub struct CutIo {
    io: tokio::net::TcpStream,
    peer: SocketAddr,
    cut: Arc<AtomicBool>,
}

impl CutIo {
    pub fn tcp(&self) -> &tokio::net::TcpStream {
        &self.io
    }

    fn refused(&self) -> Option<std::io::Error> {
        self.cut
            .load(Ordering::Acquire)
            .then(|| std::io::Error::from(std::io::ErrorKind::ConnectionAborted))
    }
}

impl Drop for CutIo {
    fn drop(&mut self) {
        if let Ok(mut open) = CUTTABLE.lock()
            && open
                .get(&self.peer)
                .is_some_and(|c| Arc::ptr_eq(c, &self.cut))
        {
            open.remove(&self.peer);
        }
    }
}

impl tokio::io::AsyncRead for CutIo {
    fn poll_read(
        self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
        buf: &mut tokio::io::ReadBuf<'_>,
    ) -> std::task::Poll<std::io::Result<()>> {
        std::pin::Pin::new(&mut self.get_mut().io).poll_read(cx, buf)
    }
}

impl tokio::io::AsyncWrite for CutIo {
    fn poll_write(
        self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
        buf: &[u8],
    ) -> std::task::Poll<std::io::Result<usize>> {
        if let Some(e) = self.refused() {
            return std::task::Poll::Ready(Err(e));
        }
        std::pin::Pin::new(&mut self.get_mut().io).poll_write(cx, buf)
    }

    fn poll_write_vectored(
        self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
        bufs: &[std::io::IoSlice<'_>],
    ) -> std::task::Poll<std::io::Result<usize>> {
        if let Some(e) = self.refused() {
            return std::task::Poll::Ready(Err(e));
        }
        std::pin::Pin::new(&mut self.get_mut().io).poll_write_vectored(cx, bufs)
    }

    fn is_write_vectored(&self) -> bool {
        self.io.is_write_vectored()
    }

    fn poll_flush(
        self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<std::io::Result<()>> {
        if let Some(e) = self.refused() {
            return std::task::Poll::Ready(Err(e));
        }
        std::pin::Pin::new(&mut self.get_mut().io).poll_flush(cx)
    }

    fn poll_shutdown(
        self: std::pin::Pin<&mut Self>,
        cx: &mut std::task::Context<'_>,
    ) -> std::task::Poll<std::io::Result<()>> {
        std::pin::Pin::new(&mut self.get_mut().io).poll_shutdown(cx)
    }
}

/// Ends the client connection from `peer` with no answer: the response its handler returns is never written. Only for
/// the hand-over of a WebSocket handshake the original dropped unanswered (`websocket`).
fn cut(peer: SocketAddr) {
    if let Ok(open) = CUTTABLE.lock()
        && let Some(c) = open.get(&peer)
    {
        c.store(true, Ordering::Release);
    }
}
