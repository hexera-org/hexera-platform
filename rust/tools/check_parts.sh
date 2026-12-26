#!/usr/bin/env bash
# The parts checklist's poll through the front door: `GET /api/v1/geometry/{session_id}/check/parts`
# (api/v1/geometry.get_check_parts, application/part_matches.view, agents/intake/plan_reply.answer_owed/count_owed).
# Before each ask the part is written at random:
#   - the session's columns (purpose, dimensionality, input kind, messages, intake gate and patches drawn from
#     rust/engineer-owner-rs/inputs.jsonl, rust/fea-check-rs/inputs.jsonl and the reply-owed conversations of
#     rust/parts-poll-rs/inputs.jsonl), its notes (rust/part-matches-view-rs and rust/parts-poll-rs inputs, now and then
#     with faces picked), its plan (`request_txt`), a run proposal in the gate (live, expired, none, now and then a gate
#     that is no dict), a run already dispatched, and its upload (none, a .step, .stp or .stl);
#   - the stage's confirmation (`confirmed.json`: a shell kept route, a solid, none), the stored check (`scout.json`:
#     pending, scouted, done with the parts table of rust/part-matches-*-rs inputs or none, with and without the stage's
#     sizing marker, cut off, not a dict), the stored reading (`part_matches.json`, drawn from rust/part-matches-view-rs
#     inputs: reading, done, failed, for the notes' own key or an older one, with `previous`, cost, cost pending, a cost
#     waiting for the sizing, sections used or not, the FEA reader's own reading (rust/part-matches-asks-rs inputs:
#     its asks), the CFD reader's notes (rust/notes-acted-rs and notes-said-rs inputs: its lines, with the acts the
#     session's engine, purpose and plan take), a row's own words sent with faces picked; cut off, not a dict) and the
#     count line's record (`part_cost_said.json`: this reading's key, another, none); the session's `mesh_engine`;
#   the team's meshing standard (none, words, the Triangles switch, a reading kept) and, now and then, a Celery queue
#   that refuses the publish (the geometry queue's key holding no list);
# The same request is asked of the Python API alone and of the Rust front door, the part put back between the two:
# status and body must be the same bytes, and so must what each side leaves (the session's messages, every object
# under the part's folder, times and fresh ids aside, the Celery queues, and every message put on the geometry queue
# byte for byte, its body decoded, the process's own `origin`, `reply_to` and `delivery_tag` aside: kept notes the card's
# poll reads, `read_kept`). Every provider points at a fake one (rust/tools/fake_models.py): a round that scripts no answer
# meets its 500s, so a reply owed is the reply writer's own fallback on both sides.
# A second kind of round (NOTE_W weighs it, about two in five by default) seeds a part no Opus path owns on the FEA route
# whose costed reading of the notes owes its count line after the user's last chat note (`plan_reply.count_owed` past
# `_last_chat_note`): the conversation ends on the reply to that note, the plan awaits Proceed, and the "Your model" card
# (`model_spec.json`) is fresh for the words as they stand, stale (another key), or not kept yet, its reading made from
# rows that quote the note (applied, next best, not possible, noted; a whole size, shells, hex), now and then a go that
# only starts the run before it (GO_W weighs it: "ok go", and plain gos that are mesh questions too, "We're set"), with now and then the
# card's in-flight marker (done, long dead, another key's) and a parts model. A stale card is read by the round itself
# (`card_sets_nothing` -> `reply_writer.read_card` -> `card_read.read_shared` -> `model_spec.read_now`): the provider is
# scripted, the same queue for both sides, with the said-kind reader's answer (right, the wrong count, not JSON, a 500
# first) and the brief reader's (rows quoting the words; not JSON then right, not JSON twice, cut off at its allowance,
# two 500s, empty). Each word of a NOTE round carries a token of its own, so neither process's memory of the said-kind
# readings answers for the model. Compared besides the above: the provider requests each side made (method, path, the
# headers that matter, the body; sorted, as a section's halves are asked at once), the decision-cache records written
# (stored_at left out; wiped between the sides) and the inference telemetry (timings left out), where Rust answered (a
# request it hands over is Python's on both sides, whose reply writer's retries depend on each process's history). The
# check fails when NOTE rounds were asked and Rust answered none of them.
# A third kind of round (OWE_W weighs it, about three in ten by default) seeds a reply owed to the user's last requirement
# or question (`plan_reply.answer_owed`) on a part no Opus path owns on the FEA route: the conversation ends on the
# user's message kept as their chat note, the plan awaits Proceed, the plan made or not (MADE_P weighs it; a made plan's
# card, `reply_writer.plan_card_said` over intake_brief.build_brief, names its engine - several session engines, the FEA
# purpose with the model's reads, the ranking's fits in the gate's selection with each rule's words, reasons and
# heads-ups, now and then fits that are no list), the reading of the notes costed, not costed, still costing or of older
# notes, the "Your model" card fresh, stale or not kept (its read scripted as in NOTE rounds), now and then (PARTS weighs
# it) a real parts table with the parts model render/part_model.model_payload makes of it beside it (as made, cut off,
# another table's, no dict), the check's kept plans now and then, and the reply writer's answers scripted
# (words, a claim the truth check names then its correction, a leak, empty, failures, look_up_mesh calls - one, two at
# once, past the limit, an unknown tool, arguments that are no JSON); now and then words that want the part's views,
# faces picked with the note (said as the plan puts them: mesh_lookup.at_plan_step). Often (SIZED weighs it) the check holds its own sizing, which the reply says
# (fea_check.planned_sizes, units/sizes_said.rs): sized (its count, time and machine, with the kept plans' base size, parts
# and finest zone), still sizing (its clock on or past, sized away), settled, or a mark whose naming worker ended or went
# quiet, now and then on a model that shells some bodies and keeps one solid (plan_cost.mix_of). The reply, the count line after it, the
# conversation and gate as kept and the provider requests (the writer's brief) are compared as above. The check fails
# when OWE rounds were asked and Rust kept no reply in any of them, or made-plan OWE rounds were asked and Rust kept none
# whose plan card named its engine. Knobs added later draw from a Random of their own (the default seeds keep their
# rounds): VIEWS_W (about 0.15) makes the words ones that want the part's views, FACES_W (0.15) picks faces with them,
# PICTURES_W (0.5) gives the check pictures of the part (snapshots kept in the store; a view now and then missing or
# keyless), now and then the upload's sha256 and the owner's cached look (under geometry_index/, compared too), and
# scripts the reviewer's answer to the look `with_part_seen` takes when one is foreseen (part_seen.look_now ->
# after_scout: described, arguments that are no JSON, no tool call, a refusal); `seconds` in a stored look is the
# call's own time and is blanked (a float only). STUDY_W (0.25) puts a study's delivered build in the part's ledger
# (passed, notes, concerns or still building; now and then a newer build) with its kept 3D view (a place index drawn
# from rust/mesh-look-rs inputs, none, not JSON, never kept), and makes the writer call look_up_mesh; the part's
# ledger rows are compared too. The check fails when such rounds were asked and Rust kept none of their replies.
# The tally says how many Rust answered itself, and why it handed the rest
# to Python. Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PARTS_ENV="$(mktemp -p "$LOGS" parts-env.XXXX)"
FAKE="${MODELS_FAKE_PORT:-18156}"
# a made-up key, every provider at the fake one; two short attempts on the intake route (the said-kind and brief readers'
# and the chat writer's), small backoffs, breakers that never open across rounds, the decision cache as deployed (reuse)
{ grep -v '^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|WEB_SEARCH\)_BASE_URL=\|^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|TAVILY\)_API_KEY=\|^MESH_API_KEY=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_\|^AI_DECISION_CACHE=' "$ENV_FILE"
  for p in OPENAI ANTHROPIC DEEPINFRA; do
    case $p in ANTHROPIC) echo "ANTHROPIC_BASE_URL=http://127.0.0.1:$FAKE/anthropic";;
      *) echo "${p}_BASE_URL=http://127.0.0.1:$FAKE/$(echo $p | tr A-Z a-z)/v1";; esac
    echo "${p}_API_KEY=test-key"
  done
  echo "WEB_SEARCH_BASE_URL=http://127.0.0.1:$FAKE/search"; echo 'TAVILY_API_KEY='
  echo 'INTAKE_MAX_ATTEMPTS=2'; echo 'INTAKE_TIMEOUT=2.0'; echo 'INTAKE_BACKOFF_BASE=0.05'; echo 'INTAKE_BACKOFF_MAX=0.1'
  echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; } > "$PARTS_ENV"
set -a; . "$PARTS_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$PARTS_ENV" FALLBACKS="$LOGS/parts-fallbacks.log" ROOT CHECK_TMP="$LOGS" FAKE
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; rm -f "$PARTS_ENV"; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/cp-fake.log" 2>&1 & FK=$!
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cp-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/cp-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS $FK 2>/dev/null || true; rm -f "$PARTS_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, copy, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
ROOT = os.environ["ROOT"]
sys.path.insert(0, os.path.join(ROOT, "src"))
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-0000000000ff", "not-a-uuid",
          "0A5E0000-0000-4000-8000-000000000001"]
SOURCES = {"0a90e000-0000-4000-8000-000000000001": ".step", "0a90e000-0000-4000-8000-000000000002": ".stp",
           "0a90e000-0000-4000-8000-000000000003": ".stl", "0a90e000-0000-4000-8000-000000000005": ".step"}
JOB = "0a10b000-0000-4000-8000-000000000001"
ORG = "0a000000-0000-4000-8000-000000000001"
r = random.Random(int(os.environ.get("SEED", "29")))
#: the knobs added later draw from their own Random, so the default seeds give the rounds they gave before
r2 = random.Random(int(os.environ.get("SEED", "29")) * 7919 + 1)


def py(v):
    """A value as the ports' inputs spell it, as Python holds it (markers read back)."""
    if isinstance(v, dict):
        if len(v) == 1:
            (k, x), = v.items()
            if k == "$num":
                return float(x.replace("Infinity", "inf"))
            if k == "$int":
                return int(x)
            if k == "$utf16":
                return "".join(chr(u) for u in x)
            if k == "$tuple":
                return [py(i) for i in x]
            if k == "$object":
                return {kk: py(vv) for kk, vv in x.items()}
        return {k: py(x) for k, x in v.items()}
    if isinstance(v, list):
        return [py(x) for x in v]
    return v


def drawn(path, fn, at):
    out = []
    for line in open(os.path.join(ROOT, "rust", path)):
        d = json.loads(line)
        if d.get("fn") == fn and len(d.get("args", [])) > at:
            out.append(py(d["args"][at]))
    return out


def dicts(xs):
    return [x for x in xs if isinstance(x, dict)]


