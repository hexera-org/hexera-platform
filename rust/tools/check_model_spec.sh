#!/usr/bin/env bash
# rust/spec-fields-rs, spec-edits-rs and spec-card-rs against their originals over random model specs, chained as the app
# chains them: a spec as a model answers it is cleaned, its brief folded, the user's edits put on top, then drawn as the
# card and the panel (parts, names, places and a run's outcome beside it); every step's answer, its error and what it did
# to its arguments are compared. FULL=1 runs ten times as many. Exit 0 when they agree.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/../.." && pwd)"
cd "$ROOT"
"$ROOT/.venv/bin/python" -I - <<'PY'
import copy
import os
import random
import sys
from multiprocessing import get_context
sys.modules["dotenv"] = None
sys.path[:0] = ["src", *(f"rust/spec-{n}-rs/python" for n in ("fields", "edits", "card", "file"))]
import spec_card_rs
import spec_file_rs
import spec_edits_rs
import spec_fields_rs
from meshpipeline.contracts import spec_card, spec_edits, spec_fields

PARTS, FEATS, FACES = ["Part_1", "Part_2", "Part_3", "Part_10", "6"], ["Feature_7", "Feature_2"], ["Part_1_Face_3", "Part_2_Face_1", "Face_9"]


def said(fn, args, kw):
    args, kw = copy.deepcopy(args), copy.deepcopy(kw)
    try:
        got = fn(*args, **kw)
    except Exception as e:  # noqa: BLE001 - the error is part of the answer
        got = f"{type(e).__name__}: {e}"
    return got, repr((got, args, kw))


