#!/usr/bin/env bash
# The Redis pool (rust/app/src/redis_client.rs against redis-py's ConnectionPool), measured on the Python API alone and
# then on the Rust front door, each serving the same rate-limited requests (GET /api/v1/client-config and
# /api/v1/credits, answered in Rust and counted by the limiter's `async_client(socket_connect_timeout=1,
# socket_timeout=1)` pool):
#   - reuse: 30 requests in a row after one warm request; the store's `total_connections_received` must grow by at most
#     2 on each side (one pooled connection reused; a client connecting per request opens 30);
#   - a store that drops idle connections: `CLIENT KILL TYPE normal` before each of 8 requests; each request must still
#     be counted (redis-py's `get_connection` sees the closed socket and connects again; so must Rust);
#   - a store that drops a connection mid-command: a proxy that closes the connection when it receives an INCR, armed
#     before requests 2 and 4 of 6: those two are served uncounted (the limiter fails open) and the next request is
#     counted on a new connection, on both sides.
# Compared: each phase's statuses and every rate-limit key's count (window cut off). Needs the recording stack up.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
TMP="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PY_PORT="${PY_PORT:-18130}" RS_PORT="${RS_PORT:-18230}" PROXY_PORT="${PROXY_PORT:-16397}"
MERGED="$(mktemp -p "$TMP" pool-env.XXXX)"
{ cat "$ENV_FILE"; printf '\nRATE_LIMIT_PER_MINUTE=1000\nRATE_LIMIT_ADDRESS_CEILING_PER_MINUTE=10000\nRATE_LIMIT_GLOBAL_PER_MINUTE=100000\n'; } > "$MERGED"
export HEXERA_RECORD_ENV="$MERGED" HEXERA_RECORD_LIMITS=0
set -a; . "$MERGED"; set +a
REDIS=(docker exec hexera-record-redis-1 redis-cli)

for port in $PY_PORT $RS_PORT $PROXY_PORT; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
same_minute_start() { while [ "$(date +%S)" -gt "${1:-35}" ]; do sleep 1; done; }  # leave room inside one window
received() { "${REDIS[@]}" INFO stats | tr -d '\r' | awk -F: '$1 == "total_connections_received" { print $2 }'; }
counts() {  # every rate-limit key and its count, the window cut off (sorted)
  "${REDIS[@]}" --scan --pattern '*rl:*' | while read -r k; do
    echo "${k%:*} $("${REDIS[@]}" GET "$k" </dev/null)"
  done | sort | tr '\n' ';'
}
ask() {  # $1 port $2 caller $3 path -> the status
  curl -s -o /dev/null -w '%{http_code}' -H "X-User-Id: $2" "http://127.0.0.1:$1$3"
}

SERVER="" PROXY=""
stop() { [ -n "$SERVER" ] && { kill -- "-$SERVER" 2>/dev/null || true; wait "$SERVER" 2>/dev/null || true; }; SERVER=""; }
finish() { stop; [ -n "$PROXY" ] && { kill -- "-$PROXY" 2>/dev/null || true; wait "$PROXY" 2>/dev/null || true; }
           rm -f "$MERGED" "${DROPENV:-}" "${ARM:-}"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true; }
trap finish EXIT
trap 'exit 143' TERM INT HUP
start() {  # $1 python|rust $2 port $3 env file: one server under its own process group
  if [ "$1" = python ]; then
    (export HEXERA_RECORD_ENV="$3"; set -a; . "$3"; set +a; exec setsid "$ROOT/rust/tools/run_api.sh" "$2") \
      >"$TMP/pool-$1.log" 2>&1 & SERVER=$!
  else
    (export HEXERA_RECORD_ENV="$3"; set -a; . "$3"; set +a; PORT="$2" exec setsid "$ROOT/rust/app/target/debug/run_api") \
      >"$TMP/pool-$1.log" 2>&1 & SERVER=$!
  fi
  wait_ready "$2" || { echo "the $1 server did not start (log: $TMP/pool-$1.log)" >&2; exit 2; }
}

