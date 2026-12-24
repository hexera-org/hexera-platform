#!/usr/bin/env bash
# Run a step of the part check again through the front door: `POST /api/v1/geometry/{session_id}/check/retry`
# (api/v1/geometry.retry_check; rust/app/src/units/check_retry.rs, which decides in Rust and asks the geometry service -
# runtime/geometry_service.py, ADR-012 - for the writes `retry_scout` / `restart_naming`, the check as served
# `stage_check`, and the decision `retry_decision` only over a document only Python's json.loads reads). Before each ask the part is written at random: the session's run (none, or one
# dispatched), its upload (a STEP, an STL, another tenant's, none), the unit bound to it (none, a valid one, a row
# `GeometryInterpretationRef` refuses), its words (Opus's route set for a flow or FEA, the kept 2D route, plain words,
# none) and dimensionality, the stage's stored choice (`confirmed.json`) and what Opus set (`opus_stage.json`), the stored
# check (`scout.json`: none, pending fresh or stale, a preview running or kept, scouted with and without a naming asked,
# ready, failed at the scout or at the naming with and without its facts, odd shapes, cut off, a document only Python's
# json.loads reads), the naming's marker (asked fresh or long ago, withdrawn, odd), the worker's record (`progress.json`:
# beating, stopped, stale, another attempt's) and the body (none, null, {}, each step, a step pydantic refuses, JSON
# cut off). The same request is asked of the Python API alone and of the Rust front door, the part put back between the
# two: status and body must be the same bytes (clock readings and the live line's seconds aside), so must every object left under the part's folders with
# its content type, the session's row, every Redis list (each Celery message decoded, its ids numbered, its origin and the
# publishing thread's reply_to blanked), every other Redis key but kombu's own and the rate limiter's counts (each side counted once). The tally says
# how many Rust answered, by outcome, and why it handed the rest to Python. SEED, ROUNDS. Needs the recording stack up.
# Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
CR_ENV="$(mktemp -p "$LOGS" check-retry-env.XXXX)"
{ grep -v '^GEOMETRY_SERVICE_' "$ENV_FILE"; echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'
  echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'; } > "$CR_ENV"
set -a; . "$CR_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$CR_ENV" FALLBACKS="$LOGS/check-retry-fallbacks.log" ROOT CHECK_TMP="$LOGS"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/cr-python.log" 2>&1 & PY=$!
GEOMETRY_SERVICE_PORT=18300 "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/cr-service.log" 2>&1 & GS=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/cr-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $GS $RS 2>/dev/null || true; rm -f "$CR_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, os.path.join(os.environ["ROOT"], "src"))
import asyncpg
import redis
from minio import Minio
from meshpipeline.application import purpose_map as pm

store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in (1, 2, 3, 4, 5)]
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-0000000000ff", "not-a-uuid",
          "0A5E0000-0000-4000-8000-000000000005"]
ORG = "0a000000-0000-4000-8000-000000000001"
SOURCES = {"step": "0a90e000-0000-4000-8000-000000000001", "step2": "0a90e000-0000-4000-8000-000000000004",
           "stl": "0a90e000-0000-4000-8000-000000000003", "other tenant's": "0b90e000-0000-4000-8000-000000000001",
           "a colleague's": "0a90e000-0000-4000-8000-0000000000c1", "refused (sha256)": "0a90e000-0000-4000-8000-0000000000c2",
           "refused (size)": "0a90e000-0000-4000-8000-0000000000c3", "refused (key)": "0a90e000-0000-4000-8000-0000000000c4",
           "none": None}
UNITS = {"none": None, "mm, confirmed": "0a61e000-0000-4000-8000-0000000000a1",
         "inch, declared": "0a61e000-0000-4000-8000-0000000000a2", "refused (um)": "0a61e000-0000-4000-8000-000000000002",
         "refused (basis)": "0a61e000-0000-4000-8000-000000000001", "refused (scale)": "0a61e000-0000-4000-8000-0000000000a3",
         "a colleague's": "0a61e000-0000-4000-8000-0000000000a4", "other tenant's": "0b61e000-0000-4000-8000-0000000000a5"}
