//! Cases made by the Python itself (redis-py 5.2.1, kombu 5.4.2 in the repo venv): the scripts that printed them are
//! described above each table.

use super::*;

/// One reply as redis-rs reads it off the wire.
fn reply(raw: &str) -> Reply {
    let raw = if raw.ends_with("\r\n") {
        raw.to_owned()
    } else {
        format!("{raw}\r\n")
    };
    redis::parse_redis_value(raw.as_bytes()).expect("a reply")
}

/// `[line, str(BaseParser.parse_error(line)), isinstance(.., ConnectionError)]`.
const ERROR_LINES: &[(&str, &str, bool)] = &[
    (
        "READONLY You can't write against a read only replica.",
        "You can't write against a read only replica.",
        false,
    ),
    (
        "LOADING Redis is loading the dataset in memory",
        "Redis is loading the dataset in memory",
        true,
    ),
    (
        "WRONGTYPE Operation against a key holding the wrong kind of value",
        "WRONGTYPE Operation against a key holding the wrong kind of value",
        false,
    ),
    (
        "OOM command not allowed when used memory > 'maxmemory'.",
        "command not allowed when used memory > 'maxmemory'.",
        false,
    ),
    (
        "ERR max number of clients reached",
        "max number of clients reached",
        true,
    ),
    ("ERR invalid password", "invalid password", true),
    (
        "ERR unknown command 'LPUSH', with args beginning with: ",
        "unknown command 'LPUSH', with args beginning with: ",
        false,
    ),
    (
        "NOAUTH Authentication required.",
        "Authentication required.",
        true,
    ),
    (
        "WRONGPASS invalid username-password pair or user is disabled.",
        "invalid username-password pair or user is disabled.",
        true,
    ),
    (
        "NOPERM User default has no permissions to run the 'lpush' command",
        "User default has no permissions to run the 'lpush' command",
        false,
    ),
    (
        "EXECABORT Transaction discarded because of previous errors.",
        "Transaction discarded because of previous errors.",
        false,
    ),
    (
        "MISCONF Redis is configured to save RDB snapshots, but it's currently unable to persist to disk.",
        "MISCONF Redis is configured to save RDB snapshots, but it's currently unable to persist to disk.",
        false,
    ),
    ("LOADING", "", true),
    ("READONLY", "", false),
    ("WRONGTYPE", "WRONGTYPE", false),
    ("ERR", "", false),
    ("ERR ", "", false),
    (" leading space", " leading space", false),
    ("", "", false),
    (
        "MASTERDOWN Link with MASTER is down and replica-serve-stale-data is set to 'no'.",
        "MASTERDOWN Link with MASTER is down and replica-serve-stale-data is set to 'no'.",
        false,
    ),
    (
        "ERR Client sent AUTH, but no password is set",
        "Client sent AUTH, but no password is set",
        true,
    ),
    ("NOSCRIPT No matching script.", "No matching script.", false),
    ("READONLY  two  spaces ", " two  spaces ", false),
    (
        "TRYAGAIN Multiple keys request during rehashing of slot",
        "TRYAGAIN Multiple keys request during rehashing of slot",
        false,
    ),
];

#[test]
fn error_replies_read_as_redis_py_reads_them() {
    for (line, text, connection) in ERROR_LINES {
        let Reply::ServerError(e) = reply(&format!("-{line}")) else {
            panic!("no error reply: {line:?}");
        };
        let got = reply_text(e.code(), e.details());
        assert_eq!(got, *text, "{line:?}");
        assert_eq!(connection_class(e.code(), &got), *connection, "{line:?}");
    }
}

