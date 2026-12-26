#!/usr/bin/env bash
# The geometry service (rust/DECISIONS.md ADR-012) end to end: POST /api/v1/geometry/{session}/check/faces/at and
# POST /api/v1/simulation/{job}/faces/at (a finished run's face pick), GET .../check/thickness and .../check/plan-sizes (wall_map.payload, plan_sizes.next_payload) and
# GET .../check (the stage's main read; .../check/model, which Python no longer has, is a 404 from both) asked of
# the Python API alone (face_pick.face_at in process) and of the Rust front door, which asks the geometry service
# (runtime/geometry_service.py) for the same function. A face map is built from a 10 mm cube's triangles and kept for
# s5 (no run yet); s6 has none (404), s1's run started (409), another tenant's session is not found. Answers must be
# identical, and the front door may leave to Python only the bodies pydantic judges (a short point, strings).
# The service's `served_proposal` (the confirm's proposal drawn again for Opus's part) is asked directly against the
# in-process `served_for_opus` over 160 stored checks of every shape (agent AE).
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
GS_ENV="$(mktemp -p "$LOGS" geometry-service-env.XXXX)"
{ grep -v '^GEOMETRY_SERVICE_' "$ENV_FILE"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; } > "$GS_ENV"
set -a; . "$GS_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$GS_ENV"
FALLBACKS="$LOGS/geometry-service-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
# the stage of a kept model spec: s8 (structural, 3D) and s2 (structural, 2D) on the FEA route, by the
# part check's confirmation; s8 is the AI mesh engineer's solid (the word reader's verdicts are not said), s2 is not
docker exec -i hexera-record-postgres-1 psql -q -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline >/dev/null <<'SQL'
UPDATE chat_sessions SET messages = '[{"role": "user", "content": "Static load on the fin plate, steel, 3 mm wall"},
  {"role": "assistant", "content": "GEOMETRY CHECK (confirmed by the user): a solid part for structural analysis (FEA)."}]'
 WHERE id IN ('0a5e0000-0000-4000-8000-000000000008', '0a5e0000-0000-4000-8000-000000000002');
UPDATE chat_sessions SET purpose = 'structural', dimensionality = '2D' WHERE id = '0a5e0000-0000-4000-8000-000000000002';
UPDATE chat_sessions SET messages = '[{"role": "user", "content": "Air flows through the heat exchanger"},
  {"role": "assistant", "content": "GEOMETRY CHECK (confirmed by the user): a fluid domain for internal flow."}]'
 WHERE id = '0a5e0000-0000-4000-8000-000000000004';
SQL
"$ROOT/.venv/bin/python" -I - <<'PY'
import json, sys
sys.path.insert(0, "src")
from meshpipeline.runtime.composition import install_adapters
install_adapters()
from meshpipeline.application import face_pick
from meshpipeline.application.geometry_check import check_object_key
from meshpipeline.cad import face_map as FM
from meshpipeline.contracts.object_storage import get_object_store
c = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
quads = [(0, 1, 2, 3), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 3, 7, 4)]
tris = [[c[a], c[b], c[d]] for q in quads for (a, b, d) in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))]
fm = FM.from_triangles(tris, scale_to_m=0.001)
sid = "0a5e0000-0000-4000-8000-000000000005"
kept = face_pick.keep(sid, fm)
assert kept, "the face map was not kept"
# the wall the check measured under three of the faces (cad/fea_measure's record), for the Thickness view
measure = {"scale_to_m": 0.001, "faces": {
    "Region_1": {"thickness_wall_mm": 2.5, "thin_spots": [{"thickness_mm": 1.25, "at_mm": [1.0, 2.0, 0.0]},
                                                          {"thickness_mm": 3.0, "at_mm": [5.0, 5.0, 0.0]}]},
    "Region_2": {"thickness_min_mm": 3.0}, "Region_4": {"relief": True, "thickness_wall_mm": 9.0}},
    "thickness": {"min_mm": 1.0, "at_mm": [0.5, 0.5, 0.5]}}
record = {"status": "ready", "session_id": sid,
          "facts": {face_pick.FACT_KEY: kept, "scale_to_m": 0.001, "fea_measure": measure}}
