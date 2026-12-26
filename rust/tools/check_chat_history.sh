#!/usr/bin/env bash
# The chat history through the front door: `GET /api/v1/chat/history/{session_id}` (api/v1/chat.get_chat_history).
# Before each ask the part is written at random: the session's columns (purpose, messages and the rest drawn from
# rust/engineer-owner-rs/inputs.jsonl, with a conversation's turns from rust/chat-history-rs/inputs.jsonl after them),
# the engineer's state (the newest message's pointer, the worker's turns line, each turn's reply slot in every state,
# the plan), the turns nobody typed and their slots, each reply's turn record and answer, the contexts and loose cards
# (drawn from rust/chat-extras-view-rs/inputs.jsonl), now and then a part check Opus asked to open again (AGAIN) or a
# route Opus set (ROUTES) with the part check they read, and the card's own records with main #650-#652's state beside them (the plan's record in each
# analysis or from before it kept one, the part check's proposal drawn for it or for another record, plan cards holding
# a form, a part and an "at", drawn from rust/card-part-rows-rs/inputs.jsonl); times around now, with missing, cut-off
# and non-dict records among them.
# The same part is asked of the Python API alone and of the Rust front door, the conversation put back between the two:
# status and body must be the same bytes, and so must the conversation and the card each one keeps (the replies it
# collected; a waiting plan card holding the part as it is now). Then
# the reply's own poll, `GET /api/v1/chat/engineer/{session_id}/{key}` (chat.engineer_reply), on one of the part's turns
# or one it never had, with messages sent during a run (their run-end records and settled marks) and the status line:
# compared the same way.
# A share of the parts (ROUTES, default 0.3) holds a route Opus set by one of its turns (route_set.json as set_route
# leaves it: each analysis, Opus meshing it or handing it over, a 2D case, what it was before, asked or taken), applied
# once that turn's reply is collected (chat._route_set: the note settled, the one turn nobody typed that may follow).
# Beside the bodies and the conversation every side is compared on everything it may write: every object under the
# session's store prefix (new keys and times blanked), the session's dimensionality, the Celery talk messages queued
# (envelope as kombu writes it, its random ids blanked, the body decoded), the conversation's line of turns, and how
# many times the request was counted (the rate-limit counts' change, the minute aside: a count given back on a hand-over
# must be the one taken, with no X-Forwarded-For, so by the connection's address).
# A share of the parts (MARKED, default 0.25) names faces or openings whose values a stored document holds and serde
# cannot (ints past 64 bits, dicts that read like one of the store's markers) or saferepr cuts (names past its 1024
# characters): the turn nobody typed after a route set carries them in its named faces and its flow (queue.rs writes
# them as Celery does). Tallied: the talk messages Rust queued holding each.
# A share of the asks (KEYED, default 0.3), history and poll alike, is sent by a caller with an API key in the header
# caller's place (check_api_keys.py ROUTE_KEYS: the owner's keys with its organisation, with none, expiring later,
# naming a plan; a colleague's; another tenant's; revoked, expired, forged and foreign tokens), every comparison above
# kept, the counts including the key's own bucket and its owner's plan window. Tallied per key: asks, status, who
# answered.
# A share of the parts with no study (KEPT, default 0.6 of them) is one no Opus path owns, on the older routes (agent AF): an FEA conversation
# whose last reply may be the application's fixed question (its buttons), the shell kept route confirmed, the request
# card's columns drawn from rust/brief-card-rs inputs (a plan typed or not), an approval waiting or dispatched with its
# card, a card in front or none (the older routes' sync puts the plan's card up, takes one back or does nothing), and
# the check with the stage's sizing now and then (SIZED: sized, still sizing, settled; the kept plans, the worker's
# record, a model that shells some bodies and keeps one solid), the parts reading and the shell plan's kept inputs (drawn
# from rust/sizes-said-rs inputs); now and then a reply to keep (Python's). Tallied: kept parts, their plan card, the
# stage's sizes or the shell count on it, the Proceed line, the buttons, the card, by who answered; the check fails when
# kept parts were asked and Rust drew none with the plan card and the stage's sizes on it.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
# GS=1 (the default): a geometry service (runtime/geometry_service.py, ADR-012) beside the front door, which then makes
# the part check's bookkeeping a route set waits for and Opus's reopen of the part check itself
# (units/check_bookkeeping.rs); GS=0: none (both Python's)
GS="${GS:-1}"
CH_ENV="$(mktemp -p "$LOGS" chat-history-env.XXXX)"
{ grep -v '^GEOMETRY_SERVICE_' "$ENV_FILE"
  if [ "$GS" = 1 ]; then echo 'GEOMETRY_SERVICE_URL=http://127.0.0.1:18300'; echo 'GEOMETRY_SERVICE_TOKEN=test-geometry-token'
  else echo 'GEOMETRY_SERVICE_URL='; fi; } > "$CH_ENV"
set -a; . "$CH_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$CH_ENV" FALLBACKS="$LOGS/chat-history-fallbacks.log" ROOT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200 18300; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
# each server in a process group of its own (run_api.sh starts Python as a child): the trap ends the whole group
setsid "$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/ch-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 setsid "$ROOT/rust/app/target/debug/run_api" >"$LOGS/ch-rust.log" 2>&1 & RS=$!
GSP=$RS
if [ "$GS" = 1 ]; then
  GEOMETRY_SERVICE_PORT=18300 setsid "$ROOT/.venv/bin/python" -m meshpipeline.runtime.geometry_service >"$LOGS/ch-service.log" 2>&1 & GSP=$!
