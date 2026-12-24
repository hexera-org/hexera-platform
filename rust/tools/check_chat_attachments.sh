#!/usr/bin/env bash
# A file attached in the chat or notes box through the front door: `POST /api/v1/chat/attachments` (api/v1/chat.py
# chat_attachment, application/chat_attachments.accept; rust/app/src/units/chat_attachments.rs, which reads the form,
# keeps the credential, the session, the run and count checks, the refusals by bytes (chat-attachment-rules-rs), the
# store writes and the locked index entry, and asks the geometry service - runtime/geometry_service.py, ADR-012 - to
# read every file that is read: `attachment_read`, Python's own `chat_attachments.read`, PIL's re-encode and pypdf's
# text included). Before each ask the session is written at random: its run (none, one going, one ended), its words
# (Opus's route set or plain), its attachment index (none, a few, 29, 30, not an object). Files are made here: JPEG,
# PNG (RGB, RGBA, P with transparency, L, LA, 16-bit), WEBP (lossy, lossless with alpha), GIF, BMP, EXIF-rotated and
# CMYK JPEGs, a broken PNG, a pixel bomb, a picture past 10 MB, files kept past one minio-py part (a noise picture's
# re-encoding, text and CSV of 2 to 4 parts, a Word file and a PDF with text past 5 MiB: multipart uploads), PDFs with and without text, locked, long and broken, Word files (with text, empty, no body, broken zips),
# text (plain, BOM, unicode, CSV, Markdown, past 40000 characters, a saved email, blank, binary, SVG, HTML), files
# past 5 MB and past 20 MB, the empty file; names odd and plain; malformed and odd forms; callers by header (the
# owner, a colleague in the same organisation, another tenant), by API key (no plan, team plan) and none. The same
# request goes to the Python API alone and to the Rust front door, the state put back between the two: status and
# body (attachment ids numbered), the session's row (its index with ids numbered and the new entries' clock blanked,
# whether updated_at moved), every object under the session's attachments folder (size, content type, sha256, ETag), the
# API keys' last use and the rate limiter's counts must be the same. Then a second Rust front door with no geometry
# service deployed answers NOGS_ROUNDS asks (it reads no file: those go to Python before counting), and a third whose
# service is down DOWN_ROUNDS (a file to read goes to Python after counting, the count given back). The tally says how
# many Rust answered, by outcome, and why it handed the rest to Python. SEED, ROUNDS, NOGS_ROUNDS. Needs the
# recording stack up. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
CA_ENV="$(mktemp -p "$LOGS" chat-attachments-env.XXXX)"
NOGS_ENV="$(mktemp -p "$LOGS" chat-attachments-nogs-env.XXXX)"
DOWN_ENV="$(mktemp -p "$LOGS" chat-attachments-down-env.XXXX)"
grep -v '^GEOMETRY_SERVICE_' "$ENV_FILE" > "$NOGS_ENV"
{ cat "$NOGS_ENV"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; } > "$CA_ENV"
{ cat "$NOGS_ENV"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18399'; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; } > "$DOWN_ENV"
set -a; . "$CA_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$CA_ENV" FALLBACKS="$LOGS/chat-attachments-fallbacks.log" ROOT CHECK_TMP="$LOGS"
# Starlette spools a file part past 1 MB to TMPDIR, and the front door spools every body: keep them on disk
SPOOL="$LOGS/chat-attachments-spool"; mkdir -p "$SPOOL"; export TMPDIR="$SPOOL"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18201 18202 18300 18399; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/ca-python.log" 2>&1 & PY=$!
GEOMETRY_SERVICE_PORT=18300 "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/ca-service.log" 2>&1 & GS=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/ca-rust.log" 2>&1 & RS=$!
# the front door with no geometry service: its own environment (the env file names none)
env -u GEOMETRY_SERVICE_URL -u GEOMETRY_SERVICE_TOKEN HEXERA_RECORD_ENV="$NOGS_ENV" RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" \
  PORT=18201 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/ca-rust-nogs.log" 2>&1 & RS2=$!
# and one whose geometry service is down (nothing listens on 18399): every file it would read goes to Python
env GEOMETRY_SERVICE_URL=http://127.0.0.1:18399 HEXERA_RECORD_ENV="$DOWN_ENV" RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" \
  PORT=18202 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/ca-rust-down.log" 2>&1 & RS3=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $GS $RS $RS2 $RS3 2>/dev/null || true; rm -f "$CA_ENV" "$NOGS_ENV" "$DOWN_ENV"; rm -rf "$SPOOL"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health; wait_ready http://127.0.0.1:18201/health; wait_ready http://127.0.0.1:18202/health
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, hashlib, http.client, io, json, os, random, re, struct, sys, time, uuid, zipfile, zlib
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, os.path.join(os.environ["ROOT"], "src"))
import asyncpg
import redis
from minio import Minio
from PIL import Image
from meshpipeline.application import purpose_map as pm

