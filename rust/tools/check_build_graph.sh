#!/usr/bin/env bash
# A build's graph through the front door: `GET /parts/{sid}/builds/{n}/graph` (api/v1/workspace/builds.build_graph).
# The records it reads are rewritten at random before each round - the run's trace (build_trace_key), the part's
# geometry check (scout.json), the run's event log (the Redis list the run box replays), the run's stage-view index
# and the check views stored beside the scout - from the graph's own recorded inputs (rust/build-graph-rs), with
# missing, cut-off, non-dict and odd-valued ones among them. Every build of every seeded part is then asked of the
# Python API alone and of the Rust front door, and so is each study's graph (studies.study_graph, family_of): status, Content-Type and body must be the same bytes, a signed link's
# date and signature and a live build's `now` aside. Needs the recording stack up and rust/app built
# (target/debug/run_api). Exit 0 when they agree and Rust left no graph to Python.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/build-graph-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/bg-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/bg-rust.log" 2>&1 & RS=$!
# the store and Redis go back to the seed afterwards: what this check wrote must not reach the next check or the replay
trap 'kill $PY $RS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health

"$ROOT/.venv/bin/python" -I - <<'EOF'
import io, json, os, random, re, sys, urllib.error, urllib.request
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, "src")
import redis
from minio import Minio
from meshpipeline.artifact_keys import build_trace_key, stage_looks_key, stage_views_index_key
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
red = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = os.environ.get("REDIS_KEY_PREFIX", "")
PARTS = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 8)]
SIGNED = re.compile(rb"(X-Amz-Date=|X-Amz-Signature=|X-Amz-Credential=minioadmin%2F)[0-9A-Za-z]+")
NOW = re.compile(rb'"now":"[^"]*"')
SAMPLES = [json.loads(line)["kwargs"] for line in open("rust/build-graph-rs/inputs.jsonl")
           if line.strip() and json.loads(line)["fn"] == "graph_of" and json.loads(line).get("kwargs")]
ODD = [float("nan"), float("inf"), 10 ** 25, -(10 ** 19), "", None, True, [], {}, "x", -0.0, 5e-324]
r, bad, asked, seen = random.Random(11), 0, 0, {}
handed, study_asks = 0, 0
FB = os.environ["FALLBACKS"]
proxied = lambda: sum(1 for _ in open(FB)) if os.path.exists(FB) else 0
rich = {"nodes>3": 0, "log lines": 0, "repair node": 0, "light views": 0, "check node": 0, "live": 0}


def ask(port, path):
    try:
        res = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}",
                                                            headers={"X-User-Id": "recorder-user"}), timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), NOW.sub(b'"now":"[..]"', SIGNED.sub(rb"\1[..]", res.read()))


