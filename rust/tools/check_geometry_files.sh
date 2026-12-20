#!/usr/bin/env bash
# The geometry check's stored files through the front door with the check switched on
# (GEOMETRY_CHECK_ENABLED=true; the recording env has it off, so the replay sees only the "not enabled"
# answer of the skin and the edge health). Each path is asked of the Python API alone and of the Rust
# front door; status, Content-Type, Cache-Control and the body's sha256 must be identical, and the
# front door's fallback log must name none of them (Rust answered every one).
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
GEO_ENV="$LOGS/geometry.env"
{ grep -v '^GEOMETRY_CHECK_ENABLED=' "$ENV_FILE"; echo 'GEOMETRY_CHECK_ENABLED=true'; } > "$GEO_ENV"
set -a; . "$GEO_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$GEO_ENV"
FALLBACKS="$LOGS/geometry-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/geo-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/geo-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true' EXIT
wait_ready 18100; wait_ready 18200

FALLBACKS="$FALLBACKS" "$ROOT/.venv/bin/python" -I - <<'PY'
import hashlib, os, sys, urllib.error, urllib.request
S1, S2 = "0a5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-000000000002"
SB = "0b5e0000-0000-4000-8000-000000000001"
G = "/api/v1/geometry/"
PATHS = [G + S1 + "/check/skin", G + S2 + "/check/skin", G + SB + "/check/skin", G + S1 + "/check/edge-health",
         G + S2 + "/check/edge-health", G + S1 + "/check/shell-surface", G + S2 + "/check/shell-surface",
         G + SB + "/check/shell-surface", G + S1 + "/check/parts/model", G + S2 + "/check/parts/model",
         G + S1 + "/check/parts/card_a.png", G + S1 + "/check/parts/card_b.png", G + S1 + "/check/parts/parts_iso.png",
         G + "%7B" + S1 + "%7D/check/skin", G + "x-1/check/skin"]
# the "Your model" panel needs the geometry service (ADR-012), not set here: Python's, though s1 has a parts model
PYTHONS = [G + S1 + "/check/model", G + S2 + "/check/model"]
def ask(port, path):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-User-Id": "recorder-user"})
    try:
        r = urllib.request.urlopen(req)
    except urllib.error.HTTPError as e:
        r = e
    body = r.read()
    return (r.status, r.headers.get("Content-Type"), r.headers.get("Cache-Control"), hashlib.sha256(body).hexdigest()[:16])
bad = 0
for path in PATHS + PYTHONS:
    py, rs = ask(18100, path), ask(18200, path)
    bad += py != rs
    print("SAME" if py == rs else "DIFF", rs[0], path.replace(G, ""))
    if py != rs:
        print("   python", py); print("   rust  ", rs)
log = open(os.environ["FALLBACKS"]).read() if os.path.exists(os.environ["FALLBACKS"]) else ""
proxied = {line.split(" ", 1)[-1] for line in log.splitlines()}
for path in PATHS:
    if path in proxied:
        bad += 1
        print("PROXIED, expected Rust:", path)
for path in PYTHONS:
    if path not in proxied:
        bad += 1
        print("ANSWERED BY RUST, expected Python:", path)
sys.exit(1 if bad else 0)
PY
