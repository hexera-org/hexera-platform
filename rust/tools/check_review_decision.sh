#!/usr/bin/env bash
# An engineer's answer on a parked run's review, with per-defect review on: `POST /api/v1/simulation/{job_id}/review/decision`
# (api/v1/repair_review.decide). A redirect asks the model (agents/repair_review/interpreter: the repair-review round on
# the intake route), which the Rust front door does through rust/model-inference (installed by rust/app/src/models.rs).
#
# Before each ask a run is written at random: its status and tenant, an open or closed park or none, review items in a
# few groups (fingerprints, pairing keys, states, earlier answers including group redirects that cover others,
# measurements with `tried` lists and odd numbers, proposals), now and then an item whose stored JSON nests deep. The body
# is an accept, a leave, a redirect (words: none, blank, said, long, non-ASCII) or an apply_all, on an item of the park,
# of another park, or none. The provider is rust/tools/fake_models.py (OpenAI Responses, the shipped intake route) with a
# script per ask: directives for the item or the group, refusals, an operation outside the catalogue, prose around the
# JSON, junk, NaN, half a surrogate pair, 500s and 429s retried or exhausted, a malformed body, an empty answer, and a
# round that outlives CAD_REPAIR_REVIEW_LLM_TIMEOUT_S. The same request is asked of the Python API alone and of the Rust
# front door, the run put back between the two. Compared per ask: status and body bytes, the review items' rows (state,
# decision as stored, whether decided_at is set), the requests the provider received (path, the headers that matter with
# credentials masked, body, order, retries), the answers left unused, and the inference telemetry in Redis (timing fields
# left out). The tally says how many asks Rust answered and how many it left to Python.
# APPLY_ALL (a share, 0 by default) makes that share of the asks an apply_all, over runs written for it: answers given
# at random times (ties among them) and left, accepted or redirected (a directive with an operation, without one, as a
# list of pairs, as a string; a stored decision that is no dict now and then), members a group redirect covered,
# offered items without a park in the same group, falsy proposals, and a sample size of SAMPLE_SIZE (3 by default).
# Needs the recording stack up and rust/app built (target/debug/run_api). Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
FAKE="${MODELS_FAKE_PORT:-18351}" PY_PORT="${PY_PORT:-18310}" RS_PORT="${RS_PORT:-18410}"
RD_ENV="$(mktemp -p "$LOGS" review-decision-env.XXXX)"
# a made-up key: the only provider reachable is the fake one; two consent flags on, so the catalogue and its limits are
# not the defaults; retries short; a breaker that does not open within the check (both sides see the same failures)
{ grep -v '^CAD_REPAIR_REVIEW_\|^OPENAI_API_KEY=\|^OPENAI_BASE_URL=\|^INTAKE_\|^CHAT_\|^CIRCUIT_\|^LANGFUSE_\|^AI_DECISION_CACHE=\|^CAD_REPAIR_SPLIT_CLOSED_FACES=\|^CAD_REPAIR_FRAGMENT_BODIES=\|^CAD_REPAIR_REBUILD_FACE=\|^CAD_REPAIR_CLOSE_WIRE_GAPS=\|^CAD_REPAIR_RESOLVE_SUB_MESH_GAP=' "$ENV_FILE"
  echo 'CAD_REPAIR_REVIEW_ENABLED=true'; echo 'CAD_REPAIR_REVIEW_LLM_TIMEOUT_S=2.5'; echo "CAD_REPAIR_REVIEW_SAMPLE_SIZE=${SAMPLE_SIZE:-3}"
  echo 'CAD_REPAIR_REBUILD_FACE=true'; echo 'CAD_REPAIR_CLOSE_WIRE_GAPS=true'
  echo "OPENAI_BASE_URL=http://127.0.0.1:$FAKE/openai/v1"; echo 'OPENAI_API_KEY=test-key'
  echo 'INTAKE_PROVIDER=openai'; echo 'INTAKE_MAX_ATTEMPTS=3'; echo 'INTAKE_TIMEOUT=1.0'
  echo 'INTAKE_BACKOFF_BASE=0.05'; echo 'INTAKE_BACKOFF_MAX=0.1'
  echo 'CIRCUIT_FAILURE_THRESHOLD=100000'; echo 'AI_DECISION_CACHE=reuse'; } > "$RD_ENV"
