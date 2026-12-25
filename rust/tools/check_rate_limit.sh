#!/usr/bin/env bash
# ADR-011's limiter check: the same caller sends the same mixed sequence (routes Rust answers and routes
# the front door hands to Python) to the Python API alone and then to the Rust front door, both with a
# small per-caller limit. The two status sequences must be identical: the front door counts what it
# answers in the same Redis buckets Python counts what it answers, so 429 starts at the same request.
# Then, on the same servers:
#   - repeated headers: the credential headers sent twice (`X-User-Id`, `Authorization`), where
#     `hardening.caller_identity` counts the LAST (`dict(scope["headers"])`), and `X-Forwarded-For` twice, where
#     `client_address` reads the FIRST (its loop breaks there); the statuses and every rate-limit key's count (its
#     window aside) must be the same;
#   - a slow Redis: both servers count through a proxy that holds each reply back (rust/tools/check_rate_limit.sh's
#     own, below). Held 0.4 s, under the store's 1 s timeouts (`RedisRateLimitStore`: socket_connect_timeout=1,
#     socket_timeout=1), the counts are made and 429 starts at the same request; held 2.5 s, past them (asked first,
#     before either side holds a connection), every request fails open (served, nothing counted) within 2 s, on both;
#     a sign-in (`POST /auth/session`) is refused instead (503, `hardening.RateLimitMiddleware` fails closed there), and
#     under 0.4 s it is counted;
#   - sign-in (#701): with a service key (MESH_API_KEY) set, RATE_LIMIT_AUTH_PER_MINUTE=3 and the address ceiling at 5,
#     sign-ins from the console's address with `x-hexera-client-ip` (believed only alongside the key: one bucket per
#     end-user address, the console's own address not ceilinged), without the key, with a list, a long or a blank
#     address, the headers twice, a refused body and a GET, then ordinary requests from the console's address; the
#     statuses and every rate-limit key's count must be the same. Buckets are counted narrowest first, stopping at
#     the first one over, so a request refused by its own bucket spends no shared one.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
TMP="${CHECK_TMP:-${TMPDIR:-/tmp}}"
# One env file for both processes (the front door starts Python through run_api.sh, which reads it):
# the stack's settings, then a small per-caller limit.
MERGED="$(mktemp -p "$TMP" rl-env.XXXX)"
{ cat "$ENV_FILE"; printf '\nRATE_LIMIT_PER_MINUTE=7\nRATE_LIMIT_ADDRESS_CEILING_PER_MINUTE=2400\nRATE_LIMIT_GLOBAL_PER_MINUTE=12000\n'; } > "$MERGED"
export HEXERA_RECORD_ENV="$MERGED" HEXERA_RECORD_LIMITS=0
set -a; . "$MERGED"; set +a
# (escaped exempt paths first: the middleware reads the decoded path, so `/health%2Fx` is exempt and never counted)
PATHS=(/health%2Fx /metrics%2Fx /%75i/x /api/v1/webhooks/stripe%2Fx /api/v1/client-config /api/v1/no-such-route /api/v1/organization/meshing-standard /api/v1/projects /api/v1/credits \
       /api/v1/organization/meshing-standard /api/v1/client-config /api/v1/api-keys /api/v1/organization \
       /api/v1/organization/meshing-standard /api/v1/credits/history /api/v1/projects)
REDIS=(docker exec hexera-record-redis-1 redis-cli)

run() {  # $1 port -> the status of each request, space separated
  local out=""
  for p in "${PATHS[@]}"; do
    out+="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-User-Id: recorder-user' "http://127.0.0.1:$1$p") "
  done
  echo "$out"
}

twice() {  # $1 port -> the statuses of the repeated-header sequence
  local out="" p
  # four as the last id alone, then five with another id first: counted in the last's bucket, 429 from the eighth
  for p in /api/v1/client-config /api/v1/credits /api/v1/client-config /api/v1/organization; do
    out+="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-User-Id: twice-last@example.com' "http://127.0.0.1:$1$p") "
  done
  for p in /api/v1/client-config /api/v1/credits /api/v1/client-config /api/v1/organization /api/v1/client-config; do
    out+="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-User-Id: twice-first@example.com' \
      -H 'X-User-Id: twice-last@example.com' "http://127.0.0.1:$1$p") "
  done
  # a bearer key last (a key's own bucket, and its address's), a basic credential first; the forwarded hops twice
  for p in /api/v1/client-config /api/v1/client-config /api/v1/no-such-route; do
    out+="$(curl -s -o /dev/null -w '%{http_code}' -H 'Authorization: Basic dXNlcjpwYXNz' \
      -H 'Authorization: Bearer hx_live_TwiceLast01_made-up-secret' -H 'X-Forwarded-For: 198.51.100.7' \
      -H 'X-Forwarded-For: 198.51.100.9' "http://127.0.0.1:$1$p") "
  done
  echo "$out"
}

