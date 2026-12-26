#!/usr/bin/env bash
# A typed chat message on a part no Opus path owns (the kept routes: shells, shell + solid, 2D plane stress and flow,
# drawings, ECXML thermal, no upload), through the front door: `POST /api/v1/chat/message` (api/v1/chat.chat_message ->
# _chat_turn -> message.accept -> _while_running_reply -> reply_writer.while_running -> reply_writer.write), against a
# fake model provider (rust/tools/fake_models.py at every provider; the intake route's default provider, OpenAI).
# Before each ask the caller's own sessions are written at random, mostly as kept parts meeting a run still going:
#   - the session's columns (purpose, dimensionality, the stage's shell / mixed / solid choice, the upload: CAD, a
#     triangle file, a whole thermal model, a drawing, none; the conversation; the plan's approval, dispatched or
#     waiting; the user's notes) and now and then an Opus part (opus_turn.rs or Python answers those);
#   - the run it meets (linked, or only on the plan's approval; going, ended, none), its start and creation times a
#     whole number of minutes before the ask (or never started), its attempt;
#   - the store: the part check (none, pending or scouted with its step, ready with a proposal that sizes one body and
#     names it, a parts table, bytes cut off, no dict), a model spec record, a parts model, the card in front (a plan
#     card waiting, approved, started or withdrawn, with or without its plan's mark), Opus's pointer, turns nobody
#     typed;
#   - the provider's answers, the same queue for both sides: a plain reply; a reply the truth check catches, then its
#     correction (or the same miss again); an empty reply; a reply quoting the app's internal record (first or after
#     a correction); a function call and no words; a refusal; a 500 then an answer, two 500s, a 400, a 429 with
#     Retry-After, a malformed body, a dropped connection, a stream past the route's timeout; a tool's name in the
#     words;
# and the message is words (plain, non-ASCII, quotes, asking about the part's look, now and then a NUL).
# Two more kinds of round (RUN_W / UNIT_W / CHECK_W / HOLD_W weigh the four) seed a part with no run: the file's unit all the
# part check waits for (`_settle_unit_that_holds` -> `_before_route_reply` -> `reply_writer.unit_holds`, the unit question
# after the reply), or the check being drawn with the naming's marker (`_settle_geometry_hold` "wait" ->
# `_while_checking_reply` -> `reply_writer.while_checking`), with the check's size and unit reading, the plan's reads the
# part facts make (the reading of the notes, the kept plans, the plan with the notes), the look at the part, a thermal
# check, a parts table, a live approval, a declared or converted unit, a check queued, ready or unreadable, and words that
# are no unit, a unit, an ok, a unit left to us, a go, a flow, or owed no answer. The same message
# is then asked of the Python API alone and of the Rust front door, the session, the jobs, the store and the decision
# cache written again between the two. Compared: status and body; the session's messages and whether it was updated;
# every object under the session's store prefix; what was pushed on the part's channel; the provider requests both sides
# made (method, path, the headers that matter, the body); the decision-cache records written (stored_at left out); the inference telemetry (timings left
# out); the net rate-limit count. A message Rust leaves to Python is answered by Python on both sides: only its status
# is compared, and it is counted apart.
# Most rounds (CARD_FIRST weighs them, half by default) also read the part's card first (`GET /api/v1/chat/card/{sid}`,
# card_press.current: on a kept part the older routes' card sync, writing nothing or putting the plan's card up or taking
# it back): status, body and the store compared when Rust answered, the status alone when Python did. The other rounds
# leave that sync to the card the turn's answer carries (`_live_card` after the reply): the plan's card put up from the
# request card intake_brief.build_brief makes (the session's plan, `request_txt`, and its engine, `mesh_engine`, now and
# then; PUT_P weighs a plan awaiting Proceed beside a run; the seed's studies on the caller's parts moved away unless
# STUDIES_AWAY=0, STUDY_P seeding one now and then), or a waiting plan card taken back; the tally says what the
# turn's own sync did on the rounds Rust answered.
# Both kinds of round carry, now and then (PARTS weighs it), a real parts table in the check's facts (`part_words`, or
# inside the FEA measure; plates, blocks, hole groups, bores and flanges, now and then an odd stored value) with the parts
# model the real producer makes of it beside it (render/part_model.model_payload; or none, cut off, without its spots,
# its order turned round, another table's, no dict, holding a NaN): `model_spec.facts_of`'s measured bodies, boxes and
# holes in the note (the part's names, the part's facts) and in the check's own facts (`measured_facts` over the table).
# A fourth kind of round (HOLD_W) seeds a part with no run whose words reach the hold's own turn
# (`_settle_geometry_hold` with no writer): the check pending, scouted or ready with or without the naming's marker
# (asked a moment ago, long ago, withdrawn), failed for each reason (its worker gone, too long, could not start,
# unreadable), with and without its one rerun, its worker's beats, a thermal check with its headline, the unit bound to
# the session or not, the check-failed line in the conversation with answers after it, the purpose question last, and
# words owed an answer or not, asking for the check again or going on without it. With a geometry service (GS=1, the
# default; runtime/geometry_service.py beside the front door, ADR-012) Rust runs a step again or queues the naming
# through it; every Celery queue is then compared too (each message decoded, fresh ids and times blanked). GS=0 leaves
# those writes to Python. The hold rounds also carry (PURPOSE_P weighs it) the purpose question last with the naming due
# and a typed answer to it (CFDREQ-37: the intake model's said-back sentence, step_ack.sentence, asked through the fake
# provider - ACKS the guard lets through or refuses, failures, the 3 s cap - over a CAD file with no closed solid now and
# then), and the unit question asked and left to us before the part is measured (`unit_to_stage`: the note with the
# wait, check-failed or naming line, alone or with the said-back sentence). SHOW_LEFT=1 prints those rounds Rust left
# to Python.
# Needs the recording stack up. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18354}" PY_PORT="${PY_PORT:-18322}" RS_PORT="${RS_PORT:-18422}" GS_PORT="${GS_PORT:-18432}"
GS="${GS:-1}"
IT_ENV="$(mktemp -p "$LOGS" intake-turn-env.XXXX)"
# a made-up key, every provider and the web search at the fake one; two short attempts on the intake route (the chat
# writer's), small backoffs, breakers that never open across rounds, the decision cache as deployed (reuse)
{ grep -v '^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|WEB_SEARCH\)_BASE_URL=\|^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|TAVILY\)_API_KEY=\|^MESH_API_KEY=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_\|^AI_DECISION_CACHE=\|^GEOMETRY_SERVICE_' "$ENV_FILE"
  for p in OPENAI ANTHROPIC DEEPINFRA; do
    case $p in ANTHROPIC) echo "ANTHROPIC_BASE_URL=http://127.0.0.1:$FAKE/anthropic";;
      *) echo "${p}_BASE_URL=http://127.0.0.1:$FAKE/$(echo $p | tr A-Z a-z)/v1";; esac
    echo "${p}_API_KEY=test-key"
  done
  echo "WEB_SEARCH_BASE_URL=http://127.0.0.1:$FAKE/search"; echo 'TAVILY_API_KEY='
  echo 'INTAKE_MAX_ATTEMPTS=2'; echo 'INTAKE_TIMEOUT=2.0'; echo 'INTAKE_BACKOFF_BASE=0.05'; echo 'INTAKE_BACKOFF_MAX=0.1'
  echo 'CIRCUIT_FAILURE_THRESHOLD=100000'
  if [ "$GS" = 1 ]; then echo "GEOMETRY_SERVICE_URL=http://127.0.0.1:$GS_PORT"; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'
  else echo 'GEOMETRY_SERVICE_URL='; fi; } > "$IT_ENV"
set -a; . "$IT_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$IT_ENV" FALLBACKS="$LOGS/intake-turn-fallbacks.log" ROOT FAKE PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE $GS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
setsid "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/it-fake.log" 2>&1 & FK=$!
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/it-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "$ROOT/rust/app/target/debug/run_api" >"$LOGS/it-rust.log" 2>&1 & RS=$!
GSP=$FK
if [ "$GS" = 1 ]; then
  GEOMETRY_SERVICE_PORT="$GS_PORT" setsid "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/it-service.log" 2>&1 & GSP=$!
