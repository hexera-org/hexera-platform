#!/usr/bin/env bash
# Cancel a run through the front door: `POST /api/v1/simulation/{job_id}/cancel` (api/v1/simulation.cancel_job,
# application/job_cancel.cancel_job). Before each ask the run is written at random:
#   - its row: every jobstatus, its tenant (the caller's organisation, another, none), its owner, its cancel reason, its
#     attempt counter and execution generation, a worker's token held or not, and its dispatch payload (none, empty, not
#     a dict, the approved intent's fields in every type, a session id or none);
#   - for a run of a part: the part's row or none, its ledger rows (this run's, final or not, another's), its check list
#     (none, empty, specs good and bad, items that are no dict: pairs, texts, numbers, a text or a dict for the list), a
#     viewer payload kept for the run or not (a surface with its summary measures in every type, none, a cut-off file,
#     two rows, a view past the light grid's 300,000 faces) with its light grid and spreads kept already or not (or
#     kept spoiled), a workspace folder for the run or not (the engineer's build file, the step times, the mesh quality,
#     in attempt folders of their own times, cut off, with a BOM, holding null, two of one name at one time, a step log
#     with no times - lines as the run writes them, cut, blank, with a BOM, other line breaks, times that are text or
#     NaN, past 64 steps, too deep, not UTF-8 - a symbolic link), its card (an approved direct card this run started with Opus's repair ask or without,
#     one waiting, another run's, cut off, none), its engineer record (notes taken or not, with words or blank, asked
#     about or not; cut off; none) and mid-run slots (with an answer kept, with pictures), the claims already made on its
#     messages (by this run or another), the conversation's row (an upload or none, purposes that make the part Opus's
#     or a kept route's, another owner, earlier turns, messages that are no list) and a study of the part waiting or not
#     (a study or a family; the lead's state none, this part's, closed, replaced, of no part or cut off; now and then a
#     round of one worker waiting, sent, silent or done): a waiting study the new card stops (`card_rule._retire`);
#   - now and then (more_focused) a run on a kept route whose leftovers come from a stored engineer record (written by
#     engineer/record.pack itself, with pax headers, or by hand: no pax, a folder entry, setuid bits, cut off, a spoiled
#     tar number, a long path; session.json missing, cut, with a BOM or holding odd values; build paths, some climbing out;
#     unread slots with answers and pictures, pictures kept in the store or not), whose slots and answers carry pictures
#     in every shape, or whose new change card replaces a waiting card (every kind, odd refs, a study waiting or not, the
#     turn owed, loose cards kept already); both Python processes cancel a job of a part first, so their workspace hooks
#     (card_emitted) are loaded;
#   - the execution fence's mirror in Redis (the holder's fingerprint, another value, none), the stream's operation keys
#     (the closing already announced or not), the repair review's parks (open, closed, several) and the outbox rows the
#     run already has (none, one not yet announced with a payload in any shape, one announced, more than the four a
#     delivery takes), and now and then a dispatch landing while the cancel waits for the row (the payload gains a
#     session id: a job of a part, handed to Python, a count Rust made given back);
# and a `CancelIn` body (none, empty, a reason with every kind of whitespace and length or a NUL, a valid body past
# 1 MiB, bodies pydantic refuses or Python's to judge), with credentials. The same request is asked of the Python API alone and of the Rust front door,
# OPUS=<share> (default 0.2): that share of the runs are runs of a part Opus owns (by its row, or by the run on a row
# that reads a kept route) with messages left - typed, told, with pictures, empty, odd shapes; from the slots or a stored
# record - whose follow-up asks Opus (engineer_chat.ask -> _ask_unasked), with the conversation's records the turn reads
# seeded at random (the plan's record, the latest view and its slot, the plan, the question asked last and its answer,
# the list of turns nobody typed - none, a few, 199, 200, 260, odd entries, not a list, cut - and an early marker), and
# now and then the talk task refused (the broker's queue key holding a value of another type: kombu's publish raises,
# Opus is asked twice, then told plainly) or the talk line refused (its key of another type: no place taken, the task
# still sent). Then the talk task as kombu left it on the broker's queue (the envelope with its random ids blanked, its
# body decoded), the talk line, and the talk line's RPUSH/EXPIRE commands, in order, are compared too.
# the run put back between the two: status and body must be the same bytes, and so must what each side leaves - the
# job's row (times as set or not, changed or not), the parks, the outbox rows (the record's `finalized_at` aside), the
# job's event log and keys in Redis (the closing's `ts` aside), the part's ledger rows (ids, `ended_at` and the build's
# seconds aside: each side cancels at its own moment), the conversation's messages, run and whether it was written, and
# the part's studies, their rounds and every object under studies/st_check_ (the lead's state), every object kept
# under the part in the store (the card,
# the record, the slots, the claims and the run's over and settled marks; times and fresh keys aside) and under the
# run's jobs/ folder (the light grid and the spreads, byte for byte, and their content types), and the
# commands that reached Redis for the run: the fence revoke, the closing's emit, the card's push on the part's chat
# channel and the Celery revoke broadcast on the pidbox fanout channel (its message decoded;
# fresh ids, times and the Lamport clock aside), and how many times the request was counted (rate-limit INCRs less
# the DECRs that gave a count back). The tally says how many Rust answered itself.
# Needs the recording stack up and rust/app built (target/debug/run_api, or RUN_API=<binary>). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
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
# each server in a process group of its own (run_api.sh starts Python as a child): the trap ends the whole group
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/cn-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/cn-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill -TERM -- -$PY -$RS 2>/dev/null || true; sleep 1; kill -KILL -- -$PY -$RS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"

PYTHONPATH="$ROOT/src" "$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, gzip, hashlib, io, json, os, random, re, shutil, sys, tarfile, threading, time, urllib.error, urllib.request, uuid
import numpy as np
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio
from meshpipeline.contracts.event_stream import fence_fingerprint

STORE = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False,
              region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
WORKSPACES = os.path.join(os.environ["ROOT"], os.path.expanduser(os.environ.get("WORKSPACE_BASE", "./workspaces")))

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
    for key, pool in (("mesh_engine", ENGINES), ("engine", ENGINES),
                      ("purpose", ["cfd", "fea", "", None, 3, "internal_cfd", "external_cfd", "structural"]),
                      ("dimensionality", ["3d", "2d", "", None]), ("approved_snapshot_id", ["snap-1a2b", "", None, 42]),
                      ("job_id", ["0c4ce000-0000-4000-8000-000000000001"]), ("owner_id", ["recorder-user"]),
                      ("run_owner", ["opus", "kept", "opus"]),
                      ("route_handoff", [{"mesh_as": "solid", "by": "opus"}, {"mesh_as": "shell", "by": "opus"}])):
        if r.random() < 0.5:
            p[key] = r.choice(pool)
    if r.random() < 0.6:
        # a run of a part: its follow-up and the workspace's hooks (a part id Rust does not take is Python's)
        p["session_id"] = r.choice([SID] * 8 + ["5", 5, True, SID.upper()])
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
        "part": a_part(job),
    } | (focused(job) if r.random() < 0.3 else {}) | more_focused(job) | (focused_opus(job) if r.random() < OPUS else {})


def more_focused(job):
    """Now and then a run whose leftovers come from a stored engineer record (restore), whose messages carry pictures, or
    whose new card replaces a waiting one."""
    roll = r.random()
    if roll < 0.22:
        return focused_record(job)
    if roll < 0.34:
        return focused_replace(job)
    if roll < 0.42:
        return focused_pictures(job)
    return {}


