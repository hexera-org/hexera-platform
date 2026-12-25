#!/usr/bin/env bash
# queue.rs against Celery itself: for random sends (the tasks queue.rs's callers send - run_simulation with the run
# contract's header, engineer_talk, study_build_view, study_worker_turn - and others, with kwargs of every JSON shape:
# text past ASCII, quotes, backslashes, values nested past saferepr's three levels, texts past its 1024 characters,
# floats such as 1e+16 and -0.0; MARKED (0.25) of the plain values one a stored document holds and serde cannot - an int
# past 64 bits, NaN or an infinity, a text holding half of a surrogate pair, a dict that reads like one of the store's
# markers - or a list or text saferepr cuts, which queue.rs takes as the app reads stored JSON (`loads_for_ports`);
# positional tuples of none, one and several values; time limits given or the task's own, which a caller of queue.rs
# gives; a countdown or none, its eta's time aside), the
# message `queue::message_with` writes (rust/app's ignored test `messages_for_check`) and the message Python's own
# `task.apply_async(...)` writes to the Redis transport (celery 5.4, kombu 5.4, read back raw) must be the same bytes,
# the process's own marks aside (`origin`: pid and host; `reply_to`: Celery's per-thread id; `delivery_tag`). The body
# is compared decoded and as its base64 both. Python publishes under its own key prefix, removed afterwards. Needs the
# recording stack's Redis. COUNT (2000) and SEED (11) shape the run. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; set +a
SENDS="$LOGS/queue-sends.jsonl" OUT="$LOGS/queue-rust.jsonl"
export ROOT SENDS OUT
cd "$ROOT"

"$ROOT/.venv/bin/python" -I - <<'EOF'
import json, os, random, sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import meshpipeline.adapters.pipeline_execution.celery  # noqa: F401 - registers the worker tasks
from meshpipeline.adapters.pipeline_execution.celery_app import celery_app
r = random.Random(int(os.environ.get("SEED", "11")))
WORDS = ["a", "", "it's", "two words here", "back\\slash", "line\nbreak", "é ü", "Wärmetauscher ✓", "x" * 40,
         'quote"d', "tab\there", "'", "  ", "日本語 テキスト", "\u0661\u0662", "emoji \U0001F600", "nul\x00here"]
#: values a stored document holds that serde cannot (rust/app/src/stored_json.rs reads them into markers): ints past 64
#: bits, NaN and the infinities, texts holding half of a surrogate pair, dicts of the document's own that read like a
#: marker; and lists and texts saferepr cuts. MARKED (0.25) of the plain values are one of these.
HALVES = ["\udc80", "\ud83d", "\ude00", "\udcff", "\ud800", "\udfff"]
MARKER_LIKE = [{"$int": "1"}, {"$int": {"k": "v"}}, {"$utf16": [104, 105]}, {"$num": "NaN"}, {"$num": "x"},
               {"$object": {"a": 1}}, {"$codepoints": [104]}, {"$tuple": [1, 2]}, {"$set": [1]}, {"$float": "1.0"},
               {"$dict": [[1, 2]]}, {"$bytes": [1]}, {"$repr": "X", "text": "X()"}, {"$object": "Foo", "attrs": {}}]
HIT = [0]
def marked():
    HIT[0] += 1
    p = r.random()
    if p < 0.25:
        return r.choice([12345678901234567890123, -98765432109876543210, 2**63, 2**64 + 7, -2**63 - 1, 10**40,
                         int("9" * r.randint(19, 200))])
    if p < 0.35:
        return r.choice([float("nan"), float("inf"), float("-inf")])
    if p < 0.6:
        w = r.choice(WORDS) * r.randint(1, 3)
        at = r.randint(0, len(w))
        return w[:at] + r.choice(HALVES) + w[at:] + ("tail " * r.randint(0, 250) if r.random() < 0.3 else "")
    if p < 0.8:
        return r.choice(MARKER_LIKE)
    if p < 0.9:
        return list(range(r.randint(100, 400)))
    return " ".join(r.choice(WORDS) for _ in range(r.randint(100, 300)))
