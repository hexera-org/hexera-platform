#!/usr/bin/env bash
# A typed chat message on a part Opus owns at the plan step, through the front door: `POST /api/v1/chat/message`
# (api/v1/chat.chat_message -> _chat_turn -> message.accept -> _opus_turn -> _engineer_reply -> engineer_chat.ask).
# Before each ask the caller's own sessions are written at random, mostly as Opus's parts at the plan step:
#   - the session's columns (purpose: structural, external or internal CFD, none; dimensionality; messages with the
#     user's words, the app's own turns and Opus's replies; the plan's approval waiting, dispatched, reopened or none;
#     the faces named with a role; its upload: CAD, a triangle file, a thermal model, none; now and then a run);
#   - the store: the plan's record (each analysis, none), the stage's confirmation, the card in front, the latest
#     pointer with its slot in each state, the plan kept, the question the last turn ended on and its answer, turns
#     nobody typed (ended or not), the contexts kept for earlier messages, with now and then a record cut off or one
#     only Python's json.loads reads;
# and the message is words (blank-free, non-ASCII, quotes, past celery's 1024-character kwargsrepr), now and then
# with an empty context or attachment list, a NUL, or a context (the workspace chip's fields, blank, long, spaced or
# non-ASCII; a build that is no positive int; none of its own fields; a dict that reads like a marker). The same message is then asked of the Python API
# alone and of the Rust front door, the session and the store written again between the two. Compared, the turn's key
# (uuid4) and the times written blanked: status and body; the session's messages, run, gate and whether it was
# updated; every object under the session's store prefix (names and bytes); the Celery messages queued (the envelope
# as kombu writes it, its task, correlation and reply ids, origin and delivery tag blanked, the body decoded byte for
# byte); the conversation's line of turns (talk_order); and what was pushed on the part's channel. A request Rust
# leaves to Python is answered by Python on both sides: only its status is compared, and it is counted apart. Every
# model provider is rust/tools/fake_models.py (a 500 for anything), so no request leaves the machine.
# A share of the rounds (EARLY, default 0.4) is Opus's part before the plan step (message._opus_early): no plan of its
# own yet, and the part check the bookkeeping reads seeded at random under geometry_check/ (the check pending, scouted
# with or without a preview, ready with a sizing, failed for each reason, with and without its one rerun; the naming's
# marker asked, withdrawn or late; the workers' heartbeats fresh, stale, ended or from an earlier attempt; the
# confirmation; values of the wrong type; times a few seconds to a day old), each round tallied by what
# application/check_hold.bookkeeping_due decides over what was seeded. With a geometry service (GS=1, the default) the
# front door makes that bookkeeping itself (units/check_bookkeeping.rs: the naming queued, a step whose worker went
# away run again by itself, through the service's queue_naming / run_again), so the unit bound to the session is seeded
# too (none, millimetres confirmed, a row the refs refuse) and every other Celery queue is compared (the part check's
# naming and scout, the engineer's reading: each message decoded, origin, reply_to, delivery tag and fresh uuids
# blanked); GS=0 leaves that bookkeeping to Python, as before.
# A share of the rounds (FACES, default 0.2) carries faces picked on the model (on the session's face map, not on it,
# twice; rust/tools/seed_face_map.py): the session's face map seeded as the product keeps it (the check's token and
# faces.npz, the scout's early map by the upload's digest, a map named whose object is gone, none, bytes cut off, a map of
# another dtype, a unit only Python reads), each round tallied by what was seeded and how it was answered.
# A share of the rounds (RUNS, default 0.2) meets a run (message._last_run): linked to the session or only on the plan's
# approval (dispatched), going (pending/queued/running) or ended (succeeded, failed, cancelled, or no such run), now
# and then a change run marked after it in the conversation, a dispatched id in another spelling or no id at all: a run
# going takes the message alone and Opus is asked with it (_opus_turn's running); an ended linked run is let go
# (release_job). A share (UNASKED, default 0.15) holds turns nobody typed (one to three, ended done, failed or stopped,
# with or without words, still queued or thinking, some kept in the conversation already, junk keys beside them), whose
# ended replies are kept before the message (_keep_unasked_before). Tallied: rounds answered with a run going, a run
# let go, a run that ended, and unasked replies kept.
# A share of the sessions (MARKED, default 0.25) names faces or openings whose values a stored document holds and serde
# cannot (ints past 64 bits, dicts that read like one of the store's markers) or saferepr cuts (names past its 1024
# characters): Opus's talk task carries them in its named faces and its flow (queue.rs writes them as Celery does). A
# share of the messages (HALVES, default 0.05) holds half of a surrogate pair, and a share of the rounds with faces
# (PART_NAMES, default 0.3) names the parts the faces are on (the parts' own names in the face chips' labels: plain, past
# 64 bits, like a marker, holding half of a surrogate pair). A share of the rounds at the plan step (FLOWS, default 0.05)
# is a flow through the part with no plan's record yet (its record settled first: Python's).
# Tallied: the talk messages Rust queued holding each.
# A share of the asks (KEYED, default 0.3) is sent by a caller with an API key in the header caller's place
# (check_api_keys.py ROUTE_KEYS: the owner's keys with its organisation, with none, expiring later, naming a plan; a
# colleague's; another tenant's; revoked, expired, forged and foreign tokens), every comparison above kept, the counts
# including the key's own bucket and its owner's plan window (a hand-over after the key resolved gives both back).
# Tallied per key: asks, status and who answered.
# A share of the rounds (ATTACH, default 0.15, drawn from a Random of its own so the rounds seeded are the same with or
# without it) carries files attached earlier (POST /api/v1/chat/attachments): the session's attachment index seeded as
# chat_attachments.entry_for writes it (pictures and text files, a PDF's, a Word file's or an email's read text kept
# under its text_key: plain, non-ASCII, past MAX_CHARS, blank, bytes that are no UTF-8, a NUL, gone; a text_key that is
# empty, no str, or another file's; a missing mime or one set to null; an entry that is no dict; an index that is no
# dict; a key ending in a line feed), and the message sends ids from it (each once or twice, upper case, unknown, a line
# feed added, six of them, half of a surrogate pair), with words or none, now and then with faces too. Compared as
# above: the message as kept (each file's public row, its read text), Opus's talk task (its images). Tallied: rounds
# with files and who answered them, texts kept, pictures sent with the talk task.
# Needs the recording stack up. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18353}" PY_PORT="${PY_PORT:-18321}" RS_PORT="${RS_PORT:-18421}" GS_PORT="${GS_PORT:-18431}"
# GS=1 (the default): a geometry service (runtime/geometry_service.py, ADR-012) beside the front door, which then makes
# the part check's bookkeeping before the plan step itself (units/check_bookkeeping.rs); GS=0: none (Python's)
GS="${GS:-1}"
OM_ENV="$(mktemp -p "$LOGS" opus-message-env.XXXX)"
# a made-up key, every provider and the web search at the fake one; one short attempt, so a turn left to Python ends soon
{ grep -v '^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|WEB_SEARCH\)_BASE_URL=\|^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|TAVILY\)_API_KEY=\|^MESH_API_KEY=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_\|^GEOMETRY_SERVICE_' "$ENV_FILE"
  for p in OPENAI ANTHROPIC DEEPINFRA; do
    case $p in ANTHROPIC) echo "ANTHROPIC_BASE_URL=http://127.0.0.1:$FAKE/anthropic";;
      *) echo "${p}_BASE_URL=http://127.0.0.1:$FAKE/$(echo $p | tr A-Z a-z)/v1";; esac
    echo "${p}_API_KEY=test-key"
  done
  echo "WEB_SEARCH_BASE_URL=http://127.0.0.1:$FAKE/search"; echo 'TAVILY_API_KEY='
  echo 'INTAKE_MAX_ATTEMPTS=1'; echo 'INTAKE_TIMEOUT=1.0'; echo 'CIRCUIT_FAILURE_THRESHOLD=100000'
  if [ "$GS" = 1 ]; then echo "GEOMETRY_SERVICE_URL=http://127.0.0.1:$GS_PORT"; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'
  else echo 'GEOMETRY_SERVICE_URL='; fi; } > "$OM_ENV"
