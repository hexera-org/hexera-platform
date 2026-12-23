#!/usr/bin/env bash
# A typed chat message on a part Opus owns at the plan step, through the front door: `POST /api/v1/chat/message`
# (api/v1/chat.chat_message -> _chat_turn -> message.accept -> _opus_turn -> _engineer_reply -> engineer_chat.ask).
# Before each ask the caller's own sessions are written at random, mostly as Opus's parts at the plan step:
#   - the session's columns (purpose: structural, external or internal CFD, none; dimensionality; messages with the
#     user's words, the app's own turns and Opus's replies; the plan's approval waiting, dispatched, reopened or none;
#     the faces named with a role; its upload: CAD, a triangle file, a thermal model, none; now and then a run);
#   - the store: the plan's record (each analysis, none), the stage's confirmation, the card in front, the latest
#     pointer with its slot in each state, the plan kept, the question the last turn ended on and its answer, turns
#     nobody typed (ended or not), the contexts kept for earlier messages, with now and then a record cut off or one
#     only Python's json.loads reads;
# and the message is words (blank-free, non-ASCII, quotes, past celery's 1024-character kwargsrepr), now and then
# with an empty context or attachment list, a NUL, or a context (the workspace chip's fields, blank, long, spaced or
# non-ASCII; a build that is no positive int; none of its own fields; a dict that reads like a marker). The same message is then asked of the Python API
# alone and of the Rust front door, the session and the store written again between the two. Compared, the turn's key
# (uuid4) and the times written blanked: status and body; the session's messages, run, gate and whether it was
# updated; every object under the session's store prefix (names and bytes); the Celery messages queued (the envelope
# as kombu writes it, its task, correlation and reply ids, origin and delivery tag blanked, the body decoded byte for
# byte); the conversation's line of turns (talk_order); and what was pushed on the part's channel. A request Rust
# leaves to Python is answered by Python on both sides: only its status is compared, and it is counted apart. Every
# model provider is rust/tools/fake_models.py (a 500 for anything), so no request leaves the machine.
# Needs the recording stack up. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18353}" PY_PORT="${PY_PORT:-18321}" RS_PORT="${RS_PORT:-18421}"
OM_ENV="$(mktemp -p "$LOGS" opus-message-env.XXXX)"
# a made-up key, every provider and the web search at the fake one; one short attempt, so a turn left to Python ends soon
{ grep -v '^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|WEB_SEARCH\)_BASE_URL=\|^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|TAVILY\)_API_KEY=\|^MESH_API_KEY=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_' "$ENV_FILE"
  for p in OPENAI ANTHROPIC DEEPINFRA; do
    case $p in ANTHROPIC) echo "ANTHROPIC_BASE_URL=http://127.0.0.1:$FAKE/anthropic";;
      *) echo "${p}_BASE_URL=http://127.0.0.1:$FAKE/$(echo $p | tr A-Z a-z)/v1";; esac
    echo "${p}_API_KEY=test-key"
  done
  echo "WEB_SEARCH_BASE_URL=http://127.0.0.1:$FAKE/search"; echo 'TAVILY_API_KEY='
  echo 'INTAKE_MAX_ATTEMPTS=1'; echo 'INTAKE_TIMEOUT=1.0'; echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; } > "$OM_ENV"
set -a; . "$OM_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$OM_ENV" FALLBACKS="$LOGS/opus-message-fallbacks.log" ROOT FAKE PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/om-fake.log" 2>&1 & FK=$!
"$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/om-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" "$ROOT/rust/app/target/debug/run_api" >"$LOGS/om-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $FK $PY $RS 2>/dev/null || true; rm -f "$OM_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio

e = os.environ
store = Minio(e.get("MINIO_ENDPOINT", "localhost:9000"), access_key=e.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=e.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=e.get("MINIO_REGION", "us-east-1"))
BUCKET = e.get("MINIO_BUCKET", "mesh-artifacts")
Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = e.get("REDIS_KEY_PREFIX", "")
ME = "recorder-user"
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
SOURCES = {"0a90e000-0000-4000-8000-000000000001": "Bracket.step", "0a90e000-0000-4000-8000-000000000002": "Elbow_pipe.stp",
           "0a90e000-0000-4000-8000-000000000003": "Impeller.stl", "0a90e000-0000-4000-8000-0000000000ec": "Board.ecxml"}