fi
trap 'kill -TERM -- -$FK -$PY -$RS -$GSP 2>/dev/null || true; sleep 1; kill -KILL -- -$FK -$PY -$RS -$GSP 2>/dev/null || true; rm -f "$IT_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
if [ "$GS" = 1 ]; then for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/"$GS_PORT") 2>/dev/null && break; sleep 1; done; fi
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, datetime, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
import asyncpg
import redis
from minio import Minio
from model_scenarios import js, oa_err, r_call, r_text, response
import copy, math, types
import numpy as np
from meshpipeline.render.part_model import model_payload

e = os.environ
store = Minio(e.get("MINIO_ENDPOINT", "localhost:9000"), access_key=e.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=e.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=e.get("MINIO_REGION", "us-east-1"))
BUCKET = e.get("MINIO_BUCKET", "mesh-artifacts")
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = e.get("REDIS_KEY_PREFIX", "")
FAKE = int(e["FAKE"])
ME = "recorder-user"
ORG = "0a000000-0000-4000-8000-000000000001"
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
SOURCES = {"0a90e000-0000-4000-8000-000000000001": "Bracket.step", "0a90e000-0000-4000-8000-000000000003": "Impeller.stl",
           "0a90e000-0000-4000-8000-0000000000ec": "Board.ecxml", "0a90e000-0000-4000-8000-0000000000dd": "Plate.dxf"}
STEP, STL, ECXML, DXF = list(SOURCES)
#: the seed's runs still going (running, queued, queued) and ended (succeeded, failed, cancelled)
LIVE_JOBS = ["0a10b000-0000-4000-8000-000000000004", "0a10b000-0000-4000-8000-000000000005",
             "0a10b000-0000-4000-8000-000000000010"]
ENDED_JOBS = ["0a10b000-0000-4000-8000-000000000001", "0a10b000-0000-4000-8000-000000000003",
              "0a10b000-0000-4000-8000-000000000011"]
r = random.Random(int(e.get("SEED", "43")))
SEEDED_AT = "2026-03-05 09:00:00+00"
TIMING = ("started_at", "ended_at", "latency_s", "ttft_s", "queue_wait_s")

WORDS = ["make the mesh finer near the holes", "how long will it take?", "can I change the element size now?",
         "stop it please", "use quads instead", "Wärmetauscher bitte feiner vernetzen ✓", "don't touch the 'mounting' face",
         "it\"s fine", "  spaced   words  ", "line one\nline two", "what will I get at the end?",
         "what does the part look like?", "describe the shape of my part", "\U0001f600 any news?", "tab\there",
         "use snappyHexMesh next time", "is it 2D?", "x" * 1500, "a\u0000b", "quote ' and \\ backslash"]
REPLIES = ["Here is the plan: 2 mm shells on the whole part.", "What is the mesh for?", "The run has started."]
LINES = ["The run is going; nothing in it can change now. Once it finishes you can ask for a finer mesh near the holes.",
         "Nothing changes in this run. Watch it in the box above; when it is done, ask about the result.",
         "It is still being made - about a few minutes in. The result shows in the box when it finishes.",
         "Le maillage est en cours ✓ - rien ne change maintenant.", "Sure.\n\nThe mesh is still running."]
CLAIMS = ["I've set the element size to 2 mm near the holes.", "Done - I changed the mesh to quads.",
          "The mesh has 1,250,000 elements.", "I applied a 3 mm size to the whole part."]
LEAKS = ["Your part's input_kind is solid-body, and the run goes on.",
         "GEOMETRY CHECK (confirmed by the user): the part is a shell. The run is going."]


def say(text):
    """An answer as the intake route reads it: the Responses API's JSON body (the route does not stream)."""
    return js(response([r_text(text)]))


def answers(mode="running"):
    if mode == "hold" and r.random() < 0.6:
        # the intake model's said-back sentence (CFDREQ-37), or a failure then one
        return r.choice([[say(r.choice(ACKS))]] * 6 + [[oa_err(500, "The server had an error"), say(r.choice(ACKS))],
                                                       [say("")], [{"close": True}] * 2,
                                                       [{"sleep": 2.6, **say(r.choice(ACKS))}] * 2,
                                                       [js(response([r_call("look_up_mesh", "{}")]))]])
    roll = r.random()
    table = [
        (0.30, lambda: [say(r.choice(LINES))]),
        (0.10, lambda: [say(r.choice(CLAIMS)), say(r.choice(LINES))]),
        (0.05, lambda: [say(r.choice(CLAIMS)), say(r.choice(CLAIMS))]),
        (0.05, lambda: [say(""), say(r.choice(LINES))]),
        (0.03, lambda: [say(""), say("")]),
        (0.04, lambda: [say(r.choice(CLAIMS)), say(r.choice(LEAKS))]),
        (0.04, lambda: [say(r.choice(LEAKS))]),
        (0.03, lambda: [js(response([r_call("look_up_mesh", "{}")])), say(r.choice(LINES))]),
        (0.03, lambda: [js(response([{"type": "message", "id": "msg_1", "role": "assistant",
                                            "status": "completed",
                                            "content": [{"type": "refusal", "refusal": "I can't help with that."}]}]))]),
        (0.05, lambda: [oa_err(500, "The server had an error"), say(r.choice(LINES))]),
        (0.04, lambda: [oa_err(500, "The server had an error")] * 2),
        (0.03, lambda: [oa_err(400, "Invalid request", "invalid_request_error")]),
        (0.03, lambda: [oa_err(429, "Rate limit reached", "requests", headers={"retry-after": "0.1"}), say(r.choice(LINES))]),
        (0.03, lambda: [{"status": 200, "raw": "{not json"}] * 2),
        (0.03, lambda: [{"close": True}] * 2),
        (0.03, lambda: [{"sleep": 2.6, **say(r.choice(LINES))}, {"sleep": 2.6, **say(r.choice(LINES))}]),
        (0.03, lambda: [say("I'd mesh this with snappyHexMesh and cfMesh next time; the run goes on.")]),
        (1.0, lambda: [say(r.choice(LINES))]),
    ]
    for p, make in table:
        if roll < p:
            return make()
        roll -= p
    return [say(r.choice(LINES))]


def messages():
    out = []
    for _ in range(r.choice([0, 1, 2, 3, 5])):
        if r.random() < 0.55:
            out.append({"role": "user", "content": r.choice(WORDS[:16])})
        else:
            out.append({"role": "assistant", "content": r.choice(REPLIES)})
    if r.random() < 0.2:
        out.append({"role": "user", "content": "GEOMETRY CHECK (confirmed by the user): the part is a shell",
                    "kind": "check"})
    return out


#: interpretations bound to a session: (id, unit, basis)
INTERP = [("0a1e0000-0000-4000-8000-000000000001", "mm", "user_confirmed"),
          ("0a1e0000-0000-4000-8000-000000000002", "in", "file_declared"),
          ("0a1e0000-0000-4000-8000-000000000003", "mm", "guessed")]
INTERPRETATIONS = [i for i, _, _ in INTERP]
KINDS = ["shell", "shell + solid", "2D plane stress", "2D flow", "ECXML thermal", "drawing", "no upload"]  # (a DXF drawing is a generic upload: Opus owns it; its turns are opus_turn.rs or Python)