fi
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill -TERM -- -$PY -$RS -$GSP 2>/dev/null || true; sleep 1; kill -KILL -- -$PY -$RS -$GSP 2>/dev/null || true; rm -f "$CH_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health
if [ "$GS" = 1 ]; then for _ in $(seq 1 60); do (exec 3<>/dev/tcp/127.0.0.1/18300) 2>/dev/null && break; sleep 1; done; fi

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, io, json, os, random, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import base64
import re
import redis
from minio import Minio
sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
import check_api_keys as K  # noqa: E402
store = Minio(os.environ.get("MINIO_ENDPOINT", "localhost:9000"), access_key=os.environ.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=os.environ.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=os.environ.get("MINIO_REGION", "us-east-1"))
BUCKET = os.environ.get("MINIO_BUCKET", "mesh-artifacts")
ROOT = os.environ["ROOT"]
OWN = [f"0a5e0000-0000-4000-8000-00000000000{i}" for i in range(1, 5)]
OTHERS = ["0b5e0000-0000-4000-8000-000000000001", "0a5e0000-0000-4000-8000-0000000000ff", "not-a-uuid",
          "0A5E0000-0000-4000-8000-000000000001"]
SOURCES = [f"0a90e000-0000-4000-8000-00000000000{i}" for i in range(1, 7)]
JOBS = [f"0a10b000-0000-4000-8000-0000000000{i:02d}" for i in range(1, 12)]
THEN = 1766400500.0  # chat-history-rs inputs' own "now"
r = random.Random(int(os.environ.get("SEED", "19")))
Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
PREFIX = os.environ.get("REDIS_KEY_PREFIX", "")


def drawn(path, fn, at):
    out = []
    for line in open(os.path.join(ROOT, "rust", path)):
        d = json.loads(line)
        if d.get("fn") == fn and len(d.get("args", [])) > at:
            out.append(d["args"][at])
    return out


SESSIONS = [s for s in drawn("engineer-owner-rs/inputs.jsonl", "owns_data", 0) if isinstance(s, dict)]
CONVERSATIONS = [m for m in drawn("chat-history-rs/inputs.jsonl", "history_messages", 0) if isinstance(m, list)]
SLOTS = [g for g in drawn("chat-history-rs/inputs.jsonl", "collect_step", 1) if g is not None]
UNASKED = [u for u in drawn("chat-history-rs/inputs.jsonl", "collect_step", 2) if u is not None]
TURNS = drawn("chat-extras-view-rs/inputs.jsonl", "reply_extras", 0)
ANSWERS = drawn("chat-extras-view-rs/inputs.jsonl", "reply_extras", 1)
CONTEXTS = drawn("chat-extras-view-rs/inputs.jsonl", "decorated", 1)
LOOSE = drawn("chat-extras-view-rs/inputs.jsonl", "decorated", 2)
PLANS = drawn("engineer-state-rs/inputs.jsonl", "latest_of", 2)
CARDS = [c for c in drawn("card-rules-rs/inputs.jsonl", "as_front", 1) + drawn("card-view-rs/inputs.jsonl", "live_card", 0)
         if isinstance(c, dict)]
LIVE = [(d["args"][1], d["args"][2]) for d in (json.loads(line) for line in open(os.path.join(ROOT, "rust",
        "card-part-rows-rs", "inputs.jsonl"))) if d.get("fn") == "live_rows_of" and isinstance(d["args"][1], dict)
        and isinstance(d["args"][2], dict) and d["args"][1].get("settings")]
STAGES = [s for s in drawn("card-part-rows-rs/inputs.jsonl", "part_rows", 0) if isinstance(s, dict)]
RECORDS = [None, {}, {"analysis": "fea", "flow": "", "said": "a bracket under load", "why": "FEA"},
           {"analysis": "external_cfd", "flow": "external", "said": "air over it", "why": "flow around"},
           {"analysis": "internal_cfd", "flow": "internal", "said": "water through it", "why": "flow through"},
           {"analysis": "cfd", "flow": "", "said": "a CFD mesh", "why": "not said"}, {"flow": "external"}]
KEYS = ["t-5d1c2e", "t-9a07bf", "t-c3e441", "t-0f0f0f", "k1", "k2"]
UNIT_MM, UNIT_BAD = "0a61e000-0000-4000-8000-0000000000b1", "0a61e000-0000-4000-8000-000000000002"
print(f"drawing from {len(SESSIONS)} sessions, {len(CONVERSATIONS)} conversations, {len(SLOTS)} slots, "
      f"{len(UNASKED)} unasked slots, {len(TURNS)} turn records")


#: openings and named faces holding what a stored document holds and serde cannot, or what saferepr cuts (MARKED)
MARKED_PATCHES = [
    [{"name": "inlet", "type": "inlet", "q": 10 ** 22, "m": {"$int": "5"}},
     {"name": "outlet", "type": "outlet", "area": -98765432109876543210}, {"$utf16": [104]}, {"$object": {"a": 1}}],
    [{"name": 12345678901234567890123, "type": "fixed"}, {"name": {"$int": "7"}, "type": {"$num": "NaN"}},
     {"name": "Top", "role": "load", "at": [2 ** 64, 1.5]}],
    [{"name": "Bolt holes " * 120, "type": "fixed"}, {"name": "Top", "role": "load"}],
    [{"name": "x" * 1500, "type": "inlet"}, {"name": "\U0001f600" * 1100, "type": "outlet"}],
    [{"name": "W\u00e4rme \U0001f600", "type": {"$int": "1"}, "big": 2 ** 70}, {"$int": "9"},
     {"name": "Base", "type": "fixed", "deep": {"a": {"b": {"c": 10 ** 30}}}}]]


def marked_talk(talks):
    """What the talk messages queued hold: an int past 64 bits, a dict that reads like a marker (their body), a
    kwargsrepr saferepr cut."""
    out = []
    for text, body in talks:
        big = []
        json.loads(body, parse_int=lambda d: big.append(abs(int(d)) >= 2 ** 63) or int(d))
        if any(big):
            out.append("an int past 64 bits")
        if re.search(r'"\$(int|utf16|object|num|codepoints)"', body):
            out.append("a dict like a marker")
        if ", ..." in json.loads(text)["headers"]["kwargsrepr"]:
            out.append("kwargsrepr cut")
    return out


def moved(v, now, then=THEN):
    if isinstance(v, float) and 1.7e9 < v < 1.9e9:
        return now - (then - v)
    if isinstance(v, dict):
        return {k: moved(x, now, then) for k, x in v.items()}
    if isinstance(v, list):
        return [moved(x, now, then) for x in v]
    return v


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


