#!/usr/bin/env bash
# rust/plan-reply-facts-rs tells the plan step's reply writer what happened. Every code point c is put inside and beside
# the words it reads, and random checklists and plans are read whole. The original and the built port must agree on each.
# Seconds; FULL=1 reads every assigned code point and more random texts.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import os
import random
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/plan-reply-facts-rs/python"]
import plan_reply_facts_rs
from meshpipeline.agents.intake import plan_reply_facts as Q

PORT = {Q: plan_reply_facts_rs}


def same(calls):
    n, bad = 0, []
    for mod, fn, arg, kw in calls:
        n, got = n + 1, []
        for m in (mod, PORT[mod]):
            try:
                got.append(repr(getattr(m, fn)(*arg, **kw)))
            except Exception as e:  # noqa: BLE001 - the error is part of the answer
                got.append(f"{type(e).__name__}: {e}")
        if got[0] != got[1]:
            bad.append((mod.__name__[-16:], fn, str(arg)[:500], str(kw), *got))
    return n, bad


def points(part):
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        yield Q, "facts", ({"text": f"finer{c} at the{c}bore"}, {"rows": [{"size": f"{c}2 mm", "quote": f"finer{c} at", "parts_text": f"{c}bore"}]}), {}
        yield Q, "question_facts", (f"what{c}", {"rows": [{"size": f"{c}2 mm", "words": f"{c}a{c}"}]}, {"known": True}), {}


def fuzz(seed):
    r = random.Random(seed)
    few = lambda *a: r.choice(a)
    asked = ["2 mm on the tray", "finer at the bore please", "use at most 800k elements", "remove the small holes", "it is cast aluminium", "5 boundary layers please", "how fine is it?", ""]
    faces = ([], [{"id": "Face_3", "label": "Face 3 · round Ø6 mm"}], [{"id": "Face_3"}, {"id": "Face_4"}])
    row = lambda: {k: few(*v) for k, v in {"size": ("2 mm", "finer", "coarser", "", 5), "quote": asked, "words": (*asked, None), "parts_text": ("the whole mesh", "the rest", "the bore", "the hole (22 mm across), a rib", "", None),
                   "faces": faces, "edges": (True, False), "picked": (True, False), "note": ("n1", "n2", None), "count": ({"what": "ceiling", "typed": "800k", "noun": "elements"}, None, None)}.items() if r.random() < .55}
    unsure = lambda: {**row(), **{k: few(*v) for k, v in {"which_one": (3, 2, 1, None), "noun": ("hole", "notch", None), "none_of": ("hole", "boss", None), "found": ("2 bores", None)}.items() if r.random() < .5}}
    ask = lambda: {"field": few("global", "layers", None), "quote": few(*asked), "how": few("set", "dropped", "not_here", "x"), "what": few("5  boundary layers", "a first layer", None), "why": few("no setting matches", None), "note": few("n1", None)}
    some = lambda make, k: [make() for _ in range(r.randint(0, k))]
    for _ in range(1500):
        note = {"text": few(*asked), "faces": few(*faces), "attachments": few([], [{"kind": "image"}], [{"kind": "pdf"}])}
        view = few(None, *[{"rows": some(row, 4), "unsure": some(unsure, 2), "asks": some(ask, 2), "lines": few([], ["“finer at the bore please” is read"]), "status": few("done", "reading"), "flow": few(True, False)} for _ in range(4)])
        plan = {k: few(*v) for k, v in {"known": (True, False), "why": ("Still measured.", ""), "coarsest_mm": (4.0, 3, 2.34567), "parts_mm": ([1, 2.5], None, None), "finest_mm": (0.5, None), "finest_where": ("the bore", None), "elements": ("about 180,000 elements", None),
                "step": ({"finer": 0.5, "coarser": 2.0}, {})}.items() if r.random() < .7}
        nid = {"note_id": few("", "n1")}
        yield Q, "facts", (note, view), nid
        yield Q, "asked_not_set", (note, view), nid
        yield Q, "question_facts", (note["text"], view, plan), {"faces": note["faces"], "pictures": few(0, 2)}


def run(part):
    return same(fuzz(part) if isinstance(part, str) else points(part))


if __name__ == "__main__":
    # every code point up to `whole`, every `step`th past it (long runs of letters under one rule)
    whole, step, seeds = (0x32400, 16, 40) if os.environ.get("FULL") else (0x3400, 211, 6)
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
