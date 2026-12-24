#!/usr/bin/env bash
# A `rediss://` REDIS_URL (rust/app's redis crate with rustls, `tokio-rustls-comp`): a local Redis serving only TLS
# (the stack's own redis image, `--tls-port`, a certificate from a made-up CA the processes trust through
# SSL_CERT_FILE, which OpenSSL and rustls-native-certs both read), the Python API alone and the Rust front door each
# pointed at it. Compared: a ticket issued by each (`POST /api/v1/ws/ticket`: status, body with the ticket blanked, the
# key stored in the TLS Redis), the job socket opened with it (Rust reads the ticket back over TLS) and the rate-limit
# counts a Rust-answered route adds there.
#
# Then the cases where redis-py and the crate are known to part (printed as FOUND, not compared, exit status not
# affected): a server certificate naming another host (redis-py checks the chain but not the host by default,
# `ssl_check_hostname=False`; rustls checks both), and `?ssl_cert_reqs=none` with a CA nobody trusts (redis-py does not
# verify; the crate reads no `ssl_*` parameter). Needs docker, the recording stack's redis image and rust/app built.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PY_PORT="${PY_PORT:-18120}" RS_PORT="${RS_PORT:-18220}" TLS_PORT="${TLS_PORT:-16390}" WRONG_PORT="${WRONG_PORT:-16391}"
IMAGE="$(docker inspect hexera-record-redis-1 --format '{{.Image}}')"
TLS="$(mktemp -d -p "$LOGS" redis-tls.XXXX)"
NAME="od-redis-tls-$$"
GROUPS_=()
stop_servers() { for g in "${GROUPS_[@]}"; do pkill -TERM -s "$g" 2>/dev/null || true; done; sleep 2
                 for g in "${GROUPS_[@]}"; do pkill -KILL -s "$g" 2>/dev/null || true; done; GROUPS_=(); }
trap 'stop_servers; docker rm -f "$NAME-a" "$NAME-b" >/dev/null 2>&1 || true; rm -rf "$TLS"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
trap 'exit 143' TERM INT HUP
wait_ready() { for _ in $(seq 1 120); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; echo "not ready: $1" >&2; return 1; }

# the made-up CA, a server certificate for 127.0.0.1/localhost and one for another host, both signed by it
cd "$TLS"
openssl req -x509 -newkey rsa:2048 -nodes -keyout ca.key -out ca.crt -days 2 -subj "/CN=check CA" 2>/dev/null
for which in good:"IP:127.0.0.1,DNS:localhost" wrong:"DNS:wrong.example"; do
  n="${which%%:*}" san="${which#*:}"
  openssl req -newkey rsa:2048 -nodes -keyout "$n.key" -out "$n.csr" -subj "/CN=redis-$n" 2>/dev/null
  printf 'subjectAltName=%s\nbasicConstraints=CA:FALSE\nkeyUsage=digitalSignature,keyEncipherment\nextendedKeyUsage=serverAuth\n' "$san" > "$n.ext"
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
for port in $TLS_PORT $WRONG_PORT; do
  for _ in $(seq 1 30); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null && break; sleep 1; done
  (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || { echo "the TLS redis on $port did not start" >&2; docker logs "$NAME-a" 2>&1 | tail -3; exit 1; }
done
cd "$ROOT"
"$ROOT/rust/tools/db_reset.sh"

# one phase: both servers with this REDIS_URL (and SSL_CERT_FILE when given), the driver in MODE, both stopped after
phase() {
  local url="$1" certs="$2" mode="$3" env
  env="$(mktemp -p "$LOGS" redis-tls-env.XXXX)"
  { grep -v '^REDIS_URL=' "$ENV_FILE"; echo "REDIS_URL=$url"; } > "$env"
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
   HEXERA_RECORD_ENV="$env" exec setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT") >"$LOGS/rtls-python-$mode.log" 2>&1 & GROUPS_+=($!)
  (set -a; . "$env"; . "$ROOT/rust/tools/record.env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
   HEXERA_RECORD_ENV="$env" PORT="$RS_PORT" exec setsid "$ROOT/rust/app/target/debug/run_api") >"$LOGS/rtls-rust-$mode.log" 2>&1 & GROUPS_+=($!)
  wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
  local rc=0
  (set -a; . "$env"; set +a; [ -n "$certs" ] && export SSL_CERT_FILE="$certs"
   MODE="$mode" PY_PORT="$PY_PORT" RS_PORT="$RS_PORT" CA="$TLS/ca.crt" "$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, json, os, re, ssl, sys, urllib.error, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import redis
import websockets

e = os.environ
PY, RS, MODE = int(e["PY_PORT"]), int(e["RS_PORT"]), e["MODE"]
J1, U = "0a10b000-0000-4000-8000-000000000001", {"X-User-Id": "recorder-user"}
# the checker's own view of the TLS Redis, verified against the made-up CA (a host check only where it holds)
Q = redis.Redis.from_url(e["REDIS_URL"].split("?")[0], ssl_ca_certs=e["CA"], ssl_check_hostname=(MODE == "good"))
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
if MODE == "good":
    print("python:", a, "\nrust:  ", b)
    ok = a == b and a[0] == 200 and a[3] == 1 and a[6] and a[6][1] == 1000
    print(f"rediss with a trusted certificate: {'agree' if ok else 'DIFFER'} (asked 3 requests a side)")
    sys.exit(0 if ok else 1)
print(f"FOUND ({MODE}): python {a[:5]} / rust {b[:5]}" if a != b else f"same ({MODE}): {a[:5]}")
EOF
  ) || rc=$?
  stop_servers
  rm -f "$env"
  return $rc
}

phase "rediss://127.0.0.1:$TLS_PORT/0" "$TLS/ca.crt" good
# the known partings: printed, not compared
phase "rediss://127.0.0.1:$WRONG_PORT/0" "$TLS/ca.crt" wrong-host || true
phase "rediss://127.0.0.1:$TLS_PORT/0?ssl_cert_reqs=none" "" cert-reqs-none || true