JOBS = ["0a10b000-0000-4000-8000-000000000001", "0a10b000-0000-4000-8000-000000000006"]
r = random.Random(int(e.get("SEED", "41")))
SEEDED_AT = "2026-03-05 09:00:00+00"

WORDS = ["Mesh this bracket for a static load, 2 mm near the holes", "make it finer near the fillet", "yes", "go ahead",
         "what is the element count?", "use second order tets", "the flow goes through the elbow", "ok",
         "Wärmetauscher bitte feiner vernetzen ✓", "don't touch the 'mounting' face", "it\"s fine", "  spaced   words  ",
         "line one\nline two", "keep the holes as they are, and 3 mm elsewhere", "Air flows around it at 20 m/s",
         "I confirmed the geometry check. Go on.", "GEOMETRY CHECK (confirmed by the user): the part is a solid",
         "\U0001f600 a smile", "tab\there"]
REPLIES = ["Here is the plan: 2 mm tets on the whole part.", "What is the mesh for: structural FEA, or a flow?",
           "The plan is on the card above the chat."]


def messages():
    out = []
    for _ in range(r.choice([0, 1, 2, 3, 5])):
        if r.random() < 0.55:
            out.append({"role": "user", "content": r.choice(WORDS)})
        else:
            m = {"role": "assistant", "content": r.choice(REPLIES)}
            if r.random() < 0.5:
                m.update({"reply_key": f"{r.getrandbits(128):032x}", "by": "mesh_engineer"})
            out.append(m)
    return out


def gate():
    approval = r.choice([
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh", "purpose": "structural"}, "expires_at": 4e9},
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "cfmesh"}, "expires_at": 1.0},
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh"}, "part_reopened": True},
        {"status": "approved", "payload": {"mesh_engine": "gmsh"}},
        {"status": "invalidated", "payload": {"x": 1}},
        {"status": "dispatched", "payload": {"x": 1}, "job_id": JOBS[0]},
        {"status": "awaiting_confirmation"}, None])
    if approval is None:
        return r.choice([None, {}])
    return {"approval": approval, **({"selection": {"engine": "gmsh"}} if r.random() < 0.3 else {})}


def patches():
    return r.choice([None, [], [{"name": "Bolt holes", "type": "fixed"}, {"name": "Top", "role": "load"}],
                     [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}],
                     [{"name": " Base ", "type": "fixed"}, {"name": "Base", "type": "load"}, "loose"]])


PLAN_STEP = {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh", "purpose": "structural"},
             "expires_at": 4e9}


def session_row(plan_step):
    if plan_step:
        # Opus's part at the plan step: a solid or a 3D flow from CAD or a triangle file, its plan waiting (or moved on)
        approval = r.choice([PLAN_STEP] * 5 + [{**PLAN_STEP, "status": r.choice(["approved", "invalidated", ""])},
                                                {**PLAN_STEP, "expires_at": 1.0}])
        return {"purpose": r.choice(["structural"] * 3 + ["external_cfd", "internal_cfd"]), "dimensionality": "3D",
                "input_kind": r.choice([None, "solid"]), "messages": messages(), "intake_gate": {"approval": approval},
                "intake_patches": patches(), "geometry_source_id": r.choice(list(SOURCES)[:3]), "job_id": None}
    purpose = r.choice(["structural"] * 4 + ["external_cfd", "internal_cfd", "internal_cfd", None, "shell"])
    return {"purpose": purpose, "dimensionality": r.choice(["3D"] * 6 + ["2D", None]),
            "input_kind": r.choice([None, "solid", "body-surface"]), "messages": messages(), "intake_gate": gate(),
            "intake_patches": patches(),
            "geometry_source_id": r.choice(list(SOURCES)[:3] * 4 + list(SOURCES)[3:] + [None]),
            "job_id": JOBS[1] if r.random() < 0.06 else None}


