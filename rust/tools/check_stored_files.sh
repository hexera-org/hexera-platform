#!/usr/bin/env bash
# Stored-file routes through the front door (mesh report, surface VTK, sign-off page, section volume):
# the replay compares these bodies as text, so this compares them byte for byte. Each path is asked of
# the Python API alone and of the Rust front door, with and without gzip; status, Content-Type,
# Content-Disposition, Content-Encoding and the body's sha256 must be identical. The front door's
# fallback log must then name none of the paths Rust is meant to answer (a refusal before counting,
# such as a missing ?check=, is proxied on purpose and listed in PROXIED).
# Then a stored payload is rewritten with what json.dumps can write and strict JSON cannot hold (NaN, infinities, long
# integers, half of a surrogate pair) in random places, and every route that reads it is asked of both.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE"
LOGS=${CHECK_TMP:-${TMPDIR:-/tmp}}
FALLBACKS="$LOGS/stored-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "http://127.0.0.1:$1/health" >/dev/null && return 0; sleep 1; done; return 1; }
# a server left listening on a check port would answer in place of the one this run starts
# (a server a check before this one stopped gets ten seconds to let its port go)
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/sf-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/sf-rust.log" 2>&1 & RS=$!
trap 'kill $PY $RS 2>/dev/null || true' EXIT
wait_ready 18100; wait_ready 18200

FALLBACKS="$FALLBACKS" "$ROOT/.venv/bin/python" -I - <<'EOF'
import hashlib, os, sys, urllib.error, urllib.request
J1, J2 = "0a10b000-0000-4000-8000-000000000001", "0a10b000-0000-4000-8000-000000000002"
J11 = "0a10b000-0000-4000-8000-000000000011"
S = "/api/v1/simulation/"
PATHS = [S + J1 + "/report.html", S + J2 + "/report.html", S + J11 + "/report.html",
         S + J1 + "/surface.vtk", S + J2 + "/surface.vtk",
         S + J1 + "/signoff.html?check=nastran", S + J1 + "/signoff.html?check=abaqus",
         S + J1 + "/signoff.html?check=bogus", S + J2 + "/signoff.html?check=nastran",
         S + J1 + "/section.bin"]
PROXIED = [S + J1 + "/signoff.html", S + J1 + "/signoff.html?check=nastran&check=abaqus"]
def ask(port, path, gzip):
    headers = {"X-User-Id": "recorder-user", "Accept-Encoding": "gzip" if gzip else "identity"}
    try:
        r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers))
    except urllib.error.HTTPError as e:
        r = e
    body = r.read()
    h = r.headers
    return (r.status, h.get("Content-Type"), h.get("Content-Disposition"), h.get("Content-Encoding"),
            hashlib.sha256(body).hexdigest(), len(body))
bad = 0
for path in PATHS + PROXIED:
    for gzip in (False, True):
        py, rs = ask(18100, path, gzip), ask(18200, path, gzip)
        ok = py == rs
        bad += not ok
        print("SAME" if ok else "DIFF", "gzip" if gzip else "plain", rs[0], rs[5], path.replace(S, ""))
        if not ok:
            print("   python", py); print("   rust  ", rs)
# odd payloads: the worker writes them with plain json.dumps, and Python's json.loads reads them back
import copy, io, json, random
from minio import Minio
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
ODD = [float("nan"), float("inf"), float("-inf"), 10 ** 25, -(10 ** 19), 2 ** 63, "a\ud800b", -0.0, 1e400, 5e-324, True, None, "", {}, []]
def leaves(v, at=()):
    for k, x in (v.items() if isinstance(v, dict) else enumerate(v)):
        yield (*at, k)
        if isinstance(x, (dict, list)):
            yield from leaves(x, (*at, k))
for job, name, views in ((J1, "viewer.json", ["", "/report.html", "/surface.vtk", "/surface", "/signoff.html?check=nastran"]),
                         (J2, "repair_viewer.json", ["/repair/surfaces"])):
    key = f"jobs/{job}/{name}"
    whole = json.loads(store.get_object(BUCKET, key).read())
    places, r, seen = list(leaves(whole)), random.Random(7), {}
    for n in range(400 if job == J1 else 100):
        doc = copy.deepcopy(whole)
        for _ in range(r.choice((1, 1, 2, 5))):
            *up, last = r.choice(places)
            try:
                into = doc
                for k in up:
                    into = into[k]
                # the broken text only where the worker writes text: it puts none among the numbers
                into[last] = r.choice(ODD if isinstance(into[last], str) else [x for x in ODD if x != "a\ud800b"])
            except (KeyError, IndexError, TypeError):
                pass
        raw = json.dumps(doc, sort_keys=True).encode()
        if n % 30 == 29:
            raw = raw[:-2]  # a cut-off file
        store.put_object(BUCKET, key, io.BytesIO(raw), len(raw))
        for view in views:
            py, rs = ask(18100, S + job + view, False), ask(18200, S + job + view, False)
            seen[(view, py[0])] = seen.get((view, py[0]), 0) + 1
            if py != rs:
                bad += 1
                if bad < 12:
                    print("DIFF odd", view, n, "python", py, "rust", rs)
                    open(os.environ["FALLBACKS"] + f".odd-{n}.json", "wb").write(raw)
    print("SAME odd payloads" if not bad else "odd payloads", name, sorted(seen.items()))
log = open(os.environ["FALLBACKS"]).read() if os.path.exists(os.environ["FALLBACKS"]) else ""
proxied = {line.split(" ", 1)[-1] for line in log.splitlines()}
for path in PATHS:
    if path in proxied:
        bad += 1
        print("PROXIED, expected Rust:", path)
print("fallback lines:", len(log.splitlines()))
sys.exit(1 if bad else 0)
EOF
