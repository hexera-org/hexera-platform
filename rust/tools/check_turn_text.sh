#!/usr/bin/env bash
# rust/turn-rs reads a hand-back ("up to you", "no idea") on `str.casefold()` text split on `[^0-9a-z]+`, through
# consent-rs's fold table. Every code point c is put where only that rule decides: defers_to_default("up to"+c+"you"),
# (c+"no idea") and ("you decid"+c) - the original and the built port must agree on each. Exit 0 on agreement.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/turn-rs/python"]
from meshpipeline.agents.intake import turn as P
import turn_rs as R
bad, n = [], 0
for cp in range(0x110000):
    if 0xD800 <= cp < 0xE000:
        continue
    c = chr(cp)
    for arg in ("up to" + c + "you", c + "no idea", "you decid" + c):
        n += 1
        a, b = P.defers_to_default(arg), R.defers_to_default(arg)
        if a != b:
            bad.append((hex(cp), arg, a, b))
print(n, "calls compared,", len(bad), "differ", bad[:5])
sys.exit(1 if bad else 0)
PY
