#!/usr/bin/env bash
# Cancel a run through the front door: `POST /api/v1/simulation/{job_id}/cancel` (api/v1/simulation.cancel_job,
# application/job_cancel.cancel_job). Before each ask the run is written at random:
#   - its row: every jobstatus, its tenant (the caller's organisation, another, none), its owner, its cancel reason, its
#     attempt counter and execution generation, a worker's token held or not, and its dispatch payload (none, empty, not
#     a dict, the approved intent's fields in every type, a session id or none - a run of a part is Python's);
#   - the execution fence's mirror in Redis (the holder's fingerprint, another value, none), the stream's operation keys
#     (the closing already announced or not), the repair review's parks (open, closed, several) and the outbox rows the
#     run already has (none, one not yet announced with a payload in any shape, one announced, more than the four a
#     delivery takes), and now and then a dispatch landing while the cancel waits for the row (the payload gains a
#     session id: a job of a part, handed to Python, a count Rust made given back);
# and a `CancelIn` body (none, empty, a reason with every kind of whitespace and length or a NUL, a valid body past
# 1 MiB, bodies pydantic refuses or Python's to judge), with credentials. The same request is asked of the Python API alone and of the Rust front door,
# the run put back between the two: status and body must be the same bytes, and so must what each side leaves - the
# job's row (times as set or not, changed or not), the parks, the outbox rows (the record's `finalized_at` aside), the
# job's event log and keys in Redis (the closing's `ts` aside) and the commands that reached Redis for the run: the
# fence revoke, the closing's emit and the Celery revoke broadcast on the pidbox fanout channel (its message decoded;
# fresh ids, times and the Lamport clock aside), and how many times the request was counted (rate-limit INCRs less
# the DECRs that gave a count back). The tally says how many Rust answered itself.
# Needs the recording stack up and rust/app built (target/debug/run_api, or RUN_API=<binary>). Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
PY_PORT="${PY_PORT:-18700}" RS_PORT="${RS_PORT:-18800}"
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/cancel-fallbacks.log" ROOT CHECK_TMP="$LOGS" PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/cn-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/cn-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"

PYTHONPATH="$ROOT/src" "$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, json, os, random, re, sys, threading, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from meshpipeline.contracts.event_stream import fence_fingerprint

ORG_A, ORG_B = "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
JOBS = [f"0c4ce000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
MISSING = "0c4ce000-0000-4000-8000-0000000000ff"
SID = "0d5e5000-0000-4000-8000-000000000001"
TOKEN = "0f0f0000-0000-4000-8000-000000000009"
STATUSES = ["running"] * 6 + ["pending"] * 3 + ["queued", "queued", "pending_review", "pending_review", "pending_review",
                                                 "succeeded", "failed", "cancelled"]
ENGINES = ["snappy", "gmsh", "netgen", "cfmesh", " Gmsh ", "calculix", "", "nope", None, 5]
r = random.Random(int(os.environ.get("SEED", "41")))
PREFIX = os.environ.get("REDIS_KEY_PREFIX", "")
k = lambda name: f"{PREFIX}{name}"
Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))


def payload():
    roll = r.random()
    if roll < 0.10:
        return None
    if roll < 0.17:
        return {}
    if roll < 0.25:
        return r.choice([[1, 2], "payload", 3, True, [], "", 0, False, [{"mesh_engine": "gmsh"}]])
    p = {}
    for key, pool in (("mesh_engine", ENGINES), ("engine", ENGINES), ("purpose", ["cfd", "fea", "", None, 3]),
                      ("dimensionality", ["3d", "2d", "", None]), ("approved_snapshot_id", ["snap-1a2b", "", None, 42]),
                      ("job_id", ["0c4ce000-0000-4000-8000-000000000001"]), ("owner_id", ["recorder-user"])):
        if r.random() < 0.5:
            p[key] = r.choice(pool)
    if r.random() < 0.35:
        # a run of a part: Python's on both sides (the follow-up and the workspace's hooks)
        p["session_id"] = r.choice([SID, SID, "5", 5, True])
    elif r.random() < 0.3:
        p["session_id"] = r.choice(["", None, 0, False, []])
    return p


ODD_PAYLOADS = [{"closing_message": "An earlier closing."}, {"closing_message": 5}, {"closing_message": None}, {},
                {"closing_message": {"a": [1, None]}}, [["closing_message", "pairs"]], ["ab"], [1, 2], "abc", 3,
                {"closing_message": "é ✓ line\nnext"}]


