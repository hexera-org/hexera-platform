#!/usr/bin/env bash
# A change or a second look sent on a finished run through the front door: `POST /api/v1/simulation/{job_id}/dispute`
# (api/v1/simulation.dispute_job -> send_change -> _to_opus). Before each ask the run is written at random:
#   - its status (every jobstatus), its tenant (the caller's organisation, another, none) and its dispatch payload
#     (none, empty, not an object, a session id spelled every way uuid.UUID reads or refuses, and the run's kind as
#     run-owner-rs's inputs draw it: purposes, dimensionality, flow kinds, shell or solid, model specs, a recorded
#     owner or hand-off, the upload's file);
#   - the conversations: none, one or two whose job_id is the run, one by the payload's session id in the caller's
#     organisation or another's;
# (now and then shaped like the recordings' markers), and a `DisputeIn` body: marks (none to past the limit) with every optional field, words (none, blank by
#   str.isspace, said), both modes, bodies past the 1 MiB the front door reads, and bodies pydantic refuses or converts, other content types, credentials. The
#   same request is asked of the Python API alone and of the Rust front door, the run put back between the two:
#   status and body must be the same bytes, and so must what each side leaves (the run's row, the conversations'
#   columns, the count of runs, the Celery queues). A run whose conversation is kept and that Rust leaves to Python goes
#   to Python on both sides, where the send-back asks Opus or the kept route's reply writes the card; for those only
#   the status is compared (counted apart). The tally says how many Rust answered itself.
# A share of the rounds (SENDBACK, default 0.5) is the send-back on a kept conversation (send_change -> _to_opus ->
# chat._engineer_reply -> engineer_chat.ask): the run finished (or not), its conversation found by the run or by the
# payload's session id, written as an Opus part after its run or as a kept route's (purpose, dimensionality, messages,
# the plan's approval dispatched or moved on, named faces, the upload; now and then held by a colleague of the same
# organisation), its store as Opus left it (the plan's record, the stage's confirmation, the card in front, the latest
# pointer with its slot in each state, the plan kept, the question the last turn ended on and its answer, now and then a
# record cut off or one only Python's json.loads reads) and the run's times; the body words (and now and then marks, a
# NUL, blank words) in either mode. Compared, Opus's key (uuid4) and the times written blanked: status and body; the
# conversation's messages and whether its row was written; every object under the session's store prefix; the Celery
# talk messages queued (the envelope as kombu writes it, random ids blanked, the body decoded); the conversation's
# line of turns (talk_order); and what was pushed on the part's channel. Every model provider is
# rust/tools/fake_models.py (a 500 for anything), so no request leaves the machine.
# A share of the send-backs (MARKS, default 0.3) carries marks (with words, or none: then a turn nobody typed), each with
# what the screen puts on it (words, a button, a size, its normal, faces picked on the finished mesh), and the session's
# face map seeded as the product keeps it (rust/tools/seed_face_map.py: the check's token and faces.npz, the scout's early
# map, a map named whose object is gone, none, bytes cut off, a map of another dtype, a unit only Python reads): with no
# face map kept every mark is said untied (Rust answers), with one the marks are tied by Python. Tallied by what was
# seeded and who answered.
# On a part no Opus path owns (the kept routes) Rust answers the older path's outcomes that need no model call: the "good
# enough" box's second look put on the part's card, kept in the conversation and answered with the card; the 409s of a
# run whose conversation is gone. Those are compared whole: answers with a new card's id blanked, the rows by content
# with whether each was written, every stored object of the conversations (each side starts from none in a plain round).
# A colleague's session on Opus's part, and words holding a NUL there (Python's 500), are Rust's too. The tally names
# each reason Rust left an ask to Python, in the words its log gives.
# A share of those kept rounds (REBUILD, default 0.6) sends a rebuild (words that ask a change, or doubt the mesh and
# ask a second look; now and then marks, Python's): change_request.asks_change picks the change (_change_request) or
# the second look (_second_look), the card goes up (joined to a waiting change card of the same run) and the reply is
# change_reply.written's model call, the provider's answers scripted (words, a claim the truth checks name, a leak,
# empty, failures): the run's final result and viewer payload seeded (none, measured fields, a reviewer's verdict, a
# place index or bytes only Python reads), the session's runs log (chat_runs.json) as kept, a waiting change card in
# front now and then. Compared besides: every provider request (method, path, headers, body) and the decision-cache
# records each side wrote (each side starts with none).
# A share of the asks (KEYED, default 0.3), send-backs and plain rounds alike, is sent by a caller with an API key in the
# header caller's place (check_api_keys.py ROUTE_KEYS: the owner's keys with its organisation, with none, expiring later,
# naming a plan; a colleague's; another tenant's; revoked, expired, forged and foreign tokens), every comparison above
# kept; every ask also compares how it was counted (the rate-limit counts' change: the key's bucket and its owner's plan
# window, or the header caller's; a hand-over after the credential resolved gives back what it counted). Tallied per
# key: asks, status, who answered.
# A share of the KEPT rebuilds (KEPT_MARKS, default 0) carries marks (each with what the screen puts on it: words, a
# button, a size, its normal, faces picked) with the session's face map seeded as the product keeps it (as MARKS seeds
# it): change_request.asks_change over user_dispute's marks picks the change or the second look, _change_facts ties
# the marks (resolve_marks) and reads their asks (mark_asks), the kinds ask (no mark on the part) and cannot (only what
# this mesh cannot make at a spot: no card, the reply alone) included; the run's final result names its engine now and
# then, the payload its purpose, engine and mesh_as. A share of the kept rounds (FAILED, default 0) is a failed run
# whose viewer payload is seeded as _finished_parent reads it (mesh_available and review, either, neither, bytes json
# refuses or only Python reads, a list). Both draw from a Random of their own, so the default runs are the same.
# Needs the recording stack up and rust/app built (target/debug/run_api, or RUN_API). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
PY_PORT="${PY_PORT:-18300}" RS_PORT="${RS_PORT:-18400}" FAKE="${MODELS_FAKE_PORT:-18354}"
DP_ENV="$(mktemp -p "$LOGS" dispute-env.XXXX)"
# a made-up key, every provider and the web search at the fake one; one short attempt, so a turn left to Python ends soon
{ grep -v '^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|WEB_SEARCH\)_BASE_URL=\|^\(OPENAI\|ANTHROPIC\|DEEPINFRA\|TAVILY\)_API_KEY=\|^MESH_API_KEY=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_' "$ENV_FILE"
  for p in OPENAI ANTHROPIC DEEPINFRA; do
    case $p in ANTHROPIC) echo "ANTHROPIC_BASE_URL=http://127.0.0.1:$FAKE/anthropic";;
      *) echo "${p}_BASE_URL=http://127.0.0.1:$FAKE/$(echo $p | tr A-Z a-z)/v1";; esac
    echo "${p}_API_KEY=test-key"
  done
  echo "WEB_SEARCH_BASE_URL=http://127.0.0.1:$FAKE/search"; echo 'TAVILY_API_KEY='
  echo 'INTAKE_MAX_ATTEMPTS=1'; echo 'INTAKE_TIMEOUT=1.0'; echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; } > "$DP_ENV"
trap 'rm -f "$DP_ENV"' EXIT
set -a; . "$DP_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$DP_ENV" FALLBACKS="$LOGS/dispute-fallbacks.log" ROOT CHECK_TMP="$LOGS" PY_PORT RS_PORT FAKE \
  RS_LOG="$LOGS/dp-rust.log"
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
FK= PY= RS=
# every server started here is stopped on the way out, and the database and the store go back to the seed: what this
# check wrote must not reach the next check
trap 'kill $FK $PY $RS 2>/dev/null || true; rm -f "$DP_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
"$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/dp-fake.log" 2>&1 & FK=$!
# (the face pick's reference: numpy over OpenBLAS's Haswell kernel, rust/RULES.md - marks are tied through face_at)
OPENBLAS_CORETYPE=Haswell "$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/dp-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" "${RUN_API:-$ROOT/rust/app/target/debug/run_api}" >"$LOGS/dp-rust.log" 2>&1 & RS=$!
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, base64, datetime, io, json, os, random, re, sys, time, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import asyncpg
import redis
from minio import Minio

sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
from seed_face_map import dumps, face_map, picked, seeded_with, split_quads  # noqa: E402
import check_api_keys as K  # noqa: E402
from model_scenarios import js, oa_err, r_text, response  # noqa: E402

ROOT = os.environ["ROOT"]
ORG_A, ORG_B = "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
JOBS = [f"0d15e000-0000-4000-8000-00000000000{i}" for i in range(1, 7)]
MISSING = "0d15e000-0000-4000-8000-0000000000ff"
SID = "0d5e5000-0000-4000-8000-000000000001"      # the session a payload names
LINKED = ["0d5e5000-0000-4000-8000-000000000011", "0d5e5000-0000-4000-8000-000000000012"]
STATUSES = ["succeeded", "succeeded", "succeeded", "failed", "failed", "cancelled", "running", "pending", "queued",
            "pending_review"]
r = random.Random(int(os.environ.get("SEED", "29")))
KR, KEYED = random.Random(int(os.environ.get("SEED", "29")) + 1), float(os.environ.get("KEYED", "0.3"))
# (KEPT_MARKS, FAILED) their own Random: the rounds the default draws stay the same with or without them
MR, KEPT_MARKS = random.Random(int(os.environ.get("SEED", "29")) + 2), float(os.environ.get("KEPT_MARKS", "0"))
FR, FAILED = random.Random(int(os.environ.get("SEED", "29")) + 3), float(os.environ.get("FAILED", "0"))

# the run's kind, as run-owner-rs's recorded inputs draw it (owns' own argument)
KINDS = []
for line in open(os.path.join(ROOT, "rust/run-owner-rs/inputs.jsonl")):
    d = json.loads(line)
    a = d["args"][0] if d.get("args") else None
    if isinstance(a, dict) and "\\ud" not in json.dumps(a) and "\\u0000" not in json.dumps(a):
        KINDS.append(a)
SESSION_IDS = [SID, SID, SID, SID.upper(), SID.replace("-", ""), "{" + SID + "}", "urn:uuid:" + SID, MISSING, "",
               None, 0, 5, "not-a-uuid", [SID], {"id": SID}, True]


def payload():
    roll = r.random()
    if roll < 0.12:
        return None
    if roll < 0.22:
        return {}
    if roll < 0.27:
        return r.choice([[1, 2], "payload", 3, True])
    p = dict(r.choice(KINDS)) if r.random() < 0.8 else {}
    for k in ("session_id",):
        p.pop(k, None)
    if r.random() < 0.6:
        p["session_id"] = r.choice(SESSION_IDS)
    if r.random() < 0.3:
        p["job_id"], p["owner_id"] = "0d15e000-0000-4000-8000-000000000001", "recorder-user"
    if r.random() < 0.1:
        # plain dicts shaped like the recordings' markers (run-owner-rs reads those as Python values)
        p[r.choice(["route_handoff", "run_owner", "purpose", "geometry"])] = r.choice([
            {"$object": {"mesh_as": "solid"}}, {"$codepoints": [111, 112, 117, 115]}, {"$date": "x"},
            {"$tuple": ["opus"]}, {"$utf16": [111, 112, 117, 115]}, {"ref": {"$object": {"suffix_hint": ".ecxml"}}}])
    return p


def gone():
    """Now and then (GONE, default 0.15) what a finished run lost: its workspace purged (with or without the seed the
    delivery kept, `review_seed`), the upload it was made from purged."""
    if r.random() >= float(os.environ.get("GONE", "0.15")):
        return {}
    return {"purged": r.random() < 0.7, "seed": r.random() < 0.5, "upload": r.random() < 0.4}


def a_case(job):
    return {
        "job": job, "status": r.choice(STATUSES), "org": r.choice([ORG_A] * 6 + [ORG_B, None]), "payload": payload(),
        "linked": r.choice([0] * 7 + [1, 1, 2]),
        "named": r.choice([None] * 3 + [ORG_A, ORG_B]), "gone": gone(),
    }


def flag():
    f = {"x": r.choice([0, 1.5, -2.25, 1e-9, 12345678901234567890]), "y": r.uniform(-50, 50), "z": r.choice([0, 3])}
    for k, pool in (("span", [None, 4.0, 0, 12]), ("patch", ["", "Face_3", "Mid_2", "x" * 200]),
                    ("note", ["", "finer here", "this looks wrong", "é ✓ \u3000"]),
                    ("normal", [None, [0, 0, 1], [0.0, 1.0, 0.0]]),
                    ("faces", [None, [], [{"id": "Face_12", "label": "round Ø15 mm"}], [{"id": "Face_1"}] * 20]),
                    ("ask", [None, "finer", "coarser", "size", "quality", "layers", "look"]),
                    ("size_mm", [None, 0.5, 2, 1e6, 1000000])):
        if r.random() < 0.35:
            f[k] = r.choice(pool)
    if r.random() < 0.05:
        f["extra"] = {"ignored": True}
    return f


BAD_FLAGS = [{"x": "1", "y": 0, "z": 0}, {"x": True, "y": 0, "z": 0}, {"x": 1, "y": 0}, {"x": 1, "y": 0, "z": 0, "span": "4"},
             {"x": 1, "y": 0, "z": 0, "patch": None}, {"x": 1, "y": 0, "z": 0, "normal": [0, 1]},
             {"x": 1, "y": 0, "z": 0, "faces": [{"id": ""}]}, {"x": 1, "y": 0, "z": 0, "faces": [{"id": "F", "label": None}]},
             {"x": 1, "y": 0, "z": 0, "faces": [{"id": "Face_1"}] * 21}, {"x": 1, "y": 0, "z": 0, "ask": "bigger"},
             {"x": 1, "y": 0, "z": 0, "size_mm": 0}, {"x": 1, "y": 0, "z": 0, "size_mm": 1000001},
             {"x": 1, "y": 0, "z": 0, "size_mm": -0.0}, {"x": 1, "y": 0, "z": 0, "faces": [{"id": "x" * 129}]}, "flag", None]
COMMENTS = ["", "", " ", "\x1c\x1f", "\u3000\t\n", "make it finer at the fillet", "good enough for a modal check", "x" * 2500,
            "é ✓"]


def a_body():
    """(bytes, content type, what it is)."""
    roll = r.random()
    if roll < 0.75:
        n = r.choice([0, 0, 0, 1, 1, 2, 3, 20, 21, 25])
        b = {}
        if n or r.random() < 0.5:
            b["flags"] = [flag() for _ in range(n)]
        if r.random() < 0.8:
            b["comment"] = r.choice(COMMENTS)
        if r.random() < 0.5:
            b["mode"] = r.choice(["rebuild", "accept", "accept", "other", ""])
        if r.random() < 0.05:
            b["unknown"] = 1
        raw = json.dumps(b, ensure_ascii=r.random() < 0.5).encode()
        return raw, r.choice(["application/json"] * 8 + ["application/json; charset=utf-8", "Application/JSON"]), "valid?"
    if roll < 0.88:
        b = {"flags": [r.choice(BAD_FLAGS)], "comment": "c"}
        return json.dumps(b).encode(), "application/json", "refused"
    return r.choice([
        (b"", "application/json", "empty"), (b"[]", "application/json", "list"), (b"{", "application/json", "broken"),
        (b'{"comment": NaN}', "application/json", "nan"), (b'{"comment": "\\ud800"}', "application/json", "surrogate"),
        (b'{"comment": "a", "comment": ""}', "application/json", "dup"), (b'{"flags": null}', "application/json", "null"),
        (b'{"comment": 5}', "application/json", "int comment"), (b'{"comment": "words"}', "text/plain", "text"),
        (b'{"comment": "words"}', "application/vnd.x+json", "+json"), (b'\xef\xbb\xbf{"comment": "words"}', "application/json", "bom"),
        (b'{"comment": "words"}', "", "no type"), (json.dumps({"comment": "w" * 1_200_000}).encode(), "application/json", "long"),
        (json.dumps({"flags": [], "comment": " " * 1_100_000}).encode(), "application/json", "long blank"), (b'{"flags": [{"x": 1e400, "y": 0, "z": 0}]}', "application/json", "inf"),
    ])


