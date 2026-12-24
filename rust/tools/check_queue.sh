#!/usr/bin/env bash
# queue.rs against Celery itself: for random sends (the tasks queue.rs's callers send - run_simulation with the run
# contract's header, engineer_talk, study_build_view, study_worker_turn - and others, with kwargs of every JSON shape:
# text past ASCII, quotes, backslashes, values nested past saferepr's three levels, texts past its 1024 characters,
# floats such as 1e+16 and -0.0; MARKED (0.25) of the plain values one a stored document holds and serde cannot - an int
# past 64 bits, NaN or an infinity, a text holding half of a surrogate pair, a dict that reads like one of the store's
# markers - or a list or text saferepr cuts, which queue.rs takes as the app reads stored JSON (`loads_for_ports`);
# positional tuples of none, one and several values; time limits given or the task's own, which a caller of queue.rs
# gives; a countdown or none, its eta's time aside), the
# message `queue::message_with` writes (rust/app's ignored test `messages_for_check`) and the message Python's own
# `task.apply_async(...)` writes to the Redis transport (celery 5.4, kombu 5.4, read back raw) must be the same bytes,
# the process's own marks aside (`origin`: pid and host; `reply_to`: Celery's per-thread id; `delivery_tag`). The body
# is compared decoded and as its base64 both. Python publishes under its own key prefix, removed afterwards. Needs the
# recording stack's Redis. COUNT (2000) and SEED (11) shape the run. Exit 0 when they agree.
bash "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/fresh_run_api.sh" || exit 1  # (never a stale binary)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
ENV_FILE="${HEXERA_RECORD_ENV:?set HEXERA_RECORD_ENV to the recording stack env file (rust/HANDOFF.md)}"
LOGS="${CHECK_TMP:-${TMPDIR:-/tmp}}"
set -a; . "$ENV_FILE"; set +a
SENDS="$LOGS/queue-sends.jsonl" OUT="$LOGS/queue-rust.jsonl"
export ROOT SENDS OUT
cd "$ROOT"

"$ROOT/.venv/bin/python" -I - <<'EOF'
import json, os, random, sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import meshpipeline.adapters.pipeline_execution.celery  # noqa: F401 - registers the worker tasks
from meshpipeline.adapters.pipeline_execution.celery_app import celery_app
r = random.Random(int(os.environ.get("SEED", "11")))
WORDS = ["a", "", "it's", "two words here", "back\\slash", "line\nbreak", "é ü", "Wärmetauscher ✓", "x" * 40,
         'quote"d', "tab\there", "'", "  ", "日本語 テキスト", "\u0661\u0662", "emoji \U0001F600", "nul\x00here"]
#: values a stored document holds that serde cannot (rust/app/src/stored_json.rs reads them into markers): ints past 64
#: bits, NaN and the infinities, texts holding half of a surrogate pair, dicts of the document's own that read like a
#: marker; and lists and texts saferepr cuts. MARKED (0.25) of the plain values are one of these.
HALVES = ["\udc80", "\ud83d", "\ude00", "\udcff", "\ud800", "\udfff"]
MARKER_LIKE = [{"$int": "1"}, {"$int": {"k": "v"}}, {"$utf16": [104, 105]}, {"$num": "NaN"}, {"$num": "x"},
               {"$object": {"a": 1}}, {"$codepoints": [104]}, {"$tuple": [1, 2]}, {"$set": [1]}, {"$float": "1.0"},
               {"$dict": [[1, 2]]}, {"$bytes": [1]}, {"$repr": "X", "text": "X()"}, {"$object": "Foo", "attrs": {}}]
HIT = [0]
def marked():
    HIT[0] += 1
    p = r.random()
    if p < 0.25:
        return r.choice([12345678901234567890123, -98765432109876543210, 2**63, 2**64 + 7, -2**63 - 1, 10**40,
                         int("9" * r.randint(19, 200))])
    if p < 0.35:
        return r.choice([float("nan"), float("inf"), float("-inf")])
    if p < 0.6:
        w = r.choice(WORDS) * r.randint(1, 3)
        at = r.randint(0, len(w))
        return w[:at] + r.choice(HALVES) + w[at:] + ("tail " * r.randint(0, 250) if r.random() < 0.3 else "")
    if p < 0.8:
        return r.choice(MARKER_LIKE)
    if p < 0.9:
        return list(range(r.randint(100, 400)))
    return " ".join(r.choice(WORDS) for _ in range(r.randint(100, 300)))
def val(d):
    p = r.random()
    if p < float(os.environ.get("MARKED", "0.25")) * 0.45:
        return marked()
    if d > 5 or p < 0.45:
        return r.choice([None, True, False, 0, -1, 2.5, 1e-05, 1e16, -0.0, 0.001, r.randint(-10**6, 10**6),
                         r.random() * 1000, 2**62, r.choice(WORDS), r.choice(WORDS) * r.randint(1, 80)])
    if p < 0.7:
        return [val(d + 1) for _ in range(r.randint(0, 5))]
    return {r.choice(WORDS) + str(i): val(d + 1) for i in range(r.randint(0, 6))}