e = os.environ
store = Minio(e.get("MINIO_ENDPOINT", "localhost:9000"), access_key=e.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=e.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=e.get("MINIO_REGION", "us-east-1"))
BUCKET = e.get("MINIO_BUCKET", "mesh-artifacts")
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
r = random.Random(int(e.get("SEED", "73")))
ORG = "0a000000-0000-4000-8000-000000000001"
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in (1, 5, 6, 8)]
OTHER = "0b5e0000-0000-4000-8000-000000000001"
JOBS = {"none": None, "going": "0a10b000-0000-4000-8000-000000000004", "queued": "0a10b000-0000-4000-8000-000000000005",
        "ended": "0a10b000-0000-4000-8000-000000000001", "failed": "0a10b000-0000-4000-8000-000000000003"}
SAID = [{"role": "user", "content": "Air flows round this heat sink at 3 m/s"}]
WORDS = {"Opus, external flow": pm.with_route_set(SAID, "external_cfd"), "Opus, FEA": pm.with_route_set(SAID, "fea"),
         "kept 2D route": pm.with_route_set(SAID, "cfd", opus=False, dimensionality=pm.TWO_D), "plain": SAID, "none": []}
KEYS = {"key": ("ChkAttachRec1", ""), "team key": ("ChkAttachTeam", "team")}
PRESENTED = {n: f"hx_live_{i}_" + hashlib.sha256(f"check-attach-{i}".encode()).hexdigest()[:43] for n, (i, _) in KEYS.items()}
CALLERS = {"owner": {"X-User-Id": "recorder-user"}, "colleague": {"X-User-Id": "recorder@example.com"},
           "other tenant": {"X-User-Id": "other@example.com"}, "none": {},
           **{n: {"Authorization": "Bearer " + p} for n, p in PRESENTED.items()}}
BND = "----hexeraAttachBoundary9xQ"
MiB = 1024 * 1024


# ------------------------------------------------------------------------------------------------------- the files
def img(mode, size, fmt, color=(200, 30, 60), **kw):
    out = io.BytesIO()
    Image.new(mode, size, color).save(out, fmt, **kw)
    return out.getvalue()


def png_p_transparent():
    im = Image.new("P", (50, 40), 1)
    im.putpalette([0, 0, 0, 255, 0, 0] + [0] * 762)
    out = io.BytesIO()
    im.save(out, "PNG", transparency=0)
    return out.getvalue()


def jpeg_exif():
    im = Image.new("RGB", (64, 48), (10, 200, 10))
    ex = Image.Exif()
    ex[0x010F] = "SpyCam"
    ex[0x0112] = 6
    out = io.BytesIO()
    im.save(out, "JPEG", exif=ex.tobytes())
    return out.getvalue()


def gradient(w, h, mode="RGB"):
    im = Image.linear_gradient("L").resize((w, h)).convert(mode)
    out = io.BytesIO()
    im.save(out, "JPEG" if mode == "RGB" else "PNG")
    return out.getvalue()


def noise_png(w, h):
    out = io.BytesIO()
    Image.frombytes("RGBA", (w, h), random.Random(5).randbytes(w * h * 4)).save(out, "PNG")
    return out.getvalue()


def chunk(t, d):
    return struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))


def bomb():
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8000, 7000, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"\x00" * 10)) + chunk(b"IEND", b""))


