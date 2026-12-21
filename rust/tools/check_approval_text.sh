#!/usr/bin/env bash
# rust/approval-rs reads a question to the summary on `str.casefold()` text with `\b`, `\s` and `\w` as Unicode 15.0 has
# them. Every code point c is put where one of those decides: beside and inside "should I", "turn ... off" and a change
# word, and at the end of the plan's line (`str.rstrip()`). The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/approval-rs/python"]
from meshpipeline.agents.intake import approval as P
import approval_rs as R


def run(part):
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, arg in (("is_question", f"{c}{c}hould{c}{c}{c}set it?"), ("is_question", f"can i turn {c}{c} off{c}?"), ("is_question", f"ma{c}e{c}add{c}?"),
                        ("is_question", f"i{c}have to add{c}?"), ("ends_with_proceed_ask", P.PROCEED_ASK + c)):
            n += 1
            a, b = getattr(P, fn)(arg), getattr(R, fn)(arg)
            if a != b:
                bad.append((hex(cp), fn, arg, a, b))
    return n, bad


if __name__ == "__main__":
    # every code point, but every 16th past the last assigned letters (one rule for all of them)
    cps = [c for c in range(0x110000) if c < 0x32400 or c % 16 == 0]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [cps[i:i + 2000] for i in range(0, len(cps), 2000)]):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