def val(d):
    p = r.random()
    if p < float(os.environ.get("MARKED", "0.25")) * 0.45:
        return marked()
    if d > 5 or p < 0.45:
        return r.choice([None, True, False, 0, -1, 2.5, 1e-05, 1e16, -0.0, 0.001, r.randint(-10**6, 10**6),
                         r.random() * 1000, 2**62, r.choice(WORDS), r.choice(WORDS) * r.randint(1, 80)])
    if p < 0.7:
        return [val(d + 1) for _ in range(r.randint(0, 5))]
    return {r.choice(WORDS) + str(i): val(d + 1) for i in range(r.randint(0, 6))}
TASKS = ["worker.tasks.run_simulation", "worker.tasks.engineer_talk", "worker.tasks.study_build_view",
         "worker.tasks.study_worker_turn", "worker.tasks.measure_walls", "worker.tasks.scout_geometry"]
with open(os.environ["SENDS"], "w") as out:
    for i in range(int(os.environ.get("COUNT", "2000"))):
        task = r.choice(TASKS)
        hit = HIT[0]
        kwargs = {f"k{j}": val(1) for j in range(r.randint(0, 6))}
        if task == "worker.tasks.study_build_view" and r.random() < 0.5:
            kwargs = {"study_id": f"st_{r.randint(1, 99)}", "build": r.randint(1, 40)}
        args = [val(2) for _ in range(r.choice([0, 0, 0, 1, 2, 3]))]
        send = {"task": task, "args": args, "kwargs": kwargs,
                "task_id": r.choice([f"t-{i}", f"study-view-st_1-b{i}-abc123", f"0a10b000-0000-4000-8000-{i:012d}"]),
                "time_limit": r.choice([None, 90000, 120]), "soft_time_limit": r.choice([None, 86400, 60]),
                "countdown": r.choice([None, None, 0, 30]),
                "headers": [["hexera_contract", "5e5b35ff5a9c"]] if task == "worker.tasks.run_simulation" else []}
        # (a limit not given is the task's own, as apply_async takes it: queue.rs's caller gives it)
        own = celery_app.tasks[task]
        send["rust_time_limit"] = own.time_limit if send["time_limit"] is None else send["time_limit"]
        send["rust_soft_time_limit"] = own.soft_time_limit if send["soft_time_limit"] is None else send["soft_time_limit"]
        send["marked"] = HIT[0] != hit
        out.write(json.dumps(send) + "\n")
EOF

QUEUE_SENDS="$SENDS" QUEUE_OUT="$OUT" CAP_MEM="${CAP_MEM_BUILD:-3G}" CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" \
  "$ROOT/rust/capped.sh" cargo test -q --manifest-path "$ROOT/rust/app/Cargo.toml" --bin run_api \
  -- --ignored --exact queue::tests::messages_for_check >"$LOGS/queue-test.log" 2>&1 \
  || { cat "$LOGS/queue-test.log"; exit 1; }

MESSAGES=0
REDIS_KEY_PREFIX="rust-queue-check:" "$ROOT/.venv/bin/python" -I - <<'EOF' || MESSAGES=1
import base64, json, os, re, sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import redis
import meshpipeline.adapters.pipeline_execution.celery  # noqa: F401 - registers the worker tasks
from meshpipeline.adapters.pipeline_execution.celery_app import celery_app
PREFIX = os.environ["REDIS_KEY_PREFIX"]
R = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
ROUTES = {"worker.tasks.run_simulation": "simulation_jobs", "worker.tasks.engineer_talk": "engineer_talk",
          "worker.tasks.study_worker_turn": "study_workers"}
MARKS = re.compile(rb'"(origin|reply_to|delivery_tag)": "[^"]*"')
ETA = re.compile(rb'"eta": "([^"]*)"')


def seen(raw):
    raw = MARKS.sub(rb'"\1": "*"', raw)
    raw = ETA.sub(lambda m: b'"eta": "' + re.sub(rb"[0-9]", b"0", m.group(1)) + b'"', raw)  # (its shape, not its time)
    body = re.search(rb'"body": "([A-Za-z0-9+/=]*)"', raw)
    return raw, base64.b64decode(body.group(1)) if body else None