RECORDS = [None, {}, {"analysis": "fea", "flow": "", "said": "a bracket under load"},
           {"analysis": "external_cfd", "flow": "external", "said": "air over it"},
           {"analysis": "internal_cfd", "flow": "internal", "said": "water through it"}, {"flow": "external"}]


def store_seed(sid, plan_step):
    """{name under sessions/{sid}/: bytes}."""
    now = time.time()
    objs = {}

    def put(name, value, sometimes=1.0):
        if r.random() > sometimes:
            return
        pick = r.random()
        if pick < 0.03:
            objs[name] = json.dumps(value).encode()[:-2]
        elif pick < 0.05 and isinstance(value, dict):  # a record only Python's json.loads reads
            objs[name] = json.dumps({**value, "\ud800k": 1}).encode()
        else:
            objs[name] = json.dumps(value).encode()

    rec = r.choice(RECORDS[2:4] * 6 + RECORDS) if plan_step else r.choice(RECORDS)
    if rec is not None:
        put("geometry_check/opus_stage.json", rec)
        flow = rec.get("flow") or ""
        if flow and r.random() < 0.7:  # the part check drawn for the record kept (else it is drawn again: Python's)
            put("geometry_check/scout.json", {"status": "done", "facts": {}, "opus_stage": rec,
                                              "proposal": {"flow": flow, "part": "the pipe", "size_mm": [120, 40, 40],
                                                           "scale_to_m": 0.001}})
    put("geometry_check/confirmed.json", {"fea_mesh_as": r.choice(["solid"] * 4 + ["shell", None])}, 0.4)
    last = f"{r.getrandbits(128):032x}"
    status = r.choice(["done", "done", "failed", "stopped", "queued", "thinking"])
    if r.random() < 0.6:
        put("engineer/owed.json", {"key": last, "since": now - r.choice([2, 40, 900, 9000]),
                                   "asked": [f"{r.getrandbits(128):032x}" for _ in range(r.choice([0, 2, 70]))] + [last]})
        put(f"engineer/reply/{last}.json", {"key": last, "status": status, "since": now - 50,
                                            **({"reply": "Here is the plan.", "plan": "2 mm tets", "card": True,
                                                "ended": now - 10} if status == "done" else {})}, 0.85)
        put("engineer/plan.json", {"key": last, "plan": "2 mm tets", "card": True, "proceed": True, "at": now - 9}, 0.4)
        put(f"engineer/extras/turn-{last}.json", {"asked": {"q": "Which face is fixed?"} if r.random() < 0.7 else None,
                                                  "steps": ["Read the part"]}, 0.6)
        put(f"engineer/extras/answer-{last}.json", {"answer": "the base"}, 0.2)
    put("engineer/extras/contexts.json", r.choice([{"1": {"build": 1}, "3": {"step": "mesh"}}, {"2": {"build": 4}},
                                                   [1], {"$int": "9"}, {}, {"1": {"build": 10 ** 22}, "2": float("nan")},
                                                   {"$object": {"1": {"step": "W\u00e4rme \U0001f600"}}},
                                                   {"2": {"x": {"$utf16": [1]}}, "1": "\u00e9"}]), 0.35)
    if r.random() < 0.15:
        un = f"{r.getrandbits(128):032x}"
        put("engineer/extras/unasked.json", [un])
        put(f"engineer/extras/unasked-{un}.json", {"kind": "part read", "status": r.choice(["done", "queued"]),
                                                  "reply": "The part has been read.", "ended": now - 5})
    if r.random() < 0.5:
        put("engineer/front_card.json", {"id": "c_3f9a1b2c4d5e", "kind": "plan", "revision": 2,
                                         "state": r.choice(["waiting", "approved", "withdrawn"]),
                                         "title": "Plan: 2 mm tets", "rows": [["Size", "2 mm"]], "at": now - 30})
    return objs


