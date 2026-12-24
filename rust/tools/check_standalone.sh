#!/usr/bin/env bash
# The operator's standalone re-run with the route live (CAD_REPAIR_STANDALONE_JOBS=live):
# `POST /api/v1/admin/repair/jobs/{job_id}/standalone` (api/v1/admin_repair.run_standalone). The Rust front door answers
# it in units/repair_job_state.rs (the goal through repair-goal-rs, the dispatch through units/run_dispatch.rs and
# queue.rs); this asks Python and Rust the same and compares what each did.
#
# Before each ask a job is written at random: its status (mostly running or parked), its tenant, whether a submission
# was recorded, and a dispatch payload (a valid one, one already carrying a repair goal, one the run contract refuses -
# an unknown key, an old schema version - none, empty, a list, a list of pairs, a text, one nested deep). The ask names
# the job (as written, in capitals, without hyphens, in braces, as a urn, an unknown id, not an id at all, escaped), its
# body a goal (standalone, meshing, off, padded, misspelt, too long, absent, not a text), a threshold (none, 0, ints,
# small and large floats, -0.0, negative, over the bound, a text) and an actor, and the admin key (right, wrong, none).
# MARKED (0.3) of the valid payloads hold values serde cannot (ints past 64 bits, dicts that read like the store's
# markers, texts and lists saferepr cuts, deep nesting): the tally says how many of those Rust dispatched.
# Now and then the Celery queue `simulation_jobs` is made a Redis string, so the launch fails after the commit (Python's
# 500, the job left pending with its goal).
#
# The same ask goes to the Python API alone and to the Rust front door, the job and the queue put back between the two.
# Compared per ask: status and body bytes; the job's row (status, dispatch payload as stored, the submission record,
# whether it was touched); each message put on `simulation_jobs` byte for byte (its body decoded; the process's own
# `origin`, `reply_to` and `delivery_tag` aside); how many messages each Celery queue gained; the other Redis keys made
# or removed; and the rate limiter's counts. The tally says how many asks Rust answered and how many it left to Python.
# Needs the recording stack up. ROUNDS (300), SEED (43), PY_PORT (18332), RS_PORT (18432). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PY_PORT="${PY_PORT:-18332}" RS_PORT="${RS_PORT:-18432}"
SA_ENV="$(mktemp -p "$LOGS" standalone-env.XXXX)"
# the route live; the launcher is Celery
{ grep -v '^CAD_REPAIR_STANDALONE_JOBS=\|^PIPELINE_BACKEND=' "$ENV_FILE"
  echo 'CAD_REPAIR_STANDALONE_JOBS=live'; echo 'PIPELINE_BACKEND=celery'; } > "$SA_ENV"
set -a; . "$SA_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$SA_ENV" FALLBACKS="$LOGS/standalone-fallbacks.log" ROOT PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
# each server in a session of its own, so that on the way out every process of both is killed
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/sa-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/sa-rust.log" 2>&1 & RS=$!
stop() {
  kill $PY $RS 2>/dev/null || true
  for _ in $(seq 1 10); do kill -0 $PY 2>/dev/null || kill -0 $RS 2>/dev/null || break; sleep 1; done
  for s in $PY $RS; do pkill -9 -s "$s" 2>/dev/null || true; done
}
# the database goes back to the seed afterwards: what this check wrote must not reach the next check
trap 'stop; rm -f "$SA_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, json, os, random, re, sys, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis

e = os.environ
ADMIN = e["ADMIN_API_KEY"]
ORG_A, ORG_B = "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
JOB = "0de3c000-0000-4000-8000-00000000000a"
SESSION = "0a5e0000-0000-4000-8000-000000000001"
r = random.Random(int(e.get("SEED", "43")))
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = e.get("REDIS_KEY_PREFIX", "")
QUEUES = ["simulation_jobs", "geometry_checks", "engineer_talk", "celery", "studies", "study_builds", "study_workers"]
RUNS = f"{PREFIX}simulation_jobs"