# ------------------------------------------------------------------------------------------------ the send-back
E = os.environ
store = Minio(E.get("MINIO_ENDPOINT", "localhost:9000"), access_key=E.get("MINIO_ACCESS_KEY", "minioadmin"),
              secret_key=E.get("MINIO_SECRET_KEY", "minioadmin"), secure=False, region=E.get("MINIO_REGION", "us-east-1"))
BUCKET = E.get("MINIO_BUCKET", "mesh-artifacts")
PREFIX = E.get("REDIS_KEY_PREFIX", "")
SOURCES = ["0a90e000-0000-4000-8000-000000000001", "0a90e000-0000-4000-8000-000000000002",
           "0a90e000-0000-4000-8000-000000000003"]
SAID = ["Mesh this bracket for a static load, 2 mm near the holes", "make it finer near the fillet", "yes", "go ahead",
        "Wärmetauscher bitte feiner vernetzen ✓", "  spaced   words  ", "line one\nline two", "\U0001f600 a smile",
        "GEOMETRY CHECK (confirmed by the user): the part is a solid", "the flow goes through the elbow"]
REPLIES = ["Here is the plan: 2 mm tets on the whole part.", "The mesh is ready.", "The plan is on the card above the chat."]
WORDS = ["make it finer at the fillet", "the holes look too coarse", "good enough for a modal check", "  spaced   out  ",
         "Wärme ✓ bitte feiner", "it's \"quoted\" \\ back", "line one\nline two", "\U0001f600 smile", "x" * 1500,
         ("long words " * 120).strip(), "\u3000finer\u3000", "\x1cfiner\x1f", "a\u0000b", " ", "", "use cfMesh there",
         "Which face is fixed? the base"]
RECORDS = [None, {}, {"analysis": "fea", "flow": "", "said": "a bracket under load"},
           {"analysis": "external_cfd", "flow": "external", "said": "air over it"},
           {"analysis": "internal_cfd", "flow": "internal", "said": "water through it"}, {"flow": "external"}]


def sb_messages():
    out = []
    for _ in range(r.choice([0, 1, 2, 3, 5])):
        if r.random() < 0.55:
            out.append({"role": "user", "content": r.choice(SAID)})
        else:
            m = {"role": "assistant", "content": r.choice(REPLIES)}
            if r.random() < 0.5:
                m.update({"reply_key": f"{r.getrandbits(128):032x}", "by": "mesh_engineer"})
            out.append(m)
    return r.choice([out] * 30 + [None, {"role": "user"}, "words", {}, "", 0, False])


def sb_row(job):
    """The conversation's columns: mostly Opus's part after its run, now and then a kept route's."""
    approval = r.choice([{"status": "dispatched", "payload": {"mesh_engine": "gmsh"}, "job_id": job}] * 5 + [
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh", "purpose": "structural"}, "expires_at": 4e9},
        {"status": "awaiting_confirmation", "payload": {"mesh_engine": "gmsh"}, "part_reopened": True},
        {"status": "approved", "payload": {"mesh_engine": "gmsh"}}, {"status": "invalidated", "payload": {"x": 1}}, None])
    return {"purpose": r.choice(["structural"] * 5 + ["external_cfd", "internal_cfd", None, "shell"]),
            "dimensionality": r.choice(["3D"] * 8 + ["2D", None]), "input_kind": r.choice([None, "solid", "body-surface"]),
            "messages": sb_messages(), "intake_gate": {"approval": approval} if approval else r.choice([None, {}]),
            "intake_patches": r.choice([None, [], [{"name": "Bolt holes", "type": "fixed"}, {"name": "Top", "role": "load"}],
                                        [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}]]),
            "geometry_source_id": r.choice(SOURCES * 6 + [None]),
            "owner_id": r.choice(["recorder-user"] * 12 + ["colleague@example.com"]),
            "job_id": job}


def sb_store():
    """{name under sessions/{sid}/: bytes}: what Opus left for the part."""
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

    rec = r.choice(RECORDS[2:4] * 6 + RECORDS)
    if rec is not None:
        put("geometry_check/opus_stage.json", rec)
        flow = rec.get("flow") or ""
        if flow and r.random() < 0.7:  # the part check drawn for the record kept (else drawn again)
            put("geometry_check/scout.json", {"status": "done", "facts": {}, "opus_stage": rec,
                                              "proposal": {"flow": flow, "part": "the pipe", "size_mm": [120, 40, 40],
                                                           "scale_to_m": 0.001}})
    put("geometry_check/confirmed.json", {"fea_mesh_as": r.choice(["solid"] * 4 + ["shell", None])}, 0.4)
    last = f"{r.getrandbits(128):032x}"
    status = r.choice(["done", "done", "failed", "stopped", "queued", "thinking"])
    if r.random() < 0.7:
        put("engineer/owed.json", {"key": last, "since": now - r.choice([2, 40, 900, 9000]),
                                   "asked": [f"{r.getrandbits(128):032x}" for _ in range(r.choice([0, 2, 70]))] + [last]})
        put(f"engineer/reply/{last}.json", {"key": last, "status": status, "since": now - 50,
                                            **({"reply": "Here is the plan.", "plan": "2 mm tets", "card": True,
                                                "ended": now - 10} if status == "done" else {})}, 0.85)
        put("engineer/plan.json", {"key": last, "plan": "2 mm tets", "card": True, "proceed": True, "at": now - 9}, 0.6)
        put(f"engineer/extras/turn-{last}.json", {"asked": {"q": "Which face is fixed?"} if r.random() < 0.7 else None,
                                                  "steps": ["Read the part"]}, 0.6)
        put(f"engineer/extras/answer-{last}.json", {"answer": "the base"}, 0.2)
    if r.random() < 0.6:
        put("engineer/front_card.json", {"id": "c_3f9a1b2c4d5e", "kind": r.choice(["plan", "plan", "change"]),
                                         "revision": 2, "state": r.choice(["waiting", "approved", "withdrawn", "done"]),
                                         "title": "Plan: 2 mm tets", "rows": [["Size", "2 mm"]], "at": now - 30})
    return objs


def sb_times():
    t = datetime.datetime(2026, 3, 5, 10, 0, tzinfo=datetime.timezone.utc)
    created = t + datetime.timedelta(microseconds=r.choice([0, 1, 999_999]))
    started = r.choice([None, t + datetime.timedelta(seconds=55)])
    ended = r.choice([None] + [t + datetime.timedelta(seconds=s, microseconds=u) for s in (0, 29, 30, 90, 150, 824, 1200, 7200,
                                                                                         -60) for u in (0, 1)])
    return created, started, ended


def a_mark(names, fm=None, edges=()):
    """A mark as the screen sends it: where (now and then on the part: on a triangle, on a shared edge of two coplanar
    faces), how big, and what was put on it."""
    f = {"x": r.choice([1.5, 0, -0.02, 12]), "y": r.uniform(-0.05, 0.05), "z": r.choice([2, 0.004])}
    f_normal = None
    if fm is not None and len(fm.tris) and r.random() < 0.7:
        pts = fm.xyz.astype(float)
        if edges and r.random() < 0.5:
            a, b, n = r.choice(edges)
            s = r.random()
            p = [pts[a][k] * (1 - s) + pts[b][k] * s for k in range(3)]
            if r.random() < 0.8:
                f_normal = [float(x) + r.gauss(0, r.choice([0.0, 1e-9])) for x in n]
        else:
            t = fm.tris[r.randrange(len(fm.tris))]
            w = [r.random() for _ in range(3)]
            p = [sum(pts[t[i]][k] * w[i] for i in range(3)) / sum(w) + r.gauss(0, r.choice([0.0, 1e-4, 3e-3]))
                 for k in range(3)]
        f = {"x": float(p[0]), "y": float(p[1]), "z": float(p[2])}
    for k, pool in (("span", [0.012, 4.0, 0]), ("patch", ["", "Face_3", "Mid_2"]),
                    ("note", ["", "finer here", "  two   spaced \u3000 words ", "é ✓", "a\u0000b"]),
                    ("normal", [[0.0, 0.0, 1.0], [0, 1, 0]]), ("faces", [None, []] + [picked(r, names, most=3)] * 3),
                    ("ask", ["finer", "coarser", "size", "quality", "layers", "look"]),
                    ("size_mm", [0.5, 2, 1e6, 1.25, 1000000])):
        if r.random() < 0.4:
            f[k] = r.choice(pool)
    if f_normal is not None:
        f["normal"] = f_normal
    return f


