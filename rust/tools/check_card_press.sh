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
#     none, the owner's runs going or over (quotas), notes and intake events on the session (MARKED, 0.3, of the plans
#     with intake events holding values serde cannot: ints past 64 bits, dicts that read like the store's markers,
#     texts and lists saferepr cuts, deep nesting; the tally says how many of those runs Rust started);
#   - presses of a version card (VERSION of those, 0.3): a proposal as `version_service.propose` writes it on a
#     finished run of the part (its build in the ledger with facts and pictures, its files in the store: every class a
#     version carries, a solver export, one it never carries, now and then one whose object is gone or two of one
#     name), naming some of the items the build delivered (and now and then none of them, or the settings and the
#     pictures), its name and number new or taken, its build there or not; now and then a proposal made already (its
#     version there or not), one no longer waiting, one of another kind or part, or a payload of another shape.
# The same ask goes to the Python API alone and to the Rust front door, the store, the session's row and the run put
# back between the two: status and body (byte for byte, new ids aside, and the reading's `seconds` at most
# a second apart), the card each one keeps (its times and new
# ids aside), the part check's confirmation file, the session's row (its run, gate, messages, columns and request; whether
# `updated_at` moved), the jobs each creates (every column but times and ids; times as set or not), what each pushes
# on the part's channel, how many messages each puts on the Celery queues and, on `simulation_jobs`, each message
# byte for byte (its body decoded; the process's own `origin`, `reply_to` and `delivery_tag` aside) must be the same;
# and for a version: the versions each makes (every column, the new id aside; the archive's size as its own object's),
# the proposal (status, version, whether it was updated), the builds' labels, and every object under `versions/` (names,
# content types and bytes; each archive rebuilt with Python's own `zipfile` from its members must be its bytes exactly,
# its members alike, their DOS times aside, and every deflated member zlib's own stream of its content).
#   - presses of a study card (STUDY of those, 0.3): a study put up as `study_lead.propose` puts it (the study row, the
#     lead's state with its first round of 1-4 points, the card; its kind now and then a family or a region swarm - its
#     base build and planned regions as plan_region_swarm keeps them, its trials started already now and then, or
#     regions its trials cannot be made from),
#     beside studies of the other parts building now (workers out holding the pool's places, workers waiting that the
#     press's pump may start); now and then a study no longer waiting or running, a lead state of another shape or of
#     another part, a budget used, a study of another part, a round already run (a worker working in it), a brief the
#     round cannot read, times off the second, a card naming no study; loose cards and the turn owed or not.
#     Compared besides: every studies, study_rounds and part_builds row (times as kept, or whether they moved; a JSON
#     null told from NULL), every lead.json and loose.json, each message on `study_workers` byte for byte, and every
#     push on every part's channel. The workspace hooks are loaded in both Python processes first (`warm_hooks`): a
#     fresh Python process keeps no round card loose, Rust always does.
#   - presses of a family card (FAMILY of those, 0.2): a family put up as `version_service.propose_family` and the
#     lead's propose_family tool put it (the study row, the proposal, the lead's state, the card), fresh or around a
#     delivered build of the part (two members built, the base build named in the round's why: the part's names read,
#     its ledger synced), beside studies of the other parts building now; now and then one started already whose adding
#     card is in front (`propose_extension`: the study ended, stopped or running, its budget used or not, the lead's
#     state and the chat's study_lead.json as the lead left them or of another shape), one started that adds nothing,
#     a family of another part or none, a study no longer waiting, of another part or past its budget (or with room for
#     fewer members than the round builds), a payload the briefs or the why cannot be made from, every member built
#     already, a plan of four. Compared besides: every version_proposals row and each chat's study_lead.json.
#   - plan cards of a flow around a part on the ground (main #677, GROUNDED of the ready plan cards, 0.25): each
#     mesher or none, the part's ground guess yes or no, the card's own ground row or none; the tally says how many
#     presses each side held for the ground.
#   - the credit gate every study round and family round passes (main #699, CREDITS of the study and family presses,
#     0.6): the study's tenant as the round is charged to it - the part's organisation (its runs going) or one with none
#     going, each on credits whose balance covers none, some or all of the round's builds (just short, exact, over),
#     or on a paying plan; no organisation with the owner's account there (verify first) or not. The tally says how many of those presses each side refused for credits and how many rounds started.
#   - presses of a change card (CHANGE of those, 0.1): an older route's card put up before the part was Opus's, holding
#     the messages sent while a run was going (`data.notes`: typed, told, empty, or of another shape) or a send-back
#     (`data.body`: words, none, marks, or a body pydantic refuses) on the part's own finished run (its conversation found
#     by the payload or by the session's run), a seeded run going, over or cancelled, another part's run, one of no
#     tenant's, a run id in another spelling, or none; Opus's latest turn ended or going, the turns nobody typed so far;
#     now and then a conversation kept as an empty dict. A share of the send-back cards (CHANGE_MARKS, 0.35) holds marks
#     (up to past DISPUTE_MAX_FLAGS) with the part's face map seeded as the product keeps it (rust/tools/seed_face_map.py:
#     kept, early, named but gone, none, cut off, another dtype, a unit only Python reads).
#     Compared besides: every object under the conversation's engineer folder (Opus's slot and pointer, the early marker,
#     the turns nobody typed; new keys and write times blanked), each engineer_talk message byte for byte (its body
#     decoded, the process's own marks aside) and the conversation's turn line. A share of the change cards
#     (KEPT_CHANGE, 0.3) is pressed on a kept route (the part's upload taken off: no Opus path owns it), where the press
#     is the older path's: the messages' change run (`engineer_followup.start_change`) or the send-back's
#     (`simulation.send_change(pressed=True)`: the change run or the second look started as a child job), each a new
#     job, its payload and its Celery message compared byte for byte (a new note's time blanked); a share of those
#     (WHOLE, 0.5, drawn from a Random of its own) has the part's finished run keep its own payload whole (now and then
#     with its conversation's id spelled otherwise, an earlier dispute, an engine, a key the run contract refuses or a
#     value only Python reads), the rest start from `_rerun_base`; the tally names those presses "on a kept route".
# The tally says how many asks Rust answered itself. Needs the recording stack up and
# rust/app built with `CARD_READ_HERE` on (target/debug/run_api). Exit 0 when they agree. ROUNDS (80), SEED (23),
# READY (the share of Proceeds on a card that would start, 0.5), VERSION (the share of those on a version card, 0.3),
# STUDY (the share on a study card, 0.3), FAMILY (the share on a family card, 0.2), CHANGE (the share on a change
# card, 0.1) and WHAT ("approve,change") shape the run.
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
# each server in a session of its own (the Rust one starts the Python original as its child), so that on the way out
# SIGTERM, 10 s, then every process of both sessions is killed: no server outlives the check holding the stack's lock
setsid "$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cp-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 setsid "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/cp-rust.log" 2>&1 & RS=$!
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
from seed_face_map import picked, seeded as seed_map  # noqa: E402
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
QUEUES = ["simulation_jobs", "geometry_checks", "engineer_talk", "celery", "studies", "study_builds", "study_workers"]
VJOBS = [f"0a10b000-0000-4000-8000-0000000009{i:02d}" for i in range(1, 5)]  # each own part's finished run
VERSION = float(os.environ.get("VERSION", "0.3"))
STUDY = float(os.environ.get("STUDY", "0.3"))
FAMILY = float(os.environ.get("FAMILY", "0.2"))
CHANGE = float(os.environ.get("CHANGE", "0.1"))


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
    sub.psubscribe("chat:*:live")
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
        if m and m.get("type") == "pmessage":
            pushed.append(STAMP_RE.sub(b'"STAMP"', m["channel"] + b" " + m["data"]))
    sub.close()
    after = queued()
    grown = {q: after.get(q, 0) - before.get(q, 0) for q in set(after) | set(before) if after.get(q, 0) != before.get(q, 0)}
    return answer, get(key(canon, "front_card.json")), pushed, grown


STAMP_RE = re.compile(rb'"20[0-9]{2}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"')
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
    # (a change card's run on a kept route is a child of the run it changes - simulation._change_request /
    # _second_look, its `dispute_operation_key` set: the conversation keeps its own run, launched or not)
    child = jobs[0].get("dispute_operation_key") is not None
    ok = row is None or str(row["job_id"]) in (jid, "None") or child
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
    raw = re.sub(rb'"(at|pressed_at|approved_at|confirmed_at|created_at|expires_at|dispatched_at|invalidated_at|started)": '
                 rb'-?[0-9][0-9.e+-]*', rb'"\1": *', raw)
    # (a note's time as user_notes.make writes it, also inside a payload kept as text: a change run's new note)
    raw = re.sub(rb'(\\?"at\\?": \\?"|\'at\': \')[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}\+00:00', rb'\1*',
                 raw)  # (and as the Celery message's kwargsrepr writes it)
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
    # each own part's finished run, with the files a version carries (and one it never carries, one whose object is
    # gone, two of one name), numbered into the part's ledger
    for sid, jid, engine in zip(OWN, VJOBS, ["gmsh", "cfmesh", "netgen", "gmsh"]):
        await db.execute("INSERT INTO simulation_jobs SELECT (jsonb_populate_record(NULL::simulation_jobs, to_jsonb(j) || "
                         "jsonb_build_object('id', $1::text, 'dispatch_payload', jsonb_build_object('session_id', $2::text), "
                         "'final_result', j.final_result || jsonb_build_object('engine', $3::text, 'job_id', $1::text)))).* "
                         "FROM simulation_jobs j WHERE j.id = '0a10b000-0000-4000-8000-000000000001'", jid, sid, engine)
        files = [("mesh", "mesh", "mesh.msh"), ("bundle", "mesh_bundle", "Case mesh.tar.gz"),
                 ("repair", "repair_report", "repair_report-ab12.json"), ("hints", "mesh_hints", "hints.json"),
                 ("signoff_report", "signoff_report", "signoff.html"), ("export_shell_calculix", "mesh", "out/shell.inp"),
                 ("viewer_data", "viewer_data", "viewer.json"), ("gone", "repair_report", "gone.json"),
                 ("twin", "mesh_hints", "sub/hints.json"), ("picture", "signoff_report", "view.png")]
        for i, (logical, kind, name) in enumerate(files):
            k = f"jobs/{jid}/{name}"
            await db.execute("INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, "
                             "execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES "
                             "($1, $2, $3::artifacttype, $4, 1, 0, $5, $6, NULL, now(), now())",
                             uuid.uuid4(), uuid.UUID(jid), kind, logical, k, 1000 + i)
            if logical != "gone":
                pick = r.random()
                body = (b"" if pick < 0.1 else os.urandom(r.randint(1, 40000)) if pick < 0.5
                        else ("$MeshFormat 4.1 0 8 é\n" * r.randint(1, 3000)).encode())
                put(k, body)
    from meshpipeline.application import build_ledger as LEDGER
    for sid in OWN:
        await asyncio.to_thread(LEDGER.list_builds, sid)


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


