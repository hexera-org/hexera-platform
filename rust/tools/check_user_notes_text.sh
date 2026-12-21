#!/usr/bin/env bash
# rust/user-notes-rs folds, trims, upper-cases and matches the user's words as Python does. Every code point c is put where
# one of those decides: after the app's own mark, in a quote, a skip, a size, a digit, a cell count and an internal id.
# The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/user-notes-rs/python"]
from meshpipeline.contracts import user_notes as P
import user_notes_rs as R


def run(part):
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        lead = P.SYSTEM_LEADS[1]
        said = [{"role": "user", "content": f"a{c}b"}, {"role": "user", "content": f"5{c}m{c}cells"}, {"role": "user", "content": f"x{c}y"}]
        told = [{"clicked": False, "route": i > 1, "asks_more": False, "kind": "ask"} for i in range(3)]
        for fn, *arg in (("without_lead", f"{lead}{c}{c}b"), ("system_written", f"{c}{lead}"), ("is_skip", f"n{c}{c}thanks"), ("is_skip", f"{c}no{c}"),
                         ("counts_said", f"{c}5000{c}cells, 2{c}5k cells, 3{c}00 {c} hex elements, 7 {c}illion cells"), ("says_internal_ids", f"{c}id_1{c} face_{c}"),
                         ("clicked_among", f"a {c} b", [{"send": c.lower() + "a" + c + "b"}, {"label": f"a {c.upper()} b"}]),
                         ("capture_quotes", said, [f"A{c.upper()}B", f"y{c}", f"x{c}"], told)):
            n += 1
            if fn == "capture_quotes":
                a, b = (m.capture_at(*arg[:2], turns=arg[2], at="t") for m in (P, R))
            else:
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
