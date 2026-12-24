#!/usr/bin/env bash
# The job stream through the front door: `WS /api/v1/ws/{job_id}/stream` (api/v1/ws.stream_logs). Before each round the
# jobs' event logs (Redis lists) are written at random - every event type, trace events (reasoning, tool calls and
# results, screenshots) with long and odd content, seq gaps, repeats and out-of-order seqs, a parked run's closing then
# a re-run's, events that are no dict or no JSON, and now and then an entry json.loads reads or raises on in its own way
# (nesting around its recursion limit in the API's handler, the int digit limit, a key holding half of a surrogate pair,
# a BOM, no UTF-8) - and each socket is opened on the Python API alone and on the Rust front door with a ticket or the
# headers, a `since` cursor (some junk), for an owned job, a terminal one, another's and a malformed id. While a socket
# listens a few events (odd ones too) are published live. Every frame and the close code must be the same, a closing
# event's own `ts` aside. Then: the channel lost (Redis drops every subscriber), and raw clients - keepalive (no pong:
# 1011 after 40 s; a pong: none), the 32-message queue, a text that is no UTF-8, an unmasked or reserved-bit frame, a
# message over 16 MiB, refusals (status, body, type, Connection, no CORS) and handshakes websockets refuses (left to
# Python: the same answer too; a header byte past 0x7F: dropped with no answer by both). Last, the chat stream's short round. Needs the recording stack up and rust/app built.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
# the two servers' ports (PY_PORT / RS_PORT to move them off a pair another run still holds)
export PY_PORT="${PY_PORT:-18100}" RS_PORT="${RS_PORT:-18200}"
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/job-stream-fallbacks.log"
export EXPECTED_LEFT="$LOGS/job-stream-expected-left.txt" JS_RUST_LOG="$LOGS/js-rust.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
# a short session cap would end long tests early on one side only: both read the same value
export WS_MAX_SESSION_SECONDS=3000
# RAW=1: both servers project in raw trace mode (reasoning, tool names, arguments and results published, scrubbed).
# run_api.sh reads the env file again, so the mode is written into a copy of it that both servers are given.
if [ "${RAW:-0}" = 1 ]; then
  RAW_ENV="$(mktemp -p "$LOGS" job-stream-env.XXXX)"
  { grep -v '^PUBLIC_TRACE_MODE=\|^ALLOW_PUBLIC_RAW_TRACE=' "$ENV_FILE"; echo 'PUBLIC_TRACE_MODE=raw'; echo 'ALLOW_PUBLIC_RAW_TRACE=true'; } > "$RAW_ENV"
  export HEXERA_RECORD_ENV="$RAW_ENV" PUBLIC_TRACE_MODE=raw ALLOW_PUBLIC_RAW_TRACE=true
fi
# each server in a session of its own (run_api starts the Python original in a process group of its own, in the same
# session); stopping: SIGTERM (run_api stops its original), 10 s (uvicorn's graceful stop waits for socket handlers
# Python keeps for clients that left), then every process of both sessions is killed - also after a crash
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/js-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "$ROOT/rust/app/target/debug/run_api" >"$LOGS/js-rust.log" 2>&1 & RS=$!
stop() {
  kill $PY $RS 2>/dev/null || true
  for _ in $(seq 1 10); do kill -0 $PY 2>/dev/null || kill -0 $RS 2>/dev/null || break; sleep 1; done
  for sid in $PY $RS; do pkill -9 -s "$sid" 2>/dev/null || true; done
  wait $PY $RS 2>/dev/null || true
}
trap 'stop; rm -f "${RAW_ENV:-}"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:$PY_PORT/health; wait_ready http://127.0.0.1:$RS_PORT/health

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, json, os, random, re, struct, subprocess, sys, time, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
PYP, RSP = int(os.environ["PY_PORT"]), int(os.environ["RS_PORT"])
import redis
import websockets
red = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
P = os.environ.get("REDIS_KEY_PREFIX", "")
# finished (1 succeeded, 3 failed, 11 cancelled) and still going (4 running, 5 and 10 queued)
J = [f"0a10b000-0000-4000-8000-0000000000{i:02d}" for i in (1, 3, 11, 4, 5, 10)]
OTHER = ["0b10b000-0000-4000-8000-000000000001", "0A10B000-0000-4000-8000-000000000001", "not-a-uuid",
         "0a10b000-0000-4000-8000-0000000000ff"]
