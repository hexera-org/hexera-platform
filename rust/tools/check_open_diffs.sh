#!/usr/bin/env bash
# The front door's closed "open differences" (rust/HANDOFF.md, 2026-12-23), each against the Python API alone, the same
# requests to both, compared by status, the headers that matter, body bytes, the rows and Redis keys they touch:
#
# 1. Escaped paths. Starlette routes the percent-decoded path; the Rust router the path as sent. The two sockets
#    (/api/v1/ws/{job_id}/stream, /api/v1/ws/chat/{session_id}/stream) are opened under every spelling (`%2F`, `%2f`,
#    escaped letters, digits, hyphens, a final newline, double escapes) with a ticket each side issued: handshake
#    status, frames and close code. Then every route the Rust router serves with a path parameter is asked with its
#    parameters escaped (an owned id with one character escaped, `%2F` splitting a segment): status, type and body.
#    The tally names every escaped request Rust answered itself (it must still agree).
# 2. `POST /api/v1/ws/ticket` and `/ws/chat-ticket` for rows whose model read raises in Python (an int past 4300
#    digits in a JSONB column, a date past year 9999 or before year 1 on the row, an artifact or the geometry source),
#    rows the front door's peek hands over because the read may raise (digit runs past 4300 in strings or fractions,
#    nesting past 1000) and rows it reads (4300 digits, 999 deep, the infinities): status and body (the ticket
#    blanked), the tickets stored, which side answered; the tally gives Python's status per kind.
# 3. `PUT /api/v1/organization/meshing-standard`: words whose reading (the fake provider's answer) Rust does not draw
#    (arguments nested 401 to 12000 deep, holding U+10F800..U+10FFFF), against a front door whose geometry service is
#    down and one with none; the GET of what was saved; bodies past 1 MiB (extra keys, a long text, chunked, from a
#    caller with no organisation); with MODELS_OFF=1 (default) also a pair with Langfuse tracing configured, where the
#    front door installs no model layer (word saves are handed to Python before counting). Status,
#    body (updated_at blanked), the row, the rate-limit counts each request added (Python's view read by the front
#    door gives its count back), the provider requests.
# Needs the recording stack up and rust/app built. Exit 0 when every comparison agrees.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18360}" PY_PORT="${PY_PORT:-18110}" RS_DEAD="${RS_DEAD_PORT:-18210}" RS_NONE="${RS_NONE_PORT:-18211}"
PY_NM="${PY_NM_PORT:-18111}" RS_NM="${RS_NM_PORT:-18212}" MODELS_OFF="${MODELS_OFF:-1}"
OD_ENV="$(mktemp -p "$LOGS" opendiffs-env.XXXX)" DEAD_ENV="$(mktemp -p "$LOGS" opendiffs-dead.XXXX)"
NM_ENV="$(mktemp -p "$LOGS" opendiffs-nomodel.XXXX)"
# the only provider reachable is the fake one; no decision cache (each side asks once); no geometry service
{ grep -v '^GEOMETRY_SERVICE_\|^OPENAI_API_KEY=\|^OPENAI_BASE_URL=\|^BUILDER_PROVIDER=\|^BUILDER_MODEL=\|^BUILDER_TIMEOUT=\|^BUILDER_MAX_ATTEMPTS=\|^BUILDER_BACKOFF_\|^BUILDER_STANDBY_\|^AI_DECISION_CACHE=\|^CIRCUIT_\|^LANGFUSE_' "$ENV_FILE"
  echo "OPENAI_BASE_URL=http://127.0.0.1:$FAKE/v1"; echo 'OPENAI_API_KEY=test-key'
  echo 'BUILDER_PROVIDER=openai'; echo 'BUILDER_MAX_ATTEMPTS=1'; echo 'BUILDER_TIMEOUT=20.0'
  echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; echo 'AI_DECISION_CACHE=off'; } > "$OD_ENV"