def session_row(kind):
    """The session's columns for a part of this kind, and the stage's stored choice (confirmed.json) or None."""
    row = {"purpose": "structural", "dimensionality": "3D", "input_kind": None, "messages": messages(),
           "intake_gate": None, "intake_patches": r.choice([None, [], [{"name": "Base", "type": "fixed"}]]),
           "geometry_source_id": STEP, "job_id": None,
           # the plan (the request card's), now and then, with its engine
           "request_txt": r.choice([None, None, None, "Static stress on the bracket, 2 mm shells", "  ",
                                    "Mesh it for CFD around the part"]),
           "mesh_engine": r.choice([None, "gmsh", "netgen", "snappy"]),
           # a study of the part's, stopped, now and then (the card's sync reads them all: card_kept leaves it to Python)
           "study": r.random() < float(e.get("STUDY_P", "0.06")),
           "user_notes": r.choice([None, [], [{"text": "2 mm near the holes", "at": 1.0}],
                                   [{"text": "keep the fillets", "at": 2.0, "faces": [{"id": "Face_3", "label": "fillet"}]}]])}
    confirmed = None
    if kind == "shell":
        row["purpose"] = r.choice(["structural", "shell", "modal"])
        confirmed = {"fea_mesh_as": "shell"}
    elif kind == "shell + solid":
        confirmed = {"fea_mesh_as": "mixed"}
    elif kind == "2D plane stress":
        row["dimensionality"] = "2D"
        row["geometry_source_id"] = r.choice([STEP, DXF])
    elif kind == "2D flow":
        row.update(purpose=r.choice(["internal_cfd", "external_cfd"]), dimensionality="2D")
    elif kind == "ECXML thermal":
        row.update(purpose=r.choice(["thermal", "electronics_cooling", None]), geometry_source_id=ECXML)
    elif kind == "drawing":
        row.update(geometry_source_id=DXF, dimensionality=r.choice(["2D", None]))
    elif kind == "no upload":
        row.update(geometry_source_id=None, purpose=r.choice([None, "structural"]))
    if row["geometry_source_id"] and r.random() < 0.3:
        # the file's unit, confirmed or declared (or a basis the model refuses): the card's unit row
        row["interpretation"] = r.choice(INTERPRETATIONS)
    if r.random() < 0.4:
        approval = r.choice([{"status": "dispatched", "payload": {"mesh_engine": "gmsh"}},
                             {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh", "purpose": "structural"},
                              "expires_at": 4e9},
                             {"status": "approved", "payload": {"mesh_engine": "gmsh"}}])
        row["intake_gate"] = {"approval": approval}
    return row, confirmed


def with_run(row):
    """The run the message meets: going (mostly), ended or none; linked or only on the dispatched approval."""
    roll = r.random()
    if roll >= float(e.get("LIVE", "0.85")):
        if r.random() < 0.5:
            row["job_id"] = r.choice(ENDED_JOBS)
            return "ended"
        return "none"
    job = r.choice(LIVE_JOBS)
    if r.random() < 0.7:
        row["job_id"] = job
        if r.random() < float(e.get("PUT_P", "0.3")):
            # a plan awaiting Proceed beside the run (the card's sync puts its card up unless the card in front holds it)
            gate = dict(row["intake_gate"] or {})
            gate["approval"] = {"status": "awaiting_confirmation", "expires_at": 4e9,
                                "payload": r.choice([{"mesh_engine": "gmsh", "purpose": "structural"},
                                                     {"mesh_engine": "netgen"}, {"repair_goal": "standalone"}])}
            row["intake_gate"] = gate
            if r.random() < 0.7:  # (the request card's plan, so the card goes up with its rows)
                row["request_txt"] = r.choice(["Static stress on the bracket, 2 mm shells", "Shell mesh, 3 mm, for modal"])
    else:
        gate = dict(row["intake_gate"] or {})
        gate["approval"] = {**(gate.get("approval") or {}), "status": "dispatched", "job_id": job}
        row["intake_gate"] = gate
    return job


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
    """A parts table shaped as cad/part_words and cad/part_features write it (plates, blocks, hole groups, bores,
    flanges, notches), and the parts model the real producer makes of it (render/part_model.model_payload over boxes
    with the holes meshed through them)."""
    nb = rr.choice([1, 1, 2, 2, 3, 4, 6])
    thin = rr.randrange(3)
    xyz, tris, names, label, table, feats, inside = [], [], [], [], [], [], {}
    cursor = [rr.uniform(-200, 200) for _ in range(3)]
    fk = 0
    for b in range(1, nb + 1):
        pid = f"Part_{b}"
        size = [rr.uniform(20, 400), rr.uniform(20, 300), rr.uniform(2, 30)]
        if rr.random() < 0.3:
            size[2] = rr.uniform(30, 200)
        ax = rr.choice([thin, thin, rr.randrange(3)])
        size[2], size[ax] = size[ax], size[2]
        lo = list(cursor)
        hi = [lo[i] + size[i] for i in range(3)]
        step = rr.randrange(3)
        cursor[step] = hi[step] + rr.choice([0.0, 0.0, 0.2, 0.5, 2.5, 3.5, 10.0, 50.0])
        if rr.random() < 0.3:
            cursor = [rr.uniform(-400, 400) for _ in range(3)]
        p, f, lab = box_mesh(lo, hi)
        base = len(xyz)
        xyz += p
        for t, l in zip(f, lab):
            tris.append(tuple(base + i for i in t))
            label.append(len(names) + l)
        names += [f"{pid}_Face_{j}" for j in range(1, 7)]
        thick = min(size)
        row = {"id": pid, "name": rr.choice(["Plate", "Bracket", "Base plate", "Flange", "Lid", "", "Body1", "Part 2",
                                             f"Plate_{b}", "Rib (thin)", "\u00d840 tube", "Br\u00fccke", "\u4e0a\u677f",
                                             f"part_{b}", "  Mounting   plate "]),
               "size_mm": [g4(x) for x in sorted(size, reverse=True)], "diag_mm": g4(math.dist([0, 0, 0], size)),
               "volume_mm3": g4(size[0] * size[1] * size[2]),
               "area_mm2": g4(2 * (size[0] * size[1] + size[1] * size[2] + size[0] * size[2])),
               "box_fill": 1.0, "faces": 6, "face_kinds": {"plane": 6}, "alike": 1}
        if rr.random() < 0.7:
            row["typical_wall_mm"], row["thinnest_wall_mm"] = g4(thick), g4(thick * 0.9)
        if rr.random() < 0.15:
            row["bore_diameters_mm"] = [rr.choice([6.6, 8.0, 22.0])]
        table.append(row)
        for _ in range(rr.choice([0, 1, 1, 2, 3])):
            fk += 1
            fid = f"Feature_{fk}"
            n = rr.choice([1, 2, 3, 4, 4, 6, 8, 12])
            d = rr.choice([5.5, 6.6, 8.0, 9.0, 11.0, 13.5, 17.0, 22.0])
            centre = [(lo[i] + hi[i]) / 2 for i in range(3)]
            rad = min(x for i, x in enumerate(size) if i != ax) * rr.uniform(0.15, 0.4)
            ring = rr.random() < 0.7
            for k in range(n):
                if ring:
                    a = 2 * math.pi * k / n + rr.choice([0.0, 0.3])
                    o = [i for i in range(3) if i != ax]
                    c = list(centre)
                    c[o[0]] += rad * math.cos(a)
                    c[o[1]] += rad * math.sin(a) * rr.choice([1.0, 1.0, 0.8])
                else:
                    c = [rr.uniform(lo[i] + d, hi[i] - d) if i != ax else centre[i] for i in range(3)]
                hp, ht = hole_mesh(c, d / 2, ax, size[ax])
                base = len(xyz)
                xyz += hp
                for t in ht:
                    tris.append(tuple(base + i for i in t))
                    label.append(len(names))
                names.append(f"{fid}_Face_{k + 1}")
            kind = rr.choice(["hole group", "hole group", "hole", "bore", "flange", "notch", "thin wall"])
            nm = f"{n} holes, {d:g} mm across" if n > 1 else f"a hole, {d:g} mm across"
            if kind == "flange":
                nm = f"a flange with {n} bolt holes"
            if kind == "thin wall":
                nm = f"thin walls (ribs or flanges), {thick:.1f} thick"
            frow = {"id": fid, "feature": True, "kind": kind, "name": nm, "count": n, "in_part": pid, "faces": n}
            if rr.random() < 0.4:
                frow["bolt"] = True
            if kind == "flange":
                frow.update(thickness_mm=g4(thick), holes=n)
            if rr.random() < 0.1:
                frow["in_part"] = rr.choice(["Part_99", "", None, pid.lower()])
            feats.append(frow)
            inside[fid] = pid
    order = [x["id"] for x in table] + [x["id"] for x in feats]
    surface = types.SimpleNamespace(xyz=np.asarray(xyz, float), tris=np.asarray(tris, np.int64), names=names,
                                    label=np.asarray(label, np.int64))
    model = model_payload(surface, order, inside=inside)
    rows = table + feats
    if rr.random() < 0.3:
        rr.shuffle(rows)
    return rows, model


