#!/usr/bin/env bash
# A `rediss://` REDIS_URL (rust/app/src/redis_client.rs: rustls, the URL read as redis-py 5.2.1's `parse_url` and
# kombu's reading read it): local Redis servers serving only TLS (the stack's own redis image, `--tls-port`,
# certificates from a made-up CA), the Python API alone and the Rust front door each pointed at the same URL. Per
# phase, compared: a ticket issued by each (`POST /api/v1/ws/ticket`: status, body with the ticket blanked, the key
# stored in the TLS Redis, in the URL's db), `GET /api/v1/organization`, the rate-limit counts each side added there,
# and the job socket opened with the ticket (Rust reads the ticket back over TLS).
#
# Every phase also compares the clients themselves: redis-py's blocking and asyncio clients and kombu's broker
# connection (celery_app's transport options) against rust/app's three profiles (the ignored test
# `redis_client::tests::live_clients`), each connecting to the URL and writing a key, or refused. A refused phase stops
# there: the Python API's /readyz fails without its Redis, so the front door (which waits for it) does not start, as a
# Python deployment would not be ready.
#
# Phases (each must agree client by client; in `ok` ones redis-py's clients connect, in `refused` ones they are refused;
# kombu's connection goes its own way, e.g. a rediss URL with no `ssl_*` key connects without checking the certificate):
#   good             `?ssl_cert_reqs=required`, the CA trusted through SSL_CERT_FILE (OpenSSL and rustls-native-certs
#                    both read it)                                                                            ok
#   wrong-host       the same, a certificate naming another host: redis-py does not check the host by default  ok
#   host-checked     the same with `&ssl_check_hostname=true`                                                  refused
#   untrusted        `?ssl_cert_reqs=required`, a CA nobody trusts                                             refused
#   cert-reqs-none   `?ssl_cert_reqs=none`, a CA nobody trusts                                                 ok
#   ca-certs-db      `/3?ssl_cert_reqs=required&ssl_ca_certs=<ca>`, no SSL_CERT_FILE (the ticket in db 3)       ok
#   query-db         `/?...&db=5`: kombu refuses a `db` query key, so the front door hands every request to
#                    Python (the clients still compared)                                                        ok
#   no-cert-reqs     `rediss://.../0` alone: Celery's result backend refuses it, so the front door hands every
#                    request to Python                                                                          ok
#   client-cert      a server demanding a client certificate and a password: `rediss://:<pw>@.../2?ssl_cert_reqs=
#                    required&ssl_ca_certs=..&ssl_certfile=..&ssl_keyfile=..`, the password percent-encoded      ok
#   no-client-cert   the same server without the client certificate                                            refused
# Needs docker, the recording stack's redis image and rust/app built.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PY_PORT="${PY_PORT:-18120}" RS_PORT="${RS_PORT:-18220}" TLS_PORT="${TLS_PORT:-16390}" WRONG_PORT="${WRONG_PORT:-16391}"
CERT_PORT="${CERT_PORT:-16392}"
PASSWORD='s3cret%/x' PASSWORD_Q='s3cret%25%2Fx'
IMAGE="$(docker inspect hexera-record-redis-1 --format '{{.Image}}')"
TLS="$(mktemp -d -p "$LOGS" redis-tls.XXXX)"
NAME="od-redis-tls-$$"
GROUPS_=()
stop_servers() { for g in "${GROUPS_[@]}"; do pkill -TERM -s "$g" 2>/dev/null || true; done; sleep 2
                 for g in "${GROUPS_[@]}"; do pkill -KILL -s "$g" 2>/dev/null || true; done; GROUPS_=(); }
trap 'stop_servers; docker rm -f "$NAME-a" "$NAME-b" "$NAME-c" >/dev/null 2>&1 || true; rm -rf "$TLS"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
trap 'exit 143' TERM INT HUP
wait_ready() { for _ in $(seq 1 120); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; echo "not ready: $1" >&2; return 1; }

# the made-up CA; server certificates for 127.0.0.1/localhost and for another host; a client certificate
cd "$TLS"
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -days 2 -subj "/CN=check CA" 2>/dev/null
for which in good:"IP:127.0.0.1,DNS:localhost":serverAuth wrong:"DNS:wrong.example":serverAuth client:"DNS:client.example":clientAuth; do
  n="${which%%:*}" use="${which##*:}" san="${which#*:}"; san="${san%:*}"
  openssl req -newkey rsa:2048 -nodes -keyout "$n.key" -out "$n.csr" -subj "/CN=redis-$n" 2>/dev/null
  printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=%s\n' "$san" "$use" > "$n.ext"
  openssl x509 -req -in "$n.csr" -CA ca.crt -CAkey ca.key -CAcreateserial -out "$n.crt" -days 2 -extfile "$n.ext" 2>/dev/null