def a_case(job):
    status = r.choice(STATUSES)
    held = r.random() < 0.6
    gen = r.choice([0, 0, 1, 3])
    return {
        "job": job, "status": status, "org": r.choice([ORG_A] * 6 + [ORG_B, None]),
        "owner": r.choice(["recorder-user"] * 9 + ["someone-else"]), "payload": payload(),
        "reason": r.choice([None] * 4 + ["changed my mind", "", "  wrong part  "]),
        "attempt": r.choice([0, 1, 2, -1]), "gen": gen, "token": TOKEN if held else None,
        "fence": r.choice(["holder", "holder", "other", None]) if held else r.choice([None, "other"]),
        "announced": r.random() < 0.15,
        # a dispatch landing while the cancel waits for the row: the payload gains a session id under a lock taken
        # before the ask and released after it, so the cancel reads it only once it holds the row
        "race": r.random() < 0.12,
        "parks": [r.choice(["open", "open", "closed"]) for _ in range(r.choice([0, 0, 1, 1, 2]))],
        "outbox": [(r.choice(["terminal:" + job, f"terminal:{job}:old{i}"]), r.choice(ODD_PAYLOADS),
                    r.random() < 0.3) for i in range(r.choice([0, 0, 0, 1, 1, 2, 5]))],
    }


REASONS = ["", "Wrong part uploaded", "  wrong mesh size, restarting  ", "\u3000stop\u2003", "\x1c\x1dfine\x1f",
           "a" * 500, "a" * 501, "é" * 500, "x" + " " * 499, "😀 stop", "\ttab\nnewline\r", "\u0085next\u00a0",
           "nul \x00 inside"]


def a_body():
    """(bytes, content type)."""
    roll = r.random()
    if roll < 0.25:
        return b"", None
    if roll < 0.85:
        b = {} if r.random() < 0.15 else {"reason": r.choice(REASONS)}
        return json.dumps(b, ensure_ascii=r.random() < 0.5).encode(), r.choice(
            ["application/json"] * 6 + ["application/json; charset=utf-8"])
    return r.choice([(b'{"reason": null}', "application/json"), (b'{"reason": 5}', "application/json"),
                     (b"[]", "application/json"), (b"{", "application/json"), (b'{"reason": "x"}', "text/plain"),
                     (b'{"reason": "\\ud800"}', "application/json"), (b'{"reason": "a", "other": 1}', "application/json"),
                     (json.dumps({"reason": "big", "pad": "a" * 2_000_000}).encode(), "application/json")])


def ask(port, job, body, ctype, user):
    headers = {"Content-Type": ctype} if ctype else {}
    if user:
        headers["X-User-Id"] = user
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{job}/cancel", data=body or None,
                                 method="POST", headers=headers)
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


def job_keys(job):
    return [k(f"jobs:{job}:{n}") for n in ("eventseq", "eventlog", "eventops", "eventfence")]


