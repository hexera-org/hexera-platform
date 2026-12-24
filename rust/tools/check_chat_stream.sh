#!/usr/bin/env bash
# The chat stream through the front door: `WS /api/v1/ws/chat/{session_id}/stream` (api/v1/ws.chat_stream, Rust:
# units/chat_push_frame.rs). Each round opens the same socket on the Python API alone and on the Rust front door at the
# same time - each with its own ticket (a fresh one, an expired one, a used one, another conversation's, another
# owner's or another organisation's, a job's, a hand-made or malformed one) for a session id (owned, upper case, not
# version 4, malformed) - then publishes one random sequence on `chat:<sid>:live` that both hear: the page's real
# payloads, odd JSON (NaN, long ints, the digit limit, nesting around the recursion limit, marker-shaped dicts, half
# surrogates), no JSON, no UTF-8; with silences past the 5 s poll, client messages, and client closes in between.
# Every frame, close code and reason, and every refusal (status and body) must be the same. Then raw clients: the
# keepalive (no pong: 1011 after 40 s; a pong: none), the 32-message queue, a text that is no UTF-8, an unmasked frame,
# a message over 16 MiB, and handshakes websockets refuses (left to Python: must be the same answer too; a header byte
# past 0x7F: dropped with no answer by both). Last, both
# servers again with a 7 s session cap: the 1012 `resume`. Needs the recording stack up (rust/HANDOFF.md).
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
# the two servers' ports (PY_PORT / RS_PORT to move them off a pair another run still holds)
export PY_PORT="${PY_PORT:-18100}" RS_PORT="${RS_PORT:-18200}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export FALLBACKS="$LOGS/chat-stream-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
cd "$ROOT"
"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
# another owner's conversation and one of the recorder's in another organisation (made up)
docker exec -i hexera-record-postgres-1 psql -q -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline >/dev/null <<'SQL'
INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, purpose, domain,
                           created_at, updated_at) VALUES
  ('0a5e0000-0000-4000-8000-0000000000e1', 'stranger-user', '0a000000-0000-4000-8000-000000000001', '[]', '[]', false,
   'structural', '', '2026-03-01 10:00:00+00', '2026-03-01 10:00:00+00'),
  ('0a5e0000-0000-4000-8000-0000000000e2', 'recorder-user', '0b000000-0000-4000-8000-000000000001', '[]', '[]', false,
   'structural', '', '2026-03-01 10:00:00+00', '2026-03-01 10:00:00+00');
SQL
# run_api.sh reads the env file again: the session cap of a phase goes into a copy both servers are given
PHASE_ENV="$(mktemp -p "$LOGS" chat-stream-env.XXXX)"
PY="" RS=""
# each server in a session of its own (run_api starts the Python original in a process group of its own, in the same
# session), so stopping a phase takes every process it started, also after a crash
start() {
  { grep -v '^WS_MAX_SESSION_SECONDS=' "$ENV_FILE"; echo "WS_MAX_SESSION_SECONDS=$1"; } > "$PHASE_ENV"
  HEXERA_RECORD_ENV="$PHASE_ENV" WS_MAX_SESSION_SECONDS="$1" setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >>"$LOGS/cs-python.log" 2>&1 & PY=$!
  HEXERA_RECORD_ENV="$PHASE_ENV" WS_MAX_SESSION_SECONDS="$1" RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" \
    setsid "$ROOT/rust/app/target/debug/run_api" >>"$LOGS/cs-rust.log" 2>&1 & RS=$!
  wait_ready http://127.0.0.1:$PY_PORT/health; wait_ready http://127.0.0.1:$RS_PORT/health
}
# uvicorn's graceful stop waits for every socket handler, and Python keeps one its client left until a send fails:
# SIGTERM (run_api stops its original), 10 s, then every process of both sessions is killed
stop() {
  [ -n "$PY$RS" ] || return 0
  kill $PY $RS 2>/dev/null || true
  for _ in $(seq 1 10); do kill -0 $PY 2>/dev/null || kill -0 $RS 2>/dev/null || break; sleep 1; done
  for sid in $PY $RS; do pkill -9 -s "$sid" 2>/dev/null || true; done
  wait $PY $RS 2>/dev/null || true
  PY="" RS=""
}
trap 'stop; rm -f "$PHASE_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
: > "$LOGS/cs-python.log"; : > "$LOGS/cs-rust.log"
HARNESS="$LOGS/chat-stream-harness.py"
cat > "$HARNESS" <<'EOF'
import asyncio, base64, json, os, random, struct, sys, time, urllib.error, urllib.parse, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
PYP, RSP = int(os.environ["PY_PORT"]), int(os.environ["RS_PORT"])
sys.path.insert(0, os.environ["SRC"])
import redis
import websockets
red = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
P = os.environ.get("REDIS_KEY_PREFIX", "")
PHASE = sys.argv[1]
r = random.Random(int(os.environ.get("SEED", "23")) + (0 if PHASE == "main" else 1))
S = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3)]
OTHER_OWNER, OTHER_ORG = "0a5e0000-0000-4000-8000-0000000000e1", "0a5e0000-0000-4000-8000-0000000000e2"
JOB = "0a10b000-0000-4000-8000-000000000004"
FIELDS = ["key", "status", "doing", "unasked", "text", "plan", "lines", "thought_s", "show", "card", "study", "worker",
          "study_id", "live_card"]