def pdf(text="Bore cell size 2 mm", pages=1, password=None):
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject
    w = PdfWriter()
    for _ in range(pages):
        page = w.add_blank_page(200, 200)
        if text is not None:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"): NameObject("/Type1"),
                                     NameObject("/BaseFont"): NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/F1"): w._add_object(font)})})
            s = DecodedStreamObject()
            s.set_data(f"BT /F1 12 Tf 20 100 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = w._add_object(s)
    if password:
        w.encrypt(password)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def docx(xml=None, body=True):
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        if body:
            z.writestr("word/document.xml", xml or '<w:document><w:body><w:p><w:r><w:t>Bore &amp; fillet</w:t></w:r><w:r><w:tab/>'
                       '<w:t xml:space="preserve"> 2 mm</w:t></w:r></w:p><w:p/><w:p><w:r><w:t>W\u00e4rme</w:t></w:r></w:p></w:body></w:document>')
    return out.getvalue()


EML = (b"From: Ada <ada@example.com>\nTo: bob@example.com\nSubject: Bore mesh\nDate: Tue, 22 Dec 2026 10:00:00 +0000\n"
       b"Content-Type: text/plain; charset=utf-8\n\nMesh the bore at 2 mm please.\n")
FILES = {
    "jpeg": img("RGB", (120, 80), "JPEG"), "jpeg big (downscaled)": gradient(2400, 1600), "jpeg exif rotated": jpeg_exif(),
    "jpeg cmyk": img("CMYK", (40, 30), "JPEG", color=(10, 20, 30, 40)), "jpeg progressive": img("RGB", (90, 60), "JPEG", progressive=True),
    "png rgb": img("RGB", (64, 48), "PNG"), "png rgba": img("RGBA", (3000, 1000), "PNG", color=(200, 30, 60, 128)), "png p transparent": png_p_transparent(),
    "png L": img("L", (30, 30), "PNG", color=90), "png LA": img("LA", (30, 30), "PNG", color=(90, 128)), "png 16-bit": img("I;16", (20, 20), "PNG", color=1000),
    "webp lossy": img("RGB", (50, 50), "WEBP"), "webp lossless alpha": img("RGBA", (50, 50), "WEBP", color=(9, 9, 9, 100), lossless=True),
    "gif": img("RGB", (20, 20), "GIF"), "bmp": img("RGB", (20, 20), "BMP"), "png broken": img("RGB", (64, 48), "PNG")[:60],
    "png bomb": bomb(), "png past 10 MB": b"\x89PNG\r\n\x1a\n" + b"\x00" * (10 * MiB), "webp header only": b"RIFF\x24\x00\x00\x00WEBPVP8 ",
    "pdf": pdf(), "pdf 2 pages": pdf("Fillet radius 3 mm", pages=2), "pdf scanned": pdf(None), "pdf locked": pdf(password="s3cret"),
    "pdf 52 pages": pdf("x 1", pages=52), "pdf broken": b"%PDF-1.4\n%garbage\n", "pdf past 5 MB": b"%PDF-1.4\n" + b"%" * (6 * MiB),
    "docx": docx(), "docx empty": docx("<w:document><w:body><w:p/></w:body></w:document>"), "zip no body": docx(body=False),
    "zip broken": b"PK\x03\x04" + b"\x14" * 40, "zip past 20 MB": b"PK\x03\x04" + b"z" * (20 * MiB),
    "text": b"Mesh the bearing bore at 2 mm.\n", "text bom": "\ufeffBohrung \u00d8 12 mm".encode(), "text unicode": "\u65e5\u672c\u8a9e\u306e\u30e1\u30e2 \U0001f600".encode(),
    "csv": b"diameter,size\n20,2\n40,4\n", "markdown": b"# Notes\n\n* bore: 2 mm\n* fillet: drop\n", "text long (cut)": b"abc " * 12000,
    "email": EML, "email crlf": EML.replace(b"\n", b"\r\n"), "text blank": b"  \n\t ", "text control": b"bell\x07", "binary": b"MZ\x90\x00\x03",
    "svg": b"<svg onload='alert(1)'/>", "html": b"  <!DOCTYPE html><html></html>", "bom html": b"\xef\xbb\xbf<html>", "latin-1": b"caf\xe9",
    "text past 5 MB": b"a" * (5 * MiB + 1), "text at 5 MB": b"b" * (5 * MiB), "text past 20 MB": b"c" * (20 * MiB + 1),
    "text past 20 MB by 9": b"d" * (20 * MiB + 9), "empty": b"",
}
def docx_big():
    """A Word file past one minio-py part (kept as sent): its text plus 6 MiB of noise stored, not deflated."""
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document><w:body><w:p><w:r><w:t>Big bore notes</w:t></w:r></w:p></w:body></w:document>")
        z.writestr("word/media/noise.bin", random.Random(7).randbytes(6 * MiB))
    return out.getvalue()


def pdf_big():
    """A PDF with text past one minio-py part (kept as sent): a 6 MiB stream of noise beside its page."""
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import DecodedStreamObject
    w = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf("Big fillet notes"))))
    noise = DecodedStreamObject()
    noise.set_data(random.Random(8).randbytes(6 * MiB))
    w._add_object(noise)
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


