#!/usr/bin/env bash
# The face under a click, through the front door: POST /api/v1/geometry/{session}/check/faces/at (the settled stage) and
# POST /api/v1/simulation/{job}/faces/at (a finished run's mesh). Rust answers both itself (rust/face-hits-rs over the
# stored map read by rust/face-map-read), reproducing numpy with OpenBLAS pinned to its Haswell kernel (rust/RULES.md),
# so the Python API is started with OPENBLAS_CORETYPE=Haswell. Before each ask a session of the caller's is given a face
# map as the product keeps it (rust/tools/seed_face_map.py: kept with the check's token, the scout's early map, named
# but gone, none, cut off, another dtype, a unit only Python reads), of a made-up part or of tilted quads split into two
# coplanar faces (clicks on their shared edge are where the kernel decides), and now and then the parts' own names; the
# run for the finished route (linked to the session or named by its payload, another tenant's, none) or a started run for
# the stage (409). Clicks: on shared edges with a normal, on a triangle, near a corner, off the part, with no normal, in
# the skin's unit when the check's unit differs, a drawn mid-surface patch, and bodies FastAPI or the route refuse. The
# same request is asked of the Python API alone and of the Rust front door: status, content type and body must be the
# same bytes. Counted: how many Rust answered (no fallback line), by outcome. ROUNDS (default 600), SEED.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PY_PORT="${PY_PORT:-18310}" RS_PORT="${RS_PORT:-18410}"
FA_ENV="$(mktemp -p "$LOGS" faces-at-env.XXXX)"
{ grep -v '^GEOMETRY_SERVICE_' "$ENV_FILE"; echo 'GEOMETRY_SERVICE_URL='; } > "$FA_ENV"
set -a; . "$FA_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$FA_ENV" FALLBACKS="$LOGS/faces-at-fallbacks.log" ROOT PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
PY= RS=
trap 'kill $PY $RS 2>/dev/null || true; rm -f "$FA_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
# (the reference: numpy over OpenBLAS's Haswell kernel, whatever this machine would pick)
OPENBLAS_CORETYPE=Haswell "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/fa-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" "$ROOT/rust/app/target/debug/run_api" >"$LOGS/fa-rust.log" 2>&1 & RS=$!
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, io, json, math, os, random, sys, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
from minio import Minio

sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
from seed_face_map import face_map, seeded_with, split_quads  # noqa: E402

E = os.environ
store = Minio(E.get("MINIO_ENDPOINT", "localhost:9000"), access_key=E.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=E.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=E.get("MINIO_REGION", "us-east-1"))
BUCKET = E.get("MINIO_BUCKET", "mesh-artifacts")
ME, ORG_A, ORG_B = "recorder-user", "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
JOB = "0fa0e000-0000-4000-8000-000000000001"
r = random.Random(int(E.get("SEED", "13")))
PARTS = {"table": [{"id": "Part_1", "name": "Block"}, {"id": "Part_2", "name": "p5 (3)"}, {"id": "Part_3", "name": "Bolt M8"},
                   {"id": "Part_4", "name": "Rib", "feature": True}]}


def wipe(sid):
    for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/geometry_check/", recursive=True):
        store.remove_object(BUCKET, o.object_name)


def put(key, raw):
    store.put_object(BUCKET, key, io.BytesIO(raw), len(raw))


def skin_scale(check, fm):
    """face_pick.current's scale, when it is a number (else the click is in the map's own unit)."""
    said = (check.get("facts") or {}).get("scale_to_m")
    try:
        now = float(said or fm.scale_to_m or 1.0)
    except (TypeError, ValueError):
        return 1.0
    return now / fm.scale_to_m if fm.scale_to_m > 0 else 1.0


def click(fm, edges, scale):
    """(point, normal or None) as the viewer sends a click, in the skin's metres."""
    pts = fm.xyz.astype(float)
    pick = r.random()
    if edges and pick < 0.5:
        a, b, n = r.choice(edges)
        s = r.random()
        p = [pts[a][k] * (1 - s) + pts[b][k] * s for k in range(3)]
        normal = [x + r.gauss(0, r.choice([0.0, 1e-9, 1e-6])) for x in n]
    elif pick < 0.75 and len(fm.tris):
        t = fm.tris[r.randrange(len(fm.tris))]
        w = [r.random() for _ in range(3)]
        w = [x / sum(w) for x in w]
        p = [sum(pts[t[i]][k] * w[i] for i in range(3)) + r.gauss(0, r.choice([0.0, 1e-5, 1e-3])) for k in range(3)]
        normal = [r.gauss(0, 1) for _ in range(3)]
    elif pick < 0.9 and len(pts):
        p = [pts[r.randrange(len(pts))][k] + r.gauss(0, 1e-4) for k in range(3)]
        normal = [r.gauss(0, 1) for _ in range(3)]
    else:
        p = [r.uniform(-0.2, 0.2) for _ in range(3)]
        normal = [0.0, 0.0, 1.0]
    if r.random() < 0.25:
        normal = None
    return [x * scale for x in p], normal


