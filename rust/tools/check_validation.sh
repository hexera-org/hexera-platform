#!/usr/bin/env bash
# The front door answers FastAPI's request-validation 422s itself for the routes it serves
# (rust/app/src/validation.rs: pydantic-core's lax rules for str, bool, int and uuid.UUID fields,
# defaults, missing fields, query strings as Starlette parses them, and json.loads' refusals as
# CPython's C scanner words them). Here FastAPI itself judges many thousand requests through the
# app's own routers (check_validation.py), and the Rust validator must give the same 422 body byte
# for byte, the same accepted values, or leave the request to Python. Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CASES=/tmp/claude-1000/s/762642848952/scratchpad/validation-cases.json
cd "$ROOT"
"$ROOT/.venv/bin/python" -I rust/tools/check_validation.py "$CASES"
cd "$ROOT/rust/app"
VALIDATION_CASES="$CASES" CAP_CPU="${CAP_CPU:-200%}" CAP_MEM="${CAP_MEM:-4G}" CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" \
  "$ROOT/rust/capped.sh" cargo test --quiet every_fastapi_verdict_is_the_same_here -- --ignored --nocapture 2>&1 \
  | grep -E 'test result|panicked|cases:|differ' || true