def keep(k, value):
    """Written as is, cut off, not a dict, or not there."""
    pick = r.random()
    if value is None or pick < 0.08:
        return drop(k)
    if pick < 0.11:
        return put(k, json.dumps(value).encode()[:-2])
    if pick < 0.13:
        return put(k, r.choice([b"[1, 2]", b"null", b'"text"']))
    put(k, value)


def get(k):
    try:
        return store.get_object(BUCKET, k).read()
    except Exception:  # noqa: BLE001 - not there
        return None




def records_of(sid):
    """Every object under the session's store prefix."""
    return {o.object_name: get(o.object_name)
            for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/", recursive=True)}


def put_back(sid, records):
    for name in records_of(sid):
        if name not in records:
            drop(name)
    for k, raw in records.items():
        put(k, raw) if raw is not None else drop(k)


def blank(text):
    """New turn keys (uuid4 hex) as <key>, times written as <t>."""
    text = re.sub(r"[0-9a-f]{32}", "<key>", text)
    return re.sub(r'("(?:at|settled_at|since|ended|began|requested_at|written_at|auto_rerun|withdrawn_at)": )'
                  r'-?[0-9][0-9.e+-]*', r"\1<t>", text)


def counts():
    return {k.decode(): int(Q.get(k) or 0) for k in Q.scan_iter(f"{PREFIX}rl:*")}


def talks(sid):
    out = []
    for raw in Q.lrange(f"{PREFIX}engineer_talk", 0, -1):
        text = raw.decode()
        m = json.loads(text)
        body = base64.b64decode(m["body"]).decode()
        text = text.replace(m["body"], "<body>")
        for f in (m["headers"].get("origin"), m["properties"].get("reply_to"), m["properties"].get("delivery_tag")):
            if f:
                text = text.replace(f, "<random>")
        out.append((blank(text), blank(body)))
    return out, [blank(x.decode()) for x in Q.lrange(f"{PREFIX}chat:turns:{sid}", 0, -1)]


UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def other_queues():
    """Every other Celery queue (the part check's naming and scout, the engineer's reading): each message decoded, its
    origin, reply_to (the publishing thread's own id), delivery tag and fresh uuids blanked, seeded ids kept."""
    out = {}
    for k in sorted(x.decode() for x in Q.scan_iter("*")):
        if k.startswith(("_kombu", "job:")) or k == f"{PREFIX}engineer_talk" or ":turns:" in k or Q.type(k) != b"list":
            continue
        msgs = []
        for raw in Q.lrange(k, 0, -1):
            try:
                m = json.loads(raw)
                m["body"] = json.loads(base64.b64decode(m["body"]))
                m.get("headers", {}).pop("origin", None)
                for f in ("reply_to", "delivery_tag"):
                    if f in m.get("properties", {}):
                        m["properties"][f] = "<random>"
                msgs.append(m)
            except (ValueError, KeyError, TypeError):
                msgs.append({"raw": raw.decode("utf-8", "replace")})
        text = UUID.sub(lambda m: m[0] if m[0][8:24] == "-0000-4000-8000-" else "<uuid>", json.dumps(msgs, sort_keys=True))
        out[k] = blank(text)
    return out


def clear_queues():
    for k in [x.decode() for x in Q.scan_iter("*")]:
        if not k.startswith(("_kombu", "job:")) and Q.type(k) == b"list":
            Q.delete(k)


def fresh_ids(raw, held):
    """A card id put up by the ask itself (card_rule.put_up: c_ and 12 random hex digits) as c_*; seeded ones kept."""
    if raw is None:
        return None
    if isinstance(raw, str):
        return re.sub(r"c_[0-9a-f]{12}", lambda m: m.group(0) if m.group(0).encode() in held else "c_*", raw)
    return re.sub(rb"c_[0-9a-f]{12}", lambda m: m.group(0) if m.group(0) in held else b"c_*", raw)


async def side(db, port, sid, canon, path, caller, held=frozenset()):
    """One ask and all it left: the answer, the conversation, the card kept, every object under the prefix, the
    dimensionality, the talk messages and the line, and the rate-limit counts' change (the minute's digits aside)."""
    if canon:
        Q.delete(f"{PREFIX}engineer_talk", f"{PREFIX}chat:turns:{canon}")
    clear_queues()
    before = counts()
    got = await asyncio.to_thread(ask, port, sid, path, caller)
    got = (got[0], got[1], fresh_ids(got[2], held))
    after = counts()
    changed = {}
    for k in after:  # (a key that went meanwhile is last minute's, expired)
        d = after[k] - before.get(k, 0)
        if d:
            name = re.sub(r"\d{6,}", "<minute>", k)
            changed[name] = changed.get(name, 0) + d
    if not canon:
        return got, None, None, None, None, None, changed
    row = await db.fetchrow("SELECT messages::text AS m, dimensionality AS d FROM chat_sessions WHERE id = $1",
                            uuid.UUID(canon))
    # records whose names differ only in a fresh turn key blank to one name: all of them are kept, in sorted order (one
    # left out by the collision would hide a write, and which one wins would follow the random keys' order)
    grouped = {}
    for k, v in records_of(canon).items():
        grouped.setdefault(blank(k), []).append(blank((v or b"").decode("utf-8", "replace")))
    objs = {k: fresh_ids(" | ".join(sorted(vs)), held) for k, vs in grouped.items()}
    return got, row["m"], fresh_ids(card_kept(canon), held), objs, row["d"], (talks(canon), other_queues()), changed


def card_kept(sid):
    """The card kept, byte for byte, its write's time aside."""
    import re
    raw = get(key(sid, "front_card.json")) if sid else None
    return None if raw is None else re.sub(rb'"at": -?[0-9][0-9.e+-]*', b'"at": *', raw)


def ask(port, sid, path, caller):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/" + path.format(sid=sid), method="GET",
                                 headers=caller)
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


