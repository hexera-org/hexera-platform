#!/usr/bin/env bash
# rust/engine-selection-rs reads the user's words on casefolded text (`str.casefold()`, `\b`, `\d`, `\s`, IGNORECASE as
# CPython 3.12 applies them). Every code point c is put where one of those rules decides: inside and beside an engine's
# name, in a contraction, a clause break, a quote's spacing, "I don't know", "mesh it with", and a reason's lead word and
# capital. The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/engine-selection-rs/python"]
from meshpipeline.agents.intake import engine_selection as P
import engine_selection_rs as R

TWO = [("declines", ("cfmesh", "yes{c}don{c}t want c{c}mesh")), ("quote_is_from_user", ("go{c}O{c}n", "well go {c}o{c}N ok")),
       ("plain_assent", ("gmsh", "y{c}s{c} ple{c}se")), ("names_another_engine", ("gmsh", "use{c}cf{c}mesh{c}")),
       ("user_named_engine", ("gmsh", "use{c}gmsh{c}", "please use{c}gm{c}sh now")),
       ("leaves_it_to_us", ("gmsh", "I don{c}t {c}now{c}your call"))]
ONE = [("engine_chosen_in", ("mesh it w{c}th VMT{c}{c}", True))]


def run(part):
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        for fn, args in TWO + ONE:
            args = [a.replace("{c}", chr(cp)) if isinstance(a, str) else a for a in args]
            kw = {"with_words": args.pop()} if fn == "engine_chosen_in" else {}
            n += 1
            a, b = getattr(P, fn)(*args, **kw), getattr(R, fn)(*args, **kw)
            if a != b:
                bad.append((hex(cp), fn, args, a, b))
    return n, bad


if __name__ == "__main__":
    # every code point, but every 64th of the CJK, Hangul, private-use and unassigned bodies (one rule for all of each)
    body = [(0x3400, 0x4DC0), (0x4E00, 0xA000), (0xAC00, 0xD7A4), (0xE000, 0xF900), (0x17000, 0x18D00), (0x18E00, 0x1AF00), (0x20000, 0x110000)]
    cps = [c for c in range(0x110000) if not any(a <= c < b for a, b in body) or c % 64 == 0]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [cps[i:i + 1000] for i in range(0, len(cps), 1000)]):
            n += k
            bad += b
    print(len(cps), "code points,", n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
