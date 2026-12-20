#!/usr/bin/env bash
# `uuid.UUID(text)` as a handler calls it on a path string (api/v1/admin_ops._parse_job and the like): CPython 3.12
# judges several thousand strings (every spelling of real UUIDs, cut, grown, with characters swapped for the ones
# its int(_, 16) reads specially: spaces, `+`, `0x`, `_`, braces, `urn:`/`uuid:`), and rust/app/src/validation.rs's
# `stdlib_uuid` must read the same UUID or refuse the same strings, for every ASCII one (non-ASCII is Python's).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CASES=${CHECK_TMP:-${TMPDIR:-/tmp}}/stdlib-uuid-cases.json
"$ROOT/.venv/bin/python" -I - "$CASES" <<'PY'
import json, random, sys, uuid
rnd = random.Random(11)
alphabet = "0123456789abcdefABCDEF-{}:urnid_ +xX\t\n\x0b\x0c\r\x1cgz\x00é"
seeds = []
for _ in range(80):
    u = uuid.UUID(int=rnd.getrandbits(128))
    seeds += [str(u), u.hex, str(u).upper(), "{%s}" % u, u.urn, u.urn.upper(), " %s\n" % u.hex[:31], "+" + u.hex[:31],
              "0x" + u.hex[:30], "0x_" + u.hex[:29], u.hex[:10] + "_" + u.hex[:21], "uuurn:id:" + str(u)]
inputs = set(seeds + ["", "-", "{}", "urn:uuid:", "-" * 36, "0" * 31, "0" * 33, "not-an-id", "0x" + "_" * 30])
for s in seeds:
    for _ in range(16):
        t = list(s)
        for _ in range(rnd.randrange(1, 3)):
            op, i = rnd.randrange(4), rnd.randrange(len(t) + 1)
            if op == 0 and t:
                del t[min(i, len(t) - 1)]
            elif op == 1:
                t.insert(i, rnd.choice(alphabet))
            elif op == 2 and t:
                t[min(i, len(t) - 1)] = rnd.choice(alphabet)
            else:
                t = t[: rnd.randrange(len(t) + 1)]
        inputs.add("".join(t))
cases = []
for s in sorted(inputs):
    try:
        cases.append([s, str(uuid.UUID(s))])
    except ValueError:
        cases.append([s, None])
json.dump(cases, open(sys.argv[1], "w"))
print(len(cases), "cases,", sum(c[1] is not None for c in cases), "accepted")
PY
cd "$ROOT/rust/app"
STDLIB_UUID_CASES="$CASES" cargo test --quiet every_stdlib_uuid_verdict_is_the_same_here -- --ignored --nocapture 2>&1 \
  | grep -E 'test result|panicked|judged here|of [0-9]+:'