set -a; . "$OM_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$OM_ENV" FALLBACKS="$LOGS/opus-message-fallbacks.log" ROOT FAKE PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE $GS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
# each server in a process group of its own (run_api.sh starts Python as a child): the trap ends the whole group
setsid "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/om-fake.log" 2>&1 & FK=$!
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/om-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/om-rust.log" 2>&1 & RS=$!
GSP=$FK
if [ "$GS" = 1 ]; then
  GEOMETRY_SERVICE_PORT="$GS_PORT" setsid "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/om-service.log" 2>&1 & GSP=$!
fi
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill -TERM -- -$FK -$PY -$RS -$GSP 2>/dev/null || true; sleep 1; kill -KILL -- -$FK -$PY -$RS -$GSP 2>/dev/null || true; rm -f "$OM_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
if [ "$GS" = 1 ]; then for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/"$GS_PORT") 2>/dev/null && break; sleep 1; done; fi
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio

sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
from seed_face_map import dumps, picked, seeded as seed_map  # noqa: E402
import check_api_keys as K  # noqa: E402

e = os.environ
store = Minio(e.get("MINIO_ENDPOINT", "localhost:9000"), access_key=e.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=e.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=e.get("MINIO_REGION", "us-east-1"))
BUCKET = e.get("MINIO_BUCKET", "mesh-artifacts")
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = e.get("REDIS_KEY_PREFIX", "")
ME = "recorder-user"
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
SOURCES = {"0a90e000-0000-4000-8000-000000000001": "Bracket.step", "0a90e000-0000-4000-8000-000000000002": "Elbow_pipe.stp",
           "0a90e000-0000-4000-8000-000000000003": "Impeller.stl", "0a90e000-0000-4000-8000-0000000000ec": "Board.ecxml"}
JOBS = ["0a10b000-0000-4000-8000-000000000001", "0a10b000-0000-4000-8000-000000000006"]
#: the seed's runs still going (running, queued, queued) and ended (succeeded, failed, succeeded, failed, cancelled)
LIVE_JOBS = ["0a10b000-0000-4000-8000-000000000004", "0a10b000-0000-4000-8000-000000000005",
             "0a10b000-0000-4000-8000-000000000010"]
ENDED_JOBS = ["0a10b000-0000-4000-8000-000000000001", "0a10b000-0000-4000-8000-000000000003",
              "0a10b000-0000-4000-8000-000000000006", "0a10b000-0000-4000-8000-000000000007",
              "0a10b000-0000-4000-8000-000000000011"]
NO_RUN = "0a10b000-0000-4000-8000-0000000000aa"   # an id no run has
UNIT_MM, UNIT_BAD = "0a61e000-0000-4000-8000-0000000000b1", "0a61e000-0000-4000-8000-000000000002"
r = random.Random(int(e.get("SEED", "41")))
#: (ATTACH) the files a message carries, drawn from a Random of their own: the rounds `r` seeds are the same without them
ar = random.Random(int(e.get("SEED", "41")) + 2)
SEEDED_AT = "2026-03-05 09:00:00+00"

WORDS = ["Mesh this bracket for a static load, 2 mm near the holes", "make it finer near the fillet", "yes", "go ahead",
         "what is the element count?", "use second order tets", "the flow goes through the elbow", "ok",
         "Wärmetauscher bitte feiner vernetzen ✓", "don't touch the 'mounting' face", "it\"s fine", "  spaced   words  ",
         "line one\nline two", "keep the holes as they are, and 3 mm elsewhere", "Air flows around it at 20 m/s",
         "I confirmed the geometry check. Go on.", "GEOMETRY CHECK (confirmed by the user): the part is a solid",
         "\U0001f600 a smile", "tab\there"]
REPLIES = ["Here is the plan: 2 mm tets on the whole part.", "What is the mesh for: structural FEA, or a flow?",
           "The plan is on the card above the chat."]


def messages():
    out = []
    for _ in range(r.choice([0, 1, 2, 3, 5])):
        if r.random() < 0.55:
            out.append({"role": "user", "content": r.choice(WORDS)})
        else:
            m = {"role": "assistant", "content": r.choice(REPLIES)}
            if r.random() < 0.5:
                m.update({"reply_key": f"{r.getrandbits(128):032x}", "by": "mesh_engineer"})
            out.append(m)
    return out


def gate():
    approval = r.choice([
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh", "purpose": "structural"}, "expires_at": 4e9},
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "cfmesh"}, "expires_at": 1.0},
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh"}, "part_reopened": True},
        {"status": "approved", "payload": {"mesh_engine": "gmsh"}},
        {"status": "invalidated", "payload": {"x": 1}},
        {"status": "dispatched", "payload": {"x": 1}, "job_id": JOBS[0]},
        {"status": "awaiting_confirmation"}, None])
    if approval is None:
        return r.choice([None, {}])
    return {"approval": approval, **({"selection": {"engine": "gmsh"}} if r.random() < 0.3 else {})}


#: openings and named faces holding what a stored document holds and serde cannot, or what saferepr cuts (MARKED)
MARKED_PATCHES = [
    [{"name": "inlet", "type": "inlet", "q": 10 ** 22, "m": {"$int": "5"}},
     {"name": "outlet", "type": "outlet", "area": -98765432109876543210}, {"$utf16": [104]}, {"$object": {"a": 1}}],
    [{"name": 12345678901234567890123, "type": "fixed"}, {"name": {"$int": "7"}, "type": {"$num": "NaN"}},
     {"name": "Top", "role": "load", "at": [2 ** 64, 1.5]}],
    [{"name": "Bolt holes " * 120, "type": "fixed"}, {"name": "Top", "role": "load"}],
    [{"name": "x" * 1500, "type": "inlet"}, {"name": "\U0001f600" * 1100, "type": "outlet"}],
    [{"name": "W\u00e4rme \U0001f600", "type": {"$int": "1"}, "big": 2 ** 70}, {"$int": "9"},
     {"name": "Base", "type": "fixed", "deep": {"a": {"b": {"c": 10 ** 30}}}}]]