#: MARKED (0.3) of the started plans carry, in the session's intake events (the payload's `intake_events`), values a
#: stored document holds and serde cannot (rust/app/src/stored_json.rs reads them into markers queue.rs writes as Celery
#: does): ints past 64 bits (one spelled 1e400), dicts that read like the store's markers, texts and lists past
#: saferepr's 1024 characters, nesting past its three levels.
PLAN_MARKED = [False]
MARKER_LIKE = [{"$int": "1"}, {"$int": {"k": "v"}}, {"$utf16": [104, 105]}, {"$num": "NaN"}, {"$num": "x"},
               {"$object": {"a": 1}}, {"$codepoints": [104]}, {"$tuple": [1, 2]}, {"$set": [1]}, {"$float": "1.0"},
               {"$dict": [[1, 2]]}, {"$bytes": [1]}, {"$repr": "X", "text": "X()"}, {"$object": "Foo", "attrs": {}}]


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
        return "__1e400__"
    if d < 6 and p < 0.82:
        return {r.choice(["n", "$int", "it's", "deep"]) + str(i): marked_value(d + 1) for i in range(r.randint(1, 3))}
    if d < 6:
        return [marked_value(d + 1) for _ in range(r.randint(1, 3))]
    return 12345678901234567890123


async def ready_plan(db, sid, now):
    """A plan card whose Proceed starts its run: it lacks nothing, Opus is idle, the part is read as the card holds it,
    the upload and its unit the owner's (now and then another file's unit, or the upload purged), the organisation on a
    plan or on credits, with a meshing standard or none."""
    on_ground = r.random() < GROUNDED
    record = RECORDS[3] if on_ground else r.choice([RECORDS[2]] * 3 + [RECORDS[3], RECORDS[4]])
    put(f"sessions/{sid}/geometry_check/opus_stage.json", record)
    flow = record.get("flow") or ""
    if flow:  # (the check drawn for the flow and the record set now: nothing is drawn again)
        proposal = {**r.choice(STAGES), "flow": flow}
        if on_ground:  # (the part check's ground guess, as the card's part reads it)
            proposal["grounded"] = r.choice([True, True, False])
        put(f"sessions/{sid}/geometry_check/scout.json",
            {"status": "done", "facts": r.choice(FACTS), "proposal": proposal, "opus_stage": record})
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
    PLAN_MARKED[0] = r.random() < float(os.environ.get("MARKED", "0.3"))
    if PLAN_MARKED[0]:
        events = events + [r.choice([{"type": "intake_agent_run", "payload": {f"m{i}": marked_value()
                                                                              for i in range(r.randint(1, 4))}},
                                     r.choice(MARKER_LIKE), [marked_value(), marked_value()]])]
    said = r.choice(["mesh it for FEA", "air flows over it", "water runs through it"])
    messages = [{"role": "assistant", "content": "Part received."}, {"role": "user", "content": said},
                {"role": "assistant", "content": "Here is the plan.", "reply_key": "k0", "by": "mesh_engineer"}]
    await db.execute("UPDATE chat_sessions SET geometry_source_id = $2, geometry_interpretation_id = $3, job_id = $4, "
                     "intake_gate = $5::jsonb, llm_metadata = $6::jsonb, request_txt = $7, purpose = NULL, "
                     "dimensionality = NULL, input_kind = NULL, intake_patches = NULL, messages = $8::jsonb "
                     "WHERE id = $1", uuid.UUID(sid),
                     uuid.UUID(source), uuid.UUID(unit), job, None if gate is None else json.dumps(gate),
                     json.dumps(events).replace('"__1e400__"', "1e400"), r.choice([None, "", "mesh it"]),
                     json.dumps(messages))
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
    LAST_GROUND["kind"] = ""
    if on_ground and isinstance(card.get("form"), dict) and isinstance(card["form"].get("settings"), list):
        grounded(card)
    put(key(sid, "front_card.json"), card)
    return card


#: the share of ready plan cards made a flow around a part on the ground (main #677: the card holds Proceed while its
#: mesher cannot lay that ground), with each mesher, the ground row set on the card or left to the part's guess
GROUNDED = float(os.environ.get("GROUNDED", "0.25"))
LAST_GROUND = {"kind": ""}
GROUND_MESHERS = ["cfmesh", "snappy", "bodyfit", "gmsh", "netgen", "vmtk", "shell", None]


def grounded(card):
    """The plan card's form on a flow around the part (its part as part_of reads it, left alone: a part other than the
    session's would be restaged first), with a mesher drawn and now and then its own ground row."""
    form = card["form"]
    stage = (card.get("part") or {}).get("stage") or {}
    m = r.choice(GROUND_MESHERS)
    settings = [x for x in form["settings"] if not (isinstance(x, dict) and x.get("key") == "mesher" and not x.get("where"))]
    if m is not None:
        settings.insert(0, {"stage": "Mesher", "key": "mesher", "label": "Mesher", "value": m, "unit": "", "editable": True})
    row = r.choice([None, None, True, False])
    if row is not None:
        settings.append({"key": "ground", "label": "On the ground", "value": row, "editable": True})
    card.update(form={**form, "settings": settings, "goal": {"analysis": "cfd", "flow": "external"}})
    LAST_GROUND["kind"] = f"{m or 'no mesher'}, part on the ground {stage.get('grounded')!r}, ground row {row!r}"


LAST_CHANGE = {"kind": "", "marks": ""}  # what the newest ready_change put up: the messages left by a run, or a send-back
#: the share of the send-back cards holding marks, with the part's face map seeded (CHANGE_MARKS)
CHANGE_MARKS = float(os.environ.get("CHANGE_MARKS", "0.35"))
#: the share of the change cards pressed on a kept route (KEPT_CHANGE)
KEPT_CHANGE = float(os.environ.get("KEPT_CHANGE", "0.3"))
#: the share of those whose part's finished run keeps its own payload whole (WHOLE: `job_id` and `owner_id` in it, so the
#: change run starts from it rather than from `_rerun_base`), drawn from a Random of its own so the seeds stay as they were
WHOLE = float(os.environ.get("WHOLE", "0.5"))
RW = random.Random(int(os.environ.get("SEED", "23")) * 7919 + 1)


def whole_payload(sid, jid):
    """A finished run's own dispatch payload as the approval dispatched it (job_id, owner_id and the intake fields),
    now and then its conversation's id in another spelling or another part's, earlier notes, an engine, an earlier
    dispute (a change drops it), a mark only Python reads, or a key the run contract refuses."""
    pay = {"schema_version": 2, "job_id": jid, "owner_id": "recorder-user",
           "session_id": RW.choice([sid] * 6 + [sid.upper(), RW.choice(OWN)]),
           "purpose": RW.choice(["structural", "internal_cfd", "external_cfd", "", "conjugate_heat_transfer"]),
           "domain": RW.choice(["bracket", ""]),
           # (a 2D case or the multi-region thermal run is a kept route's run: the older path; else the run is Opus's)
           "dimensionality": RW.choice(["2D", "2D", "3d", ""]), "input_kind": RW.choice(["solid", ""]),
           "intake_patches": RW.choice([[], [{"name": "inlet", "role": "inlet"}]]),
           "review_brief_txt": RW.choice(["", "Check the fillets.", "naïve façade ✓"]),
           "request_txt": "", "geometry_source": None, "geometry_interpretation": None,
           "user_notes": RW.choice([[], [{"text": "3 mm global cell size", "source": "console", "turn": None,
                                         "at": "2026-12-01T10:00:00+00:00"}]])}
    if RW.random() < 0.3:
        pay["mesh_engine"] = RW.choice(["gmsh", "netgen", "nonsense"])
    if RW.random() < 0.15:
        pay["user_dispute"] = {"of_job_id": jid, "mode": "rebuild"}
    if RW.random() < 0.12:
        pay["not_a_run_key"] = 1
    if RW.random() < 0.04:
        pay["purpose"] = {"$x": 1}
    if RW.random() < 0.1:  # (no conversation named: found by the session's run, or none - the older path alone)
        pay.pop("session_id")
    return pay


#: the share of the kept send-back presses whose operation a child already made (REPLAY: launched, or never launched),
#: and of the kept presses whose run's workspace was purged (PURGED: with the delivery's kept seed now and then)
REPLAY = float(os.environ.get("REPLAY", "0.15"))
PURGED = float(os.environ.get("PURGED", "0.15"))
CHILDREN = [f"0a10c000-0000-4000-8000-0000000000{i:02d}" for i in range(1, 3)]