# a geometry service that is configured and down (nothing listens on port 9)
{ cat "$OD_ENV"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:9'; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; } > "$DEAD_ENV"
# Langfuse tracing configured (made-up keys, a dead host): Python traces each model call, which rust/model-inference
# does not, so the front door installs no model layer (rust/app/src/models.rs) and words are Python's to read
{ cat "$OD_ENV"; echo 'LANGFUSE_PUBLIC_KEY=pk-lf-check'; echo 'LANGFUSE_SECRET_KEY=sk-lf-check'; echo 'LANGFUSE_HOST=http://127.0.0.1:9'; } > "$NM_ENV"
set -a; . "$OD_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$OD_ENV" FALLBACKS="$LOGS/opendiffs-fallbacks.log" ROOT FAKE PY_PORT RS_DEAD RS_NONE PY_NM RS_NM MODELS_OFF
wait_ready() { for _ in $(seq 1 120); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; echo "not ready: $1" >&2; return 1; }
PORTS="$PY_PORT $RS_DEAD $RS_NONE $FAKE"; [ "$MODELS_OFF" = 1 ] && PORTS="$PORTS $PY_NM $RS_NM"
for port in $PORTS; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
# every server in a session of its own (setsid), each session killed on exit, the database and Redis reset
GROUPS_=()
DRIVER=
trap 'if [ -n "${DRIVER:-}" ]; then kill "$DRIVER" 2>/dev/null || true; fi; for g in "${GROUPS_[@]}"; do pkill -TERM -s "$g" 2>/dev/null || true; done; sleep 2; for g in "${GROUPS_[@]}"; do pkill -KILL -s "$g" 2>/dev/null || true; done; rm -f "$OD_ENV" "$DEAD_ENV" "$NM_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
trap 'exit 143' TERM INT HUP
setsid "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/od-fake.log" 2>&1 & GROUPS_+=($!)
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/od-python.log" 2>&1 & GROUPS_+=($!)
(set -a; . "$DEAD_ENV"; . "$ROOT/rust/tools/record.env"; set +a
 HEXERA_RECORD_ENV="$DEAD_ENV" RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS.dead" PORT="$RS_DEAD" exec setsid "$ROOT/rust/app/target/debug/run_api") >"$LOGS/od-rust-dead.log" 2>&1 & GROUPS_+=($!)
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_NONE" setsid "$ROOT/rust/app/target/debug/run_api" >"$LOGS/od-rust.log" 2>&1 & GROUPS_+=($!)
if [ "$MODELS_OFF" = 1 ]; then
  HEXERA_RECORD_ENV="$NM_ENV" setsid "$ROOT/rust/tools/run_api.sh" "$PY_NM" >"$LOGS/od-python-nm.log" 2>&1 & GROUPS_+=($!)
  (set -a; . "$NM_ENV"; . "$ROOT/rust/tools/record.env"; set +a
   HEXERA_RECORD_ENV="$NM_ENV" RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS.nm" PORT="$RS_NM" exec setsid "$ROOT/rust/app/target/debug/run_api") >"$LOGS/od-rust-nm.log" 2>&1 & GROUPS_+=($!)
fi
for port in $PY_PORT $RS_DEAD $RS_NONE; do wait_ready "http://127.0.0.1:$port/health"; done
if [ "$MODELS_OFF" = 1 ]; then wait_ready "http://127.0.0.1:$PY_NM/health"; wait_ready "http://127.0.0.1:$RS_NM/health"; fi
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 1; done

"$ROOT/.venv/bin/python" -I - <<'EOF' &
import asyncio, gzip, json, os, random, re, sys, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
import asyncpg
import redis
import websockets
from model_scenarios import r_call, r_stream, response

e = os.environ
ROOT, FAKE = e["ROOT"], int(e["FAKE"])
PY, RS_DEAD, RS, PY_NM, RS_NM = (int(e[k]) for k in ("PY_PORT", "RS_DEAD", "RS_NONE", "PY_NM", "RS_NM"))
FB = {RS: e["FALLBACKS"], RS_DEAD: e["FALLBACKS"] + ".dead", RS_NM: e["FALLBACKS"] + ".nm"}
r = random.Random(int(e.get("SEED", "53")))
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
P = e.get("REDIS_KEY_PREFIX", "")
U = {"X-User-Id": "recorder-user"}
J1, J3 = "0a10b000-0000-4000-8000-000000000001", "0a10b000-0000-4000-8000-000000000003"
S1 = "0a5e0000-0000-4000-8000-000000000001"
differ, asked, tally = [], 0, {}


def note(what):
    tally[what] = tally.get(what, 0) + 1


def fallbacks(port):
    f = FB.get(port)
    return open(f).read().splitlines() if f and os.path.exists(f) else []


def http(port, method, path, body=None, headers=None, ctype=None):
    h = dict(headers or {})
    if ctype:
        h["Content-Type"] = ctype
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=body, method=method, headers=h)
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    data = res.read()
    if res.headers.get("content-encoding") == "gzip":
        data = gzip.decompress(data)
    return res.status, res.headers.get("content-type"), data


def compare(what, a, b):
    global asked
    asked += 1
    if a != b:
        differ.append(what)
        print(f"DIFFER {what}\n  python: {str(a)[:600]}\n  rust:   {str(b)[:600]}", flush=True)


# ---------------------------------------------------------------------------------------------------- 1. paths
def ticket(port, kind, ident):
    path, field = ("/api/v1/ws/chat-ticket", "session_id") if kind == "chat" else ("/api/v1/ws/ticket", "job_id")
    st, _, body = http(port, "POST", path, json.dumps({field: ident}).encode(), U, "application/json")
    return json.loads(body)["ticket"] if st == 200 else ""


async def socket(port, path, kind, ident, use_ticket):
    """What one socket gives: the handshake's status (and body when refused), then every frame and the close code."""
    q = ""
    hdrs = {}
    if use_ticket:
        q = ("&" if "?" in path else "?") + "ticket=" + ticket(port, kind, ident)
    else:
        hdrs = U
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}{path}{q}", additional_headers=hdrs, open_timeout=20,
                                      close_timeout=5, max_size=None) as ws:
            frames = []
            try:
                while True:
                    frames.append(re.sub(r'"ts": ?"[^"]*"', '"ts":"[..]"', await asyncio.wait_for(ws.recv(), 2.5)))
            except asyncio.TimeoutError:
                await ws.close()
                return ("open", frames, "client closed")
            except websockets.ConnectionClosed as c:
                return ("open", frames, (c.rcvd.code if c.rcvd else None, c.rcvd.reason if c.rcvd else None))
    except websockets.InvalidStatus as err:
        res = err.response
        return ("refused", res.status_code, res.headers.get("content-type"), bytes(res.body or b""))
    except Exception as err:  # noqa: BLE001 - the transport's own end, named
        return ("failed", type(err).__name__)


