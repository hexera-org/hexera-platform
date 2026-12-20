#!/usr/bin/env bash
# Reset the local recording stack to an empty, migrated state before each server start
# (`app record --db-reset`): every table but alembic_version emptied, Redis flushed.
set -euo pipefail
PG=hexera-record-postgres-1
REDIS=hexera-record-redis-1
docker exec -i "$PG" psql -q -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline <<'SQL' >/dev/null
DO $$
DECLARE t text;
BEGIN
  SELECT string_agg(format('%I.%I', schemaname, tablename), ', ')
    INTO t FROM pg_tables
   WHERE schemaname = 'public' AND tablename <> 'alembic_version';
  IF t IS NOT NULL THEN EXECUTE 'TRUNCATE ' || t || ' RESTART IDENTITY CASCADE'; END IF;
END $$;
SQL
docker exec "$REDIS" redis-cli FLUSHALL >/dev/null
# Seed the made-up tenant data the recordings read (rust/tools/seed.sql).
docker exec -i "$PG" psql -q -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline < "$(dirname "$0")/seed.sql" >/dev/null
# Seed the run log of job j1 (adapters/run_log/redis.py: one list per job, each record led by its seq; the seq key
# holds the last seq given, and the list is trimmed from its head, so seqs 1-2 are gone here). Made-up records.
J1=0a10b000-0000-4000-8000-000000000001
docker exec "$REDIS" redis-cli RPUSH "job:$J1:run_log" \
  '{"seq":3,"ts":"2026-03-05T10:01:00Z","job_id":"'"$J1"'","source":"job","event":"started","severity":"INFO","host":"vm-1","pid":7}' \
  '{"seq":4,"ts":"2026-03-05T10:02:00Z","job_id":"'"$J1"'","source":"crs","event":"round","severity":"INFO","round":1,"file_sha256":"aa11","file_name":"Bracket.step","ratio":0.25}' \
  'not json' \
  '{"seq":5,"ts":"2026-03-05T10:03:00Z","job_id":"'"$J1"'","source":"crs","event":"op","severity":"ERROR","file_sha256":"aa11","file_name":"other.step","wall_s":1e-05}' \
  '{"seq":6,"ts":"2026-03-05T10:04:00Z","job_id":"'"$J1"'","source":"mesh","event":"ended","severity":"CRITICAL","file_sha256":"bb22","cells":1000000000000000.0}' \
  '{"seq":7,"ts":"2026-03-05T10:05:00Z","job_id":"'"$J1"'","source":"node","event":"done","severity":"INFO","file_name":null,"note":"é ✓"}' >/dev/null
docker exec "$REDIS" redis-cli SET "job:$J1:run_log:seq" 7 >/dev/null
