#!/usr/bin/env bash
# The multipart upload (POST /api/v1/upload/step-file) end to end: the same sequence of uploads, from a fresh database
# each time, against the Python API alone (the CAD read in process) and against the Rust front door, which reads the
# form (one shape: upload_step_file.rs), keeps the route (credential, name, quota and session, the empty file, the
# write-ahead intent, the object stored as minio-py stores it, the source transaction, the greeting) and asks the
# geometry service (runtime/geometry_service.py, ADR-012) for the content check, digest and unit evidence of the
# uploaded bytes (`upload_check`, the bytes as its body) and for the scout (`start_scout`).
# Uploads: a STEP (unit declared), an STL from a caller with no organisation, a 6.8 MB STL (stored in two parts, as
# minio-py stores it), an empty file, a non-geometry file, refused names, a file named without an extension, a form
# with no `file` part, a JSON body, part header lines of 4223 and 4224 bytes; and five requests the front door leaves to
# Python (part header lines of 4225 bytes, python-multipart's 400; a form with a text field too, LF line ends, a body
# past the size limit: Python's 413).
# Compared per step: status and body (ids numbered by first appearance), the rows written (chat_sessions,
# geometry_sources, geometry_interpretations, source_object_cleanups, all columns but their timestamps), every stored
# source object (size, ETag, Content-Type, sha256 of its bytes), the session's stored check markers (clock fields
# blanked) and the Celery messages queued in Redis. Then the requests left to Python must be exactly the five.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
SF_ENV="$(mktemp -p "$LOGS" upload-step-file-env.XXXX)"
{ grep -v '^GEOMETRY_SERVICE_' "$ENV_FILE"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'
  echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; } > "$SF_ENV"
set -a; . "$SF_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$SF_ENV"
# the 500 MB body is spooled by Starlette (and the front door) to TMPDIR: keep it on disk
SPOOL="$LOGS/step-file-spool"; mkdir -p "$SPOOL"; export TMPDIR="$SPOOL"
FALLBACKS="$LOGS/upload-step-file-fallbacks.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done
rm -f "$FALLBACKS"

"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/sf-python.log" 2>&1 & PY=$!
GEOMETRY_SERVICE_PORT=18300 "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/sf-service.log" 2>&1 & GS=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/sf-rust.log" 2>&1 & RS=$!
trap 'kill $PY $GS $RS 2>/dev/null || true; rm -f "$SF_ENV"; rm -rf "$SPOOL"' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done

ROOT="$ROOT" FALLBACKS="$FALLBACKS" SPOOL="$SPOOL" "$ROOT/.venv/bin/python" -I - <<'PY'
import base64, hashlib, http.client, json, os, re, struct, subprocess, sys
from minio import Minio

ROOT, SPOOL = os.environ["ROOT"], os.environ["SPOOL"]
STEP = open(os.path.join(ROOT, "tests/fixtures/geometry/plate_with_hole_2d.step"), "rb").read()
C = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0), (0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)]
Q = [(0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (0, 4, 7, 3)]
STL = ("solid cube\n" + "".join(
    "  facet normal 0 0 0\n    outer loop\n" + "".join("      vertex %g %g %g\n" % C[i] for i in t)
    + "    endloop\n  endfacet\n" for a, b, c, d in Q for t in ((a, b, c), (a, c, d))) + "endsolid cube\n").encode()
# a flat 260 x 260 grid as binary STL: 6.8 MB, more than one of minio-py's 5 MiB parts
N = 260
BIG = b"grid".ljust(80, b" ") + struct.pack("<I", 2 * N * N) + b"".join(
    struct.pack("<12fH", 0, 0, 1, *t[0], *t[1], *t[2], 0)
    for i in range(N) for j in range(N)
    for t in (((i, j, 0), (i + 1, j, 0), (i + 1, j + 1, 0)), ((i, j, 0), (i + 1, j + 1, 0), (i, j + 1, 0))))
HUGE = os.path.join(SPOOL, "huge.step")
with open(HUGE, "wb") as fh:
    fh.truncate(500 * 1024 * 1024 + 1)  # sparse: one byte past the limit
U, NOBODY = "recorder-user", "nobody@example.com"
BND = "----hexeraCheckBoundary7MA4YWxkTrZu0gW"
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"),
              access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False,
              region=os.environ.get("MINIO_REGION", "us-east-1"))


def form(parts, eol=b"\r\n"):
    """A multipart body as a browser sends it: (field name, filename or None, content type or None, content)."""
    out = b""
    for name, filename, ctype, content in parts:
        cd = f'Content-Disposition: form-data; name="{name}"'.encode()
        if filename is not None:
            cd += b'; filename="' + filename.encode() + b'"'
        out += b"--" + BND.encode() + eol + cd + eol + (b"Content-Type: " + ctype.encode() + eol if ctype else b"")
        out += eol + content + eol
    return out + b"--" + BND.encode() + b"--" + eol