#: real parts tables and their parts models, made once (the same SEED makes the same pool)
PR = random.Random(int(e.get("SEED", "43")) + 7)
PARTS_POOL = [parts_case(PR) for _ in range(int(e.get("PARTS_POOL", "30")))]


def with_parts(facts, objs):
    """A parts table in the check's facts (`part_words`, or inside the FEA measure as cad/fea_measure keeps it) and,
    mostly, the parts model beside it (parts/model.json): as made, none, cut off, without its spots, its order turned
    round, another table's, no dict, or holding a NaN (a document only Python's json.loads reads)."""
    rows, model = copy.deepcopy(r.choice(PARTS_POOL))
    if r.random() < 0.1:
        # odd values a stored table can hold
        row = r.choice(rows)
        row[r.choice(["size_mm", "typical_wall_mm", "count", "name", "bolt", "bore_diameters_mm", "in_part", "kind"])] = \
            r.choice([None, 0, 2.7, "3", "x", [], [1, 2, 3], {"a": 1}, True, "", -1, "4 mm across", [5.5]])
    seen = {"table": rows, "pictures": ["parts/model.png"], "key": f"{r.getrandbits(24):06x}", "notes": ""}
    if r.random() < 0.4:
        facts["fea_measure"] = {**(facts.get("fea_measure") or {}), "measured": True, "part_words": seen}
    else:
        facts["part_words"] = seen
    roll = r.random()
    if roll < 0.12:
        return
    if roll < 0.17:
        raw = json.dumps(model).encode()[:-3]
    elif roll < 0.22:
        raw = json.dumps({k: v for k, v in model.items() if k != "spots"}).encode()
    elif roll < 0.27:
        raw = json.dumps(dict(model, order=list(reversed(model["order"])))).encode()
    elif roll < 0.32:
        raw = json.dumps(r.choice(PARTS_POOL)[1]).encode()
    elif roll < 0.35:
        raw = json.dumps(r.choice([[1], "model", None, {}])).encode()
    elif roll < 0.37:
        raw = json.dumps(dict(model, spots=[dict(x, c=[float("nan"), 0, 0]) for x in model["spots"]] or [
            {"part": "Part_1", "c": [float("nan"), 0, 0], "r": 1.0}])).encode()
    else:
        raw = json.dumps(model).encode()
    objs["geometry_check/parts/model.json"] = raw


def store_seed(confirmed):
    """{name under sessions/{sid}/: bytes}."""
    now = time.time()
    objs = {}

    def put(name, value, sometimes=1.0):
        if r.random() > sometimes:
            return
        pick = r.random()
        if pick < 0.03:
            objs[name] = json.dumps(value).encode()[:-2]
        else:
            objs[name] = json.dumps(value).encode()

    if confirmed is not None:
        put("geometry_check/confirmed.json", confirmed)
    check = r.choice([None, None,
                      {"status": "pending", "session_id": "s", "written_at": now - 30},
                      {"status": "scouted", "progress": {"current": r.choice(["drawing the part", "naming", ""])}},
                      {"status": "ready", "proposal": {"size_mm": [120.5, 40.0, 3.25], "part": r.choice(
                          ["Bracket", "Part_1", "  Mounting   plate ", "", "part 1", "BRACKET"]),
                          "up_axis": r.choice(["Y", "z", None])}},
                      {"status": "done", "proposal": {"size_mm": [3, 1], "part": "Plate"}},
                      {"status": "ready", "facts": {"parts": {"table": [{"id": "Part_1", "name": "Plate",
                                                                          "size_mm": [10, 5, 1]}]}}},
                      {"status": "failed", "reason": "the drawing took too long"},
                      [1, 2], "scouted"])
    if r.random() < float(e.get("PARTS", "0.3")):
        check = {"status": r.choice(["ready", "ready", "done", "scouted"]), "facts": {"source_format": "step"},
                 **({"proposal": {"size_mm": [120.5, 40.0, 3.25], "part": "Bracket", "up_axis": r.choice(
                     ["Y", "z", "-x", None, "", 3])}} if r.random() < 0.8 else {})}
        with_parts(check["facts"], objs)
    if check is not None:
        put("geometry_check/scout.json", check)
    put("geometry_check/model_spec.json", r.choice([{"route": "fea", "edits": {}}, {}, [1]]), 0.08)
    put("geometry_check/parts/model.json", {"order": ["Part_1"], "points_b64": ""}, 0.04)
    put("engineer/front_card.json", {"id": "c_3f9a1b2c4d5e", "kind": r.choice(["plan"] * 8 + ["study", "family"]),
                                     "revision": 2,
                                     "state": r.choice(["waiting", "approved", "approved", "approved", "withdrawn",
                                                        "starting"]),
                                     "title": "Mesh plan", "rows": [["Size", "2 mm"]], "at": now - 30,
                                     "pressed_at": now - r.choice([5, 30, 60, 100, 115, 900]),
                                     **({"last_plan": "x"} if r.random() < 0.5 else {})}, 0.35)
    put("engineer/owed.json", {"key": f"{r.getrandbits(128):032x}", "since": now - 40, "status": "done"}, 0.1)
    if r.random() < 0.05:
        put("engineer/extras/unasked.json", ["k1"])
        put("engineer/extras/unasked-k1.json", {"kind": "run ended", "status": "done", "reply": "x", "at": now - 9,
                                                "ended": now - 5})
    return objs


#: words on a part with no run: the unit holding the check or the check being drawn (no unit, a unit, the proposal's ok,
#: a unit left to us, a go, a bare ok, words owed an answer, asking about the part's look, a flow stated)
KEPT_WORDS = ["how long will this take?", "is this a good part to mesh?", "make it finer near the holes",
              "why is it taking so long?", "can you hurry up a bit", "Wärmetauscher bitte feiner vernetzen ✓",
              "\U0001f600 any news?", "what will I get at the end?", "use quads instead", "it\"s fine", "line one\nline two",
              "the file is in mm", "metres", "it's in inches I think", "ok", "okay", "yes", "go ahead", "thanks",
              "not sure", "you choose", "no idea, use your best guess", "what does the part look like?",
              "the air flows through the inside", "around it", "thermal analysis please", "x" * 1500, "a\u0000b",
              "use snappyHexMesh next time", "is it 2D?", "stop", "proceed", "what happens next?",
              "will the mesh be fine enough for stress?", "how many elements roughly?", "can I add a note later?"]


def kept_row(row, mode):
    """A part with no run: the file's unit all the part check waits for ("unit"), or the check being drawn
    ("checking"); now and then a plan's approval (a live one is the plan step's: Python's)."""
    row["job_id"] = None
    gate = None
    if r.random() < 0.15:
        gate = {"approval": r.choice([{"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh"},
                                       "expires_at": 4e9},
                                      {"status": "invalidated", "payload": {"mesh_engine": "gmsh"}},
                                      {"status": "approved", "payload": {"mesh_engine": "gmsh"}}])}
    if mode == "unit":
        row["geometry_source_id"] = r.choice([STEP, STEP, STL, STL, STL, STL, STL, ECXML])
        row["interpretation"] = r.choice(INTERPRETATIONS) if r.random() < 0.08 else None
        uq = {"holds": r.random() < 0.85, "proposed": r.choice(["mm", "m", "in", None, "furlong"])}
        gate = {**(gate or {}), "unit_question": uq}
    else:
        if row["geometry_source_id"]:
            row["interpretation"] = r.choice(INTERPRETATIONS) if r.random() < 0.5 else None
        if r.random() < 0.1:
            gate = {**(gate or {}), "unit_question": {"proposed": "mm"}}
    row["intake_gate"] = gate