# the proxy that drops a connection mid-command: armed (the file holds 1), it closes the connection carrying the next
# INCR without forwarding it, and disarms
ARM="$TMP/pool-arm.$$"
echo 0 > "$ARM"
read -r RHOST RPORT RDB < <("$ROOT/.venv/bin/python" -I -c '
import sys, urllib.parse
u = urllib.parse.urlparse(sys.argv[1]); print(u.hostname or "localhost", u.port or 6379, (u.path or "/0").strip("/") or 0)' \
  "${REDIS_URL:-redis://localhost:6379/0}")
setsid "$ROOT/.venv/bin/python" -I -c '
import asyncio, sys
host, port, arm, listen = sys.argv[1], int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
async def pipe(reader, writer, upstream, other):
    try:
        while data := await reader.read(65536):
            if upstream and b"INCR" in data.upper() and open(arm).read().strip() == "1":
                open(arm, "w").write("0")
                other.close()
                break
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
    await asyncio.gather(pipe(cr, sw, True, cw), pipe(sr, cw, False, None))
async def main():
    server = await asyncio.start_server(client, "127.0.0.1", listen)
    async with server:
        await server.serve_forever()
asyncio.run(main())' "$RHOST" "$RPORT" "$ARM" "$PROXY_PORT" >"$TMP/pool-proxy.log" 2>&1 & PROXY=$!
DROPENV="$(mktemp -p "$TMP" pool-drop-env.XXXX)"
{ grep -v '^REDIS_URL=' "$MERGED"; echo "REDIS_URL=redis://127.0.0.1:$PROXY_PORT/$RDB"; } > "$DROPENV"

declare -A GROWN KILLED KCOUNTS DROPPED DCOUNTS
for side in python rust; do
  port=$([ $side = python ] && echo $PY_PORT || echo $RS_PORT)
  "$ROOT/rust/tools/db_reset.sh"
  start $side $port "$MERGED"
  same_minute_start
  ask $port warm@example.com /api/v1/client-config >/dev/null
  before="$(received)"
  for i in $(seq 1 15); do
    ask $port reuse@example.com /api/v1/client-config >/dev/null
    ask $port reuse@example.com /api/v1/credits >/dev/null
  done
  GROWN[$side]=$(( $(received) - before ))
  out=""
  for i in $(seq 1 8); do
    "${REDIS[@]}" CLIENT KILL TYPE normal >/dev/null
    out+="$(ask $port killed@example.com /api/v1/client-config) "
  done
  KILLED[$side]="$out"
  KCOUNTS[$side]="$(counts)"
  stop

  "$ROOT/rust/tools/db_reset.sh"
  start $side $port "$DROPENV"
  same_minute_start
  out=""
  for i in 1 2 3 4 5 6; do
    case $i in 2|4) echo 1 > "$ARM" ;; esac
    out+="$(ask $port dropped@example.com /api/v1/client-config) "
  done
  echo 0 > "$ARM"
  DROPPED[$side]="$out"
  DCOUNTS[$side]="$(counts)"
  stop
done

bad=0
compare() {  # $1 label $2 python $3 rust
  if [ "$2" = "$3" ]; then echo "SAME $1: $3"; else echo "DIFFERENT $1"; echo "  python: $2"; echo "  rust:   $3"; bad=1; fi
}
echo "connections opened over 30 requests: python ${GROWN[python]}, rust ${GROWN[rust]}"
for side in python rust; do
  [ "${GROWN[$side]}" -le 2 ] || { echo "the $side side opened ${GROWN[$side]} connections for 30 requests"; bad=1; }
done
compare "statuses, a connection killed before each request" "${KILLED[python]}" "${KILLED[rust]}"
compare "counts after the reuse and the kills" "${KCOUNTS[python]}" "${KCOUNTS[rust]}"
compare "statuses, a connection dropped mid-INCR before requests 2 and 4" "${DROPPED[python]}" "${DROPPED[rust]}"
compare "counts after the mid-command drops" "${DCOUNTS[python]}" "${DCOUNTS[rust]}"
case "${KCOUNTS[rust]}" in *"user:killed@example.com 8;"*) ;; *) echo "a request after a killed connection went uncounted"; bad=1 ;; esac
case "${DCOUNTS[rust]}" in *"user:dropped@example.com 4;"*) ;; *) echo "the drops did not leave exactly the four other requests counted"; bad=1 ;; esac
[ $bad = 0 ] && echo "SAME" || { echo "DIFFERENT"; exit 1; }