MP = f"multipart/form-data; boundary={BND}"
OCT = "application/octet-stream"


def padded(line):
    """A part content type whose header line (`Content-Type: ...`) is `line` bytes long."""
    return "application/octet-stream; pad=" + "x" * (line - 44)


def named(line):
    """A filename whose header line (`Content-Disposition: form-data; name="file"; filename="..."`) is `line` bytes."""
    return "p" * (line - 61) + ".step"


# (label, user, content type, body or ("file", path) for the huge one)
STEPS = [
    ("a STEP (unit declared: interpretation)", U, MP, form([("file", "Plate v2.STEP", OCT, STEP)])),
    ("an STL, no organisation (owner scoped)", NOBODY, MP, form([("file", "fin.stl", "model/stl", STL)])),
    ("a 6.8 MB STL (stored in two parts)", U, MP, form([("file", "grid.stl", None, BIG)])),
    ("the same STEP again (same bytes, same owner)", U, MP, form([("file", "plate.step", OCT, STEP)])),
    ("an empty file (422, the session stays)", U, MP, form([("file", "empty.step", OCT, b"")])),
    ("a non-geometry .step (refused by the content check)", U, MP,
     form([("file", "notes.step", OCT, b"these are meeting notes, not a STEP file\n")])),
    ("a SolidWorks part (refused by name)", U, MP, form([("file", "part.SLDPRT", OCT, STEP)])),
    ("a zip (refused by name)", U, MP, form([("file", "model.zip", OCT, b"PK\x03\x04")])),
    ("a STEP named without an extension (named by its bytes)", U, MP, form([("file", "bracket", OCT, STEP)])),
    ("a unicode name", U, MP, form([("file", "W\u00e4rmetauscher \u2713.stp", OCT, STEP)])),
    ("no `file` part (422)", U, MP, form([("upload", "x.step", OCT, STEP)])),
    ("a JSON body (422)", U, "application/json", b'{"file": "x.step"}'),
    ("no credential header, empty form (dev-user, 422)", None, MP, form([("other", "x.step", OCT, b"x")])),
    # a part header line at, below and past python-multipart's 4224 bytes (past it: Python's 400)
    ("a Content-Type line of 4223 bytes", NOBODY, MP, form([("file", "pad.step", padded(4223), STEP)])),
    ("a Content-Type line of 4224 bytes", NOBODY, MP, form([("file", "pad.step", padded(4224), STEP)])),
    ("a Content-Disposition line of 4224 bytes", NOBODY, MP, form([("file", named(4224), OCT, STEP)])),
    ("LEFT: a Content-Type line of 4225 bytes (400)", NOBODY, MP, form([("file", "pad.step", padded(4225), STEP)])),
    ("LEFT: a Content-Disposition line of 4225 bytes (400)", NOBODY, MP, form([("file", named(4225), OCT, STEP)])),
    # left to Python, by shape or size
    ("LEFT: a text field beside the file", U, MP, form([("file", "plate.step", OCT, STEP), ("note", None, None, b"hi")])),
    ("LEFT: LF line ends", U, MP, form([("file", "plate.step", OCT, STEP)], eol=b"\n")),
    ("LEFT: a body past the size limit (413)", U, MP, ("file", HUGE)),
]
LEFT = sum(1 for s in STEPS if s[0].startswith("LEFT"))


def send(port, user, ctype, body):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=900)
    headers = {"Content-Type": ctype}
    if user:
        headers["X-User-Id"] = user
    if isinstance(body, tuple):
        # the huge file inside a form, streamed: the form's head, the file, its close
        head = (b"--" + BND.encode() + b'\r\nContent-Disposition: form-data; name="file"; filename="huge.step"\r\n\r\n')
        tail = b"\r\n--" + BND.encode() + b"--\r\n"
        size = os.path.getsize(body[1])
        headers["Content-Length"] = str(len(head) + size + len(tail))
        conn.putrequest("POST", "/api/v1/upload/step-file")
        for k, v in headers.items():
            conn.putheader(k, v)
        conn.endheaders()
        conn.send(head)
        with open(body[1], "rb") as fh:
            while chunk := fh.read(8 * 1024 * 1024):
                conn.send(chunk)
        conn.send(tail)
    else:
        conn.request("POST", "/api/v1/upload/step-file", body=body, headers=headers)
    r = conn.getresponse()
    return r.status, r.read().decode()


def psql(sql):
    return subprocess.run(["docker", "exec", "hexera-record-postgres-1", "psql", "-tA", "-U", "meshpipeline", "-d",
                           "meshpipeline", "-c", sql], check=True, capture_output=True, text=True).stdout.strip()


