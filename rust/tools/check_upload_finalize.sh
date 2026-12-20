#!/usr/bin/env bash
# The direct upload's finish (POST /api/v1/upload/direct/{upload_id}/finalize) end to end: the same sequence of
# begins, PUTs of real bytes to the presigned URL and finishes, from a fresh database each time, against the Python
# API alone (the CAD read in process) and against the Rust front door, which keeps the route (body, credential, name,
# the caller's intent and its state, the store's stat, the discard, the adoption transaction, the greeting) and asks
# the geometry service (runtime/geometry_service.py, ADR-012) for the bytes' checks and unit evidence
# (`upload_evidence`) and for the scout (`start_scout`). GEOMETRY_CHECK_ENABLED=true, so the scout is queued.
# Compared per step: status and body (the presigned URL's query and expires_at blanked: signed at the second it is
# made; ids numbered by first appearance), the rows written (chat_sessions, geometry_sources,
# geometry_interpretations, source_object_cleanups, all columns but their timestamps, ids numbered), whether each
# upload's object is still stored, the session's stored check markers (scout.json and the part-read marker, their
# clock fields blanked) and the Celery messages queued in Redis (task name and body). The front door must answer
# every request itself (no fallback). Needs the recording stack up and rust/app built (target/debug/run_api).
# Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
UF_ENV="$(mktemp -p "$LOGS" upload-finalize-env.XXXX)"
{ grep -v '^GEOMETRY_SERVICE_\|^GEOMETRY_CHECK_ENABLED=' "$ENV_FILE"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'
  echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; echo 'GEOMETRY_CHECK_ENABLED=true'; } > "$UF_ENV"
set -a; . "$UF_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$UF_ENV"
FALLBACKS="$LOGS/upload-finalize-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
rm -f "$FALLBACKS"

"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/uf-python.log" 2>&1 & PY=$!
GEOMETRY_SERVICE_PORT=18300 "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/uf-service.log" 2>&1 & GS=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/uf-rust.log" 2>&1 & RS=$!
trap 'kill $PY $GS $RS 2>/dev/null || true; rm -f "$UF_ENV"' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done

ROOT="$ROOT" FALLBACKS="$FALLBACKS" "$ROOT/.venv/bin/python" -I - <<'PY'
import base64, json, os, re, subprocess, sys, urllib.error, urllib.request
from minio import Minio

ROOT = os.environ["ROOT"]
STEP = open(os.path.join(ROOT, "tests/fixtures/geometry/plate_with_hole_2d.step"), "rb").read()
# a closed 10 mm cube as ASCII STL (no fixture in the repo): 12 facets
C = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
Q = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 4, 7, 3)]
facets = []
for a, b, c, d in Q:
    for t in ((a, b, c), (a, c, d)):
        facets.append("  facet normal 0 0 0\n    outer loop\n" + "".join(
            "      vertex %g %g %g\n" % C[i] for i in t) + "    endloop\n  endfacet\n")
STL = ("solid cube\n" + "".join(facets) + "endsolid cube\n").encode()
U, OTHER, NOBODY = "recorder-user", "other@example.com", "nobody@example.com"
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"),
              access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False,
              region=os.environ.get("MINIO_REGION", "us-east-1"))