def kept_store(mode, confirmed):
    """{name under sessions/{sid}/: bytes} for a part with no run: the check (ready with its size, or being drawn
    with the naming's marker), the plan's reads the part facts make (the reading of the notes, the kept plans, the
    plan with the notes), the look at the part, the card in front."""
    now = time.time()
    objs = {}

    def put(name, value, sometimes=1.0):
        if r.random() > sometimes:
            return
        raw = json.dumps(value).encode()
        objs[name] = raw[:-2] if r.random() < 0.03 else raw

    if confirmed is not None:
        put("geometry_check/confirmed.json", confirmed)
    size = r.choice([[120.5, 40.0, 3.25], [4.7, 1.8, 1.4], [1040, 390, 290], [4700, 1800, 1400], [3, 1], "x", None])
    facts = {"size_mm": size, "unit_assumed": r.random() < 0.85, "source_format": r.choice(["stl", "step", ".GLB", ""])}
    if r.random() < 0.3:
        facts["fea_measure"] = {"counts": {"fillet": r.choice([0, 2, 5]), "hole": r.choice([0, 3])}}
    if r.random() < 0.08:
        facts["part_words"] = {"table": [{"id": "Part_1", "name": "Plate", "size_mm": [10, 5, 1]}]}
    elif r.random() < float(e.get("PARTS", "0.3")):
        with_parts(facts, objs)
    proposal = {"size_mm": size if r.random() < 0.7 else None,
                "part": r.choice(["Bracket", "Ahmed body", "Car body", "", "Duct", "city block"]),
                "flow": r.choice(["external", "internal", None]), "grounded": r.choice([True, False]),
                "up_axis": r.choice(["Z", "y", None])}
    status = r.choice(["ready", "ready", "scouted", "done"]) if mode == "unit" else \
        r.choice(["scouted", "pending", "scouted", "scouted", "pending", "ready"])
    check = {"status": status, "written_at": now - 30, "facts": facts, "proposal": proposal}
    if r.random() < 0.08:
        check.update(check_mode="thermal", thermal={"headline": "Board: a thermal model with 3 parts."})
    put("geometry_check/scout.json", r.choice([check] * 30 + [[1, 2], "scouted"]))
    if mode == "unit":
        put("geometry_check/confirmed.json", {"flow": r.choice(["internal", ""]), "part": "Duct", "grounded": None},
            0.08)
    else:
        put("geometry_check/naming.json", {"requested_at": now - r.choice([5, 30, 90, 5, 30, 150]), "purpose_text": "air over it",
                                           **({"withdrawn": True} if r.random() < 0.05 else {})}, 0.88)
    put("geometry_check/progress.json", {"naming": {"beat_at": now - 2}}, 0.2)
    put("geometry_check/part_matches.json",
        {"status": r.choice(["reading", "done", "done"]), "at": now - 10,
         **({"cost": {"after": {"plan": {"thin_walls_held": {"size_mm": 2.0, "walls": 2, "through": 0.84}}}}}
            if r.random() < 0.4 else {}),
         **({"cost_pending": True} if r.random() < 0.2 else {}),
         **({"cost_after_sizing": {"standard": "x"}} if r.random() < 0.2 else {})}, 0.35)
    zones = [{"kind": "wall", "faces": ["Face_7"], "thickness_m": 0.00168, "size_m": 0.0007, "at_m": [0.01, 0.02, 0.0]},
             {"kind": "wall_spot", "faces": ["Face_3", "Face_4"], "thickness_m": 0.0025, "size_m": 0.0012}]
    put("geometry_check/fea_plans.json", {"full": {"zones": zones[:r.choice([1, 2])]}}, 0.3)
    put("geometry_check/fea_plan_with_notes.json", {"zones": zones[1:], "at": now}, 0.15)
    put("geometry_check/part_understanding.json", {"summary": "A flat bracket with two holes.",
                                                   "features": ["two holes"], "views_used": ["iso", "top"],
                                                   "confidence": "medium"}, 0.25)
    put("geometry_check/model_spec.json", r.choice([{"route": "fea", "edits": {}}, {}]), 0.05)
    put("engineer/front_card.json", {"id": "c_3f9a1b2c4d5e", "kind": "plan", "revision": 2,
                                     "state": r.choice(["waiting", "approved", "withdrawn"]),
                                     "title": "Mesh plan", "rows": [["Size", "2 mm"]], "at": now - 30}, 0.15)
    return objs


CHECK_FAILED_LINE = "The part check did not finish. Check it again, or carry on without it."
#: words on a part whose words reach the hold: asking for the check again, going on without it, owed an answer or not
HOLD_WORDS = KEPT_WORDS + ["Check again", "check again", "retry", "try the check again", "run it again please",
                           "Carry on without the part check", "carry on", "ok", "thanks", "ok thanks", "\U0001f44d",
                           "Check\u00a0again!", "please check it again", "go on without it", "fine", "sure"]
#: the purpose question (CFDREQ-37: a typed answer to it, with the naming due, is said back in one sentence the intake's
#: model writes under a guard, before the hold's line)
PURPOSE_ASKED = "What are you meshing this for?"
#: typed answers to it (a route, a flow, an analysis, a shell asked for, a question)
PURPOSE_WORDS = ["CFD, external aero over this car", "it goes through it, it is a pipe", "FEA on this",
                 "stress analysis of this bracket", "FEA shell mesh for static stress", "a modal one please",
                 "cooling for the electronics in this box", "buckling check of the column", "CFD please",
                 "  FEA, thermal stress  ", "the air flows through the inside", "CFD or FEA?", "Strömung außen herum"]
#: replies that leave the asked unit to us (with the part not measured yet: the stage proposes it, and the hold's line
#: carries the note, UNIT-6)
LEAVE_WORDS = ["not sure - use your best guess", "I don't know", "you choose", "no idea, use your best guess"]
#: both at once: the unit left to us and a typed purpose (the note with the said-back sentence; on an FEA solid the
#: sentence is the whole line, the note after it)
BOTH_WORDS = ["not sure, CFD around it", "no clue, FEA on this", "not sure - stress analysis",
              "I dont know, use your best guess - its CFD through the pipe", "not sure, you choose - FEA please"]
HOLD_WORDS = HOLD_WORDS + PURPOSE_WORDS + LEAVE_WORDS + BOTH_WORDS
#: the intake model's said-back sentences (CFDREQ-37): ones the guard lets through and ones it refuses (another route, a
#: question, a number, the next step's line, an exclamation, too long), quoted or spaced
ACKS = ["Okay, a CFD mesh with the flow around the part.", "Okay, a CFD mesh with the flow through the part.",
        "Right, an FEA mesh for a static stress analysis.", "\u201cOkay, an FEA shell mesh.\u201d",
        "  \"Okay, an FEA mesh for a vibration (modal) analysis.\"  ", "Okay, an electronics cooling case.",
        "All right, an FEA mesh for a buckling analysis.", "Okay, a CFD mesh!", "Is that a CFD mesh?",
        "Okay, a 2 mm CFD mesh.", "Sure, CFD - press Proceed when it is ready.", "Okay, an FEA mesh.",
        "Okay, an FEA shell mesh - the file holds surfaces only, with no closed solid.", "Okay, CFD " + "very " * 40,
        "Okay, a CFD mesh around the part, not an FEA one.", "D'accord, un maillage CFD autour de la pièce.",
        "Okay,\n  a   CFD   mesh\twith the flow around the part."]


def hold_row(row):
    """A part with no run whose words reach the hold: the unit bound to the session (mostly), now and then the
    check-failed line in the conversation with answers after it, or the purpose question last."""
    row["job_id"] = None
    gate = None
    if r.random() < 0.1:
        gate = {"approval": r.choice([{"status": "invalidated", "payload": {"mesh_engine": "gmsh"}},
                                      {"status": "approved", "payload": {"mesh_engine": "gmsh"}}])}
    if row["geometry_source_id"]:
        row["interpretation"] = r.choice(INTERPRETATIONS[:2] * 4 + INTERPRETATIONS[2:]) if r.random() < 0.85 else None
    row["intake_gate"] = gate
    if r.random() < 0.4:
        row["messages"] = row["messages"] + [{"role": "assistant", "content": r.choice(
            [CHECK_FAILED_LINE] * 4 + [" " + CHECK_FAILED_LINE + "\n", CHECK_FAILED_LINE.upper()])}] + r.choice(
            [[], [], [{"role": "user", "content": "check again"}], [{"role": "user", "content": "go on"}],
             [{"role": "user", "content": "  "}], [{"role": "user", "content": "Retry"},
                                                   {"role": "assistant", "content": "ok"}]])
    if r.random() < float(e.get("PURPOSE_P", "0.2")):
        row["messages"] = row["messages"] + [{"role": "assistant", "content": r.choice(
            [PURPOSE_ASKED, "Your part is in.\n\n" + PURPOSE_ASKED])}]
    if row["geometry_source_id"] and r.random() < 0.2:
        # the unit question asked and not answered (no unit bound, not holding the check): a reply that leaves it to us
        # before the part is measured goes to the stage, the note said with the hold's line
        row["interpretation"] = None
        row["intake_gate"] = {**(gate or {}), "unit_question": r.choice(
            [{"proposed": "mm"}, {"proposed": "in", "holds": False}, {"asked_at": 1.0}])}