# sign-ins, all from the console's address (X-Forwarded-For), with an empty token (refused before any certificate)
SVC=check-rl-service-key-0123
EMPTY_TOKEN='{"id_token": ""}'
signin() {  # $1 port -> each request's status
  local out="" ip
  one() { curl -s -o /dev/null -w '%{http_code}' -X "${M:-POST}" -H 'Content-Type: application/json' \
    -H 'X-Forwarded-For: 34.0.0.10' "$@" --data "${BODY-$EMPTY_TOKEN}" "http://127.0.0.1:$PORT/auth/session"; }
  PORT=$1
  # one end user's own bucket: three, then refused
  for _ in 1 2 3 4; do out+="$(one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip: 198.51.100.20') "; done
  # six other people through the same console: the console's own address is not ceilinged on this route
  for ip in 31 32 33 34 35 36; do out+="$(one -H "X-Api-Key: $SVC" -H "X-Hexera-Client-Ip: 198.51.100.$ip") "; done
  # the address stripped; the header twice (the last is read)
  out+="$(one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip:  198.51.100.20 ') "
  out+="$(one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip: 198.51.100.77' -H 'X-Hexera-Client-Ip: 198.51.100.20') "
  out+="$(one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip: 198.51.100.20' -H 'X-Hexera-Client-Ip: 198.51.100.78') "
  # not believed: counted at the console's own address (its sign-in bucket, then its address ceiling)
  out+="$(one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip: 198.51.100.40, 198.51.100.41') "
  out+="$(one -H "X-Api-Key: $SVC" -H "X-Hexera-Client-Ip: 198.51.100.$(printf '1%.0s' $(seq 1 55))") "
  out+="$(one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip:  ') "
  out+="$(one -H 'X-Api-Key: wrong-key' -H 'X-Hexera-Client-Ip: 198.51.100.42') "
  out+="$(one -H 'X-Hexera-Client-Ip: 198.51.100.43') "
  out+="$(one -H "X-Api-Key: $SVC" -H 'X-Api-Key: wrong-key' -H 'X-Hexera-Client-Ip: 198.51.100.44') "
  # a 64-character address is still one; a refused body is counted; a GET is counted on the sign-in route too
  out+="$(one -H "X-Api-Key: $SVC" -H "X-Hexera-Client-Ip: 198.51.100.$(printf '1%.0s' $(seq 1 53))") "
  out+="$(BODY='{"id_token": 5}' one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip: 198.51.100.50') "
  out+="$(M=GET BODY= one -H "X-Api-Key: $SVC" -H 'X-Hexera-Client-Ip: 198.51.100.51') "
  # ordinary requests from the console's address share its address ceiling (5) with the sign-ins counted there
  for _ in 1 2 3 4; do
    out+="$(curl -s -o /dev/null -w '%{http_code}' -H 'X-Forwarded-For: 34.0.0.10' "http://127.0.0.1:$PORT/api/v1/client-config") "
  done
  echo "$out"
}

signin_slow() {  # $1 port -> each sign-in's status, body and whether it said when to retry
  local out="" _i
  for _i in 1 2; do
    out+="$(curl -s -D - -H 'Content-Type: application/json' --data '{"id_token": ""}' "http://127.0.0.1:$1/auth/session" \
      | tr -d '\r' | awk 'NR == 1 { code = $2 } tolower($0) ~ /^retry-after:/ { retry = "retry-after" } /^\{/ { body = $0 }
                         END { printf "%s %s %s", code, body, retry }') | "
  done
  echo "$out"
}