done
chmod 644 ./*.key ./*.crt
chmod 755 "$TLS"  # (the redis image runs as its own user: it must read the mount)
docker run -d --rm --name "$NAME-a" --memory 128m -p "127.0.0.1:$TLS_PORT:6390" -v "$TLS:/tls:ro" "$IMAGE" \
  redis-server --port 0 --tls-port 6390 --tls-cert-file /tls/good.crt --tls-key-file /tls/good.key \
  --tls-ca-cert-file /tls/ca.crt --tls-auth-clients no --save '' >/dev/null
docker run -d --rm --name "$NAME-b" --memory 128m -p "127.0.0.1:$WRONG_PORT:6390" -v "$TLS:/tls:ro" "$IMAGE" \
  redis-server --port 0 --tls-port 6390 --tls-cert-file /tls/wrong.crt --tls-key-file /tls/wrong.key \
  --tls-ca-cert-file /tls/ca.crt --tls-auth-clients no --save '' >/dev/null
docker run -d --rm --name "$NAME-c" --memory 128m -p "127.0.0.1:$CERT_PORT:6390" -v "$TLS:/tls:ro" "$IMAGE" \
  redis-server --port 0 --tls-port 6390 --tls-cert-file /tls/good.crt --tls-key-file /tls/good.key \
  --tls-ca-cert-file /tls/ca.crt --tls-auth-clients yes --requirepass "$PASSWORD" --save '' >/dev/null
for port in $TLS_PORT $WRONG_PORT $CERT_PORT; do
  for _ in $(seq 1 30); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null && break; sleep 1; done
  (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || { echo "the TLS redis on $port did not start" >&2; docker logs "$NAME-a" 2>&1 | tail -3; exit 1; }
done
cd "$ROOT"
"$ROOT/rust/tools/db_reset.sh"

# one phase: both servers with this REDIS_URL (and SSL_CERT_FILE when given), the driver, both stopped after.
# $4 expect (ok|refused); $5.. the checker's own connection: port db [password] [client cert]
phase() {
  local url="$1" certs="$2" mode="$3" expect="$4" qport="$5" qdb="$6" qpass="${7:-}" qcert="${8:-}" env py rs
  py="$(set -a; . "$ENV_FILE"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
        REDIS_URL="$url" "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/check_redis_clients.py" 2>&1)" || true
  rs="$(cd "$ROOT/rust/app"; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
        REDIS_URL="$url" CAP_MEM=3G CARGO_BUILD_JOBS=2 "$ROOT/rust/capped.sh" cargo test -q --offline --bin run_api \
          redis_client::tests::live_clients -- --ignored --nocapture 2>&1)" || true
  py="$(grep '^LIVE' <<<"$py" | sed 's/ (.*//')" rs="$(grep '^LIVE' <<<"$rs" | sed 's/ (.*//')"
  if [ "$py" = "$rs" ] && [ "$(grep -cE "^LIVE (sync|async) $expect\$" <<<"$rs")" = 2 ]; then
    echo "$mode clients: agree ($(tr '\n' ' ' <<<"$rs"))"
  else
    echo "$mode clients: DIFFER"; echo "  python: $(tr '\n' ' ' <<<"$py")"; echo "  rust:   $(tr '\n' ' ' <<<"$rs")"; return 1
  fi
  [ "$expect" = refused ] && return 0
  env="$(mktemp -p "$LOGS" redis-tls-env.XXXX)"
  # (quoted: the env file is sourced, and a query's '&' would end the assignment there)
  { grep -v '^REDIS_URL=' "$ENV_FILE"; echo "REDIS_URL='$url'"; } > "$env"
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
   HEXERA_RECORD_ENV="$env" exec setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT") >"$LOGS/rtls-python-$mode.log" 2>&1 & GROUPS_+=($!)
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
   HEXERA_RECORD_ENV="$env" PORT="$RS_PORT" exec setsid "$ROOT/rust/app/target/debug/run_api") >"$LOGS/rtls-rust-$mode.log" 2>&1 & GROUPS_+=($!)
  wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
  local rc=0
  (set -a; . "$env"; set +a
   MODE="$mode" EXPECT="$expect" PY_PORT="$PY_PORT" RS_PORT="$RS_PORT" CA="$TLS/ca.crt" Q_PORT="$qport" Q_DB="$qdb" \
   Q_PASS="$qpass" Q_CERT="$qcert" "$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, json, os, re, sys, urllib.error, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import redis
import websockets

e = os.environ
PY, RS, MODE, EXPECT = int(e["PY_PORT"]), int(e["RS_PORT"]), e["MODE"], e["EXPECT"]
J1, U = "0a10b000-0000-4000-8000-000000000001", {"X-User-Id": "recorder-user"}
# the checker's own view of the TLS Redis, verified against the made-up CA (the host not checked)
Q = redis.Redis(host="127.0.0.1", port=int(e["Q_PORT"]), db=int(e["Q_DB"]), password=e["Q_PASS"] or None, ssl=True,
                ssl_ca_certs=e["CA"], ssl_check_hostname=False,
                ssl_certfile=e["Q_CERT"] + ".crt" if e["Q_CERT"] else None,
                ssl_keyfile=e["Q_CERT"] + ".key" if e["Q_CERT"] else None)
P = e.get("REDIS_KEY_PREFIX", "")


def http(port, method, path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method,
                                 headers={**U, **({"Content-Type": "application/json"} if body else {})})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.headers.get("content-type"), res.read()


def side(port):
    before = set(Q.keys(f"{P}wsticket:*"))
    rl = {k: int(Q.get(k)) for k in Q.keys(f"{P}rl:*")}
    st, ct, body = http(port, "POST", "/api/v1/ws/ticket", json.dumps({"job_id": J1}).encode())
    stored = sorted(set(Q.keys(f"{P}wsticket:*")) - before)
    ticket = json.loads(body).get("ticket", "") if st == 200 else ""
    org = http(port, "GET", "/api/v1/organization")[0]
    added = {k.decode().rsplit(":", 1)[0]: int(Q.get(k)) - rl.get(k, 0) for k in Q.keys(f"{P}rl:*") if int(Q.get(k)) != rl.get(k, 0)}
    frames = None
    if ticket:
        async def run():
            async with websockets.connect(f"ws://127.0.0.1:{port}/api/v1/ws/{J1}/stream?ticket={ticket}") as ws:
                got = []
                try:
                    while True:
                        got.append(re.sub(r'"ts": ?"[^"]*"', '"ts":"[..]"', await asyncio.wait_for(ws.recv(), 5)))
                except websockets.ConnectionClosed as c:
                    return got, c.rcvd.code if c.rcvd else None
        frames = asyncio.run(run())
    return (st, ct, re.sub(rb'"ticket":"[^"]*"', b'"ticket":"[..]"', body), len(stored), org, dict(sorted(added.items())), frames)


a, b = side(PY), side(RS)
print(f"{MODE}: python {a}\n{' ' * len(MODE)}  rust   {b}")
if EXPECT == "ok":
    ok = a == b and a[0] == 200 and a[3] == 1 and bool(a[6]) and a[6][1] == 1000
else:
    ok = a == b and a[3] == 0
print(f"{MODE} ({EXPECT}): {'agree' if ok else 'DIFFER'} (3 requests a side)")
sys.exit(0 if ok else 1)
EOF
  ) || rc=$?
  if grep -q "REDIS_URL is handed to Python" "$LOGS/rtls-rust-$mode.log"; then
    echo "$mode: the front door hands every request to Python ($(grep -o 'handed to Python: [^;]*' "$LOGS/rtls-rust-$mode.log" | head -1))"
  else
    echo "$mode: the front door answers with its own Redis client"
  fi
  stop_servers
  rm -f "$env"
  return $rc
}