def hold_store(confirmed, due=False):
    """{name under sessions/{sid}/: bytes} for a part whose words reach the hold: the check pending, scouted, ready or
    failed for each reason (with its one rerun or not), the naming's marker (none: the naming is due), the worker's
    beats, a thermal check with its headline, a parts table, the confirmation now and then. `due`: the purpose question
    was asked last, so the naming is mostly due (no marker), now and then over a CAD file with no closed solid (SURF-20:
    the check's reading the said-back sentence is told) or with Opus's stage marker."""
    now = time.time()
    objs = {}

    def put(name, value, sometimes=1.0):
        if r.random() > sometimes:
            return
        raw = json.dumps(value).encode()
        objs[name] = raw[:-2] if r.random() < 0.03 else raw

    if confirmed is not None:
        put("geometry_check/confirmed.json", confirmed, 0.15)
    status = r.choice(["failed"] * 5 + ["pending"] * 3 + ["scouted"] * 3 + ["ready"]) if not due or r.random() < 0.2 \
        else r.choice(["pending", "scouted"])
    s = {"status": status, "session_id": "s", "written_at": r.choice([now - 30, now - 5, now - 250, now - 4000,
                                                                      now - 90000])}
    if r.random() < 0.6:
        s["facts"] = {"size_mm": [120.5, 40.0, 3.25], "unit_assumed": r.random() < 0.3, "source_format": "step"}
        if r.random() < 0.25:
            with_parts(s["facts"], objs)
    if r.random() < 0.6:
        s["proposal"] = {"size_mm": [120.5, 40.0, 3.25], "part": r.choice(["Bracket", "Plate", ""]),
                         "up_axis": r.choice(["Z", "y", None])}
    if status == "failed" or r.random() < 0.05:
        s["reason"] = r.choice(["the worker drawing your part stopped", "the worker naming your part stopped"] * 2 +
                               ["the drawing took too long", "the geometry check could not be started: no worker",
                                "OCP: the file could not be read", None, ""])
        if r.random() < 0.6:
            s["retry"] = r.choice(["scout", "naming", "other", None])
        if r.random() < 0.5:
            s["step"] = r.choice(["scout", "naming"])
        if r.random() < 0.35:
            s["auto_rerun"] = r.choice([now - 100, True])
    if r.random() < 0.1:
        s.update(check_mode="thermal", thermal=r.choice([{"headline": "Board: a thermal model with 3 parts"},
                                                         {"headline": "Set-top box, vented."}, {"headline": ""}, {}]))
    if due and r.random() < 0.35:
        s["facts"] = {"source_format": r.choice(["step", "STEP", "iges", "stl", "brep"]), "solids": r.choice([0, 0, 0, 1, "0", 0.0]),
                      **r.choice([{}, {}, {"validity": {"kind": "triangles"}}, {"fea_measure": {"measured": True}},
                                  {"fea_measure": {"measured": True, "surface": {"kind": "surface"}}}])}
    if due and r.random() < 0.05:
        put("geometry_check/opus_stage.json", {})
    put("geometry_check/scout.json", r.choice([s] * 40 + [[1, 2], "scouted"]))
    if r.random() < (0.15 if due else 0.45):
        q = {"session_id": "s", "purpose_text": r.choice(["Structural FEA of the solid.", "air over it"]),
             "requested_at": r.choice([now - 5, now - 30, now - 400, now - 5000])}
        if r.random() < 0.15:
            q["withdrawn"] = True
        put("geometry_check/naming.json", q)
    if r.random() < 0.35:
        beat = {"beat_at": r.choice([now - 2, now - 3, now - 500, now - 4000]), "step": "drawing"}
        if r.random() < 0.3:
            beat["ended_at"] = now - 10
        if r.random() < 0.5:
            beat["picked_at"] = r.choice([now - 5, now - 2000])
        put("geometry_check/progress.json", {r.choice(["scout", "naming"]): beat})
    put("geometry_check/part_understanding.json", {"summary": "A flat bracket with two holes.",
                                                   "features": ["two holes"], "views_used": ["iso", "top"],
                                                   "confidence": "medium"}, 0.15)
    put("engineer/front_card.json", {"id": "c_3f9a1b2c4d5e", "kind": "plan", "revision": 2,
                                     "state": r.choice(["waiting", "approved", "withdrawn"]),
                                     "title": "Mesh plan", "rows": [["Size", "2 mm"]], "at": now - 30}, 0.1)
    return objs


def body_of(sid, mode="running", row=None):
    words = WORDS if mode == "running" else HOLD_WORDS if mode == "hold" else KEPT_WORDS
    if mode == "hold" and row and r.random() < 0.6:
        # mostly an answer to what was asked last: the purpose question, or the unit question left to us
        last = next((m["content"] for m in reversed(row["messages"]) if m.get("role") == "assistant"), "")
        unit = bool((row.get("intake_gate") or {}).get("unit_question"))
        if last.endswith(PURPOSE_ASKED):
            words = BOTH_WORDS if unit and r.random() < 0.5 else PURPOSE_WORDS
        elif unit:
            words = LEAVE_WORDS + BOTH_WORDS[:1]
    b = {"session_id": sid, "content": r.choice(words)}
    pick = r.random()
    if pick < 0.08:
        b["context"] = {"build": 2}
    elif pick < 0.12:
        b["attachments"] = []
    return json.dumps(b, ensure_ascii=r.random() < 0.5).encode()


def counts():
    return {k.decode(): int(Q.get(k) or 0) for k in Q.scan_iter(f"{PREFIX}rl:*")}


def counted_since(before):
    after, out = counts(), {}
    for k in after:
        d = after[k] - before.get(k, 0)
        if d:
            name = re.sub(r"\d{6,}", "<minute>", k)
            out[name] = out.get(name, 0) + d
    return out


def objects(prefix):
    out = {}
    for o in store.list_objects(BUCKET, prefix=prefix, recursive=True):
        out[o.object_name] = store.get_object(BUCKET, o.object_name).read()
    return out


def wipe(prefix):
    for name in objects(prefix):
        store.remove_object(BUCKET, name)


def control(path, payload=None):
    req = urllib.request.Request(f"http://127.0.0.1:{FAKE}/_control/{path}",
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def queues():
    """Every Celery queue (the part check's scout and naming, the engineer's reading): each message decoded, its
    origin, reply_to (the publishing thread's own id), delivery tag and fresh uuids blanked, seeded ids kept."""
    out = {}
    for k in sorted(x.decode() for x in Q.scan_iter("*")):
        if k.startswith(("_kombu", "job:")) or "inference" in k or ":turns:" in k or Q.type(k) != b"list":
            continue
        msgs = []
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
        # (an Opus part's turn key, uuid4 hex, as <key>: another check compares those turns)
        out[k] = blank(re.sub(r'("(?:requested_at|written_at|auto_rerun|since)": )[0-9.e+-]+', r"\1<t>", text))
    return out


def clear_queues():
    for k in [x.decode() for x in Q.scan_iter("*")]:
        if not k.startswith(("_kombu", "job:")) and "inference" not in k and Q.type(k) == b"list":
            Q.delete(k)


def telemetry():
    out = {}
    for k in sorted(Q.keys("*inference*")):
        if Q.type(k) == b"list":
            out[k.decode()] = [{f: v for f, v in json.loads(x).items() if f not in TIMING} for x in Q.lrange(k, 0, -1)]
            Q.delete(k)
    return out


def cache():
    out = []
    for name, raw in sorted(objects("decision-cache/").items()):
        rec = json.loads(raw)
        rec.pop("stored_at", None)
        out.append((name, rec))
    return out


KEY = re.compile(r"\b[0-9a-f]{32}\b")
FRESH_CARD = re.compile(r"\bc_(?!3f9a1b2c4d5e\b)[0-9a-f]{12}\b")


def blank(text):
    """The turn keys (uuid4 hex: an Opus part's turn, which another check compares) as <key>, the times they write as
    <t>."""
    text = KEY.sub("<key>", text)
    # a plan card put up anew by the card read (card_rule.put_up's `c_` + 12 random hex): the seeded card keeps its id
    # (agent UU)
    text = FRESH_CARD.sub("c_<new>", text)
    return re.sub(r'("(?:since|at|ended|requested_at|written_at|auto_rerun|withdrawn_at)": )[0-9.e+-]+', r"\1<t>", text)


WAITED = re.compile(r'\\"seconds_this_message_has_waited\\": (\d+)')


def timeless(side):
    """`left()`'s result with the waited seconds set aside in the provider requests and the cache records' key and
    hashes left out."""
    row, objs, asked, unused, cached, tele, celery = side
    asked = json.loads(WAITED.sub(r'\\"seconds_this_message_has_waited\\": <s>', json.dumps(asked)))
    cached = sorted((json.dumps({k: v for k, v in rec.items() if k not in ("key", "prompt", "inputs")}, sort_keys=True)
                     for _, rec in cached))
    return row, objs, asked, unused, cached, tele, celery


def ask(port, body, sid):
    """(status, content type, body, what was pushed on the part's channel: the card's sync after the turn tells the
    page of a card put up or taken back)."""
    sub = Q.pubsub()
    sub.subscribe(f"chat:{sid}:live")
    sub.get_message(timeout=1.0)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/message", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-User-Id": ME})
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    answer = (res.status, res.headers.get("Content-Type"), blank(res.read().decode("utf-8", "replace")))
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(blank(m["data"].decode("utf-8", "replace")))
    sub.close()
    return answer + (pushed,)