bad = marked_sends = marked_bad = 0
rust = open(os.environ["OUT"], "rb").read().splitlines()
sends = [json.loads(line) for line in open(os.environ["SENDS"])]
assert len(rust) == len(sends), (len(rust), len(sends))
try:
    for i, (send, mine) in enumerate(zip(sends, rust)):
        task = celery_app.tasks[send["task"]]
        task.typing = False  # (positional arguments no task takes: the message is what is compared, never run)
        queue = ROUTES.get(send["task"], "geometry_checks")
        opts = {k: send[k] for k in ("time_limit", "soft_time_limit", "countdown") if send[k] is not None}
        if send["headers"]:
            opts["headers"] = dict(send["headers"])
        task.apply_async(args=tuple(send["args"]), kwargs=send["kwargs"], task_id=send["task_id"], **opts)
        theirs = R.lpop(PREFIX + queue)
        marked_sends += send["marked"]
        if theirs is None or seen(theirs) != seen(mine):
            bad += 1
            marked_bad += send["marked"]
            if bad <= 5:
                print("DIFF", i, json.dumps(send)[:300])
                print("  python", seen(theirs) if theirs else None)
                print("  rust  ", seen(mine))
finally:
    for k in R.keys(PREFIX + "*"):
        R.delete(k)
print(f"sends {len(sends)}, differ {bad}; holding a stored marker's value {marked_sends}, of those differ {marked_bad}")
sys.exit(1 if bad else 0)
EOF

# THE PUBLISH WHEN REDIS REFUSES IT (rust/app/src/queue/publish.rs, queue/backend.rs, redis_client/py_conn.rs):
# Celery's own `apply_async` and queue.rs's, each against a scripted Redis on the same free port (started afresh for each
# side), for scenarios of error replies (READONLY, OOM, LOADING, WRONGTYPE at the queue key, a refused binding, a
# transaction refused before EXEC, READONLY for good on the connection that met it), a connection the server closes (at
# a command, or while it sits idle between publishes), a broker that refuses new connections for a while (its open
# connections kept) or restarts (every connection dropped, then new ones refused for 4 s or 25 s: Celery's result
# backend reconnects for about 19 s before the broker is tried), a refused AUTH or SELECT, a server that closes the
# socket at the set-up's health PING (once, or always: `RecursionError`), refuses it or answers it with what is not
# RESP (`InvalidResponse`), an integer reply that is not one (`ValueError`), and TLS that fails (a plain
# server, a self-signed certificate, a certificate from a CA nobody trusts); the first publish of each side makes its
# connections, as a fresh process does. Compared: each publish's outcome (`OperationalError: ...` as Python's callers
# write `f"{type(exc).__name__}: {exc}"`, `RecursionError: ...`, or success), its duration within PUBLISH_SLACK seconds,
# and every command the server saw, in order (the connection set-ups' PING/AUTH/CLIENT SETINFO/SELECT, the result
# backend's SUBSCRIBE, MGET and UNSUBSCRIBE, the broker's PING, MULTI/LLEN/EXEC, SADD, LPUSH): an LPUSH by its key alone
# (the message's own marks differ), the keys of an MGET or a SUBSCRIBE of several as a set (a Python set orders them by
# hash), and a run of more than 20 identical commands as one (the recursion's depth follows the caller's stack).
mkdir -p "$LOGS/queue-tls"
( cd "$LOGS/queue-tls"
  openssl req -x509 -newkey rsa:2048 -nodes -keyout self.key -out self.crt -days 2 -subj "/CN=self" \
    -addext "subjectAltName=IP:127.0.0.1" 2>/dev/null
  openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -days 2 -subj "/CN=check CA" 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -keyout good.key -out good.csr -subj "/CN=redis-good" 2>/dev/null
  printf 'subjectAltName=IP:127.0.0.1\nbasicConstraints=CA:FALSE\nextendedKeyUsage=serverAuth\n' > good.ext
  openssl x509 -req -in good.csr -CA ca.crt -CAkey ca.key -CAcreateserial -out good.crt -days 2 -extfile good.ext \
    2>/dev/null ) || { echo "openssl failed" >&2; exit 1; }