def focused(job):
    """A run of a part on a kept route with messages left to take up and no engineer record: the follow-up claims them,
    puts them on the card and keeps the line in the chat (or, on Opus's part, asks Opus: focused_opus)."""
    part = a_part(job)
    slots = [{"id": f"n{20 + i}", "time": 1766300300.0 + i,
              "words": r.choice(["make the ribs 2 mm", "finer at the boss", "  keep the holes round ", "why so slow?"]),
              **({"about": "question"} if r.random() < 0.1 else {}), **({"told": True} if r.random() < 0.1 else {})}
             for i in range(r.choice([1, 1, 2, 3]))]
    part.update({"record": None, "slots": slots, "row": r.random() < 0.9,
                 "claims": {n["id"]: job for n in slots if r.random() < 0.1}})
    part["session"]["owner"] = r.choice(["recorder-user"] * 9 + ["someone-else"])
    if r.random() < 0.85:
        part["card"] = r.choice([None, part["card"]])
    payload = {"session_id": SID, "purpose": r.choice(["shell", "structural", "conjugate_heat_transfer", "cfd"]),
               "dimensionality": r.choice(["2d", "2d", "3d"])}
    if r.random() < 0.2:
        payload["run_owner"] = r.choice(["opus", "kept"])
    return {"payload": payload, "part": part, "status": r.choice(["running", "pending", "queued"]),
            "owner": "recorder-user"}


PICTURE_NAMES = [["p.png"], ["p.png", "q.png"], "pq", {"p.png": 1}, 5, True, [], None, ["", "a/"], [".."], [["x"]],
                 ["p.png", 1.5]]


def an_answer():
    return r.choice([
        {"id": "x", "answer": "noted", "about": "change", "chat": [{"role": "assistant", "content": "noted",
                                                                    "time": 1766300300.5}], "pictures": []},
        {"answer": "ok", "pictures": r.choice(PICTURE_NAMES)}, {"answer": "", "about": "question", "chat": []},
        {"answer": {"a": 1}, "about": 5, "pictures": ["p.png", "r.png"]}, "text", b"{cut"])


def focused_pictures(job):
    """focused, its slots' messages and answers carrying pictures (some kept in the store)."""
    got = focused(job)
    part = got["part"]
    for n in part["slots"]:
        if r.random() < 0.7:
            n["pictures"] = r.choice(PICTURE_NAMES)
    part["answers"] = {n["id"]: an_answer() for n in part["slots"] if r.random() < 0.6}
    part["kept_pictures"] = [f"midrun/pictures/{n['id']}/{name}" for n in part["slots"] for name in ("p.png", "q.png")
                             if r.random() < 0.4]
    return got


OPUS = float(os.environ.get("OPUS", "0.2"))
SOURCE_IDS = [f"0a90e000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3)]
STAGE_RECORDS = [None, {}, {"analysis": "fea", "flow": "", "said": "a bracket under load"},
                 {"analysis": "external_cfd", "flow": "external", "said": "air over it"},
                 {"analysis": "internal_cfd", "flow": "internal", "said": "water through it"}, {"flow": "external"}]
TURN_WORDS = ["Mesh this bracket for a static load, 2 mm near the holes", "make it finer near the fillet", "yes",
              "W\u00e4rmetauscher bitte feiner vernetzen \u2713", "it\"s fine", "line one\nline two"]


def hexkey():
    return f"{r.getrandbits(128):032x}"


def opus_objects():
    """The records an Opus turn reads (under sessions/<SID>/), seeded at random: {name: value or bytes}."""
    few, objs, now = r.choice, {}, 1766300600.0
    rec = few(STAGE_RECORDS[2:4] * 4 + STAGE_RECORDS)
    if rec is not None:
        objs["geometry_check/opus_stage.json"] = rec
    if r.random() < 0.3:
        objs["geometry_check/confirmed.json"] = {"fea_mesh_as": few(["solid"] * 4 + ["shell", None])}
    if r.random() < 0.6:
        last, status = hexkey(), few(["done", "done", "failed", "stopped", "queued", "thinking"])
        objs["engineer/owed.json"] = few([{"key": last, "since": now - few([2, 40, 900]),
                                          "asked": [hexkey() for _ in range(few([0, 2, 70]))] + [last]}] * 8
                                         + [[1], b"{cut", {"key": 5}])
        if r.random() < 0.85:
            objs[f"engineer/reply/{last}.json"] = {"key": last, "status": status, "since": now - 50,
                                                   **({"reply": "Here is the plan.", "plan": "2 mm tets", "card": True,
                                                       "ended": now - 10} if status == "done" else {})}
        if r.random() < 0.4:
            objs["engineer/plan.json"] = {"key": last, "plan": "2 mm tets", "card": True, "proceed": True, "at": now - 9}
        if r.random() < 0.6:
            objs[f"engineer/extras/turn-{last}.json"] = {"asked": {"q": "Which face is fixed?"} if r.random() < 0.7
                                                         else None, "steps": ["Read the part"]}
        if r.random() < 0.2:
            objs[f"engineer/extras/answer-{last}.json"] = {"answer": "the base"}
    roll = r.random()
    if roll < 0.55:
        keys = [hexkey() for _ in range(few([0, 1, 3, 3, 199, 200, 260]))]
        if r.random() < 0.15:
            keys.insert(r.randint(0, len(keys)), few([5, None, "", {"a": 1}, 10 ** 25, "k_7f3", "\u00e9t\u00e9"]))
        objs["engineer/extras/unasked.json"] = keys
        for k_ in keys[-3:]:
            if isinstance(k_, str) and k_ and r.random() < 0.5:
                objs[f"engineer/extras/unasked-{k_}.json"] = {"kind": "part read", "at": now - 30,
                                                              "status": few(["done", "queued"]), "ended": now - 5}
    elif roll < 0.65:
        objs["engineer/extras/unasked.json"] = few(["not a list", {"a": 1}, b"[cut", 5, None])
    if r.random() < 0.3:
        objs["engineer/early.json"] = {"route": few(["plan", "fea", "cfd"]), "at": now - 100}
    return objs


def focused_opus(job):
    """focused (or with pictures, or from a stored record) on a part Opus owns - by its row, or by the run when the row
    reads a kept route - with messages left: the follow-up claims them and asks Opus about them, or tells the user
    plainly when the talk task is refused twice."""
    got = r.choice([focused, focused, focused_pictures, focused_record])(job)
    part, se, few = got["part"], got["part"]["session"], r.choice
    part["row"] = r.random() < 0.95
    if r.random() < 0.7:
        # Opus's by its row: a solid or a 3D flow from CAD or a triangle file, at the plan step or before it
        se.update(purpose=few(["structural"] * 3 + ["external_cfd", "internal_cfd", None]),
                  dimensionality=few(["3D"] * 5 + [None]))
        if r.random() < 0.3:
            got["payload"]["run_owner"] = few(["opus", "kept"])
    else:
        # a row that reads a kept route (a shell, a 2D case, no upload), on a run recorded as Opus's (or not)
        se.update(purpose=few(["shell", "structural"]), dimensionality=few(["2D", "3D"]))
        got["payload"]["run_owner"] = few(["opus"] * 4 + ["kept"])
    se.update(source_id=few(SOURCE_IDS * 4 + [None]), input_kind=few([None, "solid", "body-surface"]),
              intake_gate=few([None, {}, {"approval": {"status": "awaiting_confirmation",
                                                       "payload": {"mesh_engine": "gmsh", "purpose": "structural"},
                                                       "expires_at": 4e9}},
                               {"approval": {"status": "awaiting_confirmation"}}]),
              intake_patches=few([None, [], [{"name": "Bolt holes", "type": "fixed"}, {"name": "Top", "role": "load"}],
                                  [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}]]),
              owner=few(["recorder-user"] * 9 + ["someone-else"]),
              messages=json.dumps([{"role": few(["user", "assistant"]), "content": few(TURN_WORDS)}
                                   for _ in range(few([0, 1, 3]))]) if r.random() < 0.95 else '{"not": "a list"}')
    part["objects"] = opus_objects()
    part["talk"] = few(["ok"] * 6 + ["refused", "refused", "line"])
    part["opus"] = True
    return got


