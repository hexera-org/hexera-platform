#!/usr/bin/env bash
# CORS on the answers the front door gives itself, in the mode the recording cannot reach: the
# recording env allows every origin (`CORS_ORIGINS=*`), while a deployment names its console. Here
# both servers run with a named list (credentials on), and the same requests (a listed origin, an
# unlisted one, a gzipped body that already varies, a 404, a blameless 500, no origin at all) must
# get the same status and the same Access-Control-* and Vary headers from both.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
# the launcher re-reads the env file, so the named list goes into a copy of it
CORS_ENV="$LOGS/cors.env"
{ grep -v '^CORS_ORIGINS=' "$ENV_FILE"; echo 'CORS_ORIGINS=http://console.example.com,http://other.example.com'; } > "$CORS_ENV"
set -a; . "$CORS_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$CORS_ENV"
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cors-python.log" 2>&1 & PY=$!
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/cors-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true' EXIT
wait_ready 18100; wait_ready 18200

"$ROOT/.venv/bin/python" -I - <<'EOF'
import sys, urllib.error, urllib.request
J1 = "0a10b000-0000-4000-8000-000000000001"
U = {"X-User-Id": "recorder-user"}
ADMIN = {"Content-Type": "application/json", "X-Admin-Key": "recording-admin-key-example"}
CASES = [
    ("GET", "/api/v1/projects", {**U, "Origin": "http://console.example.com"}, None),
    ("GET", "/api/v1/projects", {**U, "Origin": "http://evil.example.com"}, None),
    ("GET", "/api/v1/projects", U, None),
    ("GET", f"/api/v1/simulation/{J1}/surface", {**U, "Origin": "http://other.example.com", "Accept-Encoding": "gzip"}, None),
    ("GET", "/api/v1/simulation/0a10b000-0000-4000-8000-0000000000ff", {**U, "Origin": "http://console.example.com"}, None),
    ("POST", "/api/v1/admin/repair/jobs/0ac7e000-0000-4000-8000-000000000006/decide",
     {**ADMIN, "Origin": "http://console.example.com"}, b'{"decision": "retry", "actor": "  "}'),
]
def ask(port, method, path, headers, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", method=method, data=body, headers=headers)
    try:
        r = urllib.request.urlopen(req)
    except urllib.error.HTTPError as e:
        r = e
    r.read()
    keep = sorted((k.lower(), v) for k, v in r.headers.items()
                  if k.lower().startswith("access-control-") or k.lower() == "vary")
    return r.status, keep
bad = 0
for method, path, headers, body in CASES:
    py, rs = ask(18100, method, path, headers, body), ask(18200, method, path, headers, body)
    ok = py == rs
    bad += not ok
    print("SAME" if ok else "DIFF", method, path, headers.get("Origin"), rs)
    if not ok:
        print("   python", py)
sys.exit(1 if bad else 0)
EOF