cat >"$LOGS/queue-fake-redis.py" <<'EOF'
"""A scripted RESP2 server: answers each command from a rule list and logs every connection and command.

usage: fake_redis.py PORT RULES_JSON LOG [CERT KEY]
With CERT and KEY it serves TLS only. A plain server answers a TLS ClientHello as Redis does a line it cannot read
(`-ERR Protocol error`, then the connection closed).
RULES_JSON maps a command name to a list of replies, one per occurrence (counted over every connection), or to one
reply for every occurrence; past a list's end the command's default answer stands. A reply is raw RESP ("-READONLY
...", ":1", "+OK"), "close" (the connection closed, nothing answered), "then-close REPLY" (REPLY sent, then the
connection closed), "down SECONDS REPLY" (REPLY sent, then new connections refused for SECONDS, the open ones kept),
"restart AFTER SECONDS REPLY" (REPLY sent; AFTER seconds later every connection closed and new ones refused for
SECONDS, as a Redis that restarts), "now REPLY" (inside MULTI: answered at once, as an error a command is refused with
before EXEC; else a queued command's reply is its element of EXEC's) or "sticky REPLY" (REPLY on that connection to that
command from then on). Defaults: PING +PONG, SADD/LPUSH/LLEN :1, MGET an array of nils, SUBSCRIBE a subscription
reply, else +OK.
The log has one JSON line per event: {"t": seconds since start, "c": connection number, "e": "open"|"close"|command,
"k": first argument, "a": every argument (each cut to 60 characters)}.
"""
import asyncio
import json
import ssl
import sys
import time

PORT, RULES, LOG = int(sys.argv[1]), json.loads(sys.argv[2]), sys.argv[3]
TLS = None
if len(sys.argv) > 5:
    TLS = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    TLS.load_cert_chain(sys.argv[4], sys.argv[5])
START = time.monotonic()
SEEN: dict[str, int] = {}
CONNS = [0]
OPEN = set()
log = open(LOG, "w", buffering=1)


def note(c, e, k=None, a=None):
    log.write(json.dumps({"t": round(time.monotonic() - START, 3), "c": c, "e": e, "k": k, "a": a}) + "\n")


def default(cmd, args):
    if cmd == "PING":
        return b"+PONG\r\n"
    if cmd in ("SADD", "LPUSH", "LLEN"):
        return b":1\r\n"
    if cmd == "MGET":
        return b"*%d\r\n" % (len(args) - 1) + b"$-1\r\n" * (len(args) - 1)
    if cmd in ("SUBSCRIBE", "PSUBSCRIBE", "UNSUBSCRIBE"):
        out = b""
        for i, ch in enumerate(args[1:], 1):
            out += b"*3\r\n$%d\r\n%s\r\n$%d\r\n%s\r\n:%d\r\n" % (len(cmd), cmd.lower().encode(), len(ch), ch, i)
        return out
    return b"+OK\r\n"


async def read_command(reader):
    line = await reader.readline()
    if not line:
        return None
    if not line.startswith(b"*"):
        return line.split()
    n = int(line[1:])
    args = []
    for _ in range(n):
        size = int((await reader.readline())[1:])
        args.append((await reader.readexactly(size + 2))[:-2])
    return args