def focused_replace(job):
    """focused, with a waiting card in front that the new change card replaces (or one it cannot)."""
    got = focused(job)
    card = json.loads(json.dumps(CARD))
    card.update({"kind": r.choice(["study", "study", "family", "version", "change", "plan", "build", "nope", 5]),
                 "ref": r.choice(["st_check_1", "st_check_1", 5, [1, 2], 1.5, None, True, job, {"a": 1}]),
                 "state": r.choice(["waiting"] * 5 + ["approved", "withdrawn"]),
                 "title": r.choice(["Study · Base size", "Family · three sizes", "", None, 5])})
    got["part"]["card"] = card
    got["part"]["study"] = r.choice([None] * 7 + ["waiting_proceed", "running"])
    if r.random() < 0.5:
        got["part"]["owed"] = r.choice([{"key": "k_7f3", "status": "queued"}, {"key": "k_8a1", "status": "done"}])
    if r.random() < 0.3:
        got["part"]["loose"] = r.choice([[{"card": {"kind": "plot", "ref": None, "title": "Spread"}, "at": 1766300000.5,
                                           "anchor": {"key": "", "running": False}}], "not a list", b"{cut"])
    return got


def a_record(job):
    """An engineer record as engineer/record.pack stores it (its files, before packing), the slots after the ones it
    emptied, their answers and pictures."""
    few = r.choice
    notes = []
    for i in range(few([0, 1, 2, 3])):
        n = {"id": few([f"n{30 + i}", f"n{30 + i}", 30 + i]), "time": 1766300400.0 + i,
             "words": few(["make the ribs 2 mm", "finer at the boss", "why so slow?", "", "  ", None]),
             "picks": None, "pictures": few([[], ["p.png"]]), "answer": few(["", "noted"]),
             "about": few(["", "change", "change", "question", None])}
        if r.random() < 0.25:
            n["taken"] = True
        if r.random() < 0.1:
            n["told"] = True
        notes.append(n)
    if r.random() < 0.04:
        notes = few(["m", [5], {"a": 1}])
    clean = few([0, 0, 1, 2])
    s = {"chat": few([[], [{"role": "user", "content": "mesh it", "time": 1766300100.5}], [{"role": "user", "time": "soon"}],
                      ["x"], [{"time": "nan"}, {"time": 3}], [{"time": [1]}], "chat"]),
         "said": few([[], ["mesh it"], ["mesh it"], "said"]), "midrun": notes,
         "midrun_slot_clean": few([clean] * 8 + ["x", None, "1", -1]),
         "midrun_slot_next": few([clean, clean + 1, None, "n"]), "midrun_merged": few([[], [], ["n40"], [["x"]], "n4"]),
         "builds": few([{}, {}, {"1": {"mesh_path": "/w/0c4/builds/1/mesh.vtu", "facts_path": "/w/0c4/builds/1/mesh_facts.json",
                                       "arrays_path": None}}, [1], {"1": 5}, None])}
    if r.random() < 0.05:
        s = few([[1], "text", None])
    files = {"session.json": json.dumps(s).encode(), "builds/1/mesh_facts.json": b'{"cells": 9}',
             "pictures/p.png": b"\x89PNG" + bytes(r.randint(10, 600))}
    odd = r.random()
    if odd < 0.05:
        del files["session.json"]
    elif odd < 0.09:
        files["session.json"] = files["session.json"][:-4]
    elif odd < 0.11:
        files["session.json"] = b"\xef\xbb\xbf" + files["session.json"]
    elif odd < 0.13:
        files["session.json"] = json.dumps(s).encode().replace(b"[]", b"[1e999]", 1)
    slots = [{"id": f"t{i}", "taken": True} for i in range(clean)]
    for i in range(few([0, 0, 1, 2, 3])):
        n = {"id": few([f"n{40 + i}", f"n{40 + i}", f"n{30 + i}"]), "time": 1766300500.0 + i,
             "words": few(["use 2 mm on the ribs", "finer at the boss", "why so slow?", ""]),
             "chat": few([[{"role": "user", "content": "x", "time": 1766300500.25}], [], None, "c"])}
        if r.random() < 0.1:
            n["taken"] = True
        if r.random() < 0.1:
            n["told"] = True
        if r.random() < 0.4:
            n["pictures"] = few(PICTURE_NAMES)
        slots.append(n if r.random() < 0.96 else few(["note", 5]))
    if r.random() < 0.03:
        slots.append(b"{cut")
    if "session.json" in files and isinstance(s, dict) and isinstance(s.get("builds"), dict) and s["builds"] \
            and r.random() < 0.1:
        files["session.json"] = files["session.json"].replace(b"/w/0c4/builds/1/mesh.vtu", b"/w/builds/../../../../root/f")
    return {"files": files, "how": few(["pack"] * 6 + ["plain", "dir", "cut", "setuid", "long", "badnumber"]), "slots": slots,
            "answers": {str(n.get("id")): an_answer() for n in slots[clean:] if isinstance(n, dict) and r.random() < 0.4},
            "kept_pictures": [f"midrun/pictures/{n.get('id')}/{name}" for n in slots[clean:] if isinstance(n, dict)
                              for name in ("p.png", "q.png") if r.random() < 0.4]}


def focused_record(job):
    """focused, its leftovers coming from a stored engineer record (restore takes the slots it has not read in)."""
    got = focused(job)
    part = got["part"]
    rec = a_record(job)
    part.update({"record": "packed", "packed": rec, "slots": rec["slots"], "answers": rec["answers"],
                 "kept_pictures": rec["kept_pictures"]})
    kept = json.loads(rec["files"]["session.json"]).get("midrun") if _readable(rec) else []
    ids = {str(n.get("id")) for n in rec["slots"] + kept if isinstance(n, dict)}
    part["claims"] = {i: r.choice([job, "0c4ce000-0000-4000-8000-0000000000bb"]) for i in ids if r.random() < 0.15}
    return got


def _readable(rec):
    try:
        got = json.loads(rec["files"].get("session.json") or b"null")
    except ValueError:
        return False
    return isinstance(got, dict) and isinstance(got.get("midrun"), list)


WORDS = ["make the fillet at the boss finer", "use 2 mm on the ribs", "", "   ", "\u3000\t", None, 5, "why is it slow?"]
FACTS = [{}, {"cells": 120000, "seconds": 41.5}, {"cells": 3400000, "worst_shape": 0.23, "note": "kept", "bad": [1]},
         {"base_size_mm": 2.5, "layers": 3}, "not a dict"]
SPECS = [[], [{"name": "Cells", "field": "cells", "op": "<=", "limit": 200000}],
         [{"field": "worst_shape", "op": ">=", "limit": 0.2}, {"field": "nope", "op": "~", "limit": 1}],
         [{"field": "cells", "op": "<=", "limit": 1e12, "measure": 5}], [{"field": "layers", "op": "==", "limit": True}],
         [{"name": "Build time", "field": "seconds", "op": "<=", "limit": 1e12}]]
CARD = {"id": "c_3f9a1b2c4d5e", "revision": 3, "kind": "plan", "ref": None, "title": "Single mesh",
        "rows": [["Mesh", "tet volume mesh, second order"], ["Mesher", "gmsh"]], "finger": "0a1b2c3d4e5f60718293",
        "state": "approved", "at": 1766300000.5, "turn": "k_7f3", "data": {},
        "repair": {"choice": "direct", "why": "", "by": ""}, "last_plan": "e3b0c44298fc1c149afb",
        "approved_at": 1766300100.25, "pressed_at": 1766300090.0}


def a_note(i):
    n = {"id": r.choice([f"n{i}", f"n{i}", f"n{i}", i, None, True, f"nü {i}", f"n%2B+{i}", f"a/{i}"]),
         "time": 1766300200.0 + i, "words": r.choice(WORDS)}
    if r.random() < 0.15:
        n["told"] = True
    if r.random() < 0.3:
        n["taken"] = r.choice([True, 1, False, ""])
    if r.random() < 0.3:
        n["about"] = r.choice(["question", "change", ""])
    return n if r.random() < 0.97 else r.choice([["not", "a", "note"], "note"])


