#!/usr/bin/env bash
# The part check's confirmation through the front door: `POST /api/v1/geometry/{session_id}/check/confirm`
# (api/v1/geometry.confirm_check). Before each ask the part is written at random:
#   - the session's columns (purpose, dimensionality, input kind, messages with Opus's set_route, intake gate and
#     patches - drawn from rust/engineer-owner-rs/inputs.jsonl and rust/purpose-map-rs/inputs.jsonl, mostly parts Opus
#     owns), its upload (.step, .stp, .stl, an ECXML thermal model), its bound unit (a file-declared mm, a user-confirmed
#     m or in, one GeometryInterpretationRef refuses, none), a run proposal in the gate (live, expired, none) and now
#     and then a run already dispatched;
#   - the stored check (`scout.json`: named CFD round a body and through a part, FEA solids and assemblies, surface
#     files, thermal models, a check not named yet, a quick preview held a while - now and then with the full reading
#     landing during the wait), the background mid-surface's status (measuring, ready, unreadable, none) and an earlier
#     confirmation (an amend's) and the plan's one record beside it (`opus_stage.json`: an FEA solid, a flow around
#     the part or through it, CFD not said yet, an older record that says its flow alone, an unreadable one, none) -
#     what the ownership check, the stage's route and an Opus flow part's early answer read;
#   - the organisation's `repair_auto_accept_allowed`;
# and a `ConfirmIn` body drawn from the confirmation ports' own inputs (confirm-scale-rs, confirmation-words-rs) and
# varied: flows, openings named alike, units on the box, scales, typed lengths, repair choices, amend, leak sizes, a
# kind or flow left out, the user's edits on the part (`opening_edits`: roles, names, removals, an opening added; none;
# ones pydantic refuses), bodies pydantic refuses or converts (CONVERTED, default 0.3: numbers spelt as strings, ints as
# floats, bools as words - rust/app/src/validation.rs judges `ConfirmIn` itself), and an opening name the database
# refuses (the stored copy taken back). The same request is asked of the Python API alone and of the Rust front door, the part put back between
# the two: status and body must be the same bytes (a held preview's seconds may differ by one), and so must what each
# side leaves: the session's columns (and whether updated_at moved), the interpretations it recorded, every object
# under the part's folder (times aside) and the Celery queues. A part no Opus path owns runs the older route's chat
# turn in Python on both sides; its engine pick and plan read records this check does not put back, so for it only the
# status is compared (counted apart). The tally says how many Rust answered itself, and why it handed the rest over.
# The Rust front door has a geometry service (runtime/geometry_service.py) unless GEOMETRY=0: through it Opus's flow
# part's edits on the part are kept (`stage_inputs.user_openings`, the service's `user_openings`; agent II), and the
# tally says how many of those Rust answered; with GEOMETRY=0 every such form is Python's, and with GEOMETRY=down (a
# service configured that does not answer) every one is handed to Python after the unit is recorded.
# FOCUS=surface (agent AE) makes most asks Opus's FEA part whose file is a surface, or whose surface reading is still
# to come (the shell settle: the surface's line, its elements from the team's meshing standard, the declaration).
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/confirm-fallbacks.log" ROOT CHECK_TMP="$LOGS" GEOMETRY="${GEOMETRY:-1}"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cc-python.log" 2>&1 & PY=$!
GS=""
if [ "$GEOMETRY" = 1 ]; then
  # the geometry service (ADR-012) as the worker image serves it, dotenv blocked like every Python run here
  GEOMETRY_SERVICE_PORT=18300 GEOMETRY_SERVICE_TOKEN=test-geometry-token "$ROOT/.venv/bin/python" -I -c \
    'import sys, runpy; sys.modules["dotenv"] = None; runpy.run_module("meshpipeline.runtime.geometry_service", run_name="__main__")' \
    >"$LOGS/cc-service.log" 2>&1 & GS=$!
  export GEOMETRY_SERVICE_URL=http://127.0.0.1:18300 GEOMETRY_SERVICE_TOKEN=test-geometry-token
elif [ "$GEOMETRY" = down ]; then
  # a geometry service configured that does not answer: every edit kept through it is then Python's
  export GEOMETRY_SERVICE_URL=http://127.0.0.1:18399 GEOMETRY_SERVICE_TOKEN=test-geometry-token
else
  export GEOMETRY_SERVICE_URL= GEOMETRY_SERVICE_TOKEN=
fi
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/cc-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS $GS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
if [ -n "$GS" ]; then for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done; fi

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, copy, io, json, os, random, re, sys, threading, time, urllib.error, urllib.request, uuid
sys.set_int_max_str_digits(0)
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
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-0000000000ff", "not-a-uuid"]
ORG = "0a000000-0000-4000-8000-000000000001"
SOURCES = {"0a90e000-0000-4000-8000-000000000001": ".step", "0a90e000-0000-4000-8000-000000000002": ".stp",
           "0a90e000-0000-4000-8000-000000000003": ".stl", "0a90e000-0000-4000-8000-000000000005": ".step"}
ECXML = "0a90e000-0000-4000-8000-0000000000ec"
# (agent AE) a second ECXML upload with no file-declared millimetres recorded: `ensure_fixed_unit` records one
ECXML_NEW = "0a90e000-0000-4000-8000-0000000000ed"
JOB = "0a10b000-0000-4000-8000-000000000001"
r = random.Random(int(os.environ.get("SEED", "23")))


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


import logging  # noqa: E402
logging.disable(logging.CRITICAL)  # the ownership reads below log every session they cannot read
from meshpipeline.application.engineer_owner import owns_data  # noqa: E402