def sb_body(names=(), fm=None, edges=()):
    b = {}
    if names:
        b["flags"] = [a_mark(names, fm, edges) for _ in range(r.choice([1, 1, 2, 3, 21]))]
    elif r.random() < 0.12:
        b["flags"] = [{"x": 1.5, "y": 0, "z": 2, **({"note": "finer here"} if r.random() < 0.5 else {})}
                      for _ in range(r.choice([1, 2]))]
    elif r.random() < 0.3:
        b["flags"] = []
    b["comment"] = r.choice(WORDS + ["", "", " "] if names else WORDS)
    if r.random() < 0.7:
        b["mode"] = r.choice(["rebuild", "accept", "accept", "other"])
    if b.get("mode") == "accept" and b.get("flags"):
        b["mode"] = "rebuild"
    return json.dumps(b, ensure_ascii=r.random() < 0.5).encode()


def sb_case(job):
    link = r.choice(["job"] * 4 + ["payload"])
    payload = dict(r.choice(KINDS)) if r.random() < 0.6 else {}
    payload.pop("session_id", None)
    if link == "payload":
        payload["session_id"] = SID
    sid = LINKED[0] if link == "job" else SID
    return {"job": job, "status": r.choice(["succeeded"] * 7 + ["failed"] * 2 + ["cancelled"]), "org": ORG_A,
            "payload": payload if payload or r.random() < 0.5 else None, "linked": 1 if link == "job" else 0,
            "named": ORG_A if link == "payload" else None, "sb": {"sid": sid, "row": sb_row(job), "objs": sb_store(),
                                                                   "times": sb_times()}, "gone": gone()}


KEY = re.compile(r"[0-9a-f]{32}")
WHY = re.compile(r"dispute: (?:left to Python|the send-back is Python's) \((.*?)\) - ")


def rs_mark():
    """Where the Rust server's log ends now."""
    try:
        return os.path.getsize(os.environ["RS_LOG"])
    except OSError:
        return 0


def rs_why(since):
    """The reasons the Rust server logged for handing an ask to Python since `since` (its own words)."""
    try:
        with open(os.environ["RS_LOG"], "rb") as f:
            f.seek(since)
            text = f.read().decode("utf-8", "replace")
    except OSError:
        return []
    return sorted(set(WHY.findall(text)))


def tell(tally, prefix, whys):
    for w in whys or ["(no reason logged)"]:
        tally[prefix + w] = tally.get(prefix + w, 0) + 1


def blank(text, keys, later=()):
    """The turn's keys (the ones each side made) as <key> (those a second ask made as <key2>), its times as <t>, a new
    card's random id as c_<id>."""
    for k in keys:
        text = text.replace(k, "<key2>" if k in later else "<key>")
    text = re.sub(r'"c_[0-9a-f]{12}"', '"c_<id>"', text)
    return re.sub(r'("(?:since|at|ended|began)": ?)[0-9.e+-]+', r"\1<t>", text)


