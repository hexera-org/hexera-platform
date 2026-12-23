#!/usr/bin/env bash
# The chat card's Proceed and Change through the front door: `POST /api/v1/chat/card/{session_id}/approve`
# (api/v1/chat_card.approve_card, application/card_press.press) and `POST .../change` (chat_card.change_card,
# card_press.change_again). Before each ask the part is written at random as check_card_view.sh writes it (the same
# seeds: the session's columns from rust/engineer-owner-rs/inputs.jsonl, the stored front card, the reading's marker,
# the wake and asked records, the part check's facts, the plan's record and the check drawn for it, the newest
# message's slot), and beside that:
#   - cards a press meets: waiting ones (with a note-worthy "at"), ones starting now (a press a moment ago: the second
#     press waits for it; or long ago), approved ones with what they started (the same press again: plain run ids, and
#     now and then ids the answer's model converts), withdrawn ones;
#   - for the Change: approved plan cards holding a form, the session's run going or over, the runs the conversation
#     marks after it (the chain to the newest change run), the approval's dispatched run id written in other spellings
#     (upper case, braces, `urn:uuid:`, no UUID, digits of another script), and now and then a run whose final result
#     is no dict;
#   - bodies: the card and revision in front mostly, an older one or another card now and then, `noted` on or off,
#     and now and then a body pydantic refuses or converts;
#   - presses that start the plan's run (about half the Proceeds): a plan card that lacks nothing, holding the part
#     as `card_part.part_of` reads it and a form that fits it, on an upload of the owner's with a unit (now and then
#     one of another file, or purged), Opus idle, the organisation on a plan or on credits, with a meshing standard or
#     none, the owner's runs going or over (quotas), notes and intake events on the session.
# The same ask goes to the Python API alone and to the Rust front door, the store, the session's row and the run put
# back between the two: status and body (byte for byte, new ids aside, and the reading's `seconds` at most
# a second apart), the card each one keeps (its times and new
# ids aside), the part check's confirmation file, the session's row (its run, gate, messages, columns and request; whether
# `updated_at` moved), the jobs each creates (every column but times and ids; times as set or not), what each pushes
# on the part's channel, how many messages each puts on the Celery queues and, on `simulation_jobs`, each message
# byte for byte (its body decoded; the process's own `origin`, `reply_to` and `delivery_tag` aside) must be the same.
# A press that starts a study, a family, a version, a change or Opus's turn is Python's (on both sides); the tally
# says how many asks Rust answered itself. Needs the recording stack up and
# rust/app built with `CARD_READ_HERE` on (target/debug/run_api). Exit 0 when they agree. ROUNDS (80), SEED (23),
# READY (the share of Proceeds on a plan card that would start its run, 0.5) and WHAT ("approve,change") shape the run.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/card-press-fallbacks.log" ROOT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cp-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/cp-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
ROOT = os.environ["ROOT"]
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "not-a-uuid", "0A5E0000-0000-4000-8000-000000000001"]
ORG = "0a000000-0000-4000-8000-000000000001"
SOURCES = [f"0a90e000-0000-4000-8000-00000000000{i}" for i in range(1, 7)] + ["0a90e000-0000-4000-8000-0000000000ec"]
JOBS = [f"0a10b000-0000-4000-8000-0000000000{i:02d}" for i in range(1, 12)]
UNITS = [f"0a61e000-0000-4000-8000-00000000000{i}" for i in range(1, 4)] + ["0a61e000-0000-4000-8000-0000000000aa",
                                                                         "0a61e000-0000-4000-8000-0000000000ab"]
THEN = 1766300060.75  # the inputs' own "now"
r = random.Random(int(os.environ.get("SEED", "23")))
QUEUES = ["simulation_jobs", "geometry_checks", "engineer_talk", "celery", "studies", "study_builds"]


def drawn(path, fn, at):
    out = []
    for line in open(os.path.join(ROOT, "rust", path)):
        d = json.loads(line)
        if d.get("fn") == fn and len(d.get("args", [])) > at:
            out.append(d["args"][at])
    return out


SESSIONS = [s for s in drawn("engineer-owner-rs/inputs.jsonl", "owns_data", 0) if isinstance(s, dict)]
CARDS = [c for c in drawn("card-rules-rs/inputs.jsonl", "as_front", 1) + drawn("card-view-rs/inputs.jsonl", "live_card", 0)
         + drawn("card-rules-rs/inputs.jsonl", "shown", 0) if isinstance(c, dict)]