set -a; . "$RD_ENV"; . "$ROOT/rust/tools/record.env"; set +a
export HEXERA_RECORD_ENV="$RD_ENV" FALLBACKS="$LOGS/review-decision-fallbacks.log" ROOT FAKE PY_PORT RS_PORT
wait_ready() { for _ in $(seq 1 90); do curl -sf "$1" >/dev/null 2>&1 && return 0; sleep 1; done; return 1; }
for port in $PY_PORT $RS_PORT $FAKE; do
  for _ in $(seq 1 10); do (exec 3<>/dev/tcp/127.0.0.1/$port) 2>/dev/null || continue 2; sleep 1; done
  echo "port $port is already in use: stop that server first" >&2; exit 2
done

"$ROOT/rust/tools/db_reset.sh"
rm -f "$FALLBACKS"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I "$ROOT/rust/tools/fake_models.py" "$FAKE" >"$LOGS/rd-fake.log" 2>&1 & FK=$!
"$ROOT/rust/tools/run_api.sh" "$PY_PORT" >"$LOGS/rd-python.log" 2>&1 & PY=$!
RUST_ANYTHING_FALLBACK_LOG="$FALLBACKS" PORT="$RS_PORT" "$ROOT/rust/app/target/debug/run_api" >"$LOGS/rd-rust.log" 2>&1 & RS=$!
# the database and the store go back to the seed afterwards: what this check wrote must not reach the next check
trap 'kill $FK $PY $RS 2>/dev/null || true; rm -f "$RD_ENV"; "$ROOT/rust/tools/db_reset.sh" >/dev/null 2>&1 || true' EXIT
wait_ready "http://127.0.0.1:$PY_PORT/health"; wait_ready "http://127.0.0.1:$RS_PORT/health"
for _ in $(seq 1 50); do (exec 3<>/dev/tcp/127.0.0.1/"$FAKE") 2>/dev/null && break; sleep 0.1; done

"$ROOT/.venv/bin/python" -I - <<'EOF'
import asyncio, json, os, random, sys, urllib.error, urllib.request, uuid
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
sys.path.insert(0, os.path.join(os.environ["ROOT"], "rust", "tools"))
import asyncpg
import redis
from model_scenarios import js, oa_err, r_text, response

e = os.environ
FAKE = int(e["FAKE"])
ORG_A, ORG_B = "0a000000-0000-4000-8000-000000000001", "0b000000-0000-4000-8000-000000000001"
JOB = "0de1c000-0000-4000-8000-000000000001"
OPEN_PARK, OLD_PARK = "0de1d000-0000-4000-8000-000000000001", "0de1d000-0000-4000-8000-000000000002"
r = random.Random(int(e.get("SEED", "31")))
APPLY_ALL = float(e.get("APPLY_ALL", "0"))
TIMING = ("started_at", "ended_at", "latency_s", "ttft_s", "queue_wait_s")


def control(path, body=None):
    req = urllib.request.Request(f"http://127.0.0.1:{FAKE}/_control/{path}",
                                 data=None if body is None else json.dumps(body).encode(),
                                 headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req).read() or b"{}")


def item_id(k):
    return f"0de1e000-0000-4000-8000-{k:012d}"


MEASURES = [{}, {"gap_mm": 0.12}, {"gap_mm": 1e-05, "tried": ["sew_faces"]},
            {"tried": ["fix_face_boundary", "sew_faces", "sew_faces"], "area_mm2": 0.5, "note": "near the fillet " * 9},
            {"big": 123456789012345678901234567890, "neg": -0.0, "flag": True, "nested": {"a": [1, 2.5]}},
            {"tried": "fill_planar_hole"}, {f"k{i}": i for i in range(14)}]
PROPOSALS = [None, {"op": "sew_faces", "tolerance_mm": 0.05}, {"op": ""}, {"note": "nothing"},
             {"op": "fill_planar_hole", "patch": {"degree": 3, "weights": [1.0, 0.5]}}]


