#!/usr/bin/env bash
# rust/flow-kind-rs reads the flow from the user's words with `\w`, `\s`, `\b`, IGNORECASE and `str.lower` as Python has
# them, and weighs it against the check's facts. Every code point c is put inside and beside the words that decide, and
# 400000 random sentences and fact sheets are read whole. The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/flow-kind-rs/python"]
from meshpipeline.application import flow_kind as P
import flow_kind_rs as R


def run(part):
    if isinstance(part, str):
        return fuzz(part)
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, *arg in (("words_reading_data", f"flow{c}through{c}it"), ("words_reading_data", f"internal{c}aero{c}x and w{c}ngs"),
                         ("words_reading_data", f"air {c} over the {c}car{c}"), ("answer_reading_data", f"{c}around{c}it{c}"),
                         ("answer_reading_data", f"in{c}ide{c}!"), ("words_reading_data", f"goes in {c}\u03a3{c} out, aort{c}\u03a3")):
            n += 1
            a, b = getattr(P, fn)(*arg), getattr(R, fn)(*arg)
            if a != b:
                bad.append((hex(cp), fn, arg, a, b))
    return n, bad


WORDS = """flow flows flowing is goes through inside within into and out of the this it its fluid air water gas hot blood internal
external aero aerodynamics cfd around round over past outside drag lift station down wind tunnel far field free stream wake not no never
isn't an pipe pipes ducts manifold valve nozzle in tank room car cars wing building ship hull turbine blade volume domain itself pressure
drop loss combustion engine . ! , -""".split()


def fuzz(seed):
    import random
    r = random.Random(seed)
    few = lambda *a: r.choice(a)
    n, bad = 0, []
    for _ in range(20000):
        text = " ".join(r.choice(WORDS) for _ in range(r.randint(1, 9)))
        port = lambda: {"role": few("inlet", "outlet"), "normal": [few(-1, 0, 1.0) for _ in range(3)], "diameter_mm": few(0, 10, 19.5, None),
                        "centroid_mm": [round(r.uniform(-9, 99), 3) for _ in range(3)], "area_mm2": few(0, 78.5, 300), "width_mm": few(None, 16.0)}
        facts = {"flow_scout": few("internal", "external", ""), "input_kind_scout": few("fluid-domain", "body-surface", "solid-body"),
                 "body_kind": few("single_solid", "single_solid", "surface", "scene", "pipe_wall", "bar", ""), "size_mm": [round(r.uniform(0, 100), 2) for _ in range(3)],
                 "openings": [port() for _ in range(few(0, 1, 2, 2, 3))], "solids": few(1, 2), "confidence": {"input_kind": round(r.random(), 3)},
                 "inside": few({}, None, {"mapped": True, "has_inside": few(True, False), "mouths_per_passage": [few(1, 2, 3)], "enclosed_mm3": few(0, 50.5, 9e5)})}
        seen = few(None, {"input_kind": few("", "body-surface", "solid-body"), "flow": few("internal", "external", ""), "confidence": round(r.random(), 3), "part": few("", "a pipe")})
        for fn, arg, kw in (("words_reading_data", (text,), {}), ("decide", (facts,), {"words": few("", "", text), "vision": seen}),
                            ("answer", ({"kind": "undecided"}, facts, text), {})):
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