TYPES = ["status", "stage", "progress", "log", "artifact", "closing", "reasoning", "tool_call", "tool_result",
         "screenshot", "notice", "nope", None, 5]
r, bad, asked, frames = random.Random(17), 0, 0, 0
tally = {}


def event(seq):
    kind = r.choice(TYPES)
    e = {"type": kind, "stage": r.choice(["mesh", "", "review"]), "ts": "2026-12-22T10:00:00+00:00",
         **({"seq": seq} if r.random() < 0.85 else {})}
    if kind == "reasoning":
        e.update({"id": "r1", "agent": "builder", "phase": "started", "content": r.choice(["thinking " * r.randint(1, 900), "", None, 5, "\ud83d x"]),
                  "duration_ms": r.choice([12, "x", None, 2.5]), "token_count": r.choice([300, None, True])})
    elif kind in ("tool_call", "tool_result"):
        e.update({"id": "t1", "agent": "builder", "tool_name": r.choice(["mesh_part", "read_file", "", None]),
                  "arguments": r.choice([{"path": "/tmp/x", "key": "sk-abc123"}, [1, 2], "a" * 5000, None,
                                         # a worker's own dicts shaped like the ports' markers, holding secrets
                                         {"$int": {"api_key": "sk-proj-abcdefghijklmnopqrstuvwx", "path": "/home/alice/x"}},
                                         {"$int": "sk-proj-abcdefghijklmnopqrstuvwx"}, {"$utf16": [104, 105]},
                                         {"$object": {"token": "ghp_abcdefghijklmnopqrstuvwxyz0123456789"}},
                                         {"$num": "NaN"}, {"$set": [1, 2]}, {"$bytes": "aGk="}]),
                  "result": r.choice([{"ok": True, "lines": ["x"] * 200}, "done", None]), "status": "started"})
    elif kind == "screenshot":
        e.update({"image": r.choice(["data:image/png;base64,AAAA", "", None]), "meta": {"w": 10}, "caption": "view"})
    elif kind == "closing":
        e.update({"text": r.choice(["Done.", "Parked for review.", ""])})
    else:
        e.update({"text": r.choice(["meshing", "x" * 300, "\ud83d"]), "pct": r.choice([10, 50.5, None])})
    return e


def odd(seq):
    """An entry no worker writes but json.loads reads (or raises on) in its own way: bytes."""
    kind = r.choice(["log", "closing", "reasoning", "tool_call", "screenshot", "stage"])
    pick = r.random()
    if pick < 0.25:  # nesting around json.loads' recursion limit in the API's handler (9986 levels)
        n = r.choice([150, 300, 5000, 9983, 9984, 9985, 9986, 9987, 9990])
        return ('{"type": "%s", "seq": %d, "x": ' % (kind, seq) + "[" * (n - 1) + "]" * (n - 1) + "}").encode()
    if pick < 0.4:  # the int digit limit: past 4300 digits a ValueError
        return ('{"type": "%s", "seq": %d, "n": %s}' % (kind, seq, "7" * r.choice([4100, 4300, 4301]))).encode()
    if pick < 0.6:  # a key holding half of a surrogate pair
        return json.dumps({"type": kind, "seq": seq, "\ud83d": 1, "text": "t", "id": "i"}).encode()
    if pick < 0.75:  # no dict: json.loads reads it, `data.get` raises
        return r.choice([b"NaN", b'"closing"', b"[1, 2]", b"null", b"1e400", b"12345678901234567890123"])
    if pick < 0.85:
        return r.choice(["\ufeff{}".encode(), b"\x00{}", b'{"type": "log", "seq": 00}'])
    return b'{"type": "log", "seq": %d, "text": "\xff"}' % seq  # no UTF-8: the read raises


