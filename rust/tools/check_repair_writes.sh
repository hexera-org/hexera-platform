#!/usr/bin/env bash
# The admin repair writes (assign, decide, standalone) through the front door, as rows: the recorder
# compares answers, and replays a case with only the earlier cases on its own path, so it never sees
# one job's writes as a whole sequence and never reads the tables. Here every `repair-*` request of
# http-inputs.jsonl goes, in file order, to the Python API alone and to the Rust front door, each from
# a fresh database; the answers (timestamps and uuids masked) and the cad_repair_jobs and
# cad_repair_decisions rows (timestamps as "set" / "moved", ids aside) must be the same. A decision
# refused after its transition (an actor that is only whitespace) must leave no row and no move.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
OUT="$(mktemp -d -p ${CHECK_TMP:-${TMPDIR:-/tmp}} repairw.XXXX)"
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
    if not case["name"].startswith("repair-"):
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
  "${PG[@]}" -c "SELECT id, status, blocked_reason, current_strategy, assigned_operator,
                        CASE WHEN assigned_at IS NULL THEN 'unset' WHEN assigned_at > now() - interval '1 hour' THEN 'set now' ELSE 'kept' END,
                        CASE WHEN updated_at > now() - interval '1 hour' THEN 'moved' ELSE 'kept' END
                   FROM cad_repair_jobs ORDER BY id" > "$OUT/$2.jobs"
  "${PG[@]}" -c "SELECT repair_job_id, decision, from_status, actor, reason, notes,
                        CASE WHEN created_at > now() - interval '1 hour' THEN 'new' ELSE 'seeded' END
                   FROM cad_repair_decisions ORDER BY repair_job_id, created_at, decision, actor" > "$OUT/$2.decisions"
}

"$ROOT/rust/tools/db_reset.sh"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/repairw-python.log" 2>&1 & PY=$!
wait_ready 18100; run_all 18100 python; kill "$PY"; wait "$PY" 2>/dev/null || true

"$ROOT/rust/tools/db_reset.sh"
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/repairw-rust.log" 2>&1 & RS=$!
wait_ready 18200; run_all 18200 rust; kill "$RS"; wait "$RS" 2>/dev/null || true

bad=0
for k in answers jobs decisions; do
  if cmp -s "$OUT/python.$k" "$OUT/rust.$k"; then echo "SAME $k ($(wc -l < "$OUT/rust.$k") lines)"; else echo "DIFF $k"; diff "$OUT/python.$k" "$OUT/rust.$k" | head -20; bad=1; fi
done
echo "evidence: $OUT"
exit $bad
