#!/usr/bin/env bash
# The re-run of a parked repair run, with per-defect review on: `POST /api/v1/simulation/{job_id}/review/run`
# (api/v1/repair_review.run_review). The Rust front door answers it in units/review_run.rs (the directives from
# review-rerun-rs, the dispatch through queue.rs); this asks Python and Rust the same and compares what each did.
#
# Before each ask a run is written at random: its status (mostly parked) and tenant, its started/ended times, its lease
# and execution columns, whether a submission was recorded, and a dispatch payload (a valid one, now and then carrying
# an earlier re-run's directives, a repair goal, or one the run contract refuses: an unknown key, a missing job id, an
# old schema version, a refused repair goal, none at all, a list, one nested deep; MARKED (0.3) of them holding values
# serde cannot: ints past 64 bits, dicts that read like the store's markers, texts and lists saferepr cuts, deep
# nesting - the tally says how many of those Rust dispatched); an open park or a closed one or
# none, with kept operations (named or by op, approved by the engineer with their item, no targets, odd values); and
# its review items: open, accepted, redirected (one item or a group, fills over several holes, members a group
# redirect covered), left or unreviewed, triage or change-review items (their held repair's reference complete or not),
# answered at random times or none. The held repair's objects are put in the store or not (one of the two, a key the
# store refuses), and now and then the Celery queue `simulation_jobs` is made a Redis string, so the launch fails at
# once and the run is put back (`_compensate`). The provider is rust/tools/fake_models.py: the route asks no model, and
# the check says so if either side does.
#
# The same ask goes to the Python API alone and to the Rust front door, the run, the store and the queue put back
# between the two. Compared per ask: status and body bytes; the job's row (status, dispatch payload as stored, lease and
# execution columns, the submission record, which times are set, `started_at` moved by exactly the parked wait); the
# park (status, closed_by, closed_at set); every item (state, decision as stored, decided_at set); each message put on
# `simulation_jobs` byte for byte (its body decoded; the process's own `origin`, `reply_to` and `delivery_tag` aside);
# how many messages each Celery queue gained; the other Redis keys made or removed; the rate limiter's counts; and the
# provider's requests. The tally says how many asks Rust answered and how many it left to Python.
# APPLY_ALL (a share, 0 by default): in that share of the rounds an apply_all on one of the run's groups
# (`POST .../review/decision`) goes first, to the same server, and both answers are compared: the group decision's
# writes are what the re-run's directives are then read from.
# Needs the recording stack up. ROUNDS (300), SEED (41), PY_PORT (18330), RS_PORT (18430), MODELS_FAKE_PORT (18356).
# Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18356}" PY_PORT="${PY_PORT:-18330}" RS_PORT="${RS_PORT:-18430}"
RR_ENV="$(mktemp -p "$LOGS" review-run-env.XXXX)"
# review on; a made-up key and the fake provider as the only one reachable; the launcher is Celery
{ grep -v '^CAD_REPAIR_REVIEW_\|^OPENAI_API_KEY=\|^OPENAI_BASE_URL=\|^INTAKE_PROVIDER=\|^LANGFUSE_\|^PIPELINE_BACKEND=' "$ENV_FILE"
  echo 'CAD_REPAIR_REVIEW_ENABLED=true'; echo 'PIPELINE_BACKEND=celery'
  echo "OPENAI_BASE_URL=http://127.0.0.1:$FAKE/openai/v1"; echo 'OPENAI_API_KEY=test-key'; echo 'INTAKE_PROVIDER=openai'; } > "$RR_ENV"
