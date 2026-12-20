#!/usr/bin/env bash
# Start the Python API for `app record` / `app replay`: the local recording stack's settings,
# the port rust-anything hands over as the first argument (or PORT).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
set -a; . "$ENV_FILE"; if [ "${HEXERA_RECORD_LIMITS:-1}" = 1 ]; then . "$ROOT/rust/tools/record.env"; fi; set +a
exec "$ROOT/.venv/bin/uvicorn" meshpipeline.runtime.api_server:app --host 127.0.0.1 --port "${1:-${PORT:?}}" --workers 1