def storable(v):
    """What jsonb holds: no NUL, no half of a surrogate pair."""
    return not re.search(r"\\u0000|\\ud[89a-f]", json.dumps(v))


import logging  # noqa: E402
logging.disable(logging.CRITICAL)
from meshpipeline.application.part_matches_notes import key_of, notes_of, parts_seen  # noqa: E402
from meshpipeline.application.parts_poll import own_turns  # noqa: E402
from meshpipeline.application.engineer_owner import owns_data  # noqa: E402
import types  # noqa: E402
import math  # noqa: E402
import numpy as np  # noqa: E402
from meshpipeline.render.part_model import model_payload  # noqa: E402
sys.path.insert(0, os.path.join(ROOT, "rust", "tools"))
from model_scenarios import js, oa_err, r_call, r_stream, r_text, response, usage_r  # noqa: E402
from meshpipeline.agents.intake.reply_note import wants_views  # noqa: E402
import hashlib  # noqa: E402
from meshpipeline.agents.intake import brief_spec as BSPEC  # noqa: E402
from meshpipeline.application import model_spec as SPEC  # noqa: E402
from meshpipeline.application.fea_check import stage_route  # noqa: E402
from meshpipeline.application.parts_poll import cost_owed  # noqa: E402

SESSIONS = [s for s in dicts(drawn("engineer-owner-rs/inputs.jsonl", "owns_data", 0))
            if storable(s) and isinstance(s.get("messages"), list) and isinstance(s.get("intake_patches"), (list, type(None)))]
CONVERSATIONS = [m for m in drawn("fea-check-rs/inputs.jsonl", "stage_route", 1) if isinstance(m, list) and storable(m)]
OWED = [(m, n) for m, n in zip(drawn("parts-poll-rs/inputs.jsonl", "owed_note_of", 0),
                               drawn("parts-poll-rs/inputs.jsonl", "owed_note_of", 1))
        if isinstance(m, list) and isinstance(n, list) and storable([m, n])]
NOTES = [n for n in drawn("part-matches-view-rs/inputs.jsonl", "shown", 0) + drawn("parts-poll-rs/inputs.jsonl", "owed_note_of", 1)
         + drawn("part-matches-notes-rs/inputs.jsonl", "notes_of", 0)
         if isinstance(n, list) and n and storable(n)]
SEEN = [s for s in dicts(drawn("part-matches-view-rs/inputs.jsonl", "shown", 1)) + dicts(drawn("parts-poll-rs/inputs.jsonl", "cost_owed", 0))
        + dicts(drawn("part-matches-rows-rs/inputs.jsonl", "rows_of", 1)) if s.get("table") and storable(s)]
STORED = [s for s in dicts(drawn("part-matches-view-rs/inputs.jsonl", "shown", 3)) + dicts(drawn("parts-poll-rs/inputs.jsonl", "cost_owed", 1))
          + dicts(drawn("parts-poll-rs/inputs.jsonl", "waits_of", 0)) if storable(s)]
DONE = [s for s in STORED if s.get("status") == "done"]
SECTIONS = [s for s in drawn("part-matches-rows-rs/inputs.jsonl", "rows_of", 0) if isinstance(s, dict) and storable(s)]
CHECKS = [c for c in dicts(drawn("fea-check-rs/inputs.jsonl", "stage_route", 0)) if storable(c)]
# the reader's own sections (its asks, read by reader_asks) and the CFD reader's notes (notes_acted.apply, then words)
ASK_SECTIONS = [s for s in dicts(drawn("part-matches-asks-rs/inputs.jsonl", "reader_asks", 0)) if storable(s)]
NOTE_SECTIONS = [s for s in dicts(drawn("notes-acted-rs/inputs.jsonl", "apply", 0))
                 + dicts(drawn("notes-said-rs/inputs.jsonl", "words", 0)) if storable(s)]
print(f"drawing from {len(SESSIONS)} sessions, {len(CONVERSATIONS)} conversations, {len(OWED)} replies owed, {len(NOTES)} notes, "
      f"{len(SEEN)} parts tables, {len(STORED)} readings ({len(DONE)} done), {len(SECTIONS)} sections, {len(CHECKS)} checks, "
      f"{len(ASK_SECTIONS)} reader sections, {len(NOTE_SECTIONS)} notes sections")

FACES = [{"id": "F12", "label": "Face 12 · round Ø15 mm"}, {"id": "F3"}, {"id": "Face_5", "label": "Face 5 · flat 40 × 25 mm"},
         {"id": "Face_6", "label": "Face_6"}, {"id": "Face_7", "label": "Part 2 Face 7 · rounded edge R3 mm"}]
#: notes the CFD reader's acts take (an engine named, the flow conditions, the kind of mesh, the unit, the wall)
ACTS = ["use snappyHexMesh. water at 2 m/s. resolve the wall", "units: mm. internal flow mesh", "mesh it with cfmesh please",
        "Use gmsh. wall functions are fine", "hex mesh on the block, 3 mm"]


def quotes_in(v):
    """Every quote a reading's section holds (the words its rows were read from)."""
    if isinstance(v, dict):
        return [q for k, x in v.items() for q in ([x] if k == "quote" and isinstance(x, str) and x.strip() else quotes_in(x))]
    if isinstance(v, list):
        return [q for x in v for q in quotes_in(x)]
    return []


def opus(case):
    """engineer_chat.owns over the case, as the server reads it (shell_check._stored_choice for the stage's choice)."""
    s, c = case["session"], case["confirmed"] or {}
    if c.get("fea_mesh_as") in ("shell", "mixed"):
        choice, settled = c["fea_mesh_as"], True
    else:
        choice, settled = "solid", str(c.get("fea_mesh_as_picked") or "").startswith("shell")
    fields = {"id": case["sid"], "job_id": JOB if case["job"] else None, "purpose": s.get("purpose"),
              "dimensionality": s.get("dimensionality"), "input_kind": s.get("input_kind"), "messages": case["messages"],
              "intake_gate": GATES(case["gate"], s, 0.0), "intake_patches": s.get("intake_patches"),
              "geometry_source_id": case["source"]}
    src = None if case["source"] is None else {"suffix_hint": SOURCES[case["source"]],
                                               "original_filename": "part" + SOURCES[case["source"]]}
    return owns_data(fields, src, choice, (choice, settled))


def GATES(which, s, now):
    return {"live": {"approval": {"status": "awaiting_confirmation", "expires_at": now + 3600}, "selection": {"engine": "gmsh"}},
            "expired": {"approval": {"status": "awaiting_confirmation", "expires_at": now - 3600}},
            "none": None, "other": s.get("intake_gate") if isinstance(s.get("intake_gate"), dict) else {},
            "list": ["not", "a", "gate"]}[which]


def a_case(sid, now):
    """A case, a part Opus owns about one time in five (its answer is {"status": "none"} whatever else is stored)."""
    want = r.random() < 0.2
    for _ in range(30):
        case = a_case_once(sid, now)
        if opus(case) == want:
            break
    case["opus"] = opus(case)
    return case