async def kept_extras(db, sid, own, data):
    """On a kept route: the tenant's credits topped up now and then (a change run is charged as any run), the run's
    workspace purged (with or without its kept seed), and a child the card's operation made already."""
    if RW.random() < 0.7:
        await balance_to(db, ORG, 1000)
    if RW.random() < PURGED:
        await db.execute("UPDATE simulation_jobs SET workspace_purged = true WHERE id = $1", uuid.UUID(own))
        LAST_CHANGE["kind"] += ", its workspace purged"
        if RW.random() < 0.5:
            await db.execute("INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, "
                             "execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES "
                             "($1, $2, 'mesh'::artifacttype, 'review_seed', 1, 0, $3, 10, NULL, now(), now())",
                             uuid.uuid4(), uuid.UUID(own), f"jobs/{own}/seed.tar")
            LAST_CHANGE["kind"] += " (its seed kept)"
    body = data.get("body") if isinstance(data, dict) else None
    if isinstance(body, dict) and not body.get("flags") and isinstance(body.get("comment"), str) \
            and data.get("of_job") == own and RW.random() < REPLAY:
        from meshpipeline.application.dispute_key import operation_key
        mode = body.get("mode") if body.get("mode") in ("rebuild", "accept") else "rebuild"
        key = operation_key("recorder-user", own, {"mode": mode, "comment": body["comment"][:2000], "flags": []})
        failed = RW.random() < 0.4
        await db.execute("INSERT INTO simulation_jobs SELECT (jsonb_populate_record(NULL::simulation_jobs, to_jsonb(j) || "
                         "jsonb_build_object('id', $1::text, 'status', 'failed', 'dispute_operation_key', $2::text, "
                         "'pipeline_dispatch_state', $3::text))).* FROM simulation_jobs j "
                         "WHERE j.id = '0a10b000-0000-4000-8000-000000000001'",
                         CHILDREN[0], key, "launch_failed" if failed else "submitted")
        LAST_CHANGE["kind"] += ", its child made already" + (" (never launched)" if failed else "")


async def wholes_back(db):
    """Each own part's finished run with the payload and workspace the seed gave it, no seed kept, no child seeded."""
    for sid, jid in zip(OWN, VJOBS):
        await db.execute("UPDATE simulation_jobs SET dispatch_payload = jsonb_build_object('session_id', $2::text), "
                         "workspace_purged = false WHERE id = $1", uuid.UUID(jid), sid)
    await db.execute("DELETE FROM artifacts WHERE logical_key = 'review_seed' AND job_id = ANY($1::uuid[])",
                     [uuid.UUID(j) for j in VJOBS])
    await db.execute("DELETE FROM simulation_jobs WHERE id = ANY($1::uuid[])", [uuid.UUID(c) for c in CHILDREN])
CHANGE_WORDS = ["make the fillets finer please", "coarser near the bolt holes, it is too slow", "", "   ",
                "add four layers on the inlet wall", "the {said} braces stay", "naïve façade — refine it",
                "細かくしてください", "100% finer at the leading edge", "x" * 300, "line one\nline two"]


async def ready_change(db, sid, card):
    """An older route's change card on the part, put up before the part was Opus's: the messages sent while a run was
    going (engineer_followup's card: `data.notes`) or a send-back on a finished run (simulation._on_the_card's:
    `data.body`, now and then with marks, empty, or of another shape), on the part's own finished run (its conversation
    found by the payload, or by the session's run now and then), a seeded run going, over or cancelled, another part's
    run, one of no tenant's, or a run id in another spelling; Opus's latest turn as it stands, the turns nobody typed."""
    own = VJOBS[OWN.index(sid)]
    pick = r.random()
    of_job = (own if pick < 0.55 else r.choice(JOBS) if pick < 0.8 else r.choice([v for v in VJOBS if v != own])
              if pick < 0.85 else str(uuid.uuid4()) if pick < 0.9 else r.choice(SPELLED[1:])(own))
    if r.random() < 0.03:
        of_job = r.choice(["", None, 5])
    if of_job == own and r.random() < 0.3:  # (its conversation found by the session's own run)
        await db.execute("UPDATE chat_sessions SET job_id = $2 WHERE id = $1", uuid.UUID(sid), uuid.UUID(own))
    if r.random() < 0.5:
        notes = [{"id": f"m{i}", "words": r.choice(CHANGE_WORDS), **({"told": True} if r.random() < 0.1 else {})}
                 for i in range(r.choice([0, 1, 1, 2, 3]))]
        data = {"of_job": of_job, "notes": notes}
        if r.random() < 0.04:
            data["notes"] = r.choice(["a note", {"m": 1}, None])
        rows = [["Change", n["words"].strip()] for n in notes if n["words"].strip() and not n.get("told")]
        LAST_CHANGE["kind"], LAST_CHANGE["marks"] = "notes", ""
    else:
        LAST_CHANGE["marks"] = ""
        body = {"flags": [], "comment": r.choice(CHANGE_WORDS), "mode": r.choice(["rebuild"] * 4 + ["accept", "other"])}
        if r.random() < 0.08:
            body["flags"] = [{"x": 0.01, "y": 0.0, "z": 0.02, "patch": "", "note": "here"}]
        if r.random() < CHANGE_MARKS:
            # marks, and the part's face map as the product keeps it (rust/tools/seed_face_map.py)
            sk = f"sessions/{sid}/geometry_check/scout.json"
            try:
                check = json.loads(get(sk) or b"")
            except ValueError:
                check = None
            check, fobjs, names, what = seed_map(r, check if isinstance(check, dict) else None)
            put(sk, check)
            for name, raw in fobjs.items():
                restore(f"sessions/{sid}/geometry_check/{name}", raw)
            body["flags"] = [{"x": 0.01, "y": r.uniform(-0.02, 0.02), "z": 0.02, "patch": "", "note": r.choice(["", "here", " a  b "]),
                              **r.choice([{}, {"ask": "finer"}, {"size_mm": 2}, {"faces": picked(r, names, most=2)},
                                          {"normal": [0, 0, 1]}, {"span": 0.01}])} for _ in range(r.choice([1, 2, 3, 21]))]
            if r.random() < 0.85:  # (accepting with marks is the model's refusal)
                body["mode"] = "rebuild" if body["mode"] == "accept" else body["mode"]
            LAST_CHANGE["marks"] = what
        if r.random() < 0.05:
            body = r.choice([{"comment": "finer"}, {"comment": None}, {"flags": None, "comment": "finer"}, "finer",
                             {"comment": 5}, {}])
        data = {"of_job": of_job, "body": body}
        rows = [["Change", "a change sent on the delivered mesh"]]
        LAST_CHANGE["kind"] = "send-back"
    if r.random() < 0.03:
        data = r.choice([[["of_job", of_job]], "data", None])
    if r.random() < 0.3:  # Opus's latest turn: ended, or going
        newest = uuid.uuid4().hex
        put(key(sid, "owed.json"), {"key": newest, "since": time.time() - 60, "asked": ["k0", newest]})
        put(key(sid, f"reply/{newest}.json"), {"key": newest, "status": r.choice(["done", "failed", "thinking"]),
                                               "at": time.time() - 30})
        if r.random() < 0.5:
            put(key(sid, f"extras/turn-{newest}.json"), {"asked": "Which face is the inlet?"})
    if r.random() < 0.05:  # a conversation kept as an empty dict (no message, as `messages or []` reads it)
        await db.execute("UPDATE chat_sessions SET messages = '{}'::jsonb WHERE id = $1", uuid.UUID(sid))
    if r.random() < 0.3:  # the turns nobody typed so far
        keep(key(sid, "extras/unasked.json"), [uuid.uuid4().hex for _ in range(r.choice([1, 3, 200]))])
    if r.random() < KEPT_CHANGE:  # (a kept route: no upload on the conversation, so no Opus path owns the part)
        await db.execute("UPDATE chat_sessions SET geometry_source_id = NULL WHERE id = $1", uuid.UUID(sid))
        LAST_CHANGE["kind"] += " on a kept route"
        if RW.random() < WHOLE:  # (its finished run's own payload whole: the change run starts from it)
            await db.execute("UPDATE simulation_jobs SET dispatch_payload = $2::jsonb WHERE id = $1", uuid.UUID(own),
                             json.dumps(whole_payload(sid, own)))
            LAST_CHANGE["kind"] += ", its run's payload whole"
        await kept_extras(db, sid, own, data)
    card = {**card, "kind": "change", "ref": str(of_job), "card_title": "Change the delivered mesh", "rows": rows,
            "data": data}
    for gone in ("form", "part", "repair"):
        card.pop(gone, None)
    put(key(sid, "front_card.json"), card)
    return card