def seed(job):
    key = P + f"jobs:{job}:eventlog"
    red.delete(key)
    items = []
    seq = 0
    for _ in range(r.randint(0, 25)):
        seq += r.choice([1, 1, 1, 2, 0, -1])
        if r.random() < 0.04:
            items.append(odd(seq))
            continue
        items.append(json.dumps(event(seq)))
    if r.random() < 0.1:
        items.append("{not json")
    if r.random() < 0.05:
        items.append("5")
    if items:
        red.rpush(key, *[i if isinstance(i, bytes) else i.encode("utf-8", "surrogatepass") for i in items])


def shown(msg):
    """A frame as sent, byte for byte (its text), a closing event's own `ts` blanked."""
    try:
        d = json.loads(msg)
    except ValueError:
        return msg
    if isinstance(d, dict) and d.get("type") == "closing" and "ts" in d:
        return re.sub(r'"ts": ?"[^"]*"', '"ts": "[..]"', msg)
    return msg


def kind_of(f):
    try:
        d = json.loads(f)
    except (ValueError, TypeError):
        return None
    return d if isinstance(d, dict) else None


def ticket(port, job):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/ws/ticket", data=json.dumps({"job_id": job}).encode(),
                                 headers={"X-User-Id": "recorder-user", "Content-Type": "application/json"})
    try:
        return json.load(urllib.request.urlopen(req))["ticket"]
    except Exception:  # noqa: BLE001 - not this caller's job
        return "no-ticket"


async def listen(port, job, how, since, live):
    seen = []
    if how == "ticket":
        q, headers = f"?ticket={ticket(port, job)}", {}
    elif how == "other-ticket":
        q, headers = f"?ticket={ticket(port, J[0])}", {}
    elif how == "bad-ticket":
        q, headers = "?ticket=nope", {}
    else:
        q, headers = "", {"X-User-Id": "recorder-user"}
    if since is not None:
        q += ("&" if q else "?") + f"since={since}"
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/{job}/stream{q}", open_timeout=10,
                                      additional_headers=headers, max_size=None) as ws:
            published = False
            while True:
                try:
                    msg = await asyncio.wait_for(ws.recv(), timeout=3)
                except TimeoutError:
                    if live and not published:
                        published = True
                        for e in live:
                            red.publish(P + f"jobs:{job}:events",
                                        e if isinstance(e, bytes) else e.encode("utf-8", "surrogatepass"))
                        continue
                    seen.append("quiet")
                    break
                seen.append(shown(msg))
    except websockets.ConnectionClosed as e:
        seen.append(("closed", e.rcvd.code if e.rcvd else None, e.rcvd.reason if e.rcvd else None))
    except websockets.InvalidStatus as e:
        seen.append(("refused", e.response.status_code))
    return seen


