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
