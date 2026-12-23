#!/usr/bin/env bash
# The account erasure through the front door, as rows: the recorder compares answers only, and an
# erasure writes across a dozen tables. Here every `erasure-*` request of http-inputs.jsonl goes, in
# file order, to the Python API alone and to the Rust front door, each from a fresh database; the answers
# (timestamps masked) and every table the erasure touches (timestamps as "moved"/"kept", JSON null kept
# apart from SQL NULL) must be the same.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
OUT="$(mktemp -d -p ${CHECK_TMP:-${TMPDIR:-/tmp}} erasure.XXXX)"
PG=(docker exec -i hexera-record-postgres-1 psql -q -At -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline)
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

run_all() {  # $1 port $2 label
  INPUTS="$ROOT/rust/app-cases/http-inputs.jsonl" PORT="$1" python3 -I - > "$OUT/$2.answers" <<'EOF'
import json, os, re, urllib.error, urllib.request
for line in open(os.environ["INPUTS"]):
    case = json.loads(line)
    if not case["name"].startswith("erasure-"):
        continue
    req = urllib.request.Request(f"http://127.0.0.1:{os.environ['PORT']}{case['path']}", method=case["method"],
                                 data=case.get("body", "").encode(), headers=case["headers"])
    try:
        r = urllib.request.urlopen(req)
    except urllib.error.HTTPError as e:
        r = e
    body = r.read().decode()
    body = re.sub(r'"\d{4}-\d\d-\d\dT[^"]*"', '"[ts]"', body)
    body = re.sub(r'[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}', '[id]', body)
    print(case["name"], r.status, body)
EOF
  M="CASE WHEN updated_at > now() - interval '1 hour' THEN 'moved' ELSE 'kept' END"
  {
    "${PG[@]}" -c "SELECT id, owner_id, revoked_at IS NOT NULL, organization_id FROM api_keys ORDER BY id"
    "${PG[@]}" -c "SELECT id, owner_id, messages, request_txt, review_brief_txt, intake_patches IS NULL, intake_patches,
                          user_notes IS NULL, user_notes, llm_metadata, engine_params IS NULL, engine_params,
                          intake_gate IS NULL, intake_gate, domain, attachments IS NULL, attachments, $M FROM chat_sessions ORDER BY id"
    for t in geometry_sources geometry_interpretations capture_operations api_keys; do
      "${PG[@]}" -c "SELECT '$t', id, owner_id FROM $t ORDER BY id"
    done
    for t in simulation_jobs cad_repair_jobs artifact_reconciliations source_object_cleanups part_builds; do
      "${PG[@]}" -c "SELECT '$t', id, owner_id, $M FROM $t ORDER BY id"
    done
    "${PG[@]}" -c "SELECT 'part_check_lists', session_id, owner_id, $M FROM part_check_lists ORDER BY session_id"
    "${PG[@]}" -c "SELECT id, original_filename FROM geometry_sources ORDER BY id"
    "${PG[@]}" -c "SELECT id, dispatch_payload IS NULL, dispatch_payload FROM simulation_jobs ORDER BY id"
    "${PG[@]}" -c "SELECT organization_id FROM organization_meshing_standards ORDER BY 1"
    "${PG[@]}" -c "SELECT user_id, organization_id, role FROM memberships ORDER BY 1, 2"
    "${PG[@]}" -c "SELECT id, email FROM users ORDER BY id"
    "${PG[@]}" -c "SELECT id, name, slug, erasure_requested_at IS NOT NULL FROM organizations ORDER BY id"
  } > "$OUT/$2.rows"
}

"$ROOT/rust/tools/db_reset.sh"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/erasure-python.log" 2>&1 & PY=$!
wait_ready 18100; run_all 18100 python; kill "$PY"; wait "$PY" 2>/dev/null || true

"$ROOT/rust/tools/db_reset.sh"
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/erasure-rust.log" 2>&1 & RS=$!
wait_ready 18200; run_all 18200 rust; kill "$RS"; wait "$RS" 2>/dev/null || true

bad=0
for k in answers rows; do
  if cmp -s "$OUT/python.$k" "$OUT/rust.$k"; then echo "SAME $k ($(wc -l < "$OUT/rust.$k") lines)"; else echo "DIFF $k"; diff "$OUT/python.$k" "$OUT/rust.$k" | head -20; bad=1; fi
done
echo "evidence: $OUT"
exit $bad
