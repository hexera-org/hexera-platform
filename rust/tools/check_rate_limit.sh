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
#     before either side holds a connection), every request fails open (served, nothing counted) within 2 s, on both.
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
PATHS=(/api/v1/client-config /api/v1/no-such-route /api/v1/organization/meshing-standard /api/v1/projects /api/v1/credits \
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

counts() {  # every rate-limit key and its count, the window cut off (sorted)
  "${REDIS[@]}" --scan --pattern '*rl:*' | while read -r k; do
    echo "${k%:*} $("${REDIS[@]}" GET "$k" </dev/null)"
  done | sort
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
finish() { stop; [ -n "$PROXY" ] && { kill -- "-$PROXY" 2>/dev/null || true; wait "$PROXY" 2>/dev/null || true; }; rm -f "$MERGED" "${SLOWENV:-}"; }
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

declare -A SEQ TWICE COUNTS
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
declare -A HELD PAST SLOWCOUNTS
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
  # (a request takes up to 3 s here, a connection per request on the Rust side: the ten need half a minute)
  same_minute_start 15
  echo 0.4 > "$DELAY"
  HELD[$side]="$(slow $port held@example.com)"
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
case "${PAST[rust]}" in *slow*|*429*) echo "the store held past its timeouts did not fail open in time"; bad=1 ;; esac
case "${HELD[rust]}" in *429*) ;; *) echo "the store held under its timeouts counted nothing"; bad=1 ;; esac
[ $bad = 0 ] && echo "SAME" || { echo "DIFFERENT"; exit 1; }