def storable(v):
    """What jsonb holds: no NUL, no half of a surrogate pair."""
    return not re.search(r"\\u0000|\\ud[89a-f]", json.dumps(v))


def sane(s):
    """A session whose columns hold what the database's own writers put there."""
    return storable(s) and isinstance(s.get("messages"), list) and isinstance(s.get("intake_gate"), (dict, type(None))) \
        and isinstance(s.get("intake_patches"), (list, type(None)))


SESSIONS = [s for s in dicts(drawn("engineer-owner-rs/inputs.jsonl", "owns_data", 0)) if sane(s)]
ROUTES = [m for m in drawn("purpose-map-rs/inputs.jsonl", "opus_route_data", 0) if isinstance(m, list) and storable(m)]


def owned(s, suffix=".step"):
    try:
        return owns_data({**s, "id": OWN[0], "job_id": None, "geometry_source_id": "0a90e000-0000-4000-8000-000000000001"},
                         {"suffix_hint": suffix, "original_filename": "part" + suffix}, "solid", ("solid", False))
    except Exception:  # noqa: BLE001
        return False


OPUS = [s for s in SESSIONS if owned(s)]
OLDER = [s for s in SESSIONS if not owned(s)]
NAMED = dicts(drawn("confirm-scale-rs/inputs.jsonl", "stored_lengths", 0))
STAGES = [c for c in dicts(drawn("fea-check-rs/inputs.jsonl", "stage_route", 0)) if isinstance(c.get("facts"), dict)]
PREVIEWS = [c for c in dicts(drawn("confirmation-holds-rs/inputs.jsonl", "preview_hold", 0))
            if isinstance(c.get("facts"), dict) and c["facts"].get("preview") is True]
THERMAL = [c for c in dicts(drawn("confirmation-records-rs/inputs.jsonl", "thermal_fields", 3)) if isinstance(c.get("facts"), dict)]
FACTS = dicts(drawn("fea-check-rs/inputs.jsonl", "blocker", 0)) + dicts(drawn("fea-check-rs/inputs.jsonl", "assembly_view", 0))
BODIES = dicts(drawn("confirm-scale-rs/inputs.jsonl", "confirmed_unit_form", 0)) \
    + dicts(drawn("confirmation-words-rs/inputs.jsonl", "confirmation_message_data", 0))
print(f"drawing from {len(OPUS)} sessions Opus owns, {len(OLDER)} it does not, {len(ROUTES)} conversations, "
      f"{len(NAMED)} named checks, {len(STAGES)} stage checks, {len(PREVIEWS)} previews, {len(THERMAL)} thermal, "
      f"{len(FACTS)} facts, {len(BODIES)} bodies")


def stored_check(now):
    """A stored check (`scout.json`) of some shape, with its times around now: (record, a full reading that lands
    during the wait or None)."""
    pick = r.random()
    if pick < 0.3:
        c = copy.deepcopy(r.choice(NAMED))
    elif pick < 0.5:
        c = copy.deepcopy(r.choice(STAGES))
        if r.random() < 0.7:
            c["named"] = True
    elif pick < 0.75:
        f = copy.deepcopy(r.choice(FACTS))
        c = {"status": r.choice(["ready", "ready", "scouted", "pending"]), "named": r.random() < 0.65, "facts": f,
             "proposal": {"size_mm": f.get("size_mm") or [120, 80.5, 40], "up_axis": r.choice(["+z", "-y", None]),
                          "scale_to_m": r.choice([0.001, 0.001, None])}}
    elif pick < 0.82:
        c = copy.deepcopy(r.choice(THERMAL))
        c["facts"] = {"size_mm": [180.0, 120.0, 40.0], **c["facts"], "check_mode": "thermal"}
        c["proposal"] = c.get("proposal") or {"part": "Board", "size_mm": [180, 120, 40], "scale_to_m": 0.001}
        c["named"] = True
        c["check_mode"] = "thermal"
        c["facts"].setdefault("source_regions", ["Board", "U1 chip", " ", "air"])
    elif pick < 0.86:
        c = copy.deepcopy(r.choice(PREVIEWS))
        c["preview_at"] = now - r.choice([5, 20, 70])
        c.pop("written_at", None)
        c.setdefault("proposal", {"size_mm": [50, 40, 30]})
        if r.random() < 0.4:
            full = copy.deepcopy(r.choice(NAMED))
            return c, full
        return c, None
    elif pick < 0.9:
        return r.choice([None, [1, 2], "text"]), None
    else:
        f = copy.deepcopy(r.choice(FACTS))
        c = {"status": "ready", "named": True, "facts": f, "proposal": {"size_mm": [10.0, 20.0, 30.0]},
             "opus_stage": r.choice([None, {"route": "fea"}])}
    if r.random() < 0.2 and isinstance(c.get("facts"), dict):
        c["facts"]["leaks"] = {"found": r.choice([0, 2, 7]), "close_up_to_mm": r.choice([0.5, 2]),
                               "leaks": [{"width_mm": 0.4, "at_mm": [1.25, 2, 3]}, {"width_mm": 3, "at_mm": [4, 5, 6]}]}
    if r.random() < 0.15 and isinstance(c.get("facts"), dict):
        c["facts"]["source_regions"] = ["Valve body", "Seat", ""]
    if r.random() < 0.1 and isinstance(c.get("facts"), dict):
        c["facts"]["openings_declared"] = {"reason": "the file names its inlet and outlet"}
    if r.random() < 0.12 and isinstance(c, dict) and isinstance(c.get("facts"), dict):
        # (agent AE) an FEA part that is a surface file (SURF-6): read as one, both sides of a sheet (SURF-20) - with
        # measured walls that agree, that vary, sewn into a solid or not, a wall missing or unreadable (Python raises)
        # - or a B-rep with no solid whose reading is still to come (SURF-18)
        f = c["facts"]
        f.setdefault("solids", 0)
        f["source_format"] = r.choice(["step", "STEP", "iges", "3dm"])
        pick = r.random()
        if pick < 0.25:
            f.pop("fea_measure", None)
            c["status"] = r.choice(["pending", "scouted"])
            f["solids"] = 0
        else:
            reading = {"kind": "surface", "why": "", "faces": 12, "sheets": r.choice([1, 2])}
            if pick < 0.75:
                reading["two_skins"] = r.choice([
                    {"thickness_mm": 3.0, "thickness_lo_mm": 2.95, "thickness_hi_mm": 3.05, "route": "sewn into a solid"},
                    {"thickness_mm": 2.5, "thickness_lo_mm": 1.2, "thickness_hi_mm": 4.0, "route": "sewn into a solid"},
                    {"thickness_mm": 2.5, "thickness_lo_mm": 1.2, "thickness_hi_mm": 4.0, "route": "mid-faces of the pairs"},
                    {"thickness_mm": 0.123456, "thickness_lo_mm": 0, "thickness_hi_mm": 0},
                    {"thickness_mm": "1.5", "thickness_lo_mm": " 1.4 ", "thickness_hi_mm": "1.6"},
                    {"thickness_lo_mm": 1.0, "thickness_hi_mm": 1.01}, {"thickness_mm": None},
                    {"thickness_mm": "thick"}, {"thickness_mm": [1]}, {}, [1], "both"])
            f["fea_measure"] = {"surface_model": reading, "scale_to_m": 0.001}
    if r.random() < 0.06 and isinstance(c, dict):
        # (agent AE) a proposal or facts of a shape Python reads with `.get` and raises on: its blameless 500
        c[r.choice(["proposal", "proposal", "facts"])] = r.choice(["drawn", [1, 2], 7])
    return c, None