CONTEXTS = [{"build": 3, "step": "mesh"}, {"build": 3, "step": "mesh"},
            {"build": 2, "step": "  mesh   quality ", "input": "Bracket.step", "version": "v3", "study": "s1"},
            {"foo": 1}, {"build": True, "step": "boundary layers"}, {"build": 0}, {"build": 10 ** 20, "input": "Rohr ✓"},
            {"step": "x" * 300}, {"$int": "5"}, {"build": -2, "version": ""}, {"study": " étude\t 2 ", "build": 7.0},
            {"step": ["a"], "input": "  "}, {"version": "v1", "build": 12}, {"build": "3", "step": "a\u3000b\u00a0c\x1cd"},
            {"input": "\U0001f600 " * 70, "build": {"$int": "4"}}, {"step": "\u00e9" * 119 + "\U0001f600xyz"},
            {"study": "\u2028line\u0085next ", "version": "v\u00a02"}]


def body_of(sid):
    words = r.choice(WORDS + ["x" * 1500, ("long words " * 120).strip(), "a\u0000b", "quote ' and \\ backslash"])
    b = {"session_id": sid, "content": words}
    pick = r.random()
    if pick < 0.08:
        b["context"] = {}
    elif pick < 0.14:
        b["attachments"] = []
    elif pick < 0.2:
        b["faces"] = []
    elif pick < 0.42:
        b["context"] = r.choice(CONTEXTS)
    elif pick < 0.45:
        b["context"] = None
    raw = json.dumps(b, ensure_ascii=r.random() < 0.5)
    if b.get("context") and r.random() < 0.1:  # the key twice: json.loads keeps the last value
        raw = '{"context": {"step": "first"}, ' + raw[1:]
    return raw.encode()


KEY = re.compile(r"[0-9a-f]{32}")


def blank(text, keys):
    """The turn's keys (the ones each side made) as <key>, its times as <t>."""
    for k in keys:
        text = text.replace(k, "<key>")
    text = re.sub(r'("(?:since|at|ended)": )[0-9.e+-]+', r"\1<t>", text)
    return text


def objects(sid):
    out = {}
    for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/", recursive=True):
        out[o.object_name] = store.get_object(BUCKET, o.object_name).read()
    return out


def wipe(sid):
    for name in objects(sid):
        store.remove_object(BUCKET, name)


def queued():
    out = []
    for raw in Q.lrange(f"{PREFIX}engineer_talk", 0, -1):
        text = raw.decode()
        m = json.loads(text)
        body = base64.b64decode(m["body"]).decode()
        text = text.replace(m["body"], "<body>")
        for f in (m["headers"].get("origin"), m["properties"].get("reply_to"), m["properties"].get("delivery_tag")):
            if f:
                text = text.replace(f, "<random>")
        out.append((text, body))
    return out


def ask(port, sid, body):
    sub = Q.pubsub()
    sub.subscribe(f"chat:{sid}:live")
    sub.get_message(timeout=1.0)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/message", data=body, method="POST",
                                 headers={"Content-Type": "application/json", "X-User-Id": ME})
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    answer = (res.status, res.headers.get("Content-Type"), res.read())
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"].decode())
    sub.close()
    return answer, pushed


async def apply(db, sid, row, objs):
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, "
        "geometry_interpretation_id = NULL, updated_at = $10 WHERE id = $1", uuid.UUID(sid), row["purpose"],
        row["dimensionality"], row["input_kind"], json.dumps(row["messages"]), j(row["intake_gate"]),
        j(row["intake_patches"]), uuid.UUID(row["geometry_source_id"]) if row["geometry_source_id"] else None,
        uuid.UUID(row["job_id"]) if row["job_id"] else None, __import__("datetime").datetime.fromisoformat(SEEDED_AT))
    wipe(sid)
    for name, raw in objs.items():
        store.put_object(BUCKET, f"sessions/{sid}/{name}", io.BytesIO(raw), len(raw))
    Q.delete(f"{PREFIX}engineer_talk", f"{PREFIX}chat:turns:{sid}")
    # (the table's trigger stamps updated_at on every UPDATE: the stamp as written now tells whether the turn wrote)
    return await db.fetchval("SELECT updated_at FROM chat_sessions WHERE id = $1", uuid.UUID(sid))