bad, sockets, frames, tally, left_expected = 0, 0, 0, {}, set()


def count(k, n=1):
    tally[k] = tally.get(k, 0) + n


def issue(port, path, body, user="recorder-user"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                 headers={"X-User-Id": user, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req) as res:
            return res.status, json.load(res)["ticket"]
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()


def ticket_for(port, how, sid):
    """(the ticket text, what issuing it answered): the issuing answers are compared too."""
    if how == "fresh":
        return issue(port, "/api/v1/ws/chat-ticket", {"session_id": sid})
    if how == "other-conversation":
        return issue(port, "/api/v1/ws/chat-ticket", {"session_id": S[1] if sid == S[0] else S[0]})
    if how == "other-owner":
        return issue(port, "/api/v1/ws/chat-ticket", {"session_id": OTHER_OWNER})
    if how == "strangers-own":
        return issue(port, "/api/v1/ws/chat-ticket", {"session_id": OTHER_OWNER}, user="stranger-user")
    if how == "other-org":
        return issue(port, "/api/v1/ws/chat-ticket", {"session_id": OTHER_ORG})
    if how == "job":
        return issue(port, "/api/v1/ws/ticket", {"job_id": JOB})
    if how in ("expired", "used"):
        status, t = issue(port, "/api/v1/ws/chat-ticket", {"session_id": sid})
        if status == 200 and how == "expired":
            red.pexpire(P + f"wsticket:{t}", 1)
            time.sleep(0.01)
        elif status == 200:
            red.delete(P + f"wsticket:{t}")
        return status, t
    if how == "hand-made":  # what issue_ticket writes, written here: owner, NUL, scope
        t = "hand" + os.urandom(6).hex()
        red.set(P + f"wsticket:{t}", f"anyone\x00chat:{sid}", ex=30)
        return 200, t
    if how == "no-separator":
        t = "nosep" + os.urandom(6).hex()
        red.set(P + f"wsticket:{t}", f"chat:{sid}", ex=30)
        return 200, t
    if how == "upper-scope":
        t = "upper" + os.urandom(6).hex()
        red.set(P + f"wsticket:{t}", f"u\x00chat:{sid.upper()}", ex=30)
        return 200, t
    return 0, {"none": "", "junk": "nope", "long": "a" * 129, "128": "b" * 128, "pct": "%C3%A9%FF", "plus": "a+b",
               "blank-dup": ""}[how]


def push():
    """One message as it comes off the channel: bytes."""
    pick = r.random()
    if pick < 0.30:  # the page's own payloads, as contracts/chat_push writes them
        from meshpipeline.contracts.chat_push_payloads import event_payload, live_payload, payload
        kind = r.random()
        if kind < 0.4:
            got = payload(r.choice(["m_01J9", "msg-42", ""]), r.choice(["thinking", "done", "live", "failed"]),
                          r.choice(["", "Building mesh 2\u2026", "Gr\u00f6\u00dfe", "x" * 200]), unasked=r.random() < 0.2)
        elif kind < 0.75:
            got = live_payload("msg-7", {"text": r.choice(["Meshing with set_size", "\U0001f600 \u00e9", ""]),
                                         "plan": "1. look_views", "lines": ["a_b"] * r.randint(0, 15),
                                         "thought_s": r.choice([3.25, 12, float("nan"), "x"])})
        else:
            got = event_payload(r.choice(["view", "card", "study", "worker", "live_card"]),
                                {r.choice(["show", "card", "study", "worker", "study_id", "live_card"]):
                                     {"id": "c1", "revision": r.randint(0, 9), "rows": [[1.5, 2e-7], {"a": None}]},
                                 "key": "m1"})
        return json.dumps(got, default=str).encode()
    if pick < 0.36:
        return r.choice([b"{not json", b"", b" ", b"5", b"[1, 2]", b'"x"', b"null", b'{"key": 1} x', b"{'key': 1}",
                         "\ufeff{}".encode(), b"\x00{}", b'{"key": 1,}', b'{"key": 00}'])
    if pick < 0.40:  # no UTF-8: the listener raises (Python's socket ends with 1000)
        return r.choice([b'{"key": "\xff"}', b'{"key": "\xed\xa0\xbd"}', b"\xc3"])
    if pick < 0.44:  # the digit limit: past 4300 digits json.loads raises a ValueError (ends the socket)
        n = r.choice([4299, 4300, 4301, 6000])
        return ('{"key": ' + r.choice(["", "-"]) + "7" * n + r.choice(["", ".5", "e3"]) + "}").encode()
    if pick < 0.48:  # nesting around the recursion limit (RecursionError ends the socket)
        n = r.choice([200, 201, 5000, 9983, 9984, 9985, 9986, 9987, 9990, 9996, 9997, 10005])
        inner = r.choice([("[" * n, "]" * n), ('{"a": ' * n + "1", "}" * n)])
        return ('{"card": ' + inner[0] + inner[1] + "}").encode()
    if pick < 0.51:
        return json.dumps({"key": "k", "text": "\u00e9" * r.choice([10, 300000])}).encode()  # a big frame
    body = {f: r.choice(["k1", "thinking", "Meshing \u00e9 \ud83d", "\ud83d\ude00", 2.5, 1e16, -0.0, float("nan"),
                         float("inf"), 10 ** 25, None, True, {"a": [1, {"b": "c\n\x7f"}]}, [], {"$int": "x"},
                         {"$utf16": [104]}, {"$object": {"a": 1}}, {"\ud83d": 1}])
            for f in r.sample(FIELDS, r.randint(1, 5))}
    if r.random() < 0.15:
        body[r.choice(["secret_field", "type", "seq", "Key", "key "])] = "x"
    text = json.dumps(body, ensure_ascii=r.random() < 0.7)
    if r.random() < 0.1:  # a repeated key: the first place, the last value
        text = text[:-1] + ', "key": "again"}'
    return text.encode("utf-8", "surrogatepass")


async def side(port, sid, t, script, ready, go, marker):
    seen = []
    url = f"ws://127.0.0.1:{port}/api/v1/ws/chat/{sid}/stream?ticket={t}&probe={marker}"
    try:
        async with websockets.connect(url, open_timeout=10, max_size=None, close_timeout=3) as ws:
            ready.set_result(True)
            await go.wait()
            for step in script:
                if step[0] == "wait":
                    end = time.monotonic() + step[1]
                    while (left := end - time.monotonic()) > 0:
                        try:
                            seen.append(("text", await asyncio.wait_for(ws.recv(), timeout=left)))
                        except TimeoutError:
                            break
                    seen.append("quiet")
                elif step[0] == "say":
                    await ws.send(step[1])
                elif step[0] == "close":
                    await ws.close(step[1], step[2])
                    seen.append(("closed", ws.close_code, ws.close_reason))
                    return seen
    except websockets.ConnectionClosed as e:
        seen.append(("closed", e.rcvd.code if e.rcvd else None, e.rcvd.reason if e.rcvd else None))
    except websockets.InvalidStatus as e:
        seen.append(("refused", e.response.status_code, e.response.body))
    except Exception as e:  # noqa: BLE001 - a handshake answer the client cannot read
        seen.append(("error", type(e).__name__))
    if not ready.done():
        ready.set_result(False)
    return seen


def subscribers(sid):
    return red.pubsub_numsub(f"chat:{sid}:live")[0][1]


async def publisher(sid, pushes, script_gaps, go, readies, before):
    oks = await asyncio.gather(*readies)
    if any(oks):
        # the sockets accepted are subscribed before anything is published (a server subscribes after accepting);
        # `before` counts what was listening already (Python keeps a socket its client left until a send fails)
        for _ in range(60):
            await asyncio.sleep(0.05)
            if subscribers(sid) >= before + sum(oks):
                break
    go.set()
    for i, p in enumerate(pushes):
        red.publish(f"chat:{sid}:live", p)
        if i in script_gaps:
            await asyncio.sleep(script_gaps[i])


async def round_(rnd):
    global bad, sockets, frames
    sid = r.choice(S * 4 + ["0A5E0000-0000-4000-8000-000000000001", "0a5e0000-0000-1000-8000-000000000001",
                            "not-a-uuid", "0a5e0000-0000-4000-8000-00000000000g", OTHER_OWNER])
    how = r.choice(["fresh"] * 10 + ["expired", "used", "other-conversation", "other-owner", "strangers-own",
                                     "other-org", "job", "hand-made", "no-separator", "upper-scope", "none", "junk",
                                     "long", "128", "pct", "plus"])
    pushes = [push() for _ in range(r.randint(0, 9))]
    gaps = {i: r.choice([0, 0, 0, 0.3, 6.0]) for i in range(len(pushes))} if r.random() < 0.15 else {}
    script = []
    if r.random() < 0.2:
        script += [("say", r.choice(["hello", b"\x00\x01", "x" * 1000]))] * r.randint(1, 5)
    script.append(("wait", 1.2 + sum(gaps.values())))
    if r.random() < 0.25:
        script.append(("close", r.choice([1000, 1001, 4000]), r.choice(["", "bye", "\u00e9"])))
    elif r.random() < 0.1:
        script.append(("wait", 6.5))  # silence past the poll
    tickets = [ticket_for(port, how, sid) for port in (PYP, RSP)]
    # an issuing refused answers its error body: sent as the page would send any text, quoted
    tickets = [(st, urllib.parse.quote(t, safe="") if st not in (0, 200) else t) for st, t in tickets]
    if tickets[0][0] != tickets[1][0] or (tickets[0][0] != 200 and tickets[0][1] != tickets[1][1]):
        bad += 1
        print("DIFF ticket", rnd, sid, how, tickets)
    marker = f"r{rnd}"
    await asyncio.sleep(0.2)  # a socket of the last round still unsubscribing
    before = subscribers(sid)
    loop = asyncio.get_running_loop()
    readies = [loop.create_future(), loop.create_future()]
    go = asyncio.Event()
    py, rs, _ = await asyncio.gather(side(PYP, sid, tickets[0][1], script, readies[0], go, marker + "p"),
                                     side(RSP, sid, tickets[1][1], script, readies[1], go, marker + "r"),
                                     publisher(sid, pushes, gaps, go, readies, before))
    sockets += 1
    frames += len(py)
    for f in py:
        count(f[0] if isinstance(f, tuple) else f)
        if isinstance(f, tuple) and f[0] == "closed":
            count(f"close {f[1]}")
    if py != rs:
        bad += 1
        if bad < 10:
            print("DIFF", rnd, sid, how, "\n  python", str(py)[:900], "\n  rust  ", str(rs)[:900])


# ----------------------------------------------------------------------------------------------- raw clients
def frame(opcode, payload, mask=True, rsv=0):
    head = bytes([0x80 | rsv << 4 | opcode])
    n = len(payload)
    m = 0x80 if mask else 0
    head += bytes([m | n]) if n < 126 else bytes([m | 126]) + struct.pack("!H", n) if n < 65536 else \
        bytes([m | 127]) + struct.pack("!Q", n)
    if not mask:
        return head + payload
    k = os.urandom(4)
    return head + k + bytes(b ^ k[i % 4] for i, b in enumerate(payload))


async def raw_open(port, path, key=None, version="13", extra="", http="HTTP/1.1", target=None):
    rd, wr = await asyncio.open_connection("127.0.0.1", port, limit=1 << 26)
    key = key or base64.b64encode(os.urandom(16)).decode()
    target = target.format(port=port) if target else path
    wr.write((f"GET {target} {http}\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
              f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: {version}\r\nOrigin: https://app.example.com\r\n"
              f"{extra}\r\n").encode("latin-1"))
    try:
        head = await rd.readuntil(b"\r\n\r\n")
    except (asyncio.IncompleteReadError, ConnectionResetError) as e:
        # dropped with no answer (uvicorn's websockets reader drops a handshake holding a header byte past 0x7F)
        wr.close()
        return ("no answer", getattr(e, "partial", "reset")), None, None
    status = int(head.split()[1])
    if status != 101:
        lines = [l.split(b":", 1) for l in head.split(b"\r\n")[1:] if b":" in l]
        h = {k.strip().lower().decode(): v.strip().decode("latin-1") for k, v in lines}
        length = int(h.get("content-length", "0"))
        body = await asyncio.wait_for(rd.readexactly(length), 5) if length else b""
        wr.close()
        # what a client reads of a refusal: its status, body, type, whether the connection ends, no CORS header
        shown = {k: h.get(k) for k in ("content-type", "connection", "access-control-allow-origin", "content-length")}
        return ("refused", status, body, shown), None, None
    return None, rd, wr


async def raw_read(rd, wr, seconds, pong=False, keep=False):
    seen, end = [], time.monotonic() + seconds
    try:
        while (left := end - time.monotonic()) > 0:
            b = await asyncio.wait_for(rd.readexactly(2), left)
            n = b[1] & 0x7F
            n = struct.unpack("!H", await rd.readexactly(2))[0] if n == 126 else \
                struct.unpack("!Q", await rd.readexactly(8))[0] if n == 127 else n
            payload = await rd.readexactly(n)
            op = b[0] & 0x0F
            if op == 9:
                seen.append(("ping", len(payload)))
                if pong:
                    wr.write(frame(10, payload))
            elif op == 8:
                code = struct.unpack("!H", payload[:2])[0] if len(payload) >= 2 else None
                seen.append(("close", code, payload[2:].decode("utf-8", "replace")))
                break
            else:
                seen.append(("frame", op, payload))
    except (TimeoutError, asyncio.IncompleteReadError, ConnectionError):
        seen.append("end")
    if not keep:
        wr.close()
    return seen


async def raw_case(port, name, sid):
    status, t = issue(port, "/api/v1/ws/chat-ticket", {"session_id": sid})
    path = f"/api/v1/ws/chat/{sid}/stream?ticket={t}&probe=raw-{name}"
    if name.startswith("handshake-"):
        if name != "handshake-absolute":  # no path Starlette routes: refused here as there
            left_expected.add(f"raw-{name}")
        kind = name.split("-", 1)[1]
        args = {"bad-key": {"key": "short"}, "key-15": {"key": base64.b64encode(b"x" * 15).decode()},
                "version-12": {"version": "12"}, "two-keys": {"extra": "Sec-WebSocket-Key: " +
                                                              base64.b64encode(os.urandom(16)).decode() + "\r\n"},
                "http10": {"http": "HTTP/1.0"},
                "ext-bad": {"extra": "Sec-WebSocket-Extensions: permessage-deflate;\r\n"},
                "ext-space": {"extra": "Sec-WebSocket-Extensions: a b\r\n"},
                "two-connection": {"extra": "Connection: keep-alive\r\n"},
                "latin1": {"extra": "X-Note: caf\xe9 \xff\r\n"}, "latin1-agent": {"extra": "User-Agent: Bj\xf6rn/1.0\r\n"},
                "absolute": {"target": "http://127.0.0.1:{port}" + path}}[kind]
        refused, rd, wr = await raw_open(port, path, **args)
        return [refused] if refused else await raw_read(rd, wr, 3)
    if name == "refused-ticket":
        path = path.replace(f"ticket={t}", "ticket=nope")
    if name == "refused-sid":
        path = path.replace(sid, "not-a-uuid")
    extra = "Sec-WebSocket-Extensions: permessage-deflate; client_max_window_bits\r\n" if name == "offer" else ""
    refused, rd, wr = await raw_open(port, path, extra=extra)
    if refused:
        return [refused]
    if name == "offer":  # a browser's offer: Python compresses (said in the answer), Rust does not; then a push
        await asyncio.sleep(0.5)
        red.publish(f"chat:{sid}:live", json.dumps({"key": "k", "status": "done"}))
        got = await raw_read(rd, wr, 2)
        return [("frame", f[1], b"[compressed or not]") if isinstance(f, tuple) and f[0] == "frame" else f for f in got]
    if name == "no-pong":
        return await raw_read(rd, wr, 47)
    if name == "pong":
        got = await raw_read(rd, wr, 25, pong=True)
        return got
    if name in ("queue", "queue-under"):
        # websockets queues 32 messages the app never reads and reads no frame past the 33rd: not the pong, not
        # the close; under that the close is echoed
        for i in range(40 if name == "queue" else 20):
            wr.write(frame(1, f"m{i}".encode()))
        wr.write(frame(8, struct.pack("!H", 1000)))
        return await raw_read(rd, wr, 47 if name == "queue" else 8, pong=True)
    if name == "pong-then-close":
        got = await raw_read(rd, wr, 21, pong=True, keep=True)
        wr.write(frame(8, struct.pack("!H", 4001) + b"done"))
        return got + await raw_read(rd, wr, 3)
    payload = {"no-utf8": frame(1, b"\xff\xfe"), "unmasked": frame(1, b"hi", mask=False),
               "rsv": frame(1, b"hi", rsv=2), "binary": frame(2, b"\x00" * 10) + frame(1, b"ok"),
               "big": frame(1, b"a" * (17 * 1024 * 1024))}[name]
    wr.write(payload)
    try:
        await asyncio.wait_for(wr.drain(), 10)
    except (ConnectionError, TimeoutError):
        pass
    got = await raw_read(rd, wr, 8)
    if name == "big":
        # Python and Rust both write the 1009 and drop a connection still holding unread bytes: the client reads the
        # close or a reset, whichever comes first (on either side)
        got = ["1009 or reset" if f == ("close", 1009, "") or f == "end" else f for f in got]
    return got


async def depth_sweep():
    """json.loads' recursion limit inside the socket handler, both servers: frames up to it, 1000 past it, and a
    refusal before the deep bracket (or after it) deciding which comes first."""
    global bad, sockets
    sid = S[0]
    docs = []
    for total in range(9980, 9991):
        docs.append('{"card": ' + "[" * (total - 1) + "]" * (total - 1) + "}")
        docs.append('{"card": ' + '{"a": ' * (total - 1) + "1" + "}" * (total - 1) + "}")
        docs.append('{"key": 01, "card": ' + "[" * total)
        docs.append('{"card": ' + "[" * total + " x")
        docs.append('{"card": ' + "[" * total + '"ab')
        docs.append('{"card": ' + "[" * (total - 1) + '{"a" 1')
        docs.append('{"card": ' + "[" * total + "1, 2 3")
        docs.append('{"key": ' + "7" * 4301 + ', "card": ' + "[" * total)
    for doc in docs:
        async def one(port):
            status, t = issue(port, "/api/v1/ws/chat-ticket", {"session_id": sid})
            async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/chat/{sid}/stream?ticket={t}",
                                          max_size=None) as ws:
                await asyncio.sleep(0.4)
                if port == RSP:
                    red.publish(f"chat:{sid}:live", doc)
                try:
                    return ("text", len(await asyncio.wait_for(ws.recv(), 3)))
                except websockets.ConnectionClosed as e:
                    return ("closed", e.rcvd.code if e.rcvd else None)
                except TimeoutError:
                    return "quiet"
        py, rs = await asyncio.gather(one(PYP), one(RSP))
        sockets += 1
        count(f"depth {py}")
        if py != rs:
            bad += 1
            print("DIFF depth", doc[:40], len(doc), "python", py, "rust", rs)