/// redis-py's own `pipeline().llen(k) x4 .execute()` (kombu's `_size`) on keys `PRE:engineer_talk` and its priority
/// keys, against a server answering MULTI, the four LLENs and EXEC with these replies: "ok", or the exception's
/// `str()` ("kombu": a `ConnectionError`/`ResponseError`, which kombu retries) or `Class: str()` ("other").
const TRANSACTIONS: &[([&str; 6], &str, &str)] = &[
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n:0\r\n:0\r\n:0\r\n",
        ],
        "ok",
        "",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n-WRONGTYPE Operation against a key holding the wrong kind of value\r\n:0\r\n:0\r\n:0\r\n",
        ],
        "kombu",
        "Command # 1 (LLEN pre:engineer_talk) of pipeline caused error: WRONGTYPE Operation against a key holding the \
         wrong kind of value",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n:0\r\n-WRONGTYPE Operation\r\n:0\r\n",
        ],
        "kombu",
        "Command # 3 (LLEN pre:engineer_talk\u{6}\u{16}6) of pipeline caused error: WRONGTYPE Operation",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "-ERR unknown command 'LLEN'",
            "+QUEUED",
            "+QUEUED",
            "-EXECABORT Transaction discarded because of previous errors.",
        ],
        "kombu",
        "Command # 2 (LLEN pre:engineer_talk\u{6}\u{16}3) of pipeline caused error: unknown command 'LLEN'",
    ),
    (
        [
            "-ERR MULTI calls can not be nested",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n:0\r\n:0\r\n:0\r\n",
        ],
        "kombu",
        "Wrong number of response items from pipeline execution",
    ),
    (
        [
            "-ERR MULTI calls can not be nested",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "-EXECABORT Transaction discarded because of previous errors.",
        ],
        "kombu",
        "MULTI calls can not be nested",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "-EXECABORT Transaction discarded because of previous errors.",
        ],
        "kombu",
        "Transaction discarded because of previous errors.",
    ),
    (
        ["+OK", "+QUEUED", "+QUEUED", "+QUEUED", "+QUEUED", "*-1"],
        "other",
        "WatchError: Watched variable changed.",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n-LOADING Redis is loading the dataset in memory\r\n:0\r\n:0\r\n",
        ],
        "kombu",
        "Redis is loading the dataset in memory",
    ),
    (
        [
            "-LOADING Redis is loading the dataset in memory",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n:0\r\n:0\r\n:0\r\n",
        ],
        "kombu",
        "Redis is loading the dataset in memory",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "-ERR EXEC without MULTI",
        ],
        "kombu",
        "EXEC without MULTI",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*3\r\n:0\r\n:0\r\n:0\r\n",
        ],
        "kombu",
        "Wrong number of response items from pipeline execution",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n:0\r\n:0\r\n-READONLY You can't write against a read only replica.\r\n",
        ],
        "kombu",
        "Command # 4 (LLEN pre:engineer_talk\u{6}\u{16}9) of pipeline caused error: You can't write against a read \
         only replica.",
    ),
    (
        [
            "+OK",
            "-NOAUTH Authentication required.",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n:0\r\n:0\r\n:0\r\n",
        ],
        "kombu",
        "Authentication required.",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "-WRONGTYPE x",
            "-ERR y",
            "-EXECABORT Transaction discarded.",
        ],
        "kombu",
        "Command # 3 (LLEN pre:engineer_talk\u{6}\u{16}6) of pipeline caused error: WRONGTYPE x",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n:0\r\n-ERR first\r\n-OOM second\r\n:0\r\n",
        ],
        "kombu",
        "Command # 2 (LLEN pre:engineer_talk\u{6}\u{16}3) of pipeline caused error: first",
    ),
    (
        ["+OK", "+QUEUED", "+QUEUED", "+QUEUED", "+QUEUED", "+OK"],
        "kombu",
        "Wrong number of response items from pipeline execution",
    ),
    (
        [
            "+OK",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "+QUEUED",
            "*4\r\n$1\r\nx\r\n*0\r\n:0\r\n:0\r\n",
        ],
        "ok",
        "",
    ),
];

#[test]
fn the_declare_transaction_fails_as_redis_py_fails_it() {
    let keys = priority_keys("pre:", "engineer_talk");
    for (raw, kind, text) in TRANSACTIONS {
        let replies: Vec<Reply> = raw.iter().map(|r| reply(r)).collect();
        let want = match *kind {
            "ok" => Ok(()),
            "kombu" => Err(Fault::Kombu((*text).to_owned())),
            _ => Err(Fault::Other((*text).to_owned())),
        };
        assert_eq!(transaction(&keys, &replies), want, "{raw:?}");
    }
}

#[test]
fn the_waits_are_kombus() {
    // [round(x * 1000) for x in islice(fxrange(0, 1 + 0, 0.2, repeatlast=True), 3)]
    assert_eq!(RECONNECT_WAITS_MS, [0, 200, 400]);
    // list(islice(fxrange(2, 30 + 2, 2, repeatlast=True), 20))
    let python = [
        2.0, 4.0, 6.0, 8.0, 10.0, 12.0, 14.0, 16.0, 18.0, 20.0, 22.0, 24.0, 26.0, 28.0, 30.0, 32.0,
        32.0, 32.0, 32.0, 32.0,
    ];
    for (n, want) in (0u64..).zip(python) {
        assert_eq!(connect_wait(n).as_secs_f64(), want);
    }
}