async def seed(db, sid):
    now = time.time()
    s = r.choice(SESSIONS)
    if r.random() < float(os.environ.get("MARKED", "0.25")):
        s = {**s, "intake_patches": r.choice(MARKED_PATCHES)}
    talk = r.choice(CONVERSATIONS) if r.random() < 0.8 else []
    own = s.get("messages") if isinstance(s.get("messages"), list) else []
    msgs = own + [m for m in talk if r.random() < 0.85]
    j = lambda v: None if v is None else json.dumps(v)
    source = r.choice(SOURCES) if r.random() < 0.9 else None
    # the unit bound to it (the bookkeeping reads it): none, millimetres confirmed, a row the refs refuse
    unit = r.choice([None, None, UNIT_MM, UNIT_BAD]) if source == SOURCES[0] else None
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, "
        "geometry_interpretation_id = $10 WHERE id = $1", uuid.UUID(sid),
        s.get("purpose") if isinstance(s.get("purpose"), str) else None,
        s.get("dimensionality") if isinstance(s.get("dimensionality"), str) else None,
        s.get("input_kind") if isinstance(s.get("input_kind"), str) else None,
        json.dumps(msgs), j(s.get("intake_gate")), j(s.get("intake_patches")),
        uuid.UUID(source) if source else None,
        uuid.UUID(r.choice(JOBS)) if r.random() < 0.3 else None,
        uuid.UUID(unit) if unit else None)
    keys = r.sample(KEYS, r.randint(0, 4))
    ago = lambda: now - r.choice([1, 20, 90, 299, 301, 600, 1799, 1801, 3600, 86400])
    turns = [{"key": k, "began": ago(), **({"ended": ago(), "status": r.choice(["done", "failed", "stopped"])}
                                           if r.random() < 0.6 else {})} for k in keys]
    keep(key(sid, "turns.json"), {"turns": turns, **({"running": {"key": r.choice(keys), "at": ago()}}
                                                     if keys and r.random() < 0.4 else {})} if r.random() < 0.8 else None)
    newest = r.choice(keys) if keys else "k9"
    keep(key(sid, "owed.json"), {"key": newest, "since": ago(), "asked": keys} if r.random() < 0.8 else None)
    for k in keys:
        slot = moved(r.choice(SLOTS), now) if r.random() < 0.8 else None
        if isinstance(slot, dict):
            slot = {**slot, "key": k}
            if r.random() < 0.35:  # a message sent while a run went (engineer_chat.followup)
                job = r.choice(JOBS + ["not-a-run"])
                slot = {**slot, "job_id": job, "note": r.choice(["n1", "n2", ""])}
                mid = f"sessions/{sid}/engineer/midrun/"
                keep(mid + f"asked/{job}.json", {"key": r.choice(["t-ask", ""]), "notes": r.choice([["n1"], ["n2"], []])}
                     if r.random() < 0.4 else None)
                keep(mid + f"settled/{job}.json", {"at": ago()} if r.random() < 0.3 else None)
        keep(key(sid, f"reply/{k}.json"), slot)
        keep(key(sid, f"extras/turn-{k}.json"), r.choice(TURNS) if r.random() < 0.6 else None)
        keep(key(sid, f"extras/answer-{k}.json"), r.choice(ANSWERS) if r.random() < 0.4 else None)
    keep(key(sid, "plan.json"), moved(r.choice(PLANS), now) if PLANS and r.random() < 0.5 else None)
    us = r.sample(["u1", "u2", "u3"], r.randint(0, 3))
    keep(key(sid, "extras/unasked.json"), us + ([r.choice(["", 5, None])] if r.random() < 0.2 else []))
    for u in us:
        row = moved(r.choice(UNASKED), now) if r.random() < 0.5 else {
            "kind": "study round", "at": ago(), **({"status": r.choice(["done", "failed", "stopped"]),
                                                    "reply": r.choice(["Round 1 is built.", "", "Stopped part way"]),
                                                    "ended": ago()} if r.random() < 0.7 else {})}
        keep(key(sid, f"extras/unasked-{u}.json"), row)
    card = moved(r.choice(CARDS), now, 1766300060.75) if r.random() < 0.6 else None
    if card and r.random() < 0.5:
        card = {**card, "state": "waiting", **({"kind": "plan"} if r.random() < 0.6 else {})}
    if card and card.get("kind") == "plan" and LIVE and r.random() < 0.6:  # Opus's plan card: its form and its part
        form, part = r.choice(LIVE)
        card = {**card, "form": form, **({"part": part} if r.random() < 0.8 else {}),
                **({"at": ago()} if r.random() < 0.6 else {})}
    keep(key(sid, "front_card.json"), card)
    # (mostly a record that says the analysis: one that does not is settled first from the route or the purpose, a write
    # that is Python's, card_part.settle_record; those stay in the draw)
    record = r.choice(RECORDS[2:6] if r.random() < 0.5 else RECORDS)
    keep(f"sessions/{sid}/geometry_check/opus_stage.json", record)
    flow = (record or {}).get("flow") or {"external_cfd": "external", "internal_cfd": "internal"}.get(
        (record or {}).get("analysis"), "")
    if r.random() < 0.6 and STAGES:
        proposal = {**r.choice(STAGES), **({"flow": flow} if flow and r.random() < 0.9 else {})}
        keep(f"sessions/{sid}/geometry_check/scout.json", {"status": "done", "facts": {}, "proposal": proposal,
                                                            "opus_stage": record if r.random() < 0.8 else {}})
    else:
        drop(f"sessions/{sid}/geometry_check/scout.json")
    keep(key(sid, "doing.json"), {"key": r.choice(keys or ["k9"]), "doing": r.choice(["Building mesh 2", "Reading the part"]),
                                   "at": ago()} if r.random() < 0.4 else None)
    keep(key(sid, "extras/contexts.json"), r.choice(CONTEXTS) if r.random() < 0.5 else None)
    keep(key(sid, "extras/loose.json"), r.choice(LOOSE) if r.random() < 0.5 else None)
    # a part check Opus asked to open again by one of the turns (AGAIN, default 0.25): run here with a geometry service
    again = None
    if r.random() < float(os.environ.get("AGAIN", "0.25")):
        again = {"key": r.choice(keys or ["k9"]), "state": r.choice(["asked"] * 4 + ["done", "failed"]),
                 "said": "run the check again", "at": ago(),
                 **({"reply": "Opening the part check again."} if r.random() < 0.3 else {})}
    keep(key(sid, "part_again.json"), again)
    if again and r.random() < 0.75:
        # the turn that asked has ended, and is the newest message (else a newer one answered since drops it)
        k = again["key"]
        keep(key(sid, f"reply/{k}.json"), {"key": k, "status": "done", "since": ago(), "ended": ago(),
                                           "reply": "I will run the part check again."})
        keep(key(sid, "owed.json"), {"key": k, "since": ago(), "asked": keys + [k]} if r.random() < 0.85 else
             {"key": "k-newer", "since": ago(), "asked": keys + [k, "k-newer"]})
    note = route_note(keys, ago) if r.random() < float(os.environ.get("ROUTES", "0.3")) else None
    if note and again and r.random() < 0.5:
        note["key"] = again["key"]   # one turn asked both: the reopen, then the route (`_after_reply`'s order)
    keep(key(sid, "route_set.json"), note)
    if note and r.random() < 0.7:
        # the turn that set it has ended (its reply left a plan or a question, or nothing), and it is the newest message
        k = note["key"]
        slot = {"key": k, "status": "done", "since": ago(), "ended": ago(), "reply": "Set: an FEA solid (structural)."}
        slot.update(r.choice([{}, {}, {"card": True, "plan": "2 mm tets"}, {"answered_unread": True}]))
        keep(key(sid, f"reply/{k}.json"), slot)
        keep(key(sid, f"extras/turn-{k}.json"), r.choice([None, {"asked": {"q": "Through or around?"}}, {"steps": []}]))
        keep(key(sid, "owed.json"), {"key": k, "since": ago(), "asked": keys + [k]})
    if (note and r.random() < 0.5) or (again and r.random() < 0.8):
        # the part check the bookkeeping and the reopen read: still under way (its naming queued once the route is set),
        # stopped or timed out (a step run again, by itself once when its worker went away), ready, confirmed, a naming
        # already asked; the worker's heartbeats now and then
        gc = f"sessions/{sid}/geometry_check/"
        status = r.choice(["scouted", "scouted", "pending", "failed", "failed", "ready"])
        check = {"status": status, "session_id": sid, "written_at": now - r.choice([5, 60, 900, 5000])}
        if status in ("scouted", "ready") or r.random() < 0.4:
            check["facts"] = {"size_mm": [120.5, 40.0, 3.25], "bodies": 1}
        if status == "failed":
            check.update(reason=r.choice(["the worker drawing your part stopped", "the worker naming your part stopped",
                                          "the drawing took too long", "the naming step did not answer",
                                          "the geometry check could not be started: no worker"]),
                         retry=r.choice(["scout", "naming", None]), named=False)
            if r.random() < 0.3:
                check["auto_rerun"] = now - 100
        keep(gc + "scout.json", check if r.random() < 0.95 else r.choice([[1], "x"]))
        keep(gc + "confirmed.json", {"fea_mesh_as": "solid"} if r.random() < 0.2 else None)
        keep(gc + "naming.json", {"session_id": sid, "purpose_text": "Structural FEA of the solid.",
                                  "requested_at": now - r.choice([30, 3000])} if r.random() < 0.35 else None)
        keep(gc + "progress.json", r.choice([{"scout": {"marker": check["written_at"], "ended_at": now - 2}},
                                             {"naming": {"picked_at": now - 20, "beat_at": now - 1}},
                                             {"naming": {"picked_at": now - 20, "ended_at": now - 1}}])
             if r.random() < 0.3 else None)
    return note["key"] if note else (again["key"] if again and again["state"] == "asked" else None)


