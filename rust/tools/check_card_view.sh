#!/usr/bin/env bash
# The chat card through the front door: `GET /api/v1/chat/card/{session_id}` (api/v1/chat_card.read_card,
# application/card_press.current). Before each ask the part is written at random:
#   - the session's columns the ownership check and the card read (purpose, dimensionality, input_kind, messages,
#     intake_gate, intake_patches - drawn from rust/engineer-owner-rs/inputs.jsonl - its upload, run, notes and unit);
#   - the stored front card, the part reading's marker, the wake and asked records, the part check's facts, the stage's
#     confirmation, and the newest message's slot (drawn from the ports' own inputs, times moved around now);
#   - main #650-#652's state: the plan's record (opus_stage.json: each analysis, one from before it kept the analysis,
#     none), the part check's proposal for it (drawn from rust/card-part-rows-rs/inputs.jsonl, the record it was drawn
#     for mostly the record kept, now and then another), plan cards holding a form and a part (the same inputs) and an
#     "at", and the newest message's turn nobody typed (extras/unasked-{key}.json);
# with missing, cut-off and non-dict records among them. Now and then the Python API reads the card once first, so the
# card already holds the part as it is (no new revision). The same part is then asked of the Python API alone and of
# the Rust front door, the card, the record and the check put back between the two: status and body must be the same
# bytes (the reading's `seconds` may differ by the time measured between the two asks), and so must the card each
# one keeps (a waiting plan card holds the part at its next revision: card_rule.hold_part) and what each pushes. A
# part no Opus path owns is Python's (its card sync writes), and so are a record to settle and a check to draw again;
# the tally says how many the Rust answered itself. Then the card's repair choice, `POST .../repair` (chat_card.choose_repair): on the card and revision
# in front (now and then an older one, or a body pydantic refuses), asked of each side from the same stored card (put
# back between the two): status and body, the card each one keeps (byte for byte, its `at` aside) and what each pushes
# on the part's channel must be the same. Then the card's Save, `POST .../save` (chat_card.save_card): a stored card and
# a Save drawn from rust/card-form-save-rs/inputs.jsonl (now and then with an int written -0 or a dict shaped like the
# ports' markers beside an op, a Save log Rust cannot read, or a body pydantic refuses), asked of each side from the
# same stored card and Save log: answers, the card and the log each one keeps (the time and the Save's random id
# aside) and the pushes must be the same; a Save that changes the unit or the flow is left out (it writes the session
# row and asks Opus for a new plan, which this check does not put back). Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they
# agree.
# Opus's part's writes before the card is read (card_press._row; agent II): a plan record from before it kept the
# analysis (none, {}, a record that says its flow alone) with an earlier confirmation that carries a flow, openings, a
# scale, a kind and a typed length (`card_part.settle_record`), and part checks drawn as the scout and the naming draw
# them (named and ready, with the pictures' answer or none, for the record kept or for another; previews not named
# yet; thermal) so the card's read draws the stage again (`geometry_check.restage`, `served_for_opus`). The Rust front
# door has a geometry service (runtime/geometry_service.py: `stage_of`, `draw`) unless GEOMETRY=0, when every such draw
# is Python's (GEOMETRY=down: one configured that does not answer, the request then handed over whole). Confirmations
# Python's json.loads reads with NaN, Infinity or long ints, and drawn checks whose facts hold a NaN, are among them. Each side's plan record (`opus_stage.json`) and stored check (`scout.json`, its `written_at` aside) are
# compared after each ask too, and the tally says how many settles and draws Rust answered itself.
# An older plan card (agent QQ): a waiting plan card from before it held its plan's commands (`"commands": null`, its
# form drawn from rust/card-form-edit-rs/inputs.jsonl `with_commands`), with the plan's engineer record beside it
# (engineer/record.pack of a session.json and a scene/scene.json drawn from the same inputs; now and then no record,
# one cut off, a session.json that is no dict or no JSON, controls `with_commands` raises on, a key only Python's
# json.loads reads, facts missing, cut, no dict or after a BOM, builds `repoint` points, a message sent during the run
# in its slot): `card_press._row` takes the commands onto the card (`EC.plan_record`, `CF.with_commands`,
# `CR.hold_form`) on the GET, the repair choice (the older card put back first) and the Save (a waiting plan card made
# older, its revision now and then the one after the hold). OLDER (default 0.3) is the share of parts seeded so.
# The older routes' plan card put up (agent UU): PLAN (default 0.3) is the share of parts seeded with a plan waiting
# for its approval (`intake_gate.approval` awaiting, with a payload; now and then reopened, or another status) and the
# session's columns the request card reads (request_txt, review_brief_txt, mesh_engine, requested_mesh_fidelity, domain,
# engine_params, intake_submitted, intake_patches: drawn from rust/brief-card-rs/inputs.jsonl), mostly on an upload Opus
# has no path for, with the card in front dropped, a plan card, or as drawn: `sync_plan` puts the plan's card up
# (`card_rule.put_up`, its rows `brief_rows(approved_card(session))` over intake_brief.build_brief) on the GET, the
# repair choice and the Save. A card put up anew carries a random id on each side: an id the seeded card did not hold is
# blanked in the answers, the cards kept and the pushes. The tally says how many put-ups Rust answered itself.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/card-view-fallbacks.log" ROOT GEOMETRY="${GEOMETRY:-1}"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cv-python.log" 2>&1 & PY=$!
GS=""
if [ "$GEOMETRY" = 1 ]; then
  # the geometry service (ADR-012) as the worker image serves it, dotenv blocked like every Python run here
  GEOMETRY_SERVICE_PORT=18300 GEOMETRY_SERVICE_TOKEN=test-geometry-token "$ROOT/.venv/bin/python" -I -c \
    'import sys, runpy; sys.modules["dotenv"] = None; runpy.run_module("meshpipeline.runtime.geometry_service", run_name="__main__")' \
    >"$LOGS/cv-service.log" 2>&1 & GS=$!
  export GEOMETRY_SERVICE_URL=http://127.0.0.1:18300 GEOMETRY_SERVICE_TOKEN=test-geometry-token
