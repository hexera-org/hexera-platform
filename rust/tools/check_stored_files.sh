#!/usr/bin/env bash
# Stored-file routes through the front door (mesh report, surface VTK, sign-off page, section volume):
# the replay compares these bodies as text, so this compares them byte for byte. Each path is asked of
# the Python API alone and of the Rust front door, with and without gzip; status, Content-Type,
# Content-Disposition, Content-Encoding and the body's sha256 must be identical. The front door's
# fallback log must then name none of the paths Rust is meant to answer (a refusal before counting,
# such as a missing ?check=, is proxied on purpose and listed in PROXIED).
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
FALLBACKS="$LOGS/stored-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/sf-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/sf-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true' EXIT
wait_ready 18100; wait_ready 18200

FALLBACKS="$FALLBACKS" "$ROOT/.venv/bin/python" -I - <<'EOF'
import hashlib, os, sys, urllib.error, urllib.request
J1, J2 = "0a10b000-0000-4000-8000-000000000001", "0a10b000-0000-4000-8000-000000000002"
J11 = "0a10b000-0000-4000-8000-000000000011"
S = "/api/v1/simulation/"
PATHS = [S + J1 + "/report.html", S + J2 + "/report.html", S + J11 + "/report.html",
         S + J1 + "/surface.vtk", S + J2 + "/surface.vtk",
         S + J1 + "/signoff.html?check=nastran", S + J1 + "/signoff.html?check=abaqus",
         S + J1 + "/signoff.html?check=bogus", S + J2 + "/signoff.html?check=nastran",
         S + J1 + "/section.bin"]
PROXIED = [S + J1 + "/signoff.html", S + J1 + "/signoff.html?check=nastran&check=abaqus"]
def ask(port, path, gzip):
    headers = {"X-User-Id": "recorder-user", "Accept-Encoding": "gzip" if gzip else "identity"}
    try:
        r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers))
    except urllib.error.HTTPError as e:
        r = e
    body = r.read()
    h = r.headers
    return (r.status, h.get("Content-Type"), h.get("Content-Disposition"), h.get("Content-Encoding"),
            hashlib.sha256(body).hexdigest(), len(body))
bad = 0
for path in PATHS + PROXIED:
    for gzip in (False, True):
        py, rs = ask(18100, path, gzip), ask(18200, path, gzip)
        ok = py == rs
        bad += not ok
        print("SAME" if ok else "DIFF", "gzip" if gzip else "plain", rs[0], rs[5], path.replace(S, ""))
        if not ok:
            print("   python", py); print("   rust  ", rs)
log = open(os.environ["FALLBACKS"]).read() if os.path.exists(os.environ["FALLBACKS"]) else ""
proxied = {line.split(" ", 1)[-1] for line in log.splitlines()}
for path in PATHS:
    if path in proxied:
        bad += 1
        print("PROXIED, expected Rust:", path)
print("fallback lines:", len(log.splitlines()))
sys.exit(1 if bad else 0)
EOF