def control(path, payload=None):
    req = urllib.request.Request(f"http://127.0.0.1:{os.environ['FAKE']}/_control/{path}",
                                 data=None if payload is None else json.dumps(payload).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


def decisions(wipe=False):
    """The decision-cache records written (stored_at aside); `wipe` takes them off."""
    out = []
    for o in store.list_objects(BUCKET, prefix="decision-cache/", recursive=True):
        if wipe:
            store.remove_object(BUCKET, o.object_name)
            continue
        rec = json.loads(store.get_object(BUCKET, o.object_name).read())
        rec.pop("stored_at", None)
        out.append((o.object_name, rec))
    return sorted(out, key=lambda x: x[0])


def said(text):
    return js(response([r_text(text)]))


#: KEPT rebuilds: the words (a change, or a doubt that asks a second look) and the change reply's scripted answers
REBUILD_WORDS = WORDS + ["this looks wrong", "look again please", "is this ok?", "why is it so coarse here?",
                         "make it a shell", "use second order elements", "finer near the holes", "the wake looks wrong",
                         "please check it", "fix the base and load the top with 500 N", "coarser please",
                         "make the mesh smoother here", "hmm not sure about this area"]
KEPT_LINES = ["Got it - the change is on the card; press Proceed to start the new run.",
              "That second look is on the card: Proceed starts it.", "Noted ✓ - finer near the fillet once you press Proceed.",
              "Sure.\n\nIt's on the card; the last run took a while, so expect the same."]
KEPT_CLAIMS = ["The new run starts now with your change.", "Rebuilding the mesh right away.",
               "Done - everything else stays exactly as it was."]
KEPT_LEAKS = ["Your part's input_kind is solid-body, and the plan holds it."]


def kept_answers():
    roll, table = r.random(), [
        (0.35, lambda: [said(r.choice(KEPT_LINES))]),
        (0.12, lambda: [said(r.choice(KEPT_CLAIMS)), said(r.choice(KEPT_LINES))]),
        (0.06, lambda: [said(r.choice(KEPT_CLAIMS)), said(r.choice(KEPT_CLAIMS))]),
        (0.06, lambda: [said(""), said(r.choice(KEPT_LINES))]),
        (0.05, lambda: [said(r.choice(KEPT_LEAKS))]),
        (0.04, lambda: [said(r.choice(KEPT_CLAIMS)), said(r.choice(KEPT_LEAKS))]),
        (0.08, lambda: [oa_err(500, "The server had an error"), said(r.choice(KEPT_LINES))]),
        (0.06, lambda: [oa_err(500, "The server had an error")] * 4),
        (0.04, lambda: [{"status": 200, "raw": "{not json"}] * 4),
    ]
    for p, make in table:
        if roll < p:
            return make()
        roll -= p
    return [said(r.choice(KEPT_LINES))]


def b64f(vals):
    import struct
    return base64.b64encode(struct.pack("<%df" % len(vals), *vals)).decode()


VIEWERS = [
    None, None,
    {"quality": {"cell_count": 41234, "mesh_units": "m", "rows": [{"name": "skewness", "value": 0.83, "ok": True}]},
     "surface": {"fea": {"check": {"rows": [{"label": "Size on the base", "asked": "2 mm", "met": True,
                                             "measured": 1.934567, "places": [[1, 2, 3]]}]},
                         "through_wall": {"min": 2.1}, "target": {"size_mm": 2.0}},
                 "quality_fields": {"metrics": {"skewness": {"label": "Skewness", "limit": 0.9, "max": 0.97, "n_over": 3,
                                                             "spread": {"noun": "element", "edges": [0, 0.25, 0.5, 0.75, 1.0],
                                                                        "counts": [100, 50, 7, 3], "past": 3, "n": 160}}},
                                    "hotspots": [{"metric": "skewness", "value": 0.97, "x": 0.01, "y": 0.02, "z": 0.003,
                                                  "patch": "Face_3"}],
                                    "patches": {"Face_3": {"skewness_b64": b64f([0.2, 0.97])},
                                                "Face_7": {"skewness_b64": b64f([0.5])}}}},
     "review": {"verdict": "pass", "reasoning": "Looks fine near the holes."}},
    {"quality": {"cell_count": 900}, "review": {"verdict": "", "reasoning": "none"}, "layers": 5},
    {"surface": {"place_index": {"faces": {"Face_1": {}}}}},
    "{not json", '{"quality": {"cell_count": NaN}}',
]
FINALS = [None, {"engine": "gmsh"},
          {"engine_ladder": {"delivered_by": "netgen"}, "status": "succeeded",
           "requirement_caveats": [{"kind": "measured_verdict", "not_reviewed": "Nobody looked at this mesh."}]},
          {"engine": "calculix", "requirement_caveats": [{"rule": "LOOSE-1", "area_share": 0.0234, "loose_faces": 12,
                                                          "solids": 2, "kind": "note", "words": "12 faces were in no solid"}]},
          {"lead_by": "mesh_engineer", "engine": "gmsh"}]


def kept_rebuild(case, job):
    """What a KEPT rebuild round seeds: the run's final result and viewer payload, the session's runs log, a waiting
    change card of this run in front now and then; and the body."""
    sb = case["sb"]
    sb["viewer"] = r.choice(VIEWERS)
    sb["final"] = r.choice(FINALS)
    runs = r.choice([None, None, {"runs": [{"job_id": "0d15e000-0000-4000-8000-0000000000aa", "status": "succeeded",
                                            "engine": "Gmsh", "elements_or_cells": 1200, "ended_at": "2026-03-01 09:00"}]},
                     {"runs": [{"job_id": job, "status": "succeeded"}]}, "{broken", {"runs": "abc"}, [1, 2]])
    if runs is not None:
        sb["objs"]["chat_runs.json"] = (runs if isinstance(runs, str) else json.dumps(runs)).encode()
    if r.random() < 0.25:
        sb["objs"]["engineer/front_card.json"] = json.dumps({
            "id": "c_5a5a5a5a5a5a", "kind": "change", "revision": 1, "state": r.choice(["waiting"] * 3 + ["done"]),
            "title": "Change: the delivered mesh", "ref": r.choice([job, job, "0d15e000-0000-4000-8000-0000000000aa"]),
            "rows": [["Change", "make it finer"], ["Last run", "20 min"]], "what": "f" * 20, "at": time.time() - 30,
            "data": {"of_job": job, "body": {"flags": [], "comment": "make it finer", "mode": "rebuild"}}}).encode()
    b = {"comment": r.choice(REBUILD_WORDS)}
    if r.random() < 0.7:
        b["mode"] = r.choice(["rebuild", "rebuild", "other", ""])
    if r.random() < 0.1:
        b["flags"] = [{"x": 1.5, "y": 0, "z": 2}]
    return json.dumps(b, ensure_ascii=r.random() < 0.5).encode()


# (payloads of kept routes: a shell or shell + solid FEA, a 2D flow, a multi-region conjugate heat transfer; a run
# whose payload run_owner reads as Opus's is Opus's whatever its session says)
KEPT_PAYLOADS = [{"purpose": "structural", "fea_mesh_as": "shell", "mesh_as": "shell"},
                 {"purpose": "structural", "fea_mesh_as": "mixed", "mesh_as": "mixed", "mesh_engine": "gmsh"},
                 {"purpose": "structural", "fea_mesh_as": "shell", "mesh_as": "Shell", "mesh_engine": "calculix"},
                 {"purpose": "external_cfd", "dimensionality": "2D", "mesh_engine": "gmsh"},
                 {"purpose": "internal_cfd", "dimensionality": "2D", "mesh_engine": "cfmesh"},
                 {"purpose": "external_cfd", "dimensionality": "2D", "mesh_engine": "bodyfit"},
                 {"purpose": "conjugate_heat_transfer", "flow_topology": "multi-region", "mesh_engine": "cfmesh"},
                 {"purpose": "conjugate_heat_transfer", "flow_topology": "multi-region", "mesh_engine": "gmsh"},
                 {"purpose": "structural", "dimensionality": "2D"}, {}]
KEPT_FINALS = [None, {"engine": "gmsh"}, {"engine": "netgen"}, {"summary": {"engine": "cfmesh"}}, {"engine": " Snappy "},
               {"engine": "unknown-engine"}]
KEPT_NOTES = ["", "", "finer here", "a bit finer", "2 mm here", "coarser please", "three more layers",
              "thinner first layer", "fix the skewness", "make it even with the cells around it", "smoother here",
              "this looks wrong", "make this part a shell", "finer everywhere", "is this ok?", "layers here", "é ✓ \u3000"]


def kept_marks(case, objs):
    """KEPT_MARKS: marks on a kept rebuild with the session's face map seeded (MR, its own Random): the new body, and
    what was seeded."""
    global r
    saved, r = r, MR
    try:
        try:
            check = json.loads(objs["geometry_check/scout.json"])
        except (KeyError, ValueError):
            check = None
        if r.random() < 0.4:
            fm, names, edges = split_quads(r, r.choice([1, 3]))
        else:
            (fm, names), edges = face_map(r), []
        check, fobjs, names, fm_what = seeded_with(r, check if isinstance(check, dict) else None, fm, names)
        objs["geometry_check/scout.json"] = dumps(check)
        objs.update({f"geometry_check/{k}": v for k, v in fobjs.items() if v is not None})
        flags = [a_mark(names, fm, edges) for _ in range(r.choice([1, 1, 2, 3, 21]))]
        for f in flags:
            if r.random() < 0.6:
                f["note"] = r.choice(KEPT_NOTES)
        if r.random() < 0.7:
            case["payload"] = dict(r.choice(KEPT_PAYLOADS))
            if r.random() < 0.3:
                case["payload"]["job_id"], case["payload"]["owner_id"] = case["job"], "recorder-user"
        case["sb"]["final"] = r.choice(KEPT_FINALS)
        comment = r.choice(REBUILD_WORDS + ["", "", " "] + KEPT_NOTES)
        if r.random() < 0.25:
            # (a 2D flow mesh by an engine with no step for it, asked only for layers or better cells at the marks:
            # kind cannot, nothing starts)
            case["payload"] = {"purpose": r.choice(["external_cfd", "internal_cfd"]), "dimensionality": "2D",
                               "mesh_engine": r.choice(["gmsh", "gmsh", "calculix"])}
            case["sb"]["final"] = r.choice([None, {"engine": "gmsh"}])
            for f in flags:
                f["note"] = r.choice(["three more layers", "thinner first layer", "fix the skewness", "layers here", ""])
                if r.random() < 0.3:
                    f["ask"] = r.choice(["layers", "quality"])
            comment = r.choice(["", "", "this looks wrong", "make it finer"])
        body = {"flags": flags, "comment": comment}
        if r.random() < 0.5:
            body["mode"] = r.choice(["rebuild", "other"])
        return json.dumps(body, ensure_ascii=r.random() < 0.5).encode(), fm_what
    finally:
        r = saved


FAILED_VIEWERS = [{"mesh_available": True, "review": {"verdict": "fail", "reasoning": "too coarse at the holes"}},
                  {"mesh_available": True, "review": {"verdict": "fail"}, "quality": {"cell_count": 900}},
                  {"mesh_available": True}, {"review": {"verdict": "pass"}}, {"mesh_available": False, "review": {"x": 1}},
                  {"mesh_available": 1, "review": "seen"}, {"mesh_available": True, "review": {}}, [1, 2], "{not json",
                  '{"mesh_available": true, "review": {"v": NaN}}', None, "<no object>"]


def failed_run(case):
    """FAILED: a failed kept run with its viewer payload as _finished_parent reads it (FR, its own Random)."""
    case["status"] = "failed"
    v = FR.choice(FAILED_VIEWERS)
    case["sb"]["viewer"] = v if isinstance(v, str) or v is None else json.dumps(v)
    return "viewer " + (v[:12] if isinstance(v, str) else "none" if v is None else
                        ",".join(sorted(v)) if isinstance(v, dict) else "list")


def objects(sid):
    out = {}
    for o in store.list_objects(BUCKET, prefix=f"sessions/{sid}/", recursive=True):
        out[o.object_name] = store.get_object(BUCKET, o.object_name).read()
    return out


def talks():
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


async def sb_apply(db, case):
    """The conversation's columns, its store and the run's times as the case has them; the stamp its row now carries."""
    sb = case["sb"]
    sid, row = sb["sid"], sb["row"]
    j = lambda v: None if v is None else json.dumps(v)
    created, started, ended = sb["times"]
    await db.execute("UPDATE simulation_jobs SET created_at = $2, started_at = $3, ended_at = $4 WHERE id = $1",
                     uuid.UUID(case["job"]), created, started, ended)
    await db.execute(
        "UPDATE chat_sessions SET owner_id = $2, purpose = $3, dimensionality = $4, input_kind = $5, messages = $6::jsonb, "
        "intake_gate = $7::jsonb, intake_patches = $8::jsonb, geometry_source_id = $9 WHERE id = $1", uuid.UUID(sid),
        row["owner_id"], row["purpose"], row["dimensionality"], row["input_kind"],
        json.dumps(row["messages"] if row["messages"] is not None else []), j(row["intake_gate"]), j(row["intake_patches"]),
        uuid.UUID(row["geometry_source_id"]) if row["geometry_source_id"] else None)
    for name in objects(sid):
        store.remove_object(BUCKET, name)
    for name, raw in sb["objs"].items():
        store.put_object(BUCKET, f"sessions/{sid}/{name}", io.BytesIO(raw), len(raw))
    Q.delete(f"{PREFIX}engineer_talk", f"{PREFIX}chat:turns:{sid}")
    if sb.get("final") is not None:
        await db.execute("UPDATE simulation_jobs SET final_result = $2::jsonb WHERE id = $1", uuid.UUID(case["job"]),
                         json.dumps(sb["final"]))
    if sb.get("viewer") is not None:
        raw = (sb["viewer"] if isinstance(sb["viewer"], str) else json.dumps(sb["viewer"])).encode()
        key = f"jobs/{case['job']}/viewer_data.json"
        if sb["viewer"] == "<no object>":
            # (FAILED: the payload's row with no object behind it - the store's failure, read as {})
            store.remove_object(BUCKET, key)
        else:
            store.put_object(BUCKET, key, io.BytesIO(raw), len(raw))
        await db.execute("INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, "
                         "execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES "
                         "($1, $2, 'mesh_bundle'::artifacttype, 'viewer_data', 1, 0, $3, $4, NULL, "
                         "'2026-03-05 10:20:00+00', '2026-03-05 10:20:00+00')",
                         uuid.UUID("0a7e0000-0000-4000-8000-000000000002"), uuid.UUID(case["job"]), key, len(raw))
    return await db.fetchval("SELECT updated_at FROM chat_sessions WHERE id = $1", uuid.UUID(sid))


async def sb_left(db, sid, keys, stamped, later=()):
    row = await db.fetchrow("SELECT messages::text AS m, updated_at <> $2 AS touched FROM chat_sessions WHERE id = $1",
                            uuid.UUID(sid), stamped)
    objs = {blank(k, keys, later): blank(v.decode("utf-8", "replace"), keys, later) for k, v in objects(sid).items()}
    line = [blank(x.decode(), keys, later) for x in Q.lrange(f"{PREFIX}chat:turns:{sid}", 0, -1)]
    return ((blank(row["m"], keys, later), row["touched"]), objs, line,
            [(blank(t, keys, later), blank(b, keys, later)) for t, b in talks()])


def keys_made(sid, before):
    """The turn keys this ask made: those in the store now that were not seeded."""
    names = " ".join(objects(sid)) + " " + " ".join(x.decode() for x in Q.lrange(f"{PREFIX}chat:turns:{sid}", 0, -1))
    return sorted(set(KEY.findall(names)) - before, key=lambda k: names.index(k))


def ask_live(port, job, body, sid, caller):
    """The send-back asked, with what was pushed on the part's channel meanwhile."""
    sub = Q.pubsub()
    sub.subscribe(f"chat:{sid}:live")
    sub.get_message(timeout=1.0)
    answer = ask(port, job, body, "application/json", caller)
    pushed, deadline = [], time.time() + 0.4
    while time.time() < deadline:
        m = sub.get_message(timeout=0.1)
        if m and m.get("type") == "message":
            pushed.append(m["data"].decode())
    sub.close()
    return answer, pushed


def ask(port, job, body, ctype, caller):
    """`caller`: the credential headers (check_api_keys.route_caller: X-User-Id, a key, or none)."""
    headers = {"Content-Type": ctype} if ctype else {}
    headers.update(caller)
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{job}/dispute", data=body, method="POST",
                                 headers=headers)
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as e:
        res = e
    return res.status, res.headers.get("Content-Type"), res.read()