async def raw_all():
    global bad, sockets
    names = ["no-pong", "pong", "queue", "queue-under", "pong-then-close", "offer", "no-utf8", "unmasked", "rsv", "binary", "big",
             "handshake-bad-key", "handshake-key-15", "handshake-version-12", "handshake-two-keys", "handshake-http10",
             "handshake-ext-bad", "handshake-ext-space", "handshake-two-connection", "handshake-absolute",
             "handshake-latin1", "handshake-latin1-agent",
             "refused-ticket", "refused-sid"]
    async def both(i, name):
        sid = S[i % 3]
        return name, await asyncio.gather(raw_case(PYP, name, sid), raw_case(RSP, name, sid))
    for name, (py, rs) in await asyncio.gather(*(both(i, n) for i, n in enumerate(names))):
        sockets += 1
        count(f"raw {name}")
        # uvicorn's websockets reader drops a handshake holding a header byte past 0x7F with no answer: so must both
        if name.startswith("handshake-latin1") and py != [("no answer", b"")]:
            bad += 1
            print("DIFF raw", name, "python answered", str(py)[:300])
        if py != rs:
            bad += 1
            print("DIFF raw", name, "\n  python", str(py)[:600], "\n  rust  ", str(rs)[:600])
        elif os.environ.get("SHOW"):
            print("raw", name, str(py)[:300])