elif [ "$GEOMETRY" = down ]; then
  # a geometry service configured that does not answer: every draw is then Python's (the request handed over whole)
  export GEOMETRY_SERVICE_URL=http://127.0.0.1:18399 GEOMETRY_SERVICE_TOKEN=test-geometry-token
else
  export GEOMETRY_SERVICE_URL= GEOMETRY_SERVICE_TOKEN=
fi
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/cv-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS $GS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
if [ -n "$GS" ]; then for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done; fi

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, io, json, os, random, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
ROOT = os.environ["ROOT"]
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-0000000000ff", "not-a-uuid",
          "0A5E0000-0000-4000-8000-000000000001"]
ORG = "0a000000-0000-4000-8000-000000000001"
SOURCES = [f"0a90e000-0000-4000-8000-00000000000{i}" for i in range(1, 7)] + ["0a90e000-0000-4000-8000-0000000000ec"]
JOBS = [f"0a10b000-0000-4000-8000-0000000000{i:02d}" for i in range(1, 12)]
UNITS = [f"0a61e000-0000-4000-8000-00000000000{i}" for i in range(1, 4)] + ["0a61e000-0000-4000-8000-0000000000aa",
                                                                         "0a61e000-0000-4000-8000-0000000000ab"]
THEN = 1766300060.75  # the inputs' own "now"
r = random.Random(int(os.environ.get("SEED", "17")))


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
# a plan card's form, the plan's record (engineer/session's s) and the part's facts, as `CF.with_commands` takes them
WITH = [(d["args"][0], d["args"][1], d["args"][2]) for d in
        (json.loads(line) for line in open(os.path.join(ROOT, "rust", "card-form-edit-rs", "inputs.jsonl")))
        if d.get("fn") == "with_commands" and len(d.get("args", [])) >= 3 and isinstance(d["args"][0], dict)
        and isinstance(d["args"][1], dict) and "$" not in json.dumps(d["args"])]
# the session's columns the request card reads (intake_brief.build_brief), as rust/brief-card-rs records them
BRIEF_COLUMNS = {"request_txt": str, "review_brief_txt": str, "mesh_engine": str, "requested_mesh_fidelity": str,
                 "domain": str, "engine_params": dict, "intake_submitted": bool, "intake_patches": list}
BRIEFS = [f for f in drawn("brief-card-rs/inputs.jsonl", "brief_of", 0) if isinstance(f, dict)
          and "$" not in json.dumps(f) and isinstance(f.get("request_txt"), str)]
SAVES = [(d["args"][0], d["args"][1], d["args"][2], d["args"][3]) for d in
         (json.loads(line) for line in open(os.path.join(ROOT, "rust", "card-form-save-rs", "inputs.jsonl")))
         if d.get("fn") == "save_step" and len(d.get("args", [])) >= 4 and isinstance(d["args"][0], dict)]


# an earlier confirmation's fields `card_part.settle_record` takes onto a record from before it kept the analysis
SETTLE_WAS = [w for w in drawn("card-settle-rs/inputs.jsonl", "settled_record", 4)
              if isinstance(w, dict) and w.get("flow") and "$" not in json.dumps(w)]
# what the scout measures of a flow part, for checks drawn as the naming draws them (geometry_check._proposal)
PIPE = {"openings": [{"id": 1, "role": "inlet", "shape": "circle", "kind": "rim", "centroid_mm": [0.0, 0.0, 50.0],
                      "normal": [0.0, 0.0, 1.0], "diameter_mm": 20.0, "confidence": 0.7},
                     {"id": 2, "role": "outlet", "shape": "circle", "kind": "rim", "centroid_mm": [0.0, 0.0, -50.0],
                      "normal": [0.0, 0.0, -1.0], "diameter_mm": 20.0, "confidence": 0.7}],
        "size_mm": [30.0, 30.0, 100.0], "input_kind": "body-surface", "flow": "internal", "part_name": "pipe",
        "seed_point_mm": [0.0, 0.0, 0.0], "holes": [], "faces": []}
BODY = {"openings": [], "size_mm": [420.0, 180.0, 120.0], "input_kind": "solid-body", "flow": "external",
        "part_name": "wing mirror", "holes": [], "faces": [{"id": 3, "normal": [0.0, 0.0, -1.0], "area_mm2": 900.0}]}
BOX = {"openings": [{"id": 1, "role": "inlet", "shape": "rectangle", "centroid_mm": [-60.0, 0.0, 0.0],
                     "normal": [-1.0, 0.0, 0.0], "width_mm": 40.0, "height_mm": 20.0},
                    {"id": 2, "role": None, "shape": "circle", "centroid_mm": [60.0, 0.0, 0.0], "normal": [1.0, 0.0, 0.0],
                     "diameter_mm": 18.0},
                    {"id": 3, "role": "outlet", "shape": "circle", "centroid_mm": [0.0, 30.0, 0.0],
                     "normal": [0.0, 1.0, 0.0], "diameter_mm": 9.0}],
       "size_mm": [120.0, 60.0, 40.0], "input_kind": "fluid-domain", "flow": "internal", "part_name": "manifold"}
VISIONS = [None, {}, {"part": "elbow", "openings": [{"id": 1, "role": "outlet", "confidence": 0.95, "name": "Exit"}]},
           {"part": "manifold", "openings": [{"id": 2, "role": "outlet", "confidence": 0.9, "name": "Side port"}]},
           {"error": "the pictures were not read"}]