set -a; . "$RR_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$RR_ENV" FALLBACKS="$LOGS/review-run-fallbacks.log" ROOT FAKE PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
# each server in a session of its own (the Rust one starts the Python original as its child), so that on the way out
# SIGTERM, 10 s, then every process of the three sessions is killed: no server outlives the check holding the lock
setsid "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/rr-fake.log" 2>&1 & FK=$!
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/rr-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/rr-rust.log" 2>&1 & RS=$!
stop() {
  kill $FK $PY $RS 2>/dev/null || true
  for _ in $(seq 1 10); do kill -0 $PY 2>/dev/null || kill -0 $RS 2>/dev/null || kill -0 $FK 2>/dev/null || break; sleep 1; done
  for s in $FK $PY $RS; do pkill -9 -s "$s" 2>/dev/null || true; done
}
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'stop; rm -f "$RR_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, datetime, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio

e = os.environ
FAKE = int(e["FAKE"])
store = Minio(e.get("MINIO_ENDPOINT", "localhost:9000"), access_key=e.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=e.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=e.get("MINIO_REGION", "us-east-1"))
BUCKET = e.get("MINIO_BUCKET", "mesh-artifacts")
ORG_A, ORG_B = "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
JOB = "0de2c000-0000-4000-8000-000000000001"
OPEN_PARK, OLD_PARK = "0de2d000-0000-4000-8000-000000000001", "0de2d000-0000-4000-8000-000000000002"
SESSION = "0a5e0000-0000-4000-8000-000000000001"
r = random.Random(int(e.get("SEED", "41")))
APPLY_ALL = float(e.get("APPLY_ALL", "0"))
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = e.get("REDIS_KEY_PREFIX", "")
QUEUES = ["simulation_jobs", "geometry_checks", "engineer_talk", "celery", "studies", "study_builds", "study_workers"]
RUNS = f"{PREFIX}simulation_jobs"


