#!/usr/bin/env bash
# Run one heavy port step (record, build, gate, fuzz, app replay) inside a CPU and memory ceiling,
# so the port never starves other work on a shared machine (ADR-007). Override with
# CAP_CPU (default 400%, i.e. 4 cores) and CAP_MEM (default 6G).
# Usage: rust/capped.sh rust-anything gate rust/<crate>
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# (no incremental caches: across 90 crates they grow past 50 GB and save seconds)
export PATH="$ROOT/.venv/bin:$PATH" CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-4}" CARGO_INCREMENTAL="${CARGO_INCREMENTAL:-0}"
exec systemd-run --user --scope -q -p "CPUQuota=${CAP_CPU:-400%}" -p "MemoryMax=${CAP_MEM:-6G}" -p MemorySwapMax=0 \
  -- nice -n 15 "$@"