bad=0
CA="$TLS/ca.crt"
R=ssl_cert_reqs=required
phase "rediss://127.0.0.1:$TLS_PORT/0?$R" "$CA" good ok $TLS_PORT 0 || bad=1
phase "rediss://127.0.0.1:$WRONG_PORT/0?$R" "$CA" wrong-host ok $WRONG_PORT 0 || bad=1
phase "rediss://127.0.0.1:$WRONG_PORT/0?$R&ssl_check_hostname=true" "$CA" host-checked refused $WRONG_PORT 0 || bad=1
phase "rediss://127.0.0.1:$TLS_PORT/0?$R" "" untrusted refused $TLS_PORT 0 || bad=1
phase "rediss://127.0.0.1:$TLS_PORT/0?ssl_cert_reqs=none" "" cert-reqs-none ok $TLS_PORT 0 || bad=1
phase "rediss://127.0.0.1:$TLS_PORT/3?$R&ssl_ca_certs=$CA" "" ca-certs-db ok $TLS_PORT 3 || bad=1
phase "rediss://127.0.0.1:$TLS_PORT/?$R&ssl_ca_certs=$CA&db=5" "" query-db ok $TLS_PORT 5 || bad=1
phase "rediss://127.0.0.1:$TLS_PORT/0" "$CA" no-cert-reqs ok $TLS_PORT 0 || bad=1
phase "rediss://:$PASSWORD_Q@127.0.0.1:$CERT_PORT/2?$R&ssl_ca_certs=$CA&ssl_certfile=$TLS/client.crt&ssl_keyfile=$TLS/client.key" \
  "" client-cert ok $CERT_PORT 2 "$PASSWORD" "$TLS/client" || bad=1
phase "rediss://:$PASSWORD_Q@127.0.0.1:$CERT_PORT/2?$R&ssl_ca_certs=$CA" "" no-client-cert refused $CERT_PORT 2 "$PASSWORD" "$TLS/client" || bad=1
[ $bad = 0 ] && echo "SAME (10 phases)" || { echo "DIFFERENT"; exit 1; }