# rows a GeometrySourceRef or GeometryInterpretationRef refuses, a colleague's in the same organisation, another tenant's
ROWS = """
INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, sha256, size_bytes)
VALUES ('0a90e000-0000-4000-8000-0000000000c1', 'colleague@example.com', '0a000000-0000-4000-8000-000000000001',
        'Duct.step', '.step', 'sources/0a000000/c1/Duct.step', repeat('c', 64), 2048),
       ('0a90e000-0000-4000-8000-0000000000c2', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
        'Upper.step', '.step', 'sources/0a000000/c2/Upper.step', repeat('C', 64), 2048),
       ('0a90e000-0000-4000-8000-0000000000c3', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
        'Empty.step', '.step', 'sources/0a000000/c3/Empty.step', repeat('d', 64), 0),
       ('0a90e000-0000-4000-8000-0000000000c4', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
        'Blank.step', '', '  ', repeat('e', 64), 10);
INSERT INTO geometry_interpretations (id, owner_id, organization_id, geometry_source_id, unit, scale_to_metres, basis,
                                      evidence)
VALUES ('0a61e000-0000-4000-8000-0000000000a1', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
        '0a90e000-0000-4000-8000-000000000001', 'mm', 0.001, 'user_confirmed', 'told in the chat'),
       ('0a61e000-0000-4000-8000-0000000000a2', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
        '0a90e000-0000-4000-8000-000000000001', 'in', 0.0254, 'file_declared', ''),
       ('0a61e000-0000-4000-8000-0000000000a3', 'recorder-user', '0a000000-0000-4000-8000-000000000001',
        '0a90e000-0000-4000-8000-000000000001', 'mm', 0.01, 'file_declared', 'a factor the unit does not define'),
       ('0a61e000-0000-4000-8000-0000000000a4', 'colleague@example.com', '0a000000-0000-4000-8000-000000000001',
        '0a90e000-0000-4000-8000-0000000000c1', 'cm', 0.01, 'user_confirmed', 'W\u00e4rme'),
       ('0b61e000-0000-4000-8000-0000000000a5', 'other@example.com', '0b000000-0000-4000-8000-000000000001',
        '0b90e000-0000-4000-8000-000000000001', 'mm', 0.001, 'user_confirmed', '');
"""
# key callers (`Authorization: Bearer hx_live_...`): the recorder's own key (no plan) and one on the team plan, whose
# per-minute window the credential counts (and a hand-over gives back)
import hashlib
KEYS = {"key": ("ChkRetryRec1", ""), "team key": ("ChkRetryTeam", "team")}
PRESENTED = {name: f"hx_live_{ident}_" + hashlib.sha256(f"check-retry-{ident}".encode()).hexdigest()[:43]
             for name, (ident, _) in KEYS.items()}
r = random.Random(int(os.environ.get("SEED", "61")))
Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
SAID = [{"role": "user", "content": "Air flows round this heat sink at 3 m/s"},
        {"role": "assistant", "content": "What unit is the file in?"}, {"role": "user", "content": " Millimetres. "}]
WORDS = {"Opus, external flow": pm.with_route_set(SAID, "external_cfd"), "Opus, FEA": pm.with_route_set(SAID, "fea"),
         "kept 2D route": pm.with_route_set(SAID, "cfd", opus=False, dimensionality=pm.TWO_D),
         "plain words": SAID, "none": [],
         # a conversation the front door's reader does not hold as Python does (nested past its depth): Python's to read
         "nested past the reader": SAID + [{"role": "user", "content": "x", "kept": json.loads("[" * 400 + "]" * 400)}]}


# ------------------------------------------------------------------------------------------------ the part, at random
def check_of(sid, now):
    facts = {"size_mm": [120.5, 40.0, 3.25], "bodies": r.choice([1, 2]), "unit": "mm",
             "notes": r.choice([[], ["W\u00e4rmetauscher \u2713"]]), **r.choice([{}, {"big": 10 ** 25}, {"neg": -0.0}])}
    pick = r.choice(["none", "pending", "pending", "stale", "preview", "kept", "scouted", "scouted", "ready",
                     "failed scout", "failed scout", "failed naming", "failed naming", "failed naming no facts",
                     "failed", "odd"])
    base = {"session_id": sid, "written_at": now - r.choice([1, 30, 900])}
    if pick == "none":
        return pick, None
    if pick == "pending":
        return pick, {"status": "pending", **base, "soft_limit_s": 900, "hard_limit_s": 1200, "size_bytes": 184320}
    if pick == "stale":
        return pick, {"status": "pending", **base, "written_at": now - 5000, "soft_limit_s": 900, "hard_limit_s": 1200}
    if pick in ("preview", "kept"):
        return pick, {"status": "scouted", **base, "named": False, "facts": facts, "proposal": {"openings": []},
                      "preview": "running" if pick == "preview" else "kept", "preview_at": round(now - 5, 3)}
    if pick == "scouted":
        return pick, {"status": "scouted", "named": False, **base, "facts": facts,
                      "proposal": {"part": "Bracket", "openings": [{"id": 1, "role": "inlet"}]}, "snapshots": ["a.png"]}
    if pick == "ready":
        return pick, {"status": "ready", **base, "facts": facts, "named": True, "proposal": {"part": "Bracket"}}
    if pick == "failed scout":
        return pick, {"status": "failed", **base, "reason": "the worker drawing your part stopped", "named": False,
                      "step": "scout", "retry": "scout"}
    if pick == "failed naming":
        return pick, {"status": "failed", **base, "reason": "the naming step did not answer", "named": False,
                      "step": "naming", "retry": "naming", "facts": facts, "proposal": {"part": "Bracket"},
                      "timed_out": True, "seconds": 41.5}
    if pick == "failed naming no facts":
        return pick, {"status": "failed", **base, "reason": "x", "step": "naming", "retry": "naming"}
    if pick == "failed":
        return pick, {"status": "failed", **base, "reason": "the geometry check could not be started", **r.choice(
            [{}, {"facts": facts}, {"retry": "junk"}])}
    return pick, r.choice([[1, 2], "text", 0, {}, {"status": 5}, {"status": "unsupported"}, {"status": "failed", "written_at": "x"}])