async def cap_phase():
    """WS_MAX_SESSION_SECONDS=7: a quiet socket is closed 1012 `resume` at the first poll past the cap (10 s)."""
    global bad, sockets
    async def one(port, sid, pushes_at):
        status, t = issue(port, "/api/v1/ws/chat-ticket", {"session_id": sid})
        seen, start = [], time.monotonic()
        async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/chat/{sid}/stream?ticket={t}") as ws:
            try:
                while True:
                    seen.append(("text", await asyncio.wait_for(ws.recv(), 20)))
            except websockets.ConnectionClosed as e:
                seen.append(("closed", e.rcvd.code, e.rcvd.reason, round(time.monotonic() - start)))
            except TimeoutError:
                seen.append("open")
        return seen
    async def pub(sid, at):
        for a in at:
            await asyncio.sleep(a)
            red.publish(f"chat:{sid}:live", json.dumps({"key": "k", "status": "thinking", "doing": f"at {a}"}))
    for sid, at in ((S[0], []), (S[1], [1, 3, 4])):
        py, rs, _ = await asyncio.gather(one(PYP, sid, at), one(RSP, sid, at), pub(sid, at))
        sockets += 1
        # the moment of the close: within a second of each other
        py_end, rs_end = py[-1], rs[-1]
        same = py[:-1] == rs[:-1] and py_end[:3] == rs_end[:3] and \
            (py_end == rs_end or isinstance(py_end, tuple) and abs(py_end[3] - rs_end[3]) <= 1)
        count("cap " + str(py_end[:3]))
        if not same:
            bad += 1
            print("DIFF cap", sid, "\n  python", py, "\n  rust  ", rs)