import tempfile, pathlib
with tempfile.TemporaryDirectory() as tmp:
    path = pathlib.Path(tmp) / "scout.json"
    path.write_text(json.dumps(record))
    get_object_store().upload_file(local_path=path, object_key=check_object_key(sid, "scout.json"))
print("face map kept for s5:", kept["faces"], "faces")
from meshpipeline.application import model_spec as SPEC
from meshpipeline.contracts import model_spec as MS
read = MS.empty()
read["said"] = [{"text": "steel", "applied_as": "material steel", "status": "applied", "why": ""},
                {"text": "3 mm wall", "applied_as": "shell 3 mm", "status": "next_best", "why": "a solid is meshed"},
                {"text": "bolt preload", "applied_as": "", "status": "not_possible", "why": "no preload yet"}]
read["by"], read["by_why"] = "words", "the reader"
for n, size in (("8", [100.0, 50.0, 3.0]), ("2", [40.0, 20.0, 2.0])):
    other = "0a5e0000-0000-4000-8000-00000000000" + n
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "scout.json"
        path.write_text(json.dumps({"status": "ready", "session_id": other,
                                    "proposal": {"size_mm": size, "part": "Fin plate", "up_axis": "+z"}}))
        get_object_store().upload_file(local_path=path, object_key=check_object_key(other, "scout.json"))
    SPEC.save(other, {"read": read, "edits": [{"path": "bodies.Part_1.material", "value": "aluminium"}], "key": "x"})
print("model panels kept for s8, s2")
# the stage's main read (GET .../check): a scout queued long ago with no worker (time-boxed to failed), a failed
# check, and a ready flow part with a picture (presigned) and its skin
def put(sid_n, name, record):
    other = "0a5e0000-0000-4000-8000-00000000000" + sid_n
    with tempfile.TemporaryDirectory() as tmp:
        path = pathlib.Path(tmp) / "f"
        path.write_text(json.dumps(record))
        get_object_store().upload_file(local_path=path, object_key=check_object_key(other, name))
    return other
put("3", "scout.json", {"status": "pending", "written_at": 1000.0, "source": {"kind": "upload"}})
put("7", "scout.json", {"status": "failed", "reason": "The file could not be read.", "step": "scout"})
s4 = "0a5e0000-0000-4000-8000-000000000004"
put("4", "scout.json", {"status": "ready", "written_at": 1000.0, "check_mode": "flow",
                        "proposal": {"part": "Heat exchanger", "size_mm": [120.0, 80.0, 40.0], "up_axis": "+z"},
                        "snapshots": [{"name": "iso", "facing": [1, 1, 1], "object_key": check_object_key(s4, "iso.png")}],
                        "skin_key": check_object_key(s4, "skin.json"),
                        "facts": {"scale_to_m": 0.001, "upload_name": "Wärmetauscher.step", "solids": 1}})
put("4", "confirmed.json", {"repair_goal": "fidelity", "repair_auto_accept": True})
print("stage checks kept for s3, s4, s7")
PY

"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/gs-python.log" 2>&1 & PY=$!
GEOMETRY_SERVICE_PORT=18300 "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/gs-service.log" 2>&1 & GS=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/gs-rust.log" 2>&1 & RS=$!
trap 'kill $PY $GS $RS 2>/dev/null || true; rm -f "$GS_ENV"' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done

FALLBACKS="$FALLBACKS" "$ROOT/.venv/bin/python" -I - <<'PY'
import json, os, re, sys, urllib.error, urllib.request
G = "/api/v1/geometry/"
S5, S6, S1 = ("0a5e0000-0000-4000-8000-00000000000" + n for n in "561")
SB = "0b5e0000-0000-4000-8000-000000000001"
CASES = [(S5, {"point_m": [0.005, 0.005, 0.0]}), (S5, {"point_m": [0.005, 0.005, 0.0], "normal": [0, 0, -1]}),
         (S5, {"point_m": [0.010, 0.005, 0.005], "normal": None}), (S5, {"point_m": [5.0, 5.0, 5.0]}),
         (S5, {"point_m": [0.005, 0.0, 0.005], "normal": [0.0, -1.0, 0.0], "extra": 1}),
         (S6, {"point_m": [0.005, 0.005, 0.0]}), (S1, {"point_m": [0, 0, 0]}), (SB, {"point_m": [0, 0, 0]}),
         (S5, {"point_m": [0.005, 0.005]}), (S5, {"point_m": ["0.005", 0.005, 0]})]