def put(key, value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode()
    store.put_object(BUCKET, key, io.BytesIO(raw), len(raw))


def drop(key):
    try:
        store.remove_object(BUCKET, key)
    except Exception:  # noqa: BLE001 - not there
        pass


def odd(v):
    """A copy with a few leaves swapped for what json.dumps writes and strict JSON cannot hold, or odd types."""
    v = json.loads(json.dumps(v))
    for _ in range(r.choice((0, 0, 1, 3))):
        into, path = v, []
        while isinstance(into, (dict, list)) and into:
            k = r.choice(list(into)) if isinstance(into, dict) else r.randrange(len(into))
            path.append((into, k)); into = into[k]
        if path:
            holder, k = path[r.randrange(len(path))]
            holder[k] = r.choice(ODD)
    return v


def record(value):
    """How a record is kept this round: as written, odd, cut off, not a dict, or not there."""
    pick = r.random()
    if pick < 0.12:
        return None
    if pick < 0.18:
        return json.dumps(value).encode()[:-3]
    if pick < 0.22:
        return r.choice([b"[1, 2]", b"null", b'"text"', b"{not json"])
    return odd(value) if pick < 0.5 else value


builds = {}
for sid in PARTS:
    st, _, body = ask(18100, f"/api/v1/parts/{sid}/builds")
    got = json.loads(body) if st == 200 else {}
    rows = got.get("builds", got) if isinstance(got, dict) else got
    builds[sid] = sorted({b.get("number") for b in rows or [] if isinstance(b, dict)} - {None})
    jobs = {b.get("job_id") for b in rows or [] if isinstance(b, dict) and b.get("job_id")}
    builds[sid + ":jobs"] = sorted(jobs)
print("builds", {k: v for k, v in builds.items() if not k.endswith(":jobs")})
JOBS = sorted({j for k, v in builds.items() if k.endswith(":jobs") for j in v})

for rnd in range(int(os.environ.get("ROUNDS", "40"))):
    for job in JOBS:
        s = r.choice(SAMPLES)
        # the index names the trace's own rounds (and some it does not), each with a few of the files
        tr = s.get("trace") if isinstance(s.get("trace"), dict) else {}
        ids = [b.get("id") for b in (tr.get("builds") if isinstance(tr.get("builds"), list) else [])
               if isinstance(b, dict) and isinstance(b.get("id"), str) and b.get("id")]
        index = {str(i): {f: r.choice([1200, 1200, True, 2.5, "9", 10 ** 20])
                          for f in r.sample(["surface", "volume_cut", "far_field", "layers", "other"], r.randint(1, 5))}
                 for i in ids + [f"b{k}" for k in range(r.randint(0, 2))]}
        index |= r.choice([{}, {"../x": {"surface": 1}}, {"b9": [1]}])
        # how Opus chose to picture each step (render/stage_looks): the part's CAD steps, and each round's
        look = lambda: r.choice([{"view": "iso", "zoom": 1.2}, {"cut": {"axis": "z", "at": 0.5}}, {"side": "top"}, "odd", None])
        looks = {b: {step: look() for step in r.sample(["cad", "surface", "volume", "layers", "far_field", "quality", "nope"],
                                                        r.randint(0, 4))}
                 for b in ["part"] + ids + [f"b{k}" for k in range(r.randint(0, 1))]}
        looks |= r.choice([{}, {"b9": [1]}, {"b8": "x"}])
        for key, value in ((build_trace_key(job), s.get("trace")), (stage_views_index_key(job), index),
                           (stage_looks_key(job), looks)):
            kept = record(value) if value is not None else None
            if kept is None:
                drop(key)
            else:
                put(key, kept)
        log = PREFIX + f"jobs:{job}:eventlog"
        red.delete(log)
        events = [e if isinstance(e, str) else json.dumps(odd(e) if r.random() < 0.3 else e) for e in s.get("events") or []]
        if r.random() < 0.1:
            events.append(b"\xff\xfe not text")
        if events and r.random() < 0.85:
            red.rpush(log, *events)
    for sid in PARTS:
        g = f"sessions/{sid}/geometry_check/"
        s = r.choice(SAMPLES)
        check = s.get("check") or {}
        if r.random() < 0.4:
            check = {**check, "snapshots": r.choice([["a.png"], [], None, {"x": 1}, "y"])}
        kept = record(check)
        drop(g + "scout.json") if kept is None else put(g + "scout.json", kept)
        for name in ("skin.json", "edge_health.json"):
            drop(g + name) if r.random() < 0.4 else put(g + name, {"kept": True})
        studies = [x.get("id") for x in (json.loads(ask(18100, f"/api/v1/parts/{sid}/studies")[2] or b"{}").get("studies") or [])]
        paths = [f"/api/v1/parts/{sid}/builds/{n}/graph" for n in builds[sid] + [999]]
        paths += [f"/api/v1/parts/{sid}/studies/{s}/graph" for s in studies + ["st-none"]]
        for path in paths:
            if "/studies/" in path:
                # a running study's graph reaps it (get_study writes): Python's by design. Rust is asked first; one it
                # handed over is Python's own answer, and asking Python again would read what the first ask wrote
                before = proxied()
                rs = ask(18200, path)
                if proxied() > before:
                    handed += 1
                    continue
                study_asks += 1
                py = ask(18100, path)
            else:
                py, rs = ask(18100, path), ask(18200, path)
            asked += 1
            seen[py[0]] = seen.get(py[0], 0) + 1
            if py[0] == 200:
                g = json.loads(py[2])
                nodes = g.get("nodes") or []
                said = json.dumps(nodes)
                rich["nodes>3"] += len(nodes) > 3
                rich["log lines"] += '"log"' in said
                rich["repair node"] += any(x.get("id") == "repair" for x in nodes)
                rich["light views"] += "/stage-views/" in said
                rich["check node"] += any(x.get("id") == "check" for x in nodes)
                rich["live"] += bool(g.get("live"))
                rich["looks"] = rich.get("looks", 0) + ('"look"' in said)
            if py != rs:
                bad += 1
                if bad < 12:
                    print("DIFF", rnd, path, "\n  python", py[0], py[2][:600], "\n  rust  ", rs[0], rs[2][:600])
# take away everything this check wrote (db_reset, run on exit, puts the seed's own objects back)
for job in JOBS:
    drop(build_trace_key(job)); drop(stage_views_index_key(job)); drop(stage_looks_key(job))
    red.delete(PREFIX + f"jobs:{job}:eventlog")
for sid in PARTS:
    for name in ("scout.json", "skin.json", "edge_health.json"):
        drop(f"sessions/{sid}/geometry_check/{name}")
print(f"asked {asked}, statuses {seen}, differ {bad}")
print("graphs compared with", rich)
fb = os.environ["FALLBACKS"]
left = [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/builds/" in l and "/graph" in l]
print(f"study graphs compared {study_asks}, a running study's handed to Python {handed}")
print("graphs left to Python", left[:5])
sys.exit(1 if bad or left else 0)
EOF