def drawn_check(record, now):
    """A stored check as the scout and the naming leave it: named and ready (the pictures' answer or none), or a
    preview not named yet, its proposal drawn by geometry_check._proposal for the record kept then (this one or
    another); now and then a thermal model's."""
    import copy

    from meshpipeline.application import geometry_check as GC
    facts = copy.deepcopy(r.choice([PIPE, BODY, BOX]))
    if r.random() < 0.1:
        facts.update(check_mode="thermal", title="Board")
    if r.random() < 0.1:  # (a measure that came out NaN: what the stage holds and pushes carries it)
        facts["seed_point_mm"] = [float("nan"), 0.0, 0.0]
    vision = r.choice(VISIONS)
    drawn_for = record if r.random() < 0.5 else r.choice(RECORDS)
    try:
        proposal = GC._proposal(copy.deepcopy(facts), vision, opus=drawn_for)
    except Exception:  # noqa: BLE001 - a drawing that failed keeps a bare proposal
        proposal = {"size_mm": facts["size_mm"]}
    named = r.random() < 0.75
    c = {"status": r.choice(["ready", "ready", "ready", "scouted"]), "named": named, "facts": facts,
         "proposal": json.loads(json.dumps(proposal, default=str)), "opus_stage": drawn_for, "written_at": now - 30}
    if vision is not None:
        c["vision"] = vision
    if not named and r.random() < 0.6:
        c.pop("opus_stage")  # (a preview: drawn again for Opus's part when served, served_for_opus)
    return c


def packed(files):
    """An engineer record as engineer/record.pack stores it (its members: session.json, scene/*.json, builds' files)."""
    import pathlib
    import tempfile

    from meshpipeline.engineer.record import pack
    with tempfile.TemporaryDirectory() as tmp:
        folder = os.path.join(tmp, "rec")
        for name, body in files.items():
            path = os.path.join(folder, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "wb") as fh:
                fh.write(body)
        dest = os.path.join(tmp, "record.tar.gz")
        pack(pathlib.Path(folder), pathlib.Path(dest))
        return open(dest, "rb").read()


def older_card(card, now):
    """The card as a waiting plan card from before it held its plan's commands, and the plan's record and facts."""
    form, s, facts = r.choice(WITH)
    card = {**card, "kind": "plan", "state": "waiting", "form": {**form, "commands": None}}
    if not isinstance(card.get("id"), str) or r.random() < 0.3:
        card["id"] = r.choice(["c_7d1e2f3a4b5c", "c_older"])
    if r.random() < 0.6:
        card["revision"] = r.choice([1, 2, 5])
    pick = r.random()
    if pick < 0.04:  # an id that is no text (`str(id)` is not the id: never held) or none (`row["id"]` raises)
        card["id"] = 7
    elif pick < 0.06:
        card.pop("id", None)
    elif pick < 0.1:  # revisions `int()` reads otherwise, or raises on
        card["revision"] = r.choice(["3", 2.0, True, "abc", None, 0])
    elif pick < 0.12:  # a truthy form that is no dict: `.get` raises (Python's 500)
        card["form"] = r.choice([["commands"], "a form"])
    return card, s, facts