CASES += [(S5, None), (S6, None), (S1, None), (SB, None), ("%7B" + S5 + "%7D", None)]  # the Thickness view
CASES += [(sid, "sizes") for sid in (S5, S6, S1, SB, "0a5e0000-0000-4000-8000-000000000003")]  # the Sizes view
J5, J6, JB = "0a10b000-0000-4000-8000-000000000005", "0a10b000-0000-4000-8000-000000000006", "0b10b000-0000-4000-8000-000000000001"
RUN = [(J5, {"point_m": [0.005, 0.005, 0.0]}), (J5, {"point_m": [0.005, 0.005, 0.0], "patch": "Mid_1"}),
       (J5, {"point_m": [5, 5, 5]}), (J5, {}), (J5, {"point_m": [1, 2]}), (J5, {"point_m": [True, 0.005, 0]}),
       (J5, {"point_m": [0.005, 0.005, 0], "normal": [0, 0, None]}), (J6, {"point_m": [0, 0, 0]}),
       (JB, {"point_m": [0, 0, 0]}), (J5, {"point_m": ["1", 0, 0]}), (J5, [1, 2, 3])]
CASES += [("run:" + j, b) for j, b in RUN]
S8, S2 = "0a5e0000-0000-4000-8000-000000000008", "0a5e0000-0000-4000-8000-000000000002"
CASES += [(sid, "model") for sid in (S8, S2, S5, S6, S1, SB, "0a5e0000-0000-4000-8000-000000000003", "x" + S5)]
CASES += [(sid, "check") for sid in (S5, S6, S1, SB, S8, S2) + tuple("0a5e0000-0000-4000-8000-00000000000" + n
                                                                   for n in "347")]
