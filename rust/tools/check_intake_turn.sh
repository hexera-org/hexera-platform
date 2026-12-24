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
# Two more kinds of round (RUN_W / UNIT_W / CHECK_W weigh the three) seed a part with no run: the file's unit all the
# part check waits for (`_settle_unit_that_holds` -> `_before_route_reply` -> `reply_writer.unit_holds`, the unit question
# after the reply), or the check being drawn with the naming's marker (`_settle_geometry_hold` "wait" ->
# `_while_checking_reply` -> `reply_writer.while_checking`), with the check's size and unit reading, the plan's reads the
# part facts make (the reading of the notes, the kept plans, the plan with the notes), the look at the part, a thermal
# check, a parts table, a live approval, a declared or converted unit, a check queued, ready or unreadable, and words that
# are no unit, a unit, an ok, a unit left to us, a go, a flow, or owed no answer. The same message
# is then asked of the Python API alone and of the Rust front door, the session, the jobs, the store and the decision
# cache written again between the two. Compared: status and body; the session's messages and whether it was updated;
# every object under the session's store prefix; the provider requests both sides made (method, path, the headers that
# matter, the body); the decision-cache records written (stored_at left out); the inference telemetry (timings left
# out); the net rate-limit count. A message Rust leaves to Python is answered by Python on both sides: only its status
# is compared, and it is counted apart.
# Each round also reads the part's card first (`GET /api/v1/chat/card/{sid}`, card_press.current: on a kept part the
# older routes' card sync, writing nothing or putting the plan's card up or taking it back): status, body and the store
# compared when Rust answered, the status alone when Python did.
# Needs the recording stack up. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18354}" PY_PORT="${PY_PORT:-18322}" RS_PORT="${RS_PORT:-18422}"
IT_ENV="$(mktemp -p "$LOGS" intake-turn-env.XXXX)"
# a made-up key, every provider and the web search at the fake one; two short attempts on the intake route (the chat
# writer's), small backoffs, breakers that never open across rounds, the decision cache as deployed (reuse)
{ grep -v '^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|WEB_SEARCH\)_BASE_URL=\|^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|TAVILY\)_API_KEY=\|^MESH_API_KEY=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_\|^AI_DECISION_CACHE=' "$ENV_FILE"
  for p in OPENAI ANTHROPIC DEEPINFRA; do
    case $p in ANTHROPIC) echo "ANTHROPIC_BASE_URL=http://127.0.0.1:$FAKE/anthropic";;
      *) echo "${p}_BASE_URL=http://127.0.0.1:$FAKE/$(echo $p | tr A-Z a-z)/v1";; esac
    echo "${p}_API_KEY=test-key"
  done
  echo "WEB_SEARCH_BASE_URL=http://127.0.0.1:$FAKE/search"; echo 'TAVILY_API_KEY='
  echo 'INTAKE_MAX_ATTEMPTS=2'; echo 'INTAKE_TIMEOUT=2.0'; echo 'INTAKE_BACKOFF_BASE=0.05'; echo 'INTAKE_BACKOFF_MAX=0.1'
  echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; } > "$IT_ENV"
set -a; . "$IT_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$IT_ENV" FALLBACKS="$LOGS/intake-turn-fallbacks.log" ROOT FAKE PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
setsid "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/it-fake.log" 2>&1 & FK=$!
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/it-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "$ROOT/rust/app/target/debug/run_api" >"$LOGS/it-rust.log" 2>&1 & RS=$!
trap 'kill -TERM -- -$FK -$PY -$RS 2>/dev/null || true; sleep 1; kill -KILL -- -$FK -$PY -$RS 2>/dev/null || true; rm -f "$IT_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, datetime, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
import asyncpg
import redis
from minio import Minio
from model_scenarios import js, oa_err, r_call, r_text, response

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


