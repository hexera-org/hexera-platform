#!/usr/bin/env bash
# The X-API-Key gate (MESH_API_KEY set; the recording env runs without it) through the front door: the
# right key, a wrong one, none, and keys that are not ASCII (compared as bytes since pen test C-08: a wrong key,
# the 401) must get the same status from the Python API alone and from the Rust front door. One known
# transport difference is left out on purpose: a key with TRAILING whitespace. hyper drops trailing
# whitespace from a header value before Rust sees it, uvicorn keeps it (Python refuses the key); behind the
# front door Python receives the stripped value too. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
GATE_ENV="$(mktemp -p "$LOGS" gate-env.XXXX)"
{ grep -v '^MESH_API_KEY=' "$ENV_FILE"; echo 'MESH_API_KEY=test-gate-key'; } > "$GATE_ENV"
set -a; . "$GATE_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$GATE_ENV"
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/gate-python.log" 2>&1 & PY=$!
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/gate-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true; rm -f "$GATE_ENV"' EXIT
wait_ready 18100; wait_ready 18200

bad=0
for path in /api/v1/projects /api/v1/credits /api/v1/organization; do
  for key in 'test-gate-key' 'nope' '' $'\xe9' $'test-gate-key\xe9' ' test-gate-key'; do
    args=(-s -o /dev/null -w '%{http_code}' -H 'X-User-Id: recorder-user')
    [ -n "$key" ] && args+=(-H "X-API-Key: $key")
    py=$(curl "${args[@]}" "http://127.0.0.1:18100$path"); rs=$(curl "${args[@]}" "http://127.0.0.1:18200$path")
    if [ "$py" = "$rs" ]; then echo "SAME $py $path $(printf '%q' "$key")"; else echo "DIFF python=$py rust=$rs $path $(printf '%q' "$key")"; bad=1; fi
  done
done
exit $bad
