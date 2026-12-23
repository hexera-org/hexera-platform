#!/usr/bin/env bash
# Stop reading a part through the front door: `POST /api/v1/geometry/{session_id}/check/stop` (api/v1/geometry.stop_check,
# application/reading_stop.stop, adapters/pipeline_execution/stop_reading). Three stand-in workers listen on the broker
# (rust/tools/fake_geometry_worker.py, kombu's own pidbox Node): geometry@fake1 and geometry@fake2 (it answers half a
# second late), which the broadcast is for, and celery@other, which it is not. Before each ask the part is written at
# random: the session's run (none, or one dispatched), the stored check (`scout.json`: none, pending, a preview running or
# kept, scouted with and without a naming asked for, ready, failed; cut off, not a dict, falsy, values JSON writes its own
# way, a document only Python's json.loads reads), the naming's marker (`naming.json`: asked, withdrawn, odd), the
# reading's marker (`engineer/preread.json`: queued, reading, waits_check, done, failed; not a dict, cut off), a chat turn
# running (`engineer/turns.json`), and what each worker answers (tasks ended, an odd `ended`, no dict, an error).
# The same request is asked of the Python API alone and of the Rust front door, the part put back between the two: status
# and body must be the same bytes, so must every object left under the part's `geometry_check/` and `engineer/` folders
# (times aside) with its content type, and so must what reached the broker - the asker's commands in order (the reply
# queue declared and bound, the PUBLISH on the fanout channel with its message decoded, the BRPOPs while the answers are
# awaited, the queue taken down) and the workers' answers, fresh ids, times and the Lamport clock aside. PREFIX=<text>
# runs every side under that REDIS_KEY_PREFIX. The tally says how many Rust answered and why it handed the rest to
# Python. Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
# PREFIX=<text>: every side (both servers, the Python behind the front door, the workers) runs under that
# REDIS_KEY_PREFIX (kombu's global_keyprefix): a copy of the env file says so, as run_api.sh sources it again
if [ -n "${PREFIX:-}" ]; then
  PREFIXED="$(mktemp -p "$LOGS" stop-env.XXXX)"
  { grep -v '^REDIS_KEY_PREFIX=' "$ENV_FILE"; echo "REDIS_KEY_PREFIX=$PREFIX"; } > "$PREFIXED"
  ENV_FILE="$PREFIXED"
fi
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/stop-fallbacks.log" ROOT CHECK_TMP="$LOGS"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/st-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/st-rust.log" 2>&1 & RS=$!
WORKERS=()
for w in "geometry@fake1 0" "geometry@fake2 0.5" "celery@other 0"; do
  # shellcheck disable=SC2086
  PYTHONPATH="$ROOT/src" "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_geometry_worker.py" $w \
    >"$LOGS/st-worker-${w%% *}.log" 2>&1 & WORKERS+=($!)
done
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS "${WORKERS[@]}" 2>/dev/null || true; rm -f "${PREFIXED:-}"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for w in geometry@fake1 geometry@fake2 celery@other; do
  for _ in $(seq 1 60); do grep -q listening "$LOGS/st-worker-$w.log" 2>/dev/null && break; sleep 1; done
  grep -q listening "$LOGS/st-worker-$w.log" || { echo "worker $w did not start" >&2; exit 2; }
done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, io, json, os, random, re, sys, threading, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-0000000000ff", "not-a-uuid",
          "0A5E0000-0000-4000-8000-000000000001"]
WORKERS = ["geometry@fake1", "geometry@fake2", "celery@other"]
r = random.Random(int(os.environ.get("SEED", "47")))
Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = os.environ.get("REDIS_KEY_PREFIX", "")


# ------------------------------------------------------------------------------------------------ the part, at random
def check_of(sid, now):
    facts = {"size_mm": [120.5, 40.0, 3.25], "bodies": r.choice([1, 2, 145]), "unit": "mm",
             "notes": r.choice([[], ["W\u00e4rmetauscher \u2713"], ["a\nb", "\"q\""]]),
             **r.choice([{}, {"big": 10 ** 25}, {"tiny": 1e-7, "huge": 1e22}, {"neg": -0.0}, {"odd": {"$int": "7"}}])}
    pick = r.choice(["none", "pending", "pending", "preview", "kept", "scouted", "scouted", "scouted", "ready", "failed",
                     "odd"])
    base = {"session_id": sid, "written_at": now - r.choice([1, 30, 900])}
    if pick == "none":
        return None
    if pick == "pending":
        return {"status": "pending", **base, "soft_limit_s": 600, "hard_limit_s": 660, "size_bytes": 123456}
    if pick in ("preview", "kept"):
        return {"status": "scouted", **base, "named": False, "facts": facts, "proposal": {"openings": []},
                "snapshots": [], "skin_key": f"sessions/{sid}/geometry_check/skin.json",
                "preview": "running" if pick == "preview" else "kept", "preview_at": round(now - 5, 3),
                **({"reason": "the drawing took too long"} if pick == "kept" else {})}
    if pick == "scouted":
        extra = r.choice([{}, {"seconds": 41.2, "reason": "old", "retry": "scout", "step": "scout", "timed_out": True},
                          {"named": True}])
        rec = {"status": "scouted", "named": False, **base, "facts": facts,
               "proposal": {"part": "Bracket", "openings": [{"id": 1, "role": "inlet"}]}, "snapshots": ["a.png"], **extra}
        if r.random() < 0.3:  # "named" first: the record keeps its place
            rec = {"named": True, **rec}
        return rec
    if pick == "ready":
        return {"status": "ready", **base, "facts": facts, "named": True}
    if pick == "failed":
        return {"status": "failed", **base, "reason": "the worker drawing your part stopped", "retry": "scout"}
    return r.choice([[1, 2], "text", 0, None, "", [], {}, {"status": 5}, {"status": ["pending"]}])


