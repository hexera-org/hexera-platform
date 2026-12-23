#!/usr/bin/env bash
# The build ledger's sync through the front door, where the recording cannot reach: a read that
# INSERTS rows (each with a random uuid4, so its build id differs every run), a study job taking the
# number its study reserved, and a delivered study build with no 3D view, whose read asks a worker to
# make one (a mark in the store, a Celery message). The same reads go to the Python API alone and to
# the Rust front door, each from a fresh database; the ledger rows (ids aside, parents by number), the
# answers (build ids masked) and what was queued must be the same (as a set: the view backfills are queued by work that
# runs after each answer, so their order is a race in Python as much as in Rust). Deleting a version relabels its build
# through the same ledger (part_builds.version), which the recording cannot observe across paths.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
OUT="$(mktemp -d -p ${CHECK_TMP:-${TMPDIR:-/tmp}} ledger.XXXX)"
PG=(docker exec -i hexera-record-postgres-1 psql -q -At -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline)
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

prepare() {
  "$ROOT/rust/tools/db_reset.sh"
  "${PG[@]}" <<'SQL'
-- s5: a study reserved build #1 for its job j5 (queued), which carries the study stamp
INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, status, engine, started_by, study_id, summary, final)
VALUES ('0a8b0000-0000-4000-8000-000000000051', '0a5e0000-0000-4000-8000-000000000005', 'recorder-user',
        '0a000000-0000-4000-8000-000000000001', 1, NULL, 'building', '', 'user', 'st-9', '', false);
UPDATE simulation_jobs SET dispatch_payload = dispatch_payload || '{"study": {"id": "st-9", "round": 2, "build": 1, "worker_mode": "fix"}}'
 WHERE id = '0a10b000-0000-4000-8000-000000000005';
-- s6: a delivered study build with no job and no 3D view kept
INSERT INTO part_builds (id, session_id, owner_id, organization_id, number, job_id, status, engine, started_by, study_id, summary, final)
VALUES ('0a8b0000-0000-4000-8000-000000000061', '0a5e0000-0000-4000-8000-000000000006', 'recorder-user',
        '0a000000-0000-4000-8000-000000000001', 7, NULL, 'passed', 'gmsh', 'opus', 'st-7', 'Passed.', true);
-- s5's job was started again after its machine was lost: the line on its row stays while it runs
UPDATE part_builds SET summary = 'The machine running build #1 was taken back; restarting it.' WHERE id = '0a8b0000-0000-4000-8000-000000000051';
UPDATE simulation_jobs SET status = 'running', pipeline_dispatch_state = 'rerun_worker_lost', started_at = created_at + interval '9 minutes'
 WHERE id = '0a10b000-0000-4000-8000-000000000005';
SQL
  docker exec hexera-record-minio-1 sh -c 'rm -rf /data/mesh-artifacts/studies' 2>/dev/null || true
}

read_all() {  # $1 port $2 label
  for s in 2 3 4 5 6 8; do
    curl -s -H 'X-User-Id: recorder-user' "http://127.0.0.1:$1/api/v1/parts/0a5e0000-0000-4000-8000-00000000000$s/builds" \
      | python3 -c 'import json,re,sys; b=json.load(sys.stdin); print(json.dumps(b, sort_keys=True))' \
      | sed -E 's/"b_[0-9a-f]{12}"/"b_[..]"/g'
  done > "$OUT/$2.answers"
  # a version deleted from a build that keeps another: the build's label becomes the other's
  curl -s -X DELETE -H 'X-User-Id: recorder-user' "http://127.0.0.1:$1/api/v1/versions/v-wing-1-0" >> "$OUT/$2.answers"
  curl -s -X DELETE -H 'X-User-Id: recorder-user' "http://127.0.0.1:$1/api/v1/versions/v-wing-1-1" >> "$OUT/$2.answers"
  sleep 3   # the view backfill runs after the answer
  "${PG[@]}" -c "SELECT b.session_id, b.number, b.job_id, p.number AS parent, b.study_id, b.round, b.version, b.status, b.engine,
                        b.started_by, b.worker_mode, b.started_at, b.ended_at, b.facts, b.checks, b.steps, b.tries, b.pictures,
                        b.summary, b.final, b.owner_id, b.organization_id
                   FROM part_builds b LEFT JOIN part_builds p ON p.id = b.parent_build_id ORDER BY 1, 2" > "$OUT/$2.rows"
  docker exec hexera-record-redis-1 redis-cli LRANGE "${REDIS_KEY_PREFIX:-}geometry_checks" 0 -1 \
    | python3 -c 'import json,sys
for line in sys.stdin:
    line=line.strip()
    if not line: continue
    m=json.loads(line); h=m["headers"]
    print(h["task"], h["kwargsrepr"], h["id"].rsplit("-",1)[0])' | sort > "$OUT/$2.queued"
  docker exec hexera-record-minio-1 sh -c 'ls /data/mesh-artifacts/studies/st-7/b7/ 2>/dev/null' > "$OUT/$2.marks" || true
}

prepare
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/ledger-python.log" 2>&1 & PY=$!
wait_ready 18100; read_all 18100 python; kill "$PY"; wait "$PY" 2>/dev/null || true

prepare
PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/ledger-rust.log" 2>&1 & RS=$!
wait_ready 18200; read_all 18200 rust; kill "$RS"; wait "$RS" 2>/dev/null || true

bad=0
for k in answers rows queued marks; do
  if cmp -s "$OUT/python.$k" "$OUT/rust.$k"; then echo "SAME $k ($(wc -l < "$OUT/rust.$k") lines)"; else echo "DIFF $k"; diff "$OUT/python.$k" "$OUT/rust.$k" | head -20; bad=1; fi
done
echo "evidence: $OUT"
exit $bad