def an_answer(it, first_id):
    """An earlier answer for an apply_all run: its state, decision and when."""
    roll = r.random()
    at = f"2026-03-05 10:{r.randint(11, 14):02d}:{r.choice([0, 0, r.randint(0, 59)]):02d}+00"
    if roll < 0.3:
        return "open", None, None
    if roll < 0.45:
        return "left", {"action": "leave"}, at
    if roll < 0.6:
        return "accepted", {"action": "accept", "proposal": r.choice([{"op": "sew_faces"}, None])}, at
    if roll < 0.85:
        directive = r.choice([{"op": "fill_planar_hole", "targets": ["fp-001"], "source": "engineer"},
                              {"op": "rebuild_face"}, {"op": ""}, {}, None, [["op", "sew_faces"]], "sew", [["op"]]])
        return "redirected", {"action": "redirect", "text": "fill it", "playback": "i will fill",
                              "scope": "item", "directive": directive}, at
    if roll < 0.93 and first_id:
        return "redirected", {"action": "redirect", "scope": "group", "covered_by": first_id, "text": "t",
                              "playback": "p"}, at
    if roll < 0.96:
        return "unreviewed", {"action": "unreviewed"}, at
    return "accepted", r.choice([["covered_by"], "x", {"covered_by": ""}]), at


def an_apply_all_case():
    groups = [("open_boundary|edge", "open_boundary"), ("small_face|face", "small_face")]
    items, k = [], 0
    for gk, code in groups:
        for j in range(r.choice([1, 2, 3, 4, 5, 6])):
            k += 1
            it = {"id": item_id(k), "park": OPEN_PARK, "group_key": gk, "defect_code": code, "index": k,
                  "fingerprint": r.choice([f"fp-{k:03d}"] * 6 + [""]),
                  "pairing_key": r.choice([""] * 14 + ["rim-1"]), "measurements": {},
                  "proposal": r.choice(PROPOSALS + [None, None, {}, [], "", 0, False]), "message": "m"}
            it["state"], it["decision"], it["decided_at"] = an_answer(it, items[0]["id"] if items else None)
            if it["decided_at"] and r.random() < 0.05:
                it["decided_at"] = None
            items.append(it)
    # offered items (no park) of the same group, open or decided: the group decision reaches them too
    for j in range(r.choice([0, 0, 1, 2])):
        k += 1
        items.append({"id": item_id(k), "park": None, "group_key": "open_boundary|edge", "defect_code": "open_boundary",
                      "index": 50 + k, "fingerprint": f"fp-{k:03d}", "pairing_key": "", "measurements": {},
                      "proposal": None, "message": "m", "state": r.choice(["open", "open", "accepted"]),
                      "decision": None, "decided_at": None})
    if r.random() < 0.15:
        # an apply-all's own answers carry one moment: ties the sort keeps in the query's order
        for it in items:
            if it["decided_at"]:
                it["decided_at"] = "2026-03-05 10:30:00+00"
    other = {"id": item_id(99), "park": OLD_PARK, "group_key": "open_boundary|edge", "defect_code": "open_boundary",
             "index": 99, "fingerprint": "fp-old", "pairing_key": "", "measurements": {}, "proposal": None,
             "state": "open", "decision": None, "message": "m", "decided_at": None}
    return {"status": r.choice(["pending_review"] * 12 + ["running", "succeeded"]),
            "org": r.choice([ORG_A] * 15 + [ORG_B]), "park": r.choice(["open"] * 14 + ["closed", None]),
            "items": items + [other], "apply_all": True}


