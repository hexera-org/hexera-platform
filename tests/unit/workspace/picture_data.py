# Responsibility: The record Opus's picture tools are tested on (engineer/ws_tools/pictures, sandbox/picture_jail): one
#   part's builds as the ledger holds them (a fix round, a mesh study, a family), each build's spreads as
#   render/plot_spreads stores them (the contract's spreads.json, with bad elements put into build #1), a stored viewer
#   surface with its worst elements (render/quality_spread's `worst`) and the part's skin (its CAD's sharp edges).
# Boundaries: test data only (no test here). Every number is written once here and read by the tests.
from __future__ import annotations

import base64
import copy
import json
import math
from pathlib import Path

import numpy as np

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "workspace"
SPREADS = json.loads((FIXTURES / "spreads.json").read_text(encoding="utf-8"))


def _b(n, **over):
    row = {"number": n, "id": f"b_{n}", "job_id": f"j{n}", "parent": None, "study_id": None, "round": None,
           "version": None, "status": "passed", "status_words": "Passed", "engine": "gmsh", "started_by": "user",
           "worker_mode": None, "started_at": "2026-12-20T10:00:00Z", "ended_at": "2026-12-20T10:04:00Z",
           "seconds": 240, "facts": {}, "checks": [], "fails": 0, "summary": "", "steps": [], "tries": [],
           "pictures": []}
    row.update(over)
    return row


SHAPE_CHECK = {"name": "Worst shape", "field": "worst_shape", "op": ">=", "limit": 0.1, "value": None,
               "result": "passed", "measure": "scaled_jacobian"}

BUILDS = [
    # the first mesh: 14 elements under the shape floor; #2 is Opus's fix round made from it
    _b(1, status="notes", status_words="Delivered with notes", fails=1,
       facts={"base_size_mm": 4.0, "cells": 6812, "nodes": 1630, "worst_shape": 0.031, "under_floor": 14,
              "size_min_mm": 0.9, "size_median_mm": 4.6},
       checks=[{**SHAPE_CHECK, "value": 0.031, "result": "failed"}]),
    _b(2, parent=1, started_by="opus",
       facts={"base_size_mm": 4.0, "cells": 6785, "nodes": 1622, "worst_shape": 0.15, "under_floor": 0,
              "size_min_mm": 1.1, "size_median_mm": 4.6},
       checks=[{**SHAPE_CHECK, "value": 0.15}]),
    # a mesh study (st_7): the aim is the worst shape, against the cells
    *[_b(n, study_id="st_7", round=r, job_id="", started_by="opus",
         facts={"base_size_mm": bs, "cells": c, "worst_shape": ws}, checks=[{**SHAPE_CHECK, "value": ws}])
      for n, r, bs, c, ws in ((3, 1, 6.0, 2140, 0.12), (4, 1, 4.0, 6785, 0.15), (5, 2, 3.0, 15320, 0.19),
                              (6, 2, 2.0, 50110, 0.21))],
    # a family (fam_2): coarse, medium, fine
    *[_b(n, study_id="fam_2", job_id="", started_by="opus", slot_name=s, study_kind="family",
         facts={"base_size_mm": bs, "cells": c, "worst_shape": ws})
      for n, s, bs, c, ws in ((7, "Coarse", 8.0, 980, 0.11), (8, "Medium", 4.0, 6785, 0.15),
                              (9, "Fine", 2.0, 50110, 0.21))],
    _b(10, status="building", status_words="Building", ended_at=None, seconds=None),
]

STUDY = {"id": "st_7", "kind": "study", "name": "Shape against cells", "aim": {"field": "worst_shape",
                                                                                 "better": "high"},
         "best": {"build": 6, "value": 0.21, "why": "best worst shape under the cell limit"}}


def _with_past(spreads: dict, past: list[int]) -> dict:
    """The spreads with `past` elements in the bars under the shape limit 0.1 (the counted total said too)."""
    s = copy.deepcopy(spreads)
    m = next(m for m in s["measures"] if m["measure"] == "scaled_jacobian")
    low = [{"from": round(0.05 * i, 2), "to": round(0.05 * (i + 1), 2), "count": c, "past": c, "band": "past"}
           for i, c in enumerate(past) if c]
    m["bins"] = low + [{k: v for k, v in b.items() if k != "seen"} for b in m["bins"]]
    m["past"] = sum(past)
    m["n"] += sum(past)
    return s


