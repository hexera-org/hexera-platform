#!/usr/bin/env bash
# rust/purpose-map-rs sends a job to CFD, FEA or electronics cooling by the user's words, and reads shell or solid from
# them. Every code point c is put inside and beside the words that decide, and 200000 random sentences and conversations
# made of the patterns' own words are read whole. The original and the built port must agree on each.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/purpose-map-rs/python", "rust/mesh-as-table-rs/python"]
from meshpipeline.application import purpose_map as P
import mesh_as_table_rs
import purpose_map_rs


class R:
    """purpose_map's Rust side: the shell/solid table moved to mesh-as-table-rs (purpose_map re-exports it)."""
    def __getattr__(self, fn):
        return getattr(mesh_as_table_rs if hasattr(mesh_as_table_rs, fn) else purpose_map_rs, fn)


R = R()


def run(part):
    if isinstance(part, str):
        return fuzz(part)
    n, bad = 0, []
    for cp in part:
        if 0xD800 <= cp < 0xE000:
            continue
        c = chr(cp)
        for fn, *arg in (("read_purpose_data", f"5{c}k{c}n of {c}tress{c} in p{c}pe{c}bend"), ("read_purpose_data", f"90{c}bend, {c}cool{c}it"),
                         ("mesh_as_of_data", f"mid{c}surface{c} {c}hex{c}core"), ("mesh_as_of_data", f"{c}he{c}l ke{c}p thick{c}solid{c}")):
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
        if isinstance(rx, re.Pattern):
            out |= {w for w in re.findall(r"[a-z]{2,}", re.sub(r"\\[a-z]|\(\?[:!=<]+", " ", rx.pattern))}
    return sorted(out) + ["5", "kN", "W", "10", "g", ".", ",", "-", "no", "not", "the", "of", "a", "3-d", "2d", "m/s", "y+", "90°", "can't", "s4r", "c3d8"]


def fuzz(seed):
    import random
    r, ws = random.Random(seed), words()
    n, bad = 0, []
    for i in range(10000):
        say = lambda: " ".join(r.choice(ws) for _ in range(r.randint(1, 8)))
        text = say()
        calls = [("read_purpose_data", text), ("mesh_as_of_data", text), ("named_analysis_data", text), ("solid_is_kept", text)]
        if i % 5 == 0:
            ours = [P.THERMAL_QUESTION, P.DOMAIN_QUESTION, "Ok"]
            calls.append(("reading_for_data", [{"role": who, "content": r.choice(ours) if who == "assistant" else say(), **({"analysis_set": "cfd"} if r.random() < .05 else {})}
                                               for who in (r.choice(("user", "assistant")) for _ in range(r.randint(1, 5)))]))
        for fn, arg in calls:
            n += 1
            a, b = getattr(P, fn)(arg), getattr(R, fn)(arg)
            if repr(a) != repr(b):
                bad.append((fn, str(arg), str(a), str(b)))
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
