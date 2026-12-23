#!/usr/bin/env bash
# Artifact download links through the front door: the replay masks the SigV4 signature, so this proves
# the Rust-signed link is one the store honours. The seeded objects are put in MinIO, then the same link
# is asked of the Python API alone and of the Rust front door; each link is fetched, and the bytes and
# the Content-Disposition the store answers with must be identical. A row with no recorded size is then
# measured in the store (Rust's stat) and must get the link and life Python gives it.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
"$ROOT/.venv/bin/python" -I - <<'EOF'
import io, os
from minio import Minio
c = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
          secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
bucket = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
if not c.bucket_exists(bucket):
    c.make_bucket(bucket)
job = "jobs/0a10b000-0000-4000-8000-000000000001/"
for name, size in (("mesh.msh", 2048), ('Bracket mesh (FEA) "v2".zip', 70000), ("repair_report-ab12.json", 4096)):
    body = bytes((i * 7 + len(name)) % 256 for i in range(size))
    c.put_object(bucket, job + name, io.BytesIO(body), size)
c.put_object(bucket, "versions/v-wing-1-0/Wing v1.0.zip", io.BytesIO(b"PK" * 500), 1000)
EOF
# a row with no recorded size: Python and Rust both measure it in the store
docker exec hexera-record-postgres-1 psql -q -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline -c \
  "UPDATE artifacts SET size_bytes = 0 WHERE id = '0aa00000-0000-4000-8000-000000000004'" >/dev/null

"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/dl-python.log" 2>&1 & PY=$!
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/dl-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true' EXIT
wait_ready 18100; wait_ready 18200

"$ROOT/.venv/bin/python" -I - <<'EOF'
import hashlib, json, sys, urllib.request
JOB = "0a10b000-0000-4000-8000-000000000001"
def link(port, art):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{JOB}/artifacts/{art}/download",
                                 headers={"X-User-Id": "recorder-user"})
    return json.load(urllib.request.urlopen(req))
def link_at(port, path):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-User-Id": "recorder-user"})
    return json.load(urllib.request.urlopen(req))
def fetch(url):
    with urllib.request.urlopen(url) as r:
        return r.status, r.headers.get("Content-Disposition"), hashlib.sha256(r.read()).hexdigest()
bad = 0
for art in ("0aa00000-0000-4000-8000-000000000001", "0aa00000-0000-4000-8000-000000000002",
            "0aa00000-0000-4000-8000-000000000004"):
    py, rs = link(18100, art), link(18200, art)
    same_shape = {k: v for k, v in py.items() if k != "download_url"} == {k: v for k, v in rs.items() if k != "download_url"}
    got_py, got_rs = fetch(py["download_url"]), fetch(rs["download_url"])
    ok = same_shape and got_py == got_rs and got_rs[0] == 200
    bad += not ok
    print("SAME" if ok else "DIFF", art, rs["expires_in_seconds"], rs["size_bytes"], got_rs[:2])
# a version's bundle link (workspace versions): same bytes and disposition from both links
py, rs = link_at(18100, "/api/v1/versions/v-wing-1-0/bundle"), link_at(18200, "/api/v1/versions/v-wing-1-0/bundle")
got_py, got_rs = fetch(py["url"]), fetch(rs["url"])
ok = py["bytes"] == rs["bytes"] and got_py == got_rs and got_rs[0] == 200
bad += not ok
print("SAME" if ok else "DIFF", "version bundle", got_rs[:2])
sys.exit(1 if bad else 0)
EOF