#: each build's stored spreads, by build number
SPREADS_BY_BUILD = {1: _with_past(SPREADS, [5, 9]), 2: copy.deepcopy(SPREADS)}


def spreads_of(build: dict) -> dict:
    n = int(build["number"])
    if n in SPREADS_BY_BUILD:
        return {"build": n, **SPREADS_BY_BUILD[n]}
    return {"build": n, "default": None, "measures": [], "note": f"Build #{n} has no mesh to plot."}


# ------------------------------------------------------------------------------------------------- the surface
R_MM, H_MM, N_AROUND, N_UP = 10.0, 30.0, 48, 24
#: the two bad places on the tube (mm): one near the middle, one near the bottom rim
BAD = ((0.0, 15.0), (math.pi * 0.8, 4.0))


def _tube() -> tuple[np.ndarray, np.ndarray]:
    """A tube of triangles, its elements squeezed flat at the two bad places (their worst shapes)."""
    th = np.linspace(0, 2 * math.pi, N_AROUND, endpoint=False)
    zs = np.linspace(0, H_MM, N_UP + 1)
    pts = []
    for z in zs:
        for t in th:
            dz = 0.0
            for bt, bz in BAD:
                d = math.hypot((t - bt + math.pi) % (2 * math.pi) - math.pi, (z - bz) / R_MM)
                dz += 0.8 * (H_MM / N_UP) * math.exp(-(d / 0.14) ** 2) * math.cos(N_AROUND * t / 2)
            pts.append((R_MM * math.cos(t), R_MM * math.sin(t), z + dz))
    tris = []
    for j in range(N_UP):
        for i in range(N_AROUND):
            a, b = j * N_AROUND + i, j * N_AROUND + (i + 1) % N_AROUND
            c, d = a + N_AROUND, b + N_AROUND
            tris += [(a, b, d), (a, d, c)]
    return np.asarray(pts, float), np.asarray(tris, int)


def surface() -> dict:
    """The stored viewer surface of build #1: the tube as triangles, the element shape measured with its worst."""
    pts, tris = _tube()
    pos = pts[tris].astype("<f4")
    worst = []
    for k, (bt, bz) in enumerate(BAD):
        for i in range(7):
            t = bt + (i - 3) * 0.03
            worst.append([R_MM * math.cos(t), R_MM * math.sin(t), bz + (i % 3 - 1) * 0.4, round(0.031 + 0.006 * i + 0.02 * k, 4)])
    worst.sort(key=lambda r: r[3])
    return {"kind": "stl", "mesh_units": "mm",
            "patches": [{"name": "Face_1", "type": "wall", "tri_count": len(tris),
                         "positions_b64": base64.b64encode(pos.tobytes()).decode()}],
            "quality_fields": {"metrics": {"scaled_jacobian": {
                "label": "Element shape", "limit": 0.1, "low": True,
                "spread": {"n": 6812, "past": 14, "edges": [0.0, 0.1, 1.0], "counts": [14, 6798],
                           "past_counts": [14, 0], "worst": worst}},
                "size": {"family": "size", "unit": "mm"}}}}


def skin() -> dict:
    """The part's sharp edges (geometry check's skin.json): the tube's two rims, in metres as the check keeps them."""
    th = np.linspace(0, 2 * math.pi, N_AROUND * 2, endpoint=False)
    pts = [(R_MM * math.cos(t) / 1e3, R_MM * math.sin(t) / 1e3, z / 1e3) for z in (0.0, H_MM) for t in th]
    n = len(th)
    lines = []
    for ring in range(2):
        for i in range(n):
            lines += [2, ring * n + i, ring * n + (i + 1) % n]
    return {"kind": "skin", "mesh_units": "m",
            "edges": {"points_b64": base64.b64encode(np.asarray(pts, "<f4").tobytes()).decode(),
                      "lines_b64": base64.b64encode(np.asarray(lines, "<u4").tobytes()).decode(),
                      "count": len(lines) // 3}}