async def apply(db, case):
    await db.execute("DELETE FROM simulation_jobs WHERE id::text LIKE '0c4ce000-%'")
    for j in JOBS:
        Q.delete(*job_keys(j))
    job = case["job"]
    if job not in JOBS:
        return
    for j in JOBS:
        mine = j == job
        c = case if mine else {"status": "succeeded", "org": ORG_A, "owner": "recorder-user", "payload": None,
                               "reason": None, "attempt": 1, "gen": 0, "token": None}
        await db.execute(
            "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, "
            "ended_at, current_attempt, workspace_purged, geometry_source_id, dispatch_payload, pipeline_backend, "
            "cancel_reason, execution_generation, active_worker_token, lease_expires_at) "
            "VALUES ($1, $2, $3, $4::jobstatus, '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00', "
            "'2026-03-05 10:01:00+00', NULL, $5, false, '0a90e000-0000-4000-8000-000000000001', $6::jsonb, 'celery', "
            "$7, $8, $9, '2026-03-05 10:30:00+00')",
            uuid.UUID(j), c["owner"], uuid.UUID(c["org"]) if c["org"] else None, c["status"], c["attempt"],
            json.dumps(c["payload"]) if c["payload"] is not None else None, c["reason"], c["gen"],
            uuid.UUID(c["token"]) if c["token"] else None)
    for i, status in enumerate(case["parks"]):
        await db.execute(
            "INSERT INTO repair_review_parks (id, job_id, created_at, status, closed_at, closed_by, kept_operations, "
            "source_sha256, geometry_session_id) VALUES ($1, $2, $3::text::timestamptz, $4, $5::text::timestamptz, $6, '[]', "
            "'aa11', $7)",
            uuid.UUID(f"0c4a0000-0000-4000-8000-00000000000{i}"), uuid.UUID(job),
            f"2026-03-05 10:1{i}:00+00", status, None if status == "open" else "2026-03-05 10:15:00+00",
            None if status == "open" else "run", SID)
    for i, (dedup, body, published) in enumerate(case["outbox"]):
        await db.execute(
            "INSERT INTO terminal_outbox (id, job_id, execution_generation, terminal_status, final_result_schema_version, "
            "event_payload, dedup_key, created_at, publish_attempts, published_at) VALUES ($1, $2, 0, 'failed', 5, "
            "$3::jsonb, $4, $5::text::timestamptz, 2, $6::text::timestamptz) ON CONFLICT (dedup_key) DO NOTHING",
            uuid.UUID(f"0c40b000-0000-4000-8000-00000000000{i}"), uuid.UUID(job), json.dumps(body), dedup,
            f"2026-03-05 10:2{i}:00+00", "2026-03-05 10:25:00+00" if published else None)
    if case["fence"] == "holder":
        Q.set(k(f"jobs:{job}:eventfence"), fence_fingerprint(job, case["gen"], case["token"]))
    elif case["fence"] == "other":
        Q.set(k(f"jobs:{job}:eventfence"), "not-this-claim")
    if case["announced"]:
        Q.sadd(k(f"jobs:{job}:eventops"), f"terminal:{job}")


async def race(case):
    """The row locked from another connection now; its payload given a session id and committed a moment later."""
    e = os.environ
    conn = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                                 user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                                 database=e.get("POSTGRES_DB", "meshpipeline"))
    tr = conn.transaction()
    await tr.start()
    await conn.execute("SELECT 1 FROM simulation_jobs WHERE id = $1 FOR UPDATE", uuid.UUID(case["job"]))

    async def land():
        await asyncio.sleep(1.0)
        await conn.execute("UPDATE simulation_jobs SET dispatch_payload = $2::jsonb WHERE id = $1",
                           uuid.UUID(case["job"]), json.dumps({"session_id": SID, "mesh_engine": "gmsh"}))
        await tr.commit()
        await conn.close()
    return asyncio.ensure_future(land())


# ------------------------------------------------------------------------------------------------ what reached Redis
SEEN, LOCK = [], threading.Lock()


def monitor():
    with Q.monitor() as m:
        for cmd in m.listen():
            with LOCK:
                SEEN.append(cmd["command"])


threading.Thread(target=monitor, daemon=True).start()
time.sleep(0.5)
UUIDS = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
TS = re.compile(r'(\\*"(?:ts|finalized_at)\\*": \\*")[0-9T:.+-]+')


def window(n, side):
    for _ in range(400):
        with LOCK:
            ends = [i for i, c in enumerate(SEEN) if c == f"GET check-cancel:end:{n}:{side}"]
            if ends:
                begin = next(i for i, c in enumerate(SEEN) if c == f"GET check-cancel:begin:{n}:{side}")
                got = SEEN[begin + 1:ends[0]]
                del SEEN[:ends[0] + 1]
                return got
        time.sleep(0.05)
    raise RuntimeError("the monitor lost the marks")


def decoded(cmd):
    return re.sub(r'"body": "([A-Za-z0-9+/=]*)"',
                  lambda m: '"body": ' + json.dumps(base64.b64decode(m[1]).decode("utf-8", "replace")), cmd)


def blank(text, job):
    names = {job: "<job>"}
    text = re.sub(r'(\\?"(?:clock|expires)\\?": )[0-9.e+-]+', r"\1<n>", text)
    text = TS.sub(r"\1<t>", text)
    return UUIDS.sub(lambda m: names.setdefault(m[0], f"<id{len(names)}>"), text)


