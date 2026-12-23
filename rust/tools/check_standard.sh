#!/usr/bin/env bash
# The organisation's meshing standard with words (PUT and GET /api/v1/organization/meshing-standard), saved and read in
# random seeded sequences from a fresh database, against the Python API alone and against the Rust front door.
#
# Rust keeps the route (body, credential, organisation, both transactions, audit) and reads the words itself on
# rust/model-inference (units/standard_reading.rs over notes-question-rs: the reading kept with the same words, else
# the builder model asked once, through the decision cache, with the telemetry sink and the capacity controller); the
# page's lines for a read standard (MS.understood) come from the geometry service (runtime/geometry_service.py,
# ADR-012), whose own model route points at a dead port here, so a reading it made instead of Rust would show.
#
# Each round: a few saves with random words (CRLF, outer whitespace of every kind Python strips, non-ASCII, a system
# lead that makes the notes block empty, near 24,000 characters), the same words again (the kept reading), older words
# again (the decision cache's record, AI_DECISION_CACHE=reuse by default; CACHE=off|record|reuse), reads, clears, the
# Triangles switch, a caller with no organisation, and bodies pydantic refuses (Python's). The builder model is
# rust/tools/fake_models.py (OpenAI Responses, streamed) with a canned answer per ask: a mesh_requirements call (its
# arguments realistic, malformed or empty), another tool's call first or only, text only, a refusal, an empty output, a
# reasoning summary, an incomplete or failed response, a stream cut off, 500s and 429s retried or exhausted, a 400, a
# 401, a malformed body, a dropped connection, an attempt past BUILDER_TIMEOUT (2 s here). With SLOW=1 (the default) a
# second pair of servers, whose BUILDER_TIMEOUT is 90 s, is asked once to save words while the provider trickles a
# stream past the 60 s the save waits (MS.SAVE_WAIT_S): asyncio.wait_for against tokio's timeout. Compared per step: the status and body (updated_at blanked), the
# stored row (text, reading without its read_at, switch, updated_by; read_at's form checked), the provider requests byte for byte
# (path, the headers that matter with credentials masked, body), the answers left unused, the Redis keys added and
# removed, the rate-limit count, the inference telemetry (timing fields left out) and the decision-cache records in
# the store (stored_at left out). Every step is also checked to be answered by the side it belongs to: a body Rust
# reads is never proxied, a body only pydantic judges (or words holding U+10F800..U+10FFFF) always is. The tally says
# how many word saves Rust answered and how many reached the model. Not compared: the audit and warning log lines.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18350}" PY_PORT="${PY_PORT:-18100}" RS_PORT="${RS_PORT:-18200}" GS_PORT="${GS_PORT:-18300}"
SLOW_PY="${SLOW_PY_PORT:-18101}" SLOW_RS="${SLOW_RS_PORT:-18201}" SLOW="${SLOW:-1}"
STD_ENV="$(mktemp -p "$LOGS" standard-env.XXXX)" SLOW_ENV="$(mktemp -p "$LOGS" standard-slow-env.XXXX)"
trap 'rm -f "$STD_ENV" "$SLOW_ENV"' EXIT
# a made-up key: the only provider reachable is the fake one; retries short; a breaker that does not open within the
# check (each side sees the same failures, in its own process)
{ grep -v '^GEOMETRY_SERVICE_\|^OPENAI_API_KEY=\|^OPENAI_BASE_URL=\|^BUILDER_PROVIDER=\|^BUILDER_MODEL=\|^BUILDER_TIMEOUT=\|^BUILDER_MAX_ATTEMPTS=\|^BUILDER_BACKOFF_\|^BUILDER_STANDBY_\|^AI_DECISION_CACHE=\|^CIRCUIT_\|^LANGFUSE_' "$ENV_FILE"
  echo "GEOMETRY_SERVICE_URL=http://127.0.0.1:$GS_PORT"; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'
  echo "OPENAI_BASE_URL=http://127.0.0.1:$FAKE/v1"; echo 'OPENAI_API_KEY=test-key'
  echo 'BUILDER_PROVIDER=openai'; echo 'BUILDER_MAX_ATTEMPTS=2'; echo 'BUILDER_TIMEOUT=2.0'
  echo 'BUILDER_BACKOFF_BASE=0.05'; echo 'BUILDER_BACKOFF_MAX=0.1'
  echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; echo "AI_DECISION_CACHE=${CACHE:-reuse}"; } > "$STD_ENV"
{ grep -v '^BUILDER_TIMEOUT=' "$STD_ENV"; echo 'BUILDER_TIMEOUT=90.0'; } > "$SLOW_ENV"
set -a; . "$STD_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$STD_ENV" FALLBACKS="$LOGS/standard-fallbacks.log" ROOT FAKE PY_PORT RS_PORT SLOW SLOW_PY SLOW_RS
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $GS_PORT $FAKE $SLOW_PY $SLOW_RS; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