def escape_one(s, at):
    return s[:at] + "%%%02X" % ord(s[at]) + s[at + 1:]


SOCKETS = [
    (f"/api/v1/ws/chat%2F{S1}/stream", "chat", S1), (f"/api/v1/ws/chat%2f{S1}/stream", "chat", S1),
    (f"/api/v1/ws/chat%2F{S1}/stream", "job", J1), (f"/api/v1/ws/%63hat/{S1}/stream", "chat", S1),
    (f"/api/v1/ws/chat/{escape_one(S1, 8)}/stream", "chat", S1), (f"/api/v1/ws/chat/{escape_one(S1, 0)}/stream", "chat", S1),
    (f"/api/v1/ws/chat/{S1}%2Fx/stream", "chat", S1), (f"/api/v1/ws/chat/{S1}/%73tream", "chat", S1),
    (f"/api/v1/ws/chat/{S1}%0A/stream", "chat", S1), (f"/api/v1/ws/chat/{S1}%252F/stream", "chat", S1),
    (f"/api/v1/ws/{escape_one(J1, 3)}/stream", "job", J1), (f"/api/v1/ws/{escape_one(J1, 13)}/stream", "job", J1),
    (f"/api/v1/ws/{J1}%0A/stream", "job", J1), (f"/api/v1/ws/{J1}%2Fstream%2F/stream", "job", J1),
    (f"/api/v1/ws/{J1.upper()[:30]}%{ord(J1[30]):02x}{J1[31:]}/stream", "job", J1),
    (f"/api/v1/ws/{J3}/%73tream", "job", J3), (f"/api/v1/ws/%7B{J1}%7D/stream", "job", J1),
    (f"/api/v1/ws/{J1}%20/stream", "job", J1), (f"/api/v1/ws/{J1}%C3%A9/stream", "job", J1),
    (f"/api/v1/ws/{J1}%FF/stream", "job", J1), (f"/api/v1/ws/ticket%2F{J1}/stream", "job", J1),
    # plain spellings: the routes as Rust answers them
    (f"/api/v1/ws/chat/{S1}/stream", "chat", S1), (f"/api/v1/ws/{J1}/stream", "job", J1),
]


