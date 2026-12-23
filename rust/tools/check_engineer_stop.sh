#!/usr/bin/env bash
# Stop through the front door: `POST /api/v1/chat/engineer/{session_id}/stop` (api/v1/chat.engineer_stop,
# application/chat_extras.request_stop). Before each ask the conversation's engineer state is written at random -
# the worker's turns line (turns.json), the newest message's pointer (owed.json) and its slot (reply/<key>.json), the
# kept plan (plan.json), the turns nobody typed (extras/unasked.json and their slots) - with missing, cut-off, non-dict
# and odd-valued records among them, timestamps around now so the running turn's own clock is crossed both ways. The
# same state is asked of the Python API alone and of the Rust front door: status and body must be the same bytes, and
# so must the stop each one keeps (extras/stop.json, its `at` aside). Needs the recording stack up and rust/app built
# (target/debug/run_api). Exit 0 when they agree and Rust left no stop to Python.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/engineer-stop-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/es-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/es-rust.log" 2>&1 & RS=$!
# the store goes back to the seed afterwards: what this check wrote must not reach the next check or a recording
trap 'kill $PY $RS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health

"$ROOT/.venv/bin/python" -I - <<'EOF'
import io, json, os, random, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
from minio import Minio
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 4)]
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-0000000000ff", "not-a-uuid",
          "0A5E0000-0000-4000-8000-000000000001", "0a5e00000000400080000000000000001"]
ODD = [float("nan"), 10 ** 25, "", None, True, [], {}, "x", -0.0, "\ud83d"]
r, bad, asked, seen, kept = random.Random(13), 0, 0, {}, {"stopped": 0, "not": 0}


def key(sid, name):
    return f"sessions/{sid}/engineer/{name}"


def put(k, value):
    raw = value if isinstance(value, bytes) else json.dumps(value).encode("utf-8", "surrogatepass")
    store.put_object(BUCKET, k, io.BytesIO(raw), len(raw))


def drop(k):
    try:
        store.remove_object(BUCKET, k)
    except Exception:  # noqa: BLE001 - not there
        pass


def get(k):
    try:
        return store.get_object(BUCKET, k).read()
    except Exception:  # noqa: BLE001 - not there
        return None


def kept_stop(sid):
    raw = get(key(sid, "extras/stop.json"))
    drop(key(sid, "extras/stop.json"))
    if raw is None:
        return None
    got = json.loads(raw)
    return {k: v for k, v in got.items() if k != "at"} if isinstance(got, dict) else got


def ask(port, sid):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/engineer/{sid}/stop", data=b"", method="POST",
                                 headers={"X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


def odd(v):
    """A copy with a leaf swapped for an odd value now and then."""
    v = json.loads(json.dumps(v))
    if r.random() < 0.3:
        into, path = v, []
        while isinstance(into, (dict, list)) and into:
            k = r.choice(list(into)) if isinstance(into, dict) else r.randrange(len(into))
            path.append((into, k)); into = into[k]
        if path:
            holder, k = path[r.randrange(len(path))]
            holder[k] = r.choice(ODD)
    return v


def keep(k, value):
    """Written as is, odd, cut off, not a dict, or not there."""
    pick = r.random()
    if value is None or pick < 0.12:
        return drop(k)
    if pick < 0.17:
        return put(k, json.dumps(value).encode()[:-2])
    if pick < 0.21:
        return put(k, r.choice([b"[1, 2]", b"null", b'"text"', b"{not json"]))
    put(k, odd(value))


def seed(sid):
    now = time.time()
    ago = lambda: now - r.choice([1, 20, 90, 299, 301, 600, 1799, 1801, 3600, 86400, -30])
    ks = [f"k{i}" for i in range(r.randint(0, 4))]
    turns = [{"key": k, "began": ago(), **({"ended": ago(), "status": r.choice(["done", "failed", "stopped"])}
                                            if r.random() < 0.5 else {}), **({"kind": "study round"} if r.random() < 0.2 else {})}
             for k in ks]
    line = {"turns": turns, **({"running": {"key": r.choice(ks + ["kz"]), "at": ago()}} if r.random() < 0.6 else {})}
    keep(key(sid, "turns.json"), line if r.random() < 0.9 else None)
    newest = r.choice(ks + ["kn"])
    keep(key(sid, "owed.json"), {"key": newest, "since": ago(), "asked": ks + [newest]} if r.random() < 0.8 else None)
    keep(key(sid, f"reply/{newest}.json"),
         {"key": newest, "status": r.choice(["queued", "thinking", "done", "failed", "stopped"]),
          **({"reply": "Done.", "ended": ago()} if r.random() < 0.4 else {}), "at": ago()} if r.random() < 0.8 else None)
    keep(key(sid, "plan.json"), {"key": newest, "plan": "Tet 2 mm", "card": True, "proceed": r.random() < 0.5, "at": ago()}
         if r.random() < 0.5 else None)
    us = [f"u{i}" for i in range(r.randint(0, 4))]
    keep(key(sid, "extras/unasked.json"), us + ([r.choice(["", 5, None, "u-missing"])] if r.random() < 0.2 else []))
    for u in us:
        keep(key(sid, f"extras/unasked-{u}.json"),
             {"kind": r.choice(["study round", "card press", "follow-up"]), "at": ago(),
              **({"reply": "done", "status": "done", "ended": ago()} if r.random() < 0.5 else {})})


for rnd in range(int(os.environ.get("ROUNDS", "150"))):
    sids = OWN + ([r.choice(OTHERS)] if rnd % 5 == 0 else [])
    for sid in sids:
        if sid in OWN:
            seed(sid)
        # the id as the route reads it (uuid.UUID: an upper-case spelling is the same session)
        try:
            canon = str(uuid.UUID(sid))
        except ValueError:
            canon = None
        held = canon in OWN
        stale = kept_stop(canon) if held else None
        if stale is not None:
            bad += 1
            print("STALE stop.json before the ask", rnd, sid, stale)
        py = ask(18100, sid)
        py_kept = kept_stop(canon) if held else None
        rs = ask(18200, sid)
        rs_kept = kept_stop(canon) if held else None
        asked += 1
        seen[py[0]] = seen.get(py[0], 0) + 1
        if py[0] == 200:
            kept["stopped" if json.loads(py[2]).get("stopping") else "not"] += 1
        if (py, py_kept) != (rs, rs_kept):
            bad += 1
            if bad < 12:
                print("DIFF", rnd, sid, "\n  python", py, py_kept, "\n  rust  ", rs, rs_kept)
print(f"asked {asked}, statuses {seen}, answers {kept}, differ {bad}")
fb = os.environ["FALLBACKS"]
left = [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/stop" in l]
print("stops left to Python", left[:5])
sys.exit(1 if bad or left else 0)
EOF