rm -f "$FALLBACKS"
cd "$ROOT"
# every server in a session of its own (setsid), each session killed on exit
GROUPS_=()
setsid "$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/std-fake.log" 2>&1 & GROUPS_+=($!)
setsid "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/std-python.log" 2>&1 & GROUPS_+=($!)
OPENAI_BASE_URL="http://127.0.0.1:9/v1" GEOMETRY_SERVICE_PORT="$GS_PORT" setsid "$ROOT/.venv/bin/python" -I -c '
import runpy, sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer .env here
sys.path.insert(0, sys.argv[1])
runpy.run_module("meshpipeline.runtime.geometry_service", run_name="__main__")' "$ROOT/src" >"$LOGS/std-service.log" 2>&1 & GROUPS_+=($!)
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" setsid "$ROOT/rust/app/target/debug/run_api" >"$LOGS/std-rust.log" 2>&1 & GROUPS_+=($!)
if [ "$SLOW" = 1 ]; then
  HEXERA_RECORD_ENV="$SLOW_ENV" setsid "$ROOT/rust/tools/run_api.sh" "$SLOW_PY" >"$LOGS/std-python-slow.log" 2>&1 & GROUPS_+=($!)
  (set -a; . "$SLOW_ENV"; . "$ROOT/rust/tools/record.env"; set +a
   RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$SLOW_RS" exec setsid "$ROOT/rust/app/target/debug/run_api") >"$LOGS/std-rust-slow.log" 2>&1 & GROUPS_+=($!)
fi
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
# (a session each: the Rust app's own Python child sits in a process group of its own, in the app's session)
trap 'if [ -n "${DRIVER:-}" ]; then kill "$DRIVER" 2>/dev/null || true; fi; for g in "${GROUPS_[@]}"; do pkill -TERM -s "$g" 2>/dev/null || true; done; rm -f "$STD_ENV" "$SLOW_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
trap 'exit 143' TERM INT HUP  # a stopped check still runs the EXIT trap: no server outlives it
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
if [ "$SLOW" = 1 ]; then wait_ready "http://127.0.0.1:$SLOW_PY/health"; wait_ready "http://127.0.0.1:$SLOW_RS/health"; fi
for p in $GS_PORT $FAKE; do
  for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/"$p") 2>/dev/null && break; sleep 1; done
done

# the driver runs in the background so a TERM reaches the traps at once (bash waits out a foreground child first)
DRIVER=
"$ROOT/.venv/bin/python" -I - <<'EOF' &
import asyncio, json, os, random, re, sys, time, urllib.error, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
import asyncpg
import redis
from minio import Minio
from model_scenarios import js, oa_err, r_call, r_reason, r_stream, r_text, response