def answers():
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
    else:
        gate = dict(row["intake_gate"] or {})
        gate["approval"] = {**(gate.get("approval") or {}), "status": "dispatched", "job_id": job}
        row["intake_gate"] = gate
    return job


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
    if check is not None:
        put("geometry_check/scout.json", check)
    put("geometry_check/model_spec.json", r.choice([{"route": "fea", "edits": {}}, {}, [1]]), 0.08)
    put("geometry_check/parts/model.json", {"order": ["Part_1"], "points_b64": ""}, 0.04)
    put("engineer/front_card.json", {"id": "c_3f9a1b2c4d5e", "kind": "plan", "revision": 2,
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


def body_of(sid, mode="running"):
    b = {"session_id": sid, "content": r.choice(WORDS if mode == "running" else KEPT_WORDS)}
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


def blank(text):
    """The turn keys (uuid4 hex: an Opus part's turn, which another check compares) as <key>, the times they write as
    <t>."""
    text = KEY.sub("<key>", text)
    return re.sub(r'("(?:since|at|ended)": )[0-9.e+-]+', r"\1<t>", text)


WAITED = re.compile(r'\\"seconds_this_message_has_waited\\": (\d+)')


def timeless(side):
    """`left()`'s result with the waited seconds set aside in the provider requests and the cache records' key and
    hashes left out."""
    row, objs, asked, unused, cached, tele = side
    asked = json.loads(WAITED.sub(r'\\"seconds_this_message_has_waited\\": <s>', json.dumps(asked)))
    cached = sorted((json.dumps({k: v for k, v in rec.items() if k not in ("key", "prompt", "inputs")}, sort_keys=True)
                     for _, rec in cached))
    return row, objs, asked, unused, cached, tele


def ask(port, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/message", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-User-Id": ME})
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.headers.get("Content-Type"), blank(res.read().decode("utf-8", "replace"))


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
        "geometry_interpretation_id = $12, updated_at = $11 WHERE id = $1", uuid.UUID(sid), row["purpose"],
        row["dimensionality"], row["input_kind"], json.dumps(row["messages"]), j(row["intake_gate"]),
        j(row["intake_patches"]), uuid.UUID(row["geometry_source_id"]) if row["geometry_source_id"] else None,
        uuid.UUID(row["job_id"]) if row["job_id"] else None, j(row["user_notes"]),
        datetime.datetime.fromisoformat(SEEDED_AT), uuid.UUID(row["interpretation"]) if row.get("interpretation") else None)
    # the runs' times a whole number of minutes before now (Python and Rust each read their own now)
    for job, (started, created, attempt) in times.items():
        await db.execute("UPDATE simulation_jobs SET started_at = CASE WHEN $2::int IS NULL THEN NULL ELSE "
                         "now() - make_interval(mins => $2::int) END, created_at = now() - make_interval(mins => $3::int), "
                         "current_attempt = $4 WHERE id = $1", uuid.UUID(job), started, created, attempt)
    wipe(f"sessions/{sid}/")
    wipe("decision-cache/")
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
    return (blank(row["m"]), row["j"], row["g"], row["touched"]), objs, asked, log.get("unused"), cache(), telemetry()


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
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
        mode = r.choices(["running", "unit", "checking"],
                         weights=[float(e.get(w, d)) for w, d in (("RUN_W", "0.3"), ("UNIT_W", "0.35"),
                                                                    ("CHECK_W", "0.35"))])[0]
        if mode == "running":
            ran = with_run(row)
            objs = store_seed(confirmed)
        else:
            kept_row(row, mode)
            ran = mode
            objs = kept_store(mode, confirmed)
        times = {j: (r.choice([None, 0, 3, 17, 125]), r.choice([1, 4, 30, 200]), r.choice([0, 1, 1, 2]))
                 for j in LIVE_JOBS}
        body = body_of(sid, mode)
        queue = answers()
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            stamped = await apply(db, sid, row, objs, times)
            control("script", {"responses": queue})
            # the part's card read first (GET /chat/card/{sid}: card_press.current on a kept part), then the message
            ch = len(card_lines())
            card_answer = await asyncio.to_thread(ask_card, port, sid)
            card_store = {k: v.decode("utf-8", "replace") for k, v in objects(f"sessions/{sid}/").items()}
            cards[port] = (card_answer, card_store, len(card_lines()) == ch)
            had = len(lines())
            c0 = counts()
            answer = await asyncio.to_thread(ask, port, body)
            await asyncio.sleep(0.2)
            got.append((answer, await left(db, sid, stamped), len(lines()) == had, counted_since(c0)))
        (pa, pl, _, pc), (ra, rl, by_rust, rc) = got
        (pca, pcs, _), (rca, rcs, card_rust) = cards[int(e["PY_PORT"])], cards[int(e["RS_PORT"])]
        ck = f"card read: Rust answered {rca[0]}" if card_rust else f"card read: Python answered {pca[0]}"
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
        if not by_rust:
            if pa[0] != ra[0]:
                bad += 1
                print("DIFF status", rnd, sid, body[:120], "\n  python", pa[0], pa[2][:300], "\n  rust  ", ra[0], ra[2][:300])
            continue
        n_asked = len(pl[2])
        tally[f"provider asked {n_asked}x ({mode})"] = tally.get(f"provider asked {n_asked}x ({mode})", 0) + 1
        if pa[0] == 200 and mode != "running":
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
                                   ("telemetry", pl[5], rl[5])):
                    if x != y:
                        print(f"  {what}:\n    python {str(x)[:2500]}\n    rust   {str(y)[:2500]}")
    await db.close()
    print(f"asked {asked_n}, statuses {statuses}, differ {bad}; {by}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
