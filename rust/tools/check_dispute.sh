#!/usr/bin/env bash
# A change or a second look sent on a finished run through the front door: `POST /api/v1/simulation/{job_id}/dispute`
# (api/v1/simulation.dispute_job -> send_change -> _to_opus). Before each ask the run is written at random:
#   - its status (every jobstatus), its tenant (the caller's organisation, another, none) and its dispatch payload
#     (none, empty, not an object, a session id spelled every way uuid.UUID reads or refuses, and the run's kind as
#     run-owner-rs's inputs draw it: purposes, dimensionality, flow kinds, shell or solid, model specs, a recorded
#     owner or hand-off, the upload's file);
#   - the conversations: none, one or two whose job_id is the run, one by the payload's session id in the caller's
#     organisation or another's;
# (now and then shaped like the recordings' markers), and a `DisputeIn` body: marks (none to past the limit) with every optional field, words (none, blank by
#   str.isspace, said), both modes, bodies past the 1 MiB the front door reads, and bodies pydantic refuses or converts, other content types, credentials. The
#   same request is asked of the Python API alone and of the Rust front door, the run put back between the two:
#   status and body must be the same bytes, and so must what each side leaves (the run's row, the conversations'
#   columns, the count of runs, the Celery queues). A run whose conversation is kept goes to Python on both sides,
#   where the send-back asks Opus or the kept route's reply writes the card; for those only the status is compared
#   (counted apart). The tally says how many Rust answered itself.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
PY_PORT="${PY_PORT:-18300}" RS_PORT="${RS_PORT:-18400}"
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/dispute-fallbacks.log" ROOT CHECK_TMP="$LOGS" PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/dp-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" "$ROOT/rust/app/target/debug/run_api" >"$LOGS/dp-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, json, os, random, re, sys, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis

ROOT = os.environ["ROOT"]
ORG_A, ORG_B = "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
JOBS = [f"0d15e000-0000-4000-8000-00000000000{i}" for i in range(1, 7)]
MISSING = "0d15e000-0000-4000-8000-0000000000ff"
SID = "0d5e5000-0000-4000-8000-000000000001"      # the session a payload names
LINKED = ["0d5e5000-0000-4000-8000-000000000011", "0d5e5000-0000-4000-8000-000000000012"]
STATUSES = ["succeeded", "succeeded", "succeeded", "failed", "failed", "cancelled", "running", "pending", "queued",
            "pending_review"]
r = random.Random(int(os.environ.get("SEED", "29")))

# the run's kind, as run-owner-rs's recorded inputs draw it (owns' own argument)
KINDS = []
for line in open(os.path.join(ROOT, "rust/run-owner-rs/inputs.jsonl")):
    d = json.loads(line)
    a = d["args"][0] if d.get("args") else None
    if isinstance(a, dict) and "\\ud" not in json.dumps(a) and "\\u0000" not in json.dumps(a):
        KINDS.append(a)
SESSION_IDS = [SID, SID, SID, SID.upper(), SID.replace("-", ""), "{" + SID + "}", "urn:uuid:" + SID, MISSING, "",
               None, 0, 5, "not-a-uuid", [SID], {"id": SID}, True]


def payload():
    roll = r.random()
    if roll < 0.12:
        return None
    if roll < 0.22:
        return {}
    if roll < 0.27:
        return r.choice([[1, 2], "payload", 3, True])
    p = dict(r.choice(KINDS)) if r.random() < 0.8 else {}
    for k in ("session_id",):
        p.pop(k, None)
    if r.random() < 0.6:
        p["session_id"] = r.choice(SESSION_IDS)
    if r.random() < 0.3:
        p["job_id"], p["owner_id"] = "0d15e000-0000-4000-8000-000000000001", "recorder-user"
    if r.random() < 0.1:
        # plain dicts shaped like the recordings' markers (run-owner-rs reads those as Python values)
        p[r.choice(["route_handoff", "run_owner", "purpose", "geometry"])] = r.choice([
            {"$object": {"mesh_as": "solid"}}, {"$codepoints": [111, 112, 117, 115]}, {"$date": "x"},
            {"$tuple": ["opus"]}, {"$utf16": [111, 112, 117, 115]}, {"ref": {"$object": {"suffix_hint": ".ecxml"}}}])
    return p


def a_case(job):
    return {
        "job": job, "status": r.choice(STATUSES), "org": r.choice([ORG_A] * 6 + [ORG_B, None]), "payload": payload(),
        "linked": r.choice([0] * 7 + [1, 1, 2]),
        "named": r.choice([None] * 3 + [ORG_A, ORG_B]),
    }