def control(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{FAKE}/_control/{path}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


def item_id(k):
    return f"0de2e000-0000-4000-8000-{k:012d}"


def held_ref(k):
    return {"step_key": f"jobs/{JOB}/held/{k}/part.step", "step_sha256": "ab" * 32,
            "record_key": f"jobs/{JOB}/held/{k}/record.json", "record_sha256": "cd" * 32, "suffix": ".step"}


KEPT = [{"name": "sew_faces", "targets": ["fp-001", "fp-002"], "defect_code": "open_boundary"},
        {"op": "fix_small_edges", "targets": ["fp-003"]},
        {"name": "fill_planar_hole", "targets": ["fp-004", "", None], "source": "engineer", "item_id": item_id(4),
         "defect_code": "hole"},
        {"name": "sew_faces", "targets": []}, {"name": "", "op": "", "targets": ["fp-005"]}, "sew_faces", None,
        {"name": "fix_small_faces", "targets": "fp6", "source": "engineer", "item_id": ""},
        {"name": "heal_self_intersections", "targets": ["fp-007"], "source": "engineer", "item_id": 7, "x": {"y": [1.5]}},
        {"name": "sew_faces", "targets": ["é-fp-✓"], "defect_code": "défaut"},
        {"name": "sew_faces", "targets": ["fp-008"], "source": "engineer", "item_id": "",
         "x": {"$int": {"k": "v"}}, "n": 12345678901234567890123, "o": {"$object": {"a": [1, 2**70]}}}]
OPS = ["sew_faces", "fill_planar_hole", "fill_nonplanar_hole", "fix_small_edges", "rebuild_face"]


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
    if roll < 0.12:
        base["repair_directives"] = [{"op": "sew_faces", "targets": ["fp-old"], "source": "replay", "item_id": ""}]
        base["review_continuation"] = True
    elif roll < 0.2:
        base["repair_goal"] = r.choice(["meshing", {"goal": "standalone", "auto_accept_repairs": True}, "off"])
    elif roll < 0.24:
        base["repair_goal"] = "everything"
    elif roll < 0.28:
        base["not_a_run_key"] = 1
    elif roll < 0.31:
        del base["job_id"]
    elif roll < 0.34:
        base["schema_version"] = 1
    elif roll < 0.37:
        return None
    elif roll < 0.39:
        return []
    elif roll < 0.4:
        return [["schema_version", 2], ["job_id", JOB]]
    elif roll < 0.42:
        base["engine_params"] = {"deep": json.loads("[" * 230 + "]" * 230)}
    return marked(base) if r.random() < MARKED else base


def a_decision(k, items_so_far):
    st = r.choice(["open"] * 4 + ["accepted"] * 3 + ["redirected"] * 3 + ["left", "unreviewed"])
    if st == "accepted":
        return st, r.choice([{"action": "accept", "proposal": {"op": r.choice(OPS)}}, {"action": "accept"},
                             {"action": "accept", "proposal": {"op": ""}}])
    if st == "redirected":
        if items_so_far and r.random() < 0.35:
            return st, {"action": "redirect", "scope": "group", "covered_by": r.choice(items_so_far)["id"],
                        "text": "t", "playback": "p"}
        n = r.choice([1, 1, 2, 3])
        return st, {"action": "redirect", "text": "fill them", "playback": "i will fill", "scope": r.choice(["item", "group"]),
                    "directive": {"op": r.choice(OPS), "targets": [f"fp-{j:03d}" for j in range(k, k + n)],
                                  "defect_code": "hole", "defect_fingerprint": f"fp-{k:03d}", "source": "engineer",
                                  "item_id": item_id(k)}}
    return st, (None if st == "open" else {"action": st})


def a_case():
    items, k = [], 0
    change_review = r.random() < 0.35
    for gk, code in [("open_boundary|edge", "open_boundary"), ("hole|face", "hole"), ("gap|face", "sub_mesh_gap")][:r.choice([1, 2, 3])]:
        for _ in range(r.choice([1, 2, 3, 4])):
            k += 1
            st, dec = a_decision(k, items)
            origin = "change_review" if change_review and r.random() < 0.8 else "triage"
            prop = r.choice([None, {"op": r.choice(OPS), "tolerance_mm": 0.05}, {"op": ""}, {"note": "nothing"},
                             {"op": "fill_planar_hole", "targets": [f"fp-{k:03d}", f"fp-{k + 1:03d}"]}])
            if origin == "change_review":
                ref = held_ref(0)
                prop = {"op": "accept_change", "targets": [f"fp-{k:03d}"],
                        "candidate": r.choice([ref] * 6 + [{**ref, "record_sha256": ""}, {**ref, "step_key": "/abs/part.step"},
                                                           {**ref, "record_key": "a/../b.json"}, None])}
                if change_review and r.random() < 0.6:
                    st, dec = "accepted", {"action": "accept", "proposal": prop}
            at = None if st == "open" or r.random() < 0.1 else f"2026-03-05 10:{r.randint(11, 59):02d}:{r.randint(0, 59):02d}.{r.randint(0, 999999):06d}+00"
            items.append({"id": item_id(k), "park": OPEN_PARK, "group_key": gk, "defect_code": r.choice([code] * 4 + [""]),
                          "index": k, "fingerprint": r.choice([f"fp-{k:03d}"] * 6 + [""]),
                          "pairing_key": r.choice([""] * 6 + ["rim-1"]), "proposal": prop, "origin": origin,
                          "state": st, "decision": dec, "decided_at": at})
    if r.random() < 0.04:
        items[-1]["proposal"] = {"op": "x", "deep": json.loads("[" * 230 + "]" * 230)}
    if r.random() < 0.1:
        # answers saved in one statement (an apply-all): ties the sort keeps in the query's order
        for it in items:
            if it["decided_at"]:
                it["decided_at"] = "2026-03-05 10:30:00+00"
    if r.random() < 0.05:
        items = []
    other = {"id": item_id(99), "park": OLD_PARK, "group_key": "open_boundary|edge", "defect_code": "open_boundary",
             "index": 99, "fingerprint": "fp-old", "pairing_key": "", "proposal": None, "origin": "triage",
             "state": "open", "decision": None, "decided_at": None}
    times = r.choice([("10:01:00", "10:10:00"), ("10:01:00", None), (None, None), (None, "10:10:00"),
                      ("10:01:00.123456", "2999-01-01 00:00:00")])
    return {"status": r.choice(["pending_review"] * 12 + ["running", "succeeded", "pending", "cancelled", "failed"]),
            "org": r.choice([ORG_A] * 12 + [ORG_B]), "park": r.choice(["open"] * 10 + ["closed", None]),
            "kept": r.choice([[], [], r.sample(KEPT, r.randint(1, 4)), None, {"odd": 1}]),
            "items": items + [other], "payload": a_payload(), "marked": LAST_MARKED[0], "times": times,
            "lease": r.choice([None, (uuid.UUID("0de2f000-0000-4000-8000-000000000001"), "exec-1")]), "submitted": r.random() < 0.6,
            "objects": r.choice(["both"] * 6 + ["record", "step", "none"]), "broken_queue": r.random() < 0.08,
            "apply_all": json.dumps({"action": "apply_all", "group_key": r.choice(
                ["open_boundary|edge", "hole|face", "gap|face"])}).encode() if r.random() < APPLY_ALL else None}


def ts(t):
    if t is None:
        return None
    return t if " " in t else f"2026-03-05 {t}+00"


async def apply(db, case):
    await db.execute("DELETE FROM repair_review_items WHERE job_id = $1", uuid.UUID(JOB))
    await db.execute("DELETE FROM repair_review_parks WHERE job_id = $1", uuid.UUID(JOB))
    await db.execute("DELETE FROM simulation_jobs WHERE id = $1", uuid.UUID(JOB))
    started, ended = (ts(x) for x in case["times"])
    lease = case["lease"]
    await db.execute(
        "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, ended_at, "
        "current_attempt, workspace_purged, geometry_source_id, pipeline_backend, dispatch_payload, active_worker_token, "
        "lease_expires_at, pipeline_execution_id, pipeline_deadline_at, pipeline_dispatch_state, pipeline_submitted_at) "
        "VALUES ($1, 'recorder-user', $2, $3::jobstatus, '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00', "
        "$4::text::timestamptz, $5::text::timestamptz, 1, false, '0a90e000-0000-4000-8000-000000000001', 'celery', "
        "$6::jsonb, $7::uuid, CASE WHEN $7::uuid IS NULL THEN NULL ELSE '2026-03-05 10:30:00+00'::timestamptz END, $8::text, "
        "CASE WHEN $8::text IS NULL THEN NULL ELSE '2026-03-05 12:00:00+00'::timestamptz END, $9::text, "
        "CASE WHEN $9::text IS NULL THEN NULL ELSE '2026-03-05 10:00:30+00'::timestamptz END)",
        uuid.UUID(JOB), uuid.UUID(case["org"]), case["status"], started, ended,
        stored(case["payload"]), lease and lease[0], lease and lease[1],
        "submitted" if case["submitted"] else None)
    for pid, status, at in ((OLD_PARK, "closed", "2026-03-05 10:05:00+00"),
                            (OPEN_PARK, case["park"], "2026-03-05 10:10:00+00")):
        if status:
            await db.execute(
                "INSERT INTO repair_review_parks (id, job_id, created_at, status, kept_operations, source_sha256, "
                "geometry_session_id) VALUES ($1, $2, $3::text::timestamptz, $4, $5::jsonb, 'aa11', 'sess-1')",
                uuid.UUID(pid), uuid.UUID(JOB), at, status, json.dumps(case["kept"] if pid == OPEN_PARK else []))
    for it in case["items"]:
        if it["park"] == OPEN_PARK and not case["park"]:
            continue
        await db.execute(
            "INSERT INTO repair_review_items (id, park_id, job_id, group_key, defect_code, severity, entity_type, "
            "entity_index, fingerprint, measurements, message, origin, pairing_key, proposal, camera, state, decision, "
            "decided_at) VALUES ($1, $2, $3, $4, $5, 'warning', 'edge', $6, $7, '{}', 'm', $8, $9, $10::jsonb, '{}', $11, "
            "$12::jsonb, $13::text::timestamptz)", uuid.UUID(it["id"]), uuid.UUID(it["park"]), uuid.UUID(JOB),
            it["group_key"], it["defect_code"], it["index"], it["fingerprint"], it["origin"], it["pairing_key"],
            None if it["proposal"] is None else json.dumps(it["proposal"]), it["state"],
            None if it["decision"] is None else json.dumps(it["decision"]), it["decided_at"])
    # the held repair's objects
    ref = held_ref(0)
    for key in (ref["record_key"], ref["step_key"]):
        try:
            store.remove_object(BUCKET, key)
        except Exception:
            pass
    want = {"both": [ref["record_key"], ref["step_key"]], "record": [ref["record_key"]], "step": [ref["step_key"]],
            "none": []}[case["objects"]]
    for key in want:
        store.put_object(BUCKET, key, io.BytesIO(b"held"), 4)
    # the queue: emptied, and made a string (WRONGTYPE for kombu's LPUSH) when the launch is to fail
    Q.delete(RUNS)
    if case["broken_queue"]:
        Q.set(RUNS, "not a list")


def keys():
    """Every Redis key but the rate limiter's and the Celery queues (compared on their own)."""
    out = []
    for k in Q.keys("*"):
        name = k.decode(errors="replace")
        # (kombu's queue bindings are made once, by whichever side publishes first)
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
    got = Q.lrange(RUNS, 0, -1)[::-1]
    return [message_seen(m) for m in got]


def decide(port, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{JOB}/review/decision", data=body,
                                 method="POST", headers={"Content-Type": "application/json", "X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.headers.get("Content-Type"), res.read()


def ask(port):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{JOB}/review/run", data=b"",
                                 method="POST", headers={"X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.headers.get("Content-Type"), res.read()


async def rows(db, case, window):
    j = await db.fetchrow(
        "SELECT status::text, dispatch_payload::text AS payload, active_worker_token::text, lease_expires_at IS NULL AS unleased, "
        "pipeline_execution_id, pipeline_deadline_at IS NULL AS no_deadline, ended_at IS NULL AS open, "
        "started_at IS NULL AS unstarted, extract(epoch FROM started_at) AS started, pipeline_dispatch_state, "
        "pipeline_backend, pipeline_submitted_at IS NULL AS unsubmitted, pipeline_launch_error, "
        "updated_at <> '2026-03-05 10:20:00+00' AS touched, current_attempt FROM simulation_jobs WHERE id = $1",
        uuid.UUID(JOB))
    j = dict(j)
    # started_at moved by exactly the parked wait: by (the ask's moment - ended_at), the moment within the ask
    started, ended = (ts(x) for x in case["times"])
    shifted = j.pop("started")
    if started and shifted is not None:
        s0 = datetime.datetime.fromisoformat(started.replace("+00", "+00:00")).timestamp()
        moved = float(shifted) - s0
        if moved == 0:
            j["moved"] = "no"
        elif ended:
            e0 = datetime.datetime.fromisoformat(ended.replace("+00", "+00:00")).timestamp()
            j["moved"] = "by the wait" if window[0] - 0.01 <= moved + e0 <= window[1] + 0.01 else f"by {moved}"
        else:
            j["moved"] = f"by {moved}"
    parks = [tuple(x) for x in await db.fetch(
        "SELECT id::text, status, closed_by, closed_at IS NULL FROM repair_review_parks WHERE job_id = $1 ORDER BY id",
        uuid.UUID(JOB))]
    items = [tuple(x) for x in await db.fetch(
        "SELECT id::text, state, decision::text, decision IS NULL, decided_at IS NULL FROM repair_review_items "
        "WHERE job_id = $1 ORDER BY id", uuid.UUID(JOB))]
    return j, parks, items


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/review/run" in l]
    decisions = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/review/decision" in l]
    bad, by, tally, model_asked, applied, marks = 0, {}, {}, 0, {}, {}
    for rnd in range(int(e.get("ROUNDS", "300"))):
        case = a_case()
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            await apply(db, case)
            control("log")
            control("script", {"responses": []})
            had, k0, c0, q0 = len(lines()), set(keys()), counted(), queued()
            t0 = time.time()
            first, had_d = None, len(decisions())
            if case["apply_all"]:
                first = await asyncio.to_thread(decide, port, case["apply_all"])
                first = (first, len(decisions()) == had_d)
            answer = (await asyncio.to_thread(ask, port), first)
            t1 = time.time()
            await asyncio.sleep(0.2)
            k1, c1, q1 = set(keys()), counted(), queued()
            log = control("log")
            asked = [(q["method"], q["path"]) for q in log["requests"]]
            grown = {q: q1.get(q, 0) - q0.get(q, 0) for q in set(q0) | set(q1) if q1.get(q, 0) != q0.get(q, 0)}
            got.append((answer, await rows(db, case, (t0, t1)), launched(), grown, asked,
                        (sorted(k1 - k0), sorted(k0 - k1), sum(n - c0.get(k, 0) for k, n in c1.items())),
                        len(lines()) == had))
            Q.delete(RUNS)
        (pa, prow, pmsg, pq, pask, pk, _), (ra, rrow, rmsg, rq, rask, rk, by_rust) = got
        if pa[1] is not None:
            w = f"{'Rust' if ra[1][1] else 'Python'} {pa[1][0][0]}"
            applied[w] = applied.get(w, 0) + 1
        # (status, content type, body, the apply_all's answer or None)
        pa = pa[0] + ((pa[1][0] if pa[1] else None),)
        ra = ra[0] + ((ra[1][0] if ra[1] else None),)
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        by[k] = by.get(k, 0) + 1
        if case["marked"]:
            marks[k] = marks.get(k, 0) + 1
        model_asked += bool(pask) + bool(rask)
        what = (json.loads(pa[2]).get("detail", "") or "")[:28] if pa[0] != 202 and pa[2].startswith(b"{") else "-"
        tally[f"{pa[0]} {what}"] = tally.get(f"{pa[0]} {what}", 0) + 1
        if not (pa == ra and prow == rrow and pmsg == rmsg and pq == rq and pask == rask and pk == rk):
            bad += 1
            if bad < 8:
                print("DIFF", rnd, "\n  python", pa, "\n  rust  ", ra)
                if prow != rrow:
                    for a, b in zip(prow, rrow):
                        if a != b:
                            print("  rows python", a, "\n  rows rust  ", b)
                if pmsg != rmsg:
                    print("  celery python", pmsg, "\n  celery rust  ", rmsg)
                if pq != rq or pk != rk:
                    print("  queues/keys python", pq, pk, "\n  queues/keys rust  ", rq, rk)
                if pask != rask:
                    print("  provider python", pask, "\n  provider rust  ", rask)
    await db.close()
    rust = sum(n for k, n in by.items() if k.startswith("Rust"))
    rust_runs = by.get("Rust answered 202", 0)
    print(f"asked {sum(by.values())}, differ {bad}, provider requests {model_asked}; {dict(sorted(by.items()))}; "
          f"{dict(sorted(tally.items()))}; apply_all first: {applied}")
    print(f"payloads holding a stored marker's value: {dict(sorted(marks.items()))}")
    if not rust or not rust_runs:
        print("NOTHING CHECKED: Rust answered no ask, or none of its answers was a re-run dispatched")
        return 1
    return 1 if bad or model_asked else 0


sys.exit(asyncio.run(main()))
EOF