#: MARKED (0.3) of the payloads that reach the dispatch carry, in their engine parameters, values a stored document holds
#: and serde cannot (rust/app/src/stored_json.rs reads them into markers queue.rs writes as Celery does): ints past 64
#: bits (one spelled 1e400 in the JSON), dicts of the document's own that read like a marker (the engine parameters
#: themselves now and then), texts and lists past saferepr's 1024 characters, nesting past its three levels.
MARKED = float(e.get("MARKED", "0.3"))
MARKER_LIKE = [{"$int": "1"}, {"$int": {"k": "v"}}, {"$utf16": [104, 105]}, {"$num": "NaN"}, {"$num": "x"},
               {"$object": {"a": 1}}, {"$codepoints": [104]}, {"$tuple": [1, 2]}, {"$set": [1]}, {"$float": "1.0"},
               {"$dict": [[1, 2]]}, {"$bytes": [1]}, {"$repr": "X", "text": "X()"}, {"$object": "Foo", "attrs": {}}]
BIGNUM = "__1e400__"  # written as 1e400 in the stored JSON (`stored`)
LAST_MARKED = [False]


def marked_value(d=0):
    p = r.random()
    if p < 0.22:
        return r.choice([12345678901234567890123, -98765432109876543210, 2**63, 2**64 + 7, -2**63 - 1, 10**40,
                         int("9" * r.randint(19, 200))])
    if p < 0.44:
        return r.choice(MARKER_LIKE)
    if p < 0.52:
        return " ".join(r.choice(["tail", "it's", "é ü", "x" * 30]) for _ in range(r.randint(150, 400)))
    if p < 0.6:
        return list(range(r.randint(100, 400)))
    if p < 0.62:
        return BIGNUM
    if d < 6 and p < 0.82:
        return {r.choice(["n", "$int", "it's", "deep"]) + str(i): marked_value(d + 1) for i in range(r.randint(1, 3))}
    if d < 6:
        return [marked_value(d + 1) for _ in range(r.randint(1, 3))]
    return 12345678901234567890123


def marked(base):
    """`base` with values only a stored document holds in its engine parameters (LAST_MARKED says so)."""
    LAST_MARKED[0] = True
    if r.random() < 0.1:
        base["engine_params"] = dict(r.choice(MARKER_LIKE))
    else:
        base["engine_params"] = {**base["engine_params"], **{f"m{i}": marked_value() for i in range(r.randint(1, 4))}}
    return base


def stored(payload):
    """The payload as the column is written: JSON, BIGNUM spelled 1e400."""
    return None if payload is None else json.dumps(payload).replace(json.dumps(BIGNUM), "1e400")


def a_payload():
    LAST_MARKED[0] = False
    base = {"schema_version": 2, "job_id": JOB, "owner_id": "recorder-user", "session_id": SESSION,
            "domain": "bracket", "purpose": "fea", "user_notes": "keep the bore", "request_txt": "mesh it ✓",
            "engine_params": {"element_order": 2, "size_mm": 1.5, "flags": [True, None]}}
    roll = r.random()
    if roll < 0.15:
        base["repair_goal"] = r.choice(["meshing", {"goal": "standalone", "auto_accept_repairs": True}, "off"])
    elif roll < 0.2:
        base["repair_directives"] = [{"op": "sew_faces", "targets": ["fp-old"], "source": "replay", "item_id": ""}]
    elif roll < 0.25:
        base["not_a_run_key"] = 1
    elif roll < 0.28:
        base["schema_version"] = 1
    elif roll < 0.32:
        return None
    elif roll < 0.35:
        return {}
    elif roll < 0.37:
        return []
    elif roll < 0.39:
        return [["schema_version", 2], ["job_id", JOB]]
    elif roll < 0.41:
        return "a text"
    elif roll < 0.43:
        base["engine_params"] = {"deep": json.loads("[" * 230 + "]" * 230)}
    elif roll < 0.5:
        base["engine_params"] = {"tol": 1e-05, "big": 123456789012345678901234567890, "looks": {"$num": "x"},
                                 "neg": -0.0}
    return marked(base) if r.random() < MARKED else base


def a_path():
    u = uuid.UUID(JOB)
    return r.choice([JOB] * 14 + [JOB.upper(), u.hex, "{" + JOB + "}", "urn:uuid:" + JOB,
                                  "0de3c000-0000-4000-8000-0000000000ff", "not-a-job", "%7B" + JOB + "%7D"])