e = os.environ
FAKE, PY, RS = int(e["FAKE"]), int(e["PY_PORT"]), int(e["RS_PORT"])
SLOW_PY, SLOW_RS = int(e["SLOW_PY"]), int(e["SLOW_RS"])
r = random.Random(int(e.get("SEED", "41")))
TOOL = "mesh_requirements"
TIMING = ("started_at", "ended_at", "latency_s", "ttft_s", "queue_wait_s")
U, NOBODY = {"X-User-Id": "recorder-user"}, {"X-User-Id": "nobody@example.com"}
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
STORE = Minio(e.get("MINIO_ENDPOINT", "localhost:9000"), access_key=e.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=e.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=e.get("MINIO_REGION", "us-east-1"))
BUCKET = e.get("MINIO_BUCKET", "mesh-artifacts")
CACHE_PREFIX = "decision-cache/"
READ_AT = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00$")

LINES = ["Global element size 10 mm", "Max element 5 mm", "Warpage < 15° (1% between 15° and 30° is acceptable)",
         "Jacobian > 0.6", "Quad min angle 45°", "Keep the bolts tidy", "Units: inches", "mesh at 0.2 in",
         "Nastran BDF output", "at least 3 elements through the thickness", "FEA: global size 4 mm",
         "CFD: base cell 10 mm", "no triangles", "we care about fatigue at the fillets", "export in mm",
         "Größe 2 mm — fertig ✓", "3 mm on the bracket", "y+ around 1", "aspect ratio under 4", "Shell mesh.",
         "min element 0.5 x Global Size", "at most 5% trias", "about 500k elements"]


