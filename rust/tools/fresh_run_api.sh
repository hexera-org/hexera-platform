#!/usr/bin/env bash
# fresh_run_api.sh: build rust/app's debug run_api before a live check uses it (a no-op when it is current), so a
# check never compares Python with a binary older than the sources (2026-12-23: one check ran a build from before
# CARD_READ_HERE was switched on and reported Python's answers as the comparison). Skipped when RUN_API names
# another binary. Capped like every heavy step (rust/capped.sh).
set -euo pipefail
[ -n "${RUN_API:-}" ] && exit 0
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
CAP_MEM="${CAP_MEM_BUILD:-3G}" CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" \
  "$ROOT/rust/capped.sh" cargo build -q --manifest-path "$ROOT/rust/app/Cargo.toml" --bin run_api