async def sockets():
    for path, kind, ident in SOCKETS:
        for use_ticket in ([True, False] if kind == "job" else [True]):
            # (the front door's journal of hand-overs leaves sockets out: the answers alone are compared)
            a = await socket(PY, path, kind, ident, use_ticket)
            b = await socket(RS, path, kind, ident, use_ticket)
            note(f"socket {'escaped' if '%' in path else 'plain'}: python {a[0]}")
            compare(f"socket {path} ticket={use_ticket}", a, b)


def rust_routes():
    """(path template, [methods a unit answers]) for every Rust route with a path parameter (units/mod.rs)."""
    src = open(os.path.join(ROOT, "rust/app/src/units/mod.rs")).read()
    out = []
    for path, fn in re.findall(r'\.route\("([^"]+)", any\((path_\d+)\)\)', src):
        if "{" not in path:
            continue
        body = re.search(r"async fn %s\(.*?\n}\n" % fn, src, re.S).group(0)
        out.append((path, re.findall(r'"([A-Z]+)" => route_', body)))
    return out


IDS = {"job_id": J1, "session_id": S1, "sid": S1, "version_id": "0a7e0000-0000-4000-8000-000000000001"}


def variants(path, method):
    """The route's path with its parameters escaped: an owned id (or a plain value) with one character escaped for a
    GET, and a parameter split by `%2F` with a segment no route names, for every method."""
    params = re.findall(r"\{([^}]+)\}", path)
    def fill(esc, split):
        out = path
        for p in params:
            v = IDS.get(p, "1" if p in ("n", "build_n") else "x")
            if p == params[-1] and split:
                v = v + "%2Fzz"
            elif esc:
                v = escape_one(v, r.randrange(len(v)))
            out = out.replace("{" + p + "}", v, 1)
        return out
    got = [fill(False, True)]
    if method == "GET":
        got.append(fill(True, False))
    return got


def routes():
    for path, methods in rust_routes():
        for m in methods:
            if m == "GET" and "/ws/" in path:
                continue  # the sockets, above
            for p in variants(path, m):
                before = len(fallbacks(RS))
                body, ctype = (b"{}", "application/json") if m in ("POST", "PUT", "PATCH") else (None, None)
                a = http(PY, m, p, body, U, ctype)
                b = http(RS, m, p, body, U, ctype)
                proxied = len(fallbacks(RS)) > before
                if "%" in p:
                    note("escaped http: rust proxied" if proxied else "escaped http: rust answered")
                    if not proxied:
                        tally.setdefault("escaped http answered by Rust", []).append(f"{m} {p} -> {b[0]}")
                norm = lambda x: (x[0], x[1], re.sub(rb"X-Amz-(Date|Signature|Credential)=[^&\"]*", b"", x[2]))
                compare(f"route {m} {p}", norm(a), norm(b))


