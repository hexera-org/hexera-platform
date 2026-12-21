#!/usr/bin/env bash
# rust/plan-go-rs decides whether a message at the plan step starts the mesh. Random sentences made of the plan step's own
# words are read before the model is asked and after each answer it can give, and every code point is put in its answer and in
# the prompt. The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/plan-go-rs/python"]
from meshpipeline.agents.intake import plan_go as P
from meshpipeline.agents.intake import plan_talk as T
import plan_go_rs as R


def run(part):
    if isinstance(part, str):
        return fuzz(part)
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, *arg in (("label_of", f"{c}go{c}"), ("label_of", f"cha{c}"), ("messages_for", c + "a", "b" + c, [{"role": c, "content": c}])):
            n += 1
            a, b = getattr(P, fn)(*arg), getattr(R, fn)(*arg)
            if a != b:
                bad.append((hex(cp), fn, arg, a, b))
    return n, bad


def words():
    """The words of the module's own patterns, each spelled one way."""
    import re
    out = set()
    for rx in vars(T).values():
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
    for i in range(3000):
        text = say(8)
        piece = lambda: " ".join(text.split()[r.randint(0, 2):r.randint(3, 8)])
        kw = {"consent": few("", "approve", "ambiguous"), "asked": few(True, False), "carries": few(True, False, False, False), "engine": "gmsh", "last_line": few("", "Which size?")}
        calls = [("decided_data", (text,), {**kw, "analysis": few("", "static")}), ("asks_advice", (text,), {})]
        calls += [("settled_data", (text, "raw", label), kw) for label in (*P.LABELS, "")]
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
