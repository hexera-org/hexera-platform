#!/usr/bin/env bash
# The chat history through the front door: `GET /api/v1/chat/history/{session_id}` (api/v1/chat.get_chat_history).
# Before each ask the part is written at random: the session's columns (purpose, messages and the rest drawn from
# rust/engineer-owner-rs/inputs.jsonl, with a conversation's turns from rust/chat-history-rs/inputs.jsonl after them),
# the engineer's state (the newest message's pointer, the worker's turns line, each turn's reply slot in every state,
# the plan), the turns nobody typed and their slots, each reply's turn record and answer, the contexts and loose cards
# (drawn from rust/chat-extras-view-rs/inputs.jsonl), now and then a part check opened again or a route Opus set (those
# are Python's), and the card's own records with main #650-#652's state beside them (the plan's record in each
# analysis or from before it kept one, the part check's proposal drawn for it or for another record, plan cards holding
# a form, a part and an "at", drawn from rust/card-part-rows-rs/inputs.jsonl); times around now, with missing, cut-off
# and non-dict records among them.
# The same part is asked of the Python API alone and of the Rust front door, the conversation put back between the two:
# status and body must be the same bytes, and so must the conversation and the card each one keeps (the replies it
# collected; a waiting plan card holding the part as it is now). Then
# the reply's own poll, `GET /api/v1/chat/engineer/{session_id}/{key}` (chat.engineer_reply), on one of the part's turns
# or one it never had, with messages sent during a run (their run-end records and settled marks) and the status line:
# compared the same way.
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$ENV_FILE" FALLBACKS="$LOGS/chat-history-fallbacks.log" ROOT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in 18100 18200; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/rust/tools/run_api.sh" 18100 >"$LOGS/ch-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT=18200 "$ROOT/rust/app/target/debug/run_api" >"$LOGS/ch-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $PY $RS 2>/dev/null || true; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready http://127.0.0.1:18100/health; wait_ready http://127.0.0.1:18200/health

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, io, json, os, random, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
from minio import Minio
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
print(f"drawing from {len(SESSIONS)} sessions, {len(CONVERSATIONS)} conversations, {len(SLOTS)} slots, "
      f"{len(UNASKED)} unasked slots, {len(TURNS)} turn records")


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


#: what Python's path may write besides the conversation (the card sync, a reopen, a route set): put back between asks
WRITTEN = ["front_card.json", "part_again.json", "route_set.json", "plan.json"]
#: and beside the part check (the record settled, the check drawn again)
CHECKED = ["opus_stage.json", "scout.json"]


def records_of(sid):
    return {**{key(sid, n): get(key(sid, n)) for n in WRITTEN},
            **{f"sessions/{sid}/geometry_check/{n}": get(f"sessions/{sid}/geometry_check/{n}") for n in CHECKED}}


def card_kept(sid):
    """The card kept, byte for byte, its write's time aside."""
    import re
    raw = get(key(sid, "front_card.json")) if sid else None
    return None if raw is None else re.sub(rb'"at": -?[0-9][0-9.e+-]*', b'"at": *', raw)