TASKS = ["worker.tasks.run_simulation", "worker.tasks.engineer_talk", "worker.tasks.study_build_view",
         "worker.tasks.study_worker_turn", "worker.tasks.measure_walls", "worker.tasks.scout_geometry"]
with open(os.environ["SENDS"], "w") as out:
    for i in range(int(os.environ.get("COUNT", "2000"))):
        task = r.choice(TASKS)
        hit = HIT[0]
        kwargs = {f"k{j}": val(1) for j in range(r.randint(0, 6))}
        if task == "worker.tasks.study_build_view" and r.random() < 0.5:
            kwargs = {"study_id": f"st_{r.randint(1, 99)}", "build": r.randint(1, 40)}
        args = [val(2) for _ in range(r.choice([0, 0, 0, 1, 2, 3]))]
        send = {"task": task, "args": args, "kwargs": kwargs,
                "task_id": r.choice([f"t-{i}", f"study-view-st_1-b{i}-abc123", f"0a10b000-0000-4000-8000-{i:012d}"]),
                "time_limit": r.choice([None, 90000, 120]), "soft_time_limit": r.choice([None, 86400, 60]),
                "countdown": r.choice([None, None, 0, 30]),
                "headers": [["hexera_contract", "5e5b35ff5a9c"]] if task == "worker.tasks.run_simulation" else []}
        # (a limit not given is the task's own, as apply_async takes it: queue.rs's caller gives it)
        own = celery_app.tasks[task]
        send["rust_time_limit"] = own.time_limit if send["time_limit"] is None else send["time_limit"]
        send["rust_soft_time_limit"] = own.soft_time_limit if send["soft_time_limit"] is None else send["soft_time_limit"]
        send["marked"] = HIT[0] != hit
        out.write(json.dumps(send) + "\n")
EOF

QUEUE_SENDS="$SENDS" QUEUE_OUT="$OUT" CAP_MEM="${CAP_MEM_BUILD:-3G}" CARGO_BUILD_JOBS="${CARGO_BUILD_JOBS:-2}" \
  "$ROOT/rust/capped.sh" cargo test -q --manifest-path "$ROOT/rust/app/Cargo.toml" --bin run_api \
  -- --ignored --exact queue::tests::messages_for_check >"$LOGS/queue-test.log" 2>&1 \
  || { cat "$LOGS/queue-test.log"; exit 1; }

REDIS_KEY_PREFIX="rust-queue-check:" "$ROOT/.venv/bin/python" -I - <<'EOF'
import base64, json, os, re, sys
sys.modules["dotenv"] = None  # hermetic: settings/env.py never reads the developer's .env here
import redis
import meshpipeline.adapters.pipeline_execution.celery  # noqa: F401 - registers the worker tasks
from meshpipeline.adapters.pipeline_execution.celery_app import celery_app
PREFIX = os.environ["REDIS_KEY_PREFIX"]
R = redis.Redis.from_url(os.environ.get("REDIS_URL", "redis://localhost:6379/0"))
ROUTES = {"worker.tasks.run_simulation": "simulation_jobs", "worker.tasks.engineer_talk": "engineer_talk",
          "worker.tasks.study_worker_turn": "study_workers"}
MARKS = re.compile(rb'"(origin|reply_to|delivery_tag)": "[^"]*"')
ETA = re.compile(rb'"eta": "([^"]*)"')


def seen(raw):
    raw = MARKS.sub(rb'"\1": "*"', raw)
    raw = ETA.sub(lambda m: b'"eta": "' + re.sub(rb"[0-9]", b"0", m.group(1)) + b'"', raw)  # (its shape, not its time)
    body = re.search(rb'"body": "([A-Za-z0-9+/=]*)"', raw)
    return raw, base64.b64decode(body.group(1)) if body else None


bad = marked_sends = marked_bad = 0
rust = open(os.environ["OUT"], "rb").read().splitlines()
sends = [json.loads(line) for line in open(os.environ["SENDS"])]
assert len(rust) == len(sends), (len(rust), len(sends))
try:
    for i, (send, mine) in enumerate(zip(sends, rust)):
        task = celery_app.tasks[send["task"]]
        task.typing = False  # (positional arguments no task takes: the message is what is compared, never run)
        queue = ROUTES.get(send["task"], "geometry_checks")
        opts = {k: send[k] for k in ("time_limit", "soft_time_limit", "countdown") if send[k] is not None}
        if send["headers"]:
            opts["headers"] = dict(send["headers"])
        task.apply_async(args=tuple(send["args"]), kwargs=send["kwargs"], task_id=send["task_id"], **opts)
        theirs = R.lpop(PREFIX + queue)
        marked_sends += send["marked"]
        if theirs is None or seen(theirs) != seen(mine):
            bad += 1
            marked_bad += send["marked"]
            if bad <= 5:
                print("DIFF", i, json.dumps(send)[:300])
                print("  python", seen(theirs) if theirs else None)
                print("  rust  ", seen(mine))
finally:
    for k in R.keys(PREFIX + "*"):
        R.delete(k)
print(f"sends {len(sends)}, differ {bad}; holding a stored marker's value {marked_sends}, of those differ {marked_bad}")
sys.exit(1 if bad else 0)
EOF