def a_body():
    b = {}
    goal = r.choice(["standalone"] * 6 + ["meshing", "off", "  standalone\t", "Standalone", "benchmark", "", None,
                                          "x" * 33, 5, "\u3000standalone\x1c", "it's", 'say "x" é\u200b'])
    if goal is not None:
        b["goal"] = goal
    dev = r.choice([None, None, None, 0, 0.0, 0.25, 0.5, 1, 1.0, 1e-05, 0.30000000000000004, -0.0, -0.5, 1.5, 2,
                    12345678901234567890, "0.5", True, "absent"])
    if dev != "absent":
        b["auto_accept_deviation_mm"] = dev
    actor = r.choice(["ops-ana", "", "  Ana Ops ✓ ", "a" * 256, "a" * 257, None, "absent"])
    if actor != "absent":
        b["actor"] = actor
    if r.random() < 0.06:
        # number spellings json.dumps never writes
        return r.choice([b'{"goal": "standalone", "auto_accept_deviation_mm": -0}',
                         b'{"auto_accept_deviation_mm": 1e-400}', b'{"auto_accept_deviation_mm": -1e-400}',
                         b'{"auto_accept_deviation_mm": 123456789012345678901234567890}',
                         b'{"auto_accept_deviation_mm": 5e-1, "actor": "x"}'])
    if r.random() < 0.03:
        return b"[1, 2]"
    if r.random() < 0.03:
        return b'{"goal": "standalone", "auto_accept_deviation_mm": NaN}'
    return json.dumps(b).encode()


def a_case():
    return {"status": r.choice(["running"] * 6 + ["pending_review"] * 6 + ["pending", "succeeded", "failed", "cancelled",
                                                                        "queued"]),
            "org": r.choice([ORG_A, ORG_B]), "payload": a_payload(), "marked": LAST_MARKED[0],
            "submitted": r.random() < 0.5,
            "path": a_path(), "body": a_body(),
            "key": r.choice([ADMIN] * 18 + ["wrong-key", None]), "broken_queue": r.random() < 0.06,
            "ctype": r.choice(["application/json"] * 30 + ["text/plain", "application/json; charset=utf-8"])}


async def apply(db, case):
    await db.execute("DELETE FROM simulation_jobs WHERE id = $1", uuid.UUID(JOB))
    await db.execute(
        "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, "
        "current_attempt, workspace_purged, geometry_source_id, pipeline_backend, dispatch_payload, "
        "pipeline_dispatch_state, pipeline_submitted_at) VALUES ($1, 'recorder-user', $2, $3::jobstatus, "
        "'2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00', '2026-03-05 10:01:00+00', 1, false, "
        "'0a90e000-0000-4000-8000-000000000001', 'local', $4::jsonb, $5::text, "
        "CASE WHEN $5::text IS NULL THEN NULL ELSE '2026-03-05 10:00:30+00'::timestamptz END)",
        uuid.UUID(JOB), uuid.UUID(case["org"]), case["status"],
        stored(case["payload"]), "submitted" if case["submitted"] else None)
    Q.delete(RUNS)
    if case["broken_queue"]:
        Q.set(RUNS, "not a list")


def keys():
    out = []
    for k in Q.keys("*"):
        name = k.decode(errors="replace")
        if "rl:" in name or "ratelimit" in name or "_kombu.binding." in name \
                or name[len(PREFIX):].split("\x06\x16")[0] in QUEUES:
            continue
        out.append(name)
    return sorted(out)


def counted():
    out = {}
    for k in Q.keys("*rl:*"):
        v = Q.get(k) if Q.type(k) == b"string" else None
        out[k] = int(v) if v and v.isdigit() else 0
    return out


def queued():
    out = {}
    for k in Q.keys(f"{PREFIX}*"):
        name = k.decode(errors="replace")
        base = name[len(PREFIX):].split("\x06\x16")[0]
        if base in QUEUES and Q.type(k) == b"list":
            out[base] = out.get(base, 0) + Q.llen(k)
    return out