def ask(port, sid, path="history/{sid}"):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/" + path.format(sid=sid), method="GET",
                                 headers={"X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=60)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


async def seed(db, sid):
    now = time.time()
    s = r.choice(SESSIONS)
    talk = r.choice(CONVERSATIONS) if r.random() < 0.8 else []
    own = s.get("messages") if isinstance(s.get("messages"), list) else []
    msgs = own + [m for m in talk if r.random() < 0.85]
    j = lambda v: None if v is None else json.dumps(v)
    await db.execute(
        "UPDATE chat_sessions SET purpose = $2, dimensionality = $3, input_kind = $4, messages = $5::jsonb, "
        "intake_gate = $6::jsonb, intake_patches = $7::jsonb, geometry_source_id = $8, job_id = $9, "
        "geometry_interpretation_id = NULL WHERE id = $1", uuid.UUID(sid),
        s.get("purpose") if isinstance(s.get("purpose"), str) else None,
        s.get("dimensionality") if isinstance(s.get("dimensionality"), str) else None,
        s.get("input_kind") if isinstance(s.get("input_kind"), str) else None,
        json.dumps(msgs), j(s.get("intake_gate")), j(s.get("intake_patches")),
        uuid.UUID(r.choice(SOURCES)) if r.random() < 0.9 else None,
        uuid.UUID(r.choice(JOBS)) if r.random() < 0.3 else None)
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
    # a part check opened again, or a route Opus set, by one of the turns: Python's (now and then)
    keep(key(sid, "part_again.json"), {"key": r.choice(keys or ["k9"]), "state": r.choice(["asked", "done", "failed"]),
                                        "said": "it is CFD", "analysis": "internal_cfd", "at": ago(),
                                        **({"reply": "Opening the part check again."} if r.random() < 0.5 else {})}
         if r.random() < 0.15 else None)
    keep(key(sid, "route_set.json"), {"key": r.choice(keys or ["k9"]), "state": r.choice(["asked", "done"]),
                                       "route": "fea", "in_turn": True, "at": ago()} if r.random() < 0.1 else None)


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = os.environ["FALLBACKS"]
    lines = lambda: len(open(fb).read().splitlines()) if os.path.exists(fb) else 0
    bad, asked, seen, tally, polled, ptally = 0, 0, {}, {}, 0, {}
    for rnd in range(int(os.environ.get("ROUNDS", "100"))):
        sids = OWN + ([r.choice(OTHERS)] if rnd % 6 == 0 else [])
        for sid in sids:
            canon = None
            if sid in OWN:
                await seed(db, sid)
                canon = sid
            before = await db.fetchval("SELECT messages::text FROM chat_sessions WHERE id = $1", uuid.UUID(canon)) \
                if canon else None
            records = records_of(canon) if canon else {}
            py = await asyncio.to_thread(ask, 18100, sid)
            py_kept = await db.fetchval("SELECT messages::text FROM chat_sessions WHERE id = $1", uuid.UUID(canon)) \
                if canon else None
            py_card = card_kept(canon)
            if canon:
                await db.execute("UPDATE chat_sessions SET messages = $2::jsonb WHERE id = $1", uuid.UUID(canon), before)
                for k, raw in records.items():
                    put(k, raw) if raw is not None else drop(k)
            had = lines()
            rs = await asyncio.to_thread(ask, 18200, sid)
            rs_kept = await db.fetchval("SELECT messages::text FROM chat_sessions WHERE id = $1", uuid.UUID(canon)) \
                if canon else None
            rs_card = card_kept(canon)
            asked += 1
            seen[py[0]] = seen.get(py[0], 0) + 1
            who = "Rust" if lines() == had else "Python"
            k = f"{who} answered {py[0]}"
            tally[k] = tally.get(k, 0) + 1
            if py[0] == 200 and who == "Rust":
                body = json.loads(py[2])
                for name, on in (("kept a reply", py_kept != before), ("card", body.get("card")),
                                 ("still answering", body.get("engineer_reply")), ("restage", body.get("restage")),
                                 ("brief", body.get("brief")), ("last run", body.get("last_job_id"))):
                    if on:
                        tally[name] = tally.get(name, 0) + 1
            if (py, py_kept, py_card) != (rs, rs_kept, rs_card):
                bad += 1
                if bad < 8:
                    print("DIFF", rnd, sid, "\n  python", py, py_kept, py_card, "\n  rust  ", rs, rs_kept, rs_card)
            # the reply's own poll (GET /chat/engineer/{sid}/{key}) on one of the part's turns (typed or not), or one it
            # never had; another tenant's part or no session id at all now and then
            if not canon:
                pa, pr = await asyncio.to_thread(ask, 18100, sid, "engineer/{sid}/k1"), \
                    await asyncio.to_thread(ask, 18200, sid, "engineer/{sid}/k1")
                polled += 1
                ptally[f"poll: no part of ours {pa[0]}"] = ptally.get(f"poll: no part of ours {pa[0]}", 0) + 1
                if pa != pr:
                    bad += 1
                    print("POLL DIFF", rnd, sid, "\n  python", pa, "\n  rust  ", pr)
                continue
            await seed(db, canon)
            k = r.choice(KEYS + ["u1", "u2", "u3", "t-none"])
            before = await db.fetchval("SELECT messages::text FROM chat_sessions WHERE id = $1", uuid.UUID(canon))
            records = records_of(canon)
            py = await asyncio.to_thread(ask, 18100, sid, "engineer/{sid}/" + k)
            py_kept = await db.fetchval("SELECT messages::text FROM chat_sessions WHERE id = $1", uuid.UUID(canon))
            py_card = card_kept(canon)
            await db.execute("UPDATE chat_sessions SET messages = $2::jsonb WHERE id = $1", uuid.UUID(canon), before)
            for kk, raw in records.items():
                put(kk, raw) if raw is not None else drop(kk)
            had = lines()
            rs = await asyncio.to_thread(ask, 18200, sid, "engineer/{sid}/" + k)
            rs_kept = await db.fetchval("SELECT messages::text FROM chat_sessions WHERE id = $1", uuid.UUID(canon))
            rs_card = card_kept(canon)
            polled += 1
            who = "Rust" if lines() == had else "Python"
            body = json.loads(py[2]) if py[0] == 200 else {}
            k2 = f"poll: {who} answered {py[0]} {body.get('status', '')}"
            ptally[k2] = ptally.get(k2, 0) + 1
            if who == "Rust" and body.get("followup") is not None:
                ptally["poll: a follow-up"] = ptally.get("poll: a follow-up", 0) + 1
            if (py, py_kept, py_card) != (rs, rs_kept, rs_card):
                bad += 1
                if bad < 8:
                    print("POLL DIFF", rnd, sid, k, "\n  python", py, py_kept, py_card, "\n  rust  ", rs, rs_kept, rs_card)
    await db.close()
    print(f"asked {asked}, statuses {seen}, differ {bad}; {tally}")
    print(f"polls {polled}: {ptally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