# check lists whose items are no dicts: dict(c) raises on one (Hexera's defaults then), or makes dicts of pairs (Python's)
ODD_CHECKS = [[5], "text", [{"field": "cells", "op": "<=", "limit": 9}, ["pairs"]], [None], [True], [1.5], ["ab"],
              [""], [{"field": "cells", "op": "<=", "limit": 9}, "x"], [[["field", "cells"], ["op", "<="], ["limit", 9]]],
              [["fi", "op"]], [[[[1], 2]]], [[["a", 1, 2]]], [{"a": 1, "b": 2}, [{"a": 1, "b": 2}]], {"a": 1}, {"": 1}, 5,
              True, 1.5, {}, "", 0, [[]], [{}], [[None]], [["ab", "cd"]]]

g = np.random.default_rng(int(os.environ.get("SEED", "41")))
SUMMARY = ["size_min_mm", "size_median_mm", "size_max_mm", "first_layer_mm", "y_plus_est_max", "layer_cover_pct",
           "cad_gap_max_mm", "cells_across_min", "cells", "note"]
METRICS = ["scaled_jacobian", "non_ortho", "skewness", "size", "min_angle", "layers", "y_plus_est", "first_layer_mm"]


def packed(v):
    return base64.b64encode(np.asarray(v, dtype="<f4").tobytes()).decode()


def view():
    """A stored view as the worker writes it (render/surface_extras, face_quality), now and then odd."""
    few = r.choice
    s = {"kind": few(["polymesh", "stl", "fea"]), "mesh_units": few(["m", "mm", None]), "place_index": {"a": 1}}
    names = r.sample(["inlet", "outlet", "wall_1", "wall_2", "body", "ground", "é ü"], r.randint(0, 5))
    s["patches"] = [{"name": n, "type": few(["wall", "inlet", "patch", None]),
                     few(["face_count", "tri_count"]): r.randint(0, 900)} for n in names]
    if r.random() < 0.9:
        s["quality_fields"] = {
            "metrics": {k: {"limit": few([None, 4, 65.0]), "low": few([True, False])}
                        for k in r.sample(METRICS, r.randint(0, 5))},
            "patches": {n: {"count": 4, **{k + "_b64": packed(np.abs(g.normal(few([1, 1e-4, 40]), .5, r.randint(1, 60))))
                                          for k in r.sample(METRICS, r.randint(0, 4))}} for n in names}}
        if r.random() < 0.85:
            s["quality_fields"]["summary"] = {k: few([round(r.uniform(0.01, 90), 3), r.randint(1, 900), 0, float("nan"),
                                                      float("inf"), None, "2.5", True, 10 ** 25, 10 ** 400, 1e25])
                                              for k in r.sample(SUMMARY, r.randint(0, 8))}
        elif r.random() < 0.3:
            s["quality_fields"]["summary"] = few([[], "s", 5, None])
    if r.random() < 0.05:
        s[few(["patches", "quality_fields"])] = few([None, 5, "ab", [], {}, [1, None]])
    return s


BIG = None


def big():
    """A wavy sheet of 304,200 triangles in two patches: past the light grid's cap (thinned)."""
    global BIG
    if BIG is None:
        n = 390
        x, y = np.meshgrid(np.linspace(0, 1, n + 1), np.linspace(0, 1, n + 1))
        pts = np.stack([x, y, .1 * np.sin(9 * x) * np.cos(7 * y)], axis=-1).reshape(-1, 3)
        i = (np.arange(n)[:, None] * (n + 1) + np.arange(n)).reshape(-1)
        tris = np.concatenate([np.stack([i, i + 1, i + n + 2], 1), np.stack([i, i + n + 2, i + n + 1], 1)])
        patches, rows = [], {}
        for k, part in enumerate(np.array_split(tris, 2)):
            recs = np.concatenate([np.full((len(part), 1), 3), part], 1).astype("<u4")
            patches.append({"name": f"wall_{k}", "type": "wall", "face_count": len(part), "points_b64": packed(pts),
                            "polys_b64": base64.b64encode(recs.tobytes()).decode()})
            rows[f"wall_{k}"] = {"count": len(part), "size_b64": packed(g.lognormal(-5, .4, len(part)))}
        BIG = json.dumps({"engine": "gmsh", "surface": {
            "kind": "polymesh", "mesh_units": "m", "patches": patches,
            "quality_fields": {"metrics": {"size": {}}, "patches": rows, "summary": {"size_max_mm": 1.25}}}}).encode()
    return BIG


def a_viewer():
    """The run's viewer payload (bytes), how many rows name it, and what is kept beside it already."""
    roll = r.random()
    if roll < 0.04:
        raw = big()
    elif roll < 0.75:
        raw = json.dumps({"engine": "gmsh", "surface": view()}).encode()
    else:
        raw = json.dumps(r.choice([{"engine": "gmsh"}, {"surface": None}, [1, 2], {"surface": "text"}, {"surface": {}},
                                   {"surface": [1]}])).encode()
    if r.random() < 0.04:
        raw = raw[:-3]
    return {"raw": raw,
            # (a long text Held leaves where it is but json.loads refuses: kept, then raising in stored_grid_at)
            "grid": r.choice([None] * 6 + [b'{"patches": [], "grid": {"thinned": false, "faces": 0}}', b"{not json",
                                           b'{"patches": null}', b"[1]",
                                           b'{"patches": [], "x": "' + b"A" * 5000 + b'\\q"}']),
            # (a BOM: json.loads of bytes reads it; Rust leaves such a cancel to Python)
            "spreads": r.choice([None] * 6 + [b'{"v": 1, "default": null, "measures": [], "note": "kept"}',
                                              b'{"v": 2, "default": null, "measures": [], "note": "old"}',
                                              b'{"v": 1.0, "default": null, "measures": []}', b"{not json",
                                              b'\xef\xbb\xbf{"v": 1, "default": null, "measures": [], "note": "bom"}'])}


def an_engineer():
    few = r.choice
    if r.random() < 0.06:
        return few([[1, 2], "engineer", None, 5])
    e = {"engine": few(["gmsh", "snappy", "", None, 5, "netgen-" + "x" * 40, ["gmsh"], "\ud800gmsh", 10 ** 21]),
         "flow": few([True, False, 0, "yes", None]), "delivered": few(["t2", "t1", "", None]),
         "tries": few([[{"id": "t1", "why": "did not build"}, {"id": "t2"}, {"id": ""}, 5], [], None, "t1"]),
         "numbers": {"elements": r.randint(1000, 900000), "nodes": r.randint(100, 90000),
                     "quality": {"min": round(r.uniform(0, 1), 3), "inverted": few([0, 2])}},
         "speed": {"mesher": few(["hxt", "delaunay", ""]), "threads": few([1, 4, None]), "mesh_seconds": 12.5}}
    if r.random() < 0.3:
        e["controls"] = [{"op": "size", "value": 2.5, "where": "all"}, {"op": "growth", "value": 1.2}]
    return e


LOG_KEYS = ["measuring", "planning", "sizing", "surface", "volume", "optimising", "quality_pass", "curving", "writing",
            "comparison", "refill", "delivering", "pass", "boundary_layers"]


def a_log(t0):
    """A run's step log as engines/fea_times.log writes it (bytes), now and then odd."""
    few, t, rows = r.choice, t0, []
    for _ in range(r.choice([1, 2, 5, 9, 14]) if r.random() > 0.04 else 70):
        if r.random() < 0.15:
            rows.append({"key": "detail", few(["fill", "improving"]): few([
                {"algorithm": "hxt", "threads": 8}, [{"stage": "optimising", "seconds": 2.5, "changed": "40 swapped"}],
                None, []]), "at": round(t, 2)})
            continue
        t += few([0.0, r.uniform(0, 3), r.uniform(3, 300)])
        rows.append({"key": few(LOG_KEYS), **({"label": "step"} if r.random() < 0.5 else {}), "at": round(t, 2)})
    lines = [json.dumps(x) for x in rows]
    odd = r.random()
    if odd < 0.06:
        lines.insert(r.randint(0, len(lines)), few(['{"key": "volume", "at"', "", "not json", '{"key": "x"}']))
    elif odd < 0.09:
        lines.insert(r.randint(0, len(lines)), few(['{"key": "volume", "at": "soon"}', '{"key": "surface", "at": null}',
                                                    '{"at": 5}']))   # sums that raise
    elif odd < 0.11:
        lines.insert(r.randint(0, len(lines)), '{"key": "volume", "at": NaN}')
    elif odd < 0.12:
        lines.insert(0, '{"key": "volume", "at": 1e308}')
        lines.append('{"key": "delivering", "at": -1e308}')
    elif odd < 0.13:
        lines.append('{"key": "deep", "at": 1, "x": ' + "[" * 300 + "]" * 300 + "}")
    raw = few(["\n", "\n", "\r\n", "\r", "\u2028"]).join(lines) + few(["\n", ""])
    raw = raw.encode()
    if r.random() < 0.04:
        raw = b"\xef\xbb\xbf" + raw
    elif r.random() < 0.04:
        raw = raw + b"\xff\xfe"
    return raw