def ask_card(port, sid):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/card/{sid}", method="GET",
                                 headers={"X-User-Id": ME})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.read().decode("utf-8", "replace")


async def apply(db, sid, row, objs, times):
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, user_notes = $10::jsonb, "
        "geometry_interpretation_id = $12, request_txt = $13, mesh_engine = $14, updated_at = $11 WHERE id = $1",
        uuid.UUID(sid), row["purpose"],
        row["dimensionality"], row["input_kind"], json.dumps(row["messages"]), j(row["intake_gate"]),
        j(row["intake_patches"]), uuid.UUID(row["geometry_source_id"]) if row["geometry_source_id"] else None,
        uuid.UUID(row["job_id"]) if row["job_id"] else None, j(row["user_notes"]),
        datetime.datetime.fromisoformat(SEEDED_AT), uuid.UUID(row["interpretation"]) if row.get("interpretation") else None,
        row.get("request_txt"), row.get("mesh_engine"))
    stid = f"st_it{uuid.uuid5(uuid.NAMESPACE_URL, sid).hex[:12]}"
    await db.execute("DELETE FROM study_rounds WHERE study_id = $1", stid)
    await db.execute("DELETE FROM studies WHERE id = $1", stid)
    if row.get("study"):
        await db.execute("INSERT INTO studies (id, session_id, owner_id, organization_id, kind, name, status, aim, limits, "
                         "vary, worker_mode, plan, budget_builds, used_builds, estimate, card_numbers, best, user_cells, "
                         "ended_hook, started_at, ended_at, created_at, updated_at) VALUES ($1, $2, 'recorder-user', $3, "
                         "'study', 'Sweep', 'stopped', 'null', '[]', '[]', 'fix', '', 40, 0, 'null', '[]', 'null', NULL, "
                         "true, now(), now(), now(), now())", stid, uuid.UUID(sid), uuid.UUID(ORG))
    # the runs' times a whole number of minutes before now (Python and Rust each read their own now)
    for job, (started, created, attempt) in times.items():
        await db.execute("UPDATE simulation_jobs SET started_at = CASE WHEN $2::int IS NULL THEN NULL ELSE "
                         "now() - make_interval(mins => $2::int) END, created_at = now() - make_interval(mins => $3::int), "
                         "current_attempt = $4 WHERE id = $1", uuid.UUID(job), started, created, attempt)
    wipe(f"sessions/{sid}/")
    wipe("decision-cache/")
    clear_queues()
    for name, raw in objs.items():
        store.put_object(BUCKET, f"sessions/{sid}/{name}", io.BytesIO(raw), len(raw))
    telemetry()
    control("log")
    return await db.fetchval("SELECT updated_at FROM chat_sessions WHERE id = $1", uuid.UUID(sid))