counts() {  # every rate-limit bucket and its count, the windows summed (a phase may cross a minute; sorted)
  "${REDIS[@]}" --scan --pattern '*rl:*' | while read -r k; do
    echo "${k%:*} $("${REDIS[@]}" GET "$k" </dev/null)"
  done | awk '{ n[$1] += $2 } END { for (k in n) print k, n[k] }' | sort
}

slow() {  # $1 port $2 caller [$3 "timed"] -> each request's status (timed: and "(slow)" past 2 s)
  local out="" p t code
  for p in /api/v1/client-config /api/v1/credits /api/v1/client-config /api/v1/client-config /api/v1/credits \
           /api/v1/client-config /api/v1/client-config /api/v1/credits /api/v1/client-config /api/v1/client-config; do
    read -r code t < <(curl -s -o /dev/null -w '%{http_code} %{time_total}\n' -H "X-User-Id: $2" "http://127.0.0.1:$1$p")
    out+="$code$([ "${3:-}" = timed ] && awk -v t="$t" 'BEGIN { print (t < 2.0) ? "" : "(slow)" }') "
  done
  echo "$out"
}

wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200 16399; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
same_minute_start() { while [ "$(date +%S)" -gt "${1:-40}" ]; do sleep 1; done; }  # leave room inside one window

SERVER="" PROXY=""
stop() { [ -n "$SERVER" ] && { kill -- "-$SERVER" 2>/dev/null || true; wait "$SERVER" 2>/dev/null || true; }; SERVER=""; }
finish() { stop; [ -n "$PROXY" ] && { kill -- "-$PROXY" 2>/dev/null || true; wait "$PROXY" 2>/dev/null || true; }; rm -f "$MERGED" "${SLOWENV:-}" "${SIGNENV:-}"; }
trap finish EXIT
start() {  # $1 python|rust $2 port [$3 env file]: one server under its own process group
  local env="${3:-$MERGED}"
  if [ "$1" = python ]; then
    (export HEXERA_RECORD_ENV="$env"; set -a; . "$env"; set +a; exec setsid "$ROOT/rust/tools/run_api.sh" "$2") \
      >"$TMP/rl-$1.log" 2>&1 & SERVER=$!
  else
    (export HEXERA_RECORD_ENV="$env"; set -a; . "$env"; set +a; PORT="$2" exec setsid "$ROOT/rust/app/target/debug/run_api") \
      >"$TMP/rl-$1.log" 2>&1 & SERVER=$!
  fi
  wait_ready "$2" || { echo "the $1 server did not start (log: $TMP/rl-$1.log)" >&2; exit 2; }
}

declare -A SEQ TWICE COUNTS SIGNIN SIGNCOUNTS
SIGNENV="$(mktemp -p "$TMP" rl-sign-env.XXXX)"
{ grep -v '^MESH_API_KEY=' "$MERGED"; echo "MESH_API_KEY=$SVC"
  printf 'RATE_LIMIT_AUTH_PER_MINUTE=3\nRATE_LIMIT_ADDRESS_CEILING_PER_MINUTE=5\n'; } > "$SIGNENV"
for side in python rust; do
  port=$([ $side = python ] && echo 18100 || echo 18200)
  "$ROOT/rust/tools/db_reset.sh"
  same_minute_start
  start $side $port
  SEQ[$side]="$(run $port)"
  same_minute_start
  TWICE[$side]="$(twice $port)"
  COUNTS[$side]="$(counts)"
  stop
  "$ROOT/rust/tools/db_reset.sh"
  start $side $port "$SIGNENV"
  same_minute_start
  SIGNIN[$side]="$(signin $port)"
  SIGNCOUNTS[$side]="$(counts)"
  stop
done