def patches():
    if r.random() < float(e.get("MARKED", "0.25")):
        return r.choice(MARKED_PATCHES)
    return r.choice([None, [], [{"name": "Bolt holes", "type": "fixed"}, {"name": "Top", "role": "load"}],
                     [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}],
                     [{"name": " Base ", "type": "fixed"}, {"name": "Base", "type": "load"}, "loose"]])


PLAN_STEP = {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh", "purpose": "structural"},
             "expires_at": 4e9}


def session_row(plan_step, early=False):
    if early:
        # Opus's part before the plan step: a solid or a 3D flow (or nothing said yet) from CAD or a triangle file, no
        # plan of its own yet (none, one with no payload, or one whose part check was opened again); now and then the
        # route Opus set kept on a user message (purpose_map.with_route_set: read when the plan's record has none)
        said = messages()
        users = [m for m in said if m["role"] == "user"]
        if users and r.random() < 0.35:
            users[-1]["analysis_set"] = r.choice(["fea", "external_cfd", "internal_cfd", "cfd", "fea", "bogus"])
            if r.random() < 0.1:
                users[-1]["opus_off"] = True
        return {"purpose": r.choice(["structural"] * 3 + ["external_cfd", "internal_cfd", None, None]),
                "dimensionality": r.choice(["3D"] * 5 + [None]), "input_kind": r.choice([None, "solid"]),
                "messages": said, "intake_patches": patches(),
                "intake_gate": r.choice([None, {}, {"approval": {"status": "awaiting_confirmation"}},
                                         {"approval": {**PLAN_STEP, "part_reopened": True}}]),
                "geometry_source_id": r.choice(list(SOURCES)[:3]), "job_id": None}
    if plan_step:
        # Opus's part at the plan step: a solid or a 3D flow from CAD or a triangle file, its plan waiting (or moved on)
        approval = r.choice([PLAN_STEP] * 5 + [{**PLAN_STEP, "status": r.choice(["approved", "invalidated", ""])},
                                                {**PLAN_STEP, "expires_at": 1.0}])
        return {"purpose": r.choice(["structural"] * 3 + ["external_cfd", "internal_cfd"]), "dimensionality": "3D",
                "input_kind": r.choice([None, "solid"]), "messages": messages(), "intake_gate": {"approval": approval},
                "intake_patches": patches(), "geometry_source_id": r.choice(list(SOURCES)[:3]), "job_id": None}
    purpose = r.choice(["structural"] * 4 + ["external_cfd", "internal_cfd", "internal_cfd", None, "shell"])
    return {"purpose": purpose, "dimensionality": r.choice(["3D"] * 6 + ["2D", None]),
            "input_kind": r.choice([None, "solid", "body-surface"]), "messages": messages(), "intake_gate": gate(),
            "intake_patches": patches(),
            "geometry_source_id": r.choice(list(SOURCES)[:3] * 4 + list(SOURCES)[3:] + [None]),
            "job_id": JOBS[1] if r.random() < 0.06 else None}


def with_run(row):
    """Now and then (RUNS) a run the message meets (message._last_run): "linked" to the session, or only on the plan's
    approval ("dispatched"); going or ended; now and then a change run marked after it in the conversation (the newest of
    the chain is the one read), a dispatched id in another spelling, one no run has, or no text at all. "" for none."""
    if r.random() >= float(e.get("RUNS", "0.2")):
        return ""
    job = r.choice(LIVE_JOBS * 3 + ENDED_JOBS * 2)
    how = r.choice(["linked"] * 3 + ["dispatched"] * 2)
    if how == "linked":
        row["job_id"] = job
    else:
        row["job_id"] = None
        gate = dict(row["intake_gate"] or {})
        approval = gate.get("approval") if isinstance(gate.get("approval"), dict) else {"status": "dispatched"}
        gate["approval"] = {**approval, "job_id": r.choice([job] * 12 + [job.upper(), NO_RUN, "not-a-run", 5, ""])}
        row["intake_gate"] = gate
    if r.random() < 0.25:
        later = r.choice(LIVE_JOBS + ENDED_JOBS + [NO_RUN, "not-a-run"])
        row["messages"] = row["messages"] + [{"role": "assistant", "content": "The run started.", "job_id": job},
                                             {"role": "user", "content": "make the fillet finer"},
                                             {"role": "assistant", "content": "The change run started.", "job_id": later}]
        how += " with a change run marked"
    return how


def unasked_seed(put, objs, now):
    """Turns nobody typed (UNASKED): their keys' list and each one's slot; the keys whose ended replies are owed to the
    conversation (done, failed or stopped, with words)."""
    if r.random() >= float(e.get("UNASKED", "0.15")):
        return []
    keys = [f"{r.getrandbits(128):032x}" for _ in range(r.choice([1, 1, 2, 3]))]
    put("engineer/extras/unasked.json", keys + ([r.choice(["", 5, None])] if r.random() < 0.15 else []))
    owed = []
    for i, un in enumerate(keys):
        status = r.choice(["done", "done", "failed", "stopped", "queued", "thinking"])
        row = {"kind": r.choice(["part read", "route set", "run ended"]), "at": now - 60 + i, "status": status}
        if status not in ("queued", "thinking"):
            row.update(reply=r.choice(["The part has been read.", "Round 1 is built.", "", "Stopped \u00e9"]),
                       ended=now - 30 + r.choice([0, 5, -5]) + i)
        put(f"engineer/extras/unasked-{un}.json", row)
        if row.get("reply") and f"engineer/extras/unasked-{un}.json" in objs:
            owed.append(un)
    return owed


RECORDS = [None, {}, {"analysis": "fea", "flow": "", "said": "a bracket under load"},
           {"analysis": "external_cfd", "flow": "external", "said": "air over it"},
           {"analysis": "internal_cfd", "flow": "internal", "said": "water through it"}, {"flow": "external"}]


LONE = "\ud83d mm"   # half of a surrogate pair, as json.dumps writes it