def rows(since):
    out = {}
    for table, drop, extra in (
            ("chat_sessions", "'created_at' - 'updated_at'", "jsonb_build_object('updated_after_created', t.updated_at >= t.created_at)"),
            ("geometry_sources", "'created_at'", "'{}'::jsonb"),
            ("geometry_interpretations", "'created_at'", "'{}'::jsonb"),
            ("source_object_cleanups", "'created_at' - 'updated_at' - 'next_attempt_at'",
             "jsonb_build_object('held', t.next_attempt_at IS NOT NULL)")):
        out[table] = json.loads(psql(f"SELECT coalesce(json_agg((to_jsonb(t) - {drop}) || {extra} ORDER BY t.created_at), "
                                     f"'[]'::json) FROM {table} t WHERE t.created_at > '{since}'"))
    return out


def objects(table_rows):
    """Every intent's object, in the intents' order (a list: a dict keyed by raw ids would sort differently per run)."""
    found = []
    for r in table_rows["source_object_cleanups"]:
        key = r["object_key"]
        try:
            st = store.stat_object(BUCKET, key)
            data = store.get_object(BUCKET, key).read()
            found.append([key, {"size": st.size, "etag": st.etag, "content_type": st.content_type,
                                "sha256": hashlib.sha256(data).hexdigest()}])
        except Exception as exc:  # noqa: BLE001 - absent
            found.append([key, {"absent": type(exc).__name__}])
    return found


def markers(session_id):
    found = {}
    for o in store.list_objects(BUCKET, prefix=f"sessions/{session_id}/", recursive=True):
        raw = store.get_object(BUCKET, o.object_name).read()
        try:
            doc = json.loads(raw)
        except ValueError:
            doc = {"bytes": len(raw)}
        if isinstance(doc, dict):
            doc = {k: ("<clock>" if k in ("written_at", "since", "at") else v) for k, v in doc.items()}
        found[o.object_name.replace(session_id, "<session>")] = doc
    return found


def redis(*args):
    return subprocess.run(["docker", "exec", "hexera-record-redis-1", "redis-cli", *args], check=True,
                          capture_output=True, text=True).stdout


def queued():
    out = {}
    for key in sorted(redis("--scan").split()):
        if redis("TYPE", key).strip() != "list" or key.startswith("job:"):
            continue
        msgs = []
        for line in redis("LRANGE", key, "0", "-1").splitlines():
            try:
                m = json.loads(line)
                body = (json.loads(base64.b64decode(m["body"])) if m.get("properties", {}).get("body_encoding") == "base64"
                        else m.get("body"))
                msgs.append({"task": m.get("headers", {}).get("task"), "body": body})
            except (ValueError, KeyError, TypeError):
                msgs.append({"raw": line})
        out[key] = list(reversed(msgs))
    return out


def run(port):
    subprocess.run([os.path.join(ROOT, "rust", "tools", "db_reset.sh")], check=True)
    since = psql("SELECT now()")
    out = []
    for label, user, ctype, body in STEPS:
        status, text = send(port, user, ctype, body)
        effects = {}
        try:
            sid = json.loads(text).get("session_id")
        except (ValueError, AttributeError):
            sid = None
        if sid:
            effects["markers"] = markers(sid)
        effects["rows"] = rows(since)
        effects["objects"] = objects(effects["rows"])
        effects["queued"] = queued()
        out.append([status, text, json.dumps(effects, sort_keys=True, ensure_ascii=False)])
    seen = {}

    def number(m):
        u = m.group(0).lower()
        if u[8:24] == "-0000-4000-8000-":
            return u  # seeded / made-up fixed ids stay as they are
        return seen.setdefault(u, f"<id-{len(seen) + 1}>")
    pat = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
    return [[s, pat.sub(number, t), pat.sub(number, e)] for s, t, e in out]


py = run(18100)
open(os.environ["FALLBACKS"], "w").close()  # only the front door's run counts
rs = run(18200)
bad = 0
for (label, _, _, _), a, b in zip(STEPS, py, rs):
    same = a == b
    bad += not same
    print("SAME" if same else "DIFF", b[0], label, "|", b[1][:140])
    if not same:
        for name, x, y in (("status", a[0], b[0]), ("body", a[1], b[1]), ("effects", a[2], b[2])):
            if x != y:
                print(f"   {name} python:", x if name != "effects" else x[:4000])
                print(f"   {name} rust:  ", y if name != "effects" else y[:4000])
big = next(i for i, s in enumerate(STEPS) if s[0].startswith("a 6.8 MB"))
print(f"--- stored objects after '{STEPS[big][0]}' (rust):", json.dumps(json.loads(rs[big][2])["objects"]))
log = [line for line in open(os.environ["FALLBACKS"]).read().splitlines() if line.strip()]
if len(log) != LEFT:
    bad += 1
    print(f"DIFF fallbacks: {len(log)} requests left to Python, {LEFT} expected:", *log[:10], sep="\n   ")
else:
    print(f"SAME fallbacks ({LEFT} left to Python, as expected)")
sys.exit(1 if bad else 0)
PY