from meshpipeline.api.v1.geometry import ConfirmIn  # noqa: E402


def repaired(b):
    """The drawn form with each field pydantic refuses put back to its default (an opening's name, id or role made
    one a page sends): the ports' inputs probe every refusal, a page sends a form that holds."""
    for _ in range(8):
        try:
            ConfirmIn.model_validate(json.loads(json.dumps(b)))
            return b
        except Exception as e:  # noqa: BLE001 - pydantic's ValidationError
            for er in getattr(e, "errors", lambda: [])():
                loc = er["loc"]
                ops = b.get("openings")
                if loc and loc[0] == "openings" and len(loc) >= 3 and isinstance(ops, list) and isinstance(ops[loc[1]], dict):
                    o = ops[loc[1]]
                    if loc[2] in ("name", "id", "role"):
                        o[loc[2]] = {"name": f"port {loc[1]}", "id": loc[1], "role": "outlet"}[loc[2]]
                    else:
                        o.pop(loc[2], None)
                elif loc and loc[0] == "openings" and len(loc) == 2 and isinstance(ops, list):
                    ops[loc[1]] = {"id": loc[1], "name": f"port {loc[1]}", "role": "inlet"}
                elif loc:
                    b.pop(loc[0], None)
    return None


def converted(b):
    """Values pydantic converts rather than refuses (agent AD: validation.rs judges ConfirmIn itself): numbers as
    strings, ints as floats or strings, bools as words or 0/1."""
    num = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    spelt = lambda x: r.choice([str(x), f" {x} ", repr(float(x)), str(x).replace("0.", "0.0_0", 1) if "0." in str(x) else str(x)])  # noqa: E731
    yes = lambda v: r.choice(["yes", "true", "1", "on", "t", "y", 1, "TRUE"] if v else ["no", "false", "0", "off", "n", "f", 0, "False"])  # noqa: E731
    for k in ("scale_to_m", "reference_length_mm", "close_leaks_mm", "fea_shell_thickness_mm"):
        if num(b.get(k)) and r.random() < 0.5:
            b[k] = spelt(b[k])
    for k in ("size_mm", "seed_point_mm"):
        if isinstance(b.get(k), list) and r.random() < 0.5:
            b[k] = [spelt(x) if num(x) and r.random() < 0.5 else x for x in b[k]]
    for k in ("grounded", "reference_length_typed", "amend", "repair_auto_accept", "air_region", "parts_apart"):
        if isinstance(b.get(k), bool) and r.random() < 0.4:
            b[k] = yes(b[k])
    if isinstance(b.get("extents"), dict) and r.random() < 0.5:
        b["extents"] = {k: spelt(x) if num(x) else x for k, x in b["extents"].items()}
    for o in b.get("openings") or []:
        if isinstance(o, dict):
            if isinstance(o.get("id"), int) and not isinstance(o.get("id"), bool) and r.random() < 0.4:
                o["id"] = r.choice([str(o["id"]), float(o["id"]), f" {o['id']} "])
            for k in ("diameter_mm", "width_mm", "inner_diameter_mm", "flow_area_mm2"):
                if num(o.get(k)) and r.random() < 0.4:
                    o[k] = spelt(o[k])
            if isinstance(o.get("centroid_mm"), list) and r.random() < 0.3:
                o["centroid_mm"] = [spelt(x) if num(x) else x for x in o["centroid_mm"]]
            if isinstance(o.get("normal"), list) and r.random() < 0.3:
                o["normal"] = [x * 3 if num(x) else x for x in o["normal"]]
    return b


