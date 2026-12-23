#!/usr/bin/env bash
# ADR-011's limiter check: the same caller sends the same mixed sequence (routes Rust answers and routes
# the front door hands to Python) to the Python API alone and then to the Rust front door, both with a
# small per-caller limit. The two status sequences must be identical: the front door counts what it
# answers in the same Redis buckets Python counts what it answers, so 429 starts at the same request.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
# One env file for both processes (the front door starts Python through run_api.sh, which reads it):
# the stack's settings, then a small per-caller limit.
MERGED="$(mktemp -p ${CHECK_TMP:-${TMPDIR:-/tmp}} rl-env.XXXX)"
{ cat "$ENV_FILE"; printf '\nRATE_LIMIT_PER_MINUTE=7\nRATE_LIMIT_ADDRESS_CEILING_PER_MINUTE=2400\nRATE_LIMIT_GLOBAL_PER_MINUTE=12000\n'; } > "$MERGED"
export HEXERA_RECORD_ENV="$MERGED" HEXERA_RECORD_LIMITS=0
set -a; . "$MERGED"; set +a
PATHS=(/api/v1/client-config /api/v1/no-such-route /api/v1/organization/meshing-standard /api/v1/projects /api/v1/credits \
       /api/v1/organization/meshing-standard /api/v1/client-config /api/v1/api-keys /api/v1/organization \
       /api/v1/organization/meshing-standard /api/v1/credits/history /api/v1/projects)

run() {  # $1 port -> the status of each request, space separated
  local out=""
  for p in "${PATHS[@]}"; do
    out+="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-User-Id: recorder-user' "http://127.0.0.1:$1$p") "
  done
  echo "$out"
}
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
same_minute_start() { while [ "$(date +%S)" -gt 40 ]; do sleep 1; done; }  # leave room inside one window

"$ROOT/rust/tools/db_reset.sh"
same_minute_start
"$ROOT/rust/tools/run_api.sh" 18100 >${CHECK_TMP:-${TMPDIR:-/tmp}}/rl-python.log 2>&1 & PY=$!
wait_ready 18100
python_seq="$(run 18100)"; kill "$PY"; wait "$PY" 2>/dev/null || true

"$ROOT/rust/tools/db_reset.sh"
same_minute_start
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >${CHECK_TMP:-${TMPDIR:-/tmp}}/rl-rust.log 2>&1 & RS=$!
wait_ready 18200
rust_seq="$(run 18200)"; kill "$RS"; wait "$RS" 2>/dev/null || true

echo "python: $python_seq"
echo "rust:   $rust_seq"
[ "$python_seq" = "$rust_seq" ] && echo "SAME" || { echo "DIFFERENT"; exit 1; }