# ---------------------------------------------------------------------------------------------------- 2. tickets
async def tickets(db):
    big = lambda n: "1" + "0" * (n - 1)
    nest = lambda n: "[" * n + "]" * n
    J, S = "0a10b000-0000-4000-8000-000000000002", "0a5e0000-0000-4000-8000-000000000002"
    job_cases = [
        ("final_result", f'{{"n": {big(4301)}}}', True), ("final_result", f'{{"n": {big(4300)}}}', False),
        ("final_result", '{"n": 1e5000}', True), ("final_result", '{"n": 1.5e4299}', False),
        ("final_result", '{"x": %s}' % nest(1001), True), ("final_result", '{"x": %s}' % nest(999), False),
        ("final_result", '{"x": %s}' % nest(4000), True), ("final_result", '{"s": "%s"}' % ("9" * 5000), True),
        ("dispatch_payload", f'{{"n": -{big(4301)}}}', True), ("dispatch_payload", '{"x": %s}' % nest(1500), True),
        ("dispatch_payload", '{"n": 0.%s1}' % ("0" * 5000), True),
    ]
    date_cases = [
        ("UPDATE simulation_jobs SET started_at = '10000-01-01 00:00:00+00' WHERE id = $1", True),
        ("UPDATE simulation_jobs SET ended_at = '9999-12-31 23:59:59.999999+00' WHERE id = $1", False),
        ("UPDATE simulation_jobs SET lease_expires_at = '9999-12-31 23:30:00-05' WHERE id = $1", True),
        ("UPDATE simulation_jobs SET pipeline_deadline_at = '0001-12-31 23:59:59+00 BC' WHERE id = $1", True),
        ("UPDATE simulation_jobs SET started_at = 'infinity', ended_at = '-infinity' WHERE id = $1", False),
        ("UPDATE artifacts SET updated_at = '20000-01-01+00' WHERE job_id = $1", True),
        ("UPDATE geometry_sources SET purged_at = '12000-06-01+00' WHERE id = (SELECT geometry_source_id FROM simulation_jobs WHERE id = $1)", True),
        ("UPDATE geometry_sources SET purge_claimed_at = 'infinity' WHERE id = (SELECT geometry_source_id FROM simulation_jobs WHERE id = $1)", False),
    ]
    sess_cases = [
        ("messages", '[{"role": "user", "content": "hi", "n": %s}]' % big(4400), True),
        ("messages", '[{"role": "user", "content": "%s"}]' % ("hi " * 3000), False),
        ("intake_patches", "[%s]" % nest(1200), True), ("engine_params", f'{{"n": {big(4300)}}}', False),
        ("intake_gate", '{"n": 1e4400}', True), ("user_notes", '[{"text": "a", "n": %s}]' % big(9000), True),
        ("attachments", '{"a": %s}' % nest(1000), False), ("llm_metadata", '[%s]' % nest(2000), True),
    ]
    sess_dates = [
        # (a trigger sets updated_at on every update: created_at carries the dates)
        ("UPDATE chat_sessions SET created_at = '10000-01-01+00' WHERE id = $1", True),
        ("UPDATE chat_sessions SET created_at = '-infinity' WHERE id = $1", False),
        ("UPDATE geometry_sources SET created_at = '0001-01-01 00:00:00+00'::timestamptz - interval '1 second' WHERE id = (SELECT geometry_source_id FROM chat_sessions WHERE id = $1)", True),
    ]
    plan = [("job", J, f"UPDATE simulation_jobs SET {c} = $2::jsonb WHERE id = $1", v, raises) for c, v, raises in job_cases]
    plan += [("job", J, q, None, raises) for q, raises in date_cases]
    plan += [("chat", S, f"UPDATE chat_sessions SET {c} = $2::jsonb WHERE id = $1", v, raises) for c, v, raises in sess_cases]
    plan += [("chat", S, q, None, raises) for q, raises in sess_dates]
    for kind, ident, sql, value, raises in plan:
        await (db.execute(sql, uuid.UUID(ident), value) if value is not None else db.execute(sql, uuid.UUID(ident)))
        path, field = ("/api/v1/ws/chat-ticket", "session_id") if kind == "chat" else ("/api/v1/ws/ticket", "job_id")
        got = []
        for port in (PY, RS):
            keys_before = set(Q.keys(f"{P}wsticket:*"))
            before = len(fallbacks(RS))
            st, ct, body = http(port, "POST", path, json.dumps({field: ident}).encode(), U, "application/json")
            new = set(Q.keys(f"{P}wsticket:*")) - keys_before
            body = re.sub(rb'"ticket":"[^"]*"', b'"ticket":"[..]"', body)
            got.append((st, ct, body, len(new)))
            if port == RS:
                proxied = len(fallbacks(RS)) > before
                note(f"ticket {'raises' if raises else 'reads'}: rust {'proxied' if proxied else 'answered'}")
                if raises and not proxied:
                    compare(f"ticket {sql[:60]} ({value and value[:30]}): Python's raise answered by Rust", "proxied", "answered")
        compare(f"ticket {sql[:70]} ({(value or '')[:40]})", got[0], got[1])
        # `raises` names the rows handed over (the read raises or may: the peek is loose on purpose); Python's own status
        note(f"ticket {'handed over' if raises else 'read here'}: Python answered {got[0][0]}")
        # the next case starts from the seed's row
        await reset_rows(db, kind, ident)