def broker(seen, job):
    """The run's commands in order (the fence, the event stream and the pidbox broadcast), then how many times the
    request was counted: each INCR of a rate-limit bucket, less each DECR that gave a count back."""
    kept = [c for c in seen if ("jobs:" in c or "pidbox" in c) and "rl:" not in c]
    counted = sum(1 for c in seen if c.startswith("INCR") and "rl:" in c) - sum(
        1 for c in seen if c.startswith("DECR") and "rl:" in c)
    return [blank(decoded(c), job) for c in kept] + [f"counted {counted}"]


async def left(db, job):
    jobs = [tuple(x) for x in await db.fetch(
        "SELECT id::text, status::text, cancel_reason, current_attempt, execution_generation, "
        "active_worker_token::text, lease_expires_at = '2026-03-05 10:30:00+00' AS lease_kept, "
        "lease_expires_at IS NULL AS lease_null, updated_at = '2026-03-05 10:20:00+00' AS updated_kept, "
        "ended_at IS NULL AS ended_null, final_result::text FROM simulation_jobs ORDER BY id")]
    jobs = [j[:-1] + (blank(j[-1], job) if j[-1] else j[-1],) for j in jobs]
    parks = [tuple(x) for x in await db.fetch(
        "SELECT id::text, status, closed_by, closed_at IS NULL, closed_at = '2026-03-05 10:15:00+00' "
        "FROM repair_review_parks WHERE job_id::text LIKE '0c4ce000-%' ORDER BY id")]
    outbox = [tuple(x) for x in await db.fetch(
        "SELECT (CASE WHEN id::text LIKE '0c40b000-%' THEN id::text ELSE 'new' END), job_id::text, execution_generation, "
        "terminal_status, final_result_schema_version, event_payload::text, dedup_key, publish_attempts, last_error, "
        "published_at IS NULL, published_at = '2026-03-05 10:25:00+00', locked_at IS NULL "
        "FROM terminal_outbox WHERE job_id::text LIKE '0c4ce000-%' ORDER BY dedup_key")]
    outbox = [o[:5] + (blank(o[5], job),) + o[6:] for o in outbox]
    stream = {}
    for key in job_keys(job):
        t = Q.type(key)
        stream[key] = (t, Q.get(key) if t == b"string" else sorted(Q.smembers(key)) if t == b"set"
                       else [blank(x.decode(), job) for x in Q.lrange(key, 0, -1)] if t == b"list" else None,
                       Q.ttl(key) > 0)
    return jobs, parks, outbox, stream


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/cancel" in l]
    bad, asked, statuses, rust, tally = 0, 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "400"))):
        job = r.choice(JOBS * 6 + [MISSING, JOBS[0].upper(), "not-a-uuid"])
        case = a_case(job.lower() if job != "not-a-uuid" else job)
        body, ctype = a_body()
        user = r.choice(["recorder-user"] * 14 + ["other@example.com", None])
        got = []
        for side, port in (("python", int(e["PY_PORT"])), ("rust", int(e["RS_PORT"]))):
            await apply(db, case)
            had = len(lines())
            Q.get(f"check-cancel:begin:{asked}:{side}")
            racer = await race(case) if case["race"] and case["job"] in JOBS else None
            answer = await asyncio.to_thread(ask, port, job, body, ctype, user)
            if racer is not None:
                await racer
            time.sleep(0.05)
            Q.get(f"check-cancel:end:{asked}:{side}")
            seen = broker(window(asked, side), case["job"])
            got.append((answer, await left(db, case["job"]), seen, len(lines()) == had))
        (pa, pl, ps, _), (ra, rl, rs, by_rust) = got
        asked += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        how = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        rust[how] = rust.get(how, 0) + 1
        if case["race"] and case["job"] in JOBS:
            tally["raced"] = tally.get("raced", 0) + 1
        if pa[0] == 200:
            what = "already cancelled" if b'"already_cancelled":true' in pa[2] else "cancelled"
            tally[what] = tally.get(what, 0) + 1
        if not (pa == ra and pl == rl and ps == rs):
            bad += 1
            if bad < 8:
                print("DIFF", rnd, job, user, case, body[:200], ctype, "\n  python", pa, "\n  rust  ", ra)
                for name, a, b in zip(("job", "parks", "outbox", "stream"), pl, rl):
                    if a != b:
                        print(f"  {name} python", a, f"\n  {name} rust  ", b)
                if ps != rs:
                    print("  redis python", ps, "\n  redis rust  ", rs)
    await db.close()
    print(f"asked {asked}, statuses {statuses}, differ {bad}; {rust}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