async def left(db, sid, stamped):
    row = await db.fetchrow("SELECT messages::text AS m, job_id::text AS j, intake_gate::text AS g, "
                            "updated_at <> $2 AS touched FROM chat_sessions WHERE id = $1", uuid.UUID(sid), stamped)
    objs = {blank(k): blank(v.decode("utf-8", "replace")) for k, v in objects(f"sessions/{sid}/").items()}
    log = control("log")
    asked = [(q["method"], q["path"], q.get("headers"), q.get("body")) for q in log["requests"]]
    return (blank(row["m"]), row["j"], row["g"], row["touched"]), objs, asked, log.get("unused"), cache(), telemetry(), \
        queues()


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    if e.get("STUDIES_AWAY", "1") == "1":
        # the seed's studies on two of the caller's parts would leave every card sync there to Python: they are moved to
        # a part this check does not ask about (STUDY_P seeds a study of the part's now and then instead)
        await db.execute("UPDATE studies SET session_id = '0a5e0000-0000-4000-8000-000000000005' WHERE session_id = ANY($1::uuid[]) "
                         "AND id NOT LIKE 'st_it%'", [uuid.UUID(x) for x in OWN])
    # uploads Opus has no path for: a whole thermal model and a drawing
    for sid_, name, suffix in ((ECXML, "Board.ecxml", ".ecxml"), (DXF, "Plate.dxf", ".dxf")):
        await db.execute("INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, "
                         "object_key, sha256, size_bytes, created_at) VALUES ($1, 'recorder-user', $2, $3, $4, $5, "
                         "repeat('e', 64), 1024, now()) ON CONFLICT (id) DO NOTHING", uuid.UUID(sid_), uuid.UUID(ORG),
                         name, suffix, f"sources/x/{name}")
    for iid, unit, basis in INTERP:
        await db.execute("INSERT INTO geometry_interpretations (id, owner_id, geometry_source_id, unit, scale_to_metres, "
                         "basis, evidence, created_at, organization_id) VALUES ($1, 'recorder-user', $2, $3, 0.001, $4, "
                         "'', now(), $5) ON CONFLICT (id) DO NOTHING", uuid.UUID(iid), uuid.UUID(STEP), unit, basis,
                         uuid.UUID(ORG))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/chat/message" in l]
    card_lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/chat/card/" in l]
    cards = {}
    bad, asked_n, by, statuses, tally = 0, 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "200"))):
        sid = r.choice(OWN)
        kind = r.choice(KINDS)
        row, confirmed = session_row(kind)
        mode = r.choices(["running", "unit", "checking", "hold"],
                         weights=[float(e.get(w, d)) for w, d in (("RUN_W", "0.3"), ("UNIT_W", "0.35"),
                                                                    ("CHECK_W", "0.35"), ("HOLD_W", "0.3"))])[0]
        if mode == "running":
            ran = with_run(row)
            objs = store_seed(confirmed)
        elif mode == "hold":
            hold_row(row)
            ran = mode
            last = next((m["content"] for m in reversed(row["messages"]) if m.get("role") == "assistant"), "")
            # (the purpose question last: the naming mostly due; the unit question alone keeps the ordinary mix - failed
            # checks with their reruns, so the note before a step run again, waits and namings due)
            objs = hold_store(confirmed, due=last.endswith(PURPOSE_ASKED))
        else:
            kept_row(row, mode)
            ran = mode
            objs = kept_store(mode, confirmed)
        times = {j: (r.choice([None, 0, 3, 17, 125]), r.choice([1, 4, 30, 200]), r.choice([0, 1, 1, 2]))
                 for j in LIVE_JOBS}
        body = body_of(sid, mode, row)
        queue = answers(mode)
        card_first = r.random() < float(e.get("CARD_FIRST", "0.5"))
        front0 = objs.get("engineer/front_card.json")
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            stamped = await apply(db, sid, row, objs, times)
            control("script", {"responses": queue})
            # the part's card read first (GET /chat/card/{sid}: card_press.current on a kept part), then the message
            if card_first:
                ch = len(card_lines())
                card_answer = await asyncio.to_thread(ask_card, port, sid)
                # (a card put up anew: its random id and the time it went up blanked, as the turn's own objects are)
                card_answer = (card_answer[0], blank(card_answer[1]))
                card_store = {blank(k): blank(v.decode("utf-8", "replace")) for k, v in objects(f"sessions/{sid}/").items()}
                cards[port] = (card_answer, card_store, len(card_lines()) == ch)
            else:
                cards[port] = ((0, ""), {}, True)
            had = len(lines())
            c0 = counts()
            answer = await asyncio.to_thread(ask, port, body, sid)
            await asyncio.sleep(0.2)
            got.append((answer, await left(db, sid, stamped), len(lines()) == had, counted_since(c0)))
        (pa, pl, _, pc), (ra, rl, by_rust, rc) = got
        (pca, pcs, _), (rca, rcs, card_rust) = cards[int(e["PY_PORT"])], cards[int(e["RS_PORT"])]
        ck = ("card not read first" if not card_first else
              f"card read: Rust answered {rca[0]}" if card_rust else f"card read: Python answered {pca[0]}")
        by[ck] = by.get(ck, 0) + 1
        if (pca[0], pca[1], pcs) != (rca[0], rca[1], rcs) if card_rust else pca[0] != rca[0]:
            bad += 1
            print("DIFF card", rnd, sid, kind, "\n  python", pca[0], pca[1][:1500], "\n  rust  ", rca[0], rca[1][:1500])
            if pcs != rcs:
                print("  store differs:", sorted(set(pcs.items()) ^ set(rcs.items()))[:6])
        asked_n += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        by[k] = by.get(k, 0) + 1
        by[f"{k} ({kind}, run {'going' if ran in LIVE_JOBS else ran})"] = \
            by.get(f"{k} ({kind}, run {'going' if ran in LIVE_JOBS else ran})", 0) + 1
        if pc != rc:
            bad += 1
            print("DIFF counted", rnd, sid, "\n  python", pc, "\n  rust  ", rc)
        raw_check = objs.get("geometry_check/scout.json", b"")
        if b'"part_words": {"table": [{' in raw_check:
            has_model = "geometry_check/parts/model.json" in objs
            pk = (f"parts table{' + model' if has_model else ''} ({mode}): "
                  f"{'Rust' if by_rust else 'Python'} answered {ra[0] if by_rust else pa[0]}")
            tally[pk] = tally.get(pk, 0) + 1
        if mode == "hold":
            # what Python said on each hold round, and who answered it on the Rust side
            said = (json.loads(pa[2]).get("reply") or "") if pa[0] == 200 else ""
            cls = (f"status {pa[0]}" if pa[0] != 200 else "the check-failed line" if CHECK_FAILED_LINE in said else
                   "a hold line" if said.startswith("GEOMETRY CHECK") or "proposed from the part's size" in said else
                   "another reply")
            if "proposed from the part's size" in said:
                cls += " with the unit's note"
            if any("Write the sentence for this answer" in json.dumps(q[3]) for q in pl[2]):
                cls += f" said back (the sentence asked {len(pl[2])}x)"
            elif len(pl[2]):
                cls += f" (model asked {len(pl[2])}x)"
            hk = f"hold, Python said {cls}: {'Rust' if by_rust else 'Python'} answered"
            tally[hk] = tally.get(hk, 0) + 1
            if e.get("SHOW_LEFT") and not by_rust and ("said back" in cls or "note" in cls):
                print("LEFT", rnd, kind, row["geometry_source_id"], row.get("interpretation"), row["intake_gate"],
                      sorted(objs), body[:100], "->", said[:200])
        if not card_first and pa[0] == 200:
            # what the card's sync after the turn did (the front card before and after, on the Python side)
            after = pl[1].get(f"sessions/{sid}/engineer/front_card.json")
            def card_of(raw):
                try:
                    got = json.loads(raw.replace("<t>", "0")) if raw else None
                except ValueError:
                    return None
                return got if isinstance(got, dict) else None
            was, now_ = card_of(front0.decode("utf-8", "replace") if front0 else None), card_of(after)
            sync = ("put up" if now_ and now_.get("kind") == "plan" and (not was or now_.get("revision") != was.get("revision"))
                    and now_.get("state") == "waiting" else
                    "taken back" if now_ and was and now_.get("state") == "withdrawn" and was.get("state") != "withdrawn"
                    else "nothing")
            if sync == "put up":
                sync += " with rows" if now_.get("rows") else " (no rows)"
            sk = f"the turn's card sync: {sync}, {'Rust' if by_rust else 'Python'} answered"
            tally[sk] = tally.get(sk, 0) + 1
        if not by_rust:
            if pa[0] != ra[0]:
                bad += 1
                print("DIFF status", rnd, sid, body[:120], "\n  python", pa[0], pa[2][:300], "\n  rust  ", ra[0], ra[2][:300])
            continue
        n_asked = len(pl[2])
        tally[f"provider asked {n_asked}x ({mode})"] = tally.get(f"provider asked {n_asked}x ({mode})", 0) + 1
        if pa[0] == 200 and mode == "hold":
            said = json.loads(pa[2]).get("reply") or ""
            what = ("the check-failed line" if CHECK_FAILED_LINE in said else
                    "queued: " + ", ".join(k for k, v in pl[6].items() if v != "[]") if any(
                        v != "[]" for v in pl[6].values()) else "the line alone")
            if any("Write the sentence for this answer" in json.dumps(q[3]) for q in pl[2]):
                what += f", said back (model asked {n_asked}x)"
            if "proposed from the part's size" in said:
                what += ", with the unit's note"
            tally[f"Rust hold: {what}"] = tally.get(f"Rust hold: {what}", 0) + 1
        if pa[0] == 200 and mode not in ("running", "hold"):
            got_body = json.loads(pa[2])
            opus = got_body.get("engineer_reply") or got_body.get("reply_later")
            what = "an Opus part's turn" if opus else f"{mode} reply by the writer"
            tally[f"Rust: {what}"] = tally.get(f"Rust: {what}", 0) + 1
        if e.get("SHOW"):
            print("ROUND", rnd, mode, kind, n_asked, body[:80], "->", pa[2][:300])
        if pa[0] == 200 and json.loads(pa[2]).get("reply") == ("The mesh is still being made; its progress shows here, "
                                                               "and nothing in this run can change now. Once it finishes: "
                                                               "To go again, say so in this chat, with anything to change "
                                                               "first; the new run starts when you press Proceed on its "
                                                               "card. To mesh a different file, start a new session."):
            tally["the authority's line"] = tally.get("the authority's line", 0) + 1
        if pa[0] == 200 and json.loads(pa[2]).get("card"):
            tally["with a card"] = tally.get("with a card", 0) + 1
        # the note's "seconds_this_message_has_waited" counts from when the message reached the app to when the note
        # is made: a clock reading (rounded seconds). When the two sides read it differently (Python took 0.5 s more,
        # say), it is set aside in the provider requests and, since it moves the request's hashes, the decision-cache
        # records are compared without their key and hashes; such rounds are counted apart
        waited = [sorted(set(WAITED.findall(json.dumps(x[2])))) for x in (pl, rl)]
        if waited[0] != waited[1]:
            tally["waited seconds read differently"] = tally.get("waited seconds read differently", 0) + 1
            pl, rl = timeless(pl), timeless(rl)
        if (pa, pl) != (ra, rl):
            bad += 1
            if bad < 12:
                print("DIFF", rnd, sid, kind, body[:160])
                for what, x, y in (("answer", pa, ra), ("row", pl[0], rl[0]), ("store", pl[1], rl[1]),
                                   ("provider", pl[2], rl[2]), ("unused", pl[3], rl[3]), ("cache", pl[4], rl[4]),
                                   ("telemetry", pl[5], rl[5]), ("celery", pl[6], rl[6])):
                    if x != y:
                        print(f"  {what}:\n    python {str(x)[:2500]}\n    rust   {str(y)[:2500]}")
    await db.close()
    print(f"asked {asked_n}, statuses {statuses}, differ {bad}; {by}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
