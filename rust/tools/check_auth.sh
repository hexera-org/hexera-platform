#!/usr/bin/env bash
# POST /auth/session through the front door, with tokens that verify. The recording cannot reach the
# accepted path (its env names no Identity Platform project, so every token is refused before a
# certificate is fetched); here the check makes its own keys and certificates (RSA for kA, kB and a
# foreign key, EC P-256 for kC), serves the certificate set from a small local server, and points both
# servers at it through FIREBASE_CERTS_URL with FIREBASE_PROJECT_ID set to a test project.
#  1. Python's verdicts: rust/tools/check_auth.py signs ~1900 tokens (valid, forged, expired, early,
#     wrong kid/alg/aud/iss, missing claims, odd payloads, random mutations and cuts), decodes base64 strings
#     and certificate variants, and verifies crafted RSA blocks, all with the adapter's own code and a frozen
#     clock; the Rust test `every_python_verdict_is_the_same_here` must give the same verdict for each, or
#     leave it to Python.
#  2. The HTTP sequence: per profile (open; MESH_API_KEY set; MESH_API_KEY beyond ASCII; CONSOLE_SIGNUP_ENABLED
#     off; certificate endpoint down; RATE_LIMIT_AUTH_PER_MINUTE=3 with MESH_API_KEY set; the limiter's store
#     refusing connections) the same requests go to the Python API alone and to the Rust front door,
#     each from a fresh database. The answers, the rows written (users, organisations, memberships, the credit ledger,
#     the signup claims), the audit lines and every rate-limit bucket's count must be the same, and the requests the
#     front door handed to Python must be exactly the expected ones. #701's cases: a uid whose token names another
#     address than its row (refused, verified or not) and the same address in another case or spacing (signed in);
#     the end user's address forwarded in `x-hexera-client-ip` with the key, without it, malformed and twice (the
#     buckets it lands in); sign-ins over their own limit (nothing written); a failing store (503, fail closed).
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when everything agrees.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
OUT="$(mktemp -d -p ${CHECK_TMP:-${TMPDIR:-/tmp}} auth.XXXX)"
PY="$ROOT/.venv/bin/python"
PG=(docker exec -i hexera-record-postgres-1 psql -q -At -v ON_ERROR_STOP=1 -U meshpipeline -d meshpipeline)
wait_ready() { for _ in $(seq 1 120); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200 16398; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
cd "$ROOT"

KEYS="$OUT/keys"
"$PY" -I rust/tools/check_auth.py keys "$KEYS"
GATE_KEY="$("$PY" -I -c 'import secrets; print(secrets.token_hex(16))')"
export GATE_KEY
# a gate key beyond ASCII (UTF-8 in the environment; made up): a header must carry its latin-1 bytes to match
GATE_TEXT="clé-$GATE_KEY"

# the certificate set, served as Google serves it; each request is logged with its client
CERT_LOG="$OUT/cert-requests"
"$PY" -I - "$KEYS/certs.json" "$CERT_LOG" > "$OUT/cert-port" 2>"$LOGS/auth-certs.log" <<'EOF' &
import http.server, sys
body = open(sys.argv[1], "rb").read()
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        with open(sys.argv[2], "a") as f:
            f.write(("httpx" if "httpx" in self.headers.get("User-Agent", "") else "rust") + "\n")
        self.send_response(200)
        self.send_header("Content-Type", "application/json; charset=UTF-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *a):
        pass
s = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
print(s.server_address[1], flush=True)
s.serve_forever()
EOF
CERTS=$!
trap 'kill $CERTS 2>/dev/null || true' EXIT
for _ in $(seq 1 50); do [ -s "$OUT/cert-port" ] && break; sleep 0.1; done
CERT_PORT="$(cat "$OUT/cert-port")"

# the store-down profile's forwarder to the stack's Redis (port 16398), stopped to make the store refuse connections
read -r RHOST RPORT RDB < <(set -a; . "$ENV_FILE"; set +a; "$PY" -I -c '
import sys, urllib.parse
u = urllib.parse.urlparse(sys.argv[1]); print(u.hostname or "localhost", u.port or 6379, (u.path or "/0").strip("/") or 0)' \
  "${REDIS_URL:-redis://localhost:6379/0}")
FORWARDER=""
forwarder() {  # start (once per server) a plain TCP forwarder 127.0.0.1:16398 -> the stack's Redis
  setsid "$PY" -I -c '
import asyncio, sys
host, port = sys.argv[1], int(sys.argv[2])
async def pipe(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    except (ConnectionError, OSError):
        pass
    finally:
        writer.close()
async def client(cr, cw):
    try:
        sr, sw = await asyncio.open_connection(host, port)
    except OSError:
        cw.close()
        return
    await asyncio.gather(pipe(cr, sw), pipe(sr, cw))
async def main():
    server = await asyncio.start_server(client, "127.0.0.1", 16398)
    async with server:
        await server.serve_forever()
asyncio.run(main())' "$RHOST" "$RPORT" >>"$LOGS/auth-forwarder.log" 2>&1 & FORWARDER=$!
  for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/16398) 2>/dev/null && return 0; sleep 0.1; done
  echo "the forwarder did not start" >&2; exit 2
}
stop_forwarder() { [ -n "$FORWARDER" ] && { kill -- "-$FORWARDER" 2>/dev/null || true; wait "$FORWARDER" 2>/dev/null || true; }; FORWARDER=""; }
trap 'kill $CERTS 2>/dev/null || true; stop_forwarder' EXIT

bad=0
# ------------------------------------------------------------------ 1. Python's verdicts, the Rust verifier
(set -a; . "$ENV_FILE"; set +a; "$PY" -I rust/tools/check_auth.py vectors "$KEYS" "$OUT/vectors.json")
(cd "$ROOT/rust/app" && AUTH_VECTORS="$OUT/vectors.json" CAP_CPU="${CAP_CPU:-200%}" CAP_MEM="${CAP_MEM:-4G}" \
  CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" "$ROOT/rust/capped.sh" cargo test --quiet every_python_verdict_is_the_same_here \
  -- --ignored --nocapture 2>&1) > "$OUT/vectors.log" || bad=1
grep -E '^(tokens|base64|certificates|rsa blocks):|differ:|panicked' "$OUT/vectors.log" || { echo "the verifier test did not run"; bad=1; }

# ------------------------------------------------------------------ 2. the HTTP sequence
prepare() {
  "$ROOT/rust/tools/db_reset.sh"
  "${PG[@]}" <<'SQL'
-- a person from before Identity Platform (no uid), with their organisation; an unverified, unprovisioned
-- registration squatting an address
INSERT INTO organizations (id, name, slug, created_at, plan, subscription_status) VALUES
  ('0e000000-0000-4000-8000-0000000000a1', 'Veteran Shop', 'veteran-shop', '2026-01-07 09:00:00+00', '', '');
INSERT INTO users (id, firebase_uid, email, name, email_verified_at, pending_organization_name, created_at) VALUES
  ('0e0e0000-0000-4000-8000-0000000000a1', NULL, 'veteran@example.com', 'Vera', NULL, NULL, '2026-01-07 09:01:00+00'),
  ('0e0e0000-0000-4000-8000-0000000000a2', 'squat-uid', 'squatter@example.com', 'Squatter', NULL, 'Evil Org', '2026-01-08 09:01:00+00');
INSERT INTO memberships (id, user_id, organization_id, role, created_at) VALUES
  ('0e3e0000-0000-4000-8000-0000000000a1', '0e0e0000-0000-4000-8000-0000000000a1', '0e000000-0000-4000-8000-0000000000a1', 'owner', '2026-01-07 09:01:30+00');
SQL
}

profile_env() {  # $1 profile -> an env file for both servers (made-up values, no real key)
  local f="$OUT/$1.env"
  { grep -vE '^(FIREBASE_[A-Z_]+|MESH_API_KEY|CONSOLE_SIGNUP_ENABLED|SIGNUP_GRANT_CREDITS|RATE_LIMIT_AUTH_PER_MINUTE)=' "$ENV_FILE" \
      | if [ "$1" = store-down ]; then grep -v '^REDIS_URL='; else cat; fi
    echo "FIREBASE_PROJECT_ID=hexera-check"
    echo "SIGNUP_GRANT_CREDITS=100"
    case "$1" in
      outage) echo "FIREBASE_CERTS_URL=http://127.0.0.1:1/certs" ;;
      *) echo "FIREBASE_CERTS_URL=http://127.0.0.1:$CERT_PORT/certs" ;;
    esac
    case "$1" in gated|limits) echo "MESH_API_KEY=$GATE_KEY" ;; gated-text) echo "MESH_API_KEY=$GATE_TEXT" ;; *) echo "MESH_API_KEY=" ;; esac
    # sign-in's own rate (default 20 a minute per address): out of the way but in the limits profile
    case "$1" in limits) echo "RATE_LIMIT_AUTH_PER_MINUTE=3" ;; *) echo "RATE_LIMIT_AUTH_PER_MINUTE=1000000" ;; esac
    # the limiter's store behind a forwarder that is stopped once the servers are up (their readiness needs Redis):
    # from then on every connection to it is refused
    case "$1" in store-down) echo "REDIS_URL=redis://127.0.0.1:16398/$RDB" ;; esac
    case "$1" in closed) echo "CONSOLE_SIGNUP_ENABLED=false" ;; *) echo "CONSOLE_SIGNUP_ENABLED=true" ;; esac
  } > "$f"
  echo "$f"
}

