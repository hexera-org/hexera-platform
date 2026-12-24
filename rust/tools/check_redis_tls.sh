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
#
# Pen test B-08's settings (main 43336a2fc: REDIS_PASSWORD, REDIS_TLS, REDIS_TLS_CA_CERT_FILE, REDIS_TLS_CHECK_HOSTNAME,
# composed by settings/redis_connection.py), each phase's four clients compared one by one (`sync`, `async`, `broker`,
# and `backend`, Celery's result backend built), the API compared too where the Python API can be ready (its readiness
# probe dials with `async_client`). `s a b k` below = sync, async, broker, backend; + ok, - refused:
#   pw-env           a plain server with requirepass, REDIS_PASSWORD (every reserved character, a space, an é),
#                    REDIS_URL without credentials                                                   + + + +  API
#   pw-env-strip     the same password with spaces and a tab around it (providers.py strips it)       + + + +  API
#   pw-url-own       REDIS_URL with its own (right) credentials and a wrong REDIS_PASSWORD: the URL's kept
#                                                                                                    + + + +  API
#   pw-wrong         a wrong REDIS_PASSWORD                                                          - - - +
#   pw-missing       no REDIS_PASSWORD on the requirepass server                                     - - - +
#   tls-env          REDIS_TLS, REDIS_TLS_CA_CERT_FILE, `redis://` turned `rediss://`: redis-py's asyncio
#                    client raises AttributeError on the VerifyMode keyword argument (RedisSSLContext)  + - + +
#   tls-env-url-reqs the same with `?ssl_cert_reqs=required` in REDIS_URL (the URL's str wins, so asyncio
#                    connects; kombu takes the URL's ssl keys whole, so no CA file and no trust)     + + - +  API
#   tls-env-host     the wrong-host server, REDIS_TLS_CHECK_HOSTNAME=true                            - - - +
#   tls-env-nohost   the wrong-host server, REDIS_TLS_CHECK_HOSTNAME=false                           + - + +
#   tls-env-other-ca a server whose certificate another CA signed                                    - - - +
#   tls-env-roots    the same, that other CA trusted through SSL_CERT_FILE: the CA file is added to the
#                    platform's roots (create_default_context, then load_verify_locations)           + - + +
#   tls-env-pw       a TLS server with requirepass, REDIS_TLS + CA + REDIS_PASSWORD                  + - + +
#   tls-env-pw-url   the same, REDIS_URL `?ssl_cert_reqs=required&ssl_ca_certs=<ca>`                 + + + +  API
#   tls-env-ca-gone  REDIS_TLS_CA_CERT_FILE names no file                                            - - - +
#   tls-env-bad-reqs REDIS_URL `?ssl_cert_reqs=bogus` with REDIS_TLS (redis-py and Celery raise)     - - - -
#   bad-bool         REDIS_TLS=maybe (bool_env's ConfigurationError at import)                       - - - -
# And startup: REDIS_TLS without REDIS_TLS_CA_CERT_FILE (runtime/startup.py's ConfigurationError), REDIS_TLS=maybe
# and REDIS_TLS_CHECK_HOSTNAME=sometimes: the Python API alone exits without listening, and so does the front door
# (original.rs: the Python child exited), checked for both.
# Needs docker, the recording stack's redis image and rust/app built.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PY_PORT="${PY_PORT:-18120}" RS_PORT="${RS_PORT:-18220}" TLS_PORT="${TLS_PORT:-16390}" WRONG_PORT="${WRONG_PORT:-16391}"
CERT_PORT="${CERT_PORT:-16392}" PW_PORT="${PW_PORT:-16393}" TLSPW_PORT="${TLSPW_PORT:-16394}"
OTHER_PORT="${OTHER_PORT:-16395}"
PASSWORD='s3cret%/x' PASSWORD_Q='s3cret%25%2Fx'
PW2='p@ss:w/rd?#[]%+ &=é' PW2_Q='p%40ss%3Aw%2Frd%3F%23%5B%5D%25%2B%20%26%3D%C3%A9'
IMAGE="$(docker inspect hexera-record-redis-1 --format '{{.Image}}')"
TLS="$(mktemp -d -p "$LOGS" redis-tls.XXXX)"
NAME="od-redis-tls-$$"
GROUPS_=()
stop_servers() { for g in "${GROUPS_[@]}"; do pkill -TERM -s "$g" 2>/dev/null || true; done; sleep 2
                 for g in "${GROUPS_[@]}"; do pkill -KILL -s "$g" 2>/dev/null || true; done; GROUPS_=(); }