def a_body():
    """A ConfirmIn body as a page (or an API caller) sends it, varied."""
    b = None
    while b is None:
        b = repaired(copy.deepcopy(r.choice(BODIES)))
    for k in list(b):
        if r.random() < 0.15:
            b.pop(k)
    if r.random() < 0.6:
        b["unit"] = r.choice([None, "mm", "cm", "m", "in"])
    if r.random() < 0.5:
        b["scale_to_m"] = r.choice([0.001, 0.001, 1.0, 0.0254, 0.01, 1])
    if r.random() < 0.4:
        b["repair_goal"] = r.choice([None, "meshing", "standalone", "off"])
    if r.random() < 0.3:
        b["repair_auto_accept"] = r.random() < 0.6
    if r.random() < 0.2:
        b["amend"] = True
    if r.random() < 0.3:
        b["close_leaks_mm"] = r.choice([None, 0, 1.5, 3])
    if r.random() < 0.3:
        b["flow"] = r.choice(["internal", "external", None])
    if r.random() < 0.15:
        b["input_kind"] = r.choice(["fluid-domain", "solid-body", "solid-assembly", "body-surface", None])
    if r.random() < 0.2:
        b["flow_axis"] = r.choice(["+x", "-y", "+z", "unknown"])
        b["reference_length_typed"] = r.random() < 0.3
    if r.random() < 0.3:
        b.pop("up_axis", None)
    ops = b.get("openings")
    if isinstance(ops, list) and len(ops) >= 2 and r.random() < 0.3:
        ops[1]["name"] = ops[0].get("name")
    if isinstance(b.get("size_mm"), list) and r.random() < 0.3:
        b["size_mm"] = [int(x) if isinstance(x, float) and x == int(x) else x for x in b["size_mm"]]
    pick = r.random()
    if pick < 0.03:
        b[r.choice(["part", "scale_to_m", "unit", "extents", "reference_length_mm", "openings"])] = r.choice(
            ["x" * 81, 0, "km", {"sideways": 2}, -1, "none", {"upstream": 0}])
    elif pick < 0.05 and isinstance(ops, list) and ops:
        ops[0][r.choice(["name", "role", "id"])] = r.choice(["", "door", 1.5, "x" * 41])
    elif pick < 0.07:
        b["grounded"] = r.choice(["yes", 1])
    elif pick < 0.12:
        # a name the database refuses in the patches (jsonb holds no NUL): the transaction fails, the copy goes back
        b["openings"] = [{"id": 0, "name": "in\u0000let", "role": "inlet", "centroid_mm": [0, 0, 5.5]},
                         {"id": 1, "name": "outlet", "role": "outlet"}]
        b["flow"], b["input_kind"], b["unit"] = "internal", "fluid-domain", r.choice([None, "mm", "cm"])
    elif pick < 0.13:
        b["extra_field"] = 1
    if r.random() < 0.3:
        # what the user changed on the part itself (an Opus flow part's page sends them; stage_inputs.user_openings)
        b["opening_edits"] = r.choice([
            [], [],
            [{"id": 1, "role": "inlet"}, {"id": 2, "name": " Outlet A ", "role": "outlet"}],
            [{"id": 3, "gone": True}],
            [{"id": 1, "name": "fan", "role": "not_an_opening"}, {"id": 2, "role": "inlet", "name": None}],
            [{"id": 9, "add": {"centroid_mm": [12.5, 0, 40], "normal": [0, 0, 1], "shape": "circle", "diameter_mm": 18,
                               "kind": "hole", "colour": "red"}, "role": "outlet", "name": "vent"}],
            [{"id": 0, "role": "inlet"}],
            [{"id": 4, "add": {"diameter_mm": 5}}],
            [{"id": 1, "role": "sideways"}],
            None, "inlet",
            # (agent II: what pydantic converts or refuses, and what `_measured_only` keeps of a place)
            [{"id": 3.0, "role": "inlet"}], [{"id": True, "role": "inlet"}], [{"id": "2", "role": "outlet"}],
            [{"id": 3, "gone": 1}], [{"id": 3, "gone": "true"}], [{"id": 1, "name": "n" * 41}],
            [{"id": 1, "name": "\u00e9" * 40, "role": "outlet", "gone": False}], [{"id": 1, "name": 7}],
            [{"id": 5, "add": {"centroid_mm": [1, 2, 3], "centroid_m": [0.001, 0.002, 0.003], "shape": "s" * 25,
                               "kind": 4, "width_mm": -3, "height_mm": True, "diameter_mm": 0, "flow_area_mm2": 12,
                               "inner_diameter_mm": 2.5, "normal": [0, 1]}, "role": "inlet"}],
            [{"id": 6, "add": "here"}], [{"id": 6, "add": []}], [{"id": 6, "add": {"centroid_mm": [1, "2", 3]}}],
            [{"id": 7, "add": {"centroid_mm": [1e308, 0, 0], "diameter_mm": 2 ** 63}}],
            [{"id": 2, "role": "outlet"}] * 3, [{"id": 1, "role": "inlet"}] * 201,
        ])
    if r.random() < float(os.environ.get("CONVERTED", "0.3")):
        b = converted(b)
    if r.random() < 0.15 and isinstance(b.get("opening_edits"), list) and b["opening_edits"]:
        # (an edit pydantic converts: an id as a string or a float, `gone` as a word)
        e = b["opening_edits"][0]
        if isinstance(e, dict) and isinstance(e.get("id"), int) and not isinstance(e.get("id"), bool):
            e["id"] = r.choice([str(e["id"]), float(e["id"])])
            if "gone" in e and isinstance(e["gone"], bool):
                e["gone"] = r.choice(["true", "no", 1, 0])
    raw = json.dumps(b).encode("utf-8", "surrogatepass")
    return raw, ("text/plain" if r.random() < 0.01 else "application/json")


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