def ask(port, path, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-User-Id": ME})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.headers.get("Content-Type"), res.read()


async def main():
    db = await asyncpg.connect(host=E.get("POSTGRES_HOST", "localhost"), port=int(E.get("POSTGRES_PORT", "5432")),
                               user=E.get("POSTGRES_USER", "meshpipeline"), password=E.get("POSTGRES_PASSWORD", ""),
                               database=E.get("POSTGRES_DB", "meshpipeline"))
    fb = E["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/faces/at" in l]
    asked, bad, tally = 0, 0, {}
    for rnd in range(int(E.get("ROUNDS", "600"))):
        sid = r.choice(OWN)
        if r.random() < 0.5:
            fm, names, edges = split_quads(r, r.choice([1, 2, 4]))
        else:
            fm, names = face_map(r)
            edges = []
        base = {"status": "done", "facts": {}}
        if r.random() < 0.3:
            base["facts"]["part_words"] = PARTS
        if r.random() < 0.2:
            base["facts"]["scale_to_m"] = r.choice([0.001, 1.0, 0.0254, -0.001])
        check, objs, _, what = seeded_with(r, base, fm, names)
        wipe(sid)
        put(f"sessions/{sid}/geometry_check/scout.json", json.dumps(check).encode())
        for name, raw in objs.items():
            if raw is not None:
                put(f"sessions/{sid}/geometry_check/{name}", raw)
        stage = r.random() < 0.5
        await db.execute("UPDATE chat_sessions SET job_id = NULL WHERE id = ANY($1::uuid[])", [uuid.UUID(x) for x in OWN])
        await db.execute("DELETE FROM simulation_jobs WHERE id = $1", uuid.UUID(JOB))
        link = r.choice(["job"] * 6 + ["payload", "none", "other tenant", "odd payload"]) if not stage else \
            r.choice(["none"] * 9 + ["started"])
        if link != "none":
            await db.execute(
                "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, current_attempt, "
                "workspace_purged, geometry_source_id, dispatch_payload, pipeline_backend) VALUES ($1, $2, $3, "
                "'succeeded'::jobstatus, now(), now(), 1, false, '0a90e000-0000-4000-8000-000000000001', $4::jsonb, 'local')",
                uuid.UUID(JOB), ME, uuid.UUID(ORG_B if link == "other tenant" else ORG_A),
                json.dumps({"session_id": sid} if link == "payload" else r.choice([[1], "x", 5, True])
                           if link == "odd payload" else {}))
            if link in ("job", "started", "other tenant"):
                await db.execute("UPDATE chat_sessions SET job_id = $2 WHERE id = $1", uuid.UUID(sid), uuid.UUID(JOB))
        point, normal = click(fm, edges, skin_scale(check, fm))
        body = {"point_m": point}
        if normal is not None or r.random() < 0.5:
            body["normal"] = normal
        if not stage and r.random() < 0.1:
            body["patch"] = r.choice(["Mid_2", "", "Face_3", 5])
        if r.random() < 0.05:
            body = r.choice([{"point_m": point[:2]}, {"point_m": [str(x) for x in point]}, {"normal": [0, 0, 1]},
                             {"point_m": point, "normal": [0, 0]}, {"point_m": [1e308 * 10] * 3}])
        if r.random() < 0.02:
            body["pad"] = "x" * 1_200_000  # (past the 1 MiB the front door reads: streamed on to Python)
        raw = json.dumps(body).encode()
        path = f"/api/v1/geometry/{sid}/check/faces/at" if stage else f"/api/v1/simulation/{JOB}/faces/at"
        got = []
        for port in (int(E["PY_PORT"]), int(E["RS_PORT"])):
            had = len(lines())
            answer = await asyncio.to_thread(ask, port, path, raw)
            got.append((answer, len(lines()) == had))
        (pa, _), (ra, by_rust) = got
        asked += 1
        route = "stage" if stage else "finished"
        outcome = pa[0] if pa[0] != 200 else ("on a face" if b'"id":"' in pa[2] or b'"id": "' in pa[2] else "on no face")
        k = f"{route} {'Rust' if by_rust else 'Python'} {outcome} ({what}{', edge' if edges else ''})"
        tally[k] = tally.get(k, 0) + 1
        if pa != ra:
            bad += 1
            if bad < 10:
                print("DIFF", rnd, route, link, what, raw[:300].decode(errors="replace"), "\n  python", pa[0], pa[2][:400], "\n  rust  ", ra[0],
                      ra[2][:400])
    await db.close()
    by = {}
    for k, n in tally.items():
        who = k.split(" ")[1]
        by[who] = by.get(who, 0) + n
    print(f"asked {asked}, differ {bad}, answered by {by}")
    for k in sorted(tally):
        print(f"  {k}: {tally[k]}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