def part_check(now):
    """The part check as a session before its plan step holds it (application/check_hold: what the bookkeeping reads):
    {name under geometry_check/: value}. Every time is a few seconds to a day before `now`, never within ten seconds of
    a limit (Rust asks a few seconds after Python); now and then a value of the wrong type."""
    times = [now - 3, now - 60, now - 250, now - 400, now - 950, now - 1500, now - 4000, now - 90000]
    odd = [None, 0, "", False, True, now - 30, str(now - 40), " %s " % (now - 100), "abc", [1], {"a": 1}, 10 ** 400,
           float("nan"), float("inf"), LONE, int(now - 20)]

    def part(marker=None):
        p = {}
        if r.random() < 0.6:
            p["beat_at"] = r.choice(times[:4] * 6 + times * 2 + odd)
        if r.random() < 0.15:
            p["ended_at"] = r.choice([now - 10, 0, None, "x"])
        if marker is not None and r.random() < 0.6:
            p["marker"] = r.choice([marker, marker, marker + 0.0004, marker + 0.5, "x", None, str(marker)])
        if r.random() < 0.4:
            p["picked_at"] = r.choice([now - 5, now - 2000, (marker or now) + 2, (marker or now) - 3, "y", None])
        p["step"] = r.choice(["drawing", "measuring", "naming"])
        return p

    def holder():
        if r.random() < 0.1:
            return r.choice([[1], "facts", None, 2])
        h = {"size_mm": [120.5, 40.0, 3.25], "bodies": r.choice([1, 2])}
        if r.random() < 0.8:
            h["notes"] = r.choice([["Bracket, 120 mm"], [], None, "a note", 3, {"k": 1}, True, LONE])
        if r.random() < 0.3:
            h["validity"] = r.choice([{"kind": "unchecked", "summary": "x"}, {"kind": "clean"}, "v"])
        return h

    out = {}
    pick = r.random()
    if pick < 0.08:
        return out                                       # no check yet
    if pick < 0.1:
        out["scout.json"] = r.choice([[1, 2], "scouted", 5, True, {}])
    else:
        status = r.choice(["pending"] * 4 + ["scouted"] * 5 + ["ready"] * 2 + ["failed"] * 3 + ["unsupported", None, 1])
        s = {"status": status, "session_id": "s"}
        if r.random() < 0.9:
            s["written_at"] = r.choice(times * 8 + odd)
        if r.random() < 0.3:
            s["soft_limit_s"] = r.choice([600, 1800, 0, "x", None, "90", 120.5])
            s["hard_limit_s"] = r.choice([660, 2000, 0, "y", None, "100", float("nan")])
        if status == "scouted" and r.random() < 0.5:
            s["preview"] = r.choice(["running", "running", "kept", None])
        if r.random() < 0.5:
            s["facts"] = holder()
        if r.random() < 0.4:
            s["proposal"] = holder()
        if status == "ready" and isinstance(s.get("facts"), dict) and r.random() < 0.6:
            s["facts"]["fea_plan"] = r.choice([{"sizing": True, "until": r.choice([now - 10, now + 500, 0, "x", None])},
                                               {"sizing": True, "where": "vm-3"}, {"sizing": True}, {"sizing": False}])
        if status == "failed" or r.random() < 0.1:
            s["reason"] = r.choice(["the worker drawing your part stopped", "the worker naming your part stopped",
                                    "the drawing took too long", "the geometry check could not be started: no worker",
                                    "OCP: the file could not be read", None, "", 4, LONE])
            if r.random() < 0.6:
                s["retry"] = r.choice(["scout", "naming", "other", None])
            if r.random() < 0.5:
                s["step"] = r.choice(["scout", "naming", "x"])
            if r.random() < 0.4:
                s["auto_rerun"] = r.choice([now - 100, 0, None, True])
        out["scout.json"] = s
    if r.random() < 0.6:
        q = {"session_id": "s", "purpose_text": r.choice(["Structural FEA of the solid.", "Bracket under a static load"])}
        if r.random() < 0.9:
            q["requested_at"] = r.choice(times * 8 + odd)
        if r.random() < 0.2:
            q["withdrawn"] = r.choice([True, 1, "", 0, None, "yes"])
        if r.random() < 0.3:
            q["naming_soft_limit_s"] = r.choice([300, 0, "x", None])
            q["naming_hard_limit_s"] = r.choice([400, 5000, "y", None])
        out["naming.json"] = r.choice([q] * 20 + [[1], "naming", 0, {}])
    if r.random() < 0.75:
        marker = out.get("scout.json", {}).get("written_at") if isinstance(out.get("scout.json"), dict) else None
        marker = marker if isinstance(marker, float) else None
        prog = {}
        if r.random() < 0.75:
            prog["scout"] = r.choice([part(marker)] * 5 + [None, "x"])
        if r.random() < 0.55:
            prog["naming"] = r.choice([part()] * 5 + [None, 7])
        out["progress.json"] = r.choice([prog] * 30 + [[], "x", 3])
    return out


def store_seed(sid, plan_step, early=False, purpose=None):
    """{name under sessions/{sid}/: bytes}."""
    now = time.time()
    objs = {}

    def put(name, value, sometimes=1.0):
        if r.random() > sometimes:
            return
        pick = r.random()
        if pick < 0.03:
            objs[name] = json.dumps(value).encode()[:-2]
        elif pick < 0.05 and isinstance(value, dict):  # a record only Python's json.loads reads
            objs[name] = json.dumps({**value, "\ud800k": 1}).encode()
        else:
            objs[name] = json.dumps(value).encode()

    if early:
        # before the plan step the card settles the plan's record first when it holds no analysis and one can be told
        # (card_part.settle_record, a write: Python's), so mostly a record with its analysis, or none on a part with
        # nothing said
        cfd = {"analysis": "cfd", "flow": "", "said": "a flow, its kind not said yet"}
        rec = r.choice(RECORDS[2:4] * 4 + RECORDS + [cfd]) if purpose else \
            r.choice([None] * 4 + RECORDS[2:5] * 2 + [{}, cfd])
    else:
        rec = r.choice(RECORDS[2:4] * 6 + RECORDS) if plan_step else r.choice(RECORDS)
    if rec is not None:
        put("geometry_check/opus_stage.json", rec)
        flow = rec.get("flow") or ""
        if flow and not early and r.random() < 0.7:  # the part check drawn for the record kept (else drawn again)
            put("geometry_check/scout.json", {"status": "done", "facts": {}, "opus_stage": rec,
                                              "proposal": {"flow": flow, "part": "the pipe", "size_mm": [120, 40, 40],
                                                           "scale_to_m": 0.001}})
    if early:  # the part check the bookkeeping reads (a check stopped or timed out, a naming on its way, ...)
        check = part_check(now)
        flow = (rec or {}).get("flow") or ""
        if flow and isinstance(check.get("scout.json"), dict) and r.random() < 0.8:
            # drawn for the flow the record keeps (else the stage is drawn again first: geometry_check.restage, Python's)
            check["scout.json"].update(opus_stage=rec, proposal={**(check["scout.json"].get("proposal") or {}),
                                                                  "flow": flow, "part": "the pipe"}
                                       if isinstance(check["scout.json"].get("proposal"), (dict, type(None)))
                                       else {"flow": flow, "part": "the pipe"})
        for name, value in check.items():
            put(f"geometry_check/{name}", value)
    put("geometry_check/confirmed.json", {"fea_mesh_as": r.choice(["solid"] * 4 + ["shell", None])},
        0.15 if early else 0.4)
    last = f"{r.getrandbits(128):032x}"
    status = r.choice(["done", "done", "failed", "stopped", "queued", "thinking"])
    if r.random() < 0.6:
        put("engineer/owed.json", {"key": last, "since": now - r.choice([2, 40, 900, 9000]),
                                   "asked": [f"{r.getrandbits(128):032x}" for _ in range(r.choice([0, 2, 70]))] + [last]})
        put(f"engineer/reply/{last}.json", {"key": last, "status": status, "since": now - 50,
                                            **({"reply": "Here is the plan.", "plan": "2 mm tets", "card": True,
                                                "ended": now - 10} if status == "done" else {})}, 0.85)
        put("engineer/plan.json", {"key": last, "plan": "2 mm tets", "card": True, "proceed": True, "at": now - 9}, 0.4)
        put(f"engineer/extras/turn-{last}.json", {"asked": {"q": "Which face is fixed?"} if r.random() < 0.7 else None,
                                                  "steps": ["Read the part"]}, 0.6)
        put(f"engineer/extras/answer-{last}.json", {"answer": "the base"}, 0.2)
    put("engineer/extras/contexts.json", r.choice([{"1": {"build": 1}, "3": {"step": "mesh"}}, {"2": {"build": 4}},
                                                   [1], {"$int": "9"}, {}, {"1": {"build": 10 ** 22}, "2": float("nan")},
                                                   {"$object": {"1": {"step": "W\u00e4rme \U0001f600"}}},
                                                   {"2": {"x": {"$utf16": [1]}}, "1": "\u00e9"}]), 0.35)
    objs["\0owed"] = unasked_seed(put, objs, now)
    if r.random() < 0.5:
        put("engineer/front_card.json", {"id": "c_3f9a1b2c4d5e", "kind": "plan", "revision": 2,
                                         "state": r.choice(["waiting", "approved", "withdrawn"]),
                                         "title": "Plan: 2 mm tets", "rows": [["Size", "2 mm"]], "at": now - 30})
    return objs