# every file here is kept past one minio-py part (5 MiB), so the store gets it as a multipart upload
BIG = {"png noise (re-encoding past one part)": noise_png(1568, 1568),  # 9.8 MB: under 10 MB sent, past 5 MiB kept
       "text past 10 MB (3 parts)": b"e" * (10 * MiB + 7), "text past 15 MB (4 parts)": b"f" * (15 * MiB + 1),
       "csv past 5 MB": b"d,s\n" + b"20,2\n" * (MiB + 7), "docx past 5 MB": docx_big(), "pdf with text past 5 MB": pdf_big()}


# ------------------------------------------------------------------------------------------------------- the forms
def form(parts, eol=b"\r\n", close=True):
    out = b""
    for name, filename, ctype, content in parts:
        cd = f'Content-Disposition: form-data; name="{name}"'.encode()
        if filename is not None:
            cd += b'; filename="' + filename.encode() + b'"'
        out += b"--" + BND.encode() + eol + cd + eol + (b"Content-Type: " + ctype.encode() + eol if ctype else b"") + eol + content + eol
    return out + (b"--" + BND.encode() + b"--" + eol if close else b"")


MP = f"multipart/form-data; boundary={BND}"
NAMES = ["shot.png", "Bore detail.JPG", "spec sheet (rev B).pdf", "notes.md", "W\u00e4rmetauscher \u2713.png", "\u65e5\u672c.txt",
         "", "   ", "zero\u200bwidth.png", "x" * 150 + ".png", "dir/sub/name.txt", "mail.eml", "a\u202eexe.txt",
         "\U0001fae8 bore.png", "\U0001f600 face.jpg", "kannada\u0cf3.txt", "x" * 4300 + ".png", "y" * 4000 + ".png",
         # the file part's Content-Disposition line at python-multipart's 4224 bytes and one past (its 400)
         "z" * 4164 + ".png", "z" * 4165 + ".png"]


def ask_of(sid, now):
    """One request at random: (label, caller, content type, body, sid shown)."""
    fk = r.choice(list(FILES) + list(BIG) * 2)
    data = BIG[fk] if fk in BIG else FILES[fk]
    name = r.choice(NAMES)
    ctype = r.choice([None, "application/octet-stream", "image/png", "text/plain"])
    sid_text = sid
    p = r.random()
    if p < 0.05:
        sid_text = r.choice(["", "not-a-uuid", sid.upper(), "{" + sid + "}", "urn:uuid:" + sid, sid.replace("-", ""), sid + "x"])
    shape = r.choices(["ok", "file first", "no session", "no file", "json", "no type", "extra field", "lf", "session as file",
                       "backslash name", "no close"], weights=[70, 12, 2, 2, 1, 1, 2, 1, 1, 1, 1])[0]
    parts = [("session_id", None, None, sid_text.encode()), ("file", name, ctype, data)]
    if shape == "file first":
        parts.reverse()
    body, ct = form(parts), MP
    if shape == "no session":
        body = form(parts[1:] if parts[0][0] == "session_id" else parts[:1])
    elif shape == "no file":
        body = form([parts[0]] if parts[0][0] == "session_id" else [parts[1]])
    elif shape == "json":
        body, ct = json.dumps({"session_id": sid}).encode(), "application/json"
    elif shape == "no type":
        body, ct = b"", None
    elif shape == "extra field":
        body = form(parts + [("note", None, None, b"hi")])
    elif shape == "lf":
        body = form(parts, eol=b"\n")
    elif shape == "session as file":
        body = form([("session_id", "sid.txt", None, sid.encode()), parts[1]])
    elif shape == "backslash name":
        body = form([parts[0], ("file", "C:\\shots\\a.png", ctype, data)])
    elif shape == "no close":
        body = form(parts, close=False)
    caller = r.choices(list(CALLERS), weights=[60, 6, 4, 3, 14, 13])[0]
    return f"{fk} / {shape}", caller, ct, body