# (label, action, args): "begin" name -> upload slot; "put" slot bytes; "finish" slot user filename;
# "raw" path user body (a finish whose id or body is not a begun upload's)
STEPS = [
    ("begin the STEP", "begin", ("a", U, "Plate v2.STEP", len(STEP))),
    ("finish before the PUT (409, kept pending)", "finish", ("a", U, "Plate v2.STEP")),
    ("PUT the STEP", "put", ("a", STEP)),
    ("another tenant finishes it (404)", "finish", ("a", OTHER, "Plate v2.STEP")),
    ("a name the gate refuses (422 before the id)", "finish", ("a", U, "plate.SLDPRT")),
    ("finish the STEP (unit declared: interpretation)", "finish", ("a", U, "Plate v2.STEP")),
    ("finish it again (replay)", "finish", ("a", U, "Plate v2.STEP")),
    ("finish it again, the id upper-case (replay)", "finish_upper", ("a", U, "Plate v2.STEP")),
    ("begin an STL (no organisation: owner scoped)", "begin", ("b", NOBODY, "fin.stl", len(STL))),
    ("PUT the STL", "put", ("b", STL)),
    ("finish the STL (no unit: no interpretation)", "finish", ("b", NOBODY, "fin.stl")),
    ("begin an empty file", "begin", ("c", U, "empty.step", 10)),
    ("PUT nothing", "put", ("c", b"")),
    ("finish the empty file (422, discarded)", "finish", ("c", U, "empty.step")),
    ("finish it again (410)", "finish", ("c", U, "empty.step")),
    ("begin a non-geometry .step", "begin", ("d", U, "notes.step", 40)),
    ("PUT text", "put", ("d", b"these are meeting notes, not a STEP file\n")),
    ("finish the non-geometry file (refused by the content check, discarded)", "finish", ("d", U, "notes.step")),
    ("begin a STEP saved without an extension", "begin", ("e", U, "bracket", len(STEP))),
    ("PUT the STEP", "put", ("e", STEP)),
    ("finish it (named by its bytes)", "finish", ("e", U, "bracket")),
    ("a bad id (404)", "raw", ("/api/v1/upload/direct/not-an-id/finalize", U, {"filename": "x.step"})),
    ("an id nobody began (404)",
     "raw", ("/api/v1/upload/direct/0e0e0000-0000-4000-8000-000000000001/finalize", U, {"filename": "x.step"})),
    ("no filename (422)", "raw", ("/api/v1/upload/direct/0e0e0000-0000-4000-8000-000000000001/finalize", U, {})),
    ("an empty filename (422)",
     "raw", ("/api/v1/upload/direct/0e0e0000-0000-4000-8000-000000000001/finalize", U, {"filename": ""})),
]


def call(port, method, path, user, body):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, method=method,
                                 headers={"X-User-Id": user, **({"Content-Type": "application/json"} if data else {})})
    try:
        r = urllib.request.urlopen(req, timeout=300)
    except urllib.error.HTTPError as e:
        r = e
    return r.status, r.read().decode()


def psql(sql):
    return subprocess.run(["docker", "exec", "hexera-record-postgres-1", "psql", "-tA", "-U", "meshpipeline", "-d",
                           "meshpipeline", "-c", sql], check=True, capture_output=True, text=True).stdout.strip()


def rows(since):
    out = {}
    for table, drop, extra in (
            ("chat_sessions", "'created_at' - 'updated_at'", "jsonb_build_object('updated_after_created', t.updated_at >= t.created_at)"),
            ("geometry_sources", "'created_at'", "'{}'::jsonb"),
            ("geometry_interpretations", "'created_at'", "'{}'::jsonb"),
            ("source_object_cleanups", "'created_at' - 'updated_at' - 'next_attempt_at'",
             "jsonb_build_object('held', t.next_attempt_at IS NOT NULL, 'hold_hours', "
             "round(extract(epoch FROM t.next_attempt_at - t.created_at) / 3600))")):
        out[table] = json.loads(psql(f"SELECT coalesce(json_agg((to_jsonb(t) - {drop}) || {extra} ORDER BY t.created_at), "
                                     f"'[]'::json) FROM {table} t WHERE t.created_at > '{since}'"))
    return out


def stored(key):
    try:
        store.stat_object(BUCKET, key)
        return True
    except Exception:  # noqa: BLE001 - absent
        return False


def markers(session_id):
    found = {}
    for o in store.list_objects(BUCKET, prefix=f"sessions/{session_id}/", recursive=True):
        raw = store.get_object(BUCKET, o.object_name).read()
        try:
            doc = json.loads(raw)
        except ValueError:
            doc = {"bytes": len(raw)}
        if isinstance(doc, dict):
            doc = {k: ("<clock>" if k in ("written_at", "since", "at") else v) for k, v in doc.items()}
        found[o.object_name.replace(session_id, "<session>")] = doc
    return found


