#!/usr/bin/env bash
# rust/build-slots-rs, fea-check-rs and edge-health-rs against their originals over random records of every shape the
# ledger, the plans, the check's facts and a stored Health payload take. Seconds. Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import copy
import random
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/build-slots-rs/python", "rust/fea-check-rs/python", "rust/edge-health-rs/python"]
import build_slots_rs
import edge_health_rs
import fea_check_rs
from meshpipeline.application import build_slots, fea_check
from meshpipeline.cad import edge_health

NAN = float("nan")


def said(fn, args):
    args = copy.deepcopy(args)
    try:
        got = fn(*args)
    except Exception as e:  # noqa: BLE001 - the error is part of the answer
        got = f"{type(e).__name__}: {e}"
    got = sorted(map(repr, got)) if isinstance(got, (set, frozenset)) else got
    return repr((got, args))


def run(seed):
    r = random.Random(seed)
    few = lambda *a: r.choice(a)
    some = lambda make, k: [make() for _ in range(r.randint(0, k))]
    part = lambda **k: {n: v() for n, v in k.items() if r.random() < .8}
    ids = lambda: few("f1", "f2", "s1", "s2", "gone", None, "", 7)
    num = lambda: few(*range(12), "3", 4.0, True, None, 2.9)
    word = lambda: few("coarse", "medium", "fine", "", None, 5, "ünï")
    build = lambda: {"number": few(*range(1, 12), "3", 4.0), **part(study_id=ids, round=lambda: few(1, 2, 3, None, "2", 2.5), slot=lambda: None, why=lambda: few(None, "x"))}
    study = lambda: {"id": ids(), **part(kind=lambda: few("family", "family", "study", "", None, 3), rounds=lambda: few(None, some(lambda: part(n=num, why=word), 4)))}
    plan = lambda: some(lambda: part(role=word, build=num, earlier=lambda: few(None, [], some(num, 3))), 4)
    code = lambda: few(*edge_health.SPOT_WORDS, "flat", "open_shell", "open_boundary", "non_manifold_edges", None, "", 5)
    reason = lambda: few(part(code=code, severity=lambda: few("error", "warning", "", None, 1)), None, 5, "x")
    facts = lambda: few(None, {}, *[part(solids=lambda: few(0, 1, 2, 9, None, "3", "x", 2.9, NAN, True, [1]), source_format=lambda: few("step", "STEP", "igs", "3dm", "stl", "", None, 3, "ſtep"),
                                         validity=lambda: few(None, {}, *[part(kind=lambda: few("brep", "triangles", "unchecked", "check_failed", None), clean=lambda: few(True, False, None, 0), reasons=lambda: few(None, some(reason, 5))) for _ in range(6)])) for _ in range(8)])
    spot = lambda: few(part(code=code, words=lambda: few(*edge_health.SPOT_WORDS.values(), "x", None, 5)), None, "x", 5, [1])
    counts = lambda: part(open=lambda: few(0, 1, 2, 20437, -1234, None, "7", 2.9), branching=lambda: few(0, 1, 5), loose_faces=lambda: few(0, 1, 10 ** 22), check_spots=lambda: few(0, 1, 3))
    payload = lambda: part(spots=lambda: few(some(spot, 6), some(spot, 6), None, "ab", {}), counts=lambda: few(counts(), counts(), None, [], 5), edges=lambda: {"n": 1})
    slotted = lambda: {**build(), **part(study_kind=lambda: few("family", "family", "study", None), slot=lambda: few(0, 1, 2, None, 3.0), slot_name=lambda: few("coarse", "medium", "", None, "ß", 5))} | {"try": few(1, 2, 3, None, "2", 0)}
    names = lambda: build_slots.picker_names([b for b in some(slotted, 7) if not isinstance(b["number"], str)])
    n, bad = 0, []
    for _ in range(6000):
        f, p = facts(), payload()
        for py, rs, fn, args in ((build_slots, build_slots_rs, "picker_names", (some(slotted, 8), some(study, 3))), (build_slots, build_slots_rs, "said", (names(), num())),
                                 (build_slots, build_slots_rs, "this_build", (few("build #4", "Build #12, rebuild #3", "build #٣a", None, "a build #7²"),)),
                                 (build_slots, build_slots_rs, "place", (some(build, 7), some(study, 4), {i: plan() for i in r.sample(["f1", "f2", "s1", "7"], r.randint(0, 3))})),
                                 *((fea_check, fea_check_rs, fn, (f,)) for fn in ("body_count", "has_solid", "assembly_codes", "problem_codes")),
                                 (edge_health, edge_health_rs, "without_codes", (p, [c for c in some(code, 3) if isinstance(c, str)])), (edge_health, edge_health_rs, "counts_of", (p,)), (edge_health, edge_health_rs, "words", (counts(),))):
            n += 1
            a, b = said(getattr(py, fn), args), said(getattr(rs, fn), args)
            if a != b:
                bad.append((fn, str(args)[:500], a[:300], b[:300]))
    return n, bad


if __name__ == "__main__":
    n, bad = 0, []
    with get_context("fork").Pool(2) as pool:
        for k, b in pool.imap_unordered(run, range(12)):
            n += k
            bad += b
    print(n, "calls compared,", len(bad), "differ")
    for b in bad[:6]:
        print(b)
    sys.exit(1 if bad else 0)
PY