def raw_of(value):
    raw = json.dumps(value).encode()
    pick = r.random()
    if pick < 0.03:
        return raw[:-2] if len(raw) > 2 else b"{"
    if pick < 0.08:
        return b"\xef\xbb\xbf" + raw                       # a BOM: Python's json.loads reads it, the front door does not
    return raw


def case_of(sid, now):
    label, check = check_of(sid, now)
    naming = r.choice([None, None, {"session_id": sid, "purpose_text": "a heat sink in a duct", "requested_at": now - 3},
                       {"session_id": sid, "purpose_text": "a heat sink", "requested_at": now - 5000},
                       {"session_id": sid, "withdrawn": True, "withdrawn_at": now - 1}, {"purpose_text": ""}, [1], "x"])
    progress = r.choice([None, None, {"scout": {"marker": (check or {}).get("written_at") if isinstance(check, dict) else 0,
                                                 "beat_at": now - 2, "picked_at": now - 20}},
                         {"scout": {"marker": (check or {}).get("written_at") if isinstance(check, dict) else 0,
                                    "ended_at": now - 1}},
                         {"naming": {"picked_at": now - 1, "ended_at": now - 1}}, {"naming": {"picked_at": now - 1, "beat_at": now}},
                         [1]])
    body = r.choice([None, None, b"null", b"{}", b'{"step": null}', b'{"step": "scout"}', b'{"step": "naming"}',
                     b'{"step": "scout"}', b'{"step": "naming"}', b'{"step": "junk"}', b'{"step": 5}', b'{"step": "sc'])
    return {"sid": sid, "check": label, "naming": naming, "progress": progress, "body": body,
            "job": r.random() if r.random() < 0.08 else None, "source": r.choice(list(SOURCES) + ["step", "step"]),
            "unit": r.choice(list(UNITS) + ["none", "none", "mm, confirmed"]),
            "words": r.choice(list(WORDS)), "two_d": r.random() < 0.15,
            "caller": r.choice(["header", "header", "header", "key", "team key"]),
            "confirmed": r.choice([None, None, None, {"fea_mesh_as": "shell"}, {"unit": "mm"}]),
            "opus_stage": r.choice([None, {}, {"analysis": "fea"}, {"analysis": "external_cfd"}]),
            "raws": {name: raw_of(v) for name, v in (("scout.json", check), ("naming.json", naming),
                                                     ("progress.json", progress)) if v is not None}}


def put(k, raw):
    store.put_object(BUCKET, k, io.BytesIO(raw), len(raw))


def objects(sid):
    out = {}
    for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/", recursive=True):
        got = store.get_object(BUCKET, o.object_name)
        out[o.object_name] = (got.headers.get("Content-Type"), got.read())
    return out


def clear(sid):
    for name in objects(sid):
        store.remove_object(BUCKET, name)


def redis_clear():
    for k in Q.scan_iter("*"):
        k = k.decode()
        if k.startswith("rl:") or (Q.type(k) == b"list" and not k.startswith("job:")):
            Q.delete(k)


UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def numbered(text):
    names = {}
    def one(m):
        u = m[0].lower()
        if u[8:24] == "-0000-4000-8000-":
            return u                                           # seeded / made-up ids stay as they are
        return names.setdefault(u, f"<id{len(names)}>")
    return UUID.sub(one, text)