/// `format_error_message(host_error, OSError(n, os.strerror(n)))` and the read/write texts of redis-py's `Connection`.
#[test]
fn socket_errors_read_as_redis_py_words_them() {
    let host = "cache.example.com:6379";
    let raw = |n| io::Error::from_raw_os_error(n);
    let cases = [
        (
            raw(111),
            Phase::Connect,
            "Error 111 connecting to cache.example.com:6379. Connection refused.",
        ),
        (
            raw(113),
            Phase::Connect,
            "Error 113 connecting to cache.example.com:6379. No route to host.",
        ),
        (
            raw(101),
            Phase::Connect,
            "Error 101 connecting to cache.example.com:6379. Network is unreachable.",
        ),
        (
            raw(110),
            Phase::Connect,
            "Error 110 connecting to cache.example.com:6379. Connection timed out.",
        ),
        (
            raw(99),
            Phase::Connect,
            "Error 99 connecting to cache.example.com:6379. Cannot assign requested address.",
        ),
        (
            raw(111),
            Phase::Command,
            "Error 111 connecting to cache.example.com:6379. Connection refused.",
        ),
        (
            raw(104),
            Phase::Command,
            "Error while reading from cache.example.com:6379 : (104, 'Connection reset by peer')",
        ),
        (
            raw(32),
            Phase::Command,
            "Error 32 while writing to socket. Broken pipe.",
        ),
        (
            raw(32),
            Phase::Connect,
            "Error 32 while writing to socket. Broken pipe.",
        ),
        (
            raw(104),
            Phase::Connect,
            "Error while reading from cache.example.com:6379 : (104, 'Connection reset by peer')",
        ),
        (
            io::Error::from(io::ErrorKind::BrokenPipe),
            Phase::Connect,
            "Connection closed by server.",
        ),
        (
            io::Error::other("failed to lookup address information: Name or service not known"),
            Phase::Connect,
            "Error -2 connecting to cache.example.com:6379. Name or service not known.",
        ),
        (
            io::Error::other(
                "failed to lookup address information: Temporary failure in name resolution",
            ),
            Phase::Connect,
            "Error -3 connecting to cache.example.com:6379. Temporary failure in name resolution.",
        ),
        (
            io::Error::from(io::ErrorKind::TimedOut),
            Phase::Connect,
            "Timeout connecting to server",
        ),
        (
            io::Error::from(io::ErrorKind::TimedOut),
            Phase::Command,
            "Timeout reading from cache.example.com:6379",
        ),
        (
            io::Error::from(io::ErrorKind::UnexpectedEof),
            Phase::Command,
            "Connection closed by server.",
        ),
    ];
    for (e, phase, want) in cases {
        assert_eq!(transport_text(&e, phase, host), want, "{e:?}");
    }
}

/// (redis-rs words its own setup's refusals, AUTH's and SELECT's, in its own words: publish.rs's module doc)
#[test]
fn a_server_error_as_redis_rs_returns_it_reads_as_its_reply() {
    let auth = RedisError::from(
        match reply("-WRONGPASS invalid username-password pair or user is disabled.") {
            Reply::ServerError(e) => e,
            _ => panic!("no error reply"),
        },
    );
    assert_eq!(
        fault(&auth, Phase::Connect),
        Fault::Kombu("invalid username-password pair or user is disabled.".into())
    );
    let loading = RedisError::from(
        match reply("-LOADING Redis is loading the dataset in memory") {
            Reply::ServerError(e) => e,
            _ => panic!("no error reply"),
        },
    );
    assert_eq!(
        fault(&loading, Phase::Connect),
        Fault::Kombu("Redis is loading the dataset in memory".into())
    );
}

#[test]
fn what_is_raised_reads_as_pythons_type_and_text() {
    assert_eq!(
        Fault::Kombu("You can't write against a read only replica.".into()).raised(),
        "OperationalError: You can't write against a read only replica."
    );
    assert_eq!(
        Fault::Other("WatchError: Watched variable changed.".into()).raised(),
        "WatchError: Watched variable changed."
    );
}

#[test]
fn the_priority_keys_are_kombus() {
    // [ch._q_for_pri("engineer_talk", p) for p in ch.priority_steps], prefixed as PrefixedStrictRedis prefixes LLEN
    assert_eq!(
        priority_keys("pre:", "engineer_talk"),
        [
            "pre:engineer_talk",
            "pre:engineer_talk\u{6}\u{16}3",
            "pre:engineer_talk\u{6}\u{16}6",
            "pre:engineer_talk\u{6}\u{16}9"
        ]
    );
}

/// PUBLISH_COUNT publishes as rust/tools/check_queue.sh's Python makes them
/// (`study_worker_turn.apply_async(kwargs={"study_id": "st_1", "build": i, "attempt": 1}, task_id=f"study-st_1-b{i}")`)
/// against REDIS_URL (the check's scripted Redis), each outcome a JSON line in PUBLISH_OUT: `{"ok", "text", "s"}`.
#[tokio::test]
#[ignore = "needs the scripted Redis rust/tools/check_queue.sh starts"]
async fn publishes_for_check() {
    use serde_json::{Map, json};
    let count: i64 = std::env::var("PUBLISH_COUNT")
        .expect("PUBLISH_COUNT")
        .parse()
        .expect("a count");
    let mut out = String::new();
    for i in 0..count {
        let mut kwargs = Map::new();
        kwargs.insert("study_id".into(), json!("st_1"));
        kwargs.insert("build".into(), json!(i));
        kwargs.insert("attempt".into(), json!(1));
        let started = Instant::now();
        let got = crate::queue::apply_async(crate::queue::Send {
            task: "worker.tasks.study_worker_turn",
            args: vec![],
            kwargs,
            task_id: Some(format!("study-st_1-b{i}")),
            soft_time_limit: None,
            time_limit: None,
            countdown: None,
        })
        .await;
        let s = (started.elapsed().as_secs_f64() * 100.0).round() / 100.0;
        let line = match got {
            Ok(_) => json!({"ok": true, "s": s}),
            Err(text) => json!({"ok": false, "text": text, "s": s}),
        };
        out.push_str(&line.to_string());
        out.push('\n');
    }
    std::fs::write(std::env::var("PUBLISH_OUT").expect("PUBLISH_OUT"), out).expect("written");
}
