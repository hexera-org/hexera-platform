#!/usr/bin/env bash
# The study engine through the front door: `GET /api/v1/parts/{sid}/studies/{id}` and `.../graph` (study_service.get_study
# with its reap) and `POST .../studies/{id}/stop` (stop_study, its hooks and the pool's pump). Before each ask the part's
# studies are written at random:
#   - the study asked about: running (mostly), waiting for its Proceed, stopped or ended; a study, a family (now and then
#     with its proposal started or waiting) or a region swarm; its rounds (none to three) of workers alive with a
#     heartbeat, lost (a heartbeat three periods old; lost once already or not, on its first attempt or a later one),
#     silent without a heartbeat (past the 40-minute stall rule), fresh without one, waiting to be sent, sent, done or
#     failed; rounds settled already or not, its end hook run or not, card numbers to keep (now and then one a set cannot
#     hold), the ledger's row of each build (building, ended, delivered with the numbers a family card shows, or none);
#     a family's proposal (started, waiting or done) with its members over the study's builds (a try or two each), the
#     roles saved before, its dimension, mode and shared fix, now and then of another shape;
#   - the lead's state (`studies/{id}/lead.json`): none, this part's (woken for some rounds or none, closed, replaced),
#     another part's, odd `woken` entries, or not JSON; and the chat's `study_lead.json` now and then (pending wakes:
#     older ones waiting, started or ended, now and then of odd shapes), and now and then a turn going in the chat (the
#     latest view queued, or the worker on a turn), so the lead's wake waits;
#   - studies of the other parts building now (workers out holding the pool's places, workers waiting that a pump may
#     start), and now and then rows of shapes the engine reads otherwise (a worker that is no dict, a build that is text,
#     a heartbeat period that is no number);
#   - now and then the study of another part, or none.
# The same ask goes to the Python API alone and to the Rust front door, everything put back between the two: status and
# body byte for byte, every studies, study_rounds, part_builds and version_proposals row (times as kept, or whether they
# moved), every object under studies/, each own part's study_lead.json and engineer folder (times and new keys aside),
# every push on every part's channel, and each message put on `study_workers` and `engineer_talk` byte for byte (its
# body decoded, the process's own marks aside). The tally says how many asks Rust answered itself and what it did there
# (a read with nothing to reap, a reap that settled or restarted workers, a stop, the lead woken - a turn on
# engineer_talk -, a hook's read that reaped the study again, a family's end with its card; the last three read from
# the Rust log). Every ask also compares how it was
# counted (the rate-limit counts' change). A share of the asks (KEYED, default 0.3) is sent by a caller with an API key
# in the header caller's place (check_api_keys.py ROUTE_KEYS: the owner's keys with its organisation, with none, expiring
# later, naming a plan; a colleague's; another tenant's; refused keys), their counts the key's bucket and its owner's
# plan window (a hand-over after the key resolved gives both back); tallied per key. ROUNDS (120), SEED (41) and
# FAMILY (0: a share of the studies asked about made families) and SETTLED (0: a share of a family's workers made
# done, failed, waiting, silent or lost, so its end and its family's set come in the ask) shape the run. Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/study-engine-fallbacks.log" ROOT LOGS
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
# each server in a session of its own (the Rust one starts the Python original as its child), so that on the way out
# SIGTERM, 10 s, then every process of both sessions is killed: no server outlives the check holding the stack's lock
setsid "$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/se-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 setsid "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/se-rust.log" 2>&1 & RS=$!
stop() {
  kill $PY $RS 2>/dev/null || true
  for _ in $(seq 1 10); do kill -0 $PY 2>/dev/null || kill -0 $RS 2>/dev/null || break; sleep 1; done
  for s in $PY $RS; do pkill -9 -s "$s" 2>/dev/null || true; done
}
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'stop; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, datetime, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio

sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
import check_api_keys as K  # noqa: E402
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
ORG = "0a000000-0000-4000-8000-000000000001"
r = random.Random(int(os.environ.get("SEED", "41")))
# (FAMILY: a share of the studies asked about made families, drawn apart so the default run's seeds stay as they are)
FR, FAMILY = random.Random(int(os.environ.get("SEED", "41")) + 2), float(os.environ.get("FAMILY", "0"))
SETTLED = float(os.environ.get("SETTLED", "0"))
PUSH = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = os.environ.get("REDIS_KEY_PREFIX", "")
QUEUES = [f"{PREFIX}study_workers", f"{PREFIX}engineer_talk"]
SNAP = ("studies", "study_rounds", "part_builds", "version_proposals")
STAMP_RE = re.compile(rb'"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"')
UUID_RE = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
HEX32_RE = re.compile(rb"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
EPOCH_RE = re.compile(rb"(?<![0-9.])1[78][0-9]{8}(?:\.[0-9]+)?(?![0-9])")


def put(k, value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    store.put_object(BUCKET, k, io.BytesIO(raw), len(raw), content_type="application/json")


def drop(k):
    try:
        store.remove_object(BUCKET, k)
    except Exception:  # noqa: BLE001 - not there
        pass


def get(k):
    try:
        return store.get_object(BUCKET, k).read()
    except Exception:  # noqa: BLE001 - not there
        return None


def iso(t):
    return datetime.datetime.fromtimestamp(t, datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def plain(raw, known):
    """Bytes as compared: stamps, epoch times and ids the ask made blanked (ids that were there before kept)."""
    if raw is None:
        return None
    raw = STAMP_RE.sub(b'"STAMP"', raw)
    raw = EPOCH_RE.sub(b"EPOCH", raw)
    raw = HEX32_RE.sub(lambda m: m.group(0) if m.group(0) in known else b"NEW-HEX", raw)
    return UUID_RE.sub(lambda m: m.group(0) if m.group(0) in known else b"NEW-UUID", raw)


def message_seen(raw, known):
    """A Celery message as compared: byte for byte, with the process's own marks aside and its body decoded."""
    raw = re.sub(rb'"(origin|reply_to|delivery_tag)": "[^"]*"', rb'"\1": "*"', raw)
    found = re.search(rb'"body": "([A-Za-z0-9+/=]*)"', raw)
    body = base64.b64decode(found.group(1)) if found else b""
    if found:
        raw = raw.replace(found.group(1), b"BODY")
    return plain(raw, known), plain(body, known)


# ------------------------------------------------------------------------------------------------------- seeding
KINDS = ["alive"] * 5 + ["lost"] * 3 + ["stale"] * 3 + ["fresh", "waiting", "waiting", "sent", "done", "done", "failed"]


def worker(build, now, kind):
    w = {"build": build, "state": "working", "doing": r.choice(["Building", "Wärme ✓", ""]), "step": r.choice([None, 2]),
         "of": r.choice([None, 5]), "status": None, "numbers": {}, "since": iso(now - 600), "dispatched": True,
         "dispatched_at": iso(now - 700), "brief": {"commands": [], "mode": "fix"}}
    if kind == "alive":
        w.update(beat_s=60.0, beat=iso(now - 30))
    elif kind == "lost":
        w.update(beat_s=r.choice([60.0, 60, 20.0]), beat=iso(now - r.choice([900, 3600])))
        if r.random() < 0.5:
            w["lost"] = r.choice([0, 1, 1])
        if r.random() < 0.4:
            w["attempt"] = r.choice([1, 2])
        if r.random() < 0.3:
            w["report"] = {"summary": "half way", "pictures": []}
    elif kind == "stale":
        w["since"] = iso(now - r.choice([3 * 3600, 86400]))
        if r.random() < 0.3:
            w["beat"] = iso(now - 3 * 3600)
    elif kind == "fresh":
        w["since"] = iso(now - 120)
    elif kind in ("waiting", "sent"):
        w.update(state="waiting", doing="Waiting for a place", dispatched=kind == "sent")
        if kind == "waiting":
            w.pop("dispatched_at")
    else:
        w.update(state=kind, status=r.choice(["passed", "notes", "stopped"]) if kind == "done" else "not_delivered", numbers={"cells": 812000})
    if r.random() < 0.03:
        w = r.choice(["x", 5, None, {"state": "working", "build": "12", "since": iso(now - 10800)},
                      {"state": "working", "build": build, "beat_s": "abc", "beat": iso(now - 900)},
                      {"state": "working", "build": True, "since": iso(now - 10800)}])
    return w


async def study_row(db, stid, sid, status, kind, used, budget, numbers, ended_hook, now):
    await db.execute("INSERT INTO studies (id, session_id, owner_id, organization_id, kind, name, status, aim, limits, vary, "
                     "worker_mode, plan, budget_builds, used_builds, estimate, card_numbers, best, user_cells, ended_hook, "
                     "started_at, ended_at, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, $4, $5, $6, 'null', "
                     "'[]', '[]', 'fix', 'Three sizes', $7, $8, 'null', $9::jsonb, 'null', NULL, $10, $11, $12, $13, now())",
                     stid, uuid.UUID(sid), uuid.UUID(ORG), kind, r.choice(["Base size sweep", "Wärmetauscher ✓", ""]), status,
                     budget, used, json.dumps(numbers), ended_hook,
                     None if status == "waiting_proceed" else datetime.datetime.fromtimestamp(now - 7200, datetime.UTC),
                     datetime.datetime.fromtimestamp(now - 60, datetime.UTC) if status in ("stopped", "ended") else None,
                     datetime.datetime.fromtimestamp(now - 9000, datetime.UTC))


async def pool_seed(db, sid, now):
    """Studies of the other parts building now: workers out and workers waiting for a place."""
    for other in r.sample([o for o in OWN if o != sid], r.choice([0, 1, 1, 2])):
        stid = f"st_pool{uuid.uuid4().hex[:12]}"
        workers = [{"build": 10 + i, "state": r.choice(["working", "waiting"]), "doing": "Building", "step": None,
                    "of": None, "status": None, "numbers": {}, "since": iso(now - 60), "dispatched": True,
                    "dispatched_at": iso(now - 60), "beat_s": 60.0, "beat": iso(now - 20)}
                   for i in range(r.choice([0, 2, 8, 15, 16, 17]))]
        workers += [{"build": 40 + i, "state": "waiting", "doing": "Waiting for a place", "step": None, "of": None,
                     "status": None, "numbers": {}, "since": iso(now - 60), "dispatched": False,
                     "brief": {"commands": [], "mode": "fix"}, **({"attempt": 2, "lost": 1} if r.random() < 0.2 else {})}
                    for i in range(r.choice([0, 1, 3]))]
        await study_row(db, stid, other, r.choice(["running", "running", "stopped"]), "study", len(workers), 40, [], False, now)
        await db.execute("INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) VALUES "
                         "($1, $2, 1, '', $3::jsonb, false, now(), now())", uuid.uuid4(), stid, json.dumps(workers))


async def seed(db, sid, now):
    """The part's study asked about, its rounds, ledger rows, lead state and proposal; the other parts' studies."""
    await pool_seed(db, sid, now)
    stid = f"st_chk{uuid.uuid4().hex[:12]}"
    status = r.choice(["running"] * 7 + ["stopped", "ended", "waiting_proceed"])
    kind = "family" if FR.random() < FAMILY else r.choice(["study"] * 6 + ["family", "family", "region_swarm"])
    rounds, builds = [], []
    for n in range(1, (0 if status == "waiting_proceed" and r.random() < 0.7 else r.choice([1, 1, 2, 3])) + 1):
        # (SETTLED: a family's workers now and then all at an end or about to be, so its stop or reap ends it)
        ws = [worker(100 + 10 * n + i, now, FR.choice(["done", "failed", "waiting", "stale", "lost"])
                     if kind == "family" and FR.random() < SETTLED else r.choice(KINDS))
              for i in range(r.choice([1, 2, 2, 3, 4]))]
        settled = all(isinstance(w, dict) and w.get("state") in ("done", "failed") for w in ws)
        rounds.append((n, ws, settled and r.random() < 0.8))
        builds += [w["build"] for w in ws if isinstance(w, dict) and isinstance(w.get("build"), int)
                   and not isinstance(w.get("build"), bool)]
    numbers = r.choice([[], ["cells"], ["cells", "worst_shape"]] * 5 + [[{"a": 1}]])
    await study_row(db, stid, sid, status, kind, len(builds), max(len(builds), r.choice([4, 12])), numbers,
                    status in ("stopped", "ended") and r.random() < 0.5, now)
    for n, ws, hooked in rounds:
        await db.execute("INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) VALUES "
                         "($1, $2, $3, 'Sizes', $4::jsonb, $5, now(), now())", uuid.uuid4(), stid, n, json.dumps(ws),
                         hooked)
    delivered = {}
    for b in builds:
        if r.random() < 0.9:
            ended = r.random() < 0.15
            # (a family's members now and then delivered, with the numbers its card shows)
            if kind == "family" and r.random() < 0.35:
                delivered[b] = r.choice(["passed", "notes", "not_reviewed"])
            await db.execute(
                "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, parent_build_id, study_id, "
                "round, status, engine, started_by, worker_mode, started_at, ended_at, facts, checks, steps, tries, pictures, "
                "summary, final, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, $4, NULL, NULL, $5, 1, $6, 'gmsh', "
                "'opus', 'fix', now(), $7, '{}'::jsonb, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, '[]'::jsonb, $8, $9, now(), "
                "'2026-12-01 10:00:00+00')", uuid.uuid4(), uuid.UUID(sid), uuid.UUID(ORG), b, stid,
                delivered.get(b) or ("not_delivered" if ended else "building"),
                datetime.datetime.fromtimestamp(now - 300, datetime.UTC) if ended or b in delivered else None,
                r.choice(["", "The machine running this build was taken back; restarting it."]), ended or b in delivered)
            if b in delivered or (kind == "family" and r.random() < 0.3):
                facts = {"cells": r.choice([812000, 2400000.0, 0]), "worst_shape": r.choice([0.21, None, 0.0333]),
                         "mesh_volume_mm3": r.choice([12000.0, 0, None]), **({"under_floor": r.choice([3, 0.0])}
                                                                             if r.random() < 0.5 else {})}
                await db.execute("UPDATE part_builds SET facts = $3::jsonb WHERE session_id = $1 AND number = $2",
                                 uuid.UUID(sid), b, json.dumps({k: v for k, v in facts.items() if v is not None}))
    pick = r.random()
    lead = f"studies/{stid}/lead.json"
    base = {"session_id": sid, "kind": kind, "woken": [], "closed": False, "rounds": [n for n, _, _ in rounds]}
    if pick < 0.15:
        pass
    elif pick < 0.5:
        put(lead, base)
    elif pick < 0.62:
        put(lead, {**base, "woken": [n for n, _, _ in rounds if r.random() < 0.6]})
    elif pick < 0.72:
        put(lead, {**base, "closed": True})
    elif pick < 0.78:
        put(lead, {**base, "closed": True, "replaced": True})
    elif pick < 0.84:
        put(lead, {**base, "session_id": r.choice([o for o in OWN if o != sid])})
    elif pick < 0.9:
        put(lead, {k: v for k, v in base.items() if k != "session_id"})
    elif pick < 0.95:
        put(lead, {**base, "woken": r.choice([["1"], [1.0], "x", [None]])})
    else:
        put(lead, r.choice([b"{not json", b"[1, 2]", b"null"]))
    # the chat's lead state (pending wakes: older ones waiting, started or ended, now and then of odd shapes), and now
    # and then a turn going in the chat (the latest view still queued, or the worker on a turn): the wake then waits
    if r.random() < 0.45:
        state, roll = {"studies": [stid], "pending": []}, r.random()
        if roll < 0.3:
            state["pending"].append({"study": "st_older", "round": 2, "name": "Older sweep", "at": now - 500})
        elif roll < 0.45:
            state["pending"].append({"study": "st_older", "round": 1, "name": "Older sweep", "at": now - 500,
                                     "started": now - 400})
        elif roll < 0.55:
            state["pending"].append({"study": "st_older", "round": None, "ended": True, "name": "Wärme ✓",
                                     "at": now - 300})
        elif roll < 0.6:
            state = r.choice([{"pending": {"a": 1}}, {"pending": ["x"]}, {"pending": [{"round": 1.5, "name": "x"}]},
                              {"studies": [stid]}])
        put(f"sessions/{sid}/engineer/study_lead.json", state)
    busy = r.random()
    if busy < 0.1:
        put(f"sessions/{sid}/engineer/owed.json", {"key": "ab" * 16, "status": "queued", "since": now - 5})
    elif busy < 0.16:
        put(f"sessions/{sid}/engineer/turns.json", {"turns": [], "running": {"key": "cd" * 16, "at": now - 5}})
    if kind == "family" and r.random() < 0.6:
        await db.execute("INSERT INTO version_proposals (id, session_id, kind, status, study_id, build_number, payload, "
                         "version_id, created_at, updated_at) VALUES ($1, $2, 'family', $3, $4, NULL, $5::jsonb, NULL, now(), "
                         "now())", f"vp_{uuid.uuid4().hex[:12]}", uuid.UUID(sid), r.choice(["started", "proposed", "done"]),
                         stid, json.dumps(family_pay(builds)))
    return stid




def family_pay(builds):
    """A family proposal's payload: its members over the study's builds (a try or two each, an earlier one now and
    then), the roles saved before, the dimension, the mode and the shared fix its card says."""
    pool = list(builds)
    plan = []
    for role in r.choice([[], ["coarse", "medium", "fine"], ["coarse", "fine"]]):
        m = {"role": role, "build": pool.pop(r.randrange(len(pool))) if pool and r.random() < 0.85 else None}
        if pool and r.random() < 0.3:
            m["earlier"] = [pool.pop(r.randrange(len(pool)))]
        plan.append(m)
    pay = {"name": r.choice(["Fam", "Wärme ✓"]), "set": "Fam set", "plan": plan, "ratio": 1.5}
    if plan and r.random() < 0.4:
        pay["saved"] = r.sample([m["role"] for m in plan], r.randint(1, len(plan)))
    if r.random() < 0.5:
        pay["dims"] = r.choice([2, 3])
    pick = r.random()
    if pick < 0.2:
        pay["mode"] = "as_set"
    elif pick < 0.45:
        pay["shared_fix"] = [{"op": "mesh_faces_as_one", "faces": ["F9", "F10"]}, {"op": "optimise", "method": "netgen"}]
    if r.random() < 0.04:
        pay = r.choice([{"name": "Fam", "plan": []}, {"name": "Fam", "set": "S", "plan": [{"role": "coarse", "build": "7"}]}])
    return pay


# ------------------------------------------------------------------------------------------------------- comparing
async def hold(db):
    for t in SNAP:
        await db.execute(f"DROP TABLE IF EXISTS held_{t}")
        await db.execute(f"CREATE TEMP TABLE held_{t} AS SELECT * FROM {t}")


async def snap(db):
    return {t: await db.fetchval(f"SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]'::jsonb)::text FROM {t} x") for t in SNAP}


async def unsnap(db):
    for t in SNAP:
        await db.execute(f"DELETE FROM {t}")
    for t in SNAP:
        await db.execute(f"INSERT INTO {t} SELECT * FROM held_{t}")


def objects():
    """Every object under studies/, and each own part's engineer folder."""
    names = [o.object_name for o in store.list_objects(BUCKET, prefix="studies/", recursive=True)]
    for sid in OWN:
        names += [o.object_name for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/engineer/", recursive=True)]
    return {k: get(k) for k in names}


async def seen(db, held, known):
    """The rows after an ask against `held` (before it): every column (times as kept when unchanged, else whether they
    moved), the objects, and the queues' messages (taken off)."""
    before = {t: {json.dumps(x.get("id") or [x.get("study_id"), x.get("n")]): x for x in json.loads(held[t])} for t in SNAP}
    now = await snap(db)
    out = []
    for t in SNAP:
        for x in json.loads(now[t]):
            ident = json.dumps(x.get("id") or [x.get("study_id"), x.get("n")])
            was = before[t].get(ident)
            if was == x:
                continue
            x = dict(x)
            if t in ("study_rounds", "part_builds"):
                x["id"] = "kept" if was else "new"
            for k in ("updated_at", "created_at", "started_at", "ended_at"):
                if k in x and (was is None or was.get(k) != x[k]):
                    x[k] = "set" if x[k] else None
            out.append(plain(json.dumps([t, x], sort_keys=True).encode(), known))
    gone = sorted(set(json.dumps([t, k]) for t in SNAP for k in before[t]) - set(
        json.dumps([t, json.dumps(x.get("id") or [x.get("study_id"), x.get("n")])]) for t in SNAP for x in json.loads(now[t])))
    # (a JSON null and a NULL read alike above)
    nulls = [repr(tuple(x)).encode() for x in await db.fetch(
        "SELECT id, aim IS NULL, estimate IS NULL, best IS NULL, limits IS NULL FROM studies ORDER BY id")]
    objs = await asyncio.to_thread(objects)
    msgs = []
    for q in QUEUES:
        n = PUSH.llen(q) if PUSH.type(q) == b"list" else 0
        msgs.append([message_seen(m, known) for m in (PUSH.lrange(q, 0, n - 1)[::-1] if n else [])])
        PUSH.delete(q)
    return sorted(out), gone, sorted((plain(k.encode(), known), plain(v, known)) for k, v in objs.items()), msgs, nulls


def rust_log():
    """The Rust front door's log as written so far (what Rust says it did: a wake, a reap a hook's read made again)."""
    try:
        with open(os.path.join(os.environ["LOGS"], "se-rust.log"), "rb") as f:
            return f.read()
    except OSError:
        return b""


def counts():
    return {k.decode(): int(PUSH.get(k) or 0) for k in PUSH.scan_iter(f"{PREFIX}rl:*")}


def counted_since(before):
    """How the rate-limit counts changed since `before`, the minute's digits aside (a count given back on a late
    hand-over must be the one taken: the key's bucket and its owner's plan window, or the header caller's)."""
    after, out = counts(), {}
    for k in after:  # (a key that went meanwhile is last minute's, expired)
        d = after[k] - before.get(k, 0)
        if d:
            name = re.sub(r"\d{6,}", "<minute>", k)
            out[name] = out.get(name, 0) + d
    return out


def ask(port, method, path, caller):
    sub = PUSH.pubsub()
    sub.psubscribe("chat:*:live")
    sub.get_message(timeout=1.0)
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=b"" if method == "POST" else None,
                                 headers=caller)
    c0 = counts()
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    answer = (res.status, res.headers.get("Content-Type"), res.read())
    counted = counted_since(c0)
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "pmessage":
            pushed.append(m["channel"] + b" " + m["data"])
    sub.close()
    return answer, pushed, counted


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: len([x for x in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/studies/" in x])
    bad, tally, did, keyed = 0, {}, {}, {}
    # (KEYED) a share of the asks sent by a key caller in the header caller's place (check_api_keys.ROUTE_KEYS), drawn
    # from a Random of its own so the studies seeded are the same with or without them
    K.route_keys_ready()
    kr, share = random.Random(int(e.get("SEED", "41")) + 1), float(e.get("KEYED", "0.3"))
    for rnd in range(int(e.get("ROUNDS", "120"))):
        caller_label, caller = K.route_caller(kr, share, "recorder-user")
        await db.execute("DELETE FROM study_rounds")
        await db.execute("DELETE FROM studies")
        await db.execute("DELETE FROM part_builds WHERE study_id IS NOT NULL")
        await db.execute("DELETE FROM version_proposals WHERE kind = 'family'")
        for q in QUEUES:
            PUSH.delete(q)
        for o in await asyncio.to_thread(lambda: list(store.list_objects(BUCKET, prefix="studies/", recursive=True))):
            drop(o.object_name)
        for sid in OWN:
            for name in ("study_lead.json", "owed.json", "turns.json"):
                drop(f"sessions/{sid}/engineer/{name}")
        sid = r.choice(OWN)
        now = time.time()
        stid = await seed(db, sid, now)
        what = r.choice(["get"] * 5 + ["graph"] + ["stop"] * 4)
        pick = r.random()
        ask_sid, ask_id = sid, stid
        if pick < 0.04:
            ask_id = r.choice(["st_none", "st_pool" + "0" * 12])
        elif pick < 0.07:
            ask_sid = r.choice([o for o in OWN if o != sid])
        path = f"/api/v1/parts/{ask_sid}/studies/{ask_id}" + {"get": "", "graph": "/graph", "stop": "/stop"}[what]
        method = "POST" if what == "stop" else "GET"
        held = await snap(db)
        await hold(db)
        objs0 = await asyncio.to_thread(objects)
        known = set(UUID_RE.findall(json.dumps([OWN, ORG]).encode()))
        known |= {x["id"].encode() for x in await db.fetch("SELECT id::text AS id FROM part_builds")}
        for raw in objs0.values():
            known |= set(UUID_RE.findall(raw or b"")) | set(HEX32_RE.findall(raw or b""))
        py = await asyncio.to_thread(ask, 18100, method, path, caller)
        pyseen = await seen(db, held, known)
        await unsnap(db)
        for k in set(await asyncio.to_thread(objects)) | set(objs0):
            if objs0.get(k) is None:
                drop(k)
            else:
                put(k, objs0[k])
        had = lines()
        logged = rust_log()
        rs = await asyncio.to_thread(ask, 18200, method, path, caller)
        rsseen = await seen(db, held, known)
        by = "Rust" if lines() == had else "Python"
        changed = bool(rsseen[0] or rsseen[1])
        k = f"{what} {by} {rs[0][0]}" + (" wrote" if changed else "")
        tally[k] = tally.get(k, 0) + 1
        K.caller_tally(keyed, f"{what} {caller_label}" if caller_label != "header" else "header", by == "Rust",
                       py[0][0])
        if by == "Rust" and changed:
            kinds = []
            if b'"status": "stopped"' in b"".join(rsseen[0]) and what == "stop":
                kinds.append("stopped")
            if any(b'"lost": ' in x for x in rsseen[0]):
                kinds.append("restart")
            if any(b"stalled" in x or b"taken back again" in x or b"after its study ended" in x for x in rsseen[0]):
                kinds.append("not delivered")
            if any(b'"done_hook": true' in x for x in rsseen[0]):
                kinds.append("round settled")
            if any(b'"ended_hook": true' in x for x in rsseen[0]):
                kinds.append("study settled")
            said = rust_log()[len(logged):]
            if b"study lead: woke the lead" in said:
                kinds.append("woke the lead")
            if b"reaps it again" in said:
                kinds.append("reaped again")
            if b'"stopped_by_user": true' in b"".join(x for _, x in rsseen[2] if x):
                kinds.append("stopped by the user")
            if b"finished here, its card put up" in said:
                kinds.append("family finished")
            for kd in kinds or ["other"]:
                did[kd] = did.get(kd, 0) + 1
        a = (py[0][0], py[0][1], plain(py[0][2], known), [plain(p, known) for p in py[1]], pyseen, py[2])
        b = (rs[0][0], rs[0][1], plain(rs[0][2], known), [plain(p, known) for p in rs[1]], rsseen, rs[2])
        if a != b:
            bad += 1
            if bad < 10:
                print("DIFF", rnd, method, path, caller_label)
                for n, x, y in zip(["status", "type", "body", "pushes", "rows/objects/queues", "counted"], a, b):
                    if x != y:
                        print("  ", n, "\n  python", x, "\n  rust  ", y)
        await unsnap(db)
        for kk in set(await asyncio.to_thread(objects)) | set(objs0):
            if objs0.get(kk) is None:
                drop(kk)
            else:
                put(kk, objs0[kk])
        for q in QUEUES:
            PUSH.delete(q)
    await db.close()
    asked = sum(tally.values())
    rust = sum(v for k, v in tally.items() if " Rust " in k)
    print(f"asked {asked}, differ {bad}, answered by Rust {rust}, left to Python {asked - rust}; Rust's writes: {did}")
    for k in sorted(tally):
        print(f"  {k}: {tally[k]}")
    print(f"key callers ({sum(keyed.values())} asks, KEYED={share}): {dict(sorted(keyed.items()))}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