CONTEXTS = [{"build": 3, "step": "mesh"}, {"build": 3, "step": "mesh"},
            {"build": 2, "step": "  mesh   quality ", "input": "Bracket.step", "version": "v3", "study": "s1"},
            {"foo": 1}, {"build": True, "step": "boundary layers"}, {"build": 0}, {"build": 10 ** 20, "input": "Rohr ✓"},
            {"step": "x" * 300}, {"$int": "5"}, {"build": -2, "version": ""}, {"study": " étude\t 2 ", "build": 7.0},
            {"step": ["a"], "input": "  "}, {"version": "v1", "build": 12}, {"build": "3", "step": "a\u3000b\u00a0c\x1cd"},
            {"input": "\U0001f600 " * 70, "build": {"$int": "4"}}, {"step": "\u00e9" * 119 + "\U0001f600xyz"},
            {"study": "\u2028line\u0085next ", "version": "v\u00a02"}]


#: words holding half of a surrogate pair (HALVES), which json.loads reads and only an ASCII body can carry
HALF_WORDS = ["a\udc80b", LONE, "\ud800 " * 600, "Bolt \udcff holes, 2 mm"]


DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
ATT_NAMES = ["bracket view.png", "Spec sheet.pdf", "notes.md", "W\u00e4rme \u2713 \U0001f600.txt", "load case.docx",
             "RE: mesh.eml", "screenshot 2026-12-24 at 10.02.11.png", "a" * 120]
ATT_TEXTS = [b"Fix the base, 2 kN on the top face, 2 mm elements near the holes.\n",
             "Gro\u00dfe Last \u2713 auf der Oberseite \U0001f600\n".encode(), b"   \n\t  ", "\u3000\x1c\x1f".encode(),
             b"", b"bytes \xff\xfe that \xed\xa0\x80 are \xf0\x80\x80 no UTF-8 \xe2\x82", b"a NUL \x00 inside",
             ("\u00e9" * 39990 + "tail of the text \U0001f600").encode(), b"x" * 40000 + b"  cut here",
             b"From: ana@example.com\nSubject: mesh\n\nPlease mesh it finer.\n", b"\xef\xbb\xbfwith a BOM",
             "a plane-16 point \U0010f801 the ported readers take for half a pair".encode()]


def attach_seed(sid):
    """(ATTACH) The session's attachment index, the objects its text files keep ({name under sessions/sid/: bytes}),
    the ids the message sends, whether one holds half of a surrogate pair, and what was seeded."""
    made = [f"{ar.getrandbits(64):016x}" for _ in range(ar.choice([1, 1, 2, 3, 5]))]
    index, objs, what = {}, {}, []
    for aid in made:
        base = {"name": ar.choice(ATT_NAMES), "bytes": ar.choice([10, 48213, 912345, 2 ** 40]),
                "object_key": f"sessions/{sid}/attachments/{aid}/file", "sha256": f"{ar.getrandbits(256):064x}",
                "at": "2026-12-24T10:00:00+00:00"}
        if ar.random() < 0.45:
            e = {"kind": "image", "name": base.pop("name"), "mime": ar.choice(["image/png", "image/jpeg", "image/webp"]),
                 **base, "width": ar.choice([1568, 640, 1]), "height": ar.choice([882, 480, 1568])}
            if ar.random() < 0.1:
                e[ar.choice(["mime", "name", "width"])] = None
                what.append("a picture with a null")
            if ar.random() < 0.05:
                e.pop("mime")
                what.append("a picture with no mime")
        else:
            tk = f"sessions/{sid}/attachments/{aid}/text.txt"
            mime = ar.choice(["text/plain", "application/pdf", DOCX, "message/rfc822"])
            e = {"kind": "text", "name": base.pop("name"), "mime": mime, **base, "text_key": tk,
                 "chars": ar.choice([0, 66, 18234, 40000]), "cut": ar.random() < 0.2}
            if mime == "application/pdf":
                e["pages"] = ar.choice([1, 7, 50])
            pick = ar.random()
            if pick < 0.06:
                what.append("a text gone")
            else:
                text = ar.choice(ATT_TEXTS * 2 + ATT_TEXTS[:2] * 6)
                objs[f"attachments/{aid}/text.txt"] = text
                what.append("a NUL in a text" if b"\x00" in text else "a text past MAX_CHARS" if len(text) > 40000
                            else "a text")
            if ar.random() < 0.1:
                e["text_key"] = ar.choice(["", None, 5, True, {"a": 1}, [1], "/abs/text.txt", "c:/x",
                                           f"sessions/{sid}/attachments/{made[0]}/text.txt",
                                           f"sessions/{sid}/attachments/{aid}/text.txt/"])
                what.append("an odd text_key")
            elif ar.random() < 0.04:
                e.pop("text_key")
                what.append("a text with no text_key")
        if ar.random() < 0.06:
            # values a stored document holds and serde cannot (an int past 64 bits, a dict that reads like a marker)
            e.update(ar.choice([{"bytes": 10 ** 22}, {"name": {"$int": "5"}}, {"width": {"$object": {"a": 1}}},
                                {"name": "x" * 1500, "bytes": -2 ** 70}]))
            what.append("values serde cannot hold")
        index[aid] = e
    if ar.random() < 0.05:
        index[made[-1]] = ar.choice(["not an entry", [1], 7, None])
        what.append("an entry that is no dict")
    if ar.random() < 0.05:
        index[f"{ar.getrandbits(64):016x}\n"] = {"kind": "image", "name": "lf.png", "mime": "image/png"}
        what.append("a key ending in a line feed")
    if ar.random() < 0.04:
        index = ar.choice([[1], "index", None])
        what.append("an index that is no dict")
    sent = [x for x in made if ar.random() < 0.85] or made[:1]
    ar.shuffle(sent)
    lone = False
    for _ in range(ar.choice([0, 0, 0, 1, 2])):
        k = ar.random()
        if k < 0.25:
            sent.append(ar.choice(made))
        elif k < 0.4:
            sent.append(ar.choice(made).upper())
        elif k < 0.55:
            sent.append(f"{ar.getrandbits(64):016x}")
        elif k < 0.7:
            sent.append(ar.choice(list(index) if isinstance(index, dict) and index else made) + "\n")
        elif k < 0.8:
            sent.append(ar.choice(["", "../../x", "0123456789abcdef"]))
        elif k < 0.9:
            sent.append("\ud800" + made[0])
            lone = True
        else:
            sent += made * 3   # past the five a message carries
    return index, objs, sent[:7], lone, what