def afresh(raw):
    """Times blanked: clock readings, and the live line's seconds since a step began (each side asks at its own moment)."""
    raw = re.sub(rb'("(?:elapsed_s|seconds)":)[0-9.e+-]+', rb"\1<s>", raw)
    raw = re.sub(rb"17[0-9]{8}\.[0-9]+(e[0-9+-]+)?", b"<now>", raw)
    return re.sub(rb"17[0-9]{8}", b"<now>", raw)


def redis_state():
    out, counted = {}, {}
    for k in sorted(x.decode() for x in Q.scan_iter("*")):
        if k.startswith("_kombu") or k.startswith("job:"):
            continue
        if k.startswith("rl:"):
            bucket = k.rsplit(":", 1)[0]
            counted[bucket] = counted.get(bucket, 0) + int(Q.get(k) or 0)
            continue
        kind = Q.type(k).decode()
        if kind == "list":
            msgs = []
            for line in Q.lrange(k, 0, -1):
                try:
                    m = json.loads(line)
                    if m.get("properties", {}).get("body_encoding") == "base64":
                        m["body"] = json.loads(base64.b64decode(m["body"]))
                    m.get("headers", {}).pop("origin", None)
                    # (Celery's reply_to is the publishing thread's own id, `app.thread_oid`: which thread published)
                    if "reply_to" in m.get("properties", {}):
                        m["properties"]["reply_to"] = "<thread>"
                    msgs.append(m)
                except (ValueError, KeyError, TypeError):
                    msgs.append({"raw": line.decode("utf-8", "replace")})
            out[k] = msgs
        elif kind == "string":
            out[k] = Q.get(k).decode("utf-8", "replace")
        elif kind == "set":
            out[k] = sorted(x.decode("utf-8", "replace") for x in Q.smembers(k))
        elif kind == "hash":
            out[k] = {a.decode(): b.decode("utf-8", "replace") for a, b in Q.hgetall(k).items()}
        else:
            out[k] = kind
    return json.loads(afresh(numbered(json.dumps(out, sort_keys=True)).encode())), counted


async def apply(db, case, jobs):
    sid = case["sid"]
    clear(sid)
    redis_clear()
    await db.execute("UPDATE api_keys SET last_used_at = NULL")
    await db.execute("UPDATE chat_sessions SET job_id = $2, geometry_source_id = $3, geometry_interpretation_id = $4, "
                     "messages = $5::jsonb, dimensionality = $6 WHERE id = $1", uuid.UUID(sid),
                     jobs[int(case["job"] * len(jobs))] if case["job"] is not None and jobs else None,
                     uuid.UUID(SOURCES[case["source"]]) if SOURCES[case["source"]] else None,
                     uuid.UUID(UNITS[case["unit"]]) if UNITS[case["unit"]] else None,
                     json.dumps(WORDS[case["words"]]), "2D" if case["two_d"] else None)
    gc = f"sessions/{sid}/geometry_check/"
    for name, raw in case["raws"].items():
        put(gc + name, raw)
    if case["confirmed"] is not None:
        put(gc + "confirmed.json", json.dumps(case["confirmed"]).encode())
    if case["opus_stage"] is not None:
        put(gc + "opus_stage.json", json.dumps(case["opus_stage"]).encode())


def ask(port, sid, body, caller):
    who = {"X-User-Id": "recorder-user"} if caller == "header" else {"Authorization": "Bearer " + PRESENTED[caller]}
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/geometry/{sid}/check/retry", data=body or b"",
                                 method="POST", headers={**who, **({"Content-Type": "application/json"} if body else {})})
    try:
        res = urllib.request.urlopen(req, timeout=300)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), afresh(numbered(res.read().decode("utf-8", "replace")).encode())


async def row(db, sid):
    got = await db.fetchrow("SELECT to_jsonb(t) - 'updated_at' - 'created_at' AS r FROM chat_sessions t WHERE id = $1",
                            uuid.UUID(sid) if UUID.fullmatch(sid) else uuid.UUID(OWN[0]))
    keys = await db.fetch("SELECT name, last_used_at IS NOT NULL AS used FROM api_keys ORDER BY name")
    return (got["r"] if got else None, [tuple(k) for k in keys])