# KEPT (default 0.35): a part no Opus path owns - the older routes' history (its card read after their sync, the fixed
# question's buttons, the plan card a reload draws with the stage's sizing and the shell plan's count)
def dicts(xs):
    return [x for x in xs if isinstance(x, dict)]


def plain(v):
    return "$" not in json.dumps(v)


BRIEF_COLUMNS = {"request_txt": str, "review_brief_txt": str, "mesh_engine": str, "requested_mesh_fidelity": str,
                 "domain": str, "engine_params": dict, "intake_submitted": bool, "intake_patches": list}
BRIEFS = [f for f in drawn("brief-card-rs/inputs.jsonl", "brief_of", 0) if isinstance(f, dict) and plain(f)
          and isinstance(f.get("request_txt"), str)]
SEEN = [t for t in dicts(drawn("part-matches-view-rs/inputs.jsonl", "shown", 1)) + dicts(drawn("parts-poll-rs/inputs.jsonl",
        "cost_owed", 0)) if t.get("table") and plain(t)]
READINGS = [x for x in dicts(drawn("part-matches-view-rs/inputs.jsonl", "shown", 3)) if plain(x)]
NOTES_K = [n for n in drawn("part-matches-view-rs/inputs.jsonl", "shown", 0) if isinstance(n, list) and n and plain(n)]
SIZE_PLANS = [a for a in dicts(drawn("plan-look-rs/inputs.jsonl", "planned_look_at", 0)) if a.get("zones")][:200]
SHELL_INPUTS = [a for a in dicts(drawn("shell-plan-count-rs/inputs.jsonl", "shell_count", 1)) if a.get("version") == 1 and plain(a)]
SIZE_ROWS = [{"elements": 412000, "minutes": 3}, {"elements": 883835, "minutes": 7, "usual_minutes": 4},
             {"elements": 8300000, "at_least": True, "minutes": 65, "usual_minutes": 40}, {"elements": 1100000, "minutes": 95},
             {"elements": 24000, "minutes": 1}, {"elements": "412000", "minutes": "3"}, {"minutes": 12}, {}]
KEPT_OPENERS = ["I need a static stress mesh of this bracket", "FEA of the mount, steel, fixed at the bolt holes",
                "Mesh it for a stress check under 2 kN", "static structural, aluminium, 3 mm elements please"]