def run(seed):
    r = random.Random(seed)
    few = lambda *a: r.choice(a)
    junk = lambda: few(None, "", 0, 5, 2.5, True, [], {}, "x", ["a"], {"k": 1}, -1, "nan", float("nan"))
    odd = [r.random() < .25]  # most specs hold no junk, so the later steps are reached
    may = lambda make, p=.05: junk() if odd[0] and r.random() < p else make()
    some = lambda **k: {n: v() for n, v in k.items() if r.random() < .8}
    many = lambda make, k: [may(make) for _ in range(r.randint(0, k))]
    num = lambda: few(5, 2.5, "3", 1e-3, 10000, 1e-4, 0.0078125, 12.3456789, None, None, 1 / 3)
    word = lambda: few("bolted  flange", "the lugs\nof steel", "", " Über\u00a0Teil", "x" * 130, "Part_2 rim", None)
    material = lambda: few("aluminium", "Al 7075", "6061-T6", "Stainless", "steel", "carbon fibre", "PEEK gf", "", None, None, "metal", "İnox")
    treatment = lambda: few("shell", "Solid", "solid hex", "leave out", "brick", None)
    body = lambda: some(name=lambda: few("", "Base plate", "Part_1", "Body2", "é"), treatment=treatment, thickness_mm=num, material=material, element_order=lambda: few(1, 2, "2", 3, None), size_mm=num)
    join = lambda: some(kind=lambda: few("bolt", "bolt", "bonded", "contact", "glue"), between=lambda: r.sample(PARTS, few(2, 2, 2, 3, 1)), at=lambda: few("holes", "", None, ["a", "b"], "Part_1 rim"), element=lambda: few("cbush", "RBE2", "mpc", None, "weld"), stiffness=lambda: few(None, {"k": 1e6}))
    hold = lambda: some(kind=lambda: few("spc", "fixed", None), at=lambda: few("bolts_of:Feature_7", "central_node_of:Feature_2", "holes_of:Part_1", *FACES, *PARTS, "bolts_of:Part_3"), dofs=lambda: few("123456", "321", None, "x"), via=lambda: few("rbe2", "RBE3", None))
    load = lambda: some(kind=lambda: few("grav", "grav", "force", "Pressure"), g=lambda: few(1.0, 2, None, 0), axes=lambda: few(["x", "y"], "XZ", None), separate_subcases=lambda: few(True, False, None), value=lambda: few(100, "5  kN", None))
    keys = ["modes", "freq_max_hz", "global_size_mm", "wall_elements", "elements_across", "cells_across", "layers", "first_layer_mm"]
    option = lambda: few(5, 20, "12", 2.9, 0, 1e9, None)

    def path():
        return few(f"bodies.{few(*PARTS)}.{few('treatment', 'material', 'thickness_mm', 'size_mm', 'size_mm', 'element_order', 'name')}", f"bodies.{few(*PARTS)}", f"faces.{few(*FACES)}.size_mm", f"faces.{few(*FACES)}",
                   "analysis", "connections", "constraints", "loads", "shell_elements", f"options.{few(*keys)}", "options.global_size_mm", f"{few('connections', 'constraints', 'loads')}.{few(0, 1, 5, 'x')}", f"connections.0.{few('element', 'at')}", f"brief.B{r.randint(1, 5)}", "", "question")

    def value(p):
        if r.random() < .1:
            return junk()
        end = p.rsplit(".", 1)[-1]
        return {"treatment": lambda: few("shell", "solid", "solid_hex", "leave_out", None), "material": material, "element_order": lambda: few(1, 2, None), "analysis": lambda: few(["modal"], ["static", "modal"], "modal", []),
                "connections": lambda: many(join, 2), "constraints": lambda: few([hold()], hold()), "loads": lambda: few([load()], load(), []), "shell_elements": lambda: few("quads", "triangles", None)}.get(end, lambda: num() if "size" in end or "options" in p else few(None, None, {"treatment": "shell"}, "x"))()
    setting = lambda: (lambda p: {"path": p, "value": value(p)})(path())

    def brow():
        kind = few("model", "part", "part", "feature", "face", "general", "x")
        ids = {"part": PARTS, "feature": FEATS, "face": FACES}.get(kind, [])
        row = some(id=lambda: f"B{r.randint(1, 7)}", weight=lambda: few("stressed", "stated", "passing"), source=word, why=lambda: few("", "because"), status=lambda: few("applied", "applied", "next_best", "not_possible", "noted"), set=lambda: many(setting, 3), carried=lambda: few("notes", None))
        return {"about": {"kind": kind, "ids": r.sample(ids, r.randint(0, len(ids))), "name": few("", "the lugs", "the faces you picked")}, "point": few("p", "p", ""), "quote": few("2 mm on the whole part", "3 mm on the bracket", "the rest at 4 mm", "EVERYTHING\u2003but the hub"), **row}
    rows = lambda make, k: lambda: may(lambda: many(make, k))
    spec = lambda: some(analysis=lambda: may(lambda: r.sample(["modal", "Static", "buckling", "frequency response", "random", "thermal"], few(0, 1, 2))), bodies=lambda: may(lambda: {k: may(body) for k in r.sample(PARTS, r.randint(0, 5))}),
                        faces=lambda: may(lambda: {k: may(lambda: some(size_mm=num, role=word)) for k in r.sample(FACES, r.randint(0, 2))}), shell_elements=lambda: few("quads", "Triangles", None, None), connections=rows(join, 4), constraints=rows(hold, 2), loads=rows(load, 2),
                        options=lambda: may(lambda: {k: option() for k in r.sample(keys, r.randint(0, 4))}), said=rows(lambda: some(text=word, applied_as=lambda: few("", "x"), status=lambda: few("applied", "next best", "not_possible"), why=word), 3), question=word,
                        places=lambda: {k: some(name=lambda: few("12 holes", ""), part=lambda: few("Part_1", "Part_9", None), ring=lambda: few(True, False), count=lambda: 12) for k in FEATS}, by=lambda: few("rules", "model", "x"), by_why=word, **({"brief": rows(brow, 6)} if r.random() < .5 else {}))
    parts = lambda: few([], [{"id": b, "name": few("", "Rail", None)} for b in PARTS[:r.randint(0, 5)]] + [{"id": "Feature_7"}] * r.randint(0, 1))
    names = lambda: few(None, {"Part_1": "Rail", "Part_2": "p5 (3)"}, {"1": "Rail", "6": "Block", "Feature_7": "Bolts"})
    n, bad = 0, []

    def both(py, rs, fn, *args, **kw):
        nonlocal n
        n += 1
        (got, a), (_, b) = said(getattr(py, fn), args, kw), said(getattr(rs, fn), args, kw)
        if a != b:
            bad.append((fn, repr((args, kw))[:700], a[:400], b[:400]))
        return got
    F, E, C = (spec_fields, spec_fields_rs), (spec_edits, spec_edits_rs), (spec_card, spec_card_rs)
    D = (spec_card, spec_file_rs)  # what the solver file carries: moved to spec_file.py, re-exported by spec_card
    for _ in range(4000 if os.environ.get("FULL") else 400):
        odd[0] = r.random() < .25
        read = both(*F, "clean", spec(), bodies=few(None, None, PARTS, PARTS[:2]), faces=few(None, FACES[:1]))
        if not isinstance(read, dict):
            continue
        brief = both(*F, "brief_rows", [brow() for _ in range(r.randint(0, 5))])
        both(*E, "latest_whole_size", brief)
        both(*E, "fold", brief)
        edits = [setting() for _ in range(r.randint(0, 4))]
        after = both(*E, "with_edits", read, edits, bodies=few(None, PARTS))
        both(*E, "edits_overtaken", edits, read, after)
        kw = dict(parts=parts(), names=names(), edited=[e["path"] for e in edits], centres=few(None, {"Part_1": [0, 1.5, 2], "Feature_7": [1, 2, 3]}), boxes=few(None, {"Part_1": [[0, 0, 0], [1, 1, 1]]}),
                  outcome=few(None, {"bodies": {"Part_1": {"treatment": "shell", "status": "next_best", "why": "thick"}}}))
        for s in (read, after):
            if isinstance(s, dict):
                both(*C, "requirements", s, **kw)
                both(*C, "view", s, **kw)
                for fn in ("said_anything", "mesh_as", "kept_solid", "left_out", "face_sizes"):
                    both(*C, fn, s)
                for fn in ("builds_model", "treatments"):
                    both(*D, fn, s)
        for p in (path(), path()):
            both(*F, "edit_ok", p, value(p))
            both(*D, "asked_of_file", p, value(p), read)
            both(*E, "set_at", read, p, value(p))
            both(*E, "get_at", read, p)
        say = "; ".join(few("mesh size {} mm", "first {} modes", "up to {} Hz", "{} elements through each wall", "{} elements across the slot", "{} cells across", "{} boundary layers", "first layer {} mm", "{} mm elsewhere", "the whole part at {} mm", "steel").format(few(3, 20, "0.25", 150, 2.5, "٣")) for _ in range(r.randint(1, 3)))
        both(*F, "read_options", few(say, say.upper(), say.replace(" ", "\u00a0")))
        both(*F, "material_of", material())
    return n, bad


if __name__ == "__main__":
    n, bad = 0, []
    with get_context("fork").Pool(3) as pool:
        for k, b in pool.imap_unordered(run, range(30)):
            n, bad = n + k, bad + b
    for b in bad[:6]:
        print("DIFF", *b, sep="\n   ")
    print(n, "calls compared,", len(bad), "differ")
    sys.exit(1 if bad else 0)
PY
