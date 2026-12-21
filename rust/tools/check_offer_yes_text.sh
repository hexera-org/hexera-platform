#!/usr/bin/env bash
# rust/offer-yes-rs finds an offer's words with IGNORECASE patterns and reads the answer's number after
# `str.casefold()`. Every code point c is put where one of those rules decides: beside and inside "coarse", a kind's
# name, "size around" (`str.lower()`), and beside a digit. The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/offer-yes-rs/python"]
from meshpipeline.agents.intake import offer_yes as P
import offer_yes_rs as R
OFFERS = [{"kind": "hole"}, {"kind": "relief"}]


def run(part):
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, args in (("worth_asking", (f"{c}coar{c}e{c} hole{c}", "", OFFERS)), ("worth_asking", (f"use{c}the coarser rel{c}ef", "", OFFERS)),
                         ("worth_asking", ("ok", f"the {c}ize around", OFFERS)), ("worth_asking", (c, "size around", OFFERS)),
                         ("pick", (f"2{c}", OFFERS)), ("pick", (c, OFFERS))):
            n += 1
            a, b = getattr(P, fn)(*args), getattr(R, fn)(*args)
            if a != b:
                bad.append((hex(cp), fn, args[:2], a, b))
    return n, bad


if __name__ == "__main__":
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [range(i, min(i + 0x2000, 0x110000)) for i in range(0, 0x110000, 0x2000)]):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