trap 'stop_servers; docker rm -f "$NAME-a" "$NAME-b" "$NAME-c" "$NAME-d" "$NAME-e" "$NAME-f" >/dev/null 2>&1 || true; rm -rf "$TLS"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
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
# another CA, and a server certificate for 127.0.0.1 it signed (the first CA did not)
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca2.key -out ca2.crt -days 2 -subj "/CN=other CA" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -keyout other.key -out other.csr -subj "/CN=redis-other" 2>/dev/null
sed 's/^extendedKeyUsage=.*/extendedKeyUsage=serverAuth/' good.ext > other.ext
openssl x509 -req -in other.csr -CA ca2.crt -CAkey ca2.key -CAcreateserial -out other.crt -days 2 -extfile other.ext 2>/dev/null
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
docker run -d --rm --name "$NAME-d" --memory 128m -p "127.0.0.1:$PW_PORT:6379" "$IMAGE" \
  redis-server --requirepass "$PW2" --save '' >/dev/null
docker run -d --rm --name "$NAME-e" --memory 128m -p "127.0.0.1:$TLSPW_PORT:6390" -v "$TLS:/tls:ro" "$IMAGE" \
  redis-server --port 0 --tls-port 6390 --tls-cert-file /tls/good.crt --tls-key-file /tls/good.key \
  --tls-ca-cert-file /tls/ca.crt --tls-auth-clients no --requirepass "$PW2" --save '' >/dev/null
docker run -d --rm --name "$NAME-f" --memory 128m -p "127.0.0.1:$OTHER_PORT:6390" -v "$TLS:/tls:ro" "$IMAGE" \
  redis-server --port 0 --tls-port 6390 --tls-cert-file /tls/other.crt --tls-key-file /tls/other.key \
  --tls-ca-cert-file /tls/ca2.crt --tls-auth-clients no --save '' >/dev/null
