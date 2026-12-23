#!/usr/bin/env bash
# A build's stored view through the front door: `GET /parts/{sid}/builds/{n}/surface`, `/grid-surface`, `/spreads`, `/details`, `/quality`, `/stage-views/{build_id}/{name}`,
# `/histogram` and `/compare/{name}.png`, for a pipeline job's build and a study's. Random stored views (what json.dumps
# writes and strict JSON cannot hold, cut-off files and views with nothing to show among them) are asked of the Python
# API alone and of the Rust front door, each from the same store with nothing kept yet: status, headers and body must be
# the same bytes, and so must what each keeps for the next ask (viewer_grid.json, viewer_spreads.json) - then both are
# asked again from what is kept. A few views are past the light grid's 300,000 faces, thinned by the geometry service
# (ADR-012). FULL=1 also waits out a view that is never made (150 s). Needs the recording stack up and rust/app built
# (target/debug/run_api). Exit 0 when they agree and Rust left nothing to Python.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
GS_ENV="$(mktemp -p "$LOGS" build-views-env.XXXX)"
{ grep -v '^GEOMETRY_SERVICE_' "$ENV_FILE"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; } > "$GS_ENV"
set -a; . "$GS_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$GS_ENV" FALLBACKS="$LOGS/build-views-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
GEOMETRY_SERVICE_PORT=18300 PYTHONPATH="$ROOT/src" "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/bv-service.log" 2>&1 & GS=$!
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/bv-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/bv-rust.log" 2>&1 & RS=$!
trap 'kill $GS $PY $RS 2>/dev/null || true; rm -f "$GS_ENV"' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import base64, io, json, os, random, sys, urllib.error, urllib.request
from concurrent.futures import ThreadPoolExecutor
import numpy as np
from minio import Minio
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
P = "/api/v1/parts/0a5e0000-0000-4000-8000-00000000000"
# (the build's address, the folder its mesh is kept in, its view's name there)
PLACES = [(P + "1/builds/1/", "jobs/0a10b000-0000-4000-8000-000000000001/", "viewer.json"),
          (P + "3/builds/7/", "studies/st-5/b7/", "viewer_data.json")]
KEPT = ("viewer_grid.json", "viewer_spreads.json")
r, g, bad, seen = random.Random(5), np.random.default_rng(5), 0, {}
few = lambda *a: r.choice(a)

# a signed link's own text: its date and signature are minted per request (as check_raw_bodies.py reads them)
import re
SIGNED = re.compile(rb"(X-Amz-Date=|X-Amz-Signature=|X-Amz-Credential=minioadmin%2F)[0-9A-Za-z]+")

def ask(port, path):
    try:
        res = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-User-Id": "recorder-user"}), timeout=200)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.headers.get("Cache-Control"), SIGNED.sub(rb"\1[..]", res.read())

def put(key, raw):
    store.put_object(BUCKET, key, io.BytesIO(raw), len(raw))

def kept(folder):
    out = {}
    for name in KEPT:
        try:
            out[name] = store.get_object(BUCKET, folder + name).read()
        except Exception:
            out[name] = None
    return out

def clear(folder):
    for name in KEPT:
        store.remove_object(BUCKET, folder + name)

def packed(v):
    return base64.b64encode(np.asarray(v, dtype="<f4").tobytes()).decode()

METRICS = ["scaled_jacobian", "non_ortho", "skewness", "size", "min_angle", "layers", "y_plus_est", "first_layer_mm", "odd one"]
def spread():
    n = r.randint(1, 6)
    e = sorted(round(r.uniform(0, 90), 3) for _ in range(n + few(1, 1, 1, 1, 1, 2)))
    return {"edges": e[::-1] if r.random() < .4 else e, "counts": [r.randint(0, 900) for _ in range(n)], "past_counts": [few(0, 0, 3) for _ in range(n)],
            "n": few(None, 50), "past": few(0, 4), "open_top": few(True, False), "noun": few("cell", "", "tetrahedron")}