def flag():
    f = {"x": r.choice([0, 1.5, -2.25, 1e-9, 12345678901234567890]), "y": r.uniform(-50, 50), "z": r.choice([0, 3])}
    for k, pool in (("span", [None, 4.0, 0, 12]), ("patch", ["", "Face_3", "Mid_2", "x" * 200]),
                    ("note", ["", "finer here", "this looks wrong", "é ✓ \u3000"]),
                    ("normal", [None, [0, 0, 1], [0.0, 1.0, 0.0]]),
                    ("faces", [None, [], [{"id": "Face_12", "label": "round Ø15 mm"}], [{"id": "Face_1"}] * 20]),
                    ("ask", [None, "finer", "coarser", "size", "quality", "layers", "look"]),
                    ("size_mm", [None, 0.5, 2, 1e6, 1000000])):
        if r.random() < 0.35:
            f[k] = r.choice(pool)
    if r.random() < 0.05:
        f["extra"] = {"ignored": True}
    return f


BAD_FLAGS = [{"x": "1", "y": 0, "z": 0}, {"x": True, "y": 0, "z": 0}, {"x": 1, "y": 0}, {"x": 1, "y": 0, "z": 0, "span": "4"},
             {"x": 1, "y": 0, "z": 0, "patch": None}, {"x": 1, "y": 0, "z": 0, "normal": [0, 1]},
             {"x": 1, "y": 0, "z": 0, "faces": [{"id": ""}]}, {"x": 1, "y": 0, "z": 0, "faces": [{"id": "F", "label": None}]},
             {"x": 1, "y": 0, "z": 0, "faces": [{"id": "Face_1"}] * 21}, {"x": 1, "y": 0, "z": 0, "ask": "bigger"},
             {"x": 1, "y": 0, "z": 0, "size_mm": 0}, {"x": 1, "y": 0, "z": 0, "size_mm": 1000001},
             {"x": 1, "y": 0, "z": 0, "size_mm": -0.0}, {"x": 1, "y": 0, "z": 0, "faces": [{"id": "x" * 129}]}, "flag", None]
COMMENTS = ["", "", " ", "\x1c\x1f", "\u3000\t\n", "make it finer at the fillet", "good enough for a modal check", "x" * 2500,
            "é ✓"]


def a_body():
    """(bytes, content type, what it is)."""
    roll = r.random()
    if roll < 0.75:
        n = r.choice([0, 0, 0, 1, 1, 2, 3, 20, 21, 25])
        b = {}
        if n or r.random() < 0.5:
            b["flags"] = [flag() for _ in range(n)]
        if r.random() < 0.8:
            b["comment"] = r.choice(COMMENTS)
        if r.random() < 0.5:
            b["mode"] = r.choice(["rebuild", "accept", "accept", "other", ""])
        if r.random() < 0.05:
            b["unknown"] = 1
        raw = json.dumps(b, ensure_ascii=r.random() < 0.5).encode()
        return raw, r.choice(["application/json"] * 8 + ["application/json; charset=utf-8", "Application/JSON"]), "valid?"
    if roll < 0.88:
        b = {"flags": [r.choice(BAD_FLAGS)], "comment": "c"}
        return json.dumps(b).encode(), "application/json", "refused"
    return r.choice([
        (b"", "application/json", "empty"), (b"[]", "application/json", "list"), (b"{", "application/json", "broken"),
        (b'{"comment": NaN}', "application/json", "nan"), (b'{"comment": "\\ud800"}', "application/json", "surrogate"),
        (b'{"comment": "a", "comment": ""}', "application/json", "dup"), (b'{"flags": null}', "application/json", "null"),
        (b'{"comment": 5}', "application/json", "int comment"), (b'{"comment": "words"}', "text/plain", "text"),
        (b'{"comment": "words"}', "application/vnd.x+json", "+json"), (b'\xef\xbb\xbf{"comment": "words"}', "application/json", "bom"),
        (b'{"comment": "words"}', "", "no type"), (json.dumps({"comment": "w" * 1_200_000}).encode(), "application/json", "long"),
        (json.dumps({"flags": [], "comment": " " * 1_100_000}).encode(), "application/json", "long blank"), (b'{"flags": [{"x": 1e400, "y": 0, "z": 0}]}', "application/json", "inf"),
    ])


def ask(port, job, body, ctype, user):
    headers = {"Content-Type": ctype} if ctype else {}
    if user:
        headers["X-User-Id"] = user
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{job}/dispute", data=body, method="POST",
                                 headers=headers)
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