SEED_ROWS = {}


async def keep_rows(db):
    for kind, ident in (("job", "0a10b000-0000-4000-8000-000000000002"), ("chat", "0a5e0000-0000-4000-8000-000000000002")):
        table = "simulation_jobs" if kind == "job" else "chat_sessions"
        row = await db.fetchrow(f"SELECT * FROM {table} WHERE id = $1", uuid.UUID(ident))
        src = await db.fetchrow("SELECT * FROM geometry_sources WHERE id = $1", row["geometry_source_id"])
        arts = await db.fetch("SELECT id, created_at, updated_at FROM artifacts WHERE job_id = $1", uuid.UUID(ident))
        SEED_ROWS[ident] = (table, row, src, arts)


async def reset_rows(db, kind, ident):
    table, row, src, arts = SEED_ROWS[ident]
    cols = [c for c in row.keys() if c != "id"]
    await db.execute(f"UPDATE {table} SET " + ", ".join(f"{c} = ${i + 2}" for i, c in enumerate(cols)) + " WHERE id = $1",
                     uuid.UUID(ident), *[row[c] for c in cols])
    if src is not None:
        await db.execute("UPDATE geometry_sources SET created_at = $2, purged_at = $3, purge_claimed_at = $4 WHERE id = $1",
                         src["id"], src["created_at"], src["purged_at"], src["purge_claimed_at"])
    for a in arts:
        await db.execute("UPDATE artifacts SET created_at = $2, updated_at = $3 WHERE id = $1", a["id"], a["created_at"], a["updated_at"])


# ---------------------------------------------------------------------------------------------------- 3. the standard
TOOL = "mesh_requirements"