def view():
    s = {"kind": "polymesh", "mesh_units": few("m", "mm", None, "in"), "job_id": "of the payload", "build": 99, "place_index": {"a": 1}}
    names = r.sample(["inlet", "outlet", "wall_1", "wall_2", "body", "ground", "é ü", "far_field"], r.randint(0, 6))
    s["patches"] = [{"name": n, "type": few("wall", "inlet", "", None, "patch"), few("face_count", "tri_count"): r.randint(0, 900)} for n in names]
    s["parts"] = [{"kind": few("region", "named_faces", "group"), "name": few("Air", "Fix"), "patches": r.sample(names, min(2, len(names)))} for _ in range(r.randint(0, 3))]
    if r.random() < .9:
        s["quality_fields"] = {
            "metrics": {k: {"limit": few(None, 4, 65.0), "low": few(True, False), **({"spread": spread()} if r.random() < .7 else {})} for k in r.sample(METRICS, r.randint(0, 6))},
            "workspace_metrics": {k: {"max": 1.5, "family": "size"} for k in r.sample(METRICS, r.randint(0, 2))},
            "patches": {n: {"count": 4, **{k + "_b64": packed(np.abs(g.normal(few(1, 1e-4, 40), .5, r.randint(1, 60)))) for k in r.sample(METRICS, r.randint(0, 4))}} for n in names}}
        if r.random() < .3:
            s["quality_fields"]["summary"] = {"size_max_mm": few(1.5, float("nan"), float("inf"), 10 ** 25)}
    odd = r.random()
    if odd < .06:
        s[few("patches", "parts", "quality_fields")] = few(None, 5, "ab", [], {}, [1, None])
    elif odd < .1:
        s["regions"] = few([], None, [{"name": "kept"}])
    return s

def big(n):
    """A wavy sheet of 2 n^2 triangles in two patches, with values on every face."""
    x, y = np.meshgrid(np.linspace(0, 1, n + 1), np.linspace(0, 1, n + 1))
    pts = np.stack([x, y, .1 * np.sin(9 * x) * np.cos(7 * y)], axis=-1).reshape(-1, 3)
    i = (np.arange(n)[:, None] * (n + 1) + np.arange(n)).reshape(-1)
    tris = np.concatenate([np.stack([i, i + 1, i + n + 2], 1), np.stack([i, i + n + 2, i + n + 1], 1)])
    patches, rows = [], {}
    for k, part in enumerate(np.array_split(tris, 2)):
        recs = np.concatenate([np.full((len(part), 1), 3), part], 1).astype("<u4")
        patches.append({"name": f"wall_{k}", "type": "wall", "face_count": len(part), "points_b64": packed(pts), "polys_b64": base64.b64encode(recs.tobytes()).decode()})
        rows[f"wall_{k}"] = {"count": len(part), "size_b64": packed(g.lognormal(-5, .4, len(part))), "skewness_b64": packed(g.random(len(part)) * 5)}
    return {"kind": "polymesh", "mesh_units": "m", "patches": patches, "quality_fields": {"metrics": {"skewness": {"limit": 4}, "size": {}}, "patches": rows}}

def compare(label, at, folder):
    """Both sides from a store with nothing kept, then both from what the last one kept."""
    global bad
    routes = ["surface", "grid-surface", "spreads", "histogram?measure=" + r.choice(METRICS).replace(" ", "_"), "histogram",
              "details", "details?vs=" + few("1,2", "2,%203,3,x", "", "1,1,1", ",".join(str(k) for k in range(20))),
              "quality", "quality?metric=" + few(r.choice(METRICS).replace(" ", "_"), "size", "skewness", "no_such", "")]
    answers = []
    for port in (18100, 18200):
        clear(folder)
        answers.append(([ask(port, at + x) for x in routes], kept(folder)))
    answers.append(([ask(18100, at + x) for x in routes], None))
    answers.append(([ask(18200, at + x) for x in routes], None))
    for first, second in ((answers[0], answers[1]), (answers[2], answers[3])):
        for route, a, b in zip(routes, first[0], second[0]):
            key = (route.split("?")[0], a[0]); seen[key] = seen.get(key, 0) + 1
            if a != b:
                bad += 1
                if bad < 9:
                    k = next((i for i, (x, y) in enumerate(zip(a[3], b[3])) if x != y), min(len(a[3]), len(b[3])))
                    print("DIFF", label, at[-12:], route, a[0], b[0], "at", k, a[3][max(0, k - 120):k + 120], "|", b[3][max(0, k - 120):k + 120])
        if first[1] != second[1]:
            bad += 1
            if bad < 9:
                print("DIFF kept", label, folder, {k: (first[1][k] or b"")[:200] for k in KEPT}, {k: (second[1][k] or b"")[:200] for k in KEPT})