def eng_objects(canon):
    """Every object under each own part's engineer folder (Opus's turns, the card, the turns nobody typed): a send-back
    card's turn goes to the conversation of the run it was sent on, which may be another part's."""
    out = {}
    for sid in set(OWN) | {canon}:
        try:
            names = [o.object_name for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/engineer/", recursive=True)]
        except Exception:  # noqa: BLE001 - none
            continue
        out.update({n: get(n) for n in names})
    return out


async def chats_of(db):
    """Each own part's conversation as kept."""
    return {str(rw["id"]): rw["m"] for rw in await db.fetch(
        "SELECT id, messages::text AS m FROM chat_sessions WHERE id = ANY($1::uuid[]) ORDER BY id", [uuid.UUID(x) for x in OWN])}


async def chats_back(db, before):
    for sid, m in before.items():
        await db.execute("UPDATE chat_sessions SET messages = $2::jsonb WHERE id = $1", uuid.UUID(sid), m)


def eng_back(canon, before):
    now = eng_objects(canon)
    for k in set(now) | set(before):
        if now.get(k) != before.get(k):
            restore(k, before.get(k))


def eng_seen(canon, before, known):
    """What the ask changed under the engineer folder: names and bodies with new keys and write times blanked."""
    now = eng_objects(canon)
    out = []
    for k in sorted(set(now) | set(before)):
        if now.get(k) != before.get(k):
            raw = plain(now.get(k), known)
            if raw is not None:
                raw = re.sub(rb'"(since|began|ended)": -?[0-9][0-9.e+-]*', rb'"\1": *', raw)
            out.append((plain(k.encode(), known), raw))
    return sorted(out)


TALKS = f"{PREFIX}engineer_talk"


def lines_of(canon):
    return [f"{PREFIX}chat:turns:{sid}" for sid in sorted(set(OWN) | {canon})]


def talks_taken(canon, known):
    """The engineer_talk messages and each own conversation's turn line the ask left, compared as kept, then taken off."""
    msgs = [message_seen(m, known) for m in PUSH.lrange(TALKS, 0, -1)[::-1]]
    turns = [[plain(x, known) for x in PUSH.lrange(line, 0, -1)] for line in lines_of(canon)]
    PUSH.delete(TALKS, *lines_of(canon))
    return msgs, turns


NAMES = ["Wing", "wing", " Wing ", "Bracket mesh", "Wärmetauscher ✓", "a/b\\c: d", "..", "Case 7", "x" * 120]


async def ready_version(db, sid, card):
    """A version card on the part of `ready_plan`, its proposal as `version_service.propose` writes it on the part's
    finished run (now and then another proposal, or a payload of another shape)."""
    from meshpipeline.application import build_ledger as LEDGER
    from meshpipeline.application import version_service as VS
    jid = VJOBS[OWN.index(sid)]
    pics = r.choice([[], [{"url": f"sessions/{sid}/pics/p1.png", "caption": ""}],
                     [{"url": f"sessions/{sid}/pics/p1.png", "caption": "a"}, {"url": f"sessions/{sid}/pics/p2.jpg", "caption": ""},
                      {"url": "https://example.com/p.png", "caption": ""}, {"url": f"sessions/{sid}/pics/noext", "caption": ""},
                      {"url": f"sessions/{sid}/pics/gone.webp", "caption": ""}, {"url": "/abs.png", "caption": ""}]])
    for p in pics:
        if p["url"].startswith("sessions/") and "gone" not in p["url"]:
            put(p["url"], os.urandom(r.randint(1, 3000)))
    facts = r.choice([{}, {"base_size_mm": 4, "growth": 1.2, "cells": 5000},
                      {"cells": 812000, "worst_shape": 0.23, "layers": 3, "first_layer_mm": 0.05, "volume_mesher": "hxt é"},
                      {"growth": 1.25e-05, "base_size_mm": 2.5, "cells_across_min": 1e16}])
    await db.execute("UPDATE part_builds SET facts = $2::jsonb, pictures = $3::jsonb WHERE job_id = $1", uuid.UUID(jid),
                     json.dumps(facts), json.dumps(pics))
    builds = await asyncio.to_thread(LEDGER.list_builds, sid)
    b = next((x for x in builds if x.job_id == jid), None)
    items = await VS.available_items(b) if b is not None else []
    refs = [i.ref for i in items]
    chosen = r.sample(refs, r.randint(1, len(refs))) if refs and r.random() < 0.9 else []
    if "twin" in chosen and "hints" in chosen and r.random() < 0.8:
        chosen.remove("twin")  # (two of one name: now and then)
    if "gone" in chosen and r.random() < 0.7:
        chosen.remove("gone")  # (a file no longer kept: now and then)
    if r.random() < 0.1:
        chosen.append("nothing-like-it")
    name = r.choice(NAMES)
    major, minor = r.choice([(1, 0), (1, 1), (2, 0), (1, 2), (3, 7), (r.randint(0, 9), r.randint(0, 9))])
    number = b.number if b is not None and r.random() < 0.9 else 99
    payload = {"name": name, "major": major, "minor": minor, "build": number, "build_id": b.id if b else None,
               "note": r.choice(["", "for the review", "  é  "]), "items": chosen,
               "labels": [i.label for i in items if i.ref in chosen], "key_numbers": r.choice([{}, {"cells": 5000}]),
               "follows": None}
    if r.random() < 0.04:
        payload = r.choice([{**payload, "major": "1"}, {**payload, "items": "mesh"}, {k: v for k, v in payload.items()
                            if k != "items"}, {**payload, "note": 5}, [1]])
    status, kind, owner, version_id = "proposed", "version", sid, None
    pick = r.random()
    if pick < 0.06:
        status, version_id = "made", r.choice(["v-wing-1-0", "v-gone"])
    elif pick < 0.09:
        status = r.choice(["started", "skipped", "done"])
    elif pick < 0.11:
        kind = "family"
    elif pick < 0.13:
        owner = r.choice([o for o in OWN if o != sid])
    pid = f"vp_{uuid.uuid4().hex}"
    await db.execute("INSERT INTO version_proposals (id, session_id, kind, status, study_id, build_number, payload, "
                     "version_id, created_at, updated_at) VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8, now(), now())",
                     pid, uuid.UUID(owner), kind, status, r.choice([None, None, "st-9"]), number, json.dumps(payload),
                     version_id)
    card = {**card, "kind": "version", "ref": pid if r.random() < 0.95 else r.choice(["vp_none", 5]),
            "title": f"Version {name}", "rows": [["Name", name]], "buttons": ["proceed"]}
    for gone in ("form", "part", "repair"):
        card.pop(gone, None)
    put(key(sid, "front_card.json"), card)
    return card, pid


VERSION_COLUMNS = ("SELECT id, session_id::text AS sid, name, major, minor, build_id, build_number, follows_id, note, "
                   "bundle_key, bundle::text AS bundle, key_numbers::text AS key_numbers, settings::text AS settings, "
                   "facts::text AS facts, family::text AS family, study_id, proposal_id, created_by, "
                   "deleted_at IS NULL AS live FROM mesh_versions")


def zip_seen(raw):
    """An archive as compared: Python's `zipfile` rebuilds it from its members to the same bytes (else it is shown
    as differing), each deflated member is zlib's own stream of its content, and its members are listed with their
    contents, the DOS times aside."""
    import zipfile, zlib
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
        infos = z.infolist()
    except Exception:  # noqa: BLE001 - not an archive: its bytes
        return ("not a zip", raw)
    again = io.BytesIO()
    with zipfile.ZipFile(again, "w", allowZip64=True) as w:
        for i in infos:
            zi = zipfile.ZipInfo(i.filename, date_time=i.date_time)
            zi.external_attr, zi.create_system, zi.compress_type = i.external_attr, i.create_system, i.compress_type
            w.writestr(zi, z.read(i.filename))
    members = []
    for i in infos:
        data = z.read(i.filename)
        start = i.header_offset + 30 + len(i.filename.encode()) + len(i.extra)
        stream = raw[start:start + i.compress_size]
        if i.compress_type == zipfile.ZIP_DEFLATED:
            c = zlib.compressobj(zlib.Z_DEFAULT_COMPRESSION, zlib.DEFLATED, -15)
            ok = stream == c.compress(data) + c.flush()
        else:
            ok = stream == data
        members.append((i.filename, i.compress_type, i.flag_bits, i.create_version, i.create_system, i.extract_version,
                        i.external_attr, i.internal_attr, i.extra, i.comment, data, ok))
    return ("zip", again.getvalue() == raw, members)


def versions_now(db_rows, prop, labels):
    """Every object under versions/ (content type, bytes or the archive as `zip_seen` reads it), with the rows."""
    objects = {}
    for o in store.list_objects(BUCKET, prefix="versions/", recursive=True):
        raw = get(o.object_name)
        ctype = store.stat_object(BUCKET, o.object_name).content_type
        objects[o.object_name] = (ctype, len(raw or b""), zip_seen(raw) if o.object_name.endswith(".zip") else raw)
    return db_rows, prop, labels, objects


async def version_rows(db, sid, pid, known_versions):
    made = [dict(x) for x in await db.fetch(VERSION_COLUMNS + " WHERE id <> ALL($1::text[]) ORDER BY name, id",
                                            list(known_versions))]
    prop = await db.fetchrow("SELECT status, version_id, updated_at FROM version_proposals WHERE id = $1", pid) \
        if pid else None
    labels = [tuple(x) for x in await db.fetch("SELECT number, version FROM part_builds WHERE session_id = $1 ORDER BY "
                                               "number", uuid.UUID(sid))]
    return await asyncio.to_thread(versions_now, made, dict(prop) if prop else None, labels)


def versions_seen(now, before_prop, known):
    """The version state as compared: ids made by the ask named alike, an archive's size as its own object's."""
    if now is None:
        return None
    made, prop, labels, objects = now
    out = []
    for m in made:
        m = dict(m)
        try:
            bundle = json.loads(m["bundle"])
            got = objects.get(m["bundle_key"] or "")
            if isinstance(bundle, dict) and got is not None and bundle.get("bytes") == got[1]:
                bundle["bytes"] = "its archive's size"
            m["bundle"] = json.dumps(bundle)
        except (TypeError, ValueError):
            pass
        out.append(plain(json.dumps(m, sort_keys=True, default=str).encode(), known))
    if prop is not None and before_prop is not None:
        prop = (prop["status"], plain(prop["version_id"].encode(), known) if prop["version_id"] else None,
                prop["updated_at"] != before_prop["updated_at"])
    seen_objects = sorted((plain(k.encode(), known), v[0], plain(repr(v[2]).encode(), known))
                          for k, v in objects.items())
    return out, prop, labels, seen_objects


async def versions_back(db, sid, pid, known_versions, before):
    """The versions, the proposal, the labels and the store's versions/ as they were before the ask."""
    _, before_prop, before_labels, before_objects = before
    await db.execute("DELETE FROM mesh_versions WHERE id <> ALL($1::text[])", list(known_versions))
    if pid and before_prop is not None:
        await db.execute("UPDATE version_proposals SET status = $2, version_id = $3, updated_at = $4 WHERE id = $1", pid,
                         before_prop["status"], before_prop["version_id"], before_prop["updated_at"])
    for number, label in before_labels:
        await db.execute("UPDATE part_builds SET version = $3 WHERE session_id = $1 AND number = $2", uuid.UUID(sid),
                         number, label)
    for o in await asyncio.to_thread(lambda: list(store.list_objects(BUCKET, prefix="versions/", recursive=True))):
        if o.object_name not in before_objects:
            drop(o.object_name)


# ------------------------------------------------------------------------------------------------------- studies
STUDY_WORKERS = f"{PREFIX}study_workers"
STUDY_CMDS = [{"op": "engine", "engine": "gmsh"}, {"op": "engine", "engine": "netgen"}, {"op": "count_target", "elements": 500000},
              {"op": "count_target", "elements": 50000000}, {"op": "count_target", "elements": 2.5e7}, {"op": "size", "base_size_mm": 2.5},
              {"op": "layers", "n": 3}, {"op": "growth", "ratio": 1.2}]


def points():
    """A first round's points as the lead writes them (study_lead.brief reads them)."""
    out = []
    for _ in range(r.choice([1, 1, 2, 3, 4])):
        p = {"commands": r.sample(STUDY_CMDS, r.randint(1, 4))}
        if r.random() < 0.3:
            p["mode"] = r.choice(["fix", "free"])
        if r.random() < 0.4:
            p["parent"] = r.choice([1, 2, 99, "#1"])
        if r.random() < 0.4:
            p["note"] = r.choice(["base size 2 mm", "the fine end", "Wärme ✓"])
        if r.random() < 0.3:
            p["report"] = ["cells", "worst_shape"]
        out.append(p)
    if r.random() < 0.08:  # (a level's band, or what round_worker cannot read: the round fails after its reservations)
        out[0] = {**out[0], **r.choice([{"family_cells": 812000, "family_band": 0.0577}, {"family_cells": "812000"},
                                        {"family_cells": "x"}, {"report": 5}, {"family_cells": 3, "family_band": "x"}])}
    return out


async def pool_seed(db, sid, now):
    """Studies of the other parts building now: workers out (the pool's places they hold) and workers waiting for a
    place, which a press's pump may start."""
    for other in r.sample([o for o in OWN if o != sid], r.choice([0, 1, 1, 2])):
        stid = f"st_pool{uuid.uuid4().hex[:12]}"
        out = r.choice([0, 2, 8, 15, 16, 17])
        workers = [{"build": 10 + i, "state": r.choice(["working", "waiting"]), "doing": "Building", "step": None,
                    "of": None, "status": None, "numbers": {}, "since": "2026-12-23T08:00:00Z", "dispatched": True,
                    "dispatched_at": "2026-12-23T08:00:00Z", **({"attempt": 2} if r.random() < 0.2 else {})}
                   for i in range(out)]
        workers += [{"build": 40 + i, "state": "waiting", "doing": "Waiting for a place", "step": None, "of": None,
                     "status": None, "numbers": {}, "since": "2026-12-23T08:00:00Z", "dispatched": False,
                     "brief": {"commands": [], "mode": "fix"}, **({"attempt": 2, "lost": 1,
                     "doing": "The machine running this build was taken back; restarting it."} if r.random() < 0.2 else {})}
                    for i in range(r.choice([0, 1, 3]))]
        await db.execute("INSERT INTO studies (id, session_id, owner_id, organization_id, kind, name, status, aim, limits, vary, "
                         "worker_mode, plan, budget_builds, used_builds, estimate, card_numbers, best, user_cells, ended_hook, "
                         "started_at, ended_at, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, 'study', 'Other sweep', "
                         "$4, 'null', '[]', '[]', 'fix', '', 40, $5, 'null', '[]', 'null', NULL, false, $6, NULL, $6, now())",
                         stid, uuid.UUID(other), uuid.UUID(ORG), r.choice(["running", "running", "stopped"]), len(workers),
                         datetime.datetime.fromtimestamp(now - r.choice([60, 3600, 7200]), datetime.UTC))
        await db.execute("INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) VALUES "
                         "($1, $2, 1, '', $3::jsonb, false, now(), now())", uuid.uuid4(), stid, json.dumps(workers))


SWARM_REGIONS = [
    [{"name": "the fillet", "where": {"faces": ["F7"]}, "note": "slivers along its edge", "tool": "improve_quality"},
     {"name": "the large hole", "where": {"point": [40, 12, 5], "radius_mm": 4}, "tool": "remesh_size",
      "args": {"size_mm": 0.6}}],
    [{"name": "Wärme ✓", "where": {"box_mm": [0, 0, 0, 10, 10, 2.5]}}],
    [{"name": "a", "where": {"faces": ["F1", "F2"]}, "tool": "smooth", "note": "  two  spaces  "}] * 3,
    [], [{"where": {"faces": ["F3"]}}], ["x"]]


async def ready_study(db, sid, card):
    """A study card on the part of `ready_plan`, put up as the lead puts it (study_lead.propose: the study row, the lead's
    state with its first round, the card), and now and then a study no longer waiting, one of another part, a lead state
    of another shape, a budget used, a round already run, a worker working, a card naming no study."""
    from meshpipeline.application import study_lead as LEAD
    from meshpipeline.contracts import object_storage
    from meshpipeline.adapters.object_storage.factory import build_object_store
    object_storage.set_object_store(build_object_store())
    now = time.time()
    await pool_seed(db, sid, now)
    pts = points()
    kind = r.choice(["study"] * 8 + ["region_swarm"] * 3 + ["family"])
    try:
        got = await asyncio.to_thread(lambda: LEAD.propose(
            sid, name=r.choice(["Base size sweep", "Wärmetauscher ✓", "x" * 90, ""]) or "Sweep",
            aim=r.choice([None, {"field": "cells", "better": "low"}]), limits=[],
            vary=r.choice([[], [{"field": "base_size_mm", "from": 2, "to": 6}]]), worker_mode=r.choice(["fix", "free", ""]),
            plan=r.choice(["Three sizes first", ""]), budget=max(len(pts), r.choice([1, 2, 4, 12])),
            card_numbers=r.choice([[], ["cells"]]), kind=kind, user_cells=r.choice([None, None, 600000]), points=pts))
    except Exception as e:  # noqa: BLE001 - not put up: the card of ready_plan stays
        print("study not proposed:", type(e).__name__, str(e)[:120])
        return card, None
    stid = got["study"]
    lead = f"studies/{stid}/lead.json"
    if kind == "region_swarm" and r.random() < 0.85:
        # (the swarm as plan_region_swarm keeps it: its base build and regions; now and then its trials started already,
        # or regions its trials cannot be made from)
        meta = json.loads(get(lead) or b"{}")
        meta.update({"base": r.choice([1, 2, 2, "3", 99, "#2"]), "regions": r.choice(SWARM_REGIONS)})
        if r.random() < 0.1:
            meta["trials_started"] = True
        put(lead, meta)
    pick = r.random()
    if pick < 0.06:
        await db.execute("UPDATE studies SET status = $2 WHERE id = $1", stid, r.choice(["ended", "stopped"]))
    elif pick < 0.1:
        await db.execute("UPDATE studies SET status = 'running', started_at = now() WHERE id = $1", stid)
    elif pick < 0.16:
        meta = json.loads(get(lead) or b"{}")
        meta = r.choice([None, {**meta, "session_id": r.choice([o for o in OWN if o != sid])},
                         {k: v for k, v in meta.items() if k != "session_id"}, {**meta, "first_round": []},
                         {**meta, "first_round": r.choice(["x", [5], {"a": 1}])}, {**meta, "rounds": r.choice(["x", [1]])},
                         {**meta, "first_round": [{"commands": [{"op": "engine", "engine": "gmsh"}], "parent": "x"}]}])
        keep(lead, meta)
    elif pick < 0.22:
        await db.execute("UPDATE studies SET used_builds = budget_builds - $2 WHERE id = $1", stid, r.choice([0, 1]))
    elif pick < 0.26:
        await db.execute("UPDATE studies SET session_id = $2 WHERE id = $1", stid,
                         uuid.UUID(r.choice([o for o in OWN if o != sid])))
        if r.random() < 0.5:
            meta = json.loads(get(lead) or b"{}")
            keep(lead, {k: v for k, v in meta.items() if k != "session_id"})
    elif pick < 0.32:
        state = r.choice(["done", "failed", "working"])
        await db.execute("INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) VALUES "
                         "($1, $2, 1, 'First', $3::jsonb, $4, now(), now())", uuid.uuid4(), stid,
                         json.dumps([{"build": 7, "state": state, "doing": "", "since": "2026-12-23T08:00:00Z",
                                      "dispatched": True}]), state != "working")
    if r.random() < 0.15:
        await db.execute("UPDATE studies SET created_at = created_at + interval '0.25 seconds', "
                         "started_at = CASE WHEN started_at IS NULL THEN NULL ELSE started_at + interval '0.5 seconds' END "
                         "WHERE id = $1", stid)
    keep(key(sid, "extras/loose.json"), r.choice([[{"card": {"kind": "plot", "title": "A plot", "ref": None, "rows": [],
                                                              "more": 0, "buttons": []}, "anchor": {"key": "k1", "running": False},
                                                     "at": now - 50}], [], "x"]) if r.random() < 0.5 else None)
    keep(key(sid, "owed.json"), {"key": "k2", "since": now - 30, "asked": ["k2"]} if r.random() < 0.6 else None)
    keep(key(sid, "reply/k2.json"), {"key": "k2", "status": r.choice(["queued", "thinking", "done"]), "at": now - 20}
         if r.random() < 0.6 else None)
    row = json.loads(get(key(sid, "front_card.json")) or b"{}")
    if r.random() < 0.05:
        row = {**row, "ref": r.choice(["st_none", "st x'y", 5])}
        put(key(sid, "front_card.json"), row)
    return row, stid


# ------------------------------------------------------------------------------------------------------- families
FAMILY_CMDS = [[{"op": "size", "where": ["all"], "size_mm": 4.0}, {"op": "layers", "count": 8, "first_mm": 0.012}],
               [{"op": "size", "where": ["all"], "size_mm": 2.5}],
               [{"op": "size", "where": ["all"], "size_mm": 3.0}, {"op": "engine", "engine": "netgen"}],
               [{"op": "graded_size", "near_mm": 0.8, "far_mm": 6.0, "where": ["F3"]}, {"op": "growth", "ratio": 1.2}],
               [{"op": "count_target", "elements": 2000000}, {"op": "size", "where": ["all"], "size_mm": 4.0}]]
FAMILY_FIX = [[], [], [{"op": "size", "where": ["F12"], "size_mm": 1.5}],
              [{"op": "mesh_faces_as_one", "faces": ["F9", "F10"]}, {"op": "optimise", "method": "netgen"}]]
LAST_FAMILY = {"kind": ""}  # what the newest ready_family put up: fresh, around a base build, or adding
FAMILY_ADDS = [[{"size_mm": 1.8}], [{"scale": 0.5, "role": "finer"}], [{"scale": 2.0}],
               [{"scale": 0.85}, {"size_mm": 2.0, "role": "Extra Fine"}], [{"scale": 0.6, "role": "Wärme ✓"}]]


async def ready_family(db, sid, card):
    """A family card on the part of `ready_plan`, put up as the lead's propose_family tool puts it (version_service.
    propose_family: the study, the proposal; study_lead.adopt; the card), and now and then a family started whose adding
    card is in front (propose_extension), or the states that stop a press."""
    from meshpipeline.application import build_ledger as LEDGER
    from meshpipeline.application import study_lead as LEAD
    from meshpipeline.application import version_service as VS
    from meshpipeline.adapters.object_storage.factory import build_object_store
    from meshpipeline.contracts import object_storage
    object_storage.set_object_store(build_object_store())
    now = time.time()
    await pool_seed(db, sid, now)
    base = None
    if r.random() < 0.35:  # around the part's delivered run: two members built, the base build named
        jid = VJOBS[OWN.index(sid)]
        await db.execute("UPDATE part_builds SET facts = $2::jsonb WHERE job_id = $1", uuid.UUID(jid),
                         json.dumps({"cells": r.choice([812000, 1_000_000, 64000]), "base_size_mm": 4.0, "layers": 3}))
        b = next((x for x in await asyncio.to_thread(LEDGER.list_builds, sid) if x.job_id == jid), None)
        base = b.number if b is not None else None
    try:
        got = await VS.propose_family(sid, base_build=base, ratio=r.choice([1.3, 1.3, 1.5, 2.0, 1.25, 1.125]),
                                      commands=r.choice(FAMILY_CMDS), keep=r.choice([[], [], ["layers"]]),
                                      base_as=r.choice(["medium"] * 4 + ["coarse", "fine"]),
                                      name=r.choice([None, "Bracket", "Wärmetauscher ✓", "x" * 60]),
                                      cells=r.choice([1_000_000, 812000, 50_000, 3.4e6]), mode=r.choice(["fix", "fix", "as_set"]))
    except Exception as e:  # noqa: BLE001 - not put up: the card of ready_plan stays
        print("family not proposed:", type(e).__name__, str(e)[:160])
        return card, None
    stid = got["study"]
    LAST_FAMILY["kind"] = "around a build" if base else "fresh"
    LEAD.adopt(sid, stid, "family")
    shown = got["card"]
    prop = await db.fetchrow("SELECT id, payload::text AS payload FROM version_proposals WHERE study_id = $1", stid)
    pay = json.loads(prop["payload"])
    if r.random() < 0.3:
        pay["shared_fix"] = r.choice(FAMILY_FIX)
    pick = r.random()
    if pick < 0.3:
        # started (its members built), then the adding card: propose_extension writes what it adds
        for k, m in enumerate(pay["plan"]):
            m.setdefault("build", 60 + k)
        await db.execute("UPDATE version_proposals SET status = $2, payload = $3::jsonb WHERE id = $1", prop["id"],
                         r.choice(["started", "started", "done"]), json.dumps(pay))
        status = r.choice(["ended", "ended", "stopped", "running", "running"])
        await db.execute("UPDATE studies SET status = $2, started_at = now(), ended_at = CASE WHEN $4 THEN NULL "
                         "ELSE now() END, ended_hook = NOT $4, used_builds = budget_builds - $3 WHERE id = $1",
                         stid, status, r.choice([0, 0, 1, 2]), status == "running")
        try:
            got = await VS.propose_extension(sid, stid, members=r.choice(FAMILY_ADDS))
            shown = got["card"]
        except Exception as e:  # noqa: BLE001 - the family card stays as it was
            print("family not extended:", type(e).__name__, str(e)[:160])
        pay = json.loads(await db.fetchval("SELECT payload::text FROM version_proposals WHERE id = $1", prop["id"]))
        LAST_FAMILY["kind"] = "adding"
        sub = r.random()
        if sub < 0.08:
            await db.execute("UPDATE studies SET status = 'waiting_proceed' WHERE id = $1", stid)
        # (no room after the reopen cannot be seeded: ck_studies_budget holds used_builds <= budget_builds, and the
        # reopen raises the budget by the meshes it adds)
        elif sub < 0.13:
            pay["plan"][0]["role"] = r.choice([["coarse"], {"a": 1}])
        elif sub < 0.15:
            pay["extend"] = {"$x": 1}
        elif sub < 0.14 and pay.get("extend"):
            pay["extend"]["members"][0]["role"] = r.choice([5, "ǆungla", "", None])
        elif sub < 0.2 and pay.get("extend"):
            pay["extend"]["members"][0]["cells"] = r.choice(["3000000", 2.5e6, "x"])
        elif sub < 0.26:
            meta = json.loads(get(f"studies/{stid}/lead.json") or b"{}")
            keep(f"studies/{stid}/lead.json", r.choice([None, {**meta, "closed": True, "stopped_by_user": True},
                                                       {**meta, "session_id": r.choice(OWN)}]))
        elif sub < 0.34:
            chat = json.loads(get(key(sid, "study_lead.json")) or b"{}")
            keep(key(sid, "study_lead.json"), r.choice([None, {"studies": [f"st_{i}" for i in range(55)] + [stid]},
                                                        {**chat, "studies": "abc"}, {"pending": [1]}]))
        elif sub < 0.38:
            pay["extend"] = r.choice([{"members": []}, None, [1]])
    elif pick < 0.34:
        await db.execute("UPDATE version_proposals SET status = 'started' WHERE id = $1", prop["id"])
    elif pick < 0.38:
        await db.execute("UPDATE studies SET status = $2 WHERE id = $1", stid, r.choice(["ended", "stopped", "running"]))
    elif pick < 0.44:
        await db.execute("UPDATE studies SET used_builds = budget_builds - $2 WHERE id = $1", stid, r.choice([0, 1, 2, 3]))
    elif pick < 0.47:
        await db.execute("UPDATE studies SET session_id = $2 WHERE id = $1", stid,
                         uuid.UUID(r.choice([o for o in OWN if o != sid])))
    elif pick < 0.5:
        await db.execute("UPDATE version_proposals SET session_id = $2 WHERE id = $1", prop["id"],
                         uuid.UUID(r.choice([o for o in OWN if o != sid])))
    elif pick < 0.52:
        await db.execute("DELETE FROM version_proposals WHERE id = $1", prop["id"])
    elif pick < 0.62:
        k = r.randrange(9)
        if k == 7:  # (roles the answer Python builds after every write cannot take as keys)
            kept = [m for m in pay["plan"] if m.get("kept")]
            if kept:
                kept[0].pop("role")
            else:
                pay["plan"][0]["role"] = ["coarse"]
        elif k == 8:
            pay["plan"][1]["role"] = {"r": 1}
        elif k == 0:
            pay["ratio"] = "1.3"
        elif k == 1:
            pay["plan"][0]["scale"] = r.choice(["x", None])
        elif k == 2:
            pay["plan"] = [dict(m, kept=True) for m in pay["plan"]]
        elif k == 3:
            pay["plan"].append({"role": "finer", "scale": 0.5, "cells": 9_000_000})
        elif k == 4:
            pay["keep_words"] = [5]
        elif k == 5:
            pay["plan"][2]["role"] = r.choice([5, "ǆemo"])
        else:
            pay["commands"] = r.choice([None, [{"op": "size", "size_mm": 4.0}, "x"]])
    if pick >= 0.52 or (pick < 0.3 and r.random() < 0.5):
        await db.execute("UPDATE version_proposals SET payload = $2::jsonb WHERE id = $1", prop["id"], json.dumps(pay))
    card = {**card, "kind": "family", "ref": stid if r.random() < 0.96 else r.choice(["st_none", 5]),
            "title": shown["title"], "rows": shown["rows"], "buttons": ["proceed"]}
    for gone in ("form", "part", "repair"):
        card.pop(gone, None)
    if got.get("form") and r.random() < 0.5:
        card["form"] = got["form"]
    put(key(sid, "front_card.json"), card)
    return card, stid


# ------------------------------------------------------------------------------------------------- the credit gate
#: an organisation of no running job (its own made-up name), and the ledger rows that set each tenant's balance here
ORG_C = "0cd00000-0000-4000-8000-000000000001"
ADJUST = {ORG: "0cd1f000-0000-4000-8000-000000000001", ORG_C: "0cd1f000-0000-4000-8000-000000000002"}
CREDITS = float(os.environ.get("CREDITS", "0.6"))
LAST_CREDITS = {"kind": ""}


async def credit_rows(db):
    await db.execute("INSERT INTO organizations (id, name, slug, created_at, plan, subscription_status) VALUES "
                     "($1, 'Quiet Castings', 'quiet-castings', '2026-01-10 09:00:00+00', '', '')", uuid.UUID(ORG_C))


async def credits_back(db):
    """Every tenant's balance as seeded (the plan presses meet it so)."""
    await db.execute("DELETE FROM credit_ledger WHERE id = ANY($1::uuid[])", [uuid.UUID(x) for x in ADJUST.values()])


async def balance_to(db, org, k):
    """The tenant's balance set so that what its running jobs do not hold back is `k` credits (one ledger row of
    this check's, none when the seeded balance is that already: ck_credit_ledger_amount_nonzero)."""
    per_job = int(os.environ.get("JOB_BASE_CREDITS", "10") or 10)
    await db.execute("DELETE FROM credit_ledger WHERE id = $1", uuid.UUID(ADJUST[org]))
    running = await db.fetchval("SELECT count(*) FROM simulation_jobs WHERE organization_id = $1 AND "
                                "status IN ('pending', 'queued', 'running')", uuid.UUID(org))
    rest = await db.fetchval("SELECT coalesce(sum(amount), 0) FROM credit_ledger WHERE organization_id = $1",
                             uuid.UUID(org))
    amount = int(running) * per_job + k - int(rest)
    if amount:
        await db.execute("INSERT INTO credit_ledger (id, organization_id, entry_type, amount, reason, created_at) VALUES "
                         "($1, $2, $3, $4, 'check credit gate', '2026-01-10 09:00:00+00')", uuid.UUID(ADJUST[org]),
                         uuid.UUID(org), "grant" if amount > 0 else "debit", amount)


async def credit_tenant(db, stid):
    """The tenant the study's rounds are charged to (`study_service._admit` reads the study row), drawn."""
    per_job = int(os.environ.get("JOB_BASE_CREDITS", "10") or 10)
    # (an organisation id with no row cannot be seeded: studies_organization_id_fkey)
    kind = r.choice(["part org", "part org", "part org", "quiet org", "quiet org", "quiet org", "no org, account",
                     "no org, no account"])
    plan = r.choice([("", ""), ("", ""), ("", ""), ("team", "active"), ("starter", ""), ("team", "canceled")])
    builds = r.choice([0, 1, 2, 3, 4, 5])
    k = builds * per_job + r.choice([0, 0, -1, 5])
    if kind in ("part org", "quiet org"):
        org = ORG if kind == "part org" else ORG_C
        await db.execute("UPDATE organizations SET plan = $2, subscription_status = $3 WHERE id = $1", uuid.UUID(org), *plan)
        await balance_to(db, org, k)
        await db.execute("UPDATE studies SET organization_id = $2 WHERE id = $1", stid, uuid.UUID(org))
        paying = plan[0] and plan[1] in ("active", "")
        LAST_CREDITS["kind"] = f"{kind}, " + (f"paying {plan[0]}" if paying else f"credits for {k / per_job:g} builds")
    else:
        await db.execute("UPDATE studies SET organization_id = NULL, owner_id = $2 WHERE id = $1", stid,
                         "recorder-user" if kind == "no org, account" else "ghost@example.com")
        LAST_CREDITS["kind"] = kind


def credit_outcome(answer):
    text = answer.decode(errors="replace") if isinstance(answer, bytes) else str(answer)
    for words, said in (("out of credits", "refused: out of credits"), ("held by the run already", "refused: held"),
                        ("Verify your email", "refused: verify")):
        if words in text:
            return said
    return "not refused for credits"


SNAP = ("studies", "study_rounds", "part_builds", "version_proposals")


async def hold(db):
    """The three tables kept aside as they are (a JSON null stays one), for `unsnap`."""
    for t in SNAP:
        await db.execute(f"DROP TABLE IF EXISTS held_{t}")
        await db.execute(f"CREATE TEMP TABLE held_{t} AS SELECT * FROM {t}")


async def snap(db):
    return {t: await db.fetchval(f"SELECT coalesce(jsonb_agg(to_jsonb(x)), '[]'::jsonb)::text FROM {t} x") for t in SNAP}


async def unsnap(db, held):
    await db.execute("DELETE FROM study_rounds")
    await db.execute("DELETE FROM studies")
    await db.execute("DELETE FROM part_builds")
    await db.execute("DELETE FROM version_proposals")
    for t in SNAP:
        await db.execute(f"INSERT INTO {t} SELECT * FROM held_{t}")


def study_objects():
    """The lead's state of every study and the loose cards of every part, as stored now."""
    names = [o.object_name for o in store.list_objects(BUCKET, prefix="studies/", recursive=True)]
    names += [key(o, "extras/loose.json") for o in OWN] + [key(o, "study_lead.json") for o in OWN]
    return {k: get(k) for k in names}


async def study_seen(db, held, known):
    """The studies, their rounds and the ledger after an ask, against `held` (before it): every column (times as kept
    when unchanged, else whether they moved), the new build rows, the lead's states, the loose cards and the study queue's
    messages (taken off)."""
    before = {t: {json.dumps(x.get("id") or [x.get("study_id"), x.get("n")]): x for x in json.loads(held[t])} for t in SNAP}
    now = (await snap(db))
    out = []
    for t in SNAP:
        for x in json.loads(now[t]):
            ident = json.dumps(x.get("id") or [x.get("study_id"), x.get("n")])
            was = before[t].get(ident)
            if t == "part_builds" and was == x:
                continue
            x = dict(x)
            if t == "study_rounds":
                x["id"] = "kept" if was else "new"
            if t == "part_builds" and was is None:
                x["id"] = "new"
            for k in ("updated_at", "created_at", "started_at", "ended_at"):
                if k in x and (was is None or was.get(k) != x[k]):
                    x[k] = ("set" if x[k] else None) if (k != "created_at" or t != "studies" or was is None) else x[k]
            out.append(plain(STAMP_RE.sub(b'"STAMP"', json.dumps([t, x], sort_keys=True).encode()), known))
    # (a JSON null and a NULL read alike above)
    out += [repr(tuple(x)).encode() for x in await db.fetch(
        "SELECT id, aim IS NULL, estimate IS NULL, best IS NULL, limits IS NULL FROM studies ORDER BY id")]
    objects = await asyncio.to_thread(study_objects)
    msgs, n = [], PUSH.llen(STUDY_WORKERS)
    if n > 0:
        msgs = PUSH.lrange(STUDY_WORKERS, 0, n - 1)[::-1]
        PUSH.delete(STUDY_WORKERS)
    return (sorted(out), sorted((k, plain(STAMP_RE.sub(b'"STAMP"', v), known) if v else v) for k, v in objects.items()),
            [message_seen(m, known) for m in msgs])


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


async def warm_hooks(db):
    """The workspace's hooks loaded in each Python process (`ws_registry.load_all`, as the first job end, cancel or study
    settle a process handles loads them): a stopped study whose worker went silent is read through each server, so its
    round settles and runs its hook. Without them Python keeps no round card loose (`card_emitted`); Rust always does."""
    await db.execute("DELETE FROM study_rounds")  # (the seed's studies: the warm-up's pump reads only its own)
    await db.execute("DELETE FROM studies")
    for port in (18100, 18200):
        stid = f"st_warm{uuid.uuid4().hex[:12]}"
        await db.execute("INSERT INTO studies (id, session_id, owner_id, organization_id, kind, name, status, aim, limits, vary, "
                         "worker_mode, plan, budget_builds, used_builds, estimate, card_numbers, best, user_cells, ended_hook, "
                         "started_at, ended_at, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, 'study', 'Warm', "
                         "'stopped', 'null', '[]', '[]', 'fix', '', 2, 1, 'null', '[]', 'null', NULL, true, now(), now(), now(), now())",
                         stid, uuid.UUID(OWN[3]), uuid.UUID(ORG))
        await db.execute("INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) VALUES "
                         "($1, $2, 1, '', $3::jsonb, false, now(), now())", uuid.uuid4(), stid,
                         # (a build kept as text: Rust hands the read to the Python behind it, which settles it - a
                         # read Rust makes itself would leave that process's hooks unloaded)
                         json.dumps([{"build": "999", "state": "working", "since": "2020-01-01T00:00:00Z", "dispatched": True}]))
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/parts/{OWN[3]}/studies/{stid}",
                                     headers={"X-User-Id": "recorder-user"})
        try:
            res = urllib.request.urlopen(req, timeout=120)
            print("hooks warmed through", port, res.status)
        except urllib.error.HTTPError as e:
            print("hooks warm-up through", port, "answered", e.code, e.read()[:200])
        await db.execute("DELETE FROM study_rounds WHERE study_id = $1", stid)
        await db.execute("DELETE FROM studies WHERE id = $1", stid)
    for name in ("owed.json", "wake.json"):
        drop(key(OWN[3], name))


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    await seed_rows(db)
    await credit_rows(db)
    finals = {str(rw["id"]): rw["fr"] for rw in await db.fetch("SELECT id, final_result::text AS fr FROM simulation_jobs")}
    bad, tally, seen, timed, started, versions, rounds_made, families = 0, {}, {}, 0, {}, {}, {}, {}
    marked_started, marked_plan = {}, False
    tally_credits = {}
    asked_opus = {}
    await warm_hooks(db)
    fb = os.environ["FALLBACKS"]
    lines = lambda: len(open(fb).read().splitlines()) if os.path.exists(fb) else 0
    for rnd in range(int(os.environ.get("ROUNDS", "80"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 8 == 0 else [])
        for sid in sids:
            for what in os.environ.get("WHAT", "approve,change").split(","):
                if sid in OWN:
                    await credits_back(db)
                    for jid, fr in finals.items():
                        await db.execute("UPDATE simulation_jobs SET final_result = $2::jsonb WHERE id = $1",
                                         uuid.UUID(jid), fr)
                    await seed(db, sid)
                    await wholes_back(db)
                    ready = await ready_plan(db, sid, time.time()) \
                        if what == "approve" and r.random() < float(os.environ.get("READY", "0.5")) else None
                    marked_plan = ready is not None and PLAN_MARKED[0]
                pid = None
                stid = None
                fid = None
                cid = None
                if sid in OWN:
                    await db.execute("DELETE FROM study_rounds")
                    await db.execute("DELETE FROM studies")
                    await db.execute("DELETE FROM part_builds WHERE study_id IS NOT NULL")
                    await db.execute("DELETE FROM version_proposals WHERE kind = 'family'")
                    PUSH.delete(STUDY_WORKERS)
                    for o in await asyncio.to_thread(lambda: list(store.list_objects(BUCKET, prefix="studies/", recursive=True))):
                        drop(o.object_name)
                pick = r.random()
                if sid in OWN and ready is not None and pick < VERSION:
                    ready, pid = await ready_version(db, sid, ready)
                elif sid in OWN and ready is not None and pick < VERSION + STUDY:
                    ready, stid = await ready_study(db, sid, ready)
                elif sid in OWN and ready is not None and pick < VERSION + STUDY + FAMILY:
                    ready, fid = await ready_family(db, sid, ready)
                elif sid in OWN and ready is not None and pick < VERSION + STUDY + FAMILY + CHANGE:
                    ready = await ready_change(db, sid, ready)
                    cid = ready["id"]
                LAST_CREDITS["kind"] = ""
                if (stid or fid) is not None and r.random() < CREDITS:
                    await credit_tenant(db, stid or fid)
                held = await snap(db)
                await hold(db)
                sobjects = await asyncio.to_thread(study_objects)
                try:
                    canon = str(uuid.UUID(sid))
                except ValueError:
                    canon = sid
                eng0 = await asyncio.to_thread(eng_objects, canon)
                chats0 = await chats_of(db)
                PUSH.delete(TALKS, *lines_of(canon))
                kept = [key(canon, "front_card.json"), f"sessions/{canon}/geometry_check/opus_stage.json",
                        f"sessions/{canon}/geometry_check/scout.json", f"sessions/{canon}/geometry_check/confirmed.json"]
                before = [get(k) for k in kept]
                srow = await row_of(db, canon) if sid in OWN else None
                known = set(UUID_RE.findall(json.dumps([OWN, JOBS, SOURCES, UNITS, ORG]).encode()))
                known |= set(UUID_RE.findall(before[0] or b"")) | set(CARD_ID_RE.findall(before[0] or b""))
                known |= set(HEX32_RE.findall(before[0] or b""))
                known_versions = {x["id"] for x in await db.fetch("SELECT id FROM mesh_versions")}
                known |= {x["id"].encode() for x in await db.fetch("SELECT id::text AS id FROM part_builds")}
                vbefore = await version_rows(db, canon, pid, known_versions) if sid in OWN else None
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
                pyeng = await asyncio.to_thread(eng_seen, canon, eng0, known)
                pytalk = talks_taken(canon, known)
                pychats = {k: plain(v.encode(), known) for k, v in (await chats_of(db)).items() if k != canon}
                pystudy = await study_seen(db, held, known)
                pyvers = versions_seen(await version_rows(db, canon, pid, known_versions), vbefore[1], known) \
                    if vbefore is not None else None
                if vbefore is not None:
                    await versions_back(db, canon, pid, known_versions, vbefore)
                # (put back after every read of what Python left: the study reads its loose cards from the same folder)
                await asyncio.to_thread(eng_back, canon, eng0)
                await chats_back(db, chats0)
                await unsnap(db, held)
                for k in set(await asyncio.to_thread(study_objects)) | set(sobjects):
                    restore(k, sobjects.get(k))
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
                by = "Rust" if lines() == had else "Python"
                if rsraw:
                    started[by] = started.get(by, 0) + 1
                    if marked_plan:
                        marked_started[by] = marked_started.get(by, 0) + 1
                rsfiles = [plain(get(k), known) for k in kept[3:]]
                rseng = await asyncio.to_thread(eng_seen, canon, eng0, known)
                rstalk = talks_taken(canon, known)
                rschats = {k: plain(v.encode(), known) for k, v in (await chats_of(db)).items() if k != canon}
                if rstalk[0]:
                    asked_opus[by] = asked_opus.get(by, 0) + 1
                if cid is not None:
                    k = f"  change press ({LAST_CHANGE['kind']}) {by} {rs[0][0]}" + (" asked Opus" if rstalk[0] else "") \
                        + (f" with marks ({LAST_CHANGE['marks']})" if LAST_CHANGE["marks"] else "")
                    seen[k] = seen.get(k, 0) + 1
                rsstudy = await study_seen(db, held, known)
                if stid is not None:
                    k = f"  study press {by} {rs[0][0]}" + (" round" if any('"new"' in x.decode() and b"study_rounds" in x
                                                                         for x in rsstudy[0]) else "") \
                        + (" (swarm trials)" if any(b"Region \\u201c" in x and b'"new"' in x for x in rsstudy[0]) else "")
                    seen[k] = seen.get(k, 0) + 1
                    if any(b"study_rounds" in x and b'"new"' in x for x in rsstudy[0]):
                        rounds_made[by] = rounds_made.get(by, 0) + 1
                if ready is not None and LAST_GROUND["kind"] and stid is None and fid is None and pid is None and cid is None:
                    said = "ground held" if b"cannot stand the part on a ground" in rs[0][2] else "not held"
                    k = f"  grounded plan ({LAST_GROUND['kind']}) {by} {rs[0][0]} {said}"
                    seen[k] = seen.get(k, 0) + 1
                    k = f"grounded plan {by}: {said}"
                    tally_credits[k] = tally_credits.get(k, 0) + 1
                if LAST_CREDITS["kind"]:
                    k = f"  credit gate ({LAST_CREDITS['kind']}) {by} {credit_outcome(rs[0][2])}" + (
                        " round" if any(b"study_rounds" in x and b'"new"' in x for x in rsstudy[0]) else "")
                    seen[k] = seen.get(k, 0) + 1
                    k = f"credit gate {by}: {credit_outcome(rs[0][2])}"
                    tally_credits[k] = tally_credits.get(k, 0) + 1
                if fid is not None:
                    made = any(b"study_rounds" in x and b'"new"' in x for x in rsstudy[0])
                    k = f"  family press ({LAST_FAMILY['kind']}) {by} {rs[0][0]}" + (" round" if made else "")
                    seen[k] = seen.get(k, 0) + 1
                    if made:
                        rounds_made[by] = rounds_made.get(by, 0) + 1
                        families[by] = families.get(by, 0) + 1
                rsvers = versions_seen(await version_rows(db, canon, pid, known_versions), vbefore[1], known) \
                    if vbefore is not None else None
                if rsvers is not None and rsvers[0]:
                    versions[by] = versions.get(by, 0) + 1
                if pid is not None:
                    k = f"  version press {by} {rs[0][0]}"
                    seen[k] = seen.get(k, 0) + 1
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
                     py[3], pyrow, pyjobs, pymsgs, pyfiles, pyheld, pyvers, pystudy, pyeng, pytalk, pychats)
                b = (rs[0][0], rs[0][1], plain(rs[0][2], known), plain(rs[1], known), [plain(p, known) for p in rs[2]],
                     rs[3], rsrow, rsjobs, rsmsgs, rsfiles, rsheld, rsvers, rsstudy, rseng, rstalk, rschats)
                if a != b and a[:2] == b[:2] and a[3:] == b[3:] and near(a[2], b[2]):
                    timed += 1
                elif a != b or not rsheld:
                    bad += 1
                    if bad < 12:
                        names = ["status", "type", "body", "kept card", "pushes", "queues", "session row", "jobs",
                                 "run messages", "confirmation", "one id", "versions", "studies", "engineer objects",
                                 "talk messages and turn lines", "other parts' conversations"]
                        print("DIFF", rnd, what, sid, body, [n for n, x, y in zip(names, a, b) if x != y])
                        for n, x, y in zip(names, a, b):
                            if x != y:
                                print("  ", n, "\n  python", x, "\n  rust  ", y)
                if srow is not None:
                    await put_row(db, canon, srow)
                if vbefore is not None:
                    await versions_back(db, canon, pid, known_versions, vbefore)
                for k, raw in zip(kept, before):
                    restore(k, raw)
                await unsnap(db, held)
                for k in set(await asyncio.to_thread(study_objects)) | set(sobjects):
                    restore(k, sobjects.get(k))
                await db.execute("DELETE FROM simulation_jobs WHERE id::text <> ALL($1::text[])", list(jobs0))
                await asyncio.to_thread(eng_back, canon, eng0)
                await chats_back(db, chats0)
                PUSH.delete(TALKS, *lines_of(canon))
    await db.close()
    asked = sum(v for k, v in tally.items())
    rust = sum(v for k, v in tally.items() if " Rust " in k)
    print(f"asked {asked}, differ {bad}, reading seconds a second apart {timed}, answered by Rust {rust}, "
          f"left to Python {asked - rust}; asks that made a job: by Rust {started.get('Rust', 0)}, "
          f"by Python {started.get('Python', 0)}; asks that made a version: by Rust {versions.get('Rust', 0)}, "
          f"by Python {versions.get('Python', 0)}; asks that started a study round: by Rust {rounds_made.get('Rust', 0)}, "
          f"by Python {rounds_made.get('Python', 0)} (of them a family's: by Rust {families.get('Rust', 0)}, by Python "
          f"{families.get('Python', 0)}); asks that asked Opus: by Rust {asked_opus.get('Rust', 0)}, by Python "
          f"{asked_opus.get('Python', 0)}")
    print(f"asks that made a job of a payload holding a stored marker's value: by Rust {marked_started.get('Rust', 0)}, "
          f"by Python {marked_started.get('Python', 0)}")
    for k in sorted(tally):
        print(f"  {k}: {tally[k]}")
    for k in sorted(tally_credits):
        print(f"{k}: {tally_credits[k]}")
    for k in sorted(seen):
        print(f"{k}: {seen[k]}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
