#!/usr/bin/env bash
# rust/said-kind-rs reads a message's words after casefold and its sentences at `\s` as Python has them. Every code point c
# is put inside and beside the words that decide, and at a sentence's end; and as a letter, a space and an escape in the
# model's JSON answer (`json.loads`, `str.strip`, casefold). The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/said-kind-rs/python"]
from meshpipeline.contracts import said_kind as P
import said_kind_rs as R


def run(part):
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, *arg in (("by_code", f"i{c} it ok?{c}Use{c}2 mm."), ("by_code", f"thank{c} for{c}that"), ("by_code", f"wh{c}t about it{c} st{c}el"),
                         ("clause_kind", f"{c}can you{c}please mesh it?"), ("clause_kind", f"{c}{c}"), ("clause_kind", f"don{c}t do he{c}"),
                         ("parse", f'{{"kinds":{c}["{c}a{c}k{c}"]}}', 1), ("parse", f'{c}["ask", "\\{c}"]{c}', 2),
                         ("parse", f'["as{c}"]', 1), ("messages_for", [{"text": c + "a" + c, "before": c}])):
            n += 1
            a, b = getattr(P, fn)(*arg), getattr(R, fn)(*arg)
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