for i in range(150):
    doc = few(*[{"engine": "gmsh", "surface": view()}] * 12, {"engine": "gmsh"}, {"surface": None}, [1, 2], {"surface": few("text", 5, [1])})
    raw = json.dumps(doc).encode()
    raw = raw[:-3] if r.random() < .04 else raw
    # (a study's view that is no dict is one never made: both would wait for it)
    for at, folder, name in PLACES[:1] if isinstance(doc, list) else PLACES:
        put(folder + name, raw)
        compare(i, at, folder)
print("SAME" if not bad else "random views:", "random views", sorted(seen.items()))
for n in (380, 390):  # 288,800 faces (kept whole) and 304,200 (thinned)
    before, raw = bad, json.dumps({"surface": big(n)}).encode()
    for at, folder, name in PLACES:
        put(folder + name, raw)
        compare(f"big {n}", at, folder)
        print("SAME" if bad == before else "DIFF", 2 * n * n, "faces", folder, json.loads(kept(folder)["viewer_grid.json"] or b"{}").get("grid"))
# a kept answer that is no use is made again; a comparison's pictures
for at, folder, name in PLACES:
    for spoiled in (b"{not json", b"[1]", b'{"patches": null, "v": 2}', b'{"patches": [], "v": 1.0, "default": null, "measures": [], "note": "kept"}'):
        got = []
        for port in (18100, 18200):
            for k in KEPT:
                put(folder + k, spoiled)
            got.append([ask(port, at + x) for x in ("grid-surface", "spreads")] + [kept(folder)])
        bad += got[0] != got[1]
        print("SAME" if got[0] == got[1] else "DIFF", "spoiled", spoiled[:20], [x[0] for x in got[0][:2]])
    for pic in ("side-1", "b7_iso", "empty", "gone", "Bad", "a" * 81, "x%0A"):
        a, b = (ask(port, at + f"compare/{pic}.png") for port in (18100, 18200))
        bad += a != b
        print("SAME" if a == b else "DIFF", "picture", pic[:12], a[0], b[0], a[2])
# the light stage views (main #635): stored gzipped under the job, served as kept, never guessed
import gzip
def ask2(port, path):
    try:
        res = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-User-Id": "recorder-user", "Accept-Encoding": "identity"}), timeout=60)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.headers.get("Content-Encoding"), res.headers.get("Cache-Control"), res.read()
JOB = "jobs/0a10b000-0000-4000-8000-000000000001/stage_views/"
for bid in ("b1", "fix.2", "r-3"):
    for name in ("surface", "volume_cut", "layers"):
        put(JOB + f"{bid}/{name}.json.gz", gzip.compress(json.dumps({"v": 1, "build": bid, "name": name, "faces": r.randint(0, 99)}).encode()))
for at in (P + "1/builds/1/", P + "3/builds/7/", P + "1/builds/99/"):
    for bid in ("b1", "fix.2", "r-3", "gone", "a" * 41, "a%20b", "x%0A", "b1%0A", "%C3%A9"):
        for name in ("surface", "volume_cut", "layers", "far_field", "nope", "Surface"):
            a, b = (ask2(port, at + f"stage-views/{bid}/{name}") for port in (18100, 18200))
            seen[("stage-views", a[0])] = seen.get(("stage-views", a[0]), 0) + 1
            if a != b:
                bad += 1
                print("DIFF stage view", at[-12:], bid, name, a[:4], a[4][:120], b[:4], b[4][:120])
print("SAME" if not bad else "DIFF", "stage views", sorted(k for k in seen.items() if k[0][0] == "stage-views"))
if os.environ.get("FULL"):  # both wait at once: neither view is ever made
    with ThreadPoolExecutor(4) as pool:
        got = list(pool.map(lambda x: ask(*x), [(port, P + "3/builds/6/" + v) for v in ("surface", "grid-surface") for port in (18100, 18200)]))
    for a, b in (got[:2], got[2:]):
        bad += a != b
        print("SAME" if a == b else "DIFF", "a view never made", a[0], a[3])
log = open(os.environ["FALLBACKS"]).read().splitlines() if os.path.exists(os.environ["FALLBACKS"]) else []
left = [x for x in log if "%" not in x]  # (an escaped path is Python's to read)
print("PROXIED, expected Rust:" if left else "nothing left to Python", sorted(set(left))[:5])
sys.exit(1 if bad or left else 0)
EOF
