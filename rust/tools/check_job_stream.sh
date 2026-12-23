#!/usr/bin/env bash
# The job stream through the front door: `WS /api/v1/ws/{job_id}/stream` (api/v1/ws.stream_logs). Before each round the
# jobs' event logs (Redis lists) are written at random - every event type, trace events (reasoning, tool calls and
# results, screenshots) with long and odd content, seq gaps, repeats and out-of-order seqs, a parked run's closing then
# a re-run's, events that are no dict or no JSON - and each socket is opened on the Python API alone and on the Rust front
# door with a ticket or the headers, a `since` cursor (some junk), for an owned job, a terminal one, another's and a
# malformed id. While a socket listens a few events are published live. Every frame and the close code must be the same,
# a closing event's own `ts` aside. Needs the recording stack up and rust/app built (target/debug/run_api).
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/job-stream-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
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
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/js-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/js-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true; rm -f "${RAW_ENV:-}"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, json, os, random, sys, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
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


def seed(job):
    key = P + f"jobs:{job}:eventlog"
    red.delete(key)
    items = []
    seq = 0
    for _ in range(r.randint(0, 25)):
        seq += r.choice([1, 1, 1, 2, 0, -1])
        items.append(json.dumps(event(seq)))
    if r.random() < 0.1:
        items.append("{not json")
    if r.random() < 0.05:
        items.append("5")
    if items:
        red.rpush(key, *[i.encode("utf-8", "surrogatepass") for i in items])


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
                            red.publish(P + f"jobs:{job}:events", e.encode("utf-8", "surrogatepass"))
                        continue
                    seen.append("quiet")
                    break
                d = json.loads(msg)
                if isinstance(d, dict) and d.get("type") == "closing" and "ts" in d:
                    d["ts"] = "[..]"
                seen.append(d)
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
            py = await listen(18100, job, how, since, live)
            rs = await listen(18200, job, how, since, live)
            asked += 1
            frames += len(py)
            for f in py:
                k = f[0] if isinstance(f, tuple) else f if isinstance(f, str) else f"event:{f.get('type')}" if isinstance(f, dict) else "other"
                tally[k] = tally.get(k, 0) + 1
                if isinstance(f, dict) and (f.get("arguments") is not None or f.get("result") is not None or f.get("content")):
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
        py = await chat_listen(18100, sid, how, pushes)
        rs = await chat_listen(18200, sid, how, pushes)
        chats += 1
        frames += len(py)
        for f in py:
            k = "chat:" + (f[0] if isinstance(f, list) else "push" if isinstance(f, dict) else str(f))
            tally[k] = tally.get(k, 0) + 1
        if json.dumps(py, sort_keys=True, default=str) != json.dumps(rs, sort_keys=True, default=str):
            bad += 1
            if bad < 8:
                print("DIFF chat", rnd, sid, how, "\n  python", str(py)[:500], "\n  rust  ", str(rs)[:500])
    print(f"chat sockets {chats}")
    print(f"sockets {asked}, frames {frames}, differ {bad}")
    print("what the sockets did", dict(sorted(tally.items(), key=lambda kv: -kv[1])))

asyncio.run(main())
fb = os.environ["FALLBACKS"]
left = [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/stream" in l]
print("streams left to Python", left[:5])
sys.exit(1 if bad or left else 0)
EOF