def a_case():
    if r.random() < APPLY_ALL:
        return an_apply_all_case()
    groups = [("open_boundary|edge", "open_boundary"), ("small_face|face", "small_face"), ("gap|face", "sub_mesh_gap")]
    items, k = [], 0
    for gk, code in groups[:r.choice([1, 2, 3])]:
        for _ in range(r.choice([1, 2, 3, 4])):
            k += 1
            items.append({"id": item_id(k), "park": OPEN_PARK, "group_key": gk, "defect_code": code, "index": k,
                          "fingerprint": r.choice([f"fp-{k:03d}"] * 6 + [""]),
                          "pairing_key": r.choice([""] * 6 + ["rim-1"]),
                          "measurements": r.choice(MEASURES), "proposal": r.choice(PROPOSALS),
                          "state": "open", "decision": None, "message": r.choice(["open boundary of 3 edges", "é ✓"])})
    # earlier answers: some decided on their own, some covered by another item's group redirect
    for it in items[1:]:
        roll = r.random()
        if roll < 0.15:
            it["state"], it["decision"] = "accepted", {"action": "accept", "proposal": {"op": "sew_faces"}}
        elif roll < 0.3:
            it["state"], it["decision"] = "redirected", {"action": "redirect", "scope": "group",
                                                         "covered_by": items[0]["id"], "text": "t", "playback": "p"}
    if r.random() < 0.05:
        items[-1]["measurements"] = {"deep": json.loads("[" * 250 + "]" * 250)}
    other = {"id": item_id(99), "park": OLD_PARK, "group_key": "open_boundary|edge", "defect_code": "open_boundary",
             "index": 99, "fingerprint": "fp-old", "pairing_key": "", "measurements": {}, "proposal": None,
             "state": "open", "decision": None, "message": "m"}
    return {"status": r.choice(["pending_review"] * 8 + ["running", "succeeded"]),
            "org": r.choice([ORG_A] * 9 + [ORG_B]), "park": r.choice(["open"] * 8 + ["closed", None]),
            "items": items + [other]}


def model_text(roll_items):
    pick = r.random()
    one = lambda t: [js(response([r_text(t)]))]
    if pick < 0.2:
        return one(json.dumps({"kind": "directive", "op": r.choice(["sew_faces", "fill_planar_hole", "rebuild_face"]),
                               "scope": "item", "playback": r.choice(["i will sew these two faces", "", "  Re-sew\tit "])}))
    if pick < 0.38:
        return one(json.dumps({"kind": "directive", "op": "fix_small_edges", "scope": "group",
                               "playback": r.choice(["i will merge every short edge here", ""])}))
    if pick < 0.48:
        return one("Here is my answer:\n```json\n" + json.dumps({"kind": "refusal",
                   "reason": "moving   an edge is not something i can do"}) + "\n```")
    if pick < 0.53:
        return one(json.dumps({"kind": "directive", "op": r.choice(["delete_face", "split_closed_faces", ""]), "scope": "item"}))
    if pick < 0.58:
        return one(r.choice(["no json at all", "{broken", "[1, 2]", '{"kind": "directive", "op": NaN}',
                             '{"kind": "refusal", "reason": {"why": [1, null, true]}}',
                             '{"kind": "directive", "op": "sew_faces", "scope": "item", "playback": "half \\ud800 pair"}',
                             '{"kind": "refusal", "reason": "half \\udc00"}', '{"n": 1e400, "kind": "refusal"}']))
    if pick < 0.66:
        return [oa_err(500, "The server had an error")] + one(json.dumps({"kind": "directive", "op": "sew_faces"}))
    if pick < 0.72:
        return [oa_err(500, "The server had an error")] * 3
    if pick < 0.77:
        return [oa_err(429, "Rate limit reached", "requests", headers={"retry-after": "0.2"})] + one(
            json.dumps({"kind": "refusal", "reason": "x"}))
    if pick < 0.82:
        return [{"status": 200, "raw": "{not json"}] * 3
    if pick < 0.86:
        return [js(response([]))]
    if pick < 0.9:
        # three attempts of 0.9 s each outlive the 2.5 s the interpreter waits
        return [{"sleep": 0.9, **oa_err(500, "slow")}, {"sleep": 0.9, **oa_err(500, "slow")},
                {"sleep": 0.9, **js(response([r_text('{"kind": "refusal", "reason": "late"}')]))}]
    return one(json.dumps({"kind": "directive", "op": "close_wire_gaps", "scope": r.choice(["group", "item", "all"]),
                           "playback": "i will close the open wire"}))


def a_body(case):
    if case.get("apply_all"):
        b = {"action": "apply_all", "group_key": r.choice(["open_boundary|edge"] * 5 + ["small_face|face"] * 4
                                                          + ["missing", ""])}
        if r.random() < 0.1:
            del b["group_key"]
        if r.random() < 0.3:
            b["text"] = r.choice(["all of them", "  ", "répare ✓"])
        if r.random() < 0.2:
            b["item_id"] = item_id(1)
        return json.dumps(b).encode()
    action = r.choice(["redirect"] * 12 + ["accept"] * 3 + ["leave"] * 2 + ["apply_all"])
    ids = [it["id"] for it in case["items"]]
    target = r.choice(ids[:-1] * 6 + [ids[-1], item_id(77), None])
    b = {"action": action}
    if target is not None:
        b["item_id"] = target
    if action == "apply_all":
        b["group_key"] = r.choice(["open_boundary|edge", "small_face|face", "missing"])
    words = r.choice(["fill all of these", "sew it", "  merge   the short edges  ", "", "   ", None, "x" * 900,
                      "répare ça ✓", "move that edge 2mm left"])
    if words is not None:
        b["text"] = words
    return json.dumps(b).encode()