def words():
    t = r.choice(["\n", "\r\n", "\n\n", ". "]).join(r.sample(LINES, r.choice([1, 1, 2, 3, 4, 6])))
    roll = r.random()
    if roll < 0.15:
        t = r.choice(["  ", "\t", "\u3000", "\x1c", "\n", "\u2003\x85"]) + t + r.choice([" ", "\r\n", "\u2003", "\x1f"])
    elif roll < 0.2:
        t = "GEOMETRY CHECK (drawing your part): " + t
    elif roll < 0.22:
        t = "I confirmed the geometry check. Go on."
    elif roll < 0.26:
        t = ((t + "\n") * (24_000 // (len(t) + 1) + 2))[:r.choice([20_500, 23_999, 24_000])]
    elif roll < 0.3:
        t += " \U0001d4c1 😀"
    return t


def args():
    base = {"stated_unit": "none", "sizes": [], "counts": [], "layers": [], "local": [], "physics": [],
            "element_kind": [], "limits": [], "other": [], "controls": [], "strictness": [],
            "applies_to": {"whole": [], "lines": []}}
    roll = r.random()
    if roll < 0.08:
        return r.choice(["{not json", "", "[]", '{"sizes": "x"}', '{"stated_unit": "parsecs"}', "null"])
    if roll < 0.15:
        return json.dumps(base)
    if r.random() < 0.6:
        base["sizes"].append({"what": "global", "value": r.choice([10, 4, 0.2, 1e-9]), "unit": r.choice(["mm", "in", "none"]),
                              "quote": r.choice(["Global element size 10 mm", "FEA: global size 4 mm", "mesh at 0.2 in",
                                                 "not in the words"])})
    if r.random() < 0.3:
        base["limits"].append({"measure": "warpage", "shape": "any", "direction": "max", "target": 15,
                               "allowed_percent": 1, "outer": 30, "has_outer": True,
                               "quote": "Warpage < 15° (1% between 15° and 30° is acceptable)"})
    if r.random() < 0.25:
        base["element_kind"].append({"what": "quads_only", "value": 0, "quote": "no triangles"})
    if r.random() < 0.2:
        base["controls"].append({"key": "wall_elements", "value": 3, "choice": "", "unit": "none", "where": "",
                                 "strict": False, "quote": "at least 3 elements through the thickness"})
    if r.random() < 0.4:
        base["other"].append({"quote": r.choice(["Keep the bolts tidy", "Shell mesh.", "Nastran BDF output",
                                                 "we care about fatigue at the fillets", "Größe 2 mm — fertig ✓"]),
                              "kind": r.choice(["not_mesh", "elsewhere", "mesh"])})
    if r.random() < 0.2:
        base["stated_unit"] = r.choice(["in", "mm"])
    if r.random() < 0.15:
        base["applies_to"] = {"whole": ["shell", "solid"], "lines": [{"kinds": ["cfd"], "quote": "CFD: base cell 10 mm"}]}
    return json.dumps(base, ensure_ascii=r.random() < 0.5)


def ok():
    return r_stream(response([r_call(TOOL, args())]))


def answer():
    roll = r.random()
    refusal = {"type": "message", "id": "msg_1", "role": "assistant", "status": "completed",
               "content": [{"type": "refusal", "refusal": "I can't help with that."}]}
    table = [
        (0.38, lambda: [ok()]),
        (0.05, lambda: [r_stream(response([r_reason("Reading the standard."), r_call(TOOL, args())]),
                                 deltas=("Reading ", "the standard."))]),
        (0.05, lambda: [r_stream(response([r_call("set_mesh", "{}", "c0"), r_call(TOOL, args(), "c1")]))]),
        (0.04, lambda: [r_stream(response([r_call("set_mesh", '{"size": 2}')]))]),
        (0.05, lambda: [r_stream(response([r_text("I could not find any mesh requirements.")]))]),
        (0.03, lambda: [r_stream(response([refusal]))]),
        (0.03, lambda: [r_stream(response([]))]),
        (0.05, lambda: [oa_err(500, "The server had an error"), ok()]),
        (0.04, lambda: [oa_err(500, "The server had an error")] * 2),
        (0.04, lambda: [oa_err(429, "Rate limit reached", "requests", headers={"retry-after": "0.1"}), ok()]),
        (0.03, lambda: [oa_err(400, "Invalid schema for function", "invalid_request_error")]),
        (0.02, lambda: [oa_err(401, "Incorrect API key provided", "invalid_request_error", "invalid_api_key")]),
        (0.03, lambda: [{"status": 200, "raw": "{not json"}] * 2),
        (0.04, lambda: [{"sleep": 2.6, **ok()}, {"sleep": 2.6, **ok()}]),
        (0.03, lambda: [{"close": True}] * 2),
        (0.03, lambda: [r_stream(response([r_call(TOOL, args())], status="incomplete", incomplete="max_output_tokens"),
                                 terminal="response.incomplete")]),
        (0.03, lambda: [r_stream(response([], status="failed"), terminal="response.failed")]),
        (1.0, lambda: [r_stream(response([r_call(TOOL, args())]), terminal=None)]),
    ]
    for p, make in table:
        if roll < p:
            return make()
        roll -= p
    return [ok()]


def slow():
    """A stream that never waits 2 s for a read but takes 63 s in all: past the save's 60 s."""
    resp = response([r_call(TOOL, args())])
    s = r_stream(resp, deltas=[f"step {i} " for i in range(42)])
    for ev in s["sse"][1:-1]:
        ev["sleep"] = 1.5
    return [s]


def body(text=None, **extra):
    b = {} if text is None else {"text": text}
    roll = r.random()
    if roll < 0.2:
        b["shell_elements"] = "triangles"
    elif roll < 0.3:
        b["shell_elements"] = "quads"
    if r.random() < 0.15:
        b["shell_elements_set"] = True
    b.update(extra)
    return json.dumps(b).encode(), "application/json"


def a_round():
    """The steps (method, body, content type, headers, Python's alone) and the provider's answers, in order."""
    steps, saved, asks = [], [], []
    for _ in range(r.randint(3, 7)):
        roll = r.random()
        if roll < 0.42 or not saved:
            w = words()
            steps.append(("PUT", *body(w), U))
            saved.append(w)
            asks.append(answer())
        elif roll < 0.57:
            w = saved[-1]
            steps.append(("PUT", *body(r.choice([w, w.replace("\n", "\r\n"), " " + w + "\n"])), U))
            asks.append(answer())
        elif roll < 0.67:
            steps.append(("PUT", *body(r.choice(saved)), U))
            asks.append(answer())
        elif roll < 0.77:
            steps.append(("GET", None, None, U))
        elif roll < 0.81:
            steps.append(("PUT", *r.choice([body(""), body(None), body("   \r\n")]), U))
        elif roll < 0.85:
            steps.append(("PUT", *body(words()), NOBODY))
        elif roll < 0.9:
            steps.append(("PUT", *r.choice([(json.dumps({"text": "Max element 5 mm \U0010fffd"}).encode(), "application/json"),(json.dumps({"text": "x" * 24_001}).encode(), "application/json"),
                                            (json.dumps({"text": 5}).encode(), "application/json"),
                                            (json.dumps({"text": "a", "shell_elements": "hex"}).encode(), "application/json"),
                                            (json.dumps({"text": "a", "shell_elements_set": "yes"}).encode(), "application/json"),
                                            (b"text=Max+element+5+mm", "application/x-www-form-urlencoded"),
                                            (b'{"text": "Max element 5 mm"', "application/json")]), U, True))
        else:
            steps.append(("PUT", *body(words(), shell_elements=r.choice(["triangles", "quads"]),
                                       shell_elements_set=r.random() < 0.5), U))
            asks.append(answer())
    steps = [s if len(s) == 5 else (*s, False) for s in steps]
    return steps, [spec for a in asks for spec in a]


def control(path, payload=None):
    req = urllib.request.Request(f"http://127.0.0.1:{FAKE}/_control/{path}",
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


def keys():
    return sorted(k.decode() for k in Q.keys("*") if b"rl:" not in k and b"ratelimit" not in k)


def counted():
    out = {}
    for k in Q.keys("*rl:*"):
        v = Q.get(k) if Q.type(k) == b"string" else None
        out[k] = int(v) if v and v.isdigit() else 0
    return out


def telemetry():
    out = {}
    for k in sorted(Q.keys("*inference*")):
        if Q.type(k) == b"list":
            out[k.decode()] = (Q.ttl(k) > 0, [{f: v for f, v in json.loads(x).items() if f not in TIMING}
                                              for x in Q.lrange(k, 0, -1)])
            Q.delete(k)
        else:
            out[k.decode()] = Q.type(k).decode()
    return out


def cache(clear=False):
    out = []
    for o in STORE.list_objects(BUCKET, prefix=CACHE_PREFIX, recursive=True):
        if clear:
            STORE.remove_object(BUCKET, o.object_name)
            continue
        rec = json.loads(STORE.get_object(BUCKET, o.object_name).read())
        rec.pop("stored_at", None)
        out.append((o.object_name, rec))
    return sorted(out, key=lambda x: x[0])


def ask(port, method, data, ctype, headers):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/organization/meshing-standard", data=data,
                                 method=method, headers={**headers, **({"Content-Type": ctype} if ctype else {})})
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    text = re.sub(r'"updated_at":"[^"]*"', '"updated_at":"[..]"', res.read().decode())
    return res.status, text


async def row(db):
    rows = await db.fetch("SELECT text, reading, shell_elements, shell_elements_set, updated_by FROM organization_meshing_standards "
                          "ORDER BY organization_id")
    out, bad = [], []
    for x in rows:
        reading = json.loads(x["reading"]) if isinstance(x["reading"], str) else x["reading"]
        if isinstance(reading, dict) and "read_at" in reading:
            at = reading.pop("read_at")
            if not (isinstance(at, str) and READ_AT.match(at)):
                bad.append(at)
        out.append((x["text"], reading, x["shell_elements"], x["shell_elements_set"], x["updated_by"]))
    return out, bad


def fallbacks():
    fb = e["FALLBACKS"]
    return [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "meshing-standard" in l]


async def side(db, port, steps, queue):
    proc = await asyncio.create_subprocess_exec(os.path.join(e["ROOT"], "rust", "tools", "db_reset.sh"))
    await proc.wait()
    cache(clear=True)
    control("script", {"responses": queue})
    telemetry()
    out = []
    for method, data, ctype, headers, _ in steps:
        k0, c0, f0 = set(keys()), counted(), len(fallbacks())
        answer_ = await asyncio.to_thread(ask, port, method, data, ctype, headers)
        await asyncio.sleep(0.25)
        k1, c1 = set(keys()), counted()
        log = control("log")
        # the headers that matter (credentials masked); the SDK's own platform headers (x-stainless-os and the rest,
        # "other_headers") name the client, not the request, and are left out as check_review_decision.sh leaves them
        asked = [(q["method"], q["path"], q.get("headers"), q.get("body")) for q in log["requests"]]
        stored, bad_at = await row(db)
        out.append({"answer": answer_, "row": stored, "asked": asked, "unused": log.get("unused"),
                    "added": sorted(k1 - k0), "removed": sorted(k0 - k1),
                    "counted": sum(n - c0.get(k, 0) for k, n in c1.items()), "telemetry": telemetry(),
                    "cache": cache(), "bad_read_at": bad_at, "proxied": len(fallbacks()) != f0})
    return out


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    bad, tally, steps_n, misplaced = 0, {}, 0, 0
    word_saves = rust_words = rust_model = rust_kept = slow_seen = 0
    t0 = time.time()
    rounds = [(PY, RS, *a_round()) for _ in range(int(e.get("ROUNDS", "40")))]
    if e.get("SLOW") == "1":
        # the servers whose own attempt outlives the save's 60 s: the save's wait is what ends the call
        rounds.append((SLOW_PY, SLOW_RS, [("PUT", *body("Max element 5 mm\nKeep the bolts tidy"), U, False)], slow()))
    for rnd, (py_port, rs_port, steps, queue) in enumerate(rounds):
        py = await side(db, py_port, steps, queue)
        rs = await side(db, rs_port, steps, queue)
        for i, (step, a, b) in enumerate(zip(steps, py, rs)):
            steps_n += 1
            method, data, _, headers, python_only = step
            words_ = method == "PUT" and headers is U and a["answer"][0] == 200 and \
                json.loads(a["answer"][1]).get("text")
            if words_:
                word_saves += 1
                if not b["proxied"]:
                    rust_words += 1
                    rust_model += bool(b["asked"])
                    rust_kept += not b["asked"]
            if py_port == SLOW_PY:
                slow_seen = (json.loads(a["answer"][1]).get("status"), len(a["asked"]), len(b["asked"]))
            key = f"{method} {a['answer'][0]} {'Python' if b['proxied'] else 'Rust'}"
            tally[key] = tally.get(key, 0) + 1
            same = {k: v for k, v in a.items() if k != "proxied"} == {k: v for k, v in b.items() if k != "proxied"}
            if a["bad_read_at"] or b["bad_read_at"]:
                same = False
            if b["proxied"] != python_only:
                misplaced += 1
                same = False
                print("MISPLACED round", rnd, "step", i, method, (data or b"")[:90], "proxied" if b["proxied"] else "answered by Rust")
            if not same:
                bad += 1
                if bad <= 8:
                    print("DIFF round", rnd, "step", i, method, (data or b"")[:90])
                    for k in a:
                        if a[k] != b[k] and k != "proxied":
                            print(f"   {k}: python {json.dumps(a[k], ensure_ascii=False)[:600]}")
                            print(f"   {k}: rust   {json.dumps(b[k], ensure_ascii=False)[:600]}")
    await db.close()
    print(f"steps {steps_n} in {time.time() - t0:.0f} s, differ {bad} (answered by the wrong side {misplaced}); word saves {word_saves}: Rust answered "
          f"{rust_words} ({rust_model} asked the model, {rust_kept} kept or replayed); slow stream (status, "
          f"provider requests python, rust): {slow_seen!r}; {tally}")
    if not rust_words or not rust_model:
        print("NOTHING CHECKED: Rust answered no word save, or none of its saves asked the model")
        return 1
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
DRIVER=$!
wait "$DRIVER"