def queued():
    out = {}
    keys = subprocess.run(["docker", "exec", "hexera-record-redis-1", "redis-cli", "--scan"], check=True,
                          capture_output=True, text=True).stdout.split()
    for key in sorted(keys):
        kind = subprocess.run(["docker", "exec", "hexera-record-redis-1", "redis-cli", "TYPE", key], check=True,
                              capture_output=True, text=True).stdout.strip()
        if kind != "list" or key.startswith("job:"):
            continue
        msgs = []
        for line in subprocess.run(["docker", "exec", "hexera-record-redis-1", "redis-cli", "LRANGE", key, "0", "-1"],
                                   check=True, capture_output=True, text=True).stdout.splitlines():
            try:
                m = json.loads(line)
                body = json.loads(base64.b64decode(m["body"])) if m.get("properties", {}).get("body_encoding") == "base64" else m.get("body")
                msgs.append({"task": m.get("headers", {}).get("task"), "body": body})
            except (ValueError, KeyError, TypeError):
                msgs.append({"raw": line})
        out[key] = list(reversed(msgs))
    return out


def run(port):
    subprocess.run([os.path.join(ROOT, "rust", "tools", "db_reset.sh")], check=True)
    since = psql("SELECT now()")
    slots, out = {}, []
    for label, action, args in STEPS:
        effects = {}
        if action == "begin":
            slot, user, name, size = args
            status, text = call(port, "POST", "/api/v1/upload/direct", user, {"filename": name, "size_bytes": size})
            body = json.loads(text)
            slots[slot] = body
            text = re.sub(r'("upload_url":"[^"?]+)\?[^"]*"', r'\1?<signed>"', text)
            text = re.sub(r'"expires_at":"[^"]*"', '"expires_at":"<clock>"', text)
        elif action == "put":
            slot, data = args
            req = urllib.request.Request(slots[slot]["upload_url"], data=data, method="PUT",
                                         headers=slots[slot]["headers"])
            status, text = urllib.request.urlopen(req, timeout=120).status, ""
        else:
            if action == "raw":
                path, user, body = args
            else:
                slot, user, name = args
                uid = slots[slot]["upload_id"]
                path = f"/api/v1/upload/direct/{uid.upper() if action == 'finish_upper' else uid}/finalize"
                body = {"filename": name}
            status, text = call(port, "POST", path, user, body)
            try:
                sid = json.loads(text).get("session_id")
            except (ValueError, AttributeError):
                sid = None
            if sid:
                effects["markers"] = markers(sid)
        effects["rows"] = rows(since)
        effects["objects"] = {s: stored(f"sources/{b['upload_id']}") for s, b in sorted(slots.items())}
        effects["queued"] = queued()
        out.append([status, text, json.dumps(effects, sort_keys=True, ensure_ascii=False)])
    # ids numbered by first appearance over the whole run
    seen = {}
    def number(m):
        u = m.group(0).lower()
        if u[8:24] == "-0000-4000-8000-":
            return u  # seeded / made-up fixed ids stay as they are
        return seen.setdefault(u, f"<id-{len(seen) + 1}>")
    pat = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
    return [[s, pat.sub(number, t), pat.sub(number, e)] for s, t, e in out]


py, rs = run(18100), run(18200)
bad = 0
for (label, _, _), a, b in zip(STEPS, py, rs):
    same = a == b
    bad += not same
    print("SAME" if same else "DIFF", b[0], label, "|", b[1][:150])
    if not same:
        for name, x, y in (("status", a[0], b[0]), ("body", a[1], b[1]), ("effects", a[2], b[2])):
            if x != y:
                print(f"   {name} python:", x if name != "effects" else x[:3000])
                print(f"   {name} rust:  ", y if name != "effects" else y[:3000])
shown = next(i for i, (label, _, _) in enumerate(STEPS) if label.startswith("finish the STEP"))
print(f"--- effects after '{STEPS[shown][0]}' (rust):", rs[shown][2])
log = open(os.environ["FALLBACKS"]).read().splitlines() if os.path.exists(os.environ["FALLBACKS"]) else []
if log:
    bad += 1
    print(f"DIFF fallbacks: {len(log)} requests left to Python, none expected:", *log[:10], sep="\n   ")
else:
    print("SAME fallbacks (every request answered by the front door)")
sys.exit(1 if bad else 0)
PY
