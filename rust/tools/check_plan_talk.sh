#!/usr/bin/env bash
# rust/plan-talk-rs reads what a message at the plan step means and says back what the checklist took. Every code point c is
# put inside and beside the words that decide, and random sentences made of the patterns' own words, with random checklists
# beside them, are read whole. The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/plan-talk-rs/python"]
from meshpipeline.agents.intake import plan_talk as P
import plan_talk_rs as R


def run(part):
    if isinstance(part, str):
        return fuzz(part)
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, *arg in (("reading", f"ok{c}lets{c}go"), ("reading", f"what{c}s the s{c}ze{c}"), ("count_asks", f"{c}5{c}k{c}elements{c} max"),
                         ("kept_line", f"5{c}mm, y{c}+{c}1, 3 l{c}yers"), ("geometry_edit", f"fi{c}l the{c}holes{c}")):
            n += 1
            a, b = getattr(P, fn)(*arg), getattr(R, fn)(*arg)
            if a != b:
                bad.append((hex(cp), fn, arg, a, b))
    return n, bad


def words():
    """The words of the module's own patterns, each spelled one way."""
    import re
    out = set()
    for rx in vars(P).values():
        if isinstance(rx, list) and rx and isinstance(rx[0], re.Pattern):
            rx = re.compile("|".join(p.pattern for p in rx))
        if isinstance(rx, re.Pattern):
            out |= {w for w in re.findall(r"[a-z]{2,}", re.sub(r"\\[a-z]|\(\?[:!=<]+", " ", rx.pattern))}
    return sorted(out) + ["5", "kN", "W", "10", "g", ".", ",", "-", "no", "not", "the", "of", "a", "3-d", "2d", "m/s", "y+", "90°", "can't", "s4r", "c3d8"]


def fuzz(seed):
    import random
    r, ws = random.Random(seed), words() + ["mm", "2", "800k", "1.5", "million", "elements", "?", "on", "bore", "it", "go"] * 4
    few = lambda *a: r.choice(a)
    say = lambda k: " ".join(r.choice(ws) for _ in range(r.randint(1, k)))
    n, bad = 0, []
    for i in range(6000):
        text = say(8)
        piece = lambda: " ".join(text.split()[r.randint(0, 2):r.randint(3, 8)])
        row = lambda: {"size": few("2 mm", "finer", "coarser", ""), "quote": piece(), "parts_text": few("the whole mesh", "the rest", "bore", ""),
                       **few({}, {}, {"picked": True}, {"faces": [{"id": "F1", "label": "F · x"}]}, {"count": {"what": "floor", "typed": "5k"}}, {"which_one": 3, "noun": "hole"}, {"none_of": "rib"})}
        view = {"rows": [row() for _ in range(r.randint(0, 5))], "unsure": [row() for _ in range(few(0, 0, 1, 2))], "flow": few(True, False), "lines": few([], [f'it says "{piece()}"']),
                "asks": [{"field": few("global", "cells:x", "layers"), "quote": piece(), "how": few("set", "dropped", "x"), "what": "a b", "why": few("", "c")} for _ in range(few(0, 0, 1, 3))]}
        calls = [("reading", (text,), {"consent": few("", "approve", "ambiguous"), "asked": few(True, False), "carries": few(True, False, False), "engine": "gmsh"}), ("count_asks", (text, [800000.0]), {}), ("kept_reply", (text,), {}),
                 ("goish", (text,), {}), ("context_statement", (text,), {"analysis": "static"}), ("points_only", (text,), {}), ("reply_for", ({"text": text}, view), {})]
        for fn, arg, kw in calls:
            n += 1
            a, b = getattr(P, fn)(*arg, **kw), getattr(R, fn)(*arg, **kw)
            if repr(a) != repr(b):
                bad.append((fn, str(arg), str(kw), str(a), str(b)))
    return n, bad


if __name__ == "__main__":
    # every code point, but every 16th past the last assigned letters (one rule for all of them)
    cps = [c for c in range(0x110000) if c < 0x32400 or c % 16 == 0]
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, [cps[i:i + 2000] for i in range(0, len(cps), 2000)] + [f"seed {i}" for i in range(20)]):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ", bad[:5])
    sys.exit(1 if bad else 0)
PY
