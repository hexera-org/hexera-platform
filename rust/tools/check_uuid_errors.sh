#!/usr/bin/env bash
# The front door words a refused `uuid.UUID` parameter as pydantic-core does (rust/app/src/validation.rs
# reproduces its uuid 1.16 errors over the current crate's parser). Here pydantic-core itself judges a
# few thousand strings (generated around valid UUIDs: every spelling, cut, grown, a character swapped
# for ASCII, Latin-1 and wider ones), and the Rust side must accept the same ones and refuse the rest
# with the same text. Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
CASES=/tmp/claude-1000/s/762642848952/scratchpad/uuid-cases.json
"$ROOT/.venv/bin/python" -I - "$CASES" <<'PY'
import json, random, sys, uuid
from pydantic import TypeAdapter, ValidationError
ta = TypeAdapter(uuid.UUID)
rnd = random.Random(7)
alphabet = "0123456789abcdefABCDEF-{}:urnid_ gGzZé\u00ff\u0100\u2603\U0001f600xX"
seeds = []
for _ in range(60):
    u = uuid.UUID(int=rnd.getrandbits(128))
    seeds += [str(u), u.hex, str(u).upper(), "{%s}" % u, "urn:uuid:%s" % u, u.urn.upper()]
inputs = set(seeds + ["", "-", "----", "{}", "urn:uuid:", "-" * 36, "0" * 31, "0" * 33])
for s in seeds:
    for _ in range(12):
        t = list(s)
        op = rnd.randrange(4)
        i = rnd.randrange(len(t) + 1)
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
        ta.validate_python(s)
        cases.append([s, None])
    except ValidationError as e:
        err = e.errors()[0]
        assert err["type"] == "uuid_parsing", err
        cases.append([s, err["ctx"]["error"]])
json.dump(cases, open(sys.argv[1], "w"))
print(len(cases), "cases,", sum(c[1] is None for c in cases), "accepted")
PY
cd "$ROOT/rust/app"
UUID_CASES="$CASES" cargo test --quiet every_pydantic_verdict_is_the_same_here -- --ignored 2>&1 | grep -E 'test result|panicked|of [0-9]+:' 