def a_workspace():
    """The run's workspace files: (relative path, bytes or 'link', mtime ns)."""
    few = r.choice
    files, t = [], 1766300000_000000000
    dirs = few([[""], [""], ["attempt_1/", "attempt_2/"], ["", "attempt_1/"], ["a/b/"]])
    for d in dirs:
        t += r.randint(1, 10 ** 9)
        if r.random() < 0.8:
            files.append((d + "engineer_build.json", json.dumps(an_engineer()).encode(), t))
        if r.random() < 0.6:
            stages = [{"key": k, "name": k, "seconds": few([round(r.uniform(0, 60), 1), "3", None, -1])}
                      for k in r.sample(["measuring", "planning", "surface", "volume", "optimising", "writing",
                                         "delivering", "refill", "machine", "nope"], r.randint(0, 6))]
            body = few([{"rule": "RUN-11", "total_s": 40.2, "passes": 1, "stages": stages + few([[], [5]])},
                        {"rule": "RUN-11", "stages": stages}, None, [], {"stages": "x"}, {"stages": None}])
            files.append((d + "fea_times.json", json.dumps(body).encode(), t + 1))
        if r.random() < 0.35:
            files.append((d + "fea_stage_log.jsonl", a_log(t / 1e9), t + 2))
        if r.random() < 0.7:
            q = few([{"cells": r.randint(100, 90000), "max_non_ortho": 65.2, "max_skewness": 3.1}, {"cells": "many"},
                     "text", [1], None, {"max_non_ortho": float("nan")}])
            files.append((d + "mesh_quality.json", json.dumps(q).encode(), t + 3))
    odd = r.random()
    if odd < 0.05 and files:
        p, raw, at = files[0]
        files[0] = (p, raw[:-2], at)
    elif odd < 0.08 and files:
        p, raw, at = files[-1]
        files[-1] = (p, b"\xef\xbb\xbf" + raw, at)
    elif odd < 0.11 and files:
        p, raw, at = files[0]
        files.append(("again/" + p.split("/")[-1], raw, at))   # two of one name at one time: Python's
    elif odd < 0.13:
        files.append(("mesh_quality.json", "link", t))
    elif odd < 0.15 and files:
        p, raw, at = files[0]
        files[0] = (p, b"\xff\xfe" + raw, at)
    return files