def raw_of(value):
    """The bytes a document is kept as: as written, now and then cut off, or a document only Python reads."""
    if isinstance(value, bytes):
        return value
    raw = json.dumps(value).encode()
    pick = r.random()
    if pick < 0.04:
        return raw[:-2] if len(raw) > 2 else b"{"
    if pick < 0.06:
        return b"\xef\xbb\xbf" + raw                       # a BOM: Python's json.loads reads it
    if pick < 0.07:
        return b"[" * 3000 + b"]" * 3000                   # nested past the front door's reader
    return raw


def case_of(sid, now):
    check = check_of(sid, now)
    naming = r.choice([None, None, {"session_id": sid, "purpose_text": "a bracket", "requested_at": now - 3},
                       {"session_id": sid, "withdrawn": True, "withdrawn_at": now - 1}, {"withdrawn": 0}, [1], "x"])
    marker = r.choice([None, None, {"sha": "a", "state": "reading", "since": now - 9, "beat": now - 2, "scale_to_m": 0.001},
                       {"sha": "b", "state": "queued", "since": now - 1}, {"state": "waits_check", "since": now - 3},
                       {"state": "done", "since": 1.0}, {"state": "failed", "why": "x", "stopped": False}, [1], "s"])
    turns = r.choice([None, None, {"turns": [{"key": "k1", "began": now - 5}], "running": {"key": "k1", "at": now - 2}}])
    replies = {w: r.choice([{"ended": []}, {"ended": ["t1"]}, {"ended": ["t1", "t2", "t3"]}, {"ended": "abc"},
                            {"ended": 5}, {"ended": None}, {}, "text", None, "raise", {"ended": {"a": 1}}]) for w in WORKERS}
    job = r.random() < 0.12
    return {"sid": sid, "check": check, "naming": naming, "marker": marker, "turns": turns, "replies": replies, "job": job,
            "raws": {name: raw_of(v) for name, v in (("scout.json", check), ("naming.json", naming),
                                                     ("preread.json", marker)) if v is not None}}


def put(k, raw):
    store.put_object(BUCKET, k, io.BytesIO(raw), len(raw))


def folders(sid):
    return [f"sessions/{sid}/geometry_check/", f"sessions/{sid}/engineer/"]


def objects(sid):
    out = {}
    for f in folders(sid):
        for o in store.list_objects(BUCKET, prefix=f, recursive=True):
            got = store.get_object(BUCKET, o.object_name)
            out[o.object_name] = (got.headers.get("Content-Type"), got.read())
    return out


def clear(sid):
    for name in objects(sid):
        store.remove_object(BUCKET, name)


async def apply(db, case, jobs):
    sid = case["sid"]
    clear(sid)
    await db.execute("UPDATE chat_sessions SET job_id = $2 WHERE id = $1", uuid.UUID(sid),
                     r.choice(jobs) if case["job"] and jobs else None)
    gc, en = folders(sid)
    for name, raw in case["raws"].items():
        put((en if name == "preread.json" else gc) + name, raw)
    if case["turns"] is not None:
        put(en + "turns.json", json.dumps(case["turns"]).encode())
    for w, reply in case["replies"].items():
        Q.set(f"check-stop:reply:{w}", json.dumps(reply))


# ------------------------------------------------------------------------------------------------ what reached the broker
SEEN, LOCK = [], threading.Lock()


def monitor():
    with Q.monitor() as m:
        for cmd in m.listen():
            with LOCK:
                SEEN.append((f"{cmd.get('client_address')}:{cmd.get('client_port')}", cmd["command"]))