async def apply(db, case):
    await db.execute("DELETE FROM repair_review_items WHERE job_id = $1", uuid.UUID(JOB))
    await db.execute("DELETE FROM repair_review_parks WHERE job_id = $1", uuid.UUID(JOB))
    await db.execute("DELETE FROM simulation_jobs WHERE id = $1", uuid.UUID(JOB))
    await db.execute(
        "INSERT INTO simulation_jobs (id, owner_id, organization_id, status, created_at, updated_at, started_at, "
        "current_attempt, workspace_purged, geometry_source_id, pipeline_backend) VALUES ($1, 'recorder-user', $2, "
        "$3::jobstatus, '2026-03-05 10:00:00+00', '2026-03-05 10:20:00+00', '2026-03-05 10:01:00+00', 1, false, "
        "'0a90e000-0000-4000-8000-000000000001', 'local')", uuid.UUID(JOB), uuid.UUID(case["org"]), case["status"])
    for pid, status, at in ((OLD_PARK, "closed", "2026-03-05 10:05:00+00"),
                            (OPEN_PARK, case["park"], "2026-03-05 10:10:00+00")):
        if status:
            await db.execute(
                "INSERT INTO repair_review_parks (id, job_id, created_at, status, kept_operations, source_sha256, "
                "geometry_session_id) VALUES ($1, $2, $3::text::timestamptz, $4, '[]', 'aa11', 'sess-1')",
                uuid.UUID(pid), uuid.UUID(JOB), at, status)
    for it in case["items"]:
        if it["park"] == OPEN_PARK and not case["park"]:
            continue
        await db.execute(
            "INSERT INTO repair_review_items (id, park_id, job_id, group_key, defect_code, severity, entity_type, "
            "entity_index, fingerprint, measurements, message, origin, pairing_key, proposal, camera, state, decision, "
            "decided_at) VALUES ($1, $2, $3, $4, $5, 'warning', 'edge', $6, $7, $8::jsonb, $9, 'triage', $10, $11::jsonb, "
            "'{}', $12, $13::jsonb, $14::text::timestamptz)", uuid.UUID(it["id"]),
            it["park"] and uuid.UUID(it["park"]), uuid.UUID(JOB), it["group_key"],
            it["defect_code"], it["index"], it["fingerprint"], json.dumps(it["measurements"]), it["message"],
            it["pairing_key"], None if it["proposal"] is None else json.dumps(it["proposal"]), it["state"],
            None if it["decision"] is None else json.dumps(it["decision"]), it.get("decided_at"))


Q = redis.Redis.from_url(e.get("REDIS_URL", "redis://localhost:6379/0"))


def keys():
    """Every Redis key but the rate limiter's: a capacity slot left behind shows here."""
    return sorted(k.decode() for k in Q.keys("*") if b"rl:" not in k and b"ratelimit" not in k)


def counted():
    """The rate limiter's window counters: each ask must be counted once, by one side."""
    out = {}
    for k in Q.keys("*rl:*"):
        v = Q.get(k) if Q.type(k) == b"string" else None
        out[k] = int(v) if v and v.isdigit() else 0
    return out


def telemetry(clear=False):
    out = {}
    for k in sorted(Q.keys("*inference*")):
        if Q.type(k) == b"list":
            out[k.decode()] = (Q.ttl(k) > 0, [{f: v for f, v in json.loads(x).items() if f not in TIMING}
                                              for x in Q.lrange(k, 0, -1)])
        else:
            out[k.decode()] = Q.type(k).decode()
        if clear:
            Q.delete(k)
    return out