def control(path, payload=None):
    req = urllib.request.Request(f"http://127.0.0.1:{FAKE}/_control/{path}",
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


def counted():
    out = {}
    for k in Q.keys(f"{P}rl:*"):
        v = Q.get(k)
        out[k.decode()] = (int(v), Q.ttl(k) > 0) if v is not None else None
    return out


def delta(a, b):
    """The counts a request added, per bucket (its minute left out), and whether each key it touched expires."""
    out = {}
    for k in set(a) | set(b):
        if a.get(k) != b.get(k):
            n = (b.get(k) or (0, True))[0] - (a.get(k) or (0, True))[0]
            out[k.rsplit(":", 1)[0]] = (out.get(k.rsplit(":", 1)[0], (0, True))[0] + n, (b.get(k) or (0, True))[1])
    return dict(sorted(out.items()))


async def row(db):
    x = await db.fetchrow("SELECT text, reading, shell_elements, shell_elements_set, updated_by FROM organization_meshing_standards "
                          "WHERE organization_id = '0a000000-0000-4000-8000-000000000001'")
    if x is None:
        return None
    reading = json.loads(x["reading"]) if isinstance(x["reading"], str) else x["reading"]
    if isinstance(reading, dict):
        reading.pop("read_at", None)
    return (x["text"], reading, x["shell_elements"], x["shell_elements_set"], x["updated_by"])


def deep_args(n, leaf='"x"'):
    return json.dumps({"stated_unit": "none", "sizes": [{"what": "global", "value": 10, "unit": "mm",
                                                         "quote": "Global element size 10 mm"}]})[:-1] + \
        ', "other": ' + "[" * n + leaf + "]" * n + "}"


def held_args(ch):
    return json.dumps({"stated_unit": "none", "other": [{"quote": "Keep the bolts tidy " + ch, "kind": "mesh"}],
                       "sizes": [{"what": "global", "value": 4, "unit": "mm", "quote": "FEA: global size 4 mm"}]},
                      ensure_ascii=r.random() < 0.5)


async def step(db, port, method, body=None, ctype="application/json", headers=U, answers=None, chunked=False):
    control("script", {"responses": answers or []})
    control("log")
    before_rl, before_fb = counted(), len(fallbacks(port))
    if chunked:
        def gen(b=body):
            for i in range(0, len(b), 65536):
                yield b[i:i + 65536]
        data = gen()
    else:
        data = body
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/organization/meshing-standard", data=data, method=method,
                                 headers={**headers, **({"Content-Type": ctype} if ctype and body is not None else {})})
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    text = re.sub(rb'"updated_at":"[^"]*"', b'"updated_at":"[..]"', res.read())
    log = control("log")
    provider = [(x["path"], x.get("body")) for x in log["requests"]]
    out = (res.status, res.headers.get("content-type"), text, await row(db), delta(before_rl, counted()), provider,
           log["unused"])
    return out, fallbacks(port)[before_fb:]


async def pair(db, what, rust, method, body=None, ctype="application/json", headers=U, answers=None, chunked=False,
               start=None, python=PY):
    if start is not None:
        await start()
    a, _ = await step(db, python, method, body, ctype, headers, answers, chunked)
    if start is not None:
        await start()
    b, fb = await step(db, rust, method, body, ctype, headers, answers, chunked)
    note(f"standard: rust {'handed over' if any(l.startswith(method) for l in fb) else 'answered'} {what.split(':')[0]}")
    if any(l.startswith("GET") for l in fb) and method == "PUT":
        note("standard: Python's view read after the save")
    compare(f"standard {what} (port {rust})", a, b)
    return a, b, fb


async def clear(db):
    await db.execute("DELETE FROM organization_meshing_standards WHERE organization_id = '0a000000-0000-4000-8000-000000000001'")