def a_case(sid, now):
    """Everything one ask is made on, as a function of now (the times are put again before each side)."""
    if r.random() < 0.92:
        s = copy.deepcopy(r.choice(OPUS))
    else:
        s = copy.deepcopy(r.choice(OLDER))
    if ROUTES and r.random() < 0.3:
        s["messages"] = copy.deepcopy(r.choice(ROUTES))
    source = r.choice(list(SOURCES)) if r.random() < 0.85 else r.choice([ECXML, ECXML_NEW])
    check, full = stored_check(now)
    ecxml_gate = None
    if source in (ECXML, ECXML_NEW):
        # (agent AE) an ECXML thermal model is Opus's only at the plan step or after (engineer_owner.applies_data: an
        # FEA solid with a plan's payload in the gate): its converter fixed the unit (`gh.ensure_fixed_unit`)
        if r.random() < 0.8:
            s["purpose"], s["dimensionality"] = "structural", "3D"
        if r.random() < 0.8:
            ecxml_gate = {"status": "awaiting_confirmation", "expires_in": r.choice([3600, 3600, -30]),
                          "payload": {"engine": "fea", "plan": "p-1"}, "owner": "recorder-user", "session": sid}
        if r.random() < 0.6 and isinstance(check, dict):
            check = copy.deepcopy(r.choice(THERMAL))
            check["facts"] = {"size_mm": [180.0, 120.0, 40.0], **check["facts"], "check_mode": "thermal"}
            check["proposal"] = check.get("proposal") or {"part": "Board", "size_mm": [180, 120, 40], "scale_to_m": 0.001}
            check["named"], check["check_mode"] = True, "thermal"
    gate_pick = r.random()
    shell = r.choice([None, None, {"status": "measuring", "run": "r-41"}, {"status": "measuring"},
                      {"status": "ready", "run": "r-1"}, b"{cut"])
    earlier = None
    if r.random() < 0.3:
        earlier = {"confirmed_at": now - 60, "owner_id": "recorder-user", "message": "earlier", "patches": [],
                   "input_kind": "solid-body", "fea_mesh_as": r.choice(["solid", "solid", "", "shell"]), "scale_to_m": 0.001}
    if os.environ.get("FOCUS") == "surface" and r.random() < 0.7:
        # (agent AE, FOCUS=surface) Opus's FEA part whose file is a surface, or whose surface reading is still to come:
        # the plan's record says FEA, the stored check is a named FEA reading of a B-rep with no solid
        s = copy.deepcopy(r.choice(OPUS))
        s["purpose"], s["dimensionality"] = "structural", "3D"   # (the FEA route, whatever the drawn columns said)
        source, ecxml_gate = r.choice(list(SOURCES)), None
        f = copy.deepcopy(r.choice(FACTS))
        f.update({"solids": 0, "source_format": "step"})
        f.pop("validity", None)
        status = "ready"
        if r.random() < 0.25:
            f.pop("fea_measure", None)
            status = r.choice(["pending", "scouted"])
        else:
            reading = {"kind": "surface", "why": "", "faces": 12, "sheets": 1}
            if r.random() < 0.6:
                reading["two_skins"] = r.choice([
                    {"thickness_mm": 3.0, "thickness_lo_mm": 2.95, "thickness_hi_mm": 3.05, "route": "sewn into a solid"},
                    {"thickness_mm": 2.5, "thickness_lo_mm": 1.2, "thickness_hi_mm": 4.0, "route": "sewn into a solid"},
                    {"thickness_mm": 2.5, "thickness_lo_mm": 1.2, "thickness_hi_mm": 4.0},
                    {"thickness_mm": "1.5", "thickness_lo_mm": " 1.4 ", "thickness_hi_mm": "1.6"},
                    {"thickness_lo_mm": 1.0, "thickness_hi_mm": 1.01}, {"thickness_mm": "thick"}, {}])
            f["fea_measure"] = {"surface_model": reading, "scale_to_m": 0.001}
        check, full = {"status": status, "named": r.random() < 0.8, "facts": f,
                       "proposal": {"size_mm": [120, 80.5, 40], "up_axis": "+z", "scale_to_m": 0.001}}, None
    return {
        "sid": sid, "session": s, "source": source, "job": JOB if r.random() < 0.04 else None, "ecxml_gate": ecxml_gate,
        "interp": r.choice([None, None, "mm", "mm", "m", "in"]) if r.random() < 0.95 else "bad", "gate_pick": gate_pick,
        "check": check, "full": full, "shell": shell, "earlier": earlier, "allowed": r.random() < 0.5,
        "standard": r.choice([None, ("  Global size 10 mm.\n", "Triangles ", False), ("tria mesh only", "quads", False),
                              ("at most 5 % of trias", "", False), ("Quads only, 4 mm", "quads", True),
                              ("AT MOST 2.5% TRIANGLES", "quads", False), ("", "triangles", False), ("Aspect ratio under 4.", "", True),
                              ("Use quad-dominant shells", "QUADS", True)]),
        "body": a_body(),
        "plan": {"analysis": "fea", "flow": "", "said": "a stress check", "why": "", "at": now}
        if os.environ.get("FOCUS") == "surface" and isinstance(check, dict) and isinstance(check.get("facts"), dict)
        and "solids" in check["facts"]
        and r.random() < 0.8 else r.choice([None, None, {}, {"analysis": "fea", "flow": "", "said": "a stress check", "why": "", "at": now},
                          {"analysis": "external_cfd", "flow": "external", "said": "air round it", "why": "", "at": now},
                          {"analysis": "internal_cfd", "flow": "internal", "said": "water through it", "why": "",
                           "at": now},
                          {"analysis": "internal_cfd", "flow": "internal", "at": now,
                           "inputs": {"openings": {"1": {"by": "user", "role": "inlet"}}, "added": []}},
                          {"analysis": "cfd", "flow": ""}, {"flow": "internal"}, {"flow": "external"},
                          {"analysis": "sideways"}, b"{cut", [1]]),
    }


