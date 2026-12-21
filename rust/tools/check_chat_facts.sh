#!/usr/bin/env bash
# rust/chat-facts-rs holds a chat reply to the facts the application measured. Every code point c is put inside and
# beside the numbers, units and sentence ends its patterns read, and random replies made of those words are held against
# random states. The original and the built port must agree on each.
# Under a minute; FULL=1 reads every assigned code point and more random replies.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import os
import random
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/chat-facts-rs/python"]
import chat_facts_rs as R
from meshpipeline.agents.intake import chat_facts as P

DONE = {"previous_run": {"cells": 3660268, "purpose": "cfd_external"}}
FEA = {"previous_run": {"cells": "84000", "purpose": "structural"}, "messages": [{"role": "user", "content": "the file is in inches"}]}


def said(m, fn, arg):
    try:
        return repr(getattr(m, fn)(*arg))
    except Exception as e:  # noqa: BLE001 - the error is part of the answer
        return f"{type(e).__name__}: {e}"


def same(calls):
    n, bad = 0, []
    for fn, *arg in calls:
        n += 1
        a, b = said(P, fn, arg), said(R, fn, arg)
        if a != b:
            bad.append((fn, str(arg)[:400], a, b))
    return n, bad


def points(part):
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for text in (f"It has 1{c}200{c}000 cells{c}. Next{c}one.", f"About 10{c}-{c}30 mill{c}on tet{c}cells. 5 k{c} more, 2{c}M",
                     f"3{c} elements. 40{c}00 **{c}cells", f"The f{c}les are in{c}mm{c}. Fine.{c}Then", f"{c}The mesh is {c}in inches in{c}m{c}",
                     f"{c}- 5000 cells\n{c}\n\n\nSo{c}:{c}\n1{c}. ok"):
            yield "held_data", text, DONE
        yield "held_data", f"{c}90000 elements{c}", FEA
        yield "delivered_count", {"previous_run": {"cells": f"{c}4{c}"}}
        yield "delivered_count", {"previous_run": {"cells": f"1{c}000"}}
        yield "counted_as", {"purpose": f"structural{c}"}
        yield "asks_about_last_run", DONE, f"h{c}w big is it{c}?{c}"


def fuzz(seed):
    r = random.Random(seed)
    few = lambda *a: r.choice(a)
    words = ["cells", "elements", "tets", "hexes", "polyhedra", "3.7", "3,660,268", "10-30", "10 to 30", "million", "M", "k", "2", "**", "100,000", "1 200 000", "quadratic", "(tetrahedral)", "The", "mesh", "files", "are", "in", "mm",
             "metres", "m", "inches", "written in", "stays in", "centimeters", "deck", ".inp", ".", "!", "?", ":", "\n", "\n\n", "- ", "* ", "1. ", "• ", "It", "(So", "about", "–", "—", "to", ",", "4 thousand", "0.5 mil", "50k", "50k/", "OpenFOAM", "\"A"]
    state = lambda: {k: few(*v) for k, v in {
        "previous_run": (None, {}, {"cells": 3660268}, {"cells": "3700000", "purpose": "structural"}, {"cells": 84000.9, "purpose": "cfd_internal"}, {"cells": -4}, {"cells": "x"}, {"cells": None}, {"cells": [1]}, {"cells": True}),
        "purpose": ("structural", "cfd_external", "", None, 5), "messages": (None, [], [{"role": "user", "content": "the file is in inches"}], [{"role": "user", "content": "structural analysis please, units are mm"}], [{"role": "assistant", "content": "in cm?"}]),
        "user_notes": (None, [], [{"id": "n1", "text": "finer at the bolt holes", "faces": [{"id": "Face_3", "label": "Face 3"}]}], [{"id": "n2", "text": "keep the fillets"}, {"id": "n3", "text": "2 mm here", "attachments": [{"kind": "image"}]}])}.items() if r.random() < .7}
    for _ in range(3000):
        s = state()
        yield "held_data", few(" ", "", " ").join(r.choice(words) for _ in range(r.randint(0, 24))), s
        yield "held_data", " ".join(r.choice(words) for _ in range(r.randint(1, 40))), s
        for fn in ("counted_as", "delivered_count", "size_fact", "units_fact", "facts_block"):
            yield fn, s
        yield "asks_about_last_run", s, few("how did it go?", "make it finer", "is it done", "what about the holes", "", "run it again?")


def run(part):
    return same(fuzz(part) if isinstance(part, str) else points(part))


if __name__ == "__main__":
    # every code point up to `whole`, every `step`th past it (long runs of letters under one rule)
    whole, step, seeds = (0x32400, 16, 40) if os.environ.get("FULL") else (0x3400, 211, 8)
    cps = [c for c in range(0x110000) if c < whole or c % step == 0]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [f"seed {i}" for i in range(seeds)] + [cps[i:i + 1000] for i in range(0, len(cps), 1000)]):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ")
    for b in bad[:6]:
        print(b)
    sys.exit(1 if bad else 0)
PY