async def serve(reader, writer):
    CONNS[0] += 1
    c = CONNS[0]
    note(c, "open")
    OPEN.add(writer)
    queued = None  # the replies a MULTI holds until EXEC
    sticky = {}  # this connection's own answer to a command, for good
    try:
        if TLS is None:
            first = await reader.read(1)
            if first == b"\x16":  # a TLS ClientHello on a plain port
                note(c, "tls-hello")
                writer.write(b"-ERR Protocol error: invalid multibulk length\r\n")
                await writer.drain()
                raise ConnectionError
            pushed = first
        else:
            pushed = b""
        while True:
            if pushed:
                rest = await reader.readline()
                line, pushed = pushed + rest, b""
                args = await read_command_from(line, reader)
            else:
                args = await read_command(reader)
            if args is None:
                break
            cmd = args[0].decode().upper()
            words = [a.decode("utf-8", "replace")[:60] for a in args[1:]]
            note(c, cmd, words[0][:80] if words else None, words)
            SEEN[cmd] = SEEN.get(cmd, 0) + 1
            rules = RULES.get(cmd, [])
            if isinstance(rules, str):
                reply = rules
            else:
                reply = rules[SEEN[cmd] - 1] if SEEN[cmd] <= len(rules) else None
            if cmd in sticky:
                reply = sticky[cmd]
            elif reply is not None and reply.startswith("sticky "):
                reply = sticky[cmd] = reply[7:]
            if reply == "close":
                break
            then_close = reply is not None and reply.startswith("then-close ")
            if then_close:
                reply = reply[11:]
            if reply is not None and reply.startswith("down "):
                # answer, then refuse every new connection for a while (the listener closed, opened again after)
                _, secs, reply = reply.split(" ", 2)
                asyncio.get_running_loop().create_task(down(0, float(secs), False))
            if reply is not None and reply.startswith("restart "):
                _, after, secs, reply = reply.split(" ", 3)
                asyncio.get_running_loop().create_task(down(float(after), float(secs), True))
            now = reply is not None and reply.startswith("now ")
            if now:
                reply = reply[4:]
            out = default(cmd, args) if reply is None else reply.encode() + b"\r\n"
            if cmd == "MULTI" and reply is None:
                queued = []
            elif cmd == "EXEC":
                if reply is None and queued is not None:
                    out = b"*%d\r\n" % len(queued) + b"".join(queued)
                queued = None
            elif queued is not None and not now:
                queued.append(out)
                out = b"+QUEUED\r\n"
            writer.write(out)
            await writer.drain()
            if then_close:
                break
    except (ConnectionError, asyncio.IncompleteReadError, ssl.SSLError, OSError):
        pass
    OPEN.discard(writer)
    note(c, "close")
    writer.close()


async def read_command_from(line, reader):
    """read_command, its first line already read."""
    if not line:
        return None
    if not line.startswith(b"*"):
        return line.split()
    n = int(line[1:])
    args = []
    for _ in range(n):
        size = int((await reader.readline())[1:])
        args.append((await reader.readexactly(size + 2))[:-2])
    return args


SERVER = [None]


async def down(after, secs, every):
    await asyncio.sleep(after)
    SERVER[0].close()
    if every:
        for w in list(OPEN):
            w.close()
    note(0, "down", str(secs))
    await asyncio.sleep(secs)
    SERVER[0] = await asyncio.start_server(serve, "127.0.0.1", PORT, reuse_address=True, ssl=TLS)
    note(0, "up")


async def main():
    SERVER[0] = await asyncio.start_server(serve, "127.0.0.1", PORT, reuse_address=True, ssl=TLS)
    await asyncio.Event().wait()


asyncio.run(main())
EOF
cat >"$LOGS/queue-py-publish.py" <<'EOF'
"""Celery's own apply_async against REDIS_URL, N times (argv) PUBLISH_GAP seconds apart, each outcome one JSON line
{"ok", "text", "s"}."""
import json
import os
import sys
import time

sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import meshpipeline.adapters.pipeline_execution.celery  # noqa: F401,E402 - registers the worker tasks
from meshpipeline.adapters.pipeline_execution.celery_app import celery_app  # noqa: E402

task = celery_app.tasks["worker.tasks.study_worker_turn"]
celery_app.backend, celery_app.amqp.producer_pool  # (built before the first timed publish; neither connects)
gap = float(os.environ.get("PUBLISH_GAP", "0"))
for i in range(int(sys.argv[1])):
    if i and gap:
        time.sleep(gap)
    t = time.monotonic()
    try:
        # (the AsyncResult dropped at once, as the API's callers drop it: its __del__ unsubscribes)
        task.apply_async(kwargs={"study_id": "st_1", "build": i, "attempt": 1}, task_id=f"study-st_1-b{i}")
        out = {"ok": True}
    except Exception as exc:  # noqa: BLE001 - what the API's callers catch and write
        out = {"ok": False, "text": f"{type(exc).__name__}: {exc}"}
    out["s"] = round(time.monotonic() - t, 2)
    print(json.dumps(out), flush=True)
EOF

