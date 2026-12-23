#!/usr/bin/env bash
# The per-defect repair review read through the front door with the review switched on
# (CAD_REPAIR_REVIEW_ENABLED=true; the recording env has it off, so the replay sees only its 409). Each
# path is asked of the Python API alone and of the Rust front door; status, Content-Type and the raw
# body must be identical (float text included), and the
# front door's fallback log must name none of them (Rust answered every one).
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
GEO_ENV="$LOGS/review.env"
{ grep -v '^CAD_REPAIR_REVIEW_ENABLED=' "$ENV_FILE"; echo 'CAD_REPAIR_REVIEW_ENABLED=true'; } > "$GEO_ENV"
set -a; . "$GEO_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$GEO_ENV"
FALLBACKS="$LOGS/review-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/review-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/review-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true' EXIT
wait_ready 18100; wait_ready 18200

FALLBACKS="$FALLBACKS" "$ROOT/.venv/bin/python" -I - <<'PY'
import json, os, sys, urllib.error, urllib.request
J = "0a10b000-0000-4000-8000-0000000000"
G = "/api/v1/simulation/"
PATHS = [G + J + n + "/review" for n in ("01", "07", "12", "06", "11")] + [
    G + "0b10b000-0000-4000-8000-000000000001/review", G + "%7B" + J + "01%7D/review", G + "x-1/review"]
def ask(port, path):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers={"X-User-Id": "recorder-user"})
    try:
        r = urllib.request.urlopen(req)
    except urllib.error.HTTPError as e:
        r = e
    # raw bytes: the route renders floats as json.dumps does (1e-05), which a re-dump would hide
    return (r.status, r.headers.get("Content-Type"), r.read().decode("latin-1"))
bad = 0
for path in PATHS:
    py, rs = ask(18100, path), ask(18200, path)
    bad += py != rs
    print("SAME" if py == rs else "DIFF", rs[0], path.replace(G, ""), rs[2][:90])
    if py != rs:
        print("   python", py); print("   rust  ", rs)
log = open(os.environ["FALLBACKS"]).read() if os.path.exists(os.environ["FALLBACKS"]) else ""
proxied = {line.split(" ", 1)[-1] for line in log.splitlines()}
for path in PATHS:
    if path in proxied:
        bad += 1
        print("PROXIED, expected Rust:", path)
sys.exit(1 if bad else 0)
PY