def send(port, caller, ct, body):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=600)
    headers = {**CALLERS[caller], "Content-Length": str(len(body))}
    if ct:
        headers["Content-Type"] = ct
    conn.request("POST", "/api/v1/chat/attachments", body=body, headers=headers)
    res = conn.getresponse()
    return res.status, res.getheader("Content-Type"), res.read().decode("utf-8", "replace")


# ------------------------------------------------------------------------------------------------------- the state
def entry(i):
    aid = f"5eed{i:012x}"
    return aid, {"kind": "image", "name": f"seed {i}.png", "mime": "image/jpeg", "bytes": 100 + i,
                 "object_key": f"sessions/x/attachments/{aid}/file", "sha256": "ab" * 32, "at": "2026-12-01T10:00:00+00:00",
                 "width": 10, "height": 10}


def state_of():
    held = r.choices([None, "json null", 0, 2, 29, 30, "list"], weights=[28, 4, 10, 25, 15, 15, 5])[0]
    index = (None if held is None else "null" if held == "json null" else [1, 2] if held == "list"
             else dict(entry(i) for i in range(held)))
    return {"job": r.choices(list(JOBS), weights=[55, 10, 5, 15, 10])[0], "words": r.choice(list(WORDS)), "index": index}


AID = re.compile(r"(?<![0-9a-f])[0-9a-f]{16}(?![0-9a-f])")


def numbered(text, seen):
    return AID.sub(lambda m: seen.setdefault(m.group(0), f"<aid-{len(seen) + 1}>"), text)


def clear_objects(sid):
    for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/attachments/", recursive=True):
        store.remove_object(BUCKET, o.object_name)


def objects(sid, seen):
    out = {}
    for o in sorted(store.list_objects(BUCKET, prefix=f"sessions/{sid}/attachments/", recursive=True), key=lambda o: o.object_name):
        st = store.stat_object(BUCKET, o.object_name)
        data = store.get_object(BUCKET, o.object_name).read()
        # (the ETag is the store's own: an MD5 for one PUT, the MD5 of the parts' MD5s and their count for a multipart
        # upload, so it differs unless the parts were cut alike)
        out[numbered(o.object_name, seen)] = [st.size, st.content_type, hashlib.sha256(data).hexdigest(), st.etag]
    return out


def redis_counts():
    counted = {}
    for k in sorted(x.decode() for x in Q.scan_iter("rl:*")):
        bucket = k.rsplit(":", 1)[0]
        counted[bucket] = counted.get(bucket, 0) + int(Q.get(k) or 0)
    return counted


async def reset(db):
    for k in list(Q.scan_iter("rl:*")):
        Q.delete(k)
    await db.execute("UPDATE api_keys SET last_used_at = NULL")


async def apply(db, sid, st, originals):
    clear_objects(sid)
    job = JOBS[st["job"]]
    # (a trigger sets updated_at on every update: the time after this one tells whether the ask wrote the row)
    return await db.fetchval("UPDATE chat_sessions SET job_id = $2, messages = $3::jsonb, attachments = $4::jsonb WHERE id = $1 "
                             "RETURNING updated_at", uuid.UUID(sid), uuid.UUID(job) if job else None, json.dumps(WORDS[st["words"]]),
                             None if st["index"] is None else st["index"] if st["index"] == "null" else json.dumps(st["index"]))