async def standard(db):
    words = "Global element size 10 mm\nKeep the bolts tidy\nFEA: global size 4 mm"
    put = lambda w, **x: json.dumps({"text": w, **x}).encode()
    answer = lambda args: [r_stream(response([r_call(TOOL, args)]))]
    readings = [("deep 401", deep_args(401)), ("deep 650", deep_args(650)), ("deep 990", deep_args(990)),
                ("deep 2500", deep_args(2500)), ("deep 12000", deep_args(12000)),
                ("held U+10F800", held_args("\U0010f800")), ("held U+10FFFD", held_args("\U0010fffd")),
                ("held and a lone surrogate", held_args("\U0010ffff")[:-1] + ', "x": "\\ud83d"}'),
                ("drawn here", deep_args(3))]
    for rust in (RS_DEAD, RS):
        for name, args in readings:
            # each side saves the same words afresh (no kept reading), the provider answering with these arguments
            a, b, fb = await pair(db, f"save: {name}", rust, "PUT", put(words + " " + name), answers=answer(args),
                                  start=lambda: clear(db))
            # and the page reads what Python saved (the row each side wrote is the same)
            await pair(db, f"read after: {name}", rust, "GET", None, None)
    # at the caller's ceiling (their bucket one short of RATE_LIMIT_PER_MINUTE before the save), and behind a proxy
    # (X-Forwarded-For): the front door's read of Python's view is counted by Python and given back
    ceiling = int(e.get("RATE_LIMIT_PER_MINUTE", "1000000"))
    window = int(__import__("time").time() // 60)
    async def at_ceiling():
        await clear(db)
        for w in (window, window + 1):
            Q.set(f"{P}rl:user:recorder-user:{w}", ceiling - 1, ex=90)
    for name, args, hdrs, start in [
            ("at the ceiling, deep 700", deep_args(700), U, at_ceiling),
            ("behind a proxy, deep 700", deep_args(700), {**U, "X-Forwarded-For": "203.0.113.9, 198.51.100.7"}, lambda: clear(db)),
            ("behind a proxy, drawn here", deep_args(2), {**U, "X-Forwarded-For": "203.0.113.9"}, lambda: clear(db))]:
        for rust in (RS, RS_DEAD):
            await pair(db, f"save: {name}", rust, "PUT", put(words + " " + name), headers=hdrs, answers=answer(args),
                       start=start)
    # bodies past 1 MiB: extra keys pydantic ignores (Triangles, no words: nothing to read), a long text (its 422),
    # sent whole and chunked, and from a caller with no organisation
    junk = "z" * (1024 * 1024 + 7)
    bodies = [("past 1 MiB, extra key", json.dumps({"shell_elements": "triangles", "junk": junk}).encode(), U, False),
              ("past 1 MiB, chunked", json.dumps({"shell_elements": "triangles", "junk": junk}).encode(), U, True),
              ("past 1 MiB, long text", json.dumps({"text": "w " * 600_000}).encode(), U, False),
              ("past 1 MiB, not JSON", b"{" + junk.encode(), U, False),
              ("past 1 MiB, no organisation", json.dumps({"shell_elements": "triangles", "junk": junk}).encode(),
               {"X-User-Id": "nobody@example.com"}, False),
              ("past 1 MiB, words read", json.dumps({"text": words, "junk": junk}).encode(), U, False),
              ("exactly 1 MiB", json.dumps({"shell_elements": "triangles", "junk": "z" * (1024 * 1024 - 44)}).encode(), U, False)]
    for name, body, hdrs, chunked in bodies:
        ans = answer(deep_args(3)) if "words" in name else None
        await pair(db, f"body: {name} ({len(body)} bytes)", RS, "PUT", body, headers=hdrs, chunked=chunked, answers=ans,
                   start=lambda: clear(db))
    if e.get("MODELS_OFF") == "1":
        for w in (words, "Max element 5 mm", ""):
            await pair(db, f"no model layer: save {w[:20]!r}", RS_NM, "PUT", put(w), start=lambda: clear(db), python=PY_NM,
                       answers=answer(deep_args(3)) if w else None)
            await pair(db, f"no model layer: read {w[:20]!r}", RS_NM, "GET", None, None, python=PY_NM)


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e["POSTGRES_USER"], password=e.get("POSTGRES_PASSWORD", ""), database=e["POSTGRES_DB"])
    await keep_rows(db)
    await sockets()
    routes()
    await tickets(db)
    await standard(db)
    await db.close()
    # the original's counters always expire (INCR, then EXPIRE on the first): no key is left without one
    compare("rate-limit keys left without expiry", [], sorted(k.decode() for k in Q.keys(f"{P}rl:*") if Q.ttl(k) == -1))
    print(json.dumps(tally, indent=1, ensure_ascii=False))
    print(f"asked {asked}, differ {len(differ)}")
    sys.exit(1 if differ else 0)


asyncio.run(main())
EOF
DRIVER=$!
wait "$DRIVER"
