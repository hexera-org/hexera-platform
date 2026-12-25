#!/usr/bin/env bash
# Callers with an API key (`Authorization: Bearer hx_live_...`) through the front door. rust/app/src/auth.rs resolves the
# key itself (api/security._principal_from_key: the shape, the row by its prefix, the secret compared in constant time,
# revoked and expired keys, the last-used stamp once a minute, the plan's rate in `plan:<owner>`), and every unit that
# decides with `auth::left_to_python` serves key callers. Per profile (mix, gated, limits, edges; rust/tools/check_api_keys.py
# says what each sends) the same requests go to the Python API alone and to the Rust front door, each from a fresh
# database with the check's made-up keys: the answers, every table's rows, the rows each table had written
# (inserted, updated, deleted), the audit lines and the Redis keys (the rate-limit counts per identity) must be the same. It also says how many of the requests Rust answered itself.
# The gated and text profiles also send X-API-Key, X-User-Sig, X-User-Id and X-Admin-Key beyond ASCII (pen test C-08:
# compared as bytes), on header routes, the admin routes and the job socket, under settings in ASCII and beyond it.
# The gated, text and limits profiles also sign in (`signin_cases`, #701): the end user's address forwarded in
# `x-hexera-client-ip` with the service key and without it (the bucket each lands in), and over sign-in's own rate.
# Needs the recording stack up. Exit 0 when everything agrees.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
OUT="$(mktemp -d -p ${CHECK_TMP:-${TMPDIR:-/tmp}} api-keys.XXXX)"
PY="$ROOT/.venv/bin/python"
wait_ready() { for _ in $(seq 1 120); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
cd "$ROOT"
SERVER=""
stop() { [ -n "$SERVER" ] && { kill -- "-$SERVER" 2>/dev/null || true; wait "$SERVER" 2>/dev/null || true; }; SERVER=""; }
# the objects the edges profile wrote go too, so nothing of this check reaches the next one
finish() { stop; (set -a; . "$(profile_env mix)"; set +a; "$PY" -I rust/tools/check_api_keys.py clear) >/dev/null 2>&1 || true; }
trap finish EXIT

profile_env() {  # $1 profile -> an env file for both servers (made-up values)
  local f="$OUT/$1.env"
  { grep -vE '^(MESH_API_KEY|USER_TOKEN_SECRET|RATE_LIMIT_PER_MINUTE|RATE_LIMIT_AUTH_PER_MINUTE|ADMIN_API_KEY)=' "$ENV_FILE"
    cat "$ROOT/rust/tools/record.env" | grep -vE '^(#|RATE_LIMIT_PER_MINUTE=|ADMIN_API_KEY=)'
    case "$1" in
      gated) echo "MESH_API_KEY=check-gate-key-0123456789"; echo "USER_TOKEN_SECRET=check-user-token-secret-0123" ;;
      # beyond ASCII, as UTF-8 in the environment (the gate key in latin-1's range, so a header can carry it; the
      # admin key ends in a unit separator, \x1f, which str.strip strips)
      text) echo "MESH_API_KEY=clé-de-contrôle-0123"; echo "USER_TOKEN_SECRET=sécret-☃-0123" ;;
      # a secret whose bytes are not UTF-8 (a lone latin-1 0xE9)
      rawsecret) echo "MESH_API_KEY="; printf 'USER_TOKEN_SECRET=s\351cret-0123\n' ;;
      *) echo "MESH_API_KEY="; echo "USER_TOKEN_SECRET=" ;;
    esac
    case "$1" in
      text) printf 'ADMIN_API_KEY=clé-admin-0123\037\n' ;;
      *) grep -E '^ADMIN_API_KEY=' "$ROOT/rust/tools/record.env" ;;
    esac
    case "$1" in limits) echo "RATE_LIMIT_PER_MINUTE=5" ;; *) echo "RATE_LIMIT_PER_MINUTE=1000000" ;; esac
    case "$1" in limits) echo "RATE_LIMIT_AUTH_PER_MINUTE=3" ;; *) echo "RATE_LIMIT_AUTH_PER_MINUTE=1000000" ;; esac
  } > "$f"
  echo "$f"
}

bad=0
for profile in ${PROFILES:-mix gated limits edges text rawsecret}; do
  PENV="$(profile_env "$profile")"
  for side in python rust; do
    "$ROOT/rust/tools/db_reset.sh"
    (set -a; . "$PENV"; set +a; "$PY" -I rust/tools/check_api_keys.py prepare "$profile")
    "$PY" -I rust/tools/check_api_keys.py writes "$OUT/$profile.$side" before
    if [ $side = python ]; then
      (set -a; . "$PENV"; set +a; export HEXERA_RECORD_ENV="$PENV" HEXERA_RECORD_LIMITS=0
       exec setsid "$ROOT/rust/tools/run_api.sh" 18100) >"$OUT/$profile.python.log" 2>&1 & SERVER=$!
      port=18100
    else
      : > "$OUT/$profile.fallbacks"
      (set -a; . "$PENV"; set +a; export HEXERA_RECORD_ENV="$PENV" HEXERA_RECORD_LIMITS=0
       RUST_ANYTHING_FALLBACK_LOG="$OUT/$profile.fallbacks" PORT=18200 exec setsid "$ROOT/rust/app/target/debug/run_api") \
        >"$OUT/$profile.rust.log" 2>&1 & SERVER=$!
      port=18200
    fi
    wait_ready $port || { echo "the $side server did not start (log: $OUT/$profile.$side.log)"; exit 2; }
    (set -a; . "$PENV"; set +a; "$PY" -I rust/tools/check_api_keys.py run "$profile" $port "$OUT/$profile.$side.log" \
      "$OUT/$profile.$side")
    stop
    "$PY" -I rust/tools/check_api_keys.py writes "$OUT/$profile.$side" after
  done
  for k in answers rows audit redis writes; do
    if cmp -s "$OUT/$profile.python.$k" "$OUT/$profile.rust.$k"; then
      echo "SAME $profile $k ($(wc -l < "$OUT/$profile.rust.$k") lines)"
    else
      echo "DIFF $profile $k"; { diff "$OUT/$profile.python.$k" "$OUT/$profile.rust.$k" || true; } | head -30; bad=1
    fi
  done
  "$PY" -I rust/tools/check_api_keys.py answered "$OUT/$profile.rust" "$OUT/$profile.fallbacks"
done
echo "evidence: $OUT"
exit $bad