def keep_record(sid, s, facts, now):
    """The plan's engineer record beside an older card (and a message sent during the run, now and then)."""
    import copy
    s = copy.deepcopy(s)
    rec = key(sid, "record.tar.gz")
    slot = key(sid, "midrun/slot/000000.json")
    drop(slot)
    pick = r.random()
    if pick < 0.08:
        return drop(rec)
    if pick < 0.12:
        raw = packed({"session.json": json.dumps(s).encode()})
        return put(rec, raw[: len(raw) * 2 // 3])
    files = {}
    if pick < 0.16:
        files["session.json"] = r.choice([b"[1, 2]", b"{not json", b'"text"'])
    elif pick < 0.18:  # a record without its session (restore answers False)
        files["card.json"] = b"{}"
    else:
        if r.random() < 0.06:
            s["controls"] = r.choice([5, "C0", [5]])
        if r.random() < 0.05:
            s["\ud800k"] = 1
        if r.random() < 0.15:
            s["builds"] = {"b1": {"mesh_path": "/work/x/builds/b1/mesh.msh", "facts_path": "", "arrays_path": None}}
        elif r.random() < 0.04:  # builds `repoint` raises on (restore answers False)
            s["builds"] = r.choice([[1], {"b1": 5}, "b"])
        files["session.json"] = json.dumps(s).encode("utf-8", "surrogatepass")
    fp = r.random()
    if fp < 0.6 and isinstance(facts, dict):
        files["scene/scene.json"] = json.dumps(facts).encode()
    elif fp < 0.66:
        files["scene/scene.json"] = r.choice([b"[1]", b"{cut", b"null"])
    elif fp < 0.7 and isinstance(facts, dict):
        files["scene/scene.json"] = "\ufeff".encode() + json.dumps(facts).encode()
    put(rec, packed(files))
    drop(key(sid, "midrun/answer/n_1.json"))
    pick = r.random()
    if pick < 0.2:  # a message sent during the run, not yet taken into the record (now and then answered, pictured)
        note = {"id": "n_1", "words": "finer near the inlet please", "time": now - 5, "pictures": []}
        if r.random() < 0.3:
            note["pictures"] = ["shot.png"]
        put(slot, note)
        if r.random() < 0.4:
            put(key(sid, "midrun/answer/n_1.json"), {"answer": "I will make it finer there.", "at": now - 2})
    elif pick < 0.24:  # a slot that is no JSON, or one only Python's json.loads reads
        put(slot, r.choice([b"{cut", b'{"id": "n_1", "\\ud800": 1}']))


def changes_part(ops):
    """A Save that changes the part's unit or flow (on a waiting card: a unit change, a re-plan - left out here)."""
    return any(isinstance(op, dict) and op.get("key") in ("part.unit", "part.flow") for op in
               (ops if isinstance(ops, list) else []))


def fits(cards, markers):
    """The drawn cards and markers the page model takes (most of them), and a few it refuses: a card the model refuses
    is a 500 on both sides, and only a few of those are worth asking."""
    from meshpipeline.api.v1.chat_card import PartReading
    from meshpipeline.application.card_rules import as_front
    from meshpipeline.application.card_view import live_card, reading_state, reading_view
    from meshpipeline.contracts.workspace import LiveCard

    def ok(make, model):
        try:
            got = make()
            if got is not None:
                model.model_validate(got)
            return True
        except Exception:  # noqa: BLE001 - refused
            return False

    good = [c for c in cards if ok(lambda: live_card(as_front("s", c), [], "", (False, "")), LiveCard)]
    bad = [c for c in cards if c not in good]
    now = time.time()
    fine = [m for m in markers if ok(lambda: reading_view(moved(m, now), reading_state(moved(m, now)), now, known=True,
                                                          key=None) if reading_state(moved(m, now)) else None, PartReading)]
    return good + bad[: max(1, len(good) // 20)], fine + [m for m in markers if m not in fine][:2]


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
CARDS, MARKERS = fits(CARDS, MARKERS)
print(f"drawing from {len(SESSIONS)} sessions, {len(CARDS)} cards, {len(MARKERS)} markers, {len(FACTS)} facts, "
      f"{len(NOTES)} notes")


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


def keep(k, value):
    """Written as is, cut off, not a dict, or not there."""
    pick = r.random()
    if value is None or pick < 0.1:
        return drop(k)
    if pick < 0.14:
        return put(k, json.dumps(value).encode()[:-2])
    if pick < 0.17:
        return put(k, r.choice([b"[1, 2]", b"null", b'"text"', b"{not json"]))
    if pick < 0.19 and isinstance(value, dict):  # a record only Python's json.loads reads (a key holding half a pair)
        return put(k, json.dumps({**value, "\ud800k": 1}).encode())
    put(k, value)


def ask(port, sid):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/card/{sid}", method="GET",
                                 headers={"X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


def read_card(port, sid):
    """(status, content type, body), the card kept after, and what was pushed on the part's channel."""
    try:
        canon = str(uuid.UUID(sid))
    except ValueError:
        canon = sid
    sub = PUSH.pubsub()
    sub.subscribe(f"chat:{canon}:live")
    sub.get_message(timeout=1.0)
    answer = ask(port, sid)
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"])
    sub.close()
    return answer, kept_of(get(key(canon, "front_card.json"))), pushed, staged_of(canon)


def staged_of(canon):
    """The plan's record and the stored check as kept, byte for byte (the check's `written_at` aside)."""
    import re
    check = get(f"sessions/{canon}/geometry_check/scout.json")
    if check is not None:
        check = re.sub(rb'"written_at": -?[0-9][0-9.e+-]*', b'"written_at": *', check)
    return get(f"sessions/{canon}/geometry_check/opus_stage.json"), check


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


PUSH = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))


def repair_body(sid):
    """The card the page saw (now and then an older revision or another card), and a choice; now and then a body
    pydantic refuses or converts (Python's to answer)."""
    try:
        row = json.loads(get(key(sid, "front_card.json")) or b"null")
    except ValueError:
        row = None
    row = row if isinstance(row, dict) else {}
    cid = row.get("id") if isinstance(row.get("id"), str) and r.random() < 0.8 else r.choice(["c_other", "c_3f9a1b2c4d5e"])
    rev = row.get("revision") if isinstance(row.get("revision"), int) and r.random() < 0.75 else r.choice([1, 2, 3, 9])
    body = {"id": cid, "revision": rev, "choice": r.choice(["direct", "repair"])}
    pick = r.random()
    if pick < 0.03:
        body["revision"] = r.choice([0, -1, "3", 2.0, True, 10 ** 20])
    elif pick < 0.06:
        body["id"] = r.choice(["", "x" * 65, 5, None, "\u00e9" * 64])
    elif pick < 0.08:
        body["choice"] = r.choice(["maybe", "Direct", None])
    elif pick < 0.1:
        body.pop(r.choice(["id", "revision", "choice"]))
    elif pick < 0.12:
        body["extra"] = 1
    return json.dumps(body).encode(), ("text/plain" if r.random() < 0.02 else "application/json")


def post_repair(port, sid, body, ctype):
    """(status, content type, body), the card kept after, and what was pushed on the part's channel."""
    try:
        canon = str(uuid.UUID(sid))
    except ValueError:
        canon = sid
    sub = PUSH.pubsub()
    sub.subscribe(f"chat:{canon}:live")
    sub.get_message(timeout=1.0)  # the subscription's own confirmation
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/card/{sid}/repair", data=body, method="POST",
                                 headers={"X-User-Id": "recorder-user", "Content-Type": ctype})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        res = e
    answer = (res.status, res.headers.get("Content-Type"), res.read())
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"])
    sub.close()
    return answer, kept_of(get(key(canon, "front_card.json"))), pushed, staged_of(canon)


def kept_of(raw):
    """A kept record as compared, byte for byte: only the write's time and the Save's random id blanked."""
    import re
    if raw is None:
        return None
    return re.sub(rb'"at": -?[0-9][0-9.e+-]*', b'"at": *', re.sub(rb"cs_[0-9a-f]{12}", b"cs_*", raw))


def save_body(sid):
    """A stored card and the Save a page could send on it (drawn from rust/card-form-save-rs/inputs.jsonl): the card
    put in front, its id and revision mostly the ones it shows; now and then a body pydantic refuses or converts."""
    row, cid, rev, ops = r.choice(SAVES)
    row = moved(row, time.time())
    if r.random() < 0.7:
        row = {**row, "state": "waiting"}
    older = (row.get("kind") == "plan" and isinstance(row.get("form"), dict) and row["form"]
             and r.random() < float(os.environ.get("OLDER", "0.3")))
    if older:  # a card from before it held its plan's commands: `_row` takes them first (the seeded record)
        row = {**row, "state": "waiting", "form": {**row["form"], "commands": None}}
    if changes_part(ops) and row.get("state") == "waiting":
        row = {**row, "state": r.choice(["approved", "starting", "withdrawn"])}  # (the part's unit or flow on a card
        #  that is not waiting: no unit change, no re-plan)
    put(key(sid, "front_card.json"), row)
    pick = r.random()
    if pick < 0.3:
        put(key(sid, "card_changes.json"), {"changes": [{"id": "cs_000000000001", "card_id": row.get("id"), "at": 1.0}]})
    elif pick < 0.36:  # a log Python took that Rust cannot read (a key holding half of a surrogate pair)
        put(key(sid, "card_changes.json"), b'{"changes": [{"id": "cs_000000000002", "\\ud800": 1}]}')
    elif pick < 0.4:
        put(key(sid, "card_changes.json"), r.choice([b'{"changes": 5}', b"[1]", b"{cut"]))
    else:
        drop(key(sid, "card_changes.json"))
    if r.random() < 0.7:
        cid, rev = row.get("id"), row.get("revision")
        if older and isinstance(rev, int) and r.random() < 0.5:
            rev += 1  # (the revision the card holds once its commands are taken)
    body = {"id": cid, "revision": rev, "ops": ops}
    if isinstance(ops, list) and ops and isinstance(ops[0], dict) and r.random() < 0.15:
        # what a client may send beside an op: an int written -0, dicts shaped like the ports' markers
        ops = [dict(ops[0], **r.choice([{"n": "__NEG0__"}, {"x": {"$codepoints": [104]}}, {"v": {"$int": "5"}},
                                         {"w": {"$num": "NaN"}}, {"t": {"$tuple": [1, 2]}}])), *ops[1:]]
        body["ops"] = ops
    pick = r.random()
    if pick < 0.03:
        body["ops"] = r.choice([[], ["x"], [{}] * 41, {"op": "set"}])
    elif pick < 0.05:
        body["revision"] = r.choice([0, "2", 1.0])
    return json.dumps(body).encode().replace(b'"__NEG0__"', b"-0"), "application/json"


def post_save(port, sid, body, ctype):
    """(status, content type, body), the card and the log kept after, and what was pushed on the part's channel."""
    canon = str(uuid.UUID(sid))
    sub = PUSH.pubsub()
    sub.subscribe(f"chat:{canon}:live")
    sub.get_message(timeout=1.0)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/card/{sid}/save", data=body, method="POST",
                                 headers={"X-User-Id": "recorder-user", "Content-Type": ctype})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        res = e
    answer = (res.status, res.headers.get("Content-Type"), res.read())
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"])
    sub.close()
    return (answer, kept_of(get(key(canon, "front_card.json"))), kept_of(get(key(canon, "card_changes.json"))), pushed,
            staged_of(canon))


def fresh(result, seeded):
    """A result with each card id the seeded card did not hold blanked (a card put up anew: a random id on each side)."""
    import re
    held = set(re.findall(rb"c_[0-9a-f]{12}", seeded or b""))
    blank = lambda raw: raw if not isinstance(raw, bytes) else re.sub(
        rb"c_[0-9a-f]{12}", lambda m: m.group(0) if m.group(0) in held else b"c_*", raw)
    def walk(v):
        if isinstance(v, bytes):
            return blank(v)
        if isinstance(v, (list, tuple)):
            return type(v)(walk(x) for x in v)
        return v
    return walk(result)


def put_up(kept, seeded):
    """Whether the card kept is the older routes' plan card put up anew or changed (no form: not Opus's)."""
    return bool(kept) and b'"kind": "plan"' in kept and b'"state": "waiting"' in kept and b'"form": null' in kept \
        and kept != kept_of(seeded)


def same(py, rs, window=1.0):
    """Answers the same bytes, but for the part reading's `seconds` (time since its marker as of the ask): Rust's may
    be later than Python's by the time measured between Python's ask and Rust's answer (`window`), never earlier (0.1
    for the value's rounding). (Agent II: the window measured, where it was a flat second.)"""
    if py == rs:
        return True, False
    if py[:2] != rs[:2]:
        return False, False
    try:
        a, b = json.loads(py[2]), json.loads(rs[2])
    except ValueError:
        return False, False
    ra, rb = (a or {}).get("part_reading"), (b or {}).get("part_reading")
    if isinstance(ra, dict) and isinstance(rb, dict) and isinstance(ra.get("seconds"), (int, float)) \
            and isinstance(rb.get("seconds"), (int, float)) and -0.1 <= rb["seconds"] - ra["seconds"] <= window + 0.1:
        ra["seconds"] = rb["seconds"]
        return a == b, True
    return False, False


async def seed_rows(db):
    # an upload Opus has no path for (a whole thermal model), and two units the interpretation model reads
    await db.execute("INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, "
                     "sha256, size_bytes, created_at) VALUES ($1, 'recorder-user', $2, 'Board.ecxml', '.ecxml', "
                     "'sources/x/Board.ecxml', repeat('e', 64), 1024, now())", uuid.UUID(SOURCES[-1]), uuid.UUID(ORG))
    for iid, unit, basis in ((UNITS[3], "mm", "file_declared"), (UNITS[4], "in", "user_confirmed")):
        await db.execute("INSERT INTO geometry_interpretations (id, owner_id, geometry_source_id, unit, scale_to_metres, "
                         "basis, evidence, created_at, organization_id) VALUES ($1, 'recorder-user', $2, $3, 0.001, $4, "
                         "'', now(), $5)", uuid.UUID(iid), uuid.UUID(SOURCES[0]), unit, basis, uuid.UUID(ORG))


async def seed_plan(db, sid, planned):
    """The session's columns the request card reads: drawn with an approval waiting (`planned`), else left without a
    requirement (none, as seeded)."""
    if not planned:
        await db.execute("UPDATE chat_sessions SET request_txt = NULL, review_brief_txt = NULL, mesh_engine = NULL, "
                         "requested_mesh_fidelity = NULL, engine_params = NULL WHERE id = $1", uuid.UUID(sid))
        return
    f = r.choice(BRIEFS)
    got = {k: (f.get(k) if isinstance(f.get(k), t) else None) for k, t in BRIEF_COLUMNS.items()}
    payload = {"purpose": f.get("purpose"), "engine": f.get("mesh_engine"),
               **({"repair_goal": r.choice(["meshing", "standalone", "off", " Standalone"])} if r.random() < 0.4 else {})}
    approval = {"status": "awaiting_confirmation", "payload": payload}
    pick = r.random()
    if pick < 0.08:
        approval["part_reopened"] = True
    elif pick < 0.14:
        approval["status"] = r.choice(["dispatched", "approved"])
    elif pick < 0.18:
        approval["payload"] = {}
    gate = {"approval": approval}
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET request_txt = $2, review_brief_txt = $3, mesh_engine = $4, requested_mesh_fidelity = $5, "
        "domain = $6, engine_params = $7::jsonb, intake_submitted = $8, intake_patches = $9::jsonb, intake_gate = $10::jsonb, "
        "purpose = $11, geometry_source_id = $12 WHERE id = $1", uuid.UUID(sid),
        got["request_txt"] if r.random() < 0.9 else None, got["review_brief_txt"], got["mesh_engine"],
        got["requested_mesh_fidelity"], got["domain"], j(got["engine_params"]), bool(got["intake_submitted"]),
        j(got["intake_patches"]), j(gate), f.get("purpose") if isinstance(f.get("purpose"), str) else None,
        uuid.UUID(SOURCES[-1]) if r.random() < 0.6 else (None if r.random() < 0.5 else uuid.UUID(r.choice(SOURCES))))