async def apply(db, case, interps, now):
    sid, s = case["sid"], case["session"]
    gp = case["gate_pick"]
    if gp < 0.3:
        gate = {"approval": {"status": "awaiting_confirmation", "expires_at": now + 3600, "owner": "recorder-user",
                             "session": sid}, "selection": {"id": "sel-1"}}
    elif gp < 0.45:
        gate = {"approval": {"status": "awaiting_confirmation", "expires_at": now - 30}, "selection": None}
    elif gp < 0.6:
        gate = s.get("intake_gate") if isinstance(s.get("intake_gate"), dict) else None
    else:
        gate = None
    if case.get("ecxml_gate") is not None:
        a = {k: v for k, v in case["ecxml_gate"].items() if k != "expires_in"}
        gate = {"approval": {**a, "expires_at": now + case["ecxml_gate"]["expires_in"]}, "selection": {"id": "sel-2"}}
    j = lambda v: None if v is None else json.dumps(v)
    iid = None
    if case["interp"] and case["source"] in interps:
        iid = interps[case["source"]].get(case["interp"])
    # the interpretations a side recorded go (any session still bound to one lets it go first)
    seeded = [uuid.UUID(i) for i in SEEDED]
    await db.execute("UPDATE chat_sessions SET geometry_interpretation_id = NULL WHERE NOT (geometry_interpretation_id = "
                     "ANY($1::uuid[]))", seeded)
    await db.execute("DELETE FROM geometry_interpretations WHERE NOT (id = ANY($1::uuid[]))", seeded)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, "
        "geometry_interpretation_id = $10, updated_at = '2026-01-01 00:00:00+00' WHERE id = $1", uuid.UUID(sid),
        s.get("purpose") if isinstance(s.get("purpose"), str) else None,
        s.get("dimensionality") if isinstance(s.get("dimensionality"), str) else None,
        s.get("input_kind") if isinstance(s.get("input_kind"), str) else None,
        json.dumps(s.get("messages") if isinstance(s.get("messages"), list) else []),
        j(gate), j(s.get("intake_patches")), uuid.UUID(case["source"]),
        uuid.UUID(case["job"]) if case["job"] else None, uuid.UUID(iid) if iid else None)
    BASE[sid] = await db.fetchval("SELECT updated_at FROM chat_sessions WHERE id = $1", uuid.UUID(sid))
    await db.execute("UPDATE organizations SET repair_auto_accept_allowed = $2 WHERE id = $1", uuid.UUID(ORG),
                     case["allowed"])
    # (agent AE) the team's meshing standard: where a surface's shell elements start (shell_elements.start)
    await db.execute("DELETE FROM organization_meshing_standards WHERE organization_id = $1", uuid.UUID(ORG))
    if case["standard"] is not None:
        text, shell, shell_set = case["standard"]
        await db.execute("INSERT INTO organization_meshing_standards (organization_id, text, reading, updated_by, updated_at, "
                         "shell_elements, shell_elements_set) VALUES ($1, $2, NULL, 'recorder@example.com', now(), $3, $4)",
                         uuid.UUID(ORG), text, shell, shell_set)
    clear(sid)
    gc = f"sessions/{sid}/geometry_check/"
    check = case["check"]
    if isinstance(check, dict) and "preview_at" in check:
        check = {**check, "preview_at": now - (case["now0"] - check["preview_at"])}
    if check is not None:
        put(gc + "scout.json", check)
    if case["shell"] is not None:
        put(gc + "shell/status.json", case["shell"] if isinstance(case["shell"], bytes)
            else {**case["shell"], "written_at": now - 5})
    if case["earlier"] is not None:
        put(gc + "confirmed.json", case["earlier"])
    if case["plan"] is not None:
        put(gc + "opus_stage.json", case["plan"])


SEEDED = []
BASE = {}  # each session's updated_at as the part was written (a trigger moves it on every UPDATE)