threading.Thread(target=monitor, daemon=True).start()
time.sleep(0.5)
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
QUIET = ("PING", "CLIENT", "SELECT", "HELLO", "AUTH", "INFO")


def window(n, mark):
    """The commands between this ask's two marks."""
    for _ in range(200):
        with LOCK:
            ends = [i for i, (_, c) in enumerate(SEEN) if c == f"GET check-stop:end:{n}:{mark}"]
            if ends:
                begin = next(i for i, (_, c) in enumerate(SEEN) if c == f"GET check-stop:begin:{n}:{mark}")
                got = SEEN[begin + 1:ends[0]]
                del SEEN[:ends[0] + 1]
                return got
        time.sleep(0.05)
    raise RuntimeError("the monitor lost the marks")


def decoded(cmd):
    """A command with each base64 message body written out."""
    return re.sub(r'"body": "([A-Za-z0-9+/=]*)"',
                  lambda m: '"body": ' + json.dumps(base64.b64decode(m[1]).decode("utf-8", "replace")), cmd)


def broker(seen):
    """(the asker's commands in order, the workers' answers sorted), fresh ids, times and clocks blanked."""
    pidbox = {c for c, cmd in seen if "pidbox" in cmd}
    kept = [(c, cmd) for c, cmd in seen if c in pidbox and not cmd.startswith(QUIET)]
    workers = {c for c, cmd in kept if cmd.startswith(("SMEMBERS", "LPUSH"))}
    asker = [decoded(cmd) for c, cmd in kept if c not in workers]
    answers = sorted(decoded(cmd) for c, cmd in kept if c in workers and "pidbox" in cmd)
    names = {}
    blank = lambda text: re.sub(r'(\\?"(?:clock|expires)\\?": )[0-9.e+-]+', r"\1<n>",
                                UUID.sub(lambda m: names.setdefault(m[0], f"<id{len(names)}>"), text))
    return [blank(x) for x in asker], [blank(x) for x in answers]


# ------------------------------------------------------------------------------------------------ the asks
def ask(port, sid):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/geometry/{sid}/check/stop", data=b"", method="POST",
                                 headers={"X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


AFRESH = [(rb"17[0-9]{8}\.[0-9]+", b"<now>"), (rb"17[0-9]{8}", b"<now>")]


def afresh(raw):
    for pat, to in AFRESH:
        raw = re.sub(pat, to, raw)
    return raw


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    jobs = [row["id"] for row in await db.fetch("SELECT id FROM simulation_jobs")]
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/check/stop" in l]
    bad, asked, statuses, rust, ended, published = 0, 0, {}, {}, {}, 0
    for rnd in range(int(e.get("ROUNDS", "70"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 5 == 0 else [])
        for sid in sids:
            case = case_of(sid if sid in OWN else OWN[0], time.time())
            got = []
            for side, port in (("python", 18100), ("rust", 18200)):
                await apply(db, case, jobs)
                had = len(lines())
                Q.get(f"check-stop:begin:{asked}:{side}")
                answer = await asyncio.to_thread(ask, port, sid)
                Q.get(f"check-stop:end:{asked}:{side}")
                seen = broker(window(asked, side))
                left = {k: (kind, afresh(v)) for k, (kind, v) in objects(case["sid"]).items()}
                got.append((answer, left, seen, len(lines()) == had))
            (pa, pl, ps, _), (ra, rl, rs, by_rust) = got
            asked += 1
            statuses[pa[0]] = statuses.get(pa[0], 0) + 1
            k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
            rust[k] = rust.get(k, 0) + 1
            if pa[0] == 200:
                n = json.loads(pa[2])["ended"]
                ended[n] = ended.get(n, 0) + 1
            published += any(c.startswith("PUBLISH") for c in ps[0])
            if not (pa == ra and pl == rl and ps == rs):
                bad += 1
                if bad < 8:
                    print("DIFF", rnd, sid, json.dumps({k: v for k, v in case.items() if k != "raws"}, default=repr)[:1200],
                          "\n  python", pa, "\n  rust  ", ra)
                    if pl != rl:
                        print("  left python", pl, "\n  left rust  ", rl)
                    if ps != rs:
                        print("  broker python", json.dumps(ps, indent=1)[:3000], "\n  broker rust  ", json.dumps(rs, indent=1)[:3000])
    await db.close()
    why = {}
    for line in open(os.path.join(e.get("CHECK_TMP", "/tmp"), "st-rust.log"), errors="replace"):
        if "check stop: left to Python" in line:
            w = line.rsplit(": ", 1)[-1].strip()[:60]
            why[w] = why.get(w, 0) + 1
    print(f"handed to Python: {why}")
    print(f"ended counts answered: {dict(sorted(ended.items()))}; asks that reached the broker: {published}")
    print(f"asked {asked}, statuses {statuses}, differ {bad}; {rust}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