def a_part(job):
    """What the part holds when the run is a run of a part (seeded only then)."""
    notes = [a_note(i) for i in range(r.choice([0, 0, 0, 1, 2, 3]))]
    slots = [a_note(10 + i) for i in range(r.choice([0, 0, 1, 1, 2, 3]))]
    answers = {str(n.get("id")): r.choice([
        {"answer": "noted", "about": "change", "chat": [{"role": "assistant", "content": "noted", "time": 1766300300.5}],
         "pictures": []},
        {"answer": "", "about": "question", "chat": []}, {"answer": "ok", "pictures": ["a.png"]}, "text", b"{cut"])
        for n in slots if isinstance(n, dict) and r.random() < 0.3}
    ids = {str(n.get("id")) for n in notes + slots if isinstance(n, dict)}
    card = None
    roll = r.random()
    if roll < 0.75:
        card = json.loads(json.dumps(CARD))
        card["started"] = {"job_id": job if r.random() < 0.8 else "0c4ce000-0000-4000-8000-0000000000aa"}
        if r.random() < 0.7:
            card["repair_next"] = r.choice(["the wall at the boss is too thin to mesh", "", 5, "  fix_wall  "])
        if r.random() < 0.15:
            card["state"] = r.choice(["waiting", "starting"])
        if r.random() < 0.1:
            card["repair"] = {"choice": "repair", "why": "asked", "by": "user"}
        if r.random() < 0.05:
            card["kind"] = "study"
        if r.random() < 0.12:
            # a change card this run's end put up already (put_same / put_refresh), or one taken back
            card.update({"kind": "change", "ref": job, "state": r.choice(["waiting", "withdrawn"]),
                         "title": "Change · the last run, again"})
    return {
        "row": r.random() < 0.85,
        "builds": [(n, r.choice([job, None, "other"]), r.choice([True, False, False]), r.choice(FACTS),
                    r.choice([[], [{"name": "Cells (study limit)", "field": "cells", "op": "<=", "limit": 500000,
                                    "value": 1, "result": "passed", "measure": None}]]))
                   for n in range(1, r.choice([1, 1, 2, 2, 3]))],
        "checks": r.choice(SPECS * 2 + [None, None] + ODD_CHECKS),
        "viewer": a_viewer() if r.random() < 0.4 else None, "workspace": a_workspace() if r.random() < 0.3 else None,
        "card": card, "card_cut": r.random() < 0.04,
        "record": r.choice([None, None, "record", "record", "cut"]) if notes or r.random() < 0.3 else None,
        "notes": notes, "slots": slots, "answers": answers,
        "session": {"source": r.random() < 0.4, "purpose": r.choice(["structural", "cfd", "shell", None]),
                    "dimensionality": r.choice(["3d", "2d", None]),
                    "owner": r.choice(["recorder-user"] * 6 + ["someone-else"]),
                    "messages": r.choice(["[]"] * 4 + ['[{"role": "user", "content": "mesh the bracket"}, '
                                                       '{"role": "assistant", "content": "Use cfMesh? No: done."}]',
                                                       'null', '{"not": "a list"}'])},
        "study": r.choice([None] * 6 + ["waiting_proceed", "running", "ended"]),
        # (the study's kind, the lead's state, a round of it: what a waiting study's stop - `_retire` - reads)
        "study_kind": r.choice(["study", "study", "family"]),
        "study_lead": r.choice([None, None, {"session_id": SID}, {"session_id": SID, "closed": True, "woken": [1]},
                                {"session_id": SID, "replaced": True}, {"kind": "study"}, "cut"]),
        "study_round": r.choice([None] * 5 + ["waiting", "sent", "stale", "done"]),
        "study_ledger": r.random() < 0.7,
        "claims": {i: r.choice([job, "0c4ce000-0000-4000-8000-0000000000bb"]) for i in ids if r.random() < 0.8},
        "marks": r.random() < 0.1,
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


def engineer(name=""):
    return f"sessions/{SID}/engineer/{name}"


def put(key, raw):
    raw = raw if isinstance(raw, bytes) else json.dumps(raw).encode()
    STORE.put_object(BUCKET, key, io.BytesIO(raw), len(raw))


def record_of(notes, cut):
    """The engineer record as engineer/record.pack stores it: a tar.gz holding session.json (and a picture)."""
    buf = io.BytesIO()
    with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
        for name, body in (("session.json", json.dumps({"chat": [], "said": [], "midrun": notes,
                                                         "midrun_slot_next": 0}).encode()),
                           ("pictures/a.png", b"\x89PNG" + bytes(600))):
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
    raw = buf.getvalue()
    return raw[: len(raw) // 2] if cut else raw


def packed_record(rec):
    """The record's bytes (made once for both sides: pack stamps times): engineer/record.pack of its files, or written by
    hand in other shapes."""
    if "raw" not in rec:
        rec["raw"] = _packed(rec)
    return rec["raw"]


def _packed(rec):
    from meshpipeline.engineer.record import pack
    import tempfile
    files, how = rec["files"], rec["how"]
    with tempfile.TemporaryDirectory() as tmp:
        if how in ("pack", "cut", "long"):
            folder = os.path.join(tmp, "rec")
            for name, body in files.items():
                path = os.path.join(folder, name)
                os.makedirs(os.path.dirname(path), exist_ok=True)
                with open(path, "wb") as f:
                    f.write(body)
            if how == "long":
                deep = os.path.join(folder, "builds", "b" * 120, "mesh_facts.json")
                os.makedirs(os.path.dirname(deep), exist_ok=True)
                with open(deep, "wb") as f:
                    f.write(b"{}")
            dest = os.path.join(tmp, "record.tar.gz")
            pack(__import__("pathlib").Path(folder), __import__("pathlib").Path(dest))
            raw = open(dest, "rb").read()
            return raw[: len(raw) * 2 // 3] if how == "cut" else raw
        buf = io.BytesIO()
        with gzip.GzipFile(fileobj=buf, mode="wb", mtime=0) as gz, tarfile.open(fileobj=gz, mode="w") as tar:
            if how == "dir":
                info = tarfile.TarInfo("pictures")
                info.type = tarfile.DIRTYPE
                info.mode = 0o755
                tar.addfile(info)
            for name, body in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(body)
                if how == "setuid":
                    info.mode = 0o4755
                tar.addfile(info, io.BytesIO(body))
        raw = buf.getvalue()
        if how == "badnumber":
            # the last member's mtime spoiled, its checksum made good: tarfile ends the archive there quietly
            data = bytearray(gzip.decompress(raw))
            at, last = 0, 0
            while at + 512 <= len(data) and any(data[at:at + 512]):
                last = at
                size = int(data[at + 124:at + 136].rstrip(b"\0 ") or b"0", 8)
                at += 512 + (size + 511) // 512 * 512
            data[last + 136:last + 148] = b"zzzzzzzzzzz\0"
            data[last + 148:last + 156] = b" " * 8
            data[last + 148:last + 155] = b"%06o\0" % sum(data[last:last + 512])
            raw = gzip.compress(bytes(data), mtime=0)
        return raw


async def apply_part(db, case):
    """The part's rows and files, written only for a run of this part."""
    for o in STORE.list_objects(BUCKET, prefix=f"sessions/{SID}/", recursive=True):
        STORE.remove_object(BUCKET, o.object_name)
    await db.execute("DELETE FROM part_builds WHERE session_id = $1", uuid.UUID(SID))
    await db.execute("DELETE FROM part_check_lists WHERE session_id = $1", uuid.UUID(SID))
    await db.execute("DELETE FROM chat_sessions WHERE id = $1", uuid.UUID(SID))
    await db.execute("DELETE FROM study_rounds WHERE study_id LIKE 'st_check_%'")
    await db.execute("DELETE FROM studies WHERE session_id = $1", uuid.UUID(SID))
    for o in STORE.list_objects(BUCKET, prefix="studies/st_check_", recursive=True):
        STORE.remove_object(BUCKET, o.object_name)
    for d in os.listdir(WORKSPACES) if os.path.isdir(WORKSPACES) else []:
        if d.startswith("0c4ce000-"):
            shutil.rmtree(os.path.join(WORKSPACES, d), ignore_errors=True)
    job, part = case["job"], case["part"]
    if not (isinstance(case["payload"], dict) and case["payload"].get("session_id")):
        return
    if part["row"]:
        se = part["session"]
        await db.execute(
            "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, purpose, "
            "dimensionality, domain, geometry_source_id, input_kind, intake_gate, intake_patches, created_at, updated_at) "
            "VALUES ($1, $3, $2, $4::jsonb, '[]', true, $5, $6, 'bracket', $7, $8, $9::jsonb, $10::jsonb, "
            "'2026-03-01 10:00:00+00', '2026-03-05 10:00:00+00')", uuid.UUID(SID), uuid.UUID(ORG_A),
            se["owner"], se["messages"], se["purpose"], se["dimensionality"],
            uuid.UUID(se["source_id"]) if se.get("source_id") else
            uuid.UUID("0a90e000-0000-4000-8000-000000000001") if se["source"] and "source_id" not in se else None,
            se.get("input_kind"), None if se.get("intake_gate") is None else json.dumps(se["intake_gate"]),
            None if se.get("intake_patches") is None else json.dumps(se["intake_patches"]))
        if part["study"]:
            await db.execute(
                "INSERT INTO studies (id, session_id, owner_id, organization_id, kind, name, status, limits, vary, "
                "worker_mode, plan, budget_builds, used_builds, card_numbers, ended_hook, created_at, updated_at) VALUES "
                "('st_check_1', $1, 'recorder-user', $2, 'study', 'Base size', $3, '{}', '[]', 'as_set', '', 3, 0, '[]', "
                "false, '2026-03-05 10:00:00+00', '2026-03-05 10:00:00+00')", uuid.UUID(SID), uuid.UUID(ORG_A),
                part["study"])
            await db.execute("UPDATE studies SET kind = $1 WHERE id = 'st_check_1'", part.get("study_kind") or "study")
            lead = part.get("study_lead")
            if lead is not None:
                raw = b'{"session_id": ' if lead == "cut" else json.dumps(lead).encode()
                STORE.put_object(BUCKET, "studies/st_check_1/lead.json", io.BytesIO(raw), len(raw),
                                 content_type="application/json")
            rnd = part.get("study_round")
            if rnd:
                w = {"build": 61, "state": "waiting" if rnd in ("waiting", "sent") else "working" if rnd == "stale"
                     else "done", "doing": "Waiting for a place", "step": None, "of": None, "status": None,
                     "numbers": {}, "since": "2026-03-05T09:00:00Z", "dispatched": rnd != "waiting"}
                await db.execute("INSERT INTO study_rounds (id, study_id, n, why, workers, done_hook, created_at, updated_at) "
                                 "VALUES ($1, 'st_check_1', 1, '', $2::jsonb, false, now(), '2026-03-05 10:00:00+00')",
                                 uuid.uuid4(), json.dumps([w]))
                if part.get("study_ledger"):
                    # (the worker's build in the ledger: a cancelled worker's build is recorded as stopped)
                    await db.execute(
                        "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, study_id, round, "
                        "status, engine, started_by, facts, checks, summary, final, created_at, updated_at) VALUES ($1, $2, "
                        "'recorder-user', $3, 61, NULL, 'st_check_1', 1, 'building', 'gmsh', 'opus', '{}'::jsonb, "
                        "'[]'::jsonb, '', false, '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00')",
                        uuid.UUID("0c4b0000-0000-4000-8000-000000000061"), uuid.UUID(SID), uuid.UUID(ORG_A))
        used = set()
        for n, of, final, facts, checks in part["builds"]:
            of = None if of in used else of
            used.add(of)
            await db.execute(
                "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, status, engine, "
                "started_by, facts, checks, summary, final, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, $4, "
                "$5, $6, 'gmsh', 'user', $7::jsonb, $8::jsonb, 'kept line', $9, '2026-03-05 10:00:00+00', "
                "'2026-03-05 10:20:00+00')",
                uuid.UUID(f"0c4b0000-0000-4000-8000-00000000000{n}"), uuid.UUID(SID), uuid.UUID(ORG_A), n,
                uuid.UUID(job) if of == job else uuid.UUID(JOBS[(JOBS.index(job) + n) % 4]) if of else None,
                "passed" if final else "building", json.dumps(facts if isinstance(facts, dict) else {}),
                json.dumps(checks), final)
        if part["checks"] is not None:
            await db.execute(
                "INSERT INTO part_check_lists (session_id, owner_id, organization_id, checks, updated_at) VALUES "
                "($1, 'recorder-user', $2, $3::jsonb, '2026-03-05 10:20:00+00')",
                uuid.UUID(SID), uuid.UUID(ORG_A), json.dumps(part["checks"]))
    if part["viewer"]:
        v = part["viewer"]
        await db.execute(
            "INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, execution_generation, "
            "storage_key, size_bytes, created_at, updated_at) VALUES ($1, $2, 'viewer_data', 'viewer_data', 1, 0, $3, 2, "
            "'2026-03-05 10:10:00+00', '2026-03-05 10:10:00+00')",
            uuid.UUID("0c4aa000-0000-4000-8000-000000000001"), uuid.UUID(job), f"jobs/{job}/viewer.json")
        put(f"jobs/{job}/viewer.json", v["raw"])
        if v["grid"] is not None:
            put(f"jobs/{job}/viewer_grid.json", v["grid"])
        if v["spreads"] is not None:
            put(f"jobs/{job}/viewer_spreads.json", v["spreads"])
    if part["workspace"]:
        root = os.path.join(WORKSPACES, job)
        os.makedirs(root, exist_ok=True)
        for rel, raw, at in part["workspace"]:
            path = os.path.join(root, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            if raw == "link":
                # a link to a file: Python follows it (is_file), Rust leaves such a folder to Python
                target = os.path.join(root, "kept.json")
                with open(target, "w") as f:
                    f.write('{"cells": 12}')
                if os.path.lexists(path):
                    os.remove(path)
                os.symlink(target, path)
                continue
            with open(path, "wb") as f:
                f.write(raw)
            os.utime(path, ns=(at, at))
    if part["card"] is not None:
        raw = json.dumps(part["card"]).encode()
        put(engineer("front_card.json"), raw[:-3] if part["card_cut"] else raw)
    if part["record"] == "packed":
        put(engineer("record.tar.gz"), packed_record(part["packed"]))
    elif part["record"]:
        put(engineer("record.tar.gz"), record_of(part["notes"], part["record"] == "cut"))
    for key in part.get("kept_pictures") or []:
        try:
            put(engineer(key), b"\x89PNG picture")
        except Exception:  # noqa: BLE001 - a name the store refuses is not kept
            pass
    if part.get("owed"):
        put(engineer("owed.json"), part["owed"])
    for name, value in (part.get("objects") or {}).items():
        put(f"sessions/{SID}/{name}", value)
    if part.get("loose") is not None:
        put(engineer("extras/loose.json"), part["loose"])
    for i, note in enumerate(part["slots"]):
        put(engineer(f"midrun/slot/{i:06d}.json"), note)
    for nid, got in part["answers"].items():
        put(engineer(f"midrun/answer/{nid}.json"), got)
    for nid, by in part["claims"].items():
        put(engineer(f"midrun/claim/{nid}.json"), {"id": nid, "by": by, "delivered": False})
    if part["marks"]:
        put(engineer(f"midrun/over/{job}.json"), {"job": job})


async def apply(db, case):
    await db.execute("DELETE FROM artifacts WHERE id::text LIKE '0c4aa000-%'")
    await db.execute("DELETE FROM part_builds WHERE session_id = $1", uuid.UUID(SID))
    await db.execute("DELETE FROM simulation_jobs WHERE id::text LIKE '0c4ce000-%'")
    for o in STORE.list_objects(BUCKET, prefix="jobs/0c4ce000-", recursive=True):
        STORE.remove_object(BUCKET, o.object_name)
    for j in JOBS:
        Q.delete(*job_keys(j))
    # the talk's queue and line: empty, or (the talk refused) a key of another type
    Q.delete(TALK, LINE)
    talk = (case.get("part") or {}).get("talk")
    if talk == "refused":
        Q.set(TALK, "not a list")
    elif talk == "line":
        Q.set(LINE, "not a list")
    job = case["job"]
    if job not in JOBS:
        await apply_part(db, {"job": job, "payload": None, "part": {}})
        return
    for j in JOBS:
        mine = j == job
        c = case if mine else {"status": "succeeded", "org": ORG_A, "owner": "recorder-user",
                               "payload": {"session_id": SID, "mesh_engine": "gmsh"} if (int(j[-1]) + len(job)) % 2 else None,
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
    await apply_part(db, case)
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
CARD_IDS = re.compile(r'\bc_[0-9a-f]{12}\b')
TIMES = re.compile(r'\b1[78][0-9]{8}\.[0-9]+\b|\b1[78][0-9]{8}\b(?=[,}\]])')
HEX = re.compile(r'\b[0-9a-f]{32}\b')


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
    # (a study the cancel's card stops is stamped with its own second: Python's on both sides, a moment apart)
    text = re.sub(r'(\\*"(?:started_at|ended_at)\\*": \\*")[0-9T:.+Z-]+', r"\1<t>", text)
    text = TIMES.sub("<time>", text)
    text = CARD_IDS.sub(lambda m: names.setdefault(m[0], f"<card{len(names)}>"), text)
    return UUIDS.sub(lambda m: names.setdefault(m[0], f"<id{len(names)}>"), text)


TALK, LINE = k("engineer_talk"), k(f"chat:turns:{SID}")


def talk_cmd(c):
    """A command of the talk line (its RPUSH and EXPIRE, with their values), else None. The task's own commands are
    left out: kombu declares the queue once per pooled connection (SADD of the binding, LLEN under MULTI) and forgets it
    when a publish fails, so where a refused publish fails (the LLEN or the LPUSH) depends on the process's history;
    what the publish leaves - the queue's contents - is compared instead (talk_left)."""
    words = c.split(" ")
    if len(words) >= 3 and words[0] in ("RPUSH", "EXPIRE") and words[1] == LINE:
        return " ".join(words[:3])
    return None


def broker(seen, job, keys=None):
    """The run's commands in order (the fence, the event stream, the pidbox broadcast and the talk's), then how many
    times the request was counted: each INCR of a rate-limit bucket, less each DECR that gave a count back."""
    kept = [talk_cmd(c) or c for c in seen
            if (("jobs:" in c or "pidbox" in c or "PUBLISH chat:" in c) and "rl:" not in c) or talk_cmd(c)]
    counted = sum(1 for c in seen if c.startswith("INCR") and "rl:" in c) - sum(
        1 for c in seen if c.startswith("DECR") and "rl:" in c)
    return [hexes(blank(decoded(c), job), keys or {}) for c in kept] + [f"counted {counted}"]


def hexes(text, keys):
    """Each 32-hex key named in the order it was asked (`keys`), any other as <hex>."""
    return HEX.sub(lambda m: keys.get(m[0], "<hex>"), text)


def talk_keys():
    """The turn keys in the order they were asked (the talk line, the tasks queued oldest first, the conversation's list
    of the turns nobody typed) -> their names."""
    order = []
    if Q.type(LINE) == b"list":
        order += [x.decode() for x in Q.lrange(LINE, 0, -1)]
    if Q.type(TALK) == b"list":
        order += re.findall(r"engineer-talk-[0-9a-f-]{36}-([0-9a-f]{32})",
                            " ".join(x.decode() for x in reversed(Q.lrange(TALK, 0, -1))))
    try:
        got = json.loads(STORE.get_object(BUCKET, engineer("extras/unasked.json")).read())
        order += [x for x in got if isinstance(x, str)] if isinstance(got, list) else []
    except Exception:  # noqa: BLE001 - none kept, or not JSON
        pass
    keys = {}
    for x in order:
        if HEX.fullmatch(x) and x not in keys:
            keys[x] = f"<key{len(keys) + 1}>"
    return keys


def talk_left(job, keys):
    """The talk task(s) on the broker's queue as kombu writes them (random ids blanked, the body decoded) and the
    talk line, or what other value their keys hold."""
    out = []
    for key in (TALK, LINE):
        t = Q.type(key)
        if t == b"list":
            items = []
            for raw in Q.lrange(key, 0, -1):
                text = raw.decode()
                if key == TALK:
                    m = json.loads(text)
                    body = base64.b64decode(m["body"]).decode()
                    text = text.replace(m["body"], "<body>")
                    for f in (m["headers"].get("origin"), m["properties"].get("reply_to"),
                              m["properties"].get("delivery_tag")):
                        if f:
                            text = text.replace(f, "<random>")
                    text = text + " " + body
                items.append(hexes(blank(text, job), keys))
            out.append((key, items, Q.ttl(key) > 0))
        else:
            out.append((key, t, Q.get(key) if t == b"string" else None))
    return out


async def left(db, job, keys):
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
    builds = [tuple(x) for x in await db.fetch(
        "SELECT (CASE WHEN id::text LIKE '0c4b0000-%' THEN id::text ELSE 'new' END), number, job_id::text, "
        "parent_build_id IS NULL, study_id, round, version, status, engine, started_by, worker_mode, started_at::text, "
        "ended_at IS NULL, facts::text, checks::text, steps::text, tries::text, pictures::text, summary, final, owner_id, "
        "organization_id::text, updated_at = '2026-03-05 10:20:00+00' FROM part_builds WHERE session_id = $1 ORDER BY number",
        uuid.UUID(SID))]
    # the build's seconds run to each side's own moment of cancelling
    secs = re.compile(r'("seconds": )[0-9.e+-]+')
    def timed(checks):
        got = json.loads(checks)
        for c in got if isinstance(got, list) else []:
            if isinstance(c, dict) and c.get("field") == "seconds" and isinstance(c.get("value"), (int, float)):
                c["value"] = "<s>"
        return json.dumps(got)
    builds = [b[:13] + (secs.sub(r"\1<s>", b[13]), timed(b[14])) + b[15:] for b in builds]
    builds = [tuple(blank(x, job) if isinstance(x, str) else x for x in b) for b in builds]
    kept = {}
    for o in STORE.list_objects(BUCKET, prefix=f"sessions/{SID}/", recursive=True):
        raw = STORE.get_object(BUCKET, o.object_name).read()
        try:
            text = raw.decode()
        except UnicodeDecodeError:
            text = f"<{len(raw)} bytes {hash(raw)}>"
        kept[hexes(blank(o.object_name, job), keys)] = (hexes(blank(text, job), keys), o.content_type
                                                        or STORE.stat_object(BUCKET, o.object_name).content_type)
    for o in STORE.list_objects(BUCKET, prefix="jobs/0c4ce000-", recursive=True):
        raw = STORE.get_object(BUCKET, o.object_name).read()
        kept[o.object_name] = (hashlib.sha256(raw).hexdigest(), len(raw),
                               STORE.stat_object(BUCKET, o.object_name).content_type)
    ws = os.path.isdir(os.path.join(WORKSPACES, job)) and sorted(os.listdir(os.path.join(WORKSPACES, job)))
    chat = [tuple(blank(x, job) if isinstance(x, str) else x for x in row) for row in await db.fetch(
        "SELECT messages::text, job_id::text, updated_at = '2026-03-05 10:00:00+00' FROM chat_sessions WHERE id = $1",
        uuid.UUID(SID))]
    # the part's study as a waiting card's stop (`_retire`) leaves it: its row, its rounds, the lead's state
    studies = [tuple(x) for x in await db.fetch(
        "SELECT id, kind, status, used_builds, ended_hook, ended_at IS NULL, updated_at = '2026-03-05 10:00:00+00' "
        "FROM studies WHERE session_id = $1 ORDER BY id", uuid.UUID(SID))]
    studies += [(x[0], x[1], re.sub(r'"20[0-9-]+T[0-9:]+Z"', '"<t>"', x[2]), x[3], x[4]) for x in await db.fetch(
        "SELECT study_id, n, workers::text, done_hook, updated_at = '2026-03-05 10:00:00+00' FROM study_rounds "
        "WHERE study_id LIKE 'st_check_%' ORDER BY n")]
    for o in STORE.list_objects(BUCKET, prefix="studies/st_check_", recursive=True):
        studies.append((o.object_name, STORE.get_object(BUCKET, o.object_name).read()))
    return jobs, parks, outbox, stream, builds, sorted(kept.items()), ws, chat, talk_left(job, keys), studies


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/cancel" in l]
    # (the seed's running study holds a worker of no build: a pool the Rust side reads as Python's, so every waiting study
    # a cancel's card stops would be Python's; its rounds go, so that stop is checked)
    await db.execute("DELETE FROM study_rounds WHERE study_id NOT LIKE 'st_check_%'")
    bad, asked, statuses, rust, tally = 0, 0, {}, {}, {}
    # (both Python processes load the workspace's hooks first, as a process that has ended a job of a part has - the
    # card_emitted hook keeps a replaced card's push loose only then: a part id in another spelling is Python's on both
    # sides)
    warm = a_case(JOBS[0])
    warm.update(status="running", payload={"session_id": SID.upper()}, owner="recorder-user", org=ORG_A, race=False)
    for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
        await apply(db, warm)
        warmed = await asyncio.to_thread(ask, port, JOBS[0], b"", None, "recorder-user")
        assert warmed[0] == 200 and b'"already_cancelled":false' in warmed[2], ("the warm-up cancel failed", warmed)
    time.sleep(0.3)
    with LOCK:
        SEEN.clear()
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
            keys = talk_keys()
            seen = broker(window(asked, side), case["job"], keys)
            got.append((answer, await left(db, case["job"], keys), seen, len(lines()) == had))
        (pa, pl, ps, _), (ra, rl, rs, by_rust) = got
        asked += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        how = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        rust[how] = rust.get(how, 0) + 1
        if case["race"] and case["job"] in JOBS:
            tally["raced"] = tally.get("raced", 0) + 1
        if pa[0] == 200 and isinstance(case["payload"], dict) and case["payload"].get("session_id") \
                and b'"already_cancelled":false' in pa[2]:
            who = "Rust" if by_rust else "Python"
            what = "a job of a part cancelled by " + who
            tally[what] = tally.get(what, 0) + 1
            part = case["part"]
            store = dict(pl[5])
            card = any('"of_job"' in v[0] for k_, v in store.items() if k_.endswith("front_card.json"))
            said = any("followup_of" in (c[0] or "") for c in pl[7])
            claims = any("/midrun/claim/" in k_ and '"by": "<job>"' in v[0] for k_, v in store.items())
            logs = [x for x in (part.get("workspace") or []) if x[0].endswith("fea_stage_log.jsonl")]
            replaced = any("PUBLISH chat:" in c and "replaced" in c for c in ps)
            restored = part.get("record") == "packed" and (claims or card)
            retired = any(st[2] == "stopped" and not st[5] for st in pl[9] if len(st) == 7) and part.get("study") == \
                "waiting_proceed"
            for name, here in (("record restored and taken up", restored),
                               ("replaced card pushed", replaced), ("waiting study stopped", retired), ("message claimed", claims), ("change card put up", card), ("line kept in the chat", said),
                               ("step log", logs),
                               ("viewer", part.get("viewer")), ("viewer past the cap", (part.get("viewer") or {}).get("raw") is BIG and BIG is not None),
                               ("workspace", part.get("workspace")),
                               ("odd check list", part.get("row") and part.get("checks") in ODD_CHECKS),
                               ("seeded Opus part", part.get("opus")),
                               ("Opus asked", any("/midrun/asked/" in k_ for k_ in store)),
                               ("Opus not asked (told plainly)", any("Opus isn" in (c[0] or "") for c in pl[7])),
                               ("talk refused", part.get("talk") == "refused" and part.get("opus"))):
                if here:
                    tally[f"  with a {name}, by {who}"] = tally.get(f"  with a {name}, by {who}", 0) + 1
        if pa[0] == 200:
            what = "already cancelled" if b'"already_cancelled":true' in pa[2] else "cancelled"
            tally[what] = tally.get(what, 0) + 1
        if not (pa == ra and pl == rl and ps == rs):
            bad += 1
            if bad < 8:
                print("DIFF", rnd, job, user, case, body[:200], ctype, "\n  python", pa, "\n  rust  ", ra)
                for name, a, b in zip(("job", "parks", "outbox", "stream", "ledger", "store", "workspace", "chat", "talk",
                                       "studies"), pl, rl):
                    if a != b:
                        print(f"  {name} python", a, f"\n  {name} rust  ", b)
                if ps != rs:
                    print("  redis python", ps, "\n  redis rust  ", rs)
    await apply_part(db, {"job": MISSING, "payload": None, "part": {}})   # (the part's files and folders gone again)
    await db.close()
    print(f"asked {asked}, statuses {statuses}, differ {bad}; {rust}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