PUBLISHES=0
export LOGS
"$ROOT/.venv/bin/python" -I - <<'EOF' || PUBLISHES=1
import itertools, json, os, socket, subprocess, sys, time
ROOT, LOGS = os.environ["ROOT"], os.environ["LOGS"]
SLACK = float(os.environ.get("PUBLISH_SLACK", "0.3"))
ONLY = os.environ.get("PUBLISH_ONLY", "")
R = "-READONLY You can't write against a read only replica."
W = "-WRONGTYPE Operation against a key holding the wrong kind of value"
L = "-LOADING Redis is loading the dataset in memory"
OOM = "-OOM command not allowed when used memory > 'maxmemory'."
ABORT = "-EXECABORT Transaction discarded because of previous errors."
OK4 = [":0"] * 4
PW = "redis://:s3cret@127.0.0.1:{port}/0"
TLS = f"rediss://127.0.0.1:{{port}}/0?ssl_cert_reqs=required"
# name, the server's rules (each command's replies by occurrence, counted over all connections), publishes, options
# (url: REDIS_URL with {port}; gap: seconds between publishes; tls: the server's certificate; slack: its own)
SCENARIOS = [
    ("plain", {}, 2, {}),
    ("readonly every time", {"LPUSH": [":1"] + [R] * 6}, 3, {}),
    ("readonly once", {"LPUSH": [":1", R]}, 2, {}),
    ("oom", {"LPUSH": [":1"] + [OOM] * 4}, 2, {}),
    ("loading once", {"LPUSH": [":1", L]}, 2, {}),
    ("wrongtype at the queue key", {"LPUSH": [":1", W, W], "LLEN": OK4 + [W, ":0", ":0", ":0"]}, 2, {}),
    ("the binding refused", {"SADD": ["-ERR boom"] * 8}, 2, {}),
    ("a queued command refused", {"LPUSH": [":1", R], "LLEN": OK4 + ["now -ERR unknown command 'LLEN'"],
                                  "EXEC": [None, ABORT]}, 2, {}),
    ("closed every time", {"LPUSH": [":1", "close", "close"]}, 3, {"gap": 0.3}),
    ("closed while idle", {"LPUSH": [":1", "then-close :1"]}, 3, {"gap": 0.3}),
    ("readonly for good on one connection", {"LPUSH": [":1", "sticky " + R]}, 4, {}),
    ("broker away 0.5 s", {"LPUSH": [":1", "down 0.5 " + R]}, 2, {}),
    ("broker away 3 s", {"LPUSH": [":1", "down 3 " + R]}, 3, {}),
    ("broker away 4 s", {"LPUSH": ["restart 0.2 4 :1"]}, 3, {"gap": 0.5}),
    # (the slack of a run of about 19 s of waits on a loaded machine)
    ("broker away 25 s", {"LPUSH": ["restart 0.2 25 :1"]}, 4, {"gap": 0.5, "slack": 1}),
    ("password", {}, 2, {"url": "redis://:s3cret@127.0.0.1:{port}/3"}),
    ("auth refused", {"AUTH": "-WRONGPASS invalid username-password pair or user is disabled."}, 1,
     {"url": PW, "slack": 1}),
    ("auth wants one argument", {"AUTH": "-ERR wrong number of arguments for 'auth' command"}, 1,
     {"url": "redis://u:s3cret@127.0.0.1:{port}/0"}),
    ("select refused", {"SELECT": "-ERR DB index is out of range"}, 1, {"url": "redis://127.0.0.1:{port}/3"}),
    ("set-up ping refused", {"PING": ["-ERR not now"]}, 2, {}),
    ("set-up ping closed once", {"PING": ["+PONG", "close"]}, 2, {}),
    ("set-up ping closed always", {"PING": "close"}, 2, {"gap": 0.3}),
    ("not redis at the set-up ping", {"PING": "?HTTP/1.1 400 Bad Request"}, 1, {}),
    ("an integer reply that is not one", {"CLIENT": [":abc"]}, 1, {}),
    # (Python builds an SSLContext and loads the platform's CA store at every connect, about 50 ms each of the 22)
    ("tls to a plain server", {}, 1, {"url": TLS, "slack": 2}),
    ("tls self-signed", {}, 1, {"url": TLS, "tls": "self", "slack": 2}),
    ("tls unknown issuer", {}, 1, {"url": TLS, "tls": "good", "slack": 2}),
]


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def seen(log):
    """Every command the server saw, as compared."""
    words = []
    for line in open(log):
        e = json.loads(line)
        if e["e"] in ("open", "close", "down", "up"):
            continue
        args = e["a"] or []
        if e["e"] == "LPUSH":
            args = args[:1]
        if e["e"] in ("MGET", "SUBSCRIBE") and len(args) > 1:
            args = sorted(args)
        words.append(" ".join([e["e"]] + args))
    out = []
    for word, run in itertools.groupby(words):
        run = len(list(run))
        out.extend([f"{word} x many"] if run > 20 else [word] * run)
    return out