LEFT = 4  # the two bodies pydantic judges, and the two the finished-run pick leaves to Python (a string, a list)
def ask(port, sid, body):
    if sid.startswith("run:"):
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{sid[4:]}/faces/at",
                                     data=json.dumps(body).encode(),
                                     headers={"X-User-Id": "recorder-user", "Content-Type": "application/json"})
    elif body is None or body in ("sizes", "model", "check"):
        view = {None: "check/thickness", "sizes": "check/plan-sizes", "model": "check/model", "check": "check"}[body]
        req = urllib.request.Request(f"http://127.0.0.1:{port}{G}{sid}/{view}",
                                     headers={"X-User-Id": "recorder-user"})
    else:
        req = urllib.request.Request(f"http://127.0.0.1:{port}{G}{sid}/check/faces/at", data=json.dumps(body).encode(),
                                     headers={"X-User-Id": "recorder-user", "Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req)
    except urllib.error.HTTPError as e:
        r = e
    # a presigned picture link is signed at the second it is made: its query is not compared
    return r.status, re.sub(r'(https?://[^"?]+)\?[^"]*', r"\1?<signed>", r.read().decode())
bad = 0
for sid, body in CASES:
    py, rs = ask(18100, sid, body), ask(18200, sid, body)
    same = py == rs
    bad += not same
    print("SAME" if same else "DIFF", rs[0], sid[-2:], json.dumps(body)[:60], rs[1][:80])
    if not same:
        print("   python", py[1][:200])
# (agent AE) `served_proposal` (confirm_check's read of what the stage showed on Opus's part) asked of the service
# directly against `served_for_opus(sid, record).get("proposal")` in process, as JSON text, over stored checks of every
# shape the confirm meets: not named yet (drawn again with what Opus set: none, {}, a flow through it, an FEA solid),
# named, thermal, drawn for Opus already, facts or proposal of no dict shape, NaN and a lone surrogate inside
sys.modules["dotenv"] = None
sys.path.insert(0, "src")
import io, random
from minio import Minio
from meshpipeline.runtime.composition import install_adapters
install_adapters()
from meshpipeline.application.geometry_check import check_object_key, served_for_opus
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False,
              region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
rnd = random.Random(7)
FACTS = []
for line in open("rust/fea-check-rs/inputs.jsonl"):
    d = json.loads(line)
    if d.get("fn") in ("blocker", "stage_route", "assembly_view") and d.get("args") and isinstance(d["args"][0], dict):
        FACTS.append(d["args"][0].get("facts", d["args"][0]) if d["fn"] == "stage_route" else d["args"][0])
FACTS = [f for f in FACTS if isinstance(f, dict) and "$" not in json.dumps(f)][:400]
OPUS_STAGES = [None, {}, {"analysis": "internal_cfd", "flow": "internal"}, {"analysis": "fea", "flow": ""},
               {"analysis": "external_cfd", "flow": "external"}, b"{cut", [1]]
def served_by_service(sid, record_text):
    req = urllib.request.Request("http://127.0.0.1:18300/v1/served_proposal", method="POST",
                                 data=json.dumps({"session_id": sid, "record": record_text}).encode(),
                                 headers={"X-Geometry-Token": "test-geometry-token", "Content-Type": "application/json"})
    try:
        r = urllib.request.urlopen(req)
    except urllib.error.HTTPError as e:
        r = e
    return r.status, json.loads(r.read())
served_bad = served_asked = 0
for n in range(160):
    sid = "0a5e0000-0000-4000-8000-00000000000" + rnd.choice("12345678")
    f = json.loads(json.dumps(rnd.choice(FACTS)))
    f.setdefault("openings", [])
    f.setdefault("size_mm", [120.0, 80.5, 40.0])
    record = {"status": rnd.choice(["ready", "scouted", "pending"]), "named": rnd.random() < 0.2, "facts": f,
              "proposal": {"size_mm": [120, 80.5, 40], "up_axis": "+z", "flow": "internal"}}
    pick = rnd.random()
    if pick < 0.08:
        record["facts"]["check_mode"] = "thermal"
    elif pick < 0.14:
        record["opus_stage"] = {"route": "fea"}
    elif pick < 0.2:
        record[rnd.choice(["facts", "proposal"])] = rnd.choice(["drawn", [1, 2], 7, None])
    elif pick < 0.24:
        record["facts"]["openings"] = "not a list"
    elif pick < 0.28:
        record["proposal"]["note"] = float("nan")
        record["facts"]["part_name"] = "\ud83d half"
    stage = rnd.choice(OPUS_STAGES)
    key = check_object_key(sid, "opus_stage.json")
    try:
        store.remove_object(BUCKET, key)
    except Exception:  # noqa: BLE001 - not there
        pass
    if stage is not None:
        raw = stage if isinstance(stage, bytes) else json.dumps(stage).encode()
        store.put_object(BUCKET, key, io.BytesIO(raw), len(raw))
    text = json.dumps(record)
    try:
        want = (200, {"result": json.dumps(served_for_opus(sid, json.loads(text)).get("proposal"))})
    except Exception as exc:  # noqa: BLE001 - what json.dumps refuses is the service's 500
        want = (500, {"error": {"type": type(exc).__name__, "message": str(exc)[:500]}})
    got = served_by_service(sid, text)
    served_asked += 1
    if got != want:
        served_bad += 1
        print("DIFF served_proposal", n, text[:200], "\n   service", str(got)[:300], "\n   in process", str(want)[:300])
print(f"{'SAME' if not served_bad else 'DIFF'} served_proposal: {served_asked} asked of the service, {served_bad} differ")
bad += served_bad
log = open(os.environ["FALLBACKS"]).read().splitlines() if os.path.exists(os.environ["FALLBACKS"]) else []
if len(log) != LEFT:
    bad += 1
    print(f"DIFF fallbacks: {len(log)} requests left to Python, {LEFT} expected")
else:
    print(f"SAME fallbacks ({LEFT} left to Python, as expected)")
sys.exit(1 if bad else 0)
PY