def a_case_once(sid, now):
    """Everything one ask is made on (its times put again before each side, around that side's now)."""
    s = copy.deepcopy(r.choice(SESSIONS))
    # RICH: a done reading of the notes as they stand on a measured part, so the card shows its rows, its reader's asks,
    # the CFD reader's lines and the faces picked with the words (one time in RICH, by default about one in three)
    rich = r.random() < float(os.environ.get("RICH", "0.35"))
    pick = r.random()
    if pick < 0.35 and OWED:
        messages, notes = copy.deepcopy(r.choice(OWED))
    else:
        messages = copy.deepcopy(r.choice(CONVERSATIONS) if pick < 0.7 else s.get("messages") or [])
        notes = copy.deepcopy(r.choice(NOTES)) if r.random() < 0.85 else r.choice([None, []])
    if isinstance(notes, list) and r.random() < 0.15:  # the CFD reader's acts in the user's words
        notes = [*notes, {"id": "n8", "text": r.choice(ACTS), "source": "console", "at": "2026-12-22T09:00:00+00:00"}]
    if notes and r.random() < 0.15:  # words sent with faces picked on the model
        i = r.randrange(len(notes))
        if isinstance(notes[i], dict):
            notes[i] = {**notes[i], "faces": r.sample(FACES, r.randint(1, 2))}
    if r.random() < 0.3 and isinstance(notes, list):  # the user's chat note of the last turn: a reply owed
        turn = own_turns(messages)
        notes = [*notes, {"id": "n9", "text": "2 mm on the base plate please", "source": "chat", "turn": turn,
                          "at": "2026-12-22T10:00:00+00:00"}]
        if not (messages and isinstance(messages[-1], dict) and messages[-1].get("role") == "user"):
            messages = [*messages, {"role": "user", "content": "2 mm on the base plate please"}]
            notes[-1]["turn"] = own_turns(messages)
    gate = r.choices(["live", "expired", "none", "other", "list"], [0.45, 0.15, 0.2, 0.17, 0.03])[0]
    source = None if r.random() < 0.35 else r.choice(list(SOURCES))
    confirmed = r.choices([{"fea_mesh_as": "shell"}, {"fea_mesh_as": "mixed"}, {"fea_mesh_as": "", "fea_mesh_as_picked": "solid"},
                           None], [0.45, 0.1, 0.1, 0.35])[0]
    # the stored check
    cp = r.uniform(0.2, 0.7) if rich else r.random()
    seen = copy.deepcopy(r.choice(SEEN))
    plan = r.choice([None, {"sized": True}, {"sizing": True, "until": "+"}, {"sizing": True, "until": "-"},
                     {"sizing": True}, {"sized": False}])
    if cp < 0.1:
        check = None
    elif cp < 0.2:
        check = {"status": r.choice(["pending", "scouted"]), "session_id": sid}
    elif cp < 0.7:
        facts = {"fea_measure": {"part_words": seen}} if r.random() < 0.8 else {"part_words": seen}
        if plan is not None:
            facts["fea_plan"] = plan
        check = {"status": "done", "source": r.choice(["sessions/x/upload/part.step", ""]), "facts": facts}
    elif cp < 0.94:
        check = copy.deepcopy(r.choice(CHECKS))
        if plan is not None and isinstance(check.get("facts"), dict):
            check["facts"]["fea_plan"] = plan
    else:
        check = r.choice([b'{"status": "done", "facts": {', b"[1, 2]", b"null", b'"text"'])
    # the stored reading: for the notes' own key (as the server computes it) or another
    table = (parts_seen(check) if isinstance(check, dict) else None) or {"table": []}
    key = key_of(notes_of(notes, None), table["table"])
    reading = copy.deepcopy(r.choice(STORED))
    reading["key"] = key if rich or r.random() < 0.65 else r.choice(["9dad57924788df7e5372", "0" * 20])
    reading["status"] = "done" if rich else r.choices(["done", "reading", "failed", reading.get("status")],
                                                      [0.5, 0.2, 0.05, 0.25])[0]
    if r.random() < 0.3:
        reading["previous"] = copy.deepcopy(r.choice(DONE)) if r.random() < 0.8 else {"status": "reading"}
    if r.random() < (0.7 if rich else 0.3) and SECTIONS:
        reading["section"] = copy.deepcopy(r.choice(SECTIONS))
    for k, p in (("notes", 0.75), ("fea_inputs", 0.6), ("cost", 0.4), ("cost_pending", 0.6), ("previous", 0.85)):
        if k in reading and r.random() > p:
            reading.pop(k)  # mostly kept
    if r.random() < 0.25:
        reading["cost"] = {"rule": "NOTE-26", "status": "costed", "after": {"elements": 412000, "at_least": False},
                           "before": {"elements": 902000}}
    if r.random() < 0.15:
        reading.pop("cost", None)
        reading["cost_after_sizing"] = {"user_notes": notes or [], "request_txt": "FEA static", "owner_id": "recorder-user"}
    if r.random() < 0.1:
        reading["fea_inputs"] = {"asked": {"status": r.choice(["used", "none", "failed"]), "requirements": {"rows": []}}}
    if r.random() < (0.6 if rich else 0.3) and ASK_SECTIONS:  # the FEA reader's own reading, its asks shown
        reading["fea_inputs"] = {"asked": copy.deepcopy(r.choice(ASK_SECTIONS))}
    if r.random() < (0.6 if rich else 0.3) and NOTE_SECTIONS:  # the CFD reader's notes, its lines shown
        reading["notes"] = copy.deepcopy(r.choice(NOTE_SECTIONS + ASK_SECTIONS))
    quotes = quotes_in(reading.get("section"))
    if quotes and isinstance(notes, list) and r.random() < (0.6 if rich else 0.35):
        # a row's own words sent with faces picked: the row shows those faces as its place (with_faces)
        notes = [*notes, {"id": "n7", "text": f"{r.choice(quotes)} please", "source": "console",
                          "at": "2026-12-22T09:30:00+00:00", "faces": r.sample(FACES, r.randint(1, 4))}]
        was = reading["key"] == key
        key = key_of(notes_of(notes, None), table["table"])
        if was:
            reading["key"] = key
    mp = r.random()
    matches = None if mp < 0.15 else (r.choice([b'{"key": "', b"[1]", b"null"]) if mp < 0.2 else reading)
    said = r.choices([None, "same", "other"], [0.5, 0.3, 0.2])[0]
    return {"sid": sid, "session": s, "messages": messages, "notes": notes, "gate": gate, "job": r.random() < 0.15,
            "request_txt": r.choice([None, "", "FEA static stress on the bracket, 2 mm on the base plate",
                                     "Internal flow of water at 2 m/s through the pipe, wall functions",
                                     "External aero: air at 30 m/s around the car"]),
            "mesh_engine": r.choice([None, "", "snappy", "gmsh", "cfmesh", "vmtk"]),
            "source": source, "confirmed": confirmed, "check": check, "matches": matches,
            "said": None if said is None else {"key": reading["key"] if said == "same" else "1" * 20, "at": 1.0},
            # (text, switch, switch set, reading kept, saved by, saved at); None: the organisation has no standard
            "standard": r.choice([None, ("", "quads", False, None, "", "2026-11-10 09:00:00+00"),
                                  ("  Quads on thin walls  ", "quads", True, None, "lead@example.com",
                                   "2026-11-10 09:00:00.5+00"),
                                  ("Second-order tets near holes.", "Triangles ", False,
                                   '{"arguments": "{\\"rows\\": []}", "key": "k1"}', "", "2026-12-01 10:00:00.123456+00"),
                                  ("\u2003Global size 10 mm.\n", "triangles", False, '{"arguments": "x", "key": 7}',
                                   "recorder@example.com", "2026-11-10 09:00:00+00"),
                                  ("", "triangles", False, '{"arguments": 5, "key": "k2"}', "", "2026-11-10 09:00:00+00")]),
            "broken": r.random() < float(os.environ.get("BROKEN", "0.15"))}


#: NOTE rounds: the FEA route settled in the user's words, the requirement the count line follows, the replies said
FEA_OPENERS = ["FEA please, static stress on the bracket", "I need a structural FEA, static stress",
               "Static stress analysis (FEA) of this bracket please"]
ASKS = ["2 mm on the base plate please", "use 3 mm elements everywhere", "hex mesh, 4 mm", "finer at the bolt holes, 1 mm",
        "shell the top plate, 2 mm thick", "keep the rib solid", "about 300k elements please", "make it coarser, 6 mm",
        "mesh the whole part at 5 mm"]
REPLIES = ["Noted - the plan is costed with it.", "Got it.", "I will apply that."]
COSTS = [{"rule": "NOTE-26", "status": "costed", "after": {"elements": 412000, "at_least": False},
          "before": {"elements": 902000}},
         {"rule": "NOTE-26", "status": "costed", "after": {"elements": 1200000, "at_least": True, "mode": "about"},
          "before": {"elements": 300000}, "floor": True},
         {"rule": "NOTE-26", "status": "costed", "after": {"elements": 90000}, "before": {"elements": 88000}}]


def rows_for(quote, facts):
    """The brief reader's rows for the note's words: applied (a whole size, a shell or hex treatment), next best, not
    possible, noted."""
    status = r.choice(["applied", "applied", "next_best", "not_possible", "noted"])
    ids = [str(b.get("id")) for b in (facts or {}).get("bodies") or [] if isinstance(b, dict) and b.get("id")]
    sets = r.choice([[{"path": "options.global_size_mm", "value": r.choice([2.0, 5, 0.001])}], [],
                     [{"path": f"bodies.{r.choice(ids)}.treatment", "value": r.choice(["shell", "solid_hex", "solid"])}]
                     if ids else []])
    row = {"about": {"kind": "model", "ids": [], "name": ""}, "point": f"as asked: {quote}", "weight": "stated",
           "quote": quote, "status": status, "why": "" if status in ("applied", "noted") else "no setting for this yet",
           "set": sets if status == "applied" else []}
    return [row] + ([{"about": {"kind": "general", "ids": [], "name": ""}, "point": "noted", "weight": "passing",
                      "quote": quote.split(" ")[0], "status": "noted", "why": "", "set": []}] if r.random() < 0.3 else [])


def a_read(words, facts, quote):
    """A kept reading of the words, as the brief reader makes one (brief_spec.answer_kept / spec_from)."""
    items = [dict(w) for w in words if str(w.get("text") or "").strip() or w.get("faces")]
    done = [BSPEC.answer_kept(items, {"rows": rows_for(quote, facts), "question": ""}, facts)]
    return BSPEC.model_reading(BSPEC.spec_from(done, items, facts, [items], []), items, facts)


def said(text):
    return js(response([r_text(text)]))


def note_queue(words, facts, quote):
    """The provider's answers to the card's read: the said-kind reader's, then the brief reader's."""
    n = len([i for i in BSPEC.unlabelled(words) if str(words[i].get("text") or "").strip()])
    kinds = said(json.dumps({"kinds": ["ask"] * n}))
    sk = r.choices([[kinds], [said(json.dumps({"kinds": ["ask"] * (n + 1)}))], [said("ask, question")],
                    [oa_err(500, "The server had an error"), kinds]], [0.6, 0.15, 0.1, 0.15])[0]
    good = said(json.dumps({"rows": rows_for(quote, facts), "question": ""}))
    cut = js(response([r_text(json.dumps({"rows": rows_for(quote, facts) * 2, "question": ""})[:-30])],
                      usage=usage_r(out=12000), status="incomplete", incomplete="max_output_tokens"))
    # (a cut answer is read again in halves, asked at once: both get the same answer, rows of none, so neither the
    # order the two arrive in nor the order they finish in moves what is kept)
    halves = [said(json.dumps({"rows": [], "question": ""}))] * 2
    brief = r.choices([[good], [said("not JSON at all"), good], [said("{\"rows\": [}"), said("still not JSON")],
                       [cut, *halves],
                       [oa_err(500, "The server had an error")] * 2, [said("")]],
                      [0.5, 0.12, 0.08, 0.1, 0.1, 0.1])[0]
    return sk + brief


def a_note_case(sid, now, rnd):
    """A NOTE round's case (a part Opus does not own), or None when none was made."""
    for _ in range(40):
        case = a_note_case_once(sid, now, rnd)
        if case is not None and not opus(case):
            case["opus"] = False
            return case
    return None


