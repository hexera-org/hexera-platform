#!/usr/bin/env bash
# check_generated.sh: run every generator the Rust side depends on and fail when any output changed.
# A stale generated file is silent: an outdated python_routes.rs makes the front door answer a new
# Python route with its own 404, and an outdated engine table makes Rust read old engine facts. Run
# it after every merge of main (HANDOFF.md, "Merges of main", step 3) and before an app replay.
# It leaves the regenerated files in place, so `git diff` shows what was stale.
# Needs HEXERA_RECORD_ENV (the recording stack's env): gen_python_routes.py imports the app.
set -euo pipefail
cd "$(dirname "$0")/../.."
: "${HEXERA_RECORD_ENV:?export HEXERA_RECORD_ENV (the recording stack env) first}"
PY=".venv/bin/python -I"
SPEC_CRATES=(registry-rs purposes-rs capability-rs quality-criteria-rs admission-rules-rs artifact-policy-rs)
OUTPUTS=(rust/app/src/python_routes.rs rust/app/src/units/engine_tables.rs rust/app/src/units/export_columns.rs rust/app/src/units/run_contract.rs)
for c in "${SPEC_CRATES[@]}"; do OUTPUTS+=("rust/$c/src/port/tables.rs"); done

sum() { for f in "${OUTPUTS[@]}"; do if [ -f "$f" ]; then sha256sum "$f"; else echo "absent  $f"; fi; done; }
before=$(sum)
(set -a; . "$HEXERA_RECORD_ENV"; set +a; $PY rust/tools/gen_python_routes.py) >/dev/null
$PY rust/tools/gen_engine_tables.py >/dev/null
$PY rust/tools/gen_export_columns.py >/dev/null
$PY rust/tools/gen_run_contract.py >/dev/null
$PY rust/tools/gen_engine_specs.py "${SPEC_CRATES[@]}" >/dev/null
# (the crates format what they hold: compare formatted text, as cargo fmt leaves it)
for f in "${OUTPUTS[@]}"; do rustfmt --edition "$(sed -n 's/^edition *= *"\(.*\)"/\1/p' "$(dirname "$f" | sed 's|/src.*||')/Cargo.toml")" "$f"; done
after=$(sum)
if [ "$before" != "$after" ]; then
  echo "STALE: these generated files changed when regenerated (now rewritten; see git diff):"
  diff <(echo "$before") <(echo "$after") | grep '^>' | awk '{print "  " $3}'
  exit 1
fi
echo "generated files current: ${#OUTPUTS[@]} checked"