for port in $TLS_PORT $WRONG_PORT $CERT_PORT $PW_PORT $TLSPW_PORT $OTHER_PORT; do
  for _ in $(seq 1 30); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null && break; sleep 1; done
  (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || { echo "the TLS redis on $port did not start" >&2; docker logs "$NAME-a" 2>&1 | tail -3; exit 1; }
done
cd "$ROOT"
"$ROOT/rust/tools/db_reset.sh"

# The phase's env file: the stack's, REDIS_URL and the B-08 settings replaced (PHASE_ENV: NAME=VALUE words; %q-quoted,
# as the file is sourced and a query's '&' or a password's space would end an assignment).
phase_env() {  # $1 url -> the file's path
  local env kv
  env="$(mktemp -p "$LOGS" redis-tls-env.XXXX)"
  { grep -vE '^REDIS_(URL|PASSWORD|TLS|TLS_CA_CERT_FILE|TLS_CHECK_HOSTNAME)=' "$ENV_FILE"; printf 'REDIS_URL=%q\n' "$1"
    for kv in "${PHASE_ENV[@]}"; do printf '%s=%q\n' "${kv%%=*}" "${kv#*=}"; done; } > "$env"
  echo "$env"
}

# one phase: the four clients on each side under this phase's settings (and SSL_CERT_FILE when given); then, where the
# Python API can be ready, both servers, the driver, both stopped after.
# $4 expect: ok | refused (sync and async) or the four outcomes, e.g. "sync=ok async=refused broker=ok backend=ok";
# $5.. the checker's own connection: port db [password] [client cert]
PHASE_ENV=()
phase() {
  local url="$1" certs="$2" mode="$3" expect="$4" qport="$5" qdb="$6" qpass="${7:-}" qcert="${8:-}" env py rs want
  env="$(phase_env "$url")"
  py="$(set -a; . "$env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
        "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/check_redis_clients.py" 2>&1)" || true
  rs="$(cd "$ROOT/rust/app"; set -a; . "$env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
        CAP_MEM=3G CARGO_BUILD_JOBS=2 "$ROOT/rust/capped.sh" cargo test -q --offline --bin run_api \
          redis_client::tests::live_clients -- --ignored --nocapture 2>&1)" || true
  py="$(grep '^LIVE' <<<"$py" | sed 's/ (.*//')" rs="$(grep '^LIVE' <<<"$rs" | sed 's/ (.*//')"
  case "$expect" in
    ok|refused) want="$(grep -cE "^LIVE (sync|async) $expect\$" <<<"$rs")"; [ "$want" = 2 ] && want=yes ;;
    *) want=no; [ "$(tr '\n' ' ' <<<"$rs" | sed 's/LIVE \([a-z]*\) /\1=/g; s/ $//')" = "$expect" ] && want=yes ;;
  esac
  if [ "$py" = "$rs" ] && [ "$want" = yes ]; then
    echo "$mode clients: agree ($(tr '\n' ' ' <<<"$rs"))"
  else
    echo "$mode clients: DIFFER (expected $expect)"; echo "  python: $(tr '\n' ' ' <<<"$py")"; echo "  rust:   $(tr '\n' ' ' <<<"$rs")"
    rm -f "$env"; return 1
  fi
  # the Python API is ready only when its readiness probe's async_client connects
  if ! grep -qx "LIVE async ok" <<<"$rs" || ! grep -qx "LIVE sync ok" <<<"$rs"; then rm -f "$env"; return 0; fi
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
   HEXERA_RECORD_ENV="$env" exec setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT") >"$LOGS/rtls-python-$mode.log" 2>&1 & GROUPS_+=($!)
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
   HEXERA_RECORD_ENV="$env" PORT="$RS_PORT" exec setsid "$ROOT/rust/app/target/debug/run_api") >"$LOGS/rtls-rust-$mode.log" 2>&1 & GROUPS_+=($!)
  wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
  local rc=0
  (set -a; . "$env"; set +a
   MODE="$mode" EXPECT=ok PY_PORT="$PY_PORT" RS_PORT="$RS_PORT" CA="$TLS/ca.crt" Q_PORT="$qport" Q_DB="$qdb" \
   Q_PASS="$qpass" Q_CERT="$qcert" Q_PLAIN="${Q_PLAIN:-}" "$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, json, os, re, sys, urllib.error, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import redis
import websockets

e = os.environ
PY, RS, MODE, EXPECT = int(e["PY_PORT"]), int(e["RS_PORT"]), e["MODE"], e["EXPECT"]
J1, U = "0a10b000-0000-4000-8000-000000000001", {"X-User-Id": "recorder-user"}
# the checker's own view of the phase's Redis: TLS verified against the made-up CA (the host not checked), or plain
TLS = {} if e["Q_PLAIN"] else dict(ssl=True, ssl_ca_certs=e["CA"], ssl_check_hostname=False,
                                   ssl_certfile=e["Q_CERT"] + ".crt" if e["Q_CERT"] else None,
                                   ssl_keyfile=e["Q_CERT"] + ".key" if e["Q_CERT"] else None)
Q = redis.Redis(host="127.0.0.1", port=int(e["Q_PORT"]), db=int(e["Q_DB"]), password=e["Q_PASS"] or None, **TLS)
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

# Pen test B-08's settings
OK4="sync=ok async=ok broker=ok backend=ok" NOASYNC="sync=ok async=refused broker=ok backend=ok"
NONE3="sync=refused async=refused broker=refused backend=ok" NONE4="sync=refused async=refused broker=refused backend=refused"
P="redis://127.0.0.1:$PW_PORT" T="redis://127.0.0.1:$TLS_PORT" TP="redis://127.0.0.1:$TLSPW_PORT"
Q_PLAIN=1
PHASE_ENV=("REDIS_PASSWORD=$PW2"); phase "$P/1" "" pw-env "$OK4" $PW_PORT 1 "$PW2" || bad=1
PHASE_ENV=("REDIS_PASSWORD=  $PW2	"); phase "$P/1" "" pw-env-strip "$OK4" $PW_PORT 1 "$PW2" || bad=1
PHASE_ENV=("REDIS_PASSWORD=wrong"); phase "redis://:$PW2_Q@127.0.0.1:$PW_PORT/4" "" pw-url-own "$OK4" $PW_PORT 4 "$PW2" || bad=1
PHASE_ENV=("REDIS_PASSWORD=wrong"); phase "$P/1" "" pw-wrong "$NONE3" $PW_PORT 1 "$PW2" || bad=1
PHASE_ENV=(); phase "$P/1" "" pw-missing "$NONE3" $PW_PORT 1 "$PW2" || bad=1
Q_PLAIN=
TLSE=("REDIS_TLS=true" "REDIS_TLS_CA_CERT_FILE=$CA")
PHASE_ENV=("${TLSE[@]}"); phase "$T/0" "" tls-env "$NOASYNC" $TLS_PORT 0 || bad=1
PHASE_ENV=("${TLSE[@]}"); phase "$T/6?$R" "" tls-env-url-reqs "sync=ok async=ok broker=refused backend=ok" $TLS_PORT 6 || bad=1
PHASE_ENV=("${TLSE[@]}" "REDIS_TLS_CHECK_HOSTNAME=true"); phase "redis://127.0.0.1:$WRONG_PORT/0" "" tls-env-host "$NONE3" $WRONG_PORT 0 || bad=1
PHASE_ENV=("${TLSE[@]}" "REDIS_TLS_CHECK_HOSTNAME=false"); phase "redis://127.0.0.1:$WRONG_PORT/0" "" tls-env-nohost "$NOASYNC" $WRONG_PORT 0 || bad=1
PHASE_ENV=("${TLSE[@]}"); phase "redis://127.0.0.1:$OTHER_PORT/0" "" tls-env-other-ca "$NONE3" $OTHER_PORT 0 || bad=1
PHASE_ENV=("${TLSE[@]}"); phase "redis://127.0.0.1:$OTHER_PORT/0" "$TLS/ca2.crt" tls-env-roots "$NOASYNC" $OTHER_PORT 0 || bad=1
PHASE_ENV=("${TLSE[@]}" "REDIS_PASSWORD=$PW2"); phase "$TP/3" "" tls-env-pw "$NOASYNC" $TLSPW_PORT 3 "$PW2" || bad=1
PHASE_ENV=("${TLSE[@]}" "REDIS_PASSWORD=$PW2"); phase "$TP/3?$R&ssl_ca_certs=$CA" "" tls-env-pw-url "$OK4" $TLSPW_PORT 3 "$PW2" || bad=1
PHASE_ENV=("REDIS_TLS=true" "REDIS_TLS_CA_CERT_FILE=$TLS/no-such-ca.crt"); phase "$T/0" "" tls-env-ca-gone "$NONE3" $TLS_PORT 0 || bad=1
PHASE_ENV=("${TLSE[@]}"); phase "$T/0?ssl_cert_reqs=bogus" "" tls-env-bad-reqs "$NONE4" $TLS_PORT 0 || bad=1
PHASE_ENV=("REDIS_TLS=maybe"); phase "$T/0" "" bad-bool "$NONE4" $TLS_PORT 0 || bad=1

# startup: settings Python refuses to start on. The Python API alone and the front door (which starts it) must both
# exit without ever answering /health.
startup_refused() {  # $1 mode; PHASE_ENV the settings
  local mode="$1" env py_pid rs_pid py_rc rs_rc served=""
  env="$(phase_env "$T/0")"
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a
   HEXERA_RECORD_ENV="$env" exec setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT") >"$LOGS/rtls-python-$mode.log" 2>&1 & py_pid=$!
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a
   HEXERA_RECORD_ENV="$env" PORT="$RS_PORT" exec setsid "$ROOT/rust/app/target/debug/run_api") >"$LOGS/rtls-rust-$mode.log" 2>&1 & rs_pid=$!
  GROUPS_+=("$py_pid" "$rs_pid")
  for _ in $(seq 1 90); do
    curl -sf "http://127.0.0.1:$PY_PORT/health" >/dev/null 2>&1 && served="$served python"
    curl -sf "http://127.0.0.1:$RS_PORT/health" >/dev/null 2>&1 && served="$served rust"
    kill -0 "$py_pid" 2>/dev/null || kill -0 "$rs_pid" 2>/dev/null || break
    sleep 1
  done
  py_rc=running rs_rc=running
  kill -0 "$py_pid" 2>/dev/null || { wait "$py_pid"; py_rc=$?; } || py_rc=$?
  kill -0 "$rs_pid" 2>/dev/null || { wait "$rs_pid"; rs_rc=$?; } || rs_rc=$?
  stop_servers; rm -f "$env"
  local why; why="$(grep -o 'ConfigurationError: [^-]*' "$LOGS/rtls-python-$mode.log" | head -1)"
  if [ -z "$served" ] && [ "$py_rc" != running ] && [ "$py_rc" != 0 ] && [ "$rs_rc" != running ] && [ "$rs_rc" != 0 ] \
     && grep -q 'ConfigurationError' "$LOGS/rtls-python-$mode.log" && grep -q 'the original exited' "$LOGS/rtls-rust-$mode.log"; then
    echo "$mode startup: agree (neither starts: python exit $py_rc, front door exit $rs_rc; $why)"
  else
    echo "$mode startup: DIFFER (served:${served:- none}; python $py_rc, front door $rs_rc)"; return 1
  fi
}
PHASE_ENV=("REDIS_TLS=true"); startup_refused startup-tls-no-ca || bad=1
PHASE_ENV=("REDIS_TLS=maybe"); startup_refused startup-bad-tls || bad=1
PHASE_ENV=("REDIS_TLS=false" "REDIS_TLS_CHECK_HOSTNAME=sometimes"); startup_refused startup-bad-host-check || bad=1
[ $bad = 0 ] && echo "SAME (10 + 16 phases, 3 startups)" || { echo "DIFFERENT"; exit 1; }