def a_note_case_once(sid, now, rnd):
    s = copy.deepcopy(r.choice(SESSIONS))
    tok = f"{rnd}-{r.randrange(10 ** 6):06d}"
    reading = copy.deepcopy(r.choice(DONE))
    if SECTIONS and r.random() < 0.8:
        reading["section"] = copy.deepcopy(r.choice(SECTIONS))
    quotes = quotes_in(reading.get("section"))
    quote = f"{r.choice(quotes)} please" if quotes and r.random() < 0.6 else r.choice(ASKS)
    ask = f"{quote} (ref {tok}b)"
    messages = [{"role": "user", "content": f"{r.choice(FEA_OPENERS)} (ref {tok}a)"},
                {"role": "assistant", "content": r.choice(REPLIES)}]
    if r.random() < 0.3:
        messages += [{"role": "user", "content": f"it is aluminium (ref {tok}c)"}, {"role": "assistant", "content": "Thanks."}]
    messages += [{"role": "user", "content": ask}, {"role": "assistant", "content": r.choice(REPLIES)}]
    go = None
    if r.random() < float(os.environ.get("GO_W", "0.1")):  # a go that only starts the run: no word of the model's
        # (some are mesh questions too - "We're set" - plan_talk._plain_go answers them)
        go = r.choice(["ok go", "We're set", "were set", "ok we're set", "we're set, go ahead", "I'm set", "mesh time"])
        messages[-2:-2] = [{"role": "user", "content": go}, {"role": "assistant", "content": "Waiting for Proceed."}]
    if stage_route({}, messages) != "fea":
        return None
    notes = [{"id": "n1", "text": ask, "source": "chat", "turn": own_turns(messages), "at": "2026-12-22T10:00:00+00:00"}]
    if r.random() < 0.12:  # the user said something since the note (count_due: not right after it)
        messages += [{"role": "user", "content": f"thanks (ref {tok}e)"}, {"role": "assistant", "content": "You're welcome."}]
    if r.random() < 0.3:
        notes.insert(0, {"id": "n0", "text": f"the bracket is steel (ref {tok}d)", "source": "console",
                         "at": "2026-12-22T09:00:00+00:00"})
    if r.random() < 0.15:
        notes.insert(0, {"id": "n2", "text": messages[0]["content"], "source": "chat", "turn": 1,
                         "at": "2026-12-22T08:00:00+00:00"})
    request_txt = r.choice(["FEA static stress on the bracket, 2 mm on the base plate", None])
    seen = copy.deepcopy(r.choice(SEEN))
    check = {"status": "done", "source": "sessions/x/upload/part.step", "facts": {"fea_measure": {"part_words": seen}}}
    table = (parts_seen(check) or {"table": []})["table"]
    reading.update(status="done", key=key_of(notes_of(notes, request_txt), table),
                   cost=copy.deepcopy(r.choice(COSTS + [reading.get("cost")] if reading.get("cost") else COSTS)))
    for k in ("cost_after_sizing", "cost_pending"):
        reading.pop(k, None)
    try:
        owed = cost_owed(parts_seen(check), reading, notes_of(notes, request_txt))
    except Exception:  # noqa: BLE001 - a drawn cost that is no dict: not a NOTE round
        owed = None
    if owed is None:
        return None
    ns = types.SimpleNamespace(id=sid, messages=messages, user_notes=notes)
    words = SPEC.words_of(ns)
    try:
        facts = SPEC.facts_of(check, None)
        key = SPEC.key_of(words, facts)
    except Exception:  # noqa: BLE001 - a check whose facts Python's own read raises on: no fresh card is drawn for
        facts = key = None  # it, and the case still asks both servers (each meets the same raise)
    card = r.choices(["fresh", "stale", "none"], [0.35, 0.3, 0.35])[0] if key is not None else "none"
    spec = None if card == "none" else {"key": key if card == "fresh" else "0" * 20, "read": a_read(words, facts, quote),
                                          "edits": [], "asked": [], "at": 1766400000.5, "route": "fea"}
    mark = r.choice([None] * 6 + [{"key": key or "2" * 20, "at": 5.0, "done": True},
                                  {"key": key or "2" * 20, "at": 500.0, "done": False},
                                  {"key": "1" * 20, "at": 5.0, "done": False}])
    return {"sid": sid, "session": s, "messages": messages, "notes": notes, "gate": "live", "job": False,
            "request_txt": request_txt, "mesh_engine": r.choice([None, "gmsh"]), "source": r.choice([None, list(SOURCES)[0]]),
            "confirmed": {"fea_mesh_as": "shell"}, "check": check, "matches": reading,
            "said": None if r.random() < 0.85 else {"key": "1" * 20, "at": 1.0}, "standard": None, "broken": False,
            "spec": spec, "mark": mark, "queue": [] if card == "fresh" else note_queue(words, facts, quote),
            "note_round": card + (" + a go before the note" if go else "")}


#: OWE rounds: a reply owed to the user's last requirement or question (plan_reply.answer_owed), the reply writer's
#: answers scripted (words, a claim the truth check names, a leak, empty, look_up_mesh calls, failures)
OWE_ASKS = ASKS + ["how many elements will it have?", "what size is planned at the holes?", "is 2 mm fine for the base plate?",
                   "make the ribs 1.5 mm", "use quads on the plates please", "thanks!", "what is planned at Face_7?",
                   "how fine will it be at the thinnest wall?", "coarser please"]
#: words that want the part's views (with_part_seen / part_views: Python's)
VIEW_ASKS = ["what does the part look like?", "can you see the holes in the part?"]
OWE_LINES = ["Got it - 2 mm on the base plate; the plan card shows it once the count is in.",
             "The plan holds about 412,000 elements; the holes are planned finer.",
             "That isn't placed on the part yet - a click on the faces places it.", "Thanks - nothing changes in the plan.",
             "Le maillage suivra votre demande ✓.", "Sure.\n\nThe size is being worked out with what you typed."]
OWE_CLAIMS = ["I've set the element size to 2 mm on the whole part.", "Done - I changed the mesh to quads.",
              "The mesh has 1,250,000 elements."]
OWE_LEAKS = ["Your part's input_kind is solid-body, and the plan holds it.",
             "GEOMETRY CHECK (confirmed by the user): the part is a shell."]
LOOKS = [{}, {"faces": ["Face_7"]}, {"kind": "hole"}, {"kind": "thin wall", "n": 2}, {"body": "Part_1"}, {"faces": ["Part_1"], "all_zones": True},
         {"point_mm": [1, 2, 3]}, {"kind": "fillet"}, {"faces": ["Face_999"]}, {"n": "x"}, {"faces": "Face_3"},
         {"point_mm": [12, 30]}]
#: what the app's look at the part's pictures kept (part_seen.load), drawn from rust/part-seen-chat-rs inputs
SEEN_LOOKS = [a["args"][0] for a in (json.loads(l) for l in open(os.path.join(ROOT, "rust/part-seen-chat-rs/inputs.jsonl")))
              if a.get("fn") == "loaded" and a.get("args") and isinstance(a["args"][0], dict)][:100]
PLANS = [a["args"][0] for a in (json.loads(l) for l in open(os.path.join(ROOT, "rust/plan-look-rs/inputs.jsonl")))
         if a.get("fn") == "planned_look_at" and isinstance(a["args"][0], dict) and a["args"][0].get("zones")][:200]


def g4(x):
    return float(f"{x:.4g}")