def body_of(sid, faces=None, attached=None, lone=False):
    words = r.choice(WORDS + ["x" * 1500, ("long words " * 120).strip(), "a\u0000b", "quote ' and \\ backslash"])
    half = r.random() < float(e.get("HALVES", "0.05"))
    if half:
        words = r.choice(HALF_WORDS)
    b = {"session_id": sid, "content": words}
    if faces is not None:
        b["faces"] = faces
        if r.random() < 0.3:
            b["content"] = r.choice(["", " "])
        if attached is not None:
            b["attachments"] = attached
        return json.dumps(b, ensure_ascii=half or r.random() < 0.5 or lone).encode()
    pick = r.random()
    if pick < 0.08:
        b["context"] = {}
    elif pick < 0.14:
        b["attachments"] = []
    elif pick < 0.2:
        b["faces"] = []
    elif pick < 0.42:
        b["context"] = r.choice(CONTEXTS)
    elif pick < 0.45:
        b["context"] = None
    if attached is not None:
        b["attachments"] = attached
        if ar.random() < 0.2:
            b["content"] = ar.choice(["", " ", "see the attached file"])
    raw = json.dumps(b, ensure_ascii=half or r.random() < 0.5 or lone)
    if b.get("context") and r.random() < 0.1:  # the key twice: json.loads keeps the last value
        raw = '{"context": {"step": "first"}, ' + raw[1:]
    return raw.encode()


def bookkeeping(objs):
    """What _opus_early's bookkeeping decides over the part check as seeded (application/check_hold.bookkeeping_due):
    "nothing", "queue", a step to run again, or the exception it raises (Python's 500)."""
    sys.path.insert(0, os.path.join(e["ROOT"], "src"))
    from meshpipeline.application import check_hold as CH

    def read(name):
        raw = objs.get(f"geometry_check/{name}")
        return None if raw is None else json.loads(raw)
    try:
        progress = read("progress.json")
    except ValueError:
        progress = None
    try:
        due = CH.bookkeeping_due(read("scout.json"), read("naming.json"), progress if isinstance(progress, dict) else {},
                                 "geometry_check/confirmed.json" in objs, time.time())
    except Exception as exc:  # noqa: BLE001 - a 500 on both sides
        return type(exc).__name__
    return due or "nothing"


KEY = re.compile(r"[0-9a-f]{32}")
#: the parts' own names (PART_NAMES): plain, an int past 64 bits, a dict like a marker, half of a surrogate pair
PART_NAMES = ["Bolt M8", "Mounting rail", "Geh\u00e4use \u2713", 10 ** 22, {"$int": "5"}, "Body1",
              "Rail \udc80 left", "\ud83d Mount plate", "Bracket " * 20]


def halves(v):
    """Whether a value holds half of a surrogate pair."""
    if isinstance(v, str):
        return any(0xD800 <= ord(c) < 0xE000 for c in v)
    if isinstance(v, dict):
        return any(halves(k) or halves(x) for k, x in v.items())
    return isinstance(v, list) and any(halves(x) for x in v)


def marked_talk(talks):
    """What the talk messages queued hold: an int past 64 bits, a dict that reads like a marker, half of a surrogate
    pair (their body), a kwargsrepr saferepr cut."""
    out = []
    for text, body in talks:
        big = []
        json.loads(body, parse_int=lambda d: big.append(abs(int(d)) >= 2 ** 63) or int(d))
        if any(big):
            out.append("an int past 64 bits")
        if re.search(r'"\$(int|utf16|object|num|codepoints)"', body):
            out.append("a dict like a marker")
        if halves(json.loads(body)):
            out.append("half of a surrogate pair")
        if ", ..." in json.loads(text)["headers"]["kwargsrepr"]:
            out.append("kwargsrepr cut")
    return out


def counts():
    # (a window that expires between the scan and its read is gone, not 0: else it reads as a count given back)
    got = {k.decode(): Q.get(k) for k in Q.scan_iter(f"{PREFIX}rl:*")}
    return {k: int(v) for k, v in got.items() if v is not None}


def counted_since(before):
    """How the rate-limit counts changed since `before`, the minute's digits aside."""
    after, out = counts(), {}
    for k in after:  # (a key that went meanwhile is last minute's, expired)
        d = after[k] - before.get(k, 0)
        if d:
            name = re.sub(r"\d{6,}", "<minute>", k)
            out[name] = out.get(name, 0) + d
    return out


def blank(text, keys):
    """The turn's keys (the ones each side made) as <key>, its times as <t>."""
    for k in keys:
        text = text.replace(k, "<key>")
    text = re.sub(r'("(?:since|at|ended|requested_at|written_at|auto_rerun|withdrawn_at)": )[0-9.e+-]+', r"\1<t>", text)
    return text


def objects(sid):
    out = {}
    for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/", recursive=True):
        out[o.object_name] = store.get_object(BUCKET, o.object_name).read()
    return out


def wipe(sid):
    for name in objects(sid):
        store.remove_object(BUCKET, name)


def queued():
    out = []
    for raw in Q.lrange(f"{PREFIX}engineer_talk", 0, -1):
        text = raw.decode()
        m = json.loads(text)
        body = base64.b64decode(m["body"]).decode()
        text = text.replace(m["body"], "<body>")
        for f in (m["headers"].get("origin"), m["properties"].get("reply_to"), m["properties"].get("delivery_tag")):
            if f:
                text = text.replace(f, "<random>")
        out.append((text, body))
    return out


TIMING = ("started_at", "ended_at", "latency_s", "ttft_s", "queue_wait_s")
UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def other_queues():
    """Every other Celery queue (the part check's naming and scout, the engineer's reading): each message decoded, its
    origin, reply_to (the publishing thread's own id), delivery tag and fresh uuids blanked, seeded ids kept."""
    out = {}
    for k in sorted(x.decode() for x in Q.scan_iter("*")):
        if k.startswith(("_kombu", "job:")) or k in (f"{PREFIX}engineer_talk",) or ":turns:" in k \
                or Q.type(k) != b"list":
            continue
        msgs = []
        if k == "inference:calls":
            # the model-call telemetry list: its times are the run's own, as check_intake_turn.sh blanks them
            out[k] = json.dumps([{f: v for f, v in json.loads(x).items() if f not in TIMING}
                                 for x in Q.lrange(k, 0, -1)], sort_keys=True)
            continue
        for raw in Q.lrange(k, 0, -1):
            try:
                m = json.loads(raw)
                m["body"] = json.loads(base64.b64decode(m["body"]))
                m.get("headers", {}).pop("origin", None)
                for f in ("reply_to", "delivery_tag"):
                    if f in m.get("properties", {}):
                        m["properties"][f] = "<random>"
                msgs.append(m)
            except (ValueError, KeyError, TypeError):
                msgs.append({"raw": raw.decode("utf-8", "replace")})
        text = json.dumps(msgs, sort_keys=True)
        text = UUID.sub(lambda m: m[0] if m[0][8:24] == "-0000-4000-8000-" else "<uuid>", text)
        out[k] = re.sub(r'("(?:requested_at|written_at|auto_rerun|since)": )[0-9.e+-]+', r"\1<t>", text)
    return out


