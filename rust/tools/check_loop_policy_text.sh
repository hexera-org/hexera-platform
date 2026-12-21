#!/usr/bin/env bash
# rust/loop-policy-rs reads a reply's words, its sentences and the user's engine words with `\w`, `\s`, `\b`, casefold and
# IGNORECASE as Unicode 15.0 and `_sre` have them. Every code point c is put where one of those decides: inside and
# between the words of a repeated question, at a sentence's end, and in "engine", "mesher", "meshing tool". The original
# and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/loop-policy-rs/python"]
from meshpipeline.agents.intake import loop_policy as P
import loop_policy_rs as R


def run(part):
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, *arg in (("repeats_a_question", f"one two s{c}ix{c}four five?", ["one two s ix four five?", f"two s{c}ix five four one?"]),
                         ("repeats_a_question", f"six {c}?", [f"{c.lower()} six?", f"{c.upper()} six?"]),
                         ("repeats_a_question", f"six{c}?", ["six?"]),
                         ("without_engine_sentences", f"Use gmsh{c}. Go{c}?{c}Yes?{c}"),
                         ("user_raised_the_engine", f"the {c}ngine"), ("user_raised_the_engine", f"en{c}ine or me{c}her{c}"),
                         ("user_raised_the_engine", f"mesh{c}ng{c}tool"), ("user_raised_the_engine", f"{c}engine")):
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
