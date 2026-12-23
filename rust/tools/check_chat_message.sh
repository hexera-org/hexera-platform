#!/usr/bin/env bash
# A chat message through the front door: `POST /api/v1/chat/message` (api/v1/chat.chat_message -> _chat_turn ->
# message.accept). Before each ask the conversations are written again: one of the caller's own in its organisation,
# another member's in the same organisation, one of the caller's in another organisation and one with none, another
# owner's in another organisation, and an id with no row. The body is a `ChatMessageWithContext` drawn at random: a
# session id spelled every way uuid.UUID reads or refuses (or none, or no string), words (none, blank by str.isspace,
# a zero-width space, said, no string), attachments, faces and context valid or refused (too many, a face id off the
# pattern or too long, a label too long, non-ASCII digits, no object), plus bodies that are no JSON, no object, NaN,
# half a surrogate pair, repeated keys, other content types, past the 1 MiB the front door reads, and credentials
# (the caller, another user, none; the mesh API key right, wrong or missing), gzip asked or not and the console relay's
# x-relay-encoding, and keys a 422's rendering drops (`_sa...`). Compared: status, body bytes and the encoding headers. The same request is asked of the Python API alone and of the Rust front door, the
# conversations put back between the two: status and body must be the same bytes, and so must what each side leaves
# (the conversations' rows, the count of runs, the Celery queues). A request Rust leaves to Python is a turn, which
# appends the message and asks the intake's model or queues Opus's turn: both sides are Python then, and only the
# status is compared (counted apart). Every model provider is rust/tools/fake_models.py, which answers nothing scripted
# (a 500), so no request leaves the machine. The tally says how many asks Rust answered itself.
# Needs the recording stack up. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18352}" PY_PORT="${PY_PORT:-18320}" RS_PORT="${RS_PORT:-18420}"
CM_ENV="$(mktemp -p "$LOGS" chat-message-env.XXXX)"
# a made-up key, every provider and the web search at the fake one; one short attempt, so a turn left to Python ends soon
{ grep -v '^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|WEB_SEARCH\)_BASE_URL=\|^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|TAVILY\)_API_KEY=\|^MESH_API_KEY=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_' "$ENV_FILE"
  for p in OPENAI ANTHROPIC DEEPINFRA; do
    case $p in ANTHROPIC) echo "ANTHROPIC_BASE_URL=http://127.0.0.1:$FAKE/anthropic";;
      *) echo "${p}_BASE_URL=http://127.0.0.1:$FAKE/$(echo $p | tr A-Z a-z)/v1";; esac
    echo "${p}_API_KEY=test-key"
  done
  echo "WEB_SEARCH_BASE_URL=http://127.0.0.1:$FAKE/search"; echo 'TAVILY_API_KEY='
  echo 'MESH_API_KEY=check-mesh-key'; echo 'INTAKE_MAX_ATTEMPTS=1'; echo 'INTAKE_TIMEOUT=1.0'; echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; } > "$CM_ENV"
set -a; . "$CM_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$CM_ENV" FALLBACKS="$LOGS/chat-message-fallbacks.log" ROOT FAKE PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/cm-fake.log" 2>&1 & FK=$!
"$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/cm-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" "$ROOT/rust/app/target/debug/run_api" >"$LOGS/cm-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $FK $PY $RS 2>/dev/null || true; rm -f "$CM_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, gzip, json, os, random, sys, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis

e = os.environ
ORG_A, ORG_B = "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
ME = "recorder-user"
# (id, owner, organisation): the caller's own; a member's of the same organisation; the caller's in another and in none;
# another owner's elsewhere
SESSIONS = [("0c4a7000-0000-4000-8000-000000000001", ME, ORG_A),
            ("0c4a7000-0000-4000-8000-000000000002", "other@example.com", ORG_A),
            ("0c4a7000-0000-4000-8000-000000000003", ME, ORG_B),
            ("0c4a7000-0000-4000-8000-000000000004", ME, None),
            ("0c4a7000-0000-4000-8000-000000000005", "other@example.com", ORG_B)]
MISSING = "0c4a7000-0000-4000-8000-0000000000ff"
r = random.Random(int(e.get("SEED", "37")))


def sid_value():
    s = r.choice([x[0] for x in SESSIONS[1:]] * 3 + [SESSIONS[0][0], MISSING, MISSING])
    return r.choice([s] * 30 + [s.upper(), s.replace("-", ""), "{" + s + "}", "urn:uuid:" + s, " " + s, s[:-1],
                               "not-a-uuid", "", None, 5, [s], True])


CONTENT = ["", "", " ", "\x1c\x1f", "\u3000\t\n", "\u0085", "\u200b", "hello", "make the mesh finer near the hole",
           "yes", "é ✓", None, 5, ["x"], "x" * 3000]