async def main():
    global bad, asked, frames
    for rnd in range(int(os.environ.get("ROUNDS", "30"))):
        for job in J:
            seed(job)
        for job in J + ([r.choice(OTHER)] if rnd % 3 == 0 else []):
            how = r.choice(["ticket", "ticket", "headers", "other-ticket", "bad-ticket"])
            since = r.choice([None, None, 0, 3, 10, "x", "", " 4 ", "1_0", -1])
            live = [json.dumps(event(s)) for s in (50, 51, 3)] if r.random() < 0.3 else []
            if live and r.random() < 0.3:
                live.insert(r.randint(0, len(live)), odd(52))
            py = await listen(PYP, job, how, since, live)
            rs = await listen(RSP, job, how, since, live)
            asked += 1
            frames += len(py)
            for f in py:
                d = kind_of(f) if isinstance(f, str) and f != "quiet" else None
                k = f[0] if isinstance(f, tuple) else f"event:{d.get('type')}" if d else f if isinstance(f, str) else "other"
                tally[k] = tally.get(k, 0) + 1
                if d and (d.get("arguments") is not None or d.get("result") is not None or d.get("content")):
                    tally["with raw content"] = tally.get("with raw content", 0) + 1
            if py != rs:
                bad += 1
                if bad < 8:
                    print("DIFF", rnd, job, how, since, "\n  python", str(py)[:700], "\n  rust  ", str(rs)[:700])
    # THE CHAT STREAM: a ticket scoped chat:<session>, pushes forwarded only when every field is the page's
    S = ["0a5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-000000000002"]
    FIELDS = ["key", "status", "doing", "unasked", "text", "plan", "lines", "thought_s", "show", "card", "study",
              "worker", "study_id", "live_card"]

    def chat_ticket(port, sid):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/ws/chat-ticket",
                                     data=json.dumps({"session_id": sid}).encode(),
                                     headers={"X-User-Id": "recorder-user", "Content-Type": "application/json"})
        try:
            return json.load(urllib.request.urlopen(req))["ticket"]
        except Exception:  # noqa: BLE001
            return "no-ticket"

    def push():
        pick = r.random()
        if pick < 0.08:
            return "{not json"
        if pick < 0.14:
            return json.dumps(r.choice([5, [1], "x", None]))
        body = {f: r.choice(["k1", "thinking", "Meshing é \ud83d", 2.5, float("nan"), None, {"a": [1, 2]}, True,
                             {"$int": "x"}, {"$utf16": [104]}, {"$object": {"a": 1}}])
                for f in r.sample(FIELDS, r.randint(1, 5))}
        if r.random() < 0.2:
            body["secret_field"] = "x"
        return json.dumps(body)

    async def chat_listen(port, sid, how, pushes):
        seen = []
        t = {"ticket": chat_ticket(port, sid), "other": chat_ticket(port, S[1] if sid == S[0] else S[0]),
             "job": ticket(port, J[0]), "bad": "nope", "none": ""}[how]
        try:
            async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/chat/{sid}/stream?ticket={t}",
                                          open_timeout=10, max_size=None) as ws:
                await asyncio.sleep(0.3)
                for p in pushes:
                    red.publish(f"chat:{sid}:live", p.encode("utf-8", "surrogatepass"))
                while True:
                    try:
                        seen.append(json.loads(await asyncio.wait_for(ws.recv(), timeout=1.5)))
                    except TimeoutError:
                        seen.append("quiet")
                        break
        except websockets.ConnectionClosed as e:
            seen.append(("closed", e.rcvd.code if e.rcvd else None))
        except websockets.InvalidStatus as e:
            seen.append(("refused", e.response.status_code))
        return seen

    chats = 0
    for rnd in range(int(os.environ.get("ROUNDS", "30"))):
        sid = r.choice(S + ["not-a-uuid", "0A5E0000-0000-4000-8000-000000000001"])
        how = r.choice(["ticket", "ticket", "ticket", "other", "job", "bad", "none"])
        pushes = [push() for _ in range(r.randint(0, 8))]
        py = await chat_listen(PYP, sid, how, pushes)
        rs = await chat_listen(RSP, sid, how, pushes)
        chats += 1
        frames += len(py)
        for f in py:
            k = "chat:" + (f[0] if isinstance(f, list) else "push" if isinstance(f, dict) else str(f))
            tally[k] = tally.get(k, 0) + 1
        if json.dumps(py, sort_keys=True, default=str) != json.dumps(rs, sort_keys=True, default=str):
            bad += 1
            if bad < 8:
                print("DIFF chat", rnd, sid, how, "\n  python", str(py)[:500], "\n  rust  ", str(rs)[:500])
    # ODD ENTRIES, every one, in the backlog and live, on a running job: each between two plain events
    odds = []
    for kind in ["log", "closing", "reasoning", "tool_call", "tool_result", "screenshot"]:
        for n in [150, 300, 9982, 9983, 9984, 9985, 9986, 9987]:
            odds.append(('{"type": "%s", "seq": 7, "id": "i", "x": ' % kind + "[" * (n - 1) + "]" * (n - 1) + "}").encode())
        odds.append(('{"type": "%s", "seq": 7, "x": ' % kind + "[" * 9984 + " oops").encode())
        odds.append(('{"type": "%s", "seq": 7, "n": %s}' % (kind, "7" * 4300)).encode())
        odds.append(('{"type": "%s", "seq": 7, "n": %s}' % (kind, "7" * 4301)).encode())
        odds.append(json.dumps({"type": kind, "seq": 7, "\ud83d": 1, "id": "i", "image": "data:image/png;base64,AA",
                                "meta": {"\ud83d": 2}, "text": "t"}).encode())
        odds.append(json.dumps({"type": kind, "seq": 7, "id": {"\ud83d": [1]}, "text": "t"}).encode())
    for kind in ["log", "closing", "reasoning", "tool_result", "screenshot"]:
        # a private-use character past U+10F800, in a value, a key and the type (a trace event holding one is the
        # projection port's to read, and it does not: left out, see trace_policy.rs)
        if kind in ("log", "closing"):
            odds.append(json.dumps({"type": kind, "seq": 7, "id": "a\U0010fffd", "text": "\U0010f800"},
                                   ensure_ascii=False).encode())
            odds.append(json.dumps({"type": kind, "seq": 7, "\U0010fffd": 1}, ensure_ascii=False).encode())
        # a seq past 64 bits, as an int, a float and a text
        for seq in (2 ** 64, 1e19, "99999999999999999999", -(2 ** 63)):
            odds.append(json.dumps({"type": kind, "seq": seq, "id": "i"}).encode())
    odds.append(json.dumps({"type": "log\U0010fffd", "seq": 7}, ensure_ascii=False).encode())
    # trace events already in their projected shape, numbers written as floats: Python's == takes 12 for 12.0
    odds.append(b'{"type":"reasoning","stage":"mesh","ts":"t","id":"r1","agent":"builder","phase":"started","status":"active","duration_ms":12.0,"token_count":300.0,"content":null,"seq":7}')
    odds.append(b'{"type": "tool_result", "id": "t", "tool_call_id": "", "agent": "a", "public_label": "", "status": "success", "duration_ms": -0.0, "tool_name": null, "result": null, "seq": 7, "x": NaN}')
    odds.append(b'{"type": "reasoning", "seq": NaN, "id": "r"}')
    odds += [b"NaN", b'"closing"', b"[1, 2]", b"null", b"1e400", b"12345678901234567890123", "\ufeff{}".encode(),
             b"\x00{}", b'{"type": "log", "seq": 7, "text": "\xff"}']
    async def odd_one(port, job, doc, where):
        t = ticket(port, job)
        async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/{job}/stream?ticket={t}", max_size=None) as ws:
            seen = []
            if where == "live":
                await asyncio.sleep(0.4)
                if port == RSP:
                    for e in (json.dumps(event(5)).encode(), doc, json.dumps({"type": "log", "seq": 9, "text": "after"}).encode()):
                        red.publish(P + f"jobs:{job}:events", e)
            try:
                while True:
                    seen.append(shown(await asyncio.wait_for(ws.recv(), 3)))
            except websockets.ConnectionClosed as e:
                seen.append(("closed", e.rcvd.code if e.rcvd else None))
            except TimeoutError:
                seen.append("quiet")
            return seen
    for doc in odds:
        for where in ("backlog", "live"):
            key = P + f"jobs:{J[3]}:eventlog"
            red.delete(key)
            if where == "backlog":
                red.rpush(key, json.dumps({"type": "log", "seq": 1, "text": "before"}), doc,
                          json.dumps({"type": "log", "seq": 9, "text": "after"}))
            py, rs = await asyncio.gather(odd_one(PYP, J[3], doc, where), odd_one(RSP, J[3], doc, where))
            asked += 1
            frames += len(py)
            k = f"odd {where} {py[-1] if isinstance(py[-1], str) else py[-1][0] if isinstance(py[-1], tuple) else 'frame'}"
            tally[k] = tally.get(k, 0) + 1
            if py != rs:
                bad += 1
                if bad < 20:
                    print("DIFF odd", where, doc[:60], len(doc), "\n  python", str(py)[:300], "\n  rust  ", str(rs)[:300])
    red.delete(P + f"jobs:{J[3]}:eventlog")

    # A TERMINAL JOB'S STORED RESULT as the model reads it (json.loads of the JSONB text), and `since` past 64 bits
    def set_final(job, value):
        sql = f"UPDATE simulation_jobs SET final_result = $fr${value}$fr$::jsonb WHERE id = '{job}'"
        if value is None:
            sql = f"UPDATE simulation_jobs SET final_result = NULL WHERE id = '{job}'"
        subprocess.run(["docker", "exec", "-i", "hexera-record-postgres-1", "psql", "-q", "-U", "meshpipeline", "-d",
                        "meshpipeline", "-c", sql], check=True, capture_output=True)
    finals = [None, "null", "{}", '{"kind": "worker_lost"}', "[" * 150 + "]" * 150,
              '{"kind": "worker_lost", "detail": ' + "[" * 300 + "]" * 300 + "}", '{"n": 1e400}',
              '{"n": ' + "7" * 4300 + "}", '{"n": ' + "7" * 4301 + "}", '{"$int": "5"}', '{"x": {"$utf16": [104]}}']
    for value in finals:
        set_final(J[1], value)
        red.delete(P + f"jobs:{J[1]}:eventlog")
        # with the headers: a ticket for such a job is the ticket route's to issue (POST /ws/ticket reads the row too)
        py = await listen(PYP, J[1], "headers", None, [])
        rs = await listen(RSP, J[1], "headers", None, [])
        asked += 1
        tally[f"final {str(py[-1])[:30]}"] = tally.get(f"final {str(py[-1])[:30]}", 0) + 1
        if py != rs:
            bad += 1
            print("DIFF final_result", str(value)[:40], "\n  python", str(py)[:300], "\n  rust  ", str(rs)[:300])
    subprocess.run(["docker", "exec", "-i", "hexera-record-postgres-1", "psql", "-q", "-U", "meshpipeline", "-d",
                    "meshpipeline", "-c", "SELECT 1"], check=True, capture_output=True)
    for since in (2 ** 70, -(2 ** 70), 2 ** 63, -(2 ** 63) - 1):
        key = P + f"jobs:{J[3]}:eventlog"
        red.delete(key)
        red.rpush(key, *[json.dumps({"type": "log", "seq": q, "text": "x"}) for q in (-(2 ** 63), 5, 2 ** 64)])
        py = await listen(PYP, J[3], "ticket", since, [])
        rs = await listen(RSP, J[3], "ticket", since, [])
        asked += 1
        if py != rs:
            bad += 1
            print("DIFF since", since, "\n  python", str(py)[:300], "\n  rust  ", str(rs)[:300])
    red.delete(P + f"jobs:{J[3]}:eventlog")

    # THE CHANNEL LOST: Redis drops every subscriber; redis-py raises in the handler (1000), the Rust stream ends too
    async def lost(port, job):
        async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/{job}/stream?ticket={ticket(port, job)}",
                                      max_size=None) as ws:
            seen = []
            try:
                while True:
                    m = await asyncio.wait_for(ws.recv(), 8)
                    seen.append("frame")
            except websockets.ConnectionClosed as e:
                seen.append(("closed", e.rcvd.code if e.rcvd else None, e.rcvd.reason if e.rcvd else None))
            except TimeoutError:
                seen.append("open")
            return seen
    async def kill_subscribers():
        await asyncio.sleep(1.5)
        red.execute_command("CLIENT", "KILL", "TYPE", "pubsub")
    red.delete(P + f"jobs:{J[3]}:eventlog")
    py, rs, _ = await asyncio.gather(lost(PYP, J[3]), lost(RSP, J[3]), kill_subscribers())
    asked += 1
    tally[f"lost channel {py[-1]}"] = 1
    if py != rs:
        bad += 1
        print("DIFF lost channel", py, rs)

    # RAW CLIENTS (websockets' side of an accepted socket, and handshakes): a running job, nothing in its log
    def frame(opcode, payload, mask=True, rsv=0):
        head = bytes([0x80 | rsv << 4 | opcode])
        n, m = len(payload), (0x80 if mask else 0)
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
                  f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: {version}\r\n"
                  f"Origin: https://app.example.com\r\n{extra}\r\n").encode("latin-1"))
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

    left_expected = set()

    async def raw_case(port, name):
        job = J[3]
        t = ticket(port, job)
        path = f"/api/v1/ws/{job}/stream?ticket={t}&probe=raw-{name}"
        if name.startswith("handshake-"):
            kind = name.split("-", 1)[1]
            if kind != "absolute":
                left_expected.add(f"raw-{name}")
            args = {"bad-key": {"key": "short"}, "version-12": {"version": "12"},
                    "two-keys": {"extra": "Sec-WebSocket-Key: " + base64.b64encode(os.urandom(16)).decode() + "\r\n"},
                    "http10": {"http": "HTTP/1.0"},
                    "ext-bad": {"extra": "Sec-WebSocket-Extensions: permessage-deflate;\r\n"},
                    "ext-space": {"extra": "Sec-WebSocket-Extensions: a b\r\n"},
                    "two-connection": {"extra": "Connection: keep-alive\r\n"},
                    "latin1": {"extra": "X-Note: caf\xe9 \xff\r\n"},
                    "latin1-agent": {"extra": "User-Agent: Bj\xf6rn/1.0\r\n"},
                    "absolute": {"target": "http://127.0.0.1:{port}" + path}}[kind]
            refused, rd, wr = await raw_open(port, path, **args)
            return [refused] if refused else await raw_read(rd, wr, 3)
        if name == "refused-ticket":
            path = path.replace(f"ticket={t}", "ticket=nope")
        if name == "refused-job":
            path = path.replace(job, "not-a-uuid")
        if name == "refused-other-job":
            path = path.replace(f"ticket={t}", f"ticket={ticket(port, J[4])}")
        if name == "headers-unknown":
            path = path.replace(f"ticket={t}&", "")
        refused, rd, wr = await raw_open(port, path)
        if refused:
            return [refused]
        if name == "no-pong":
            return await raw_read(rd, wr, 47)
        if name == "pong":
            return await raw_read(rd, wr, 25, pong=True)
        if name in ("queue", "queue-under"):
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
            # both write the 1009 and drop a connection still holding unread bytes: the close or a reset, whichever first
            got = ["1009 or reset" if f == ("close", 1009, "") or f == "end" else f for f in got]
        return got

    names = ["no-pong", "pong", "queue", "queue-under", "pong-then-close", "no-utf8", "unmasked", "rsv", "binary", "big",
             "handshake-bad-key", "handshake-version-12", "handshake-two-keys", "handshake-http10", "handshake-ext-bad",
             "handshake-ext-space", "handshake-two-connection", "handshake-absolute", "refused-ticket", "refused-job",
             "refused-other-job", "headers-unknown", "handshake-latin1", "handshake-latin1-agent"]
    async def both(name):
        return name, await asyncio.gather(raw_case(PYP, name), raw_case(RSP, name))
    for name, (py, rs) in await asyncio.gather(*(both(n) for n in names)):
        asked += 1
        tally[f"raw {name}"] = 1
        # uvicorn's websockets reader drops a handshake holding a header byte past 0x7F with no answer: so must both
        if name.startswith("handshake-latin1") and py != [("no answer", b"")]:
            bad += 1
            print("DIFF raw", name, "python answered", str(py)[:300])
        if py != rs:
            bad += 1
            print("DIFF raw", name, "\n  python", str(py)[:500], "\n  rust  ", str(rs)[:500])
    open(os.environ["EXPECTED_LEFT"], "w").write("".join(m + "\n" for m in sorted(left_expected)))
    print(f"chat sockets {chats}")
    print(f"sockets {asked}, frames {frames}, differ {bad}")
    print("what the sockets did", dict(sorted(tally.items(), key=lambda kv: -kv[1])))

asyncio.run(main())
import re
# every stream Rust left to Python is a handshake the harness expected there: the Python behind the front door logs
# each one it was handed (the job stream's own rounds and chat rounds carry no probe mark: none may appear)
log = open(os.environ["JS_RUST_LOG"], "rb").read()
handed = re.findall(rb'"WebSocket (/api/v1/ws/[^ "]*)', log)
marks = [m.group(1).decode() if (m := re.search(rb"probe=([\w-]+)", h)) else h.decode()[:60] for h in handed]
expected = set(open(os.environ["EXPECTED_LEFT"]).read().split())
left = [m for m in marks if m not in expected]
print("streams left to Python", sorted(set(marks)), "not expected there", left[:5])
sys.exit(1 if bad or left else 0)
EOF