async def apply(db, case):
    await db.execute("DELETE FROM chat_sessions WHERE id::text LIKE '0d5e5000-%'")
    await db.execute("DELETE FROM simulation_jobs WHERE id::text LIKE '0d15e000-%' AND id <> ALL($1::uuid[])",
                     [uuid.UUID(j) for j in JOBS])
    job = case["job"]
    for j in JOBS:
        mine = j == job
        await db.execute(
            "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, "
            "ended_at, current_attempt, workspace_purged, geometry_source_id, dispatch_payload, pipeline_backend) "
            "VALUES ($1, 'recorder-user', $2, $3::jobstatus, '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00', "
            "'2026-03-05 10:01:00+00', '2026-03-05 10:20:00+00', 1, false, '0a90e000-0000-4000-8000-000000000001', "
            "$4::jsonb, 'local') ON CONFLICT (id) DO UPDATE SET organization_id = EXCLUDED.organization_id, "
            "status = EXCLUDED.status, dispatch_payload = EXCLUDED.dispatch_payload, updated_at = EXCLUDED.updated_at",
            uuid.UUID(j), (uuid.UUID(case["org"]) if case["org"] else None) if mine else uuid.UUID(ORG_A),
            case["status"] if mine else "succeeded",
            json.dumps(case["payload"]) if mine and case["payload"] is not None else None)
    # what the run lost (`gone`): its workspace, the seed kept of it, its upload
    lost = case.get("gone") or {}
    purged = uuid.UUID(job) if job in JOBS and lost.get("purged") else None
    await db.execute("UPDATE simulation_jobs SET workspace_purged = COALESCE(id = $1, false) WHERE id = ANY($2::uuid[])",
                     purged, [uuid.UUID(j) for j in JOBS])
    await db.execute("DELETE FROM artifacts WHERE logical_key IN ('review_seed', 'viewer_data') AND job_id = ANY($1::uuid[])",
                     [uuid.UUID(j) for j in JOBS])
    await db.execute("UPDATE simulation_jobs SET final_result = NULL WHERE id = ANY($1::uuid[])", [uuid.UUID(j) for j in JOBS])
    if job in JOBS and lost.get("seed"):
        await db.execute("INSERT INTO artifacts (id, job_id, artifact_type, logical_key, delivery_attempt, "
                         "execution_generation, storage_key, size_bytes, checksum, created_at, updated_at) VALUES "
                         "($1, $2, 'mesh_bundle'::artifacttype, 'review_seed', 1, 0, $3, 1000, NULL, "
                         "'2026-03-05 10:20:00+00', '2026-03-05 10:20:00+00')",
                         uuid.UUID("0a7e0000-0000-4000-8000-000000000001"), uuid.UUID(job), f"jobs/{job}/seed.tar")
    await db.execute("UPDATE geometry_sources SET purged_at = CASE WHEN $1 THEN timestamptz '2026-03-06 00:00:00+00' "
                     "END WHERE id = '0a90e000-0000-4000-8000-000000000001'", bool(lost.get("upload")))
    # (each side starts from no stored object for the conversations a round makes: a card one side put up is not the
    # other's card in front)
    for sid in LINKED + [SID]:
        for name in objects(sid):
            store.remove_object(BUCKET, name)
    if job not in JOBS:
        return
    for k in range(case["linked"]):
        await db.execute(
            "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, job_id, "
            "created_at, updated_at) VALUES ($1, 'recorder-user', $2, '[]', '{}', true, $3, '2026-03-05 09:00:00+00', "
            "'2026-03-05 09:00:00+00')", uuid.UUID(LINKED[k]), uuid.UUID(ORG_A), uuid.UUID(job))
    if case["named"]:
        await db.execute(
            "INSERT INTO chat_sessions (id, owner_id, organization_id, messages, llm_metadata, intake_submitted, "
            "created_at, updated_at) VALUES ($1, 'recorder-user', $2, '[]', '{}', true, '2026-03-05 09:00:00+00', "
            "'2026-03-05 09:00:00+00')", uuid.UUID(SID), uuid.UUID(case["named"]))