def ask(port, body):
    req = urllib.request.Request(f"http://127.0.0.1:{port}/api/v1/simulation/{JOB}/review/decision", data=body,
                                 method="POST", headers={"Content-Type": "application/json", "X-User-Id": "recorder-user"})
    try:
        res = urllib.request.urlopen(req, timeout=120)
    except urllib.error.HTTPError as err:
        res = err
    return res.status, res.headers.get("Content-Type"), res.read()


async def left(db):
    return [tuple(x) for x in await db.fetch(
        "SELECT id::text, state, decision::text, decision IS NULL, decided_at IS NULL FROM repair_review_items "
        "WHERE job_id = $1 ORDER BY id", uuid.UUID(JOB))]


async def main():
    db = await asyncpg.connect(host=e.get("POSTGRES_HOST", "localhost"), port=int(e.get("POSTGRES_PORT", "5432")),
                               user=e.get("POSTGRES_USER", "meshpipeline"), password=e.get("POSTGRES_PASSWORD", ""),
                               database=e.get("POSTGRES_DB", "meshpipeline"))
    fb = e["FALLBACKS"]
    lines = lambda: [l for l in (open(fb).read().splitlines() if os.path.exists(fb) else []) if "/review/decision" in l]
    bad, by, tally, asked_model, rust_model, applied = 0, {}, {}, 0, 0, {}
    telemetry(clear=True)
    for rnd in range(int(e.get("ROUNDS", "300"))):
        case, answers = a_case(), None
        body = a_body(case)
        answers = model_text(case)
        got = []
        for port in (int(e["PY_PORT"]), int(e["RS_PORT"])):
            await apply(db, case)
            telemetry(clear=True)
            control("log")
            control("script", {"responses": answers})
            had, k0, c0 = len(lines()), set(keys()), counted()
            answer = await asyncio.to_thread(ask, port, body)
            await asyncio.sleep(0.3)
            k1, c1 = set(keys()), counted()
            log = control("log")
            control("script", {"responses": []})
            asked = [(q["method"], q["path"], q.get("headers"), q.get("body")) for q in log["requests"]]
            got.append((answer, await left(db), asked, log.get("unused"),
                        (telemetry(clear=True), sorted(k1 - k0), sorted(k0 - k1),
                         sum(n - c0.get(k, 0) for k, n in c1.items())), len(lines()) == had))
        (pa, pl, pq, pu, pt, _), (ra, rl, rq, ru, rt, by_rust) = got
        k = f"Rust answered {ra[0]}" if by_rust else f"Python answered {pa[0]}"
        by[k] = by.get(k, 0) + 1
        asked_model += bool(pq)
        if by_rust:
            rust_model += bool(rq)
        if b'"apply_all"' in body:
            what = f"{'Rust' if by_rust else 'Python'} {pa[0]}"
            applied[what] = applied.get(what, 0) + 1
        kind = (json.loads(pa[2]).get("kind") or json.loads(pa[2]).get("detail", "")[:30]) if pa[2].startswith(b"{") else "-"
        tally[f"{pa[0]} {kind}"] = tally.get(f"{pa[0]} {kind}", 0) + 1
        if not (pa == ra and pl == rl and pq == rq and pu == ru and pt == rt):
            bad += 1
            if bad < 8:
                print("DIFF", rnd, body[:200], "\n  python", pa, "\n  rust  ", ra)
                if pl != rl:
                    print("  rows python", pl, "\n  rows rust  ", rl)
                if pq != rq or pu != ru:
                    print(f"  provider python {len(pq)} unused {pu}, rust {len(rq)} unused {ru}")
                    for a, b in zip(pq, rq):
                        if a != b:
                            print("   python", a, "\n   rust  ", b)
                            break
                if pt != rt:
                    print("  telemetry python", pt, "\n  telemetry rust  ", rt)
    await db.close()
    rust = sum(n for k, n in by.items() if k.startswith("Rust"))
    print(f"asked {sum(by.values())}, differ {bad}, reached the model {asked_model} (of them answered by Rust "
          f"{rust_model}); {by}; {tally}; apply_all asks: {applied}")
    if not rust or not rust_model:
        print("NOTHING CHECKED: Rust answered no ask, or none of its answers asked the model")
        return 1
    return 1 if bad else 0


sys.exit(asyncio.run(main()))
EOF