def clear_queues():
    for k in [x.decode() for x in Q.scan_iter("*")]:
        if not k.startswith(("_kombu", "job:")) and Q.type(k) == b"list":
            Q.delete(k)


def ask(port, sid, body, caller):
    sub = Q.pubsub()
    sub.subscribe(f"chat:{sid}:live")
    sub.get_message(timeout=1.0)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/message", data=body, method="POST",
                                 headers={"Content-Type": "application/json", **caller})
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    answer = (res.status, res.headers.get("Content-Type"), res.read())
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"].decode())
    sub.close()
    return answer, pushed


async def apply(db, sid, row, objs):
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, "
        "geometry_interpretation_id = $11, updated_at = $10 WHERE id = $1", uuid.UUID(sid), row["purpose"],
        row["dimensionality"], row["input_kind"], json.dumps(row["messages"]), j(row["intake_gate"]),
        j(row["intake_patches"]), uuid.UUID(row["geometry_source_id"]) if row["geometry_source_id"] else None,
        uuid.UUID(row["job_id"]) if row["job_id"] else None, __import__("datetime").datetime.fromisoformat(SEEDED_AT),
        uuid.UUID(row["unit"]) if row.get("unit") else None)
    if "attachments" in row:
        await db.execute("UPDATE chat_sessions SET attachments = $2::jsonb WHERE id = $1", uuid.UUID(sid),
                         j(row["attachments"]))
    wipe(sid)
    for name, raw in objs.items():
        store.put_object(BUCKET, f"sessions/{sid}/{name}", io.BytesIO(raw), len(raw))
    Q.delete(f"{PREFIX}engineer_talk", f"{PREFIX}chat:turns:{sid}")
    clear_queues()
    # (the table's trigger stamps updated_at on every UPDATE: the stamp as written now tells whether the turn wrote)
    return await db.fetchval("SELECT updated_at FROM chat_sessions WHERE id = $1", uuid.UUID(sid))


async def left(db, sid, keys, stamped):
    row = await db.fetchrow("SELECT messages::text AS m, job_id::text AS j, intake_gate::text AS g, "
                            "updated_at <> $2 AS touched FROM chat_sessions WHERE id = $1", uuid.UUID(sid), stamped)
    objs = {blank(k, keys): blank(v.decode("utf-8", "replace"), keys) for k, v in objects(sid).items()}
    line = [blank(x.decode(), keys) for x in Q.lrange(f"{PREFIX}chat:turns:{sid}", 0, -1)]
    talks = [(blank(t, keys), blank(b, keys)) for t, b in queued()]
    return (blank(row["m"], keys), row["j"], row["g"], row["touched"]), objs, line, talks, other_queues()