Q = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))


def counts():
    return {k.decode(): int(Q.get(k) or 0) for k in Q.scan_iter(f"{os.environ.get('REDIS_KEY_PREFIX', '')}rl:*")}


def counted_since(before):
    """How the rate-limit counts changed since `before`, the minute's digits aside (a count given back on a late
    hand-over must be the one taken: the key's bucket and its owner's plan window, or the header caller's)."""
    after, out = counts(), {}
    for k in after:  # (a key that went meanwhile is last minute's, expired)
        d = after[k] - before.get(k, 0)
        if d:
            name = re.sub(r"\d{6,}", "<minute>", k)
            out[name] = out.get(name, 0) + d
    return out


def queues():
    out = {}
    for k in Q.keys("*"):
        if b"rl:" in k or b"run_log" in k:
            continue
        if Q.type(k) == b"list":
            out[k] = Q.llen(k)
    return out


async def touched(db):
    """The conversations as their content and whether their row was written (each side's own time)."""
    return [tuple(x) for x in await db.fetch(
        "SELECT id::text, job_id::text, messages::text, updated_at <> '2026-03-05 09:00:00+00' AS touched "
        "FROM chat_sessions ORDER BY id")]


def stores():
    """Every object under the store prefix of the conversations a plain round makes, new card ids and times blanked."""
    return {sid: {blank(k, []): blank(v.decode("utf-8", "replace"), []) for k, v in objects(sid).items()}
            for sid in LINKED + [SID]}


async def left(db):
    jobs = [tuple(x) for x in await db.fetch(
        "SELECT id::text, status::text, organization_id::text, dispatch_payload::text, updated_at, dispute_operation_key "
        "FROM simulation_jobs ORDER BY id")]
    sessions = [tuple(x) for x in await db.fetch(
        "SELECT id::text, job_id::text, messages::text, updated_at FROM chat_sessions ORDER BY id")]
    return jobs, sessions


async def sendback_round(db, rnd, e, lines, tally, rust, keyed):
    """One send-back round: (asked, differ, Python twice)."""
    caller_label, caller = K.route_caller(KR, KEYED, "recorder-user")
    job = r.choice(JOBS)
    case = sb_case(job)
    sid = case["sb"]["sid"]
    fm_what = failed_what = None
    kept, twice, queue = r.random() < float(e.get("KEPT", "0.15")), False, []
    if kept:
        # a part no Opus path owns (no upload yet on the conversation, a run whose payload names no owner): the older
        # path, here the "good enough" box's second look
        case["sb"]["row"]["geometry_source_id"] = None
        case["payload"] = r.choice([None, {}])
        case["status"] = r.choice(["succeeded"] * 9 + ["failed"])
        tally["kept rounds"] = tally.get("kept rounds", 0) + 1
        # (now and then the same accept sent twice on each side: the card that says it already, the pair kept once)
        twice = r.random() < 0.3
        if twice:
            tally["kept rounds asked twice"] = tally.get("kept rounds asked twice", 0) + 1
        if r.random() < float(e.get("REBUILD", "0.6")):
            body = kept_rebuild(case, job)
            queue = kept_answers() * (2 if twice else 1)
            tally["kept rebuild rounds"] = tally.get("kept rebuild rounds", 0) + 1
            if MR.random() < KEPT_MARKS:
                body, fm_what = kept_marks(case, case["sb"]["objs"])
                tally["kept rebuild rounds with marks"] = tally.get("kept rebuild rounds with marks", 0) + 1
        else:
            body = json.dumps({"comment": r.choice(WORDS), "mode": "accept"}, ensure_ascii=r.random() < 0.5).encode()
        if FR.random() < FAILED:
            failed_what = failed_run(case)
            tally["kept failed rounds"] = tally.get("kept failed rounds", 0) + 1
    elif r.random() < float(e.get("MARKS", "0.3")):
        # marks, and the session's face map as the product keeps it
        objs = case["sb"]["objs"]
        try:
            check = json.loads(objs["geometry_check/scout.json"])
        except (KeyError, ValueError):
            check = None
        if r.random() < 0.4:
            fm, names, edges = split_quads(r, r.choice([1, 3]))
        else:
            (fm, names), edges = face_map(r), []
        check, fobjs, names, fm_what = seeded_with(r, check if isinstance(check, dict) else None, fm, names)
        objs["geometry_check/scout.json"] = dumps(check)
        objs.update({f"geometry_check/{k}": v for k, v in fobjs.items() if v is not None})
        body = sb_body(names, fm, edges)
    else:
        body = sb_body()
    seeded = set(KEY.findall(" ".join(case["sb"]["objs"]) + " " + " ".join(
        v.decode("utf-8", "replace") for v in case["sb"]["objs"].values())))
    got = []
    for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
        await apply(db, case)
        stamped = await sb_apply(db, case)
        had, logged = len(lines()), rs_mark()
        c0 = counts()
        decisions(wipe=True)
        control("script", {"responses": queue})
        control("log")
        first, pushed0 = (await asyncio.to_thread(ask_live, port, job, body, sid, caller)) if twice else (None, [])
        once = set(keys_made(sid, seeded))
        (status, ctype, raw), pushed = await asyncio.to_thread(ask_live, port, job, body, sid, caller)
        counted = counted_since(c0)
        pushed = pushed0 + pushed
        whys = rs_why(logged)
        keys = keys_made(sid, seeded)
        later = set(keys) - once if twice else set()
        log = control("log")
        asked_ = [[q["method"], q["path"], q.get("headers"), q.get("body")] for q in log["requests"]]
        got.append(((status, ctype, blank(raw.decode("utf-8", "replace"), keys, later)),
                    [blank(x, keys, later) for x in pushed], await sb_left(db, sid, keys, stamped, later),
                    await left(db), len(lines()) == had,
                    first and (first[0], first[1], blank(first[2].decode("utf-8", "replace"), keys, later)), counted,
                    (asked_, log.get("unused"), decisions())))
    (pa, pp, pl, pj, _, pf, pc, pm), (ra, rp, rl, rj, by_rust, rf, rc, rm) = got
    if kept and queue:
        out_ = json.loads(pa[2]) if pa[0] == 202 else {}
        k6 = (f"kept rebuild by {'Rust' if by_rust else 'Python'}: {pa[0]}"
              + (f" kind {out_.get('kind')}" if out_ else "") + f", {len(pm[0])} provider requests")
        tally[k6] = tally.get(k6, 0) + 1
        if fm_what:
            k7 = (f"kept marks ({fm_what}) by {'Rust' if by_rust else 'Python'}: {pa[0]}"
                  + (f" kind {out_.get('kind')}" if out_ else ""))
            tally[k7] = tally.get(k7, 0) + 1
            pl_ = case["payload"] if isinstance(case["payload"], dict) else {}
            k9 = (f"kept marks payload {pl_.get('purpose') or '-'}/{pl_.get('mesh_engine') or '-'} by "
                  f"{'Rust' if by_rust else 'Python'}")
            tally[k9] = tally.get(k9, 0) + 1
    if kept and failed_what:
        k8 = f"kept failed run ({failed_what}) by {'Rust' if by_rust else 'Python'}: {pa[0]}"
        tally[k8] = tally.get(k8, 0) + 1
    k = f"send-back: Rust answered {ra[0]}" if by_rust else f"send-back: Python answered {pa[0]}"
    rust[k] = rust.get(k, 0) + 1
    K.caller_tally(keyed, "send-back " + caller_label if caller_label != "header" else "header", by_rust, pa[0])
    if pc != rc:
        print("DIFF counted (send-back)", rnd, job, caller_label, pa[0], ra[0], by_rust, body[:200], "\n  python", pc,
              "\n  rust  ", rc)
        return 1, 0
    if fm_what:
        k2 = f"{k} with marks ({fm_what})"
        rust[k2] = rust.get(k2, 0) + 1
    if not by_rust:
        tell(tally, "send-back, Rust left it: ", whys)
        if pa[0] == 202:
            # why Python answered: the kept route's kind, marks, a colleague's conversation, messages no list, or else
            row, sent = case["sb"]["row"], json.loads(body)
            why = (f"kind {json.loads(pa[2]).get('kind')}" + (", marks" if sent.get("flags") else "")
                   + (", a colleague's" if row["owner_id"] != "recorder-user" else "")
                   + (", messages no list" if not isinstance(row["messages"], (list, type(None))) else ""))
            tally["send-back left to Python: " + why] = tally.get("send-back left to Python: " + why, 0) + 1
        if pa[0] != ra[0] or (pf and rf and pf[0] != rf[0]):
            print("DIFF status (send-back)", rnd, job, caller_label, case["status"], body[:200], "\n  python", pa[:2], pa[2][:300],
                  "\n  rust  ", ra[:2], ra[2][:300])
            return 1, 1
        return 0, 1
    if pa[0] == 202:
        out = json.loads(pa[2])
        for name, on in (("queued", out.get("engineer_reply")), ("not queued", out.get("kind") == "engineer" and
                         not out.get("engineer_reply")), ("card", out.get("card")), ("minutes", out.get("last_run_minutes")),
                         ("pushed", pp), ("answer kept", any("answer-" in n for n in pl[1]) and pl[3]),
                         ("behind", any('"behind": true' in v for v in pl[1].values())), ("accept",
                         b'"mode": "accept"' in body), ("first words", any(b.count("\\n") and '"text"' in b for _, b in pl[3])),
                         ("by payload", case["named"]),
                         ("on a colleague's session", case["sb"]["row"]["owner_id"] != "recorder-user"),
                         ("kept route: second look on the card", out.get("kind") == "review")):
            if on:
                tally["send-back " + name] = tally.get("send-back " + name, 0) + 1
    if kept and pa[0] == 409:
        k5 = "kept route by Rust: 409 " + json.loads(pa[2])["detail"][:40]
        tally[k5] = tally.get(k5, 0) + 1
    if pa[0] == 500:
        # (words holding a NUL on Opus's part: the database refuses the person's turn, nothing written)
        k3 = "send-back 500 (NUL words)" if "\\u0000" in body.decode() or "\x00" in body.decode() else "send-back 500"
        tally[k3] = tally.get(k3, 0) + 1
    # (the sessions' columns in `left` carry each side's own times: the send-back's row is compared by sb_left)
    pj, rj = pj[0], rj[0]
    if (pa, pp, pl, pj, pf, pm) != (ra, rp, rl, rj, rf, rm):
        print("DIFF (send-back)", rnd, job, caller_label, case["status"], case["sb"]["row"], body[:200])
        for what, x, y in (("answer", pa, ra), ("first answer", pf, rf), ("pushed", pp, rp), ("row", pl[0], rl[0]),
                           ("store", pl[1], rl[1]),
                           ("line", pl[2], rl[2]), ("talks", pl[3], rl[3]), ("jobs", pj, rj),
                           ("provider", pm, rm)):
            if x != y:
                print(f"  {what}:\n    python {x}\n    rust   {y}")
        return 1, 0
    return 0, 0


