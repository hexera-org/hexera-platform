#!/usr/bin/env bash
# rust/flow-conditions-rs runs the module's regexes with Python's classes (Unicode 15.0 `\d`, `\w`/`\b`, `\s`) and
# IGNORECASE rules. Every code point c is put where only one of them decides: fluid_key(c+"air") (\b and lower()),
# fluid_key("a"+c+"r") / (c+"team") / (c+"erosene") (the i, s and k case classes), speed_ms(c+" m/s") (\d) and
# speed_ms("1"+c+"m/s") (whitespace) - the original and the built port must agree on each. Exit 0 on agreement.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.path[:0] = ["src", "rust/flow-conditions-rs/python"]
from meshpipeline.contracts import flow_conditions as P
import flow_conditions_rs as R
bad, n = [], 0
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    c = chr(cp)
    for fn, args in (("fluid_key", (c + "air",)), ("fluid_key", ("a" + c + "r",)), ("fluid_key", (c + "team",)),
                     ("fluid_key", (c + "erosene",)), ("speed_ms", (c + " m/s", "air")), ("speed_ms", ("1" + c + "m/s", "air"))):
        n += 1
        a, b = getattr(P, fn)(*args), getattr(R, fn)(*args)
        if a != b:
            bad.append((hex(cp), fn, args, a, b))
print(n, "calls compared,", len(bad), "differ", bad[:5])
sys.exit(1 if bad else 0)
PY