ATTACH = [[], ["att-1"], ["a", "b", "c", "d", "e"], ["a"] * 6, [1], "x", None, [None]]
FACES = [[], [{"id": "Face_12", "label": "round Ø15 mm"}], [{"id": "Part_2_Region_3"}], [{"id": "Face_1"}] * 20,
         [{"id": "Face_1"}] * 21, [{"id": "Face_x"}], [{"id": "Face_1", "label": "x" * 81}],
         [{"id": "Face_1", "label": "x" * 80}], [{"id": "Face_\u0661"}], [{"id": "Face_1\n"}],
         [{"id": "Face_" + "1" * 36}], [{"id": "Face_" + "1" * 35}], [{"label": "x"}], [{"id": "Face_1", "extra": 1}],
         ["Face_1"], None, [{"id": 5}], [{"id": "Face_1", "label": None}]]
CONTEXT = [None, {}, {"study": "0c4a7000-0000-4000-8000-0000000000aa"}, {"version": 3, "x": 1.5e5}, "x", [1], 5]


def a_body():
    """(bytes, content type)."""
    roll = r.random()
    if roll < 0.85:
        b = {}
        if r.random() < 0.95:
            b["session_id"] = sid_value()
        if r.random() < 0.8:
            b["content"] = r.choice(CONTENT)
        if r.random() < 0.3:
            b["attachments"] = r.choice(ATTACH[:4] * 3 + ATTACH)
        if r.random() < 0.35:
            b["faces"] = r.choice(FACES[:4] * 3 + FACES)
        if r.random() < 0.2:
            b["context"] = r.choice(CONTEXT)
        if r.random() < 0.05:
            b["unknown"] = {"ignored": True}
        if r.random() < 0.04:
            # keys FastAPI's 422 rendering drops (jsonable_encoder's sqlalchemy_safe)
            b[r.choice(["_sa", "_sample", "_sa_x", "sa_"])] = 1
            if r.random() < 0.5:
                b["context"] = {"_save": 1, "b": 2}
        items = list(b.items())
        r.shuffle(items)
        raw = json.dumps(dict(items), ensure_ascii=r.random() < 0.5).encode()
        return raw, r.choice(["application/json"] * 8 + ["application/json; charset=utf-8", "Application/JSON"])
    s = r.choice([x[0] for x in SESSIONS] + [MISSING])
    return r.choice([
        (b"", "application/json"), (b"null", "application/json"), (b"[]", "application/json"),
        (b"5", "application/json"), (b"{", "application/json"),
        (('{"session_id": "%s", "content": NaN}' % s).encode(), "application/json"),
        (('{"session_id": "%s", "content": "\\ud800"}' % s).encode(), "application/json"),
        (('{"session_id": "%s", "content": "a", "content": " "}' % s).encode(), "application/json"),
        (('{"session_id": "%s", "content": "hi"}' % s).encode(), "text/plain"),
        (('{"session_id": "%s", "content": "hi"}' % s).encode(), ""),
        (b'\xef\xbb\xbf{"content": "hi"}', "application/json"),
        (json.dumps({"session_id": s, "content": " " * r.choice([1100, 1300, 9000])}).encode(), "application/json"),
        (json.dumps({"session_id": s, "content": "\x01" * r.choice([1100, 1600]), "attachments": 5}).encode(),
         "application/json"),
        (json.dumps({"content": "hi", "_sa": 1}).encode(), "application/json"),
        # a 422 that grows past the gzip floor from a small body (floats are written longer than sent, echoed twice)
        (("{\"content\": [" + ",".join(["1e15"] * r.choice([200, 230, 260])) + "]}").encode(), "application/json"),
        (json.dumps({"session_id": {"_sa": 1}}).encode(), "application/json"),
        (json.dumps([{"_sa": 1}]).encode(), "application/json"),
        (('{"session_id": "%s", "content": 123456789012345678901234567890}' % s).encode(), "application/json"),
        (('{"session_id": "%s", "content": " ", "context": {"n": 123456789012345678901234567890}}' % s).encode(),
         "application/json"),
        (('{"session_id": "%s", "content": " ", "context": {"a": 1e5, "b": -0.0, "c": 1E-7}}' % s).encode(),
         "application/json"),
        (('{"session_id": "%s", "content": " ", "context": {"\\ud800": 1}}' % s).encode(), "application/json"),
        (json.dumps({"session_id": s, "content": " " * 1_100_000}).encode(), "application/json"),
        (json.dumps({"session_id": s, "content": " ", "context": {"d": [[[[[[[[[[[[1]]]]]]]]]]]]}}).encode(),
         "application/json"),
    ])