async def seed(db, sid):
    now = time.time()
    s = r.choice(SESSIONS)
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, user_notes = $10::jsonb, "
        "geometry_interpretation_id = $11 WHERE id = $1", uuid.UUID(sid),
        s.get("purpose") if isinstance(s.get("purpose"), str) else None,
        s.get("dimensionality") if isinstance(s.get("dimensionality"), str) else None,
        s.get("input_kind") if isinstance(s.get("input_kind"), str) else None,
        json.dumps(s.get("messages") if isinstance(s.get("messages"), list) else []),
        j(s.get("intake_gate")), j(s.get("intake_patches")),
        uuid.UUID(r.choice(SOURCES)) if r.random() < 0.85 else None,
        uuid.UUID(r.choice(JOBS)) if r.random() < 0.4 else None,
        j(r.choice(NOTES)) if r.random() < 0.6 else None,
        uuid.UUID(r.choice(UNITS)) if r.random() < 0.5 else None)
    planned = BRIEFS and r.random() < float(os.environ.get("PLAN", "0.3"))
    await seed_plan(db, sid, planned)
    card = moved(r.choice(CARDS), now)
    if r.random() < 0.6:  # a card waiting for its Proceed, whose repair choice the page can change
        card = {**card, "state": "waiting", **({"kind": "plan"} if r.random() < 0.5 else {})}
    if card.get("kind") == "plan" and LIVE and r.random() < 0.6:  # Opus's plan card: its form and the part it holds
        form, part = r.choice(LIVE)
        card = {**card, "form": form, **({"part": part} if r.random() < 0.8 else {})}
    if r.random() < 0.5:  # when its plan was put up (a message sent after it is not on it)
        card = {**card, "at": now - r.choice([5, 60, 900, 7200])}
    older = WITH and r.random() < float(os.environ.get("OLDER", "0.3"))
    if older:  # a card from before it held its plan's commands, its plan's record beside it
        card, s_rec, facts = older_card(card, now)
        put(key(sid, "front_card.json"), card)
        keep_record(sid, s_rec, facts, now)
    else:
        drop(key(sid, "record.tar.gz"))
        drop(key(sid, "midrun/slot/000000.json"))
        keep(key(sid, "front_card.json"), card if r.random() < 0.85 else None)
        if planned and r.random() < 0.6:  # (the plan's card goes up anew, or changes the plan card in front)
            pick = r.random()
            if pick < 0.5:
                drop(key(sid, "front_card.json"))
            else:
                put(key(sid, "front_card.json"), {**card, "kind": "plan", "form": None,
                                                  "state": r.choice(["waiting", "waiting", "approved", "withdrawn"])})
    # the plan's one record, and the part check drawn for it (or for another record: drawn again first)
    record = r.choice(RECORDS[2:6] if r.random() < 0.5 else RECORDS)  # (mostly a record that says the analysis)
    keep(f"sessions/{sid}/geometry_check/opus_stage.json", record)
    flow = (record or {}).get("flow") or {"external_cfd": "external", "internal_cfd": "internal"}.get(
        (record or {}).get("analysis"), "")
    proposal = {**r.choice(STAGES), **({"flow": flow} if flow and r.random() < 0.9 else {})} if STAGES else {}
    marker = moved(r.choice(MARKERS), now)
    if isinstance(marker, dict) and r.random() < 0.2:  # a reading the user stopped (reading_stop.stop)
        marker = {**marker, "state": r.choice(["failed", marker.get("state")]), "why": "You stopped reading this part.",
                  "stopped": r.choice([True, 1, "yes", False])}
    keep(key(sid, "preread.json"), marker if r.random() < 0.7 else None)
    keep(key(sid, "wake.json"), moved(r.choice(WAKES), now) if r.random() < 0.5 else None)
    keep(key(sid, "preread-asked.json"), moved(r.choice(ASKED), now) if r.random() < 0.5 else None)
    if r.random() < float(os.environ.get("DRAWN", "0.4")):  # a check the naming drew (drawn again to be read)
        keep(f"sessions/{sid}/geometry_check/scout.json", drawn_check(record, now))
    else:
        keep(f"sessions/{sid}/geometry_check/scout.json",
             {"status": "done", "facts": r.choice(FACTS),
              **({"proposal": proposal, "opus_stage": record if r.random() < 0.85 else r.choice(RECORDS)}
                 if r.random() < (0.9 if flow else 0.5) else {})} if r.random() < (0.9 if flow else 0.7) else None)
    keep(f"sessions/{sid}/geometry_check/confirmed.json",
         {"fea_mesh_as": r.choice(["shell", "mixed", "solid", None]),
          **({"fea_mesh_as_picked": r.choice(["shell", "shell+solid", "solid", ""])} if r.random() < 0.5 else {}),
          # (what an earlier confirmation said of the flow: taken onto a record from before it kept the analysis)
          **(r.choice(SETTLE_WAS) if SETTLE_WAS and r.random() < 0.6 else {})}
         if r.random() < 0.6 else None)
    if r.random() < 0.05:  # a confirmation json.dump wrote with NaN, Infinity and a long int in it
        put(f"sessions/{sid}/geometry_check/confirmed.json",
            b'{"flow": "internal", "scale_to_m": NaN, "input_kind": "body-surface", "reference_length_typed": true, '
            b'"reference_length_mm": Infinity, "openings": [{"id": 1, "role": "inlet", "diameter_mm": NaN, '
            b'"width_mm": 123456789012345678901234567890, "centroid_mm": [0.0, 0.0, 50.0]}]}')
    newest = r.choice(["k1", "k2"])
    keep(key(sid, "owed.json"), {"key": newest, "since": now - r.choice([1, 30, 600, 7200]), "asked": [newest]}
         if r.random() < 0.6 else None)
    keep(key(sid, f"reply/{newest}.json"),
         {"key": newest, "status": r.choice(["queued", "thinking", "done", "failed"]), "at": now - r.choice([1, 30, 7200])}
         if r.random() < 0.6 else None)
    # the newest turn's slot when nobody typed it (a part read, a study round): no message of the user's was missed
    keep(key(sid, f"extras/unasked-{newest}.json"), {"status": "failed", "reply": ""} if r.random() < 0.2 else None)
    return bool(older)


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    await seed_rows(db)
    bad, asked, seen, timed, tally = 0, 0, {}, 0, {}
    repaired, rseen, rtally, saves, stally, staged, otally, ptally = 0, {}, {}, 0, {}, {}, {}, {}
    for rnd in range(int(os.environ.get("ROUNDS", "120"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 6 == 0 else [])
        for sid in sids:
            older = False
            if sid in OWN:
                older = await seed(db, sid)
                if r.random() < 0.4:  # read once already: the card holds the part as it is now
                    await asyncio.to_thread(ask, 18100, sid)
            try:
                canon = str(uuid.UUID(sid))
            except ValueError:
                canon = sid
            kept = [key(canon, "front_card.json"), f"sessions/{canon}/geometry_check/opus_stage.json",
                    f"sessions/{canon}/geometry_check/scout.json"]
            before = [get(k) for k in kept]
            seeded = before[0]
            t0 = time.time()
            py = await asyncio.to_thread(read_card, 18100, sid)
            for k, raw in zip(kept, before):
                restore(k, raw)
            fb = os.environ["FALLBACKS"]
            lines = lambda: len(open(fb).read().splitlines()) if os.path.exists(fb) else 0
            had = lines()
            rs = await asyncio.to_thread(read_card, 18200, sid)
            window = time.time() - t0
            py, rs = fresh(py, seeded), fresh(rs, seeded)
            who = "Rust" if lines() == had else "Python"
            if put_up(py[1], seeded):
                ptally[f"GET: {who} answered"] = ptally.get(f"GET: {who} answered", 0) + 1
            import re as _re
            blank = lambda raw: raw if raw is None else _re.sub(rb'"written_at": -?[0-9][0-9.e+-]*', b'"written_at": *', raw)
            took = b'"state": "withdrawn"' in (py[1] or b"") and b'"state": "withdrawn"' not in (kept_of(before[0]) or b"")
            for what, changed in (("record settled", py[3][0] != before[1]), ("check drawn", py[3][1] != blank(before[2])),
                                  ("card taken back", took)):
                if changed:
                    staged[f"{what}: {who} answered"] = staged.get(f"{what}: {who} answered", 0) + 1
            if py[1:] != rs[1:]:
                bad += 1
                if bad < 10:
                    print("KEPT DIFF", rnd, sid, "\n  python", py[1:], "\n  rust  ", rs[1:])
            if py[1] != kept_of(before[0]):
                tally["card held anew"] = tally.get("card held anew", 0) + 1
            if older:
                taken = b'"commands": null' in (before[0] or b"") and b'"commands": null' not in (py[1] or b"")
                k = f"older card{', commands taken' if taken else ''}: {who} answered {py[0][0]}"
                otally[k] = otally.get(k, 0) + 1
            py, rs = py[0], rs[0]
            asked += 1
            seen[py[0]] = seen.get(py[0], 0) + 1
            ok, near = same(py, rs, window)
            timed += near
            if not ok:  # (the GET's answer itself; agent UU: it was overwritten by the repair's before being counted)
                bad += 1
                if bad < 10:
                    print("DIFF", rnd, sid, "\n  python", py, "\n  rust  ", rs)
            if py[0] == 200:
                body = json.loads(py[2])
                card, reading = body.get("card"), body.get("part_reading")
                for name, on in (("card", card), ("missing", card and card.get("missing")),
                                 ("hint", card and (card.get("repair") or {}).get("suggested")),
                                 ("reading", reading), ("reading done", reading and reading.get("state") != "running"),
                                 ("woke", reading and reading.get("reply_key"))):
                    if on:
                        tally[name] = tally.get(name, 0) + 1
            if os.environ.get("REPAIR", "1") != "1":
                continue
            try:
                canon = str(uuid.UUID(sid))
            except ValueError:
                canon = sid
            fk = key(canon, "front_card.json")
            if older and r.random() < 0.6:  # the older card put back: the repair's `_row` takes its commands first
                restore(fk, seeded)
            before = [get(k) for k in kept]
            body, ctype = repair_body(canon)
            t0 = time.time()
            py = await asyncio.to_thread(post_repair, 18100, sid, body, ctype)
            for k, raw in zip(kept, before):
                restore(k, raw)
            fb = os.environ["FALLBACKS"]
            lines = lambda: len(open(fb).read().splitlines()) if os.path.exists(fb) else 0
            had = lines()
            rs = await asyncio.to_thread(post_repair, 18200, sid, body, ctype)
            py, rs = fresh(py, before[0]), fresh(rs, before[0])
            if put_up(py[1], before[0]):
                k = f"repair: {'Rust' if lines() == had else 'Python'} answered"
                ptally[k] = ptally.get(k, 0) + 1
            if lines() == had:  # answered by Rust itself
                k = f"Rust answered {rs[0][0]}"
                rtally[k] = rtally.get(k, 0) + 1
            if b'"commands": null' in (before[0] or b"") and b'"commands": null' not in (py[1] or b""):
                k = f"older card's commands taken: {'Rust' if lines() == had else 'Python'} answered"
                rtally[k] = rtally.get(k, 0) + 1
            repaired += 1
            rseen[py[0][0]] = rseen.get(py[0][0], 0) + 1
            ok = same(py[0], rs[0], time.time() - t0)[0] and py[1:] == rs[1:]
            if py[2]:
                rtally["taken and pushed"] = rtally.get("taken and pushed", 0) + 1
            if py[0][0] == 409:
                why = "refused: " + str(json.loads(py[0][2])["detail"]["message"])[:40]
                rtally[why] = rtally.get(why, 0) + 1
            if not ok:
                bad += 1
                if bad < 10:
                    print("REPAIR DIFF", rnd, sid, body, "\n  python", py, "\n  rust  ", rs)
            if sid not in OWN:
                continue
            body, ctype = save_body(canon)
            logged = [*kept, key(canon, "card_changes.json")]
            before = [get(k) for k in logged]
            t0 = time.time()
            py = await asyncio.to_thread(post_save, 18100, sid, body, ctype)
            for k, raw in zip(logged, before):
                restore(k, raw)
            had = lines()
            rs = await asyncio.to_thread(post_save, 18200, sid, body, ctype)
            py, rs = fresh(py, before[0]), fresh(rs, before[0])
            if put_up(py[1], before[0]):
                k = f"save: {'Rust' if lines() == had else 'Python'} answered"
                ptally[k] = ptally.get(k, 0) + 1
            k = f"Rust answered {rs[0][0]}" if lines() == had else f"Python answered {py[0][0]}"
            stally[k] = stally.get(k, 0) + 1
            if b'"commands": null' in (before[0] or b"") and b'"commands": null' not in (py[1] or b""):
                k = f"older card's commands taken: {'Rust' if lines() == had else 'Python'} answered {py[0][0]}"
                stally[k] = stally.get(k, 0) + 1
            if py[0][0] in (409, 422):
                detail = json.loads(py[0][2]).get("detail")
                why = f"{py[0][0]}: " + (str(detail.get("message"))[:40] if isinstance(detail, dict) else "body refused")
                stally[why] = stally.get(why, 0) + 1
            saves += 1
            if not (same(py[0], rs[0], time.time() - t0)[0] and py[1:] == rs[1:]):
                bad += 1
                if bad < 10:
                    print("SAVE DIFF", rnd, sid, body[:300], "\n  python", py, "\n  rust  ", rs)
    await db.close()
    fb = os.environ["FALLBACKS"]
    left = [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/chat/card/" in l
            and "/repair" not in l and "/save" not in l]
    print(f"asked {asked}, statuses {seen}, differ {bad}, reading seconds a second apart {timed}, "
          f"left to Python {len(left)}, answered by Rust {asked - len(left)}; answers held {tally}")
    rleft = [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/repair" in l]
    print(f"repairs asked {repaired}, statuses {rseen}, left to Python {len(rleft)}, {rtally}")
    print(f"saves asked {saves}: {stally}")
    print(f"card reads that settled the record or drew the check (GEOMETRY={os.environ['GEOMETRY']}): {staged}")
    print(f"older plan cards read (OLDER={os.environ.get('OLDER', '0.3')}): {otally}")
    print(f"the older routes' plan card put up (PLAN={os.environ.get('PLAN', '0.3')}): {ptally}")
    if sum(ptally.values()) >= 20 and not any("Rust" in k for k in ptally):
        print("FAIL: no plan card was put up by Rust")  # (a regression handing every put-up to Python must not pass)
        bad += 1
    took = sum(n for k, n in otally.items() if "commands taken: Rust" in k)
    if sum(otally.values()) >= 20 and not took:  # (a regression handing every older card to Python must not pass)
        print("FAIL: no older card's commands were taken by Rust")
        bad += 1
    for what in ("card view", "card write"):
        why = {}
        for line in open(os.path.join(os.path.dirname(fb), "cv-rust.log"), errors="replace"):
            if f"{what}: left to Python" in line:
                w = line.split(": ", 2)[-1].strip()[:70]
                why[w] = why.get(w, 0) + 1
        print(f"{what} handed to Python, why: {why}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