# the slow store: a proxy between both servers and Redis that holds each reply back for the seconds in $DELAY
DELAY="$TMP/rl-delay.$$"
echo 0 > "$DELAY"
read -r RHOST RPORT RDB < <("$ROOT/.venv/bin/python" -I -c '
import sys, urllib.parse
u = urllib.parse.urlparse(sys.argv[1]); print(u.hostname or "localhost", u.port or 6379, (u.path or "/0").strip("/") or 0)' \
  "${REDIS_URL:-redis://localhost:6379/0}")
setsid "$ROOT/.venv/bin/python" -I -c '
import asyncio, sys
host, port, delay = sys.argv[1], int(sys.argv[2]), sys.argv[3]
async def pipe(reader, writer, held):
    try:
        while data := await reader.read(65536):
            if held:
                await asyncio.sleep(float(open(delay).read() or 0))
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
    await asyncio.gather(pipe(cr, sw, False), pipe(sr, cw, True))
async def main():
    server = await asyncio.start_server(client, "127.0.0.1", 16399)
    async with server:
        await server.serve_forever()
asyncio.run(main())' "$RHOST" "$RPORT" "$DELAY" >"$TMP/rl-proxy.log" 2>&1 & PROXY=$!
SLOWENV="$(mktemp -p "$TMP" rl-slow-env.XXXX)"
{ grep -v '^REDIS_URL=' "$MERGED"; echo "REDIS_URL=redis://127.0.0.1:16399/$RDB"; } > "$SLOWENV"
declare -A HELD PAST SLOWCOUNTS SIGNPAST SIGNHELD
for side in python rust; do
  port=$([ $side = python ] && echo 18100 || echo 18200)
  "$ROOT/rust/tools/db_reset.sh"
  echo 0 > "$DELAY"
  start $side $port "$SLOWENV"
  same_minute_start
  # past the timeouts first, while neither side holds a connection to the store: each request's connection fails
  # in its handshake (redis-py's and redis-rs's CLIENT SETINFO), so nothing is counted on either side (a connection
  # Python's pool kept from earlier would send its INCR before its read timed out: one count more, which redis-rs,
  # connecting per request, never makes - not a difference of the timeouts)
  echo 2.5 > "$DELAY"
  PAST[$side]="$(slow $port past@example.com timed)"
  SIGNPAST[$side]="$(signin_slow $port)"
  # (a request takes up to 3 s here, a connection per request on the Rust side: the ten need half a minute)
  same_minute_start 15
  echo 0.4 > "$DELAY"
  HELD[$side]="$(slow $port held@example.com)"
  SIGNHELD[$side]="$(signin_slow $port)"
  echo 0 > "$DELAY"
  SLOWCOUNTS[$side]="$(counts)"
  stop
done
rm -f "$DELAY"

bad=0
compare() {  # $1 label $2 python $3 rust
  if [ "$2" = "$3" ]; then echo "SAME $1: $3"; else echo "DIFFERENT $1"; echo "  python: $2"; echo "  rust:   $3"; bad=1; fi
}
compare "sequence" "${SEQ[python]}" "${SEQ[rust]}"
compare "repeated headers" "${TWICE[python]}" "${TWICE[rust]}"
compare "repeated-header counts" "$(echo "${COUNTS[python]}" | tr '\n' ';')" "$(echo "${COUNTS[rust]}" | tr '\n' ';')"
compare "store held 0.4 s" "${HELD[python]}" "${HELD[rust]}"
compare "store held 2.5 s" "${PAST[python]}" "${PAST[rust]}"
compare "slow-store counts" "$(echo "${SLOWCOUNTS[python]}" | tr '\n' ';')" "$(echo "${SLOWCOUNTS[rust]}" | tr '\n' ';')"
compare "sign-in" "${SIGNIN[python]}" "${SIGNIN[rust]}"
compare "sign-in counts" "$(echo "${SIGNCOUNTS[python]}" | tr '\n' ';')" "$(echo "${SIGNCOUNTS[rust]}" | tr '\n' ';')"
compare "sign-in, store held 2.5 s" "${SIGNPAST[python]}" "${SIGNPAST[rust]}"
compare "sign-in, store held 0.4 s" "${SIGNHELD[python]}" "${SIGNHELD[rust]}"
case "${SIGNPAST[rust]}" in "503 "*"503 "*) ;; *) echo "a sign-in did not fail closed when the store failed"; bad=1 ;; esac
case "${SIGNIN[rust]}" in *429*) ;; *) echo "no sign-in was over its limit"; bad=1 ;; esac
case "${PAST[rust]}" in *slow*|*429*) echo "the store held past its timeouts did not fail open in time"; bad=1 ;; esac
case "${HELD[rust]}" in *429*) ;; *) echo "the store held under its timeouts counted nothing"; bad=1 ;; esac
[ $bad = 0 ] && echo "SAME" || { echo "DIFFERENT"; exit 1; }