KEPT_LINES = ["Is this about a fluid flowing through or around the part (CFD), or about the part's own strength, stress or "
              "vibration (FEA)?", "Is this about cooling something with air or liquid, or about heat moving through a solid "
              "part?", "Got it. What is it made of?", "Here's the plan. Press Proceed on the card to start it.", "Thanks."]
print(f"KEPT: {len(BRIEFS)} briefs, {len(SEEN)} parts tables, {len(SIZE_PLANS)} kept plans, {len(SHELL_INPUTS)} shell inputs")


def a_sizing(now):
    """The check's sizing (fea_check.planned_sizes through the check's time box): (what, the fact, the objects)."""
    roll, objects = r.random(), {}
    if roll < 0.5:
        return "sized", {"sized": True, "full": dict(r.choice(SIZE_ROWS))}, objects
    if roll < 0.85:
        fact = {"sizing": True, **({"until": now + r.choice([3600, -3600])} if r.random() < 0.7 else {})}
        if r.random() < 0.2:
            fact["where"] = "vm"
        if r.random() < 0.6:
            objects["progress.json"] = {"naming": r.choice([{"picked_at": now - 50, "beat_at": now - 2},
                                                            {"picked_at": now - 900, "beat_at": now - 800},
                                                            {"picked_at": now - 50, "ended_at": now - 400}])}
        return "under way", fact, objects
    return "not sized", {"sized": False, "why": "The worker sizing the mesh stopped before it finished"}, objects


async def seed_kept(db, sid):
    """A part no Opus path owns: an FEA conversation on the older routes (the shell kept route confirmed), its plan
    typed or not, its approval waiting or dispatched with the card it was approved with, its check with the stage's
    sizing now and then, the parts reading, the kept plans and the shell plan's inputs; a card in front or none;
    nothing of Opus's (now and then a reply to keep, which is Python's). (what of the sizing was seeded, or None)"""
    now = time.time()
    s = r.choice(SESSIONS)
    f = r.choice(BRIEFS)
    got = {k: (f.get(k) if isinstance(f.get(k), t) else None) for k, t in BRIEF_COLUMNS.items()}
    msgs = [{"role": "user", "content": r.choice(KEPT_OPENERS)}, {"role": "assistant", "content": r.choice(KEPT_LINES)}]
    if r.random() < 0.3:
        msgs += [{"role": "user", "content": "it is aluminium"}, {"role": "assistant", "content": r.choice(KEPT_LINES)}]
    request_txt = r.choices([got["request_txt"], None, "  "], [0.75, 0.2, 0.05])[0]
    purpose = "structural" if r.random() < 0.75 else (f.get("purpose") if isinstance(f.get("purpose"), str) else None)
    approval = {"status": r.choice(["awaiting_confirmation"] * 3 + ["dispatched"]),
                "payload": {"purpose": purpose, "engine": got["mesh_engine"],
                            **({"repair_goal": r.choice(["meshing", "standalone"])} if r.random() < 0.3 else {})}}
    if approval["status"] == "dispatched" and r.random() < 0.8:
        approval.update(card={"title": "Plan · Bracket", "engine": "gmsh", "rows": [["Elements", "about 412,000"]]},
                        job_id=r.choice(JOBS))
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, "
        "geometry_interpretation_id = NULL, request_txt = $10, review_brief_txt = $11, mesh_engine = $12, "
        "requested_mesh_fidelity = $13, domain = $14, engine_params = $15::jsonb, intake_submitted = $16, "
        "user_notes = $17::jsonb WHERE id = $1", uuid.UUID(sid), purpose,
        s.get("dimensionality") if isinstance(s.get("dimensionality"), str) else None,
        s.get("input_kind") if isinstance(s.get("input_kind"), str) else None, json.dumps(msgs),
        j({"approval": approval}), j(got["intake_patches"]),
        uuid.UUID(r.choice(SOURCES)) if r.random() < 0.7 else None,
        uuid.UUID(r.choice(JOBS)) if r.random() < 0.2 else None,
        request_txt, got["review_brief_txt"], got["mesh_engine"], got["requested_mesh_fidelity"], got["domain"],
        j(got["engine_params"]), bool(got["intake_submitted"]), j(r.choice(NOTES_K)) if NOTES_K and r.random() < 0.5 else None)
    for name in ("turns.json", "owed.json", "plan.json", "extras/unasked.json", "route_set.json", "part_again.json",
                 "doing.json", "extras/contexts.json", "extras/loose.json"):
        keep(key(sid, name), None)
    if r.random() < 0.08:  # a reply to keep (an owed turn): Python's
        keep(key(sid, "owed.json"), {"key": "k1", "since": now - 30, "asked": ["k1"]})
        keep(key(sid, "reply/k1.json"), {"key": "k1", "status": "done", "since": now - 30, "ended": now - 5, "reply": "Done."})
    gc = f"sessions/{sid}/geometry_check/"
    keep(gc + "opus_stage.json", None)
    keep(gc + "confirmed.json", {"fea_mesh_as": "shell"} if r.random() < 0.5 else None)
    table = r.choice(SEEN) if SEEN and r.random() < 0.8 else None
    facts = {"fea_measure": {"part_words": table}} if table else {}
    sizing, objects = None, {}
    if r.random() < float(os.environ.get("SIZED", "0.6")):
        sizing, facts["fea_plan"], objects = a_sizing(now)
    # the check through its time box: ready, done, or still drawn or named (scouted, now and then a preview; pending), its
    # marker's time around now, the naming's marker now and then
    status = r.choice(["ready"] * 6 + ["done", "scouted", "pending"])
    check = {"status": status, "source": "sessions/x/upload/part.step", "facts": facts,
             "written_at": now - r.choice([30, 5000])}
    if status == "scouted" and r.random() < 0.4:
        check["preview"] = "running"
    keep(gc + "scout.json", check if r.random() < 0.92 else None)
    keep(gc + "part_matches.json", r.choice(READINGS) if READINGS and r.random() < 0.4 else None)
    keep(gc + "fea_plans.json", {"full": r.choice(SIZE_PLANS)} if SIZE_PLANS and r.random() < 0.6 else None)
    keep(gc + "shell/plan_inputs.json", r.choice(SHELL_INPUTS) if SHELL_INPUTS and r.random() < 0.4 else None)
    keep(gc + "progress.json", objects.get("progress.json"))
    keep(gc + "naming.json", {"session_id": sid, "purpose_text": "FEA", "requested_at": now - r.choice([30, 3000])}
         if r.random() < 0.3 else None)
    rows = (table or {}).get("table") or []
    spec = None
    if sizing == "sized" and len(rows) > 1 and r.random() < 0.4:  # a model that shells some bodies, keeps one solid
        spec = {"key": "0" * 20, "read": {"bodies": {"Part_1": {"treatment": "solid"},
                                                     **{f"Part_{k}": {"treatment": "shell"} for k in range(2, len(rows) + 1)}}},
                "edits": [], "asked": [], "at": 1766400000.5, "route": "fea"}
        sizing = "sized, a mix"
    keep(gc + "model_spec.json", spec)
    keep(gc + "model_spec_reading.json", None)
    card = None
    if CARDS and r.random() < 0.6:
        card = {**moved(r.choice(CARDS), now, 1766300060.75), "form": None}
        card.pop("part", None)
        if r.random() < 0.6:
            card = {**card, "kind": "plan", "state": r.choice(["waiting", "waiting", "approved", "withdrawn"])}
    keep(key(sid, "front_card.json"), card)
    return sizing or "no sizing"


