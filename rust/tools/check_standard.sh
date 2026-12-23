#!/usr/bin/env bash
# The organisation's meshing standard with words (PUT and GET /api/v1/organization/meshing-standard): the same
# sequence of saves and reads, from a fresh database each time, against the Python API alone and against the Rust
# front door, which keeps the route (body, credential, organisation, both transactions, audit) and asks the
# geometry service (runtime/geometry_service.py, ADR-012) for the engine calls: the reading kept with the same
# words or read now by the builder model (engines/meshing_standard.read_at_save), and the page's lines
# (MS.understood). The builder model is rust/tools/fake_models.py (OpenAI Responses, streamed): a tool call that
# reads the words, then a reply with no tool call (saved unread). Compared per step: the answer (status, body with
# updated_at blanked) and the stored row (text, reading without its read_at, switch). Exit 0 when they agree.
# Needs the recording stack up and rust/app built (target/debug/run_api).
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE=18350
STD_ENV="$(mktemp -p "$LOGS" standard-env.XXXX)"
# a made-up key: the only provider reachable is the fake one
{ grep -v '^GEOMETRY_SERVICE_\|^OPENAI_API_KEY=\|^OPENAI_BASE_URL=\|^BUILDER_PROVIDER=\|^BUILDER_MAX_ATTEMPTS=\|^AI_DECISION_CACHE=' "$ENV_FILE"
  echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'
  echo "OPENAI_BASE_URL=http://127.0.0.1:$FAKE/v1"; echo 'OPENAI_API_KEY=fake-check-key'
  echo 'BUILDER_PROVIDER=openai'; echo 'BUILDER_MAX_ATTEMPTS=1'; echo 'AI_DECISION_CACHE=off'; } > "$STD_ENV"
set -a; . "$STD_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$STD_ENV"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300 $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" $FAKE >"$LOGS/std-fake.log" 2>&1 & FK=$!
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/std-python.log" 2>&1 & PY=$!
GEOMETRY_SERVICE_PORT=18300 "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/std-service.log" 2>&1 & GS=$!
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/std-rust.log" 2>&1 & RS=$!
trap 'kill $FK $PY $GS $RS 2>/dev/null || true; rm -f "$STD_ENV"' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done

ROOT="$ROOT" FAKE=$FAKE "$ROOT/.venv/bin/python" -I - <<'PY'
import json, os, re, subprocess, sys, urllib.error, urllib.request
sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
from model_scenarios import r_call, r_stream, r_text, response
ROOT, FAKE = os.environ["ROOT"], int(os.environ["FAKE"])
ARGS = json.dumps({"stated_unit": "mm",
                   "sizes": [{"what": "global", "value": 10, "unit": "mm", "quote": "Global element size 10 mm"}],
                   "counts": [], "layers": [], "local": [], "physics": [], "element_kind": [], "limits": [],
                   "other": [{"quote": "Keep the bolts tidy", "kind": "not_mesh"}], "controls": [],
                   "strictness": [], "applies_to": {"whole": [], "lines": []}})
ANSWERS = [r_stream(response([r_call("mesh_requirements", ARGS)])), r_stream(response([r_text("No idea.")]))]
U, NOBODY = {"X-User-Id": "recorder-user"}, {"X-User-Id": "nobody@example.com"}
STEPS = [("PUT", {"text": "Global element size 10 mm\r\nKeep the bolts tidy  "}, U),
         ("GET", None, U),
         ("PUT", {"text": "Global element size 10 mm\nKeep the bolts tidy", "shell_elements": "triangles"}, U),
         ("GET", None, U),
         ("PUT", {"text": "  Max element 5 mm", "shell_elements_set": True}, U),
         ("GET", None, U),
         ("PUT", {"text": "Max element 5 mm"}, NOBODY),
         ("PUT", {"text": "", "shell_elements": "triangles"}, U),
         ("PUT", {}, U),
         ("GET", None, U)]


def control(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{FAKE}/_control/{path}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


def row():
    sql = ("SELECT coalesce(json_agg(json_build_object('text', text, 'reading', CASE WHEN jsonb_typeof(reading) = 'object' THEN reading - 'read_at' ELSE reading END, "
           "'shell', shell_elements, 'set', shell_elements_set)), '[]'::json) FROM organization_meshing_standards")
    return subprocess.run(["docker", "exec", "hexera-record-postgres-1", "psql", "-tA", "-U", "meshpipeline", "-d",
                           "meshpipeline", "-c", sql], check=True, capture_output=True, text=True).stdout.strip()


def run(port):
    subprocess.run([os.path.join(ROOT, "rust", "tools", "db_reset.sh")], check=True)
    control("script", {"responses": ANSWERS})
    out = []
    for method, body, headers in STEPS:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/organization/meshing-standard", data=data,
                                     method=method, headers={**headers, **({"Content-Type": "application/json"}
                                                                            if data else {})})
        try:
            r = urllib.request.urlopen(req, timeout=120)
        except urllib.error.HTTPError as e:
            r = e
        text = re.sub(r'"updated_at":"[^"]*"', '"updated_at":"[..]"', r.read().decode())
        out.append((r.status, text, row()))
    asked = control("log")["requests"]
    return out, [(a["path"], a["body"]) for a in asked]


py, py_asked = run(18100)
rs, rs_asked = run(18200)
bad = 0
for (method, body, _), a, b in zip(STEPS, py, rs):
    same = a == b
    bad += not same
    print("SAME" if same else "DIFF", b[0], method, json.dumps(body)[:60], b[1][:110])
    if not same:
        print("   python", a); print("   rust  ", b)
if py_asked != rs_asked or len(py_asked) != 2:
    bad += 1
    print(f"DIFF model requests: python {len(py_asked)}, rust {len(rs_asked)} (2 each expected), same bodies: "
          f"{py_asked == rs_asked}")
else:
    print("SAME model requests (2 each, byte for byte: one read, one unusable answer; the kept reading asked nothing)")
sys.exit(1 if bad else 0)
PY