MARKERS = drawn("card-view-rs/inputs.jsonl", "reading_state", 0) + drawn("card-view-rs/inputs.jsonl", "asked_wait", 1)
WAKES = drawn("card-view-rs/inputs.jsonl", "wake_key", 0)
ASKED = drawn("card-view-rs/inputs.jsonl", "asked_wait", 0)
FACTS = drawn("fea-check-rs/inputs.jsonl", "problem_codes", 0)
NOTES = drawn("user-notes-rs/inputs.jsonl", "clean", 0)
LIVE = [(d["args"][1], d["args"][2]) for d in (json.loads(line) for line in open(os.path.join(ROOT, "rust",
        "card-part-rows-rs", "inputs.jsonl"))) if d.get("fn") == "live_rows_of" and isinstance(d["args"][1], dict)
        and isinstance(d["args"][2], dict) and d["args"][1].get("settings")]
STAGES = [s for s in drawn("card-part-rows-rs/inputs.jsonl", "part_rows", 0) if isinstance(s, dict)]
RECORDS = [None, {}, {"analysis": "fea", "flow": "", "said": "a bracket under load", "why": "FEA"},
           {"analysis": "external_cfd", "flow": "external", "said": "air over it", "why": "flow around"},
           {"analysis": "internal_cfd", "flow": "internal", "said": "water through it", "why": "flow through",
            "inputs": {"input_kind": "body-surface", "openings": {"1": {"role": "inlet", "by": "user"}}}},
           {"analysis": "cfd", "flow": "", "said": "a CFD mesh", "why": "not said"},
           {"flow": "external"}, {"flow": "internal", "said": "kept before the analysis"}]
SPELLED = [lambda j: j, lambda j: j.upper(), lambda j: "{" + j + "}", lambda j: "urn:uuid:" + j.replace("-", ""),
           lambda j: "j1", lambda j: j[:-1] + "\u0661", lambda j: j[:-2], lambda j: " " + j.replace("-", "")[1:]]


