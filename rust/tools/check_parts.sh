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
# poll reads, `read_kept`). The model is out of reach (its base URLs
# point at a closed port), so a reply owed is the reply writer's own fallback on both sides. The tally says how many
# Rust answered itself, and why it handed the rest to Python. Needs the recording stack up and rust/app built
# (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PARTS_ENV="$(mktemp -p "$LOGS" parts-env.XXXX)"
# no model is reachable: every provider's base URL is a closed local port
{ grep -v '^OPENAI_BASE_URL=\|^ANTHROPIC_BASE_URL=\|^DEEPINFRA_BASE_URL=' "$ENV_FILE"
  echo 'OPENAI_BASE_URL=http://127.0.0.1:9/v1'; echo 'ANTHROPIC_BASE_URL=http://127.0.0.1:9'
  echo 'DEEPINFRA_BASE_URL=http://127.0.0.1:9/v1/openai'; } > "$PARTS_ENV"
set -a; . "$PARTS_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$PARTS_ENV" FALLBACKS="$LOGS/parts-fallbacks.log" ROOT CHECK_TMP="$LOGS"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; rm -f "$PARTS_ENV"; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cp-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/cp-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS 2>/dev/null || true; rm -f "$PARTS_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health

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
    if case["check"] is not None:
        put(gc + "scout.json", timed(case["check"], now))
    if case["matches"] is not None:
        put(gc + "part_matches.json", case["matches"])
    if case["said"] is not None:
        put(gc + "part_cost_said.json", case["said"])
    # the plan record (main #652: its analysis decides the route Opus owns the part on), now and then
    import zlib
    stage = random.Random(zlib.crc32(json.dumps(case, sort_keys=True, default=str).encode())).choice([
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


def queues():
    out = {}
    for k in Q.keys("*"):
        if b"rl:" in k or b"run_log" in k:
            continue
        if Q.type(k) == b"list":
            out[k] = Q.llen(k)
    return out


AFRESH = [(rb"[0-9a-f]{32}", b"<key>"), (rb"17[0-9]{8}\.[0-9]+", b"<now>"), (rb"17[0-9]{8}", b"<now>"),
          (rb"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?(\+00:00|Z)?", b"<time>")]


def afresh(raw):
    """Bytes with what each side makes afresh blanked: random keys and ids, the clock."""
    for pat, to in AFRESH:
        raw = re.sub(pat, to, raw)
    return raw


async def left(db, sid):
    """What a side leaves: the session's messages and gate, the objects under the part's folder."""
    try:
        canon = str(uuid.UUID(sid))
    except ValueError:
        return None
    row = await db.fetchrow("SELECT messages::text AS m, intake_gate::text AS g, user_notes::text AS n, "
                            "updated_at FROM chat_sessions WHERE id = $1", uuid.UUID(canon))
    cols = None if row is None else (afresh(row["m"].encode()), afresh((row["g"] or "").encode()),
                                     afresh((row["n"] or "").encode()), str(row["updated_at"]) != "2026-01-01 00:00:00+00:00")
    return cols, {name: afresh(raw) for name, raw in objects(canon).items()}


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/check/parts" in l]
    bad, asked, statuses, rust, shapes = 0, 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "60"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 5 == 0 else [])
        for sid in sids:
            case = a_case(sid if sid in OWN else OWN[0], time.time())
            got = []
            for port in (18100, 18200):
                await apply(db, case, time.time())
                taken()
                if case["broken"]:  # a queue that refuses the publish (WRONGTYPE)
                    Q.set(GEOMETRY, "not a list")
                q0 = queues()
                had = len(lines())
                answer = await asyncio.to_thread(ask, port, sid)
                q1 = queues()
                sent = taken()
                got.append((answer, await left(db, sid), ({k: q1.get(k, 0) - q0.get(k, 0) for k in set(q0) | set(q1)
                                                           if q1.get(k, 0) != q0.get(k, 0)}, sent), len(lines()) == had))
            (pa, pl, pq, _), (ra, rl, rq, by_rust) = got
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
            if not (pa == ra and pl == rl and pq == rq):
                bad += 1
                if bad < 8:
                    print("DIFF", rnd, sid, json.dumps({k: v for k, v in case.items() if k != "session"}, default=repr)[:1500],
                          "\n  python", pa, "\n  rust  ", ra)
                    if pl != rl:
                        print("  left python", pl, "\n  left rust  ", rl)
                    if pq != rq:
                        print("  queues", pq, rq)
    await db.close()
    why = {}
    for line in open(os.path.join(e.get("CHECK_TMP", "/tmp"), "cp-rust.log"), errors="replace"):
        if "geometry parts: left to Python" in line:
            w = line.rsplit(": ", 1)[-1].strip()[:60]
            why[w] = why.get(w, 0) + 1
    print(f"handed to Python: {why}")
    print(f"answers: {dict(sorted(shapes.items()))}")
    print(f"asked {asked}, statuses {statuses}, differ {bad}; {rust}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
