#!/usr/bin/env bash
# rust/view-shape-rs and rust/spread-records-rs against their originals over random stored payloads: patches and parts of
# every role, measures with and without their spreads, and per-face arrays of every size a mesh writes (values on a bar's
# edge, past any use, not measured). About a minute. Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import base64
import copy
import logging
import random
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", "rust/view-shape-rs/python", "rust/spread-records-rs/python"]
import numpy as np
import spread_records_rs
import view_shape_rs
from meshpipeline.render import spread_records, view_shape

logging.disable(logging.CRITICAL)
NAN = float("nan")


def said(fn, args):
    args = copy.deepcopy(args)
    try:
        got = fn(*args)
    except Exception as e:  # noqa: BLE001 - the error is part of the answer
        got = f"{type(e).__name__}: {e}"
    return repr((got, args))


def run(seed):
    r, g = random.Random(seed), np.random.default_rng(seed)
    few = lambda *a: r.choice(a)
    some = lambda make, k: [make() for _ in range(r.randint(0, k))]
    part = lambda **k: {n: v() for n, v in k.items() if r.random() < .8}
    names = lambda: few("a", "b", "inlet", "Ground", " slip", "outlet 2", "ünï", "SYMMETRY\u00a0", "", None, 5, 2.5)
    role = lambda: few("wall", " Wall", "inlet", "OUTLET", "opening", "air inlet", "farfield", "patch", "", None, 3, "İnlet")
    patch = lambda: part(name=names, type=role, encloses_domain=lambda: few(None, False, False, True, 0), n=lambda: 1)
    keys = [*spread_records.MEASURES, "edge_grading", "my measure"]
    key = lambda: r.choice(keys)

    def arr(k):
        n = few(0, 1, 2, 7, 50, 400, 1500)
        if k == "layers":
            v = g.integers(0, few(2, 9, 70), n).astype(float) - few(0, 0, 0, 3)
        elif r.random() < .3:  # values that lie on the shared edges, stored in 32 bits
            v = 10.0 ** (g.integers(-60, 80, n) / few(5, 10, 20, 40))
        else:
            v = few(1e-9, 1e-3, .1, 1, 50) * 10.0 ** (g.random(n) * few(.001, .2, 1, 3, 6, 9))
        for _ in range(few(0, 0, 1, 4)):
            if n:
                v[g.integers(0, n)] = few(NAN, float("inf"), -float("inf"), -1.0, 0.0, -0.0, 5e6, 1e30, 1e-30)
        return base64.b64encode(v.astype("<f4").tobytes()).decode()
    count = lambda: few(0, 0, 1, 7, 10 ** 12, "5", 2.9)

    def spread():
        n = r.randint(0, 6)
        e = sorted(r.uniform(-1, 90) for _ in range(n + few(1, 1, 1, 1, 1, 1, 2)))
        if r.random() < .4:
            e.reverse()
        return {"edges": e, "counts": [count() for _ in range(n)],
                **part(past_counts=lambda: few([count() for _ in range(n)], None, []), n=lambda: few(None, 0, 40, "7"), past=lambda: few(None, 0, 4),
                       open_top=lambda: few(True, False), noun=lambda: few("cell", "", None), measured_on=lambda: few("skin", None))}
    metric = lambda: few(part(spread=lambda: few(spread(), spread(), spread(), None), limit=lambda: few(None, 4, 0.1, 65.0, True, "x", NAN), low=lambda: few(True, False),
                              family=lambda: few("size", None)), {}, *([None, 5] if r.random() < .1 else []))

    def record():
        n = r.randint(1, 8)
        return {"noun": "cell", "where": few("whole", "wall"), "n": count(), "past": count(), "limit": few(None, 4.0, 65), "low": False, "scale": few("log", "linear"),
                "edges": sorted(r.uniform(0, 9) for _ in range(n + few(1, 1, 1, 1, 1, 1, 1, 0))), "counts": [count() for _ in range(n)],
                "past_counts": [count() for _ in range(n)], "held_low": few(True, False), "held_high": few(True, False), **part(seen_counts=lambda: few(None, [count() for _ in range(n)]))}
    stored = ("size", "first_layer_mm", "layers", "y_plus_est")
    fields = lambda: part(metrics=lambda: {key(): metric() for _ in range(r.randint(0, 6))} | ({"non_ortho": metric()} if r.random() < .5 else {}),
                          workspace_metrics=lambda: few({k: metric() for k in r.sample(stored, 2)}, None),
                          spreads=lambda: few(None, {}, {}, {key(): record() for _ in range(r.randint(0, 6))}),
                          thinned=lambda: few(None, None, None, None, True),
                          patches=lambda: {f"p{i}": {f"{k}_b64": arr(k) for k in r.sample(stored, r.randint(0, 4))} | {f"{key()}_b64": few("", "AAAA")} for i in range(r.randint(0, 4))})
    group = lambda: part(kind=lambda: few("region", "named_faces", "group", "solid", None), label=lambda: few("Air", " ", None, 5), name=names,
                         patches=lambda: few(some(names, 4), None), metadata=lambda: few(None, {}, {"name": "m", "patches": some(names, 3)}, 5))
    surface = lambda: part(patches=lambda: some(patch, 8), parts=lambda: some(group, 5), quality_fields=lambda: few(fields(), fields(), fields(), None),
                           mesh_units=lambda: few("m", "mm", "in", None, "", " CM"), regions=lambda: few([], [{"name": "x"}])) if r.random() < .95 else few({}, None)
    n, bad, bars = 0, [], 0
    for _ in range(12000):
        s = surface()
        for py, rs, fn in ((view_shape, view_shape_rs, "for_workspace"), (view_shape, view_shape_rs, "regions_of"), (view_shape, view_shape_rs, "with_regions"),
                           (spread_records, spread_records_rs, "spreads_of")):
            if s is None and fn in ("for_workspace", "with_regions"):
                continue
            n += 1
            a, b = said(getattr(py, fn), (s,)), said(getattr(rs, fn), (s,))
            bars += fn == "spreads_of" and "'scale': 'log'" in a
            if a != b:
                bad.append((fn, str(s)[:500], a[:400], b[:400]))
    return n, bad, bars


with get_context("fork").Pool(3) as pool:
    got = pool.map(run, range(12))
bad = [b for _, more, _ in got for b in more]
for b in bad[:6]:
    print("DIFF", *b, sep="\n   ")
print(f"{sum(n for n, *_ in got)} calls, {len(bad)} differ ({sum(k for *_, k in got)} answers with counted lengths)")
sys.exit(1 if bad else 0)
PY