def message_seen(raw):
    raw = re.sub(rb'"(origin|reply_to|delivery_tag)": "[^"]*"', rb'"\1": "*"', raw)
    found = re.search(rb'"body": "([A-Za-z0-9+/=]*)"', raw)
    body = base64.b64decode(found.group(1)) if found else b""
    if found:
        raw = raw.replace(found.group(1), b"BODY")
    return raw, body


def launched():
    if Q.type(RUNS) != b"list":
        return ["(queue not a list)"]
    return [message_seen(m) for m in Q.lrange(RUNS, 0, -1)[::-1]]


def ask(port, case):
    headers = {"Content-Type": case["ctype"]}
    if case["key"] is not None:
        headers["X-Admin-Key"] = case["key"]
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/admin/repair/jobs/{case['path']}/standalone",
                                 data=case["body"], method="POST", headers=headers)
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.headers.get("Content-Type"), res.read()


async def row(db):
    j = await db.fetchrow(
        "SELECT status::text, dispatch_payload::text AS payload, pipeline_dispatch_state, pipeline_backend, "
        "pipeline_submitted_at IS NULL AS unsubmitted, pipeline_launch_error, "
        "updated_at <> '2026-03-05 10:20:00+00' AS touched, ended_at IS NULL AS open FROM simulation_jobs WHERE id = $1",
        uuid.UUID(JOB))
    return dict(j) if j else None


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/standalone" in l]
    bad, by, tally, marks = 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "300"))):
        case = a_case()
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            await apply(db, case)
            had, k0, c0, q0 = len(lines()), set(keys()), counted(), queued()
            answer = await asyncio.to_thread(ask, port, case)
            await asyncio.sleep(0.2)
            k1, c1, q1 = set(keys()), counted(), queued()
            grown = {q: q1.get(q, 0) - q0.get(q, 0) for q in set(q0) | set(q1) if q1.get(q, 0) != q0.get(q, 0)}
            got.append((answer, await row(db), launched(), grown,
                        (sorted(k1 - k0), sorted(k0 - k1), sum(n - c0.get(k, 0) for k, n in c1.items())),
                        len(lines()) == had))
            Q.delete(RUNS)
        (pa, prow, pmsg, pq, pk, _), (ra, rrow, rmsg, rq, rk, by_rust) = got
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        by[k] = by.get(k, 0) + 1
        if case["marked"]:
            marks[k] = marks.get(k, 0) + 1
        what = (json.loads(pa[2]).get("detail", "") or "")[:30] if pa[0] != 200 and pa[2].startswith(b"{") else "-"
        tally[f"{pa[0]} {what}"] = tally.get(f"{pa[0]} {what}", 0) + 1
        if not (pa == ra and prow == rrow and pmsg == rmsg and pq == rq and pk == rk):
            bad += 1
            if bad < 8:
                print("DIFF", rnd, case["path"], case["body"][:160], "\n  python", pa, "\n  rust  ", ra)
                if prow != rrow:
                    print("  row python", prow, "\n  row rust  ", rrow)
                if pmsg != rmsg:
                    for a, b in zip(pmsg, rmsg):
                        for part, (x, y) in (("envelope", (a[0], b[0])), ("body", (a[1], b[1]))):
                            if x != y:
                                at = next((i for i, (c, d) in enumerate(zip(x, y)) if c != d), min(len(x), len(y)))
                                print(f"  celery {part} differs at {at}:\n    python", x[max(0, at - 120):at + 120],
                                      "\n    rust  ", y[max(0, at - 120):at + 120])
                    if len(pmsg) != len(rmsg):
                        print("  celery python", len(pmsg), "messages, rust", len(rmsg))
                if pq != rq or pk != rk:
                    print("  queues/keys python", pq, pk, "\n  queues/keys rust  ", rq, rk)
    await db.close()
    rust_runs = by.get("Rust answered 200", 0)
    print(f"asked {sum(by.values())}, differ {bad}; {dict(sorted(by.items()))}; {dict(sorted(tally.items()))}")
    print(f"payloads holding a stored marker's value: {dict(sorted(marks.items()))}")
    if not rust_runs:
        print("NOTHING CHECKED: none of Rust's answers was a re-run dispatched")
        return 1
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