async def left(db, sid, keys, stamped):
    row = await db.fetchrow("SELECT messages::text AS m, job_id::text AS j, intake_gate::text AS g, "
                            "updated_at <> $2 AS touched FROM chat_sessions WHERE id = $1", uuid.UUID(sid), stamped)
    objs = {blank(k, keys): blank(v.decode("utf-8", "replace"), keys) for k, v in objects(sid).items()}
    line = [blank(x.decode(), keys) for x in Q.lrange(f"{PREFIX}chat:turns:{sid}", 0, -1)]
    talks = [(blank(t, keys), blank(b, keys)) for t, b in queued()]
    return (blank(row["m"], keys), row["j"], row["g"], row["touched"]), objs, line, talks


def keys_made(sid, before):
    """The turn keys this ask made: those in the store now that were not seeded."""
    names = " ".join(objects(sid)) + " " + " ".join(x.decode() for x in Q.lrange(f"{PREFIX}chat:turns:{sid}", 0, -1))
    return sorted(set(KEY.findall(names)) - before, key=lambda k: names.index(k))


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    # an upload Opus has no path for (a whole thermal model)
    await db.execute("INSERT INTO geometry_sources (id, owner_id, organization_id, original_filename, suffix_hint, object_key, "
                     "sha256, size_bytes, created_at) VALUES ($1, 'recorder-user', $2, 'Board.ecxml', '.ecxml', "
                     "'sources/x/Board.ecxml', repeat('e', 64), 1024, now())", uuid.UUID(list(SOURCES)[3]),
                     uuid.UUID("0a000000-0000-4000-8000-000000000001"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/chat/message" in l]
    bad, asked, by, statuses, tally = 0, 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "300"))):
        sid = r.choice(OWN)
        plan_step = r.random() < 0.8
        row, objs, body = session_row(plan_step), store_seed(sid, plan_step), body_of(sid)
        seeded = set(KEY.findall(" ".join(objs) + " " + " ".join(v.decode("utf-8", "replace") for v in objs.values())))
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            stamped = await apply(db, sid, row, objs)
            had = len(lines())
            answer, pushed = await asyncio.to_thread(ask, port, sid, body)
            keys = keys_made(sid, seeded)
            status, ctype, raw = answer
            got.append(((status, ctype, blank(raw.decode("utf-8", "replace"), keys)), pushed,
                        await left(db, sid, keys, stamped), len(lines()) == had, keys))
        (pa, pp, pl, _, pk), (ra, rp, rl, by_rust, rk) = got
        asked += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        by[k] = by.get(k, 0) + 1
        if json.loads(body).get("context"):
            by[k + " with a context"] = by.get(k + " with a context", 0) + 1
        if not by_rust:
            if pa[0] != ra[0]:
                bad += 1
                print("DIFF status", rnd, sid, body[:200], "\n  python", pa[:2], pa[2][:300], "\n  rust  ", ra[:2],
                      ra[2][:300])
            continue
        if pa[0] == 200:
            reply = json.loads(pa[2])
            for name, on in (("queued", reply.get("engineer_reply")), ("card", reply.get("card")),
                             ("awaiting", reply.get("awaiting_confirmation")), ("pushed", pp),
                             ("answer kept", any("answer-" in n for n in pl[1]) and len(pk) > 0),
                             ("celery message", pl[3]), ("in the line", pl[2]), ("named", any('"named"' in b for _, b in pl[3])),
                             ("flow", any('"flow"' in b for _, b in pl[3])), ("first words", any(
                                 b.count("\\n") and '"text"' in b for _, b in pl[3])),
                             ("behind", any('"behind": true' in v for v in pl[1].values()))):
                if on:
                    tally[name] = tally.get(name, 0) + 1
        if (pa, pp, pl) != (ra, rp, rl):
            bad += 1
            if bad < 12:
                print("DIFF", rnd, sid, body[:200])
                for what, x, y in (("answer", pa, ra), ("pushed", pp, rp), ("row", pl[0], rl[0]), ("store", pl[1], rl[1]),
                                   ("line", pl[2], rl[2]), ("talks", pl[3], rl[3])):
                    if x != y:
                        print(f"  {what}:\n    python {x}\n    rust   {y}")
    await db.close()
    print(f"asked {asked}, statuses {statuses}, differ {bad}; {by}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