async def main():
    e = os.environ
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/dispute" in l]
    bad, asked, wrote, statuses, rust, tally, keyed = 0, 0, 0, {}, {}, {}, {}
    # (KEYED) a share of the asks sent by a key caller in the header caller's place (check_api_keys.ROUTE_KEYS), drawn
    # from a Random of its own so the runs seeded are the same with or without them
    K.route_keys_ready()
    for rnd in range(int(e.get("ROUNDS", "400"))):
        if r.random() < float(e.get("SENDBACK", "0.5")):
            differs, twice = await sendback_round(db, rnd, e, lines, tally, rust, keyed)
            asked, bad, wrote = asked + 1, bad + differs, wrote + twice
            continue
        job = r.choice(JOBS * 5 + [MISSING, "0b10b000-0000-4000-8000-000000000001", JOBS[0].upper(), "not-a-uuid"])
        case = a_case(job.lower() if job != "not-a-uuid" else job)
        body, ctype, what = a_body()
        user = r.choice(["recorder-user"] * 12 + ["other@example.com", None])
        caller_label, caller = K.route_caller(KR, KEYED, user)
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            await apply(db, case)
            control("script", {"responses": []})
            q0 = queues()
            had, logged = len(lines()), rs_mark()
            c0 = counts()
            answer = await asyncio.to_thread(ask, port, job, body, ctype, caller)
            counted = counted_since(c0)
            whys = rs_why(logged)
            q1 = queues()
            got.append((answer, await left(db), {k: q1.get(k, 0) - q0.get(k, 0) for k in set(q0) | set(q1)
                                                if q1.get(k, 0) != q0.get(k, 0)}, len(lines()) == had,
                        await touched(db), stores(), counted))
        (pa, pl, pq, _, pt, ps, pc), (ra, rl, rq, by_rust, rt, rs_, rc) = got
        asked += 1
        statuses[pa[0]] = statuses.get(pa[0], 0) + 1
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        rust[k] = rust.get(k, 0) + 1
        K.caller_tally(keyed, caller_label, by_rust, pa[0])
        if pc != rc:
            bad += 1
            print("DIFF counted", rnd, job, caller_label, "\n  python", pc, "\n  rust  ", rc)
            continue
        if not by_rust:
            tell(tally, "Rust left it: ", whys)
        if pa[0] in (404, 409, 422) and pa[2].startswith(b'{"detail":"'):
            why = f"{pa[0]}: " + json.loads(pa[2])["detail"][:40]
            tally[why] = tally.get(why, 0) + 1
        elif pa[0] == 422:
            tally["422: pydantic"] = tally.get("422: pydantic", 0) + 1
        elif pa[0] == 202 and b"no longer kept" in pa[2]:
            tally["202: conversation gone"] = tally.get("202: conversation gone", 0) + 1
        if not by_rust and (case["linked"] or case["named"]) and pa[0] not in (401, 404, 409, 422) and pl != rl:
            # a kept conversation, Python on both sides: the send-back writes the turn and asks Opus (fresh keys and
            # times), the kept route writes its card - only the status is compared
            wrote += 1
            if pa[0] != ra[0]:
                bad += 1
                print("DIFF status", rnd, job, caller_label, case, body[:300], "\n  python", pa, "\n  rust  ", ra)
            continue
        if by_rust:
            # (these rounds' conversations hold no part Opus owns: Rust answers the older path's outcomes that need no
            # model - the second look of the "good enough" box on the card, the 409s - compared whole: the rows by
            # content with whether each was written, and every stored object of the conversations)
            pl, rl = (pl[0], pt), (rl[0], rt)
            if pa[0] == 202 and b'"kind":"review"' in pa[2]:
                tally["kept route by Rust (plain round): second look on the card"] = tally.get(
                    "kept route by Rust (plain round): second look on the card", 0) + 1
            elif pa[0] == 409:
                k4 = "409 by Rust: " + json.loads(pa[2])["detail"][:40]
                tally[k4] = tally.get(k4, 0) + 1
        # (Opus's answer key is a fresh uuid4 on each side: Python asked Opus twice; a new card's id is random)
        pa, ra = ((a[0], a[1], blank(re.sub(rb'"engineer_reply":"[0-9a-f]{32}"', b'"engineer_reply":"<key>"', a[2])
                                     .decode("utf-8", "replace"), [])) for a in (pa, ra))
        if not (pa == ra and pl == rl and pq == rq and (ps == rs_ or not by_rust)):
            bad += 1
            if bad < 10:
                print("DIFF", rnd, job, caller_label, user, case, body[:300], ctype, "\n  python", pa, "\n  rust  ", ra)
                if pl != rl:
                    print("  left python", pl, "\n  left rust  ", rl)
                if pq != rq:
                    print("  queues", pq, rq)
                if by_rust and ps != rs_:
                    print("  store python", ps, "\n  store rust  ", rs_)
    await db.close()
    print(f"asked {asked}, statuses {statuses}, differ {bad}, kept conversation (Python twice, status only) {wrote}; "
          f"{rust}; {tally}")
    print(f"key callers ({sum(keyed.values())} asks, KEYED={KEYED}): {dict(sorted(keyed.items()))}")
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