def keys_made(sid, before):
    """The turn keys this ask made: those in the store now that were not seeded."""
    names = " ".join(objects(sid)) + " " + " ".join(x.decode() for x in Q.lrange(f"{PREFIX}chat:turns:{sid}", 0, -1))
    return sorted(set(KEY.findall(names)) - before, key=lambda k: names.index(k))


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    # an upload Opus has no path for (a whole thermal model)
    await db.execute("INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, "
                     "sha256, size_bytes, created_at) VALUES ($1, 'recorder-user', $2, 'Board.ecxml', '.ecxml', "
                     "'sources/x/Board.ecxml', repeat('e', 64), 1024, now())", uuid.UUID(list(SOURCES)[3]),
                     uuid.UUID("0a000000-0000-4000-8000-000000000001"))
    await db.execute("INSERT INTO geometry_interpretations (id, owner_id, organization_id, geometry_source_id, unit, "
                     "scale_to_metres, basis, evidence) VALUES ($1, 'recorder-user', $2, $3, 'mm', 0.001, "
                     "'user_confirmed', 'told in the chat')", uuid.UUID(UNIT_MM),
                     uuid.UUID("0a000000-0000-4000-8000-000000000001"), uuid.UUID(list(SOURCES)[0]))
    fb = e["FALLBACKS"]
    pylog = os.path.join(os.path.dirname(fb), "om-python.log")
    kept_books = lambda: [l for l in (open(pylog, errors="replace").read().splitlines() if os.path.exists(pylog) else [])
                          if "Opus's part before the plan step - bookkeeping only" in l]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/chat/message" in l]
    reruns = lambda: [l for l in (open(pylog, errors="replace").read().splitlines() if os.path.exists(pylog) else [])
                      if "runs again by itself" in l]
    bad, asked, by, statuses, tally = 0, 0, {}, {}, {}
    # (KEYED) a share of the asks sent by a key caller in the header caller's place (check_api_keys.ROUTE_KEYS), drawn
    # from a Random of its own so the parts seeded are the same with or without them
    K.route_keys_ready()
    kr, keyed, ktally = random.Random(int(e.get("SEED", "41")) + 1), float(e.get("KEYED", "0.3")), {}
    for rnd in range(int(e.get("ROUNDS", "300"))):
        caller_label, caller = K.route_caller(kr, keyed, ME)
        sid = r.choice(OWN)
        early = r.random() < float(e.get("EARLY", "0.4"))
        plan_step = not early and r.random() < 0.8
        row = session_row(plan_step, early)
        # the unit bound to the session (before the plan step: the bookkeeping reads it): none, millimetres confirmed,
        # or a row the refs refuse (the seed's micrometres)
        row["unit"] = r.choice([None, None, UNIT_MM, UNIT_MM, UNIT_BAD]) if early and row["geometry_source_id"] == \
            list(SOURCES)[0] else None
        ran = with_run(row)
        flowing = plan_step and r.random() < float(e.get("FLOWS", "0.05"))
        if flowing:
            # (FLOWS) a flow through the part from before the plan's record (no record): the talk task's flow would be
            # the session's openings (engineer_chat.flow_of -> older_flow), now and then the MARKED ones; the card
            # settles the record first (card_part.settle_record, a write), so these rounds are Python's
            row["purpose"] = "internal_cfd"
            if r.random() < 0.6:
                row["intake_patches"] = r.choice(MARKED_PATCHES)
        objs, fm_what = store_seed(sid, plan_step, early, row["purpose"]), None
        if flowing:
            objs.pop("geometry_check/opus_stage.json", None)
            objs.pop("geometry_check/scout.json", None)
        part_table = None
        att = attach_seed(sid) if ar.random() < float(e.get("ATTACH", "0.15")) else None
        attached, lone = (att[2], att[3]) if att else (None, False)
        if att:
            row["attachments"] = att[0]
            objs.update(att[1])
        if r.random() < float(e.get("FACES", "0.2")):
            # faces picked on the model, and the session's face map as the product keeps it
            try:
                check = json.loads(objs["geometry_check/scout.json"])
            except (KeyError, ValueError):
                check = None
            check, fobjs, names, fm_what = seed_map(r, check if isinstance(check, dict) else None)
            if any("_Face_" in n for n in names) and r.random() < float(e.get("PART_NAMES", "0.3")):
                # the parts' own names (face_pick.part_names: the face chips' labels say them)
                part_table = {"table": [{"id": f"Part_{k}", "name": r.choice(PART_NAMES)} for k in range(1, 4)]}
                check["facts"]["part_words"] = part_table
                fm_what += ", parts named"
            objs["geometry_check/scout.json"] = dumps(check)
            objs.update({f"geometry_check/{k}": v for k, v in fobjs.items() if v is not None})
            body = body_of(sid, picked(r, names), attached, lone)
        else:
            body = body_of(sid, None, attached, lone)
        owed = objs.pop("\0owed")
        half_round = halves(json.loads(body)) or halves(part_table)
        if owed and r.random() < 0.3:  # one of them kept in the conversation already
            row["messages"] = row["messages"] + [{"role": "assistant", "content": "kept before", "reply_key": owed[0],
                                                  "by": "mesh_engineer"}]
            owed = owed[1:]
        seeded = set(KEY.findall(" ".join(objs) + " " + " ".join(v.decode("utf-8", "replace") for v in objs.values())))
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            stamped = await apply(db, sid, row, objs)
            had, booked, reran = len(lines()), kept_books(), len(reruns())
            counted = counts()
            answer, pushed = await asyncio.to_thread(ask, port, sid, body, caller)
            counted = counted_since(counted)
            if port == int(e["PY_PORT"]):
                # whether Python took Opus's part before the plan step (its log line), and whether it queued the naming
                books = kept_books()[len(booked):]
                path = "" if not books else " - its bookkeeping queued the naming" if "(naming queued)" in books[-1] \
                    else " - its bookkeeping ran the check again" if len(reruns()) > reran \
                    else " - its bookkeeping queued nothing"
            keys = keys_made(sid, seeded)
            status, ctype, raw = answer
            got.append(((status, ctype, blank(raw.decode("utf-8", "replace"), keys)), pushed,
                        await left(db, sid, keys, stamped), len(lines()) == had, keys, counted))
        (pa, pp, pl, _, pk, pc), (ra, rp, rl, by_rust, rk, rc) = got
        if pc != rc:
            # (a count given back on a late hand-over must be the one taken: the connection's address, no X-Forwarded-For)
            bad += 1
            print("DIFF counted", rnd, sid, caller_label, "\n  python", pc, "\n  rust  ", rc)
        asked += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        by[k] = by.get(k, 0) + 1
        K.caller_tally(ktally, caller_label, by_rust, pa[0])
        if early and path:
            due = bookkeeping(objs)
            by[f"{k} before the plan step ({due}){path}"] = by.get(f"{k} before the plan step ({due}){path}", 0) + 1
            if any("analysis_set" in m for m in row["messages"]):
                by[f"{k} before the plan step, a route kept on a message"] = \
                    by.get(f"{k} before the plan step, a route kept on a message", 0) + 1
        if json.loads(body).get("context"):
            by[k + " with a context"] = by.get(k + " with a context", 0) + 1
        if pa[0] == 200 and ran:
            done = json.loads(pa[2]).get("done")
            let_go = ran.startswith("linked") and pl[0][1] is None
            what = "a run going" if done else "a linked run let go" if let_go else f"a run that ended ({ran})"
            by[f"{k} with {what}"] = by.get(f"{k} with {what}", 0) + 1
        if pa[0] == 200 and any(f'"reply_key": "{u}"' in pl[0][0] for u in owed):
            by[f"{k} with unasked replies kept"] = by.get(f"{k} with unasked replies kept", 0) + 1
        if att:
            files = f"{k} with files" + (" and faces" if fm_what else "")
            by[files] = by.get(files, 0) + 1
            for w in sorted(set(att[4])):
                by[f"{files} ({w})"] = by.get(f"{files} ({w})", 0) + 1
            if by_rust and pa[0] == 200:
                users = [m for m in json.loads(rl[0][0]) if isinstance(m, dict) and m.get("role") == "user"]
                kept = (users[-1].get("attachments") or []) if users else []
                if kept:
                    tally["files: rows kept"] = tally.get("files: rows kept", 0) + 1
                if any("text" in a for a in kept):
                    tally["files: a text kept"] = tally.get("files: a text kept", 0) + 1
                if any(json.loads(b)[1].get("images") for _, b in rl[3]):
                    tally["files: pictures sent"] = tally.get("files: pictures sent", 0) + 1
        if fm_what:
            by[f"{k} with faces ({fm_what})"] = by.get(f"{k} with faces ({fm_what})", 0) + 1
        if flowing:
            by[f"{k} with a flow through the part"] = by.get(f"{k} with a flow through the part", 0) + 1
        if not by_rust:
            if half_round:
                by[f"{k} with half of a surrogate pair"] = by.get(f"{k} with half of a surrogate pair", 0) + 1
            if pa[0] != ra[0]:
                bad += 1
                print("DIFF status", rnd, sid, caller_label, body[:200], "\n  python", pa[:2], pa[2][:300], "\n  rust  ", ra[:2],
                      ra[2][:300])
            continue
        if pa[0] == 200:
            reply = json.loads(pa[2])
            for name, on in (("queued", reply.get("engineer_reply")), ("card", reply.get("card")),
                             ("awaiting", reply.get("awaiting_confirmation")), ("pushed", pp),
                             ("answer kept", any("answer-" in n for n in pl[1]) and len(pk) > 0),
                             ("celery message", pl[3]), ("in the line", pl[2]), ("named", any('"named"' in b for _, b in pl[3])),
                             ("flow", any('"flow"' in b for _, b in pl[3])), ("first words", any(
                                 b.count("\\n") and '"text"' in b for _, b in pl[3])),
                             ("behind", any('"behind": true' in v for v in pl[1].values()))):
                if on:
                    tally[name] = tally.get(name, 0) + 1
            for name in set(marked_talk(rl[3])):
                tally[f"talk: {name}"] = tally.get(f"talk: {name}", 0) + 1
        if (pa, pp, pl) != (ra, rp, rl):
            bad += 1
            if bad < 12:
                print("DIFF", rnd, sid, caller_label, body[:200])
                for what, x, y in (("answer", pa, ra), ("pushed", pp, rp), ("row", pl[0], rl[0]), ("store", pl[1], rl[1]),
                                   ("line", pl[2], rl[2]), ("talks", pl[3], rl[3]), ("queues", pl[4], rl[4])):
                    if x != y:
                        print(f"  {what}:\n    python {x}\n    rust   {y}")
    await db.close()
    print(f"asked {asked}, statuses {statuses}, differ {bad}; {by}; {tally}")
    print(f"key callers ({sum(ktally.values())} asks, KEYED={keyed}): {dict(sorted(ktally.items()))}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