def differing(a, b, path=""):
    """(path, python's, rust's) for each place two JSON values differ."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(set(a) | set(b), key=str) for d in differing(a.get(k), b.get(k), f"{path}/{k}")]
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differing(x, y, f"{path}/{i}")]
    return [] if a == b else [(path, a, b)]


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    await db.execute(ROWS)
    for n, (name, (ident, plan)) in enumerate(KEYS.items()):
        secret = PRESENTED[name].rsplit("_", 1)[1]
        await db.execute("INSERT INTO api_keys (id, owner_id, organization_id, name, key_prefix, key_hash, plan, created_at) "
                         "VALUES ($1, 'recorder-user', $2, $3, $4, $5, $6, now())", uuid.UUID(f"0d0ec000-0000-4000-8000-0000000001{n:02d}"),
                         uuid.UUID(ORG), f"check {name}", f"hx_live_{ident}", hashlib.sha256(secret.encode()).hexdigest(), plan)
    jobs = [rw["id"] for rw in await db.fetch("SELECT id FROM simulation_jobs")]
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/check/retry" in l]
    bad, asked, statuses, rust, kinds, callers = 0, 0, {}, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "60"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 6 == 0 else [])
        for sid in sids:
            case = case_of(sid if sid in OWN else OWN[0], time.time())
            if rnd % 5 == 4 and sid == OWN[1]:
                # the hand-over after counting, each round of five: a failed naming on a kept route whose marker only
                # Python's json.loads reads (a BOM), by each kind of caller (a key's plan count is given back too)
                now = time.time()
                check = {"status": "failed", "session_id": sid, "written_at": now - 30, "reason": "x", "step": "naming",
                         "retry": "naming", "facts": {"size_mm": [1.0, 2.0, 3.0]}}
                case.update(check="failed naming, marker only Python reads", words="kept 2D route", source="step",
                            job=None, confirmed=None, opus_stage=None, two_d=False, body=None,
                            caller=["header", "key", "team key"][(rnd // 5) % 3], raws={
                                "scout.json": json.dumps(check).encode(),
                                "naming.json": b"\xef\xbb\xbf" + json.dumps({"purpose_text": "a duct"}).encode()})
            got = []
            for side, port in (("python", 18100), ("rust", 18200)):
                await apply(db, case, jobs)
                had = len(lines())
                answer = await asyncio.to_thread(ask, port, sid, case["body"], case["caller"])
                time.sleep(0.05)
                left = {k: (kind, afresh(numbered(v.decode("utf-8", "replace")).encode()))
                        for k, (kind, v) in objects(case["sid"]).items()}
                got.append((answer, left, redis_state(), await row(db, case["sid"]), len(lines()) == had))
            (pa, pl, pr, pw, _), (ra, rl, rr, rw, by_rust) = got
            asked += 1
            statuses[pa[0]] = statuses.get(pa[0], 0) + 1
            try:
                detail = json.loads(pa[2]).get("detail") if pa[0] != 200 else None
            except ValueError:
                detail = None
            kind = f"{pa[0]} " + (str(detail)[:48] if isinstance(detail, str) else "422" if pa[0] == 422 else
                                  (case["check"] + " / " + case["words"]) if pa[0] == 200 else "")
            k = f"Rust answered" if by_rust else f"Python answered"
            rust[k] = rust.get(k, 0) + 1
            if by_rust:
                kinds[kind] = kinds.get(kind, 0) + 1
                callers[case["caller"]] = callers.get(case["caller"], 0) + 1
            if not (pa == ra and pl == rl and pr == rr and pw == rw):
                bad += 1
                if bad < 8:
                    print("DIFF", rnd, sid, json.dumps({k: v for k, v in case.items() if k != "raws"}, default=repr)[:1500],
                          "\n  python", pa, "\n  rust  ", ra)
                    if pl != rl:
                        print("  objects python", {k: v for k, v in pl.items() if rl.get(k) != v},
                              "\n  objects rust  ", {k: v for k, v in rl.items() if pl.get(k) != v})
                    if pr != rr:
                        for path, x, y in differing(pr, rr)[:6]:
                            print("  redis", path, "\n    python", json.dumps(x)[:600], "\n    rust  ", json.dumps(y)[:600])
                    if pw != rw:
                        print("  row python", pw, "\n  row rust  ", rw)
    await db.close()
    why = {}
    for line in open(os.path.join(e.get("CHECK_TMP", "/tmp"), "cr-rust.log"), errors="replace"):
        if "check retry: left to Python" in line:
            w = line.rsplit(": ", 1)[-1].strip()[:60]
            why[w] = why.get(w, 0) + 1
    print(f"handed to Python after counting: {why}")
    service = open(os.path.join(e.get("CHECK_TMP", "/tmp"), "cr-service.log"), errors="replace").read()
    print(f"decisions left to the geometry service (a document only Python's json.loads reads): "
          f"{service.count('/v1/retry_decision')}")
    print("answered by Rust, by outcome:")
    for k in sorted(kinds, key=lambda x: -kinds[x]):
        print(f"  {kinds[k]:4d}  {k}")
    print(f"answered by Rust, by caller: {callers}")
    print(f"asked {asked}, statuses {dict(sorted(statuses.items()))}, differ {bad}; {rust}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