async def snapshot(db, sid, answer, seen, since):
    row = await db.fetchrow("SELECT to_jsonb(t) - 'updated_at' - 'created_at' AS r, t.updated_at > $2 AS moved "
                            "FROM chat_sessions t WHERE id = $1", uuid.UUID(sid), since)
    got = json.loads(row["r"]) if row else None
    if got and isinstance(got.get("attachments"), dict):
        for v in got["attachments"].values():
            if isinstance(v, dict) and not str(v.get("at", "")).startswith("2026-12-01"):
                v["at"] = "<at>" if re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", str(v.get("at"))) else v.get("at")
    keys = await db.fetch("SELECT name, last_used_at IS NOT NULL AS used FROM api_keys ORDER BY name")
    status, ctype, text = answer
    return {"status": status, "type": ctype, "body": numbered(text, seen),
            "row": json.loads(numbered(json.dumps(got, sort_keys=True), seen)), "moved": row["moved"] if row else None,
            "objects": objects(sid, seen), "keys": [tuple(k) for k in keys], "counted": redis_counts()}


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    for n, (name, (ident, plan)) in enumerate(KEYS.items()):
        secret = PRESENTED[name].rsplit("_", 1)[1]
        await db.execute("INSERT INTO api_keys (id, owner_id, organization_id, name, key_prefix, key_hash, plan, created_at) "
                         "VALUES ($1, 'recorder-user', $2, $3, $4, $5, $6, now())", uuid.UUID(f"0d0ea000-0000-4000-8000-0000000001{n:02d}"),
                         uuid.UUID(ORG), f"check {name}", f"hx_live_{ident}", hashlib.sha256(secret.encode()).hexdigest(), plan)
    originals = {str(rw["id"]): rw["updated_at"] for rw in await db.fetch("SELECT id, updated_at FROM chat_sessions")}
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/chat/attachments" in l]
    bad, asked, statuses, by, kinds, callers = 0, 0, {}, {}, {}, {}
    plan = [("rust", 18200, int(e.get("ROUNDS", "300"))), ("rust, no geometry service", 18201, int(e.get("NOGS_ROUNDS", "80"))),
            ("rust, geometry service down", 18202, int(e.get("DOWN_ROUNDS", "30")))]
    for side_name, port, rounds in plan:
        for _ in range(rounds):
            sid = r.choices(OWN + [OTHER, "0a5e0000-0000-4000-8000-0000000000ee"], weights=[25, 25, 25, 25, 6, 3])[0]
            st = state_of()
            label, caller, ct, body = ask_of(sid, time.time())
            got = []
            for side, p in (("python", 18100), (side_name, port)):
                await reset(db)
                since = await apply(db, sid, st, originals) if sid in originals else None
                had = len(lines())
                answer = await asyncio.to_thread(send, p, caller, ct, body)
                time.sleep(0.05)
                got.append((await snapshot(db, sid, answer, {}, since), len(lines()) == had))
            (pa, _), (ra, by_rust) = got
            asked += 1
            statuses[pa["status"]] = statuses.get(pa["status"], 0) + 1
            try:
                detail = json.loads(pa["body"]).get("detail") if pa["status"] != 200 else None
            except ValueError:
                detail = None
            kind = f"{pa['status']} " + (str(detail)[:50] if isinstance(detail, str) else "422 form" if pa["status"] == 422 else
                                         label.split(" / ")[0] if pa["status"] == 200 else "")
            k = f"{side_name}: {'Rust' if by_rust else 'Python'} answered"
            by[k] = by.get(k, 0) + 1
            if by_rust:
                kinds[kind] = kinds.get(kind, 0) + 1
                callers[caller] = callers.get(caller, 0) + 1
            if pa != ra:
                bad += 1
                if bad < 10:
                    print("DIFF", side_name, sid, label, caller, json.dumps(st)[:300])
                    for key in pa:
                        if pa[key] != ra[key]:
                            print(f"  {key} python", json.dumps(pa[key], default=str)[:1500], f"\n  {key} rust  ", json.dumps(ra[key], default=str)[:1500])
    await db.close()
    why = {}
    for log in ("ca-rust.log", "ca-rust-nogs.log", "ca-rust-down.log"):
        for line in open(os.path.join(e.get("CHECK_TMP", "/tmp"), log), errors="replace"):
            if "chat attachment: left to Python" in line:
                w = line.rsplit(": ", 1)[-1].strip()[:60]
                why[w] = why.get(w, 0) + 1
    print(f"handed to Python after counting: {why}")
    service = open(os.path.join(e.get("CHECK_TMP", "/tmp"), "ca-service.log"), errors="replace").read()
    print(f"files read by the geometry service: {service.count('/v1/attachment_read')}")
    print("answered by Rust, by outcome:")
    for k in sorted(kinds, key=lambda x: -kinds[x]):
        print(f"  {kinds[k]:4d}  {k}")
    print(f"answered by Rust, by caller: {callers}")
    print(f"asked {asked}, statuses {dict(sorted(statuses.items()))}, differ {bad}; {by}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