def route_note(keys, ago):
    """route_set.json as set_route leaves it (route_set.keep), for one of the part's turns."""
    analysis = r.choice(["fea", "fea", "external_cfd", "internal_cfd", "cfd"])
    opus = r.random() < 0.8
    two_d = not opus and r.random() < 0.3
    row = {"key": r.choice(keys or ["k9"]), "analysis": analysis, "opus": opus and not two_d,
           "said": r.choice(["stress in the bracket", "air over it", "water through it", "Str\u00f6mung \U0001f600"]),
           "why": "read in their words", "dimensionality": "2D" if two_d else "",
           "state": r.choice(["asked"] * 5 + ["done", "failed"]), "at": ago(),
           "was": r.choice(["", "fea", "external_cfd", analysis])}
    if r.random() < 0.1:
        del row["opus"]
    return row


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    await db.execute("INSERT INTO geometry_interpretations (id, owner_id, organization_id, geometry_source_id, unit, "
                     "scale_to_metres, basis, evidence) VALUES ($1, 'recorder-user', $2, $3, 'mm', 0.001, "
                     "'user_confirmed', 'told in the chat')", uuid.UUID(UNIT_MM),
                     uuid.UUID("0a000000-0000-4000-8000-000000000001"), uuid.UUID(SOURCES[0]))
    fb = os.environ["FALLBACKS"]
    lines = lambda: len(open(fb).read().splitlines()) if os.path.exists(fb) else 0
    bad, asked, seen, tally, polled, ptally = 0, 0, {}, {}, 0, {}
    # (KEYED) a share of the asks sent by a key caller in the header caller's place (check_api_keys.ROUTE_KEYS), drawn
    # from a Random of its own so the parts seeded are the same with or without them
    K.route_keys_ready()
    kr, keyed, ktally = random.Random(int(os.environ.get("SEED", "19")) + 1), float(os.environ.get("KEYED", "0.3")), {}
    caller = ["header", {}]

    async def both(sid, canon, path):
        """The same ask of Python, then of Rust with the part put back between: (python, rust, by Rust, route note)."""
        caller[:] = K.route_caller(kr, keyed, "recorder-user")
        before = await db.fetchrow("SELECT messages::text AS m, dimensionality AS d FROM chat_sessions WHERE id = $1",
                                   uuid.UUID(canon)) if canon else None
        records = records_of(canon) if canon else {}
        held = set(re.findall(rb"c_[0-9a-f]{12}", b" ".join(v or b"" for v in records.values())))
        py = await side(db, 18100, sid, canon, path, caller[1], held)
        if canon:
            await db.execute("UPDATE chat_sessions SET messages = $2::jsonb, dimensionality = $3 WHERE id = $1",
                             uuid.UUID(canon), before["m"], before["d"])
            put_back(canon, records)
        had = lines()
        rs = await side(db, 18200, sid, canon, path, caller[1], held)
        note = records.get(key(canon, "route_set.json")) if canon else None
        K.caller_tally(ktally, ("history " if path.startswith("history") else "poll ") + caller[0]
                       if caller[0] != "header" else "header", lines() == had, py[0][0])
        return py, rs, lines() == had, (before["m"] if before else None), note

    def route_tally(t, who, py, note):
        """A route note asked before the ask and taken by it (and the turn nobody typed queued after it)."""
        if not note or py[3] is None:
            return
        now = next((v for name, v in py[3].items() if name.endswith("/engineer/route_set.json")), "")
        if '"state": "asked"' in note.decode("utf-8", "replace") and '"state": "done"' in now:
            t[f"{who}: a route applied"] = t.get(f"{who}: a route applied", 0) + 1
            if py[5] and py[5][0][0]:  # (talks queued, turns line), other queues: a talk was queued
                t[f"{who}: a route applied, the turn nobody typed asked"] = \
                    t.get(f"{who}: a route applied, the turn nobody typed asked", 0) + 1

    def kept_tally(t, who, py, records):
        """A reopen asked before the ask and settled by it (done or failed), and the part check's tasks queued."""
        if py[3] is None:
            return
        was = (records.get(key(py_sid[0], "part_again.json")) or b"").decode("utf-8", "replace")
        now = next((v for name, v in py[3].items() if name.endswith("/engineer/part_again.json")), "")
        for state in ("done", "failed"):
            if '"state": "asked"' in was and f'"state": "{state}"' in now:
                t[f"{who}: a reopen settled {state}"] = t.get(f"{who}: a reopen settled {state}", 0) + 1
        for q, v in (py[5][1] if py[5] else {}).items():
            for task in ("name_geometry", "scout_geometry", "engineer_preread"):
                if task in v:
                    t[f"{who}: {task} queued"] = t.get(f"{who}: {task} queued", 0) + 1

    py_sid = [None]

    def differs(what, rnd, sid, py, rs):
        names = ("answer", "messages", "card", "store", "dimensionality", "talks and line", "counted")
        for n, x, y in zip(names, py, rs):
            if x != y and isinstance(x, dict) and isinstance(y, dict):
                for k in sorted(set(x) | set(y)):
                    if x.get(k) != y.get(k):
                        print(f"{what} DIFF", rnd, sid, caller[0], n, k, "\n  python", str(x.get(k))[:1500],
                              "\n  rust  ", str(y.get(k))[:1500])
            elif x != y:
                print(f"{what} DIFF", rnd, sid, caller[0], n, "\n  python", str(x)[:1500], "\n  rust  ", str(y)[:1500])

    for rnd in range(int(os.environ.get("ROUNDS", "100"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 6 == 0 else [])
        for sid in sids:
            canon, kept_seed = None, None
            if sid in OWN:
                # (on the parts with no study of their own: beside a study the older routes' sync is Python's)
                if sid in OWN[1::2] and r.random() < float(os.environ.get("KEPT", "0.6")):
                    kept_seed = await seed_kept(db, sid)
                else:
                    await seed(db, sid)
                canon = sid
            seeded = records_of(canon) if canon else {}
            py_sid[0] = canon
            py, rs, by_rust, before, note = await both(sid, canon, "history/{sid}")
            asked += 1
            kept_tally(tally, "Rust" if by_rust else "Python", py, seeded)
            seen[py[0][0]] = seen.get(py[0][0], 0) + 1
            who = "Rust" if by_rust else "Python"
            k = f"{who} answered {py[0][0]}"
            tally[k] = tally.get(k, 0) + 1
            route_tally(tally, who, py, note)
            if py[0][0] == 200 and who == "Rust" and rs[5]:
                for name in set(marked_talk(rs[5][0][0])):
                    tally[f"talk: {name}"] = tally.get(f"talk: {name}", 0) + 1
            if py[0][0] == 200 and who == "Rust":
                body = json.loads(py[0][2])
                for name, on in (("kept a reply", py[1] != before), ("card", body.get("card")),
                                 ("still answering", body.get("engineer_reply")), ("restage", body.get("restage")),
                                 ("brief", body.get("brief")), ("last run", body.get("last_job_id"))):
                    if on:
                        tally[name] = tally.get(name, 0) + 1
            if py[0][0] == 200 and json.loads(py[0][2]).get("opus") is False:
                body = json.loads(py[0][2])
                mesh = (body.get("brief") or {}).get("mesh_plan") or {} if isinstance(body.get("brief"), dict) else {}
                for name, on in (("kept part", True), ("kept: the plan card", body.get("brief")),
                                 ("kept: the stage's sizes on it", "planned" in mesh or "base_size_mm" in mesh),
                                 ("kept: the shell plan's count on it", mesh.get("noun") == "shell elements" and "planned" in mesh),
                                 ("kept: its Proceed line", (body.get("brief") or {}).get("proceed_ask")
                                  if isinstance(body.get("brief"), dict) else None),
                                 ("kept: the buttons", body.get("choices")), ("kept: a card", body.get("card"))):
                    if on:
                        tally[f"{name}, by {who}"] = tally.get(f"{name}, by {who}", 0) + 1
                if kept_seed:
                    tally[f"kept: sizing {kept_seed}, by {who}"] = tally.get(f"kept: sizing {kept_seed}, by {who}", 0) + 1
            if py != rs:
                bad += 1
                if bad < 8:
                    differs("", rnd, sid, py, rs)
            # the reply's own poll (GET /chat/engineer/{sid}/{key}) on one of the part's turns (typed or not), or one it
            # never had; another tenant's part or no session id at all now and then
            if not canon:
                pa, pr, _, _, _ = await both(sid, None, "engineer/{sid}/k1")
                polled += 1
                ptally[f"poll: no part of ours {pa[0][0]}"] = ptally.get(f"poll: no part of ours {pa[0][0]}", 0) + 1
                if pa != pr:
                    bad += 1
                    differs("POLL", rnd, sid, pa, pr)
                continue
            noted = await seed(db, canon)
            k = noted if noted and r.random() < 0.7 else r.choice(KEYS + ["u1", "u2", "u3", "t-none"])
            seeded = records_of(canon)
            py, rs, by_rust, _, note = await both(sid, canon, "engineer/{sid}/" + k)
            polled += 1
            who = "Rust" if by_rust else "Python"
            kept_tally(ptally, "poll: " + who, py, seeded)
            body = json.loads(py[0][2]) if py[0][0] == 200 else {}
            k2 = f"poll: {who} answered {py[0][0]} {body.get('status', '')}"
            ptally[k2] = ptally.get(k2, 0) + 1
            route_tally(ptally, "poll: " + who, py, note)
            if who == "Rust" and py[0][0] == 200 and rs[5]:
                for name in set(marked_talk(rs[5][0][0])):
                    ptally[f"poll: talk: {name}"] = ptally.get(f"poll: talk: {name}", 0) + 1
            if who == "Rust" and body.get("followup") is not None:
                ptally["poll: a follow-up"] = ptally.get("poll: a follow-up", 0) + 1
            if py != rs:
                bad += 1
                if bad < 8:
                    differs("POLL", rnd, sid + " " + k, py, rs)
    await db.close()
    print(f"asked {asked}, statuses {seen}, differ {bad}; {tally}")
    kept_all = sum(v for k, v in tally.items() if k.startswith("kept part,"))
    kept_rust = tally.get("kept part, by Rust", 0)
    kept_brief = tally.get("kept: the plan card, by Rust", 0)
    kept_sized = tally.get("kept: the stage's sizes on it, by Rust", 0)
    print(f"kept parts: {kept_all}, answered by Rust {kept_rust} ({kept_brief} with the plan card, {kept_sized} with the "
          f"stage's sizes on it)")
    if kept_all and not (kept_rust and kept_brief and kept_sized):
        bad += 1
    print(f"polls {polled}: {ptally}")
    print(f"key callers ({sum(ktally.values())} asks, KEYED={keyed}): {dict(sorted(ktally.items()))}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