def ask(port, body, ctype, user, query, key, extra):
    headers = {"Content-Type": ctype} if ctype else {}
    headers.update(extra)
    if key:
        headers["X-API-Key"] = key
    if user:
        headers["X-User-Id"] = user
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/chat/message{query}", data=body, method="POST",
                                 headers=headers)
    try:
        res = urllib.request.urlopen(req, timeout=180)
    except urllib.error.HTTPError as err:
        res = err
    kept = tuple((h, res.headers.get(h)) for h in ("Content-Type", "Content-Encoding", "x-relay-encoded", "Vary"))
    raw = res.read()
    if "gzip" in (res.headers.get("Content-Encoding") or "") + (res.headers.get("x-relay-encoded") or ""):
        raw = gzip.decompress(raw)  # (the gzip header holds the time it was written: the bytes inside are compared)
    return res.status, kept, raw


async def apply(db):
    await db.execute("DELETE FROM chat_sessions WHERE id::text LIKE '0c4a7000-%'")
    for sid, owner, org in SESSIONS:
        await db.execute(
            "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, "
            "created_at, updated_at) VALUES ($1, $2, $3, '[{\"role\": \"assistant\", \"content\": \"What is the mesh "
            "for?\"}]', '{}', false, '2026-03-05 09:00:00+00', '2026-03-05 09:00:00+00')",
            uuid.UUID(sid), owner, uuid.UUID(org) if org else None)


Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))


def queues():
    out = {}
    for k in Q.keys("*"):
        if b"rl:" in k or b"run_log" in k:
            continue
        if Q.type(k) == b"list":
            out[k] = Q.llen(k)
    return out


async def left(db):
    sessions = [tuple(x) for x in await db.fetch(
        "SELECT id::text, owner_id, organization_id::text, messages::text, intake_gate::text, job_id::text, "
        "updated_at FROM chat_sessions ORDER BY id")]
    runs = await db.fetchval("SELECT count(*) FROM simulation_jobs")
    return sessions, runs


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/chat/message" in l]
    bad, asked, turns, statuses, by, tally = 0, 0, 0, {}, {}, {}
    for rnd in range(int(e.get("ROUNDS", "400"))):
        body, ctype = a_body()
        user = r.choice([ME] * 12 + ["other@example.com", None])
        query = r.choice([""] * 15 + ["?x=1"])
        key = r.choice(["check-mesh-key"] * 18 + ["wrong-key", None])
        # the console's relay asks for a compressed reply's encoding by name
        extra = r.choice([{}] * 6 + [{"Accept-Encoding": "gzip"}, {"Accept-Encoding": "gzip", "x-relay-encoding": "1"},
                                     {"x-relay-encoding": "1"}])
        if len(body) > 1000 and r.random() < 0.5:
            extra = {"Accept-Encoding": "gzip", "x-relay-encoding": "1"}
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            await apply(db)
            q0 = queues()
            had = len(lines())
            answer = await asyncio.to_thread(ask, port, body, ctype, user, query, key, extra)
            q1 = queues()
            got.append((answer, await left(db), {k: q1.get(k, 0) - q0.get(k, 0) for k in set(q0) | set(q1)
                                                if q1.get(k, 0) != q0.get(k, 0)}, len(lines()) == had))
        (pa, pl, pq, _), (ra, rl, rq, by_rust) = got
        asked += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        by[k] = by.get(k, 0) + 1
        try:
            detail = json.loads(pa[2]).get("detail")
        except (ValueError, AttributeError):
            detail = None
        if isinstance(detail, list):
            why = f"{pa[0]}: " + ",".join(sorted({str(i.get("type")) for i in detail if isinstance(i, dict)}))
            tally[why] = tally.get(why, 0) + 1
        elif isinstance(detail, str):
            why = f"{pa[0]}: " + detail[:40]
            tally[why] = tally.get(why, 0) + 1
        if not by_rust:
            # a turn (or a body Rust leaves to Python): Python on both sides, each run on its own copy of the rows
            turns += 1
            if pa[0] != ra[0]:
                bad += 1
                print("DIFF status", rnd, user, body[:300], "\n  python", pa[:2], pa[2][:300], "\n  rust  ", ra[:2],
                      ra[2][:300])
            continue
        if pl != rl or pq or rq:
            bad += 1
            print("RUST ANSWERED, BUT SOMETHING WAS WRITTEN", rnd, body[:300], "\n  python", pl, pq, "\n  rust  ", rl, rq)
        if pa != ra:
            bad += 1
            if bad < 15:
                print("DIFF", rnd, user, query, ctype, body[:300], "\n  python", pa, "\n  rust  ", ra)
    await db.close()
    print(f"asked {asked}, statuses {statuses}, differ {bad}, left to Python on both sides (status only) {turns}; "
          f"{by}; {tally}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