async def seed_rows(db):
    """An ECXML upload, and per upload the units a session may hold: a file-declared mm, a user-confirmed m and in, and
    one GeometryInterpretationRef refuses (a scale that is not its unit's)."""
    await db.execute("INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, "
                     "sha256, size_bytes, created_at) VALUES ($1, 'recorder-user', $2, 'Board.ecxml', '.ecxml', "
                     "'sources/x/Board.ecxml', repeat('e', 64), 1024, now())", uuid.UUID(ECXML), uuid.UUID(ORG))
    await db.execute("INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, "
                     "sha256, size_bytes, created_at) VALUES ($1, 'recorder-user', $2, 'Rack.xml', ' .XML ', "
                     "'sources/x/Rack.xml', repeat('d', 64), 2048, now())", uuid.UUID(ECXML_NEW), uuid.UUID(ORG))
    interps = {}
    for n, src in enumerate([*SOURCES, ECXML, ECXML_NEW]):
        mine = {}
        for k, (name, unit, scale, basis) in enumerate((("mm", "mm", 0.001, "file_declared"), ("m", "m", 1.0, "user_confirmed"),
                                                        ("in", "in", 0.0254, "user_confirmed"),
                                                        ("bad", "in", 0.001, "file_declared"))):
            if src == ECXML_NEW and name == "mm":
                continue
            iid = f"0c61e000-0000-4000-8000-0000000{n:02d}{k:03d}"
            await db.execute("INSERT INTO geometry_interpretations (id, owner_id, geometry_source_id, unit, scale_to_metres, "
                             "basis, evidence, created_at, organization_id) VALUES ($1, 'recorder-user', $2, $3, $4, $5, "
                             "'seeded', now(), $6)", uuid.UUID(iid), uuid.UUID(src), unit, scale, basis, uuid.UUID(ORG))
            mine[name] = iid
        interps[src] = mine
    for row in await db.fetch("SELECT id FROM geometry_interpretations"):
        SEEDED.append(str(row["id"]))
    return interps


def ask(port, sid, body, ctype):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/geometry/{sid}/check/confirm", data=body, method="POST",
                                 headers={"X-User-Id": "recorder-user", "Content-Type": ctype})
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


def pushes_of(sid, during):
    """What `during()` gives, and what was pushed on the part's channel meanwhile (the card's `live_card` push after
    the user's edits on the part are kept)."""
    try:
        canon = str(uuid.UUID(sid))
    except ValueError:
        canon = sid
    sub = Q.pubsub()
    sub.subscribe(f"chat:{canon}:live")
    sub.get_message(timeout=1.0)
    got = during()
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"])
    sub.close()
    return got, pushed


Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))


def queues():
    out = {}
    for k in Q.keys("*"):
        if b"rl:" in k or b"run_log" in k:
            continue
        if Q.type(k) == b"list":
            out[k] = Q.llen(k)
    return out


async def left(db, sid):
    """What a side leaves: the session's columns, the new interpretations, the objects under the part's folder."""
    try:
        canon = str(uuid.UUID(sid))
    except ValueError:
        return None
    row = await db.fetchrow("SELECT input_kind, intake_patches::text AS p, intake_gate::text AS g, "
                            "geometry_interpretation_id AS i, messages::text AS m, updated_at FROM chat_sessions WHERE id = $1",
                            uuid.UUID(canon))
    new = await db.fetch("SELECT id, owner_id, organization_id, geometry_source_id, unit, scale_to_metres, basis, evidence "
                         "FROM geometry_interpretations WHERE NOT (id = ANY($1::uuid[])) ORDER BY unit, geometry_source_id",
                         [uuid.UUID(i) for i in SEEDED])
    names = {str(n["id"]): f"new:{n['unit']}" for n in new}
    cols = None
    if row is not None:
        gate = json.loads(row["g"]) if row["g"] else None
        gate = json.loads(afresh(json.dumps(fresh(gate)).encode())) if gate is not None else None
        cols = (row["input_kind"], json.loads(row["p"]) if row["p"] else None, gate,
                names.get(str(row["i"]), str(row["i"])), afresh(row["m"].encode()), row["updated_at"] != BASE.get(canon))
    rows = [(n["owner_id"], str(n["organization_id"]), str(n["geometry_source_id"]), n["unit"], n["scale_to_metres"],
             n["basis"], n["evidence"]) for n in new]
    objs = {}
    for name, raw in objects(canon).items():
        raw = re.sub(rb'"confirmed_at": -?[0-9][0-9.e+-]*', b'"confirmed_at": *', raw)
        raw = re.sub(rb'"(written_at|preview_at|at|since)": -?[0-9][0-9.e+-]*', rb'"\1": *', raw)
        # (the older route's chat turn: its reply key is a fresh uuid4 on each side)
        raw = afresh(raw)
        name = re.sub(r"[0-9a-f]{32}", "<key>", name)
        objs[name] = raw
    return cols, rows, objs


FRESH = ("id", "token_id", "selection_id", "created_at", "expires_at", "invalidated_at")
AFRESH = [(rb"[0-9a-f]{32}", b"<key>"), (rb"c_[0-9a-f]{12}", b"c_*"), (rb"17[0-9]{8}\.[0-9]+", b"<now>"),
          (rb"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]+)?\+00:00", b"<time>")]


def afresh(raw):
    """Bytes with what each side makes afresh blanked: random keys and ids, the clock (the older route's chat turn
    writes a plan, a card and a reply slot with them)."""
    for pat, to in AFRESH:
        raw = re.sub(pat, to, raw)
    return raw


def fresh(v):
    """A value with what each side makes afresh blanked: ids, and times (the older route's chat turn writes a plan)."""
    if isinstance(v, dict):
        return {k: "*" if k in FRESH and not isinstance(x, (dict, list)) else fresh(x) for k, x in v.items()}
    if isinstance(v, list):
        return [fresh(x) for x in v]
    return v


def same_answer(py, rs):
    """(same, a held preview's seconds one apart)."""
    if py == rs:
        return True, False
    if py[:2] != rs[:2] or py[0] != 409:
        return False, False
    a, b = re.split(rb"(\d+)", py[2]), re.split(rb"(\d+)", rs[2])
    if len(a) != len(b):
        return False, False
    for i, (x, y) in enumerate(zip(a, b)):
        if x != y and not (i % 2 == 1 and abs(int(x) - int(y)) <= 1):
            return False, False
    return True, True