def fits(cards):
    """The drawn cards the page model takes (most of them), and a few it refuses."""
    from meshpipeline.application.card_rules import as_front
    from meshpipeline.application.card_view import live_card
    from meshpipeline.contracts.workspace import LiveCard

    def ok(c):
        try:
            got = live_card(as_front("s", c), [], "", (False, ""))
            if got is not None:
                LiveCard.model_validate(got)
            return True
        except Exception:  # noqa: BLE001 - refused
            return False
    good = [c for c in cards if ok(c)]
    return good + [c for c in cards if c not in good][: max(1, len(good) // 20)]


def moved(v, now):
    """The inputs' times moved to around now (the same distance from the inputs' own now)."""
    if isinstance(v, float) and 1.7e9 < v < 1.9e9:
        return now - (THEN - v)
    if isinstance(v, dict):
        return {k: moved(x, now) for k, x in v.items()}
    if isinstance(v, list):
        return [moved(x, now) for x in v]
    return v


sys.path.insert(0, os.path.join(ROOT, "src"))
CARDS = fits(CARDS)
print(f"drawing from {len(SESSIONS)} sessions, {len(CARDS)} cards, {len(MARKERS)} markers, {len(LIVE)} plan forms")


def key(sid, name):
    return f"sessions/{sid}/engineer/{name}"


def put(k, value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8", "surrogatepass")
    store.put_object(BUCKET, k, io.BytesIO(raw), len(raw))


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


def restore(k, raw):
    if raw is None:
        drop(k)
    else:
        put(k, raw)


def keep(k, value):
    """Written as is, cut off, not a dict, or not there."""
    pick = r.random()
    if value is None or pick < 0.08:
        return drop(k)
    if pick < 0.1:
        return put(k, json.dumps(value).encode()[:-2])
    if pick < 0.12:
        return put(k, r.choice([b"[1, 2]", b"null", b"{not json"]))
    put(k, value)


PUSH = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = os.environ.get("REDIS_KEY_PREFIX", "")


def queued():
    """How many messages wait on each Celery queue (priority sub-queues counted with their queue)."""
    out = {}
    for k in PUSH.keys(f"{PREFIX}*"):
        name = k.decode(errors="replace")
        base = name[len(PREFIX):].split("\x06\x16")[0]
        if base in QUEUES and PUSH.type(k) == b"list":
            out[base] = out.get(base, 0) + PUSH.llen(k)
    return out


def post(port, sid, what, body, ctype):
    """(status, content type, body), the card kept after, what was pushed on the part's channel, the queues' growth."""
    try:
        canon = str(uuid.UUID(sid))
    except ValueError:
        canon = sid
    sub = PUSH.pubsub()
    sub.subscribe(f"chat:{canon}:live")
    sub.get_message(timeout=1.0)
    before = queued()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/card/{sid}/{what}", data=body, method="POST",
                                 headers={"X-User-Id": "recorder-user", "Content-Type": ctype})
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    answer = (res.status, res.headers.get("Content-Type"), res.read())
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"])
    sub.close()
    after = queued()
    grown = {q: after.get(q, 0) - before.get(q, 0) for q in set(after) | set(before) if after.get(q, 0) != before.get(q, 0)}
    return answer, get(key(canon, "front_card.json")), pushed, grown


UUID_RE = re.compile(rb"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
CARD_ID_RE = re.compile(rb"c_[0-9a-f]{12}")
HEX32_RE = re.compile(rb"(?<![0-9a-f])[0-9a-f]{32}(?![0-9a-f])")
RUNS = f"{PREFIX}simulation_jobs"


def launched(before):
    """The messages put on `simulation_jobs` since it held `before` (newest first, as LPUSH leaves them), taken off."""
    n = PUSH.llen(RUNS) - before
    if n <= 0:
        return []
    got = PUSH.lrange(RUNS, 0, n - 1)
    PUSH.ltrim(RUNS, n, -1)
    return got[::-1]


def message_seen(raw, known):
    """A Celery message as compared: byte for byte, with the process's own marks aside and its body decoded."""
    raw = re.sub(rb'"(origin|reply_to|delivery_tag)": "[^"]*"', rb'"\1": "*"', raw)
    found = re.search(rb'"body": "([A-Za-z0-9+/=]*)"', raw)
    body = base64.b64decode(found.group(1)) if found else b""
    if found:
        raw = raw.replace(found.group(1), b"BODY")
    return plain(raw, known), plain(body, known)


JOB_COLUMNS = ("SELECT id::text AS id, owner_id, organization_id::text AS org, status::text AS status, "
               "geometry_source_id::text AS src, geometry_interpretation_id::text AS interp, "
               "dispatch_payload::text AS payload, pipeline_backend, pipeline_dispatch_state, pipeline_launch_error, "
               "pipeline_submitted_at IS NULL AS unsubmitted, ended_at IS NULL AS open, started_at IS NULL AS unstarted, "
               "current_attempt, workspace_purged, cancel_reason, failed_reason::text AS failed_reason, "
               "dispute_operation_key FROM simulation_jobs")


def ids_hold(answer, jobs, row, msgs):
    """One new run is one id everywhere: the job row, the session's run, the answer and the Celery message."""
    if len(jobs) != 1:
        return len(jobs) == 0 and not msgs
    jid = jobs[0]["id"]
    ok = row is None or str(row["job_id"]) in (jid, "None")
    if answer[0] == 200:
        ok = ok and json.loads(answer[2]).get("job_id") == jid
    for m in msgs:
        head = json.loads(m)["headers"]
        ok = ok and head.get("id") == jid == head.get("root_id")
    return ok


async def new_jobs(db, known_jobs):
    rows = await db.fetch(JOB_COLUMNS + " WHERE id::text <> ALL($1::text[]) ORDER BY created_at, id", list(known_jobs))
    return [dict(rw) for rw in rows]


def plain(raw, known):
    """A body or a kept record as compared, byte for byte: its write times blanked, and ids made by the ask (a card
    brought back, a run started) that were not there before named alike."""
    if raw is None:
        return None
    raw = re.sub(rb'"(at|pressed_at|approved_at|confirmed_at|created_at|expires_at|dispatched_at|invalidated_at)": '
                 rb'-?[0-9][0-9.e+-]*', rb'"\1": *', raw)
    raw = CARD_ID_RE.sub(lambda m: m.group(0) if m.group(0) in known else b"c_NEW", raw)
    raw = HEX32_RE.sub(lambda m: m.group(0) if m.group(0) in known else b"NEW-HEX", raw)
    return UUID_RE.sub(lambda m: m.group(0) if m.group(0) in known else b"NEW-UUID", raw)


async def row_of(db, sid):
    return await db.fetchrow("SELECT job_id, intake_gate::text AS gate, messages::text AS messages, purpose, "
                             "dimensionality, input_kind, intake_patches::text AS patches, updated_at, request_txt, "
                             "intake_submitted FROM chat_sessions WHERE id = $1", uuid.UUID(sid))


async def put_row(db, sid, row):
    await db.execute("UPDATE chat_sessions SET job_id = $2, intake_gate = $3::jsonb, messages = $4::jsonb, purpose = $5, "
                     "dimensionality = $6, input_kind = $7, intake_patches = $8::jsonb, updated_at = $9, request_txt = $10, "
                     "intake_submitted = $11 WHERE id = $1",
                     uuid.UUID(sid), row["job_id"], row["gate"], row["messages"], row["purpose"], row["dimensionality"],
                     row["input_kind"], row["patches"], row["updated_at"], row["request_txt"], row["intake_submitted"])


def session_seen(row, before, known):
    if row is None:
        return None
    # (each column as stored, so the times in the gate are blanked as written)
    return (tuple(plain(v.encode() if isinstance(v, str) else json.dumps(v).encode(), known)
                  for v in [str(row["job_id"]), row["gate"], row["messages"], row["purpose"], row["dimensionality"],
                            row["input_kind"], row["patches"], row["request_txt"], row["intake_submitted"]]),
            row["updated_at"] != before["updated_at"])


async def seed_rows(db):
    # an upload Opus has no path for (a whole thermal model), and two units the interpretation model reads
    await db.execute("INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, "
                     "sha256, size_bytes, created_at) VALUES ($1, 'recorder-user', $2, 'Board.ecxml', '.ecxml', "
                     "'sources/x/Board.ecxml', repeat('e', 64), 1024, now())", uuid.UUID(SOURCES[-1]), uuid.UUID(ORG))
    for iid, unit, basis in ((UNITS[3], "mm", "file_declared"), (UNITS[4], "in", "user_confirmed")):
        await db.execute("INSERT INTO geometry_interpretations (id, owner_id, geometry_source_id, unit, scale_to_metres, "
                         "basis, evidence, created_at, organization_id) VALUES ($1, 'recorder-user', $2, $3, 0.001, $4, "
                         "'', now(), $5)", uuid.UUID(iid), uuid.UUID(SOURCES[0]), unit, basis, uuid.UUID(ORG))


async def seed(db, sid):
    now = time.time()
    s = r.choice(SESSIONS)
    j = lambda v: None if v is None else json.dumps(v)
    messages = list(s.get("messages") if isinstance(s.get("messages"), list) else [])
    job = uuid.UUID(r.choice(JOBS)) if r.random() < 0.5 else None
    gate = s.get("intake_gate")
    if r.random() < 0.5:  # the runs the conversation marks: the chain to the newest change run
        chain = r.sample(JOBS, r.choice([1, 2, 3]))
        if job is not None and r.random() < 0.7:
            chain = [str(job)] + chain
        messages += [{"role": "assistant", "content": "Started.", "job_id": r.choice([c, c, c.upper()])} for c in chain]
    if r.random() < 0.4:  # the approval's dispatched run, in its own spelling
        gate = {**(gate if isinstance(gate, dict) else {}),
                "approval": r.choice([{"job_id": r.choice(SPELLED)(r.choice(JOBS))}, {}, {"job_id": ""}, [1]])}
    if r.random() < 0.03:
        gate = r.choice([[1], "text"])
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, user_notes = $10::jsonb, "
        "geometry_interpretation_id = $11 WHERE id = $1", uuid.UUID(sid),
        s.get("purpose") if isinstance(s.get("purpose"), str) else None,
        s.get("dimensionality") if isinstance(s.get("dimensionality"), str) else None,
        s.get("input_kind") if isinstance(s.get("input_kind"), str) else None,
        json.dumps(messages), j(gate), j(s.get("intake_patches")),
        uuid.UUID(r.choice(SOURCES)) if r.random() < 0.85 else None, job,
        j(r.choice(NOTES)) if r.random() < 0.6 else None,
        uuid.UUID(r.choice(UNITS)) if r.random() < 0.5 else None)
    for jid in JOBS[:8]:  # each run going or over, now and then one whose final result is no dict
        await db.execute("UPDATE simulation_jobs SET status = $2::jobstatus WHERE id = $1", uuid.UUID(jid),
                         r.choice(["succeeded", "failed", "running", "queued", "succeeded", "cancelled"]))
    if r.random() < 0.05:
        await db.execute("UPDATE simulation_jobs SET final_result = '[1]'::jsonb WHERE id = $1", uuid.UUID(r.choice(JOBS)))
    card = moved(r.choice(CARDS), now)
    pick = r.random()
    if pick < 0.45:  # a card waiting for its Proceed
        card = {**card, "state": "waiting", **({"kind": "plan"} if r.random() < 0.6 else {})}
    elif pick < 0.55:  # a press is starting it (a moment ago: the second press waits for it, rarely)
        card = {**card, "state": "starting", "pressed_at": now - (1 if r.random() < 0.04 else 900)}
    elif pick < 0.85:  # started: what it started, its run over or going
        started = {"job_id": r.choice(SPELLED[:2] * 6 + SPELLED)(r.choice(JOBS)) if r.random() < 0.7 else None,
                   **({"study_id": r.choice(["st_1", 5])} if r.random() < 0.2 else {}),
                   **({"reply": r.choice(["Started.", ""])} if r.random() < 0.5 else {})}
        card = {**card, "state": "approved", "started": started, **({"kind": "plan"} if r.random() < 0.7 else {})}
    elif pick < 0.9:
        card = {**card, "state": "withdrawn"}
    if card.get("kind") == "plan" and LIVE and r.random() < 0.7:  # Opus's plan card: its form and the part it holds
        form, part = r.choice(LIVE)
        card = {**card, "form": form, **({"part": part} if r.random() < 0.8 else {})}
        if card.get("state") == "approved" and r.random() < 0.1:  # (one from before it held every command)
            card = {**card, "form": {**form, "commands": None}}
    if r.random() < 0.5:  # when its plan was put up (a message sent after it is not on it)
        card = {**card, "at": now - r.choice([5, 60, 900, 7200])}
    if r.random() < 0.15:
        card = {**card, "again_of": r.choice(["c_3f9a1b2c4d5e", "c_other"])}
    keep(key(sid, "front_card.json"), card if r.random() < 0.92 else None)
    record = r.choice(RECORDS[2:6] if r.random() < 0.5 else RECORDS)
    keep(f"sessions/{sid}/geometry_check/opus_stage.json", record)
    flow = (record or {}).get("flow") or {"external_cfd": "external", "internal_cfd": "internal"}.get(
        (record or {}).get("analysis"), "")
    proposal = {**r.choice(STAGES), **({"flow": flow} if flow and r.random() < 0.9 else {})} if STAGES else {}
    marker = moved(r.choice(MARKERS), now)
    keep(key(sid, "preread.json"), marker if r.random() < 0.7 else None)
    keep(key(sid, "wake.json"), moved(r.choice(WAKES), now) if r.random() < 0.5 else None)
    keep(key(sid, "preread-asked.json"), moved(r.choice(ASKED), now) if r.random() < 0.5 else None)
    keep(f"sessions/{sid}/geometry_check/scout.json",
         {"status": "done", "facts": r.choice(FACTS),
          **({"proposal": proposal, "opus_stage": record if r.random() < 0.85 else r.choice(RECORDS)}
             if r.random() < (0.9 if flow else 0.5) else {})} if r.random() < (0.9 if flow else 0.7) else None)
    keep(f"sessions/{sid}/geometry_check/confirmed.json",
         {"fea_mesh_as": r.choice(["shell", "mixed", "solid", None])} if r.random() < 0.5 else None)
    newest = r.choice(["k1", "k2"])
    keep(key(sid, "owed.json"), {"key": newest, "since": now - r.choice([1, 30, 600, 7200]), "asked": [newest]}
         if r.random() < 0.6 else None)
    keep(key(sid, f"reply/{newest}.json"),
         {"key": newest, "status": r.choice(["queued", "thinking", "done", "failed", "stopped"]),
          "at": now - r.choice([1, 30, 7200])} if r.random() < 0.6 else None)
    keep(key(sid, f"extras/unasked-{newest}.json"), {"status": "failed", "reply": ""} if r.random() < 0.2 else None)


def part_now(sid):
    """`card_part.part_of(sid)` and the forms whose plan it lacks nothing for (as `card_part.lacks` reads them)."""
    from meshpipeline.application import card_older as CO
    from meshpipeline.application import card_part as CARD
    part = CARD.part_of(sid)
    fits_it = []
    for form, _ in r.sample(LIVE, min(len(LIVE), 120)):
        form = {**form, "commands": form.get("commands") or []}
        try:
            if CO.form(form, "plan") is not None and not CARD.lacks(form, part)[0]:
                fits_it.append(form)
        except Exception:  # noqa: BLE001 - a form it reads with an error
            pass
    return part, fits_it


async def ready_plan(db, sid, now):
    """A plan card whose Proceed starts its run: it lacks nothing, Opus is idle, the part is read as the card holds it,
    the upload and its unit the owner's (now and then another file's unit, or the upload purged), the organisation on a
    plan or on credits, with a meshing standard or none."""
    record = r.choice([RECORDS[2]] * 3 + [RECORDS[3], RECORDS[4]])
    put(f"sessions/{sid}/geometry_check/opus_stage.json", record)
    flow = record.get("flow") or ""
    if flow:  # (the check drawn for the flow and the record set now: nothing is drawn again)
        put(f"sessions/{sid}/geometry_check/scout.json",
            {"status": "done", "facts": r.choice(FACTS), "proposal": {**r.choice(STAGES), "flow": flow},
             "opus_stage": record})
    for name in ("owed.json", "preread.json", "preread-asked.json", "wake.json"):
        drop(key(sid, name))
    if r.random() < 0.5:
        drop(f"sessions/{sid}/geometry_check/confirmed.json")
    source = SOURCES[0] if r.random() < 0.85 else r.choice(SOURCES[1:-1])
    unit = r.choice(UNITS[3:5]) if r.random() < 0.85 else r.choice(UNITS[:3])
    job = uuid.UUID(r.choice(JOBS[:8])) if r.random() < 0.25 else None
    gate = r.choice([None, {"revision": "r3"}, {"approval": {"job_id": r.choice(JOBS)}, "revision": 4},
                     {"selection": {"id": "x", "state": "confirmed"}}, {"unit_question": {"proposed": "mm"}}])
    events = r.choice([[], [{"type": "intake_agent_run", "payload": {"turn": 1}}],
                       [{"type": "public_trace", "payload": {"text": "read the part"}}, {"type": "x", "payload": {}}]])
    said = r.choice(["mesh it for FEA", "air flows over it", "water runs through it"])
    messages = [{"role": "assistant", "content": "Part received."}, {"role": "user", "content": said},
                {"role": "assistant", "content": "Here is the plan.", "reply_key": "k0", "by": "mesh_engineer"}]
    await db.execute("UPDATE chat_sessions SET geometry_source_id = $2, geometry_interpretation_id = $3, job_id = $4, "
                     "intake_gate = $5::jsonb, llm_metadata = $6::jsonb, request_txt = $7, purpose = NULL, "
                     "dimensionality = NULL, input_kind = NULL, intake_patches = NULL, messages = $8::jsonb "
                     "WHERE id = $1", uuid.UUID(sid),
                     uuid.UUID(source), uuid.UUID(unit), job, None if gate is None else json.dumps(gate),
                     json.dumps(events), r.choice([None, "", "mesh it"]), json.dumps(messages))
    await db.execute("UPDATE geometry_sources SET purged_at = CASE WHEN $2 THEN now() ELSE NULL END WHERE id = $1",
                     uuid.UUID(SOURCES[0]), r.random() < 0.05)
    await db.execute("UPDATE organizations SET plan = $2, subscription_status = $3 WHERE id = $1", uuid.UUID(ORG),
                     r.choice(["team", "team", "", "", "starter"]), r.choice(["active", "", "canceled"]))
    await db.execute("UPDATE organization_meshing_standards SET text = $2, shell_elements = $3, shell_elements_set = $4 "
                     "WHERE organization_id = $1", uuid.UUID(ORG), r.choice(["", "Second-order tets near holes.",
                                                                              "  Quads on thin walls  "]),
                     r.choice(["quads", "triangles", "Quads"]), r.random() < 0.5)
    part, forms = await asyncio.to_thread(part_now, sid)
    form = r.choice(forms) if forms and r.random() < 0.9 else r.choice(LIVE)[0]
    if form.get("commands") is None and r.random() < 0.95:  # (a card holding every command of its plan)
        form = {**form, "commands": []}  # (now and then one from before: card_press._row takes them, Python's)
    base = r.choice(CARDS)
    card = {**base, "id": f"c_{uuid.uuid4().hex[:12]}", "revision": r.choice([1, 2, 5]), "kind": "plan", "state": "waiting",
            "form": form, "part": part, "at": now - 1}
    for gone in ("pressed_at", "started", "unread", "again_of", "approved_at"):
        card.pop(gone, None)
    if r.random() < 0.5:
        card["repair"] = {"choice": r.choice(["direct", "repair"]), "why": "", "by": "user"}
    put(key(sid, "front_card.json"), card)
    return card


def body_of(sid, what):
    """The card the page saw (now and then an older revision or another card), and now and then a body pydantic
    refuses or converts (Python's to answer)."""
    try:
        row = json.loads(get(key(sid, "front_card.json")) or b"null")
    except ValueError:
        row = None
    row = row if isinstance(row, dict) else {}
    cid = row.get("id") if isinstance(row.get("id"), str) and r.random() < 0.85 else r.choice(["c_other", "c_3f9a1b2c4d5e"])
    rev = row.get("revision") if isinstance(row.get("revision"), int) and row.get("revision", 0) >= 1 \
        and r.random() < 0.8 else r.choice([1, 2, 3, 9])
    body = {"id": cid, "revision": rev}
    if what == "approve" and r.random() < 0.6:
        body["noted"] = r.random() < 0.5
    pick = r.random()
    if pick < 0.03:
        body["revision"] = r.choice([0, "3", 2.0, True])
    elif pick < 0.05:
        body["id"] = r.choice(["", "x" * 65, 5])
    elif pick < 0.07 and what == "approve":
        body["noted"] = r.choice([1, "yes", None])
    elif pick < 0.09:
        body["extra"] = 1
    return json.dumps(body).encode(), ("text/plain" if r.random() < 0.02 else "application/json")


def near(x, y):
    """The same body but for the reading's `seconds`, at most a second apart (the time between the two asks)."""
    try:
        a, b = json.loads(x), json.loads(y)
    except (TypeError, ValueError):
        return False
    ra, rb = (a or {}).get("part_reading"), (b or {}).get("part_reading")
    if not (isinstance(ra, dict) and isinstance(rb, dict) and isinstance(ra.get("seconds"), (int, float))
            and isinstance(rb.get("seconds"), (int, float)) and abs(ra["seconds"] - rb["seconds"]) <= 1):
        return False
    ra["seconds"] = rb["seconds"]
    return a == b


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    await seed_rows(db)
    finals = {str(rw["id"]): rw["fr"] for rw in await db.fetch("SELECT id, final_result::text AS fr FROM simulation_jobs")}
    bad, tally, seen, timed, started = 0, {}, {}, 0, {}
    fb = os.environ["FALLBACKS"]
    lines = lambda: len(open(fb).read().splitlines()) if os.path.exists(fb) else 0
    for rnd in range(int(os.environ.get("ROUNDS", "80"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 8 == 0 else [])
        for sid in sids:
            for what in os.environ.get("WHAT", "approve,change").split(","):
                if sid in OWN:
                    for jid, fr in finals.items():
                        await db.execute("UPDATE simulation_jobs SET final_result = $2::jsonb WHERE id = $1",
                                         uuid.UUID(jid), fr)
                    await seed(db, sid)
                    ready = await ready_plan(db, sid, time.time()) \
                        if what == "approve" and r.random() < float(os.environ.get("READY", "0.5")) else None
                try:
                    canon = str(uuid.UUID(sid))
                except ValueError:
                    canon = sid
                kept = [key(canon, "front_card.json"), f"sessions/{canon}/geometry_check/opus_stage.json",
                        f"sessions/{canon}/geometry_check/scout.json", f"sessions/{canon}/geometry_check/confirmed.json"]
                before = [get(k) for k in kept]
                srow = await row_of(db, canon) if sid in OWN else None
                known = set(UUID_RE.findall(json.dumps([OWN, JOBS, SOURCES, UNITS, ORG]).encode()))
                known |= set(UUID_RE.findall(before[0] or b"")) | set(CARD_ID_RE.findall(before[0] or b""))
                if srow is not None:
                    known |= set(UUID_RE.findall(json.dumps([srow["gate"], srow["messages"]]).encode().lower()))
                    known |= set(UUID_RE.findall(json.dumps([srow["gate"], srow["messages"]]).encode()))
                body, ctype = body_of(canon, what)
                if sid in OWN and ready is not None and r.random() < 0.8:
                    # (the card the page shows)
                    body, ctype = json.dumps({"id": ready["id"], "revision": ready["revision"],
                                              **({"noted": True} if r.random() < 0.5 else {})}).encode(), "application/json"
                jobs0 = {rw["id"] for rw in await db.fetch("SELECT id::text AS id FROM simulation_jobs")}
                runs0 = PUSH.llen(RUNS)
                py = await asyncio.to_thread(post, 18100, sid, what, body, ctype)
                pyrow = session_seen(await row_of(db, canon), srow, known) if srow is not None else None
                pyraw, pyrawmsgs = await new_jobs(db, jobs0), launched(runs0)
                pyheld = ids_hold(py[0], pyraw, await row_of(db, canon) if srow is not None else None, pyrawmsgs)
                pyjobs = plain(json.dumps(pyraw).encode(), known)
                pymsgs = [message_seen(m, known) for m in pyrawmsgs]
                pyfiles = [plain(get(k), known) for k in kept[3:]]
                for k, raw in zip(kept, before):
                    restore(k, raw)
                if srow is not None:
                    await put_row(db, canon, srow)
                await db.execute("DELETE FROM simulation_jobs WHERE id::text <> ALL($1::text[])", list(jobs0))
                again = await row_of(db, canon) if srow is not None else None  # (its updated_at as put back)
                had = lines()
                rs = await asyncio.to_thread(post, 18200, sid, what, body, ctype)
                rsrow = session_seen(await row_of(db, canon), again, known) if srow is not None else None
                rsraw, rsrawmsgs = await new_jobs(db, jobs0), launched(runs0)
                rsheld = ids_hold(rs[0], rsraw, await row_of(db, canon) if srow is not None else None, rsrawmsgs)
                rsjobs = plain(json.dumps(rsraw).encode(), known)
                rsmsgs = [message_seen(m, known) for m in rsrawmsgs]
                if rsraw:
                    started[by] = started.get(by, 0) + 1
                rsfiles = [plain(get(k), known) for k in kept[3:]]
                by = "Rust" if lines() == had else "Python"
                status = py[0][0]
                k = f"{what} {by} {status}"
                tally[k] = tally.get(k, 0) + 1
                if status in (409, 200):
                    try:
                        detail = json.loads(py[0][2])
                        why = (detail.get("detail") or {}).get("message") if status == 409 else (
                            detail.get("reply") or ("job" if detail.get("job_id") else "card back"))
                        k = f"  {what} {status}: {str(why)[:50]}"
                        seen[k] = seen.get(k, 0) + 1
                    except (ValueError, AttributeError):
                        pass
                a = (py[0][0], py[0][1], plain(py[0][2], known), plain(py[1], known), [plain(p, known) for p in py[2]],
                     py[3], pyrow, pyjobs, pymsgs, pyfiles, pyheld)
                b = (rs[0][0], rs[0][1], plain(rs[0][2], known), plain(rs[1], known), [plain(p, known) for p in rs[2]],
                     rs[3], rsrow, rsjobs, rsmsgs, rsfiles, rsheld)
                if a != b and a[:2] == b[:2] and a[3:] == b[3:] and near(a[2], b[2]):
                    timed += 1
                elif a != b or not rsheld:
                    bad += 1
                    if bad < 12:
                        names = ["status", "type", "body", "kept card", "pushes", "queues", "session row", "jobs",
                                 "run messages", "confirmation", "one id"]
                        print("DIFF", rnd, what, sid, body, [n for n, x, y in zip(names, a, b) if x != y])
                        for n, x, y in zip(names, a, b):
                            if x != y:
                                print("  ", n, "\n  python", x, "\n  rust  ", y)
                if srow is not None:
                    await put_row(db, canon, srow)
                for k, raw in zip(kept, before):
                    restore(k, raw)
                await db.execute("DELETE FROM simulation_jobs WHERE id::text <> ALL($1::text[])", list(jobs0))
    await db.close()
    asked = sum(v for k, v in tally.items())
    rust = sum(v for k, v in tally.items() if " Rust " in k)
    print(f"asked {asked}, differ {bad}, reading seconds a second apart {timed}, answered by Rust {rust}, "
          f"left to Python {asked - rust}; asks that made a job: by Rust {started.get('Rust', 0)}, "
          f"by Python {started.get('Python', 0)}")
    for k in sorted(tally):
        print(f"  {k}: {tally[k]}")
    for k in sorted(seen):
        print(f"{k}: {seen[k]}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