async def apply(db, case):
    await db.execute("DELETE FROM chat_sessions WHERE id::text LIKE '0d5e5000-%'")
    await db.execute("DELETE FROM simulation_jobs WHERE id::text LIKE '0d15e000-%' AND id <> ALL($1::uuid[])",
                     [uuid.UUID(j) for j in JOBS])
    job = case["job"]
    for j in JOBS:
        mine = j == job
        await db.execute(
            "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, "
            "ended_at, current_attempt, workspace_purged, geometry_source_id, dispatch_payload, pipeline_backend) "
            "VALUES ($1, 'recorder-user', $2, $3::jobstatus, '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00', "
            "'2026-03-05 10:01:00+00', '2026-03-05 10:20:00+00', 1, false, '0a90e000-0000-4000-8000-000000000001', "
            "$4::jsonb, 'local') ON CONFLICT (id) DO UPDATE SET organization_id = EXCLUDED.organization_id, "
            "status = EXCLUDED.status, dispatch_payload = EXCLUDED.dispatch_payload, updated_at = EXCLUDED.updated_at",
            uuid.UUID(j), (uuid.UUID(case["org"]) if case["org"] else None) if mine else uuid.UUID(ORG_A),
            case["status"] if mine else "succeeded",
            json.dumps(case["payload"]) if mine and case["payload"] is not None else None)
    if job not in JOBS:
        return
    for k in range(case["linked"]):
        await db.execute(
            "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, job_id, "
            "created_at, updated_at) VALUES ($1, 'recorder-user', $2, '[]', '{}', true, $3, '2026-03-05 09:00:00+00', "
            "'2026-03-05 09:00:00+00')", uuid.UUID(LINKED[k]), uuid.UUID(ORG_A), uuid.UUID(job))
    if case["named"]:
        await db.execute(
            "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, "
            "created_at, updated_at) VALUES ($1, 'recorder-user', $2, '[]', '{}', true, '2026-03-05 09:00:00+00', "
            "'2026-03-05 09:00:00+00')", uuid.UUID(SID), uuid.UUID(case["named"]))


Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))


def queues():
    out = {}
    for k in Q.keys("*"):
        if b"rl:" in k or b"run_log" in k:
            continue
        if Q.type(k) == b"list":
            out[k] = Q.llen(k)
    return out


async def left(db):
    jobs = [tuple(x) for x in await db.fetch(
        "SELECT id::text, status::text, organization_id::text, dispatch_payload::text, updated_at, dispute_operation_key "
        "FROM simulation_jobs ORDER BY id")]
    sessions = [tuple(x) for x in await db.fetch(
        "SELECT id::text, job_id::text, messages::text, updated_at FROM chat_sessions ORDER BY id")]
    return jobs, sessions


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/dispute" in l]
    bad, asked, wrote, statuses, rust, tally = 0, 0, 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "400"))):
        job = r.choice(JOBS * 5 + [MISSING, "0b10b000-0000-4000-8000-000000000001", JOBS[0].upper(), "not-a-uuid"])
        case = a_case(job.lower() if job != "not-a-uuid" else job)
        body, ctype, what = a_body()
        user = r.choice(["recorder-user"] * 12 + ["other@example.com", None])
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            await apply(db, case)
            q0 = queues()
            had = len(lines())
            answer = await asyncio.to_thread(ask, port, job, body, ctype, user)
            q1 = queues()
            got.append((answer, await left(db), {k: q1.get(k, 0) - q0.get(k, 0) for k in set(q0) | set(q1)
                                                if q1.get(k, 0) != q0.get(k, 0)}, len(lines()) == had))
        (pa, pl, pq, _), (ra, rl, rq, by_rust) = got
        asked += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        rust[k] = rust.get(k, 0) + 1
        if pa[0] in (404, 409, 422) and pa[2].startswith(b'{"detail":"'):
            why = f"{pa[0]}: " + json.loads(pa[2])["detail"][:40]
            tally[why] = tally.get(why, 0) + 1
        elif pa[0] == 422:
            tally["422: pydantic"] = tally.get("422: pydantic", 0) + 1
        elif pa[0] == 202 and b"no longer kept" in pa[2]:
            tally["202: conversation gone"] = tally.get("202: conversation gone", 0) + 1
        if not by_rust and (case["linked"] or case["named"]) and pa[0] not in (401, 404, 409, 422) and pl != rl:
            # a kept conversation, Python on both sides: the send-back writes the turn and asks Opus (fresh keys and
            # times), the kept route writes its card - only the status is compared
            wrote += 1
            if pa[0] != ra[0]:
                bad += 1
                print("DIFF status", rnd, job, case, body[:300], "\n  python", pa, "\n  rust  ", ra)
            continue
        if by_rust and (case["linked"] and case["job"] in JOBS and case["status"] in ("succeeded", "failed")
                        and pa[0] == 202):
            bad += 1
            print("RUST ANSWERED A KEPT CONVERSATION", rnd, case)
        # (Opus's answer key is a fresh uuid4 on each side: Python asked Opus twice)
        pa, ra = ((a[0], a[1], re.sub(rb'"engineer_reply":"[0-9a-f]{32}"', b'"engineer_reply":"<key>"', a[2])) for a in (pa, ra))
        if not (pa == ra and pl == rl and pq == rq):
            bad += 1
            if bad < 10:
                print("DIFF", rnd, job, user, case, body[:300], ctype, "\n  python", pa, "\n  rust  ", ra)
                if pl != rl:
                    print("  left python", pl, "\n  left rust  ", rl)
                if pq != rq:
                    print("  queues", pq, rq)
    await db.close()
    print(f"asked {asked}, statuses {statuses}, differ {bad}, kept conversation (Python twice, status only) {wrote}; "
          f"{rust}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