def landing(sid, full, after):
    """The full reading lands while the request waits on the preview."""
    def go():
        time.sleep(after)
        put(f"sessions/{sid}/geometry_check/scout.json", full)
    t = threading.Thread(target=go)
    t.start()
    return t


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    interps = await seed_rows(db)
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/check/confirm" in l]
    bad, asked, near, turns, statuses, rust, tally = 0, 0, 0, 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "60"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 5 == 0 else [])
        for sid in sids:
            now = time.time()
            case = a_case(sid if sid in OWN else OWN[0], now)
            case["now0"] = now
            body, ctype = case["body"]
            got = []
            for port in (18100, 18200):
                await apply(db, case, interps, time.time())
                q0 = queues()
                t = landing(case["sid"], case["full"], 3.0) if case["full"] is not None else None
                had = len(lines())
                answer, pushed = await asyncio.to_thread(pushes_of, sid, lambda: ask(port, sid, body, ctype))
                if t is not None:
                    t.join()
                q1 = queues()
                got.append((answer, await left(db, sid), {k: q1.get(k, 0) - q0.get(k, 0) for k in set(q0) | set(q1)
                                                          if q1.get(k, 0) != q0.get(k, 0)}, len(lines()) == had, pushed))
            (pa, pl, pq, _, pp), (ra, rl, rq, by_rust, rp) = got
            asked += 1
            statuses[pa[0]] = statuses.get(pa[0], 0) + 1
            k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
            rust[k] = rust.get(k, 0) + 1
            if pa[0] in (403, 409, 422) and pa[2].startswith(b'{"detail":"'):
                why = f"{pa[0]}: " + json.loads(pa[2])["detail"][:38]
                tally[why] = tally.get(why, 0) + 1
            if pa[0] == 200 and pl and pl[0] and pl[0][3].startswith("new:"):
                tally["unit recorded"] = tally.get("unit recorded", 0) + 1
            if pa[0] == 200 and pl and pl[0] and isinstance(pl[0][2], dict) and \
                    (pl[0][2].get("approval") or {}).get("status") == "invalidated":
                tally["proposal withdrawn"] = tally.get("proposal withdrawn", 0) + 1
            if pa[0] == 200 and pl and b'"fea_mesh_as": "shell"' in pl[2].get("geometry_check/confirmed.json", b""):
                tally[f"settled a shell: {k}"] = tally.get(f"settled a shell: {k}", 0) + 1
            if pl and "geometry_check/shell/cancel.json" in pl[2]:
                tally["mid-surface stopped"] = tally.get("mid-surface stopped", 0) + 1
            if case["source"] in (ECXML, ECXML_NEW):
                tally[f"ECXML: {k}"] = tally.get(f"ECXML: {k}", 0) + 1
            if case["source"] in (ECXML, ECXML_NEW) and case["interp"] != "mm" and pl and pl[0] and \
                    pl[0][3] in (interps[ECXML]["mm"], "new:mm"):
                tally[f"fixed unit bound: {k}"] = tally.get(f"fixed unit bound: {k}", 0) + 1
            if pa[0] == 500:
                tally[f"500: {k}"] = tally.get(f"500: {k}", 0) + 1
            if pa[0] == 500 and case["earlier"] is not None:
                tally["500 with an earlier copy"] = tally.get("500 with an earlier copy", 0) + 1
            if b'"opening_edits": [{' in body:
                tally[f"edits on the part: {k}"] = tally.get(f"edits on the part: {k}", 0) + 1
            if b"\\u0000" in body:
                tally[f"a name jsonb refuses: {k}"] = tally.get(f"a name jsonb refuses: {k}", 0) + 1
            ok, close = same_answer(*((a[0], a[1], afresh(a[2])) for a in (pa, ra)))
            near += close
            if not by_rust and pa[0] == ra[0] == 200 and b'"continued_with"' in pa[2] and b'"continued_with"' in ra[2]:
                # the older route's chat turn, Python on both sides: its engine pick and plan read records this check
                # does not put back (the run's selection, the intake's caches), so only its status is compared
                turns += 1
                continue
            if pp:
                tally[f"pushed: {k}"] = tally.get(f"pushed: {k}", 0) + 1
            if not (ok and pl == rl and pq == rq and pp == rp):
                bad += 1
                if bad < 8:
                    print("DIFF", rnd, sid, body[:400], "\n  python", pa, "\n  rust  ", ra)
                    if pl != rl and pl and rl:
                        for what, x, y in zip(("columns", "interpretations"), pl[:2], rl[:2]):
                            if x != y:
                                print(f"  {what} python", x, f"\n  {what} rust  ", y)
                        for name in sorted(set(pl[2]) | set(rl[2])):
                            if pl[2].get(name) != rl[2].get(name):
                                print(f"  {name} python", pl[2].get(name), f"\n  {name} rust  ", rl[2].get(name))
                    elif pl != rl:
                        print("  left python", pl, "\n  left rust  ", rl)
                    if pq != rq:
                        print("  queues", pq, rq)
                    if pp != rp:
                        print("  pushed", pp, rp)
    await db.close()
    why = {}
    for line in open(os.path.join(e.get("CHECK_TMP", "/tmp"), "cc-rust.log"), errors="replace"):
        if "geometry confirm: left to Python" in line:
            w = line.rsplit(": ", 1)[-1].strip()[:50]
            why[w] = why.get(w, 0) + 1
    print(f"handed to Python, why (before and after counting): {why}")
    print(f"asked {asked}, statuses {statuses}, differ {bad}, held seconds one apart {near}, older route's chat turn "
          f"(Python twice, status only) {turns}; {rust}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