def run(side, port, rules, n, tag, opts):
    log, out = f"{LOGS}/queue-publish-{tag}-{side}.log", f"{LOGS}/queue-publish-{tag}-{side}.jsonl"
    tls = [f"{LOGS}/queue-tls/{opts['tls']}.crt", f"{LOGS}/queue-tls/{opts['tls']}.key"] if opts.get("tls") else []
    server = subprocess.Popen([sys.executable, "-I", f"{LOGS}/queue-fake-redis.py", str(port), json.dumps(rules), log,
                               *tls])
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            break
        except OSError:
            time.sleep(0.05)
    time.sleep(0.1)
    url = opts.get("url", "redis://127.0.0.1:{port}/0").format(port=port)
    env = dict(os.environ, REDIS_URL=url, REDIS_PASSWORD="", REDIS_TLS="false", REDIS_KEY_PREFIX="rq:",
               PUBLISH_COUNT=str(n), PUBLISH_OUT=out, PUBLISH_GAP=str(opts.get("gap", 0)))
    try:
        if side == "python":
            got = subprocess.run([f"{ROOT}/rust/capped.sh", f"{ROOT}/.venv/bin/python", "-I",
                                  f"{LOGS}/queue-py-publish.py", str(n)], env=dict(env, CAP_MEM="1500M", CAP_CPU="100%"),
                                 capture_output=True, text=True, timeout=600)
            open(out, "w").write(got.stdout)
        else:
            got = subprocess.run([f"{ROOT}/rust/capped.sh", "cargo", "test", "-q", "--manifest-path",
                                  f"{ROOT}/rust/app/Cargo.toml", "--bin", "run_api", "--", "--ignored", "--exact",
                                  "queue::publish::tests::publishes_for_check"],
                                 env=dict(env, CAP_MEM=os.environ.get("CAP_MEM_BUILD", "3G")),
                                 capture_output=True, text=True, timeout=900)
        if got.returncode:
            print(f"{side} failed:", got.stdout[-2000:], got.stderr[-2000:])
    finally:
        time.sleep(0.3)
        server.terminate()
        server.wait()
    outcomes = [json.loads(line) for line in open(out)] if os.path.exists(out) else []
    return outcomes, seen(log)


bad = failed = 0
picked = [s for s in SCENARIOS if not ONLY or ONLY in s[0]]
for i, (name, rules, n, opts) in enumerate(picked):
    port = free_port()
    py, py_cmds = run("python", port, rules, n, i, opts)
    rs, rs_cmds = run("rust", port, rules, n, i, opts)
    same = len(py) == len(rs) == n and py_cmds == rs_cmds and all(
        a["ok"] == b["ok"] and a.get("text") == b.get("text") and abs(a["s"] - b["s"]) <= opts.get("slack", SLACK)
        for a, b in zip(py, rs))
    failed += sum(not a["ok"] for a in py)
    if not same:
        bad += 1
        print("DIFF", name)
        print("  python", py)
        print("  rust  ", rs)
        if py_cmds != rs_cmds:
            import difflib
            for d in list(difflib.unified_diff(py_cmds, rs_cmds, "python", "rust", lineterm="", n=2))[:60]:
                print("   ", d[:160])
    else:
        print(f"same: {name}: " + "; ".join(a.get("text") or f"ok ({a['s']} s)" for a in py)
              + f" [{len(py_cmds)} commands]")
print(f"publish scenarios {len(picked)}, differ {bad}; failed publishes compared {failed}")
sys.exit(1 if bad else 0)
EOF
exit $((MESSAGES | PUBLISHES))