expected_fallbacks() {
  case "$1" in
    open) printf '%s\n' alg-es256 email-number email-beyond-ascii uid-beyond-ascii nan-exp digest-sha1 malleated \
      org-name-nul name-nul ;;
    gated) printf '%s\n' key-twice ;;
    outage) printf '%s\n' outage-valid ;;
    limits) printf '%s\n' limits-key-twice ;;
  esac | sed 's|^|POST /auth/session?case=|' | sort
}

for profile in ${PROFILES:-open gated gated-text closed outage limits store-down}; do
  PENV="$(profile_env "$profile")"
  : > "$CERT_LOG"
  prepare
  [ "$profile" = store-down ] && forwarder
  (set -a; . "$PENV"; . "$ROOT/rust/tools/record.env"; set +a; export HEXERA_RECORD_ENV="$PENV"
   exec "$ROOT/rust/tools/run_api.sh" 18100) >"$OUT/$profile.python.log" 2>&1 & PYS=$!
  wait_ready 18100
  stop_forwarder
  (set -a; . "$PENV"; set +a; "$PY" -I rust/tools/check_auth.py run "$KEYS" "$profile" 18100 "$OUT/$profile.python.log" "$OUT/$profile.python")
  kill "$PYS"; wait "$PYS" 2>/dev/null || true
  py_fetches="$(sort "$CERT_LOG" | uniq -c | tr -s ' ' | paste -sd, -)"

  : > "$CERT_LOG"
  prepare
  [ "$profile" = store-down ] && forwarder
  (set -a; . "$PENV"; . "$ROOT/rust/tools/record.env"; set +a; export HEXERA_RECORD_ENV="$PENV"
   RUST_ANYTHING_FALLBACK_LOG="$OUT/$profile.fallbacks" PORT=18200 exec "$ROOT/rust/app/target/debug/run_api") \
    >"$OUT/$profile.rust.log" 2>&1 & RS=$!
  wait_ready 18200
  stop_forwarder
  (set -a; . "$PENV"; set +a; "$PY" -I rust/tools/check_auth.py run "$KEYS" "$profile" 18200 "$OUT/$profile.rust.log" "$OUT/$profile.rust")
  kill "$RS"; wait "$RS" 2>/dev/null || true
  rs_fetches="$(sort "$CERT_LOG" | uniq -c | tr -s ' ' | paste -sd, -)"

  for k in answers rows audit redis; do
    if cmp -s "$OUT/$profile.python.$k" "$OUT/$profile.rust.$k"; then
      echo "SAME $profile $k ($(wc -l < "$OUT/$profile.rust.$k") lines)"
    else
      echo "DIFF $profile $k"; { diff "$OUT/$profile.python.$k" "$OUT/$profile.rust.$k" || true; } | head -20; bad=1
    fi
  done
  expected_fallbacks "$profile" > "$OUT/$profile.expected.fallbacks"
  sort "$OUT/$profile.fallbacks" > "$OUT/$profile.fallbacks.sorted" 2>/dev/null || : > "$OUT/$profile.fallbacks.sorted"
  if cmp -s "$OUT/$profile.expected.fallbacks" "$OUT/$profile.fallbacks.sorted"; then
    echo "SAME $profile fallbacks ($(wc -l < "$OUT/$profile.fallbacks.sorted") requests left to Python, as expected)"
  else
    echo "DIFF $profile fallbacks"; { diff "$OUT/$profile.expected.fallbacks" "$OUT/$profile.fallbacks.sorted" || true; } | head -20; bad=1
  fi
  # the front door fetches the set once and keeps it; Python (alone, or behind it) fetches its own
  echo "     certificate fetches: python run [${py_fetches:-none}], rust run [${rs_fetches:-none}]"
  if [ "$profile" != outage ] && [ "$(grep -c '^rust$' "$CERT_LOG" || true)" != 1 ]; then
    echo "DIFF $profile: the front door fetched the certificate set $(grep -c '^rust$' "$CERT_LOG" || true) times"; bad=1
  fi
done
echo "evidence: $OUT"
exit $bad