async def main():
    if PHASE == "main":
        for rnd in range(0 if os.environ.get("RAW_ONLY") else int(os.environ.get("ROUNDS", "120"))):
            await round_(rnd)
        await depth_sweep()
        await raw_all()
    else:
        await cap_phase()
    print(f"phase {PHASE}: sockets {sockets} on each server, events {frames}, differ {bad}")
    print("what the sockets did", dict(sorted(tally.items(), key=lambda kv: -kv[1])))
    with open(os.environ["EXPECTED_LEFT"], "a") as f:
        f.write("".join(m + "\n" for m in sorted(left_expected)))
    sys.exit(1 if bad else 0)

asyncio.run(main())
EOF
export EXPECTED_LEFT="$LOGS/chat-stream-expected-left.txt"; : > "$EXPECTED_LEFT"
status=0
export SRC="$ROOT/src"
start 3000
"$ROOT/.venv/bin/python" -I "$HARNESS" main || status=1
stop
start 7
"$ROOT/.venv/bin/python" -I "$HARNESS" cap || status=1
stop
# every chat socket Rust left to Python must be one the harness expected there (a handshake uvicorn or websockets
# answers otherwise): the Python behind the front door logs each handshake it was handed with its probe mark
"$ROOT/.venv/bin/python" -I - "$LOGS/cs-rust.log" <<'PY' || status=1
import os, re, sys
expected = set(open(os.environ["EXPECTED_LEFT"]).read().split())
left = re.findall(rb"/api/v1/ws/chat/[^ ]*probe=([\w-]+)", open(sys.argv[1], "rb").read())
marks = sorted({m.decode() for m in left})
odd = [m for m in marks if m not in expected]
print(f"chat streams Rust left to Python: {len(left)} handshakes, {marks}; not expected there: {odd}")
raise SystemExit(1 if odd else 0)
PY
exit $status