def box_mesh(lo, hi):
    (x0, y0, z0), (x1, y1, z1) = lo, hi
    p = [(x0, y0, z0), (x1, y0, z0), (x1, y1, z0), (x0, y1, z0), (x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1)]
    faces = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
             (3, 0, 4), (3, 4, 7)]
    return p, faces, [k // 2 for k in range(12)]


def hole_mesh(c, rad, axis, h, n=12):
    pts, tris = [], []
    for k in range(n):
        a = 2 * math.pi * k / n
        u, v = rad * math.cos(a), rad * math.sin(a)
        for z in (-h / 2, h / 2):
            q = [0.0, 0.0, 0.0]
            o = [i for i in range(3) if i != axis]
            q[o[0]], q[o[1]], q[axis] = c[o[0]] + u, c[o[1]] + v, c[axis] + z
            pts.append(tuple(q))
    for k in range(n):
        a, b, c2, d = 2 * k, 2 * k + 1, (2 * k + 2) % (2 * n), (2 * k + 3) % (2 * n)
        tris += [(a, c2, b), (b, c2, d)]
    return pts, tris


def parts_case(rr):
    """A parts table as cad/part_words and cad/part_features write it (plates and blocks with hole groups, bores,
    flanges) and the parts model the real producer makes of it (render/part_model.model_payload over boxes with the
    holes meshed through them); as rust/tools/check_intake_turn.sh makes them."""
    nb = rr.choice([1, 1, 2, 2, 3, 4])
    thin = rr.randrange(3)
    xyz, tris, names, label, table, feats, inside = [], [], [], [], [], [], {}
    cursor = [rr.uniform(-200, 200) for _ in range(3)]
    fk = 0
    for b in range(1, nb + 1):
        pid = f"Part_{b}"
        size = [rr.uniform(20, 400), rr.uniform(20, 300), rr.uniform(2, 30)]
        ax = rr.choice([thin, thin, rr.randrange(3)])
        size[2], size[ax] = size[ax], size[2]
        lo = list(cursor)
        hi = [lo[i] + size[i] for i in range(3)]
        step = rr.randrange(3)
        cursor[step] = hi[step] + rr.choice([0.0, 0.0, 0.5, 3.5, 50.0])
        p, f, lab = box_mesh(lo, hi)
        base = len(xyz)
        xyz += p
        for t, l in zip(f, lab):
            tris.append(tuple(base + i for i in t))
            label.append(len(names) + l)
        names += [f"{pid}_Face_{j}" for j in range(1, 7)]
        thick = min(size)
        row = {"id": pid, "name": rr.choice(["Plate", "Bracket", "Base plate", "Flange", "Lid", "", "Body1",
                                             f"Plate_{b}", "Br\u00fccke", "  Mounting   plate "]),
               "size_mm": [g4(x) for x in sorted(size, reverse=True)], "diag_mm": g4(math.dist([0, 0, 0], size)),
               "volume_mm3": g4(size[0] * size[1] * size[2]),
               "area_mm2": g4(2 * (size[0] * size[1] + size[1] * size[2] + size[0] * size[2])),
               "box_fill": 1.0, "faces": 6, "face_kinds": {"plane": 6}, "alike": 1}
        if rr.random() < 0.7:
            row["typical_wall_mm"], row["thinnest_wall_mm"] = g4(thick), g4(thick * 0.9)
        table.append(row)
        for _ in range(rr.choice([0, 1, 1, 2])):
            fk += 1
            fid = f"Feature_{fk}"
            n = rr.choice([1, 2, 4, 4, 6, 8])
            d = rr.choice([5.5, 6.6, 8.0, 11.0, 17.0])
            centre = [(lo[i] + hi[i]) / 2 for i in range(3)]
            rad = min(x for i, x in enumerate(size) if i != ax) * rr.uniform(0.15, 0.4)
            for k in range(n):
                a = 2 * math.pi * k / n
                o = [i for i in range(3) if i != ax]
                c = list(centre)
                c[o[0]] += rad * math.cos(a)
                c[o[1]] += rad * math.sin(a)
                hp, ht = hole_mesh(c, d / 2, ax, size[ax])
                base = len(xyz)
                xyz += hp
                for t in ht:
                    tris.append(tuple(base + i for i in t))
                    label.append(len(names))
                names.append(f"{fid}_Face_{k + 1}")
            kind = rr.choice(["hole group", "hole group", "hole", "bore", "flange"])
            nm = f"{n} holes, {d:g} mm across" if n > 1 else f"a hole, {d:g} mm across"
            if kind == "flange":
                nm = f"a flange with {n} bolt holes"
            frow = {"id": fid, "feature": True, "kind": kind, "name": nm, "count": n, "in_part": pid, "faces": n}
            if kind == "flange":
                frow.update(thickness_mm=g4(thick), holes=n)
            feats.append(frow)
            inside[fid] = pid
    order = [x["id"] for x in table] + [x["id"] for x in feats]
    surface = types.SimpleNamespace(xyz=np.asarray(xyz, float), tris=np.asarray(tris, np.int64), names=names,
                                    label=np.asarray(label, np.int64))
    return table + feats, model_payload(surface, order, inside=inside)


#: real parts tables and their parts models, made once (the same SEED makes the same pool)
PARTS_POOL = [parts_case(random.Random(int(os.environ.get("SEED", "29")) * 1000 + k)) for k in range(24)]
#: the ranking's rules as engines/fitness.RULE_WORDS names them, and some it does not
FIT_RULES = ["ENG-1", "ENG-2", "ENG-3", "ENG-4", "ENG-12", "ENG-13", "ENG-16", "ENG-17", "ENG-99", "", None]
FIT_REASONS = ["closest match on 14 similar parts", "  shells the plates  ", "", "Schnell \u2713", None, 0, "x" * 300]
FIT_HEADS = ["", "  ", "\u3000slow on thin walls\u3000", "check the fillets", None, ["a"]]


def a_selection(engine):
    """The gate's kept selection with the ranking's recommendation (agents/intake/executor keeps it): fits for the plan's
    engine and others, now and then none for it, or fits that are no list."""
    fit = lambda eng: {"engine": eng, "rule": r.choice(FIT_RULES), "reason": r.choice(FIT_REASONS),
                       "heads_up": r.choice(FIT_HEADS), "rank": 1, "score": 0.8}
    fits = [fit(r.choice(["netgen", "bodyfit", "snappy"]))]
    if r.random() < 0.85:
        fits.insert(r.randrange(2), fit(engine))
    roll = r.random()
    if roll < 0.04:
        fits = 5  # (ranking_reasons raises: the plain sentence)
    elif roll < 0.07:
        fits = {"gmsh": 1}
    return {"engine": engine, "recommendation": {"engine": engine, "reason": "the home engine", "fits": fits}}


def owe_answers():
    """The reply writer's answers (the Responses API's JSON body: the route does not stream)."""
    look = lambda args, cid="call_1": {"type": "function_call", "id": "fc_" + cid, "call_id": cid, "name": "look_up_mesh",
                                       "arguments": json.dumps(args), "status": "completed"}
    roll, table = r.random(), [
        (0.25, lambda: [said(r.choice(OWE_LINES))]),
        (0.10, lambda: [js(response([look(r.choice(LOOKS))])), said(r.choice(OWE_LINES))]),
        (0.06, lambda: [js(response([look(r.choice(LOOKS)), look(r.choice(LOOKS), "call_2")])), said(r.choice(OWE_LINES))]),
        (0.04, lambda: [js(response([look(r.choice(LOOKS))]))] * 5 + [said(r.choice(OWE_LINES))]),
        (0.03, lambda: [js(response([{**look({}), "name": "send_back_change"}])), said(r.choice(OWE_LINES))]),
        (0.03, lambda: [js(response([{**look({}), "arguments": "{not json"}])), said(r.choice(OWE_LINES))]),
        (0.08, lambda: [said(r.choice(OWE_CLAIMS)), said(r.choice(OWE_LINES))]),
        (0.04, lambda: [said(r.choice(OWE_CLAIMS)), said(r.choice(OWE_CLAIMS))]),
        (0.04, lambda: [said(""), said(r.choice(OWE_LINES))]),
        (0.03, lambda: [said(r.choice(OWE_LEAKS))]),
        (0.03, lambda: [said(r.choice(OWE_CLAIMS)), said(r.choice(OWE_LEAKS))]),
        (0.06, lambda: [oa_err(500, "The server had an error"), said(r.choice(OWE_LINES))]),
        (0.05, lambda: [oa_err(500, "The server had an error")] * 4),
        (0.03, lambda: [{"status": 200, "raw": "{not json"}] * 4),
    ]
    for p, make in table:
        if roll < p:
            return make()
        roll -= p
    return [said(r.choice(OWE_LINES))]


#: the check's sizing rows (fea_check.planned_sizes' `full`): counts, times, the machine
SIZE_ROWS = [{"elements": 412000, "minutes": 3}, {"elements": 883835, "minutes": 7, "usual_minutes": 4},
             {"elements": 8300000, "at_least": True, "minutes": 65, "usual_minutes": 40, "cpus": 32, "standard": False},
             {"elements": 1100000, "minutes": 95, "usual_minutes": 120}, {"elements": 24000, "minutes": 1},
             {"elements": 0, "minutes": 2}, {"elements": "412000", "minutes": "3"}, {"minutes": 12}, {},
             {"elements": 1049999, "at_least": 1, "minutes": 89}, {"elements": -5, "minutes": None}]


def a_sizing(now):
    """The check's sizing as planned_sizes reads it through the check's time box: sized (its row; the kept plans are
    drawn beside it), still sizing (its own clock on or past, sized away from the naming task), settled as not sized,
    or a mark whose naming worker ended or went quiet (progress.json), with the naming's marker now and then.
    (what, the fact, the objects beside the check)"""
    roll, objects = r.random(), {}
    if roll < 0.5:
        return "sized", {"sized": True, "full": copy.deepcopy(r.choice(SIZE_ROWS))}, objects
    if roll < 0.85:
        fact = {"sizing": True, **({"until": r.choice(["+", "-"])} if r.random() < 0.7 else {})}
        if r.random() < 0.2:
            fact["where"] = "vm"
        what = "under way"
        if r.random() < 0.6:
            naming = r.choice([{"picked_at": now - 50, "beat_at": now - 2}, {"picked_at": now - 900, "beat_at": now - 800},
                               {"picked_at": now - 50, "ended_at": now - 400}, {"picked_at": now - 50, "ended_at": now - 3},
                               {"picked_at": now - 50, "beat_at": "soon"}])
            objects["progress.json"] = {"naming": naming}
            what = "under way, a worker's record"
        if r.random() < 0.3:
            objects["naming.json"] = {"session_id": "s", "purpose_text": "FEA", "requested_at": now - 60}
        return what, fact, objects
    return "not sized", {"sized": False, "why": r.choice(["The worker sizing the mesh stopped before it finished", ""])}, \
        objects


#: the look at the part's pictures (part_seen.look_now -> after_scout): the reviewer's describe_part answers
DESCRIBED = [{"summary": "A flanged bracket with two bolt holes", "features": ["two bolt holes", " a rib ", ""],
              "likely_use": ["static stress"], "confidence": 0.8125},
             {"summary": "  ", "features": []}, {"summary": "Un support coudé ✓", "confidence": "0.333"},
             {"summary": "x" * 320, "features": ["f" * 200] * 14, "likely_use": list("abcdefg"), "confidence": 7}]
OWNER = "recorder-user"


def cache_key(sha):
    return f"geometry_index/{hashlib.sha256(OWNER.encode()).hexdigest()[:32]}/{sha}.understanding.v1.json"


def pictures(sid, check, objects, messages, ask):
    """PICTURES_W: the check holds pictures of the part (its snapshots, kept in the store) and now and then the upload's
    sha256 and the owner's cached look; the reviewer's answer to the look scripted when one is foreseen. The check
    and objects are changed in place; (the scripted answers, what the look does)."""
    if r2.random() >= float(os.environ.get("PICTURES_W", "0.5")):
        return [], ""
    gc = f"sessions/{sid}/geometry_check/"
    names = r2.choice([["iso", "front", "side", "top", "overview"], ["overview"], ["top", "iso"], ["side", "plan"]])
    snaps = [{"name": n, "object_key": f"{gc}snapshots/{n}.png", "w": 640} for n in names]
    if r2.random() < 0.1:
        snaps[0]["object_key"] = ""
    check["snapshots"] = snaps
    for n in names:
        if r2.random() < 0.9:  # (a view now and then missing from the store: one view fewer)
            objects[f"snapshots/{n}.png"] = b"\x89PNG\r\n\x1a\n" + bytes(r2.randrange(256) for _ in range(r2.randint(8, 40)))
    sha, roll = "", r2.random()
    if roll < 0.6:
        sha = f"{r2.getrandbits(128):032x}"
        check["source"] = {"id": "0a90e000-0000-4000-8000-000000000001", "sha256": sha, "size_bytes": 1234}
    elif roll < 0.75:  # an upload with no sha256 said: the look is taken, kept beside the check only
        check["source"] = r2.choice([{"id": "0a90e000-0000-4000-8000-000000000001"}, {"sha256": ""}])
    elif roll < 0.85:
        check.pop("source", None)
    cached = None
    if sha and r2.random() < 0.25:
        cached = r2.choice([{"summary": "a cached bracket", "features": ["holes"], "likely_use": [], "confidence": 0.5,
                             "views_used": ["iso"], "from": "pictures", "version": 1, "seconds": 3.2},
                            {"summary": "", "version": 1}, {"summary": "old", "version": 0}, {"summary": "t", "version": True}])
        check["_cache"] = cached  # (put under the owner's index by apply, never into scout.json)
    seen = objects.get("part_understanding.json")
    if not wants_views(ask, messages) or (isinstance(seen, dict) and seen.get("summary")):
        return [], "not taken"
    if not any(s["object_key"] and s["name"] in ("iso", "front", "side", "top", "overview") for s in snaps):
        return [], "no pictures"
    if isinstance(check.get("source"), str):
        return [], "no upload sha"
    if cached and cached.get("version") == 1 and cached.get("summary"):
        return [], "from the cache"
    roll = r2.random()
    if roll < 0.6:
        answer = r_stream(response([r_call("describe_part", json.dumps(r2.choice(DESCRIBED)))]))
        return [answer], "described"
    if roll < 0.75:
        return [r_stream(response([r_call("describe_part", "{not json")]))], "not JSON"
    if roll < 0.85:
        return [r_stream(response([r_text("It looks like a bracket.")]))], "no tool call"
    return [oa_err(400, "bad image")], "refused"


#: STUDY_W: the place indexes of rust/mesh-look-rs's inputs, kept in a study build's 3D view
PLACES = [a["args"][0] for a in (json.loads(l) for l in open(os.path.join(ROOT, "rust/mesh-look-rs/inputs.jsonl")))
          if a.get("fn") == "look" and isinstance(a["args"][0], dict) and isinstance(a["args"][0].get("faces"), dict)][:80]


def a_study(case):
    """STUDY_W: the part's ledger holds a study's delivered build (no job) whose kept view the reply's look_up_mesh reads
    (build_mesh.adelivered_ref, mesh_lookup.delivered_index): its view with a place index, with none, not JSON, or never
    kept (Python's: the read asks for a remake), now and then a newer build of a job or one still building; the
    writer's answers then call look_up_mesh."""
    if r2.random() >= float(os.environ.get("STUDY_W", "0.25")):
        return
    view = r2.choices(["index", "no index", "not JSON", "never kept"], [0.6, 0.15, 0.1, 0.15])[0]
    case["study"] = {"status": r2.choice(["passed", "passed", "notes", "concerns", "building"]), "view": view,
                     "index": copy.deepcopy(r2.choice(PLACES)) if PLACES else {"faces": {}},
                     "newer": r2.choice([None, None, None, "building", "job"])}
    if r2.random() < 0.7:
        looks = [r2.choice(LOOKS) for _ in range(r2.randint(1, 2))]
        call = lambda args, cid: {"type": "function_call", "id": "fc_" + cid, "call_id": cid, "name": "look_up_mesh",
                                  "arguments": json.dumps(args), "status": "completed"}
        writer = [js(response([call(a, f"call_{i}") for i, a in enumerate(looks)])), said(r2.choice(OWE_LINES))]
        # (the writer's answers are the queue's last; the card's read and the look come before them)
        n = len(case["queue"]) - len(owe_tail(case))
        case["queue"] = case["queue"][:n] + writer
    case["extra"] += f", study build {case['study']['status']} view {view}"


def owe_tail(case):
    return case.get("_owe", [])


def a_owe_case(sid, now, rnd):
    """An OWE round's case (a part Opus does not own), or None when none was made."""
    for _ in range(40):
        case = a_owe_case_once(sid, now, rnd)
        if case is not None and not opus(case):
            case["opus"] = False
            a_study(case)
            return case
    return None


def a_owe_case_once(sid, now, rnd):
    s = copy.deepcopy(r.choice(SESSIONS))
    tok = f"{rnd}-{r.randrange(10 ** 6):06d}"
    reading = copy.deepcopy(r.choice(DONE))
    if SECTIONS and r.random() < 0.8:
        reading["section"] = copy.deepcopy(r.choice(SECTIONS))
    quotes = quotes_in(reading.get("section"))
    roll = r.random()
    ask = (f"{r.choice(quotes)} please" if quotes and roll < 0.35 else r.choice(VIEW_ASKS) if roll < 0.4 else r.choice(OWE_ASKS))
    if r2.random() < float(os.environ.get("VIEWS_W", "0.15")):  # words that want the part's views (with_part_seen)
        ask = r2.choice(VIEW_ASKS + ["what kind of part is this?", "describe the part's shape"])
    ask = f"{ask} (ref {tok}b)"
    messages = [{"role": "user", "content": f"{r.choice(FEA_OPENERS)} (ref {tok}a)"},
                {"role": "assistant", "content": r.choice(REPLIES)}]
    if r.random() < 0.3:
        messages += [{"role": "user", "content": f"it is aluminium (ref {tok}c)"}, {"role": "assistant", "content": "Thanks."}]
    messages += [{"role": "user", "content": ask}]
    if stage_route({}, messages) != "fea":
        return None
    note = {"id": "n1", "text": ask, "source": "chat", "turn": own_turns(messages), "at": "2026-12-22T10:00:00+00:00"}
    if r.random() < 0.08:  # faces picked with the words (mesh_lookup.at_plan_step)
        note["faces"] = r.sample(FACES, 1)
    elif r2.random() < float(os.environ.get("FACES_W", "0.15")):
        note["faces"] = r2.choice([r2.sample(FACES, r2.randint(1, 3)), ["Face_5"], ["Part_1"], "Face_7", [None, "F3"], [5]])
    notes = [note]
    if r.random() < 0.3:
        notes.insert(0, {"id": "n0", "text": f"the bracket is steel (ref {tok}d)", "source": "console",
                         "at": "2026-12-22T09:00:00+00:00"})
    made_p = float(os.environ.get("MADE_P", "0.45"))
    request_txt = r.choices([None, "", "  ", "FEA static stress on the bracket, 2 mm on the base plate",
                             "Static stress, steel, fixed at the bolt holes"],
                            [0.9 - made_p, 0.05, 0.05, made_p * 0.6, made_p * 0.4])[0]
    made = bool((request_txt or "").strip())
    mesh_engine = r.choice([None, "gmsh", "gmsh", "netgen", "bodyfit", "snappy", "cfmesh"] if made else [None, "gmsh"])
    selection = a_selection(mesh_engine or "gmsh") if made and r.random() < 0.7 else None
    if made and r.random() < 0.6:
        s["purpose"] = "structural"  # (the card's FEA reads: the model's mix, kinds, sizes and first reading)
    seen = copy.deepcopy(r.choice(SEEN))
    model = None
    if r.random() < float(os.environ.get("PARTS", "0.3")):
        rows, payload = copy.deepcopy(r.choice(PARTS_POOL))
        seen = {"table": rows, "pictures": ["parts/model.png"], "key": f"{r.getrandbits(24):06x}", "notes": ""}
        roll = r.random()
        model = (payload if roll < 0.75 else json.dumps(payload).encode()[:-3] if roll < 0.82
                 else r.choice(PARTS_POOL)[1] if roll < 0.92 else r.choice([[1], "model", {}]))
    facts = {"fea_measure": {"part_words": seen}}
    sizing, sized_objects = None, {}
    if r.random() < float(os.environ.get("SIZED", "0.4")):  # the check's sizing (fea_check.planned_sizes, sizes_said.rs)
        sizing, facts["fea_plan"], sized_objects = a_sizing(now)
    check = {"status": r.choice(["ready"] * 4 + ["done", "scouted", "pending"]) if sizing else "done",
             "source": "sessions/x/upload/part.step", "facts": facts, **({"written_at": now - r.choice([30, 5000])}
                                                                      if sizing else {})}
    if sizing and check["status"] == "scouted" and r.random() < 0.4:
        check["preview"] = "running"
    if r.random() < 0.15:
        check["progress"] = {"current": "Checked: 3 parts, 41 faces"}
    table = (parts_seen(check) or {"table": []})["table"]
    state = r.choices(["costed", "no cost", "cost pending", "older", "failed"], [0.5, 0.2, 0.05, 0.2, 0.05])[0]
    key = key_of(notes_of(notes, request_txt), table)
    reading.update(status="failed" if state == "failed" else "done", key=key if state != "older" else "0" * 20)
    for k in ("cost_after_sizing", "cost_pending", "cost"):
        reading.pop(k, None)
    if state == "costed":
        reading["cost"] = copy.deepcopy(r.choice(COSTS))
    elif state == "cost pending":
        reading["cost_pending"] = True
    ns = types.SimpleNamespace(id=sid, messages=messages, user_notes=notes)
    words = SPEC.words_of(ns)
    try:
        # (the parts model as `model_spec._facts` reads it: bytes json.loads refuses are none)
        sfacts = SPEC.facts_of(check, model if isinstance(model, (dict, list, str)) else None)
        skey = SPEC.key_of(words, sfacts)
    except Exception:  # noqa: BLE001 - a check whose facts Python's own read raises on: no card is drawn for it,
        sfacts = skey = None  # and the case still asks both servers (each meets the same raise)
    quote = ask.rsplit(" (ref", 1)[0]
    card = r.choices(["fresh", "stale", "none"], [0.4, 0.3, 0.3])[0] if skey is not None else "none"
    spec = None if card == "none" else {"key": skey if card == "fresh" else "0" * 20, "read": a_read(words, sfacts, quote),
                                          "edits": [], "asked": [], "at": 1766400000.5, "route": "fea"}
    ids = [str(b.get("id")) for b in (sfacts or {}).get("bodies") or [] if isinstance(b, dict)]
    if sizing == "sized" and spec is not None and len(ids) > 1 and r.random() < 0.35:
        # a model that shells some bodies and keeps one solid (plan_cost.mix_of): the check's count is not said
        spec["read"] = {**spec["read"], "bodies": {**{i: {"treatment": "shell"} for i in ids[1:]},
                                                    ids[0]: {"treatment": r.choice(["solid", "solid_hex"])}}}
        sizing = "sized, a mix"
    mark = r.choice([None] * 6 + [{"key": skey or "2" * 20, "at": 5.0, "done": True}, {"key": "1" * 20, "at": 5.0, "done": False}])
    objects = {}
    if PLANS and r.random() < 0.6:
        objects["fea_plans.json"] = {"full": copy.deepcopy(r.choice(PLANS))}
    if PLANS and r.random() < 0.3:  # the plan with the notes, kept for this reading or an older one
        objects["fea_plan_with_notes.json"] = {**copy.deepcopy(r.choice(PLANS)), "at": r.choice([2e9, 1.0])}
    if SEEN_LOOKS and r.random() < 0.2:
        objects["part_understanding.json"] = copy.deepcopy(r.choice(SEEN_LOOKS))
    if r.random() < 0.1:
        objects["confirmed.json"] = {"fea_mesh_as": "shell"}
    objects.update(sized_objects)
    look, looked = pictures(sid, check, objects, messages, ask)
    owe = owe_answers()
    queue = ([] if card == "fresh" else note_queue(words, sfacts, quote)) + look + owe
    label = ("a question" if "?" in ask or ask.startswith("thanks") else "a requirement") + f", card {card}, reading {state}" + \
        (f", sizing {sizing}" if sizing else "") + (", plan made" if made else "")
    # (what the later knobs add is said apart from the label: the case's own fields pick the round's stage record)
    extra = (", faces picked" if note.get("faces") else "") + (f", look {looked}" if looked else "")
    return {"sid": sid, "session": s, "messages": messages, "notes": notes, "gate": "live", "job": False,
            "selection": selection, "model": model,
            "request_txt": request_txt, "mesh_engine": mesh_engine, "source": r.choice([None, list(SOURCES)[0]]),
            "confirmed": {"fea_mesh_as": "shell"}, "check": check, "matches": reading,
            "said": None if r.random() < 0.85 else {"key": reading["key"], "at": 1.0}, "standard": None, "broken": False,
            "spec": spec, "mark": mark, "queue": queue, "objects": objects, "owe_round": label, "_owe": owe, "extra": extra}


def put(k, value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8", "surrogatepass")
    store.put_object(BUCKET, k, io.BytesIO(raw), len(raw))


def drop(k):
    try:
        store.remove_object(BUCKET, k)
    except Exception:  # noqa: BLE001 - not there
        pass


def folder(sid):
    return f"sessions/{sid}/"


def objects(sid):
    out = {}
    for o in store.list_objects(BUCKET, prefix=folder(sid), recursive=True):
        out[o.object_name[len(folder(sid)):]] = store.get_object(BUCKET, o.object_name).read()
    return out


def clear(sid):
    for o in store.list_objects(BUCKET, prefix=folder(sid), recursive=True):
        drop(o.object_name)


def timed(check, now):
    """The sizing marker's own clock around now."""
    if not isinstance(check, dict):
        return check
    plan = (check.get("facts") or {}).get("fea_plan") if isinstance(check.get("facts"), dict) else None
    if isinstance(plan, dict) and plan.get("until") in ("+", "-"):
        check = copy.deepcopy(check)
        check["facts"]["fea_plan"]["until"] = now + (3600 if plan["until"] == "+" else -3600)
    return check


async def apply(db, case, now):
    sid, s = case["sid"], case["session"]
    gate = GATES(case["gate"], s, now)
    if case.get("selection") is not None and isinstance(gate, dict):
        gate["selection"] = case["selection"]  # (an OWE round's: the ranking's fits the plan card says why from)
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, user_notes = $10::jsonb, "
        "request_txt = $11, mesh_engine = $12, updated_at = '2026-01-01 00:00:00+00' WHERE id = $1", uuid.UUID(sid),
        s.get("purpose") if isinstance(s.get("purpose"), str) else None,
        s.get("dimensionality") if isinstance(s.get("dimensionality"), str) else None,
        s.get("input_kind") if isinstance(s.get("input_kind"), str) else None,
        json.dumps(case["messages"]), j(gate), j(s.get("intake_patches")),
        uuid.UUID(case["source"]) if case["source"] else None, uuid.UUID(JOB) if case["job"] else None,
        j(case["notes"]), case["request_txt"], case["mesh_engine"])
    await db.execute("DELETE FROM part_builds WHERE session_id = $1", uuid.UUID(sid))
    study_key = f"studies/st_ak_{sid[:8]}/b3/viewer_data.json"
    for o in store.list_objects(BUCKET, prefix=f"studies/st_ak_{sid[:8]}/", recursive=True):
        drop(o.object_name)  # (the view, and the remake's mark a side handed to Python leaves: viewer_data.asked.json)
    if case.get("study"):
        st = case["study"]
        await db.execute(
            "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, study_id, round, status, "
            "engine, started_by, facts, checks, summary, final, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, "
            "3, NULL, $4, 1, $5, 'gmsh', 'opus', '{}'::jsonb, '[]'::jsonb, '', false, '2026-03-05 10:00:00+00', "
            "'2026-03-05 10:20:00+00')", uuid.uuid5(uuid.NAMESPACE_URL, sid + "/3"), uuid.UUID(sid), uuid.UUID(ORG),
            f"st_ak_{sid[:8]}", st["status"])
        if st["newer"]:
            await db.execute(
                "INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, status, engine, "
                "started_by, facts, checks, summary, final, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, 4, "
                "NULL, $4, 'gmsh', 'user', '{}'::jsonb, '[]'::jsonb, '', false, '2026-03-05 11:00:00+00', "
                "'2026-03-05 11:20:00+00')", uuid.uuid5(uuid.NAMESPACE_URL, sid + "/4"), uuid.UUID(sid), uuid.UUID(ORG),
                "building" if st["newer"] == "building" else "passed")
        if st["view"] == "index":
            put(study_key, {"engine": "gmsh", "surface": {"place_index": st["index"]}})
        elif st["view"] == "no index":
            put(study_key, {"engine": "gmsh", "surface": {"vertices": []}})
        elif st["view"] == "not JSON":
            put(study_key, b"{not json")
    await db.execute("DELETE FROM organization_meshing_standards WHERE organization_id = $1", uuid.UUID(ORG))
    if case["standard"] is not None:
        text, shell, shell_set, reading, by, when = case["standard"]
        await db.execute("INSERT INTO organization_meshing_standards (organization_id, text, reading, updated_by, updated_at, "
                         "shell_elements, shell_elements_set) VALUES ($1, $2, $3::jsonb, $4, $5::text::timestamptz, $6, $7)",
                         uuid.UUID(ORG), text, reading, by, when, shell, shell_set)
    clear(sid)
    gc = f"sessions/{sid}/geometry_check/"
    if case["confirmed"] is not None:
        put(gc + "confirmed.json", case["confirmed"])
    check = case["check"]
    if isinstance(check, dict) and isinstance(check.get("source"), dict):
        drop(cache_key(check["source"].get("sha256")))
    if isinstance(check, dict) and "_cache" in check:
        check = {k: v for k, v in check.items() if k != "_cache"}
        put(cache_key(check["source"]["sha256"]), case["check"]["_cache"])
    if check is not None:
        put(gc + "scout.json", timed(check, now))
    if case["matches"] is not None:
        put(gc + "part_matches.json", case["matches"])
    if case["said"] is not None:
        put(gc + "part_cost_said.json", case["said"])
    # a NOTE round's "Your model" card, its in-flight marker (its time around now) and the parts model beside the check
    if case.get("spec") is not None:
        put(gc + "model_spec.json", case["spec"])
    if case.get("mark") is not None:
        mark = dict(case["mark"])
        if isinstance(mark.get("at"), (int, float)) and mark["at"] < 1e6:
            mark["at"] = now - mark["at"]
        put(gc + "model_spec_reading.json", mark)
    if case.get("model") is not None:
        put(gc + "parts/model.json", case["model"])  # (bytes as they are: a model cut off)
    for name, value in (case.get("objects") or {}).items():
        put(gc + name, value)
    # the plan record (main #652: its analysis decides the route Opus owns the part on), now and then
    import zlib
    basis = {k: v for k, v in case.items() if k not in ("_owe", "study", "extra")}
    stage = random.Random(zlib.crc32(json.dumps(basis, sort_keys=True, default=str).encode())).choice([
        None, None, {"analysis": "fea"}, {"analysis": "external_cfd"}, {"analysis": "internal_cfd"},
        {"analysis": "cfd"}, {"flow": "external"}, {"flow": "internal"}, {"analysis": "shell"}, {"analysis": 5}, [1]])
    if stage is not None:
        put(gc + "opus_stage.json", stage)


def ask(port, sid):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/geometry/{sid}/check/parts", method="GET",
                                 headers={"X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
#: the geometry worker's queue (`task_routes`): read_kept's reading is put there (worker.tasks.read_part_words)
GEOMETRY = os.environ.get("REDIS_KEY_PREFIX", "") + "geometry_checks"


def taken():
    """Every message on the geometry queue, oldest first, taken off (no worker serves this stack)."""
    if Q.type(GEOMETRY) != b"list":
        Q.delete(GEOMETRY)
        return []
    got = Q.lrange(GEOMETRY, 0, -1)[::-1]
    Q.delete(GEOMETRY)
    return [message_seen(m) for m in got]


def message_seen(raw):
    """A Celery message as compared: byte for byte, with the process's own marks aside and its body decoded."""
    raw = re.sub(rb'"(origin|reply_to|delivery_tag)": "[^"]*"', rb'"\1": "*"', raw)
    found = re.search(rb'"body": "([A-Za-z0-9+/=]*)"', raw)
    body = base64.b64decode(found.group(1)) if found else b""
    if found:
        raw = raw.replace(found.group(1), b"BODY")
    return afresh(raw), body  # (the body holds nothing made afresh: its kwargs are compared as they are)


def control(path, payload=None):
    req = urllib.request.Request(f"http://127.0.0.1:{os.environ['FAKE']}/_control/{path}",
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


TIMING = ("started_at", "ended_at", "latency_s", "ttft_s", "queue_wait_s")


def telemetry():
    """The inference telemetry each side wrote (timings aside), taken off."""
    out = {}
    for k in sorted(Q.keys("*inference*")):
        if Q.type(k) == b"list":
            # (in the order the calls were made: calls made at once - a section's halves - are sorted)
            got = [{f: v for f, v in json.loads(x).items() if f not in TIMING} for x in Q.lrange(k, 0, -1)]
            out[k.decode()] = sorted(got, key=lambda d: json.dumps(d, sort_keys=True))
            Q.delete(k)
    return out


def decisions(wipe=False):
    """The decision-cache records written (stored_at aside); `wipe` takes them off."""
    out = []
    for o in store.list_objects(BUCKET, prefix="decision-cache/", recursive=True):
        if wipe:
            drop(o.object_name)
            continue
        rec = json.loads(store.get_object(BUCKET, o.object_name).read())
        rec.pop("stored_at", None)
        out.append((o.object_name, rec))
    return sorted(out, key=lambda x: x[0])


def where(x, y, path="$"):
    """Where two values differ (paths, with both sides' values cut short)."""
    if isinstance(x, (list, tuple)) and isinstance(y, (list, tuple)):
        if len(x) != len(y):
            return [f"{path}: {len(x)} items against {len(y)}"] + where(list(x)[:min(len(x), len(y))],
                                                                       list(y)[:min(len(x), len(y))], path)
        return [w for i, (p, q) in enumerate(zip(x, y)) for w in where(p, q, f"{path}[{i}]")]
    if isinstance(x, dict) and isinstance(y, dict):
        return [w for k in list(x) + [k for k in y if k not in x]
                for w in (where(x[k], y[k], f"{path}.{k}") if k in x and k in y
                          else [f"{path}.{k}: only on the {'Python' if k in x else 'Rust'} side"])]
    if isinstance(x, str) and isinstance(y, str) and x != y:
        i = next((j for j in range(min(len(x), len(y))) if x[j] != y[j]), min(len(x), len(y)))
        return [f"{path}: ...{x[max(0, i - 80):i + 120]!r} against ...{y[max(0, i - 80):i + 120]!r}"]
    return [] if x == y else [f"{path}: {json.dumps(x, default=repr)[:300]} against {json.dumps(y, default=repr)[:300]}"]


def queues():
    out = {}
    for k in Q.keys("*"):
        if b"rl:" in k or b"run_log" in k or b"inference" in k:
            continue
        if Q.type(k) == b"list":
            out[k] = Q.llen(k)
    return out


AFRESH = [(rb'"seconds": [0-9]+\.[0-9]+', b'"seconds": <s>'), (rb"(study-view-[^\"]*-b[0-9]+)-[0-9a-f]{6}", rb"\1-<id>"), (rb"[0-9a-f]{32}", b"<key>"), (rb"17[0-9]{8}\.[0-9]+", b"<now>"), (rb"17[0-9]{8}", b"<now>"),
          (rb"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(\+00:00|Z)?", b"<time>")]


def afresh(raw):
    """Bytes with what each side makes afresh blanked: random keys and ids, the clock."""
    for pat, to in AFRESH:
        raw = re.sub(pat, to, raw)
    return raw


async def left(db, sid, case=None):
    """What a side leaves: the session's messages and gate, the objects under the part's folder (and the owner's cached
    look at the part's pictures, when the case's upload has a sha256)."""
    try:
        canon = str(uuid.UUID(sid))
    except ValueError:
        return None
    row = await db.fetchrow("SELECT messages::text AS m, intake_gate::text AS g, user_notes::text AS n, "
                            "updated_at FROM chat_sessions WHERE id = $1", uuid.UUID(canon))
    cols = None if row is None else (afresh(row["m"].encode()), afresh((row["g"] or "").encode()),
                                     afresh((row["n"] or "").encode()), str(row["updated_at"]) != "2026-01-01 00:00:00+00:00")
    kept = {name: afresh(raw) for name, raw in objects(canon).items()}
    builds = await db.fetch("SELECT number, job_id::text AS job, study_id, status, engine, started_by, final FROM "
                            "part_builds WHERE session_id = $1 ORDER BY number", uuid.UUID(canon))
    kept["<part_builds>"] = json.dumps([dict(b) for b in builds]).encode()
    for o in store.list_objects(BUCKET, prefix=f"studies/st_ak_{canon[:8]}/", recursive=True):
        kept["<study> " + o.object_name.rsplit("/", 1)[-1]] = afresh(store.get_object(BUCKET, o.object_name).read())
    check = (case or {}).get("check")
    if isinstance(check, dict) and isinstance(check.get("source"), dict):
        try:
            kept["<owner's cache>"] = afresh(store.get_object(BUCKET, cache_key(check["source"].get("sha256"))).read())
        except Exception:  # noqa: BLE001 - none kept
            pass
    return cols, kept


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/check/parts" in l]
    bad, asked, statuses, rust, shapes = 0, 0, {}, {}, {}
    note_w = float(e.get("NOTE_W", "0.4"))
    owe_w = float(e.get("OWE_W", "0.3"))
    for rnd in range(int(e.get("ROUNDS", "60"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 5 == 0 else [])
        for sid in sids:
            # the other sessions (another owner's, malformed, upper-case) are asked with a plain case on OWN[0] only:
            # the folder wiped between the two servers is the one the case names, so they never take OWE or NOTE
            pick = r.random() if sid in OWN else None
            case = a_owe_case(sid, time.time(), rnd) if pick is not None and pick < owe_w else None
            case = case or (a_note_case(sid, time.time(), rnd)
                            if pick is not None and owe_w <= pick < owe_w + note_w else None)
            case = case or a_case(sid if sid in OWN else OWN[0], time.time())
            got = []
            for port in (18100, 18200):
                await apply(db, case, time.time())
                taken()
                if case["broken"]:  # a queue that refuses the publish (WRONGTYPE)
                    Q.set(GEOMETRY, "not a list")
                decisions(wipe=True)
                telemetry()
                control("script", {"responses": case.get("queue") or []})
                control("log")
                q0 = queues()
                had = len(lines())
                answer = await asyncio.to_thread(ask, port, sid)
                q1 = queues()
                sent = taken()
                log = control("log")
                # (sorted: a section's halves are asked at once, in no set order, in Python as here)
                asked_ = sorted(([q["method"], q["path"], q.get("headers"), q.get("body")] for q in log["requests"]),
                                key=lambda q: json.dumps(q, sort_keys=True))
                got.append((answer, await left(db, sid, case), ({k: q1.get(k, 0) - q0.get(k, 0) for k in set(q0) | set(q1)
                                                           if q1.get(k, 0) != q0.get(k, 0)}, sent), len(lines()) == had,
                            (asked_, log.get("unused"), decisions(), telemetry())))
            (pa, pl, pq, _, pp), (ra, rl, rq, by_rust, rp) = got
            if case.get("note_round"):
                body = json.loads(pa[2]) if pa[0] == 200 else {}
                said_ = isinstance(pl, tuple) and b"<now>" in pl[1].get("geometry_check/part_cost_said.json", b"")
                out = "a count line" if body.get("count_line") else "the count marked as said" if said_ else "nothing"
                k = f"NOTE {case['note_round']} card ({len(pp[0])} provider requests): {out}, by {'Rust' if by_rust else 'Python'}"
                shapes[k] = shapes.get(k, 0) + 1
            if case.get("owe_round"):
                body = json.loads(pa[2]) if pa[0] == 200 else {}
                out = ("a reply" + (" and a count line" if body.get("count_line") else "")) if body.get("reply") else "no reply"
                k = f"OWE {case['owe_round']}{case.get('extra', '')} ({len(pp[0])} provider requests): {out}, by {'Rust' if by_rust else 'Python'}"
                shapes[k] = shapes.get(k, 0) + 1
                if case["owe_round"].endswith("plan made"):
                    # the plan card as the writer was told it (`the_plan_card_on_screen` in the brief sent)
                    sent_ = json.dumps(pp[0])
                    card_ = ("no writer asked" if not pp[0] else "engine not chosen" if "not chosen yet: the app picks it" in sent_
                             else "its engine named" + (", why" if "why_this_engine" in sent_ else "")
                             + (", checked" if "checked_line" in sent_ else ""))
                    k = f"OWE made plan, card {card_}: {out}, by {'Rust' if by_rust else 'Python'}"
                    shapes[k] = shapes.get(k, 0) + 1
            if pq[1]:
                k = f"{'Rust' if by_rust else 'Python'} queued a reading" + \
                    ("+notes_only" if b'"notes_only": true' in pl[1].get("geometry_check/part_matches.json", b"") else "") + \
                    ("+standard" if b'"meshing_standard"' in pq[1][0][1] else "")
                shapes[k] = shapes.get(k, 0) + 1
            marked = isinstance(pl, tuple) and b'"status": "reading", "at": <now>' in pl[1].get("geometry_check/part_matches.json", b"")
            if marked and not pq[1]:
                k = f"{'Rust' if by_rust else 'Python'}: marked, the queue refused"
                shapes[k] = shapes.get(k, 0) + 1
            if isinstance(pl, tuple) and b"<now>" in pl[1].get("geometry_check/part_cost_said.json", b""):
                k = f"{'Rust' if by_rust else 'Python'}: the count marked as said"
                shapes[k] = shapes.get(k, 0) + 1
            asked += 1
            statuses[pa[0]] = statuses.get(pa[0], 0) + 1
            k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
            rust[k] = rust.get(k, 0) + 1
            if case["opus"] and sid in OWN:
                shapes["Opus's part"] = shapes.get("Opus's part", 0) + 1
            if pa[0] == 200:
                body = json.loads(pa[2])
                shape = f"{'Rust' if by_rust else 'Python'}: {body.get('status')}" + \
                    "".join(f"+{x}" for x in ("reply", "count_line", "rows", "lines", "asks", "cost_pending", "failed")
                            if body.get(x)) + \
                    ("+picked" if any(isinstance(x, dict) and x.get("picked") is True for x in body.get("rows") or []) else "")
                shapes[shape] = shapes.get(shape, 0) + 1
            # (the provider's requests, decision records and telemetry of a request Rust hands to Python are Python's on both
            # sides - the reply writer's retries against unscripted answers depend on each process's own history: compared
            # only where Rust answered)
            if not (pa == ra and pl == rl and pq == rq and (pp == rp or not by_rust)):
                bad += 1
                if bad < 8:
                    print("DIFF", rnd, sid, json.dumps({k: v for k, v in case.items() if k != "session"}, default=repr)[:1500],
                          "\n  python", pa, "\n  rust  ", ra)
                    if pl != rl:
                        print("  left python", pl, "\n  left rust  ", rl)
                    if pq != rq:
                        print("  queues", pq, rq)
                    if pp != rp:
                        for name, x, y in zip(("provider", "unused", "decisions", "telemetry"), pp, rp):
                            if x != y:
                                print(f"  {name} differs:", "; ".join(where(x, y))[:3000])
    await db.close()
    why = {}
    for line in open(os.path.join(e.get("CHECK_TMP", "/tmp"), "cp-rust.log"), errors="replace"):
        if "geometry parts: left to Python" in line:
            w = line.rsplit(": ", 1)[-1].strip()[:60]
            why[w] = why.get(w, 0) + 1
    print(f"handed to Python: {why}")
    print(f"answers: {dict(sorted(shapes.items()))}")
    print(f"asked {asked}, statuses {statuses}, differ {bad}; {rust}")
    # NOTE rounds Rust answered itself: none at all is a failure (the outcome this check is for was never Rust's)
    note_rust = sum(v for k, v in shapes.items() if k.startswith("NOTE ") and k.endswith("by Rust"))
    note_all = sum(v for k, v in shapes.items() if k.startswith("NOTE "))
    print(f"NOTE rounds: {note_all}, answered by Rust {note_rust}")
    owe_rust = sum(v for k, v in shapes.items() if k.startswith("OWE ") and k.endswith("by Rust"))
    owe_all = sum(v for k, v in shapes.items() if k.startswith("OWE "))
    owe_said = sum(v for k, v in shapes.items() if k.startswith("OWE ") and k.endswith("by Rust") and ": a reply" in k)
    print(f"OWE rounds: {owe_all}, answered by Rust {owe_rust} ({owe_said} with the reply kept)")
    sized_all = sum(v for k, v in shapes.items() if k.startswith("OWE ") and ", sizing " in k)
    sized_rust = {}
    for k, v in shapes.items():
        if k.startswith("OWE ") and ", sizing " in k and k.endswith("by Rust") and ": a reply" in k:
            what = k.split(", sizing ", 1)[1].split(", plan made")[0].split(", faces")[0].split(", look")[0].split(", study")[0].split(" (")[0]
            sized_rust[what] = sized_rust.get(what, 0) + v
    print(f"OWE rounds with the check's sizing: {sized_all}, answered by Rust with the reply kept: {sized_rust}")
    made_all = sum(v for k, v in shapes.items() if k.startswith("OWE made plan"))
    made_named = sum(v for k, v in shapes.items() if k.startswith("OWE made plan, card its engine named")
                     and k.endswith("by Rust") and ": a reply" in k)
    print(f"OWE made-plan rounds: {made_all}, answered by Rust with the card's engine named and the reply kept {made_named}")
    faces_all = sum(v for k, v in shapes.items() if k.startswith("OWE ") and ", faces picked" in k)
    faces_rust = sum(v for k, v in shapes.items() if k.startswith("OWE ") and ", faces picked" in k
                     and k.endswith("by Rust") and ": a reply" in k)
    print(f"OWE rounds with faces picked: {faces_all}, answered by Rust with the reply kept {faces_rust}")
    looks, looks_rust = {}, {}
    for k, v in shapes.items():
        if k.startswith("OWE ") and ", look " in k:
            what = k.split(", look ", 1)[1].split(" (")[0].split(",")[0]
            looks[what] = looks.get(what, 0) + v
            if k.endswith("by Rust") and ": a reply" in k:
                looks_rust[what] = looks_rust.get(what, 0) + v
    print(f"OWE rounds with the part's pictures: {looks}, answered by Rust with the reply kept: {looks_rust}")
    studies, studies_rust = {}, {}
    for k, v in shapes.items():
        if k.startswith("OWE ") and ", study build " in k:
            what = k.split(", study build ", 1)[1].split(" (")[0]
            studies[what] = studies.get(what, 0) + v
            if k.endswith("by Rust") and ": a reply" in k:
                studies_rust[what] = studies_rust.get(what, 0) + v
    print(f"OWE rounds with a study's delivered build: {studies}, answered by Rust with the reply kept: {studies_rust}")
    index_all = sum(v for k, v in studies.items() if k.endswith("view index") and not k.startswith("building"))
    index_rust = sum(v for k, v in studies_rust.items() if k.endswith("view index") and not k.startswith("building"))
    return 1 if bad or (note_all and not note_rust) or (owe_all and not owe_said) or (made_all and not made_named) \
        or (sized_all and not sized_rust.get("sized")) or (faces_all and not faces_rust) \
        or (looks.get("described") and not looks_rust.get("described")) or (index_all and not index_rust) else 0


sys.exit(asyncio.run(main()))
EOF
