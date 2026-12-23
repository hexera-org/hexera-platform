# Responsibility: Write a small finished flow mesh of hexahedra as an OpenFOAM case, round a body or inside a channel, for the
#   tests of the section view and its stored inside.
# Boundaries: a tensor grid with a block of cells left out for the body; no product code is used to make it.
from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import numpy as np

_HEAD = "FoamFile\n{{\n    version     2.0;\n    format      ascii;\n    class       {cls};\n    object      {obj};\n}}\n\n"


def _foam(d: Path, name: str, cls: str, rows: Sequence[str]) -> None:
    (d / name).write_text(_HEAD.format(cls=cls, obj=name) + f"{len(rows)}\n(\n" + "\n".join(rows) + "\n)\n")


def write_flow_grid(ws: Path, xs, ys, zs, *, body: tuple | None = None, shake: float = 0.0, seed: int = 0) -> dict:
    """The case in `ws` of the cells between the grid lines `xs`, `ys`, `zs` (m). `body`: ((i0, i1), (j0, j1), (k0, k1)), the
    cells left out for it: its sides are the wall "body", the outside "farfield". Without one the flow goes in at the first
    x ("inlet"), out at the last ("outlet"), between walls ("wall"). `shake` moves the points between the boundaries by up
    to that share of the smallest cell. Returns {"points", "faces", "owner", "neighbour", "patches": {name: (start, n)}}."""
    n = (len(xs) - 1, len(ys) - 1, len(zs) - 1)
    there = np.ones(n, dtype=bool)
    if body is not None:
        there[tuple(slice(a, b) for a, b in body)] = False
    cell = np.full(n, -1)
    order = np.argwhere(there.transpose(2, 1, 0))[:, ::-1]                   # x fastest
    cell[tuple(order.T)] = np.arange(len(order))
    P = np.stack(np.meshgrid(xs, ys, zs, indexing="ij"), axis=-1).reshape(-1, 3).astype(float)

    def point(i, j, k) -> int:
        return int((i * (n[1] + 1) + j) * (n[2] + 1) + k)
    corners = {0: ((0, 0, 0), (0, 1, 0), (0, 1, 1), (0, 0, 1)), 1: ((0, 0, 0), (0, 0, 1), (1, 0, 1), (1, 0, 0)),
               2: ((0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0))}
    inner, outer = [], {}
    for axis in range(3):
        for at in np.ndindex(*(n[a] + (a == axis) for a in range(3))):
            low = tuple(v - (a == axis) for a, v in enumerate(at))
            a = cell[low] if at[axis] > 0 else -1
            b = cell[at] if at[axis] < n[axis] else -1
            face = [point(*(v + d for v, d in zip(at, c, strict=True))) for c in corners[axis]]   # its normal goes up the axis
            if a >= 0 and b >= 0:
                inner.append((min(a, b), max(a, b), face if a < b else face[::-1]))
            elif a >= 0 or b >= 0:
                edge = at[axis] in (0, n[axis])
                name = ("farfield" if edge else "body") if body is not None else \
                    "inlet" if axis == 0 and at[0] == 0 else "outlet" if axis == 0 else "wall"
                outer.setdefault(name, []).append((max(a, b), face if a >= 0 else face[::-1]))
    inner.sort(key=lambda f: f[:2])
    kinds = {"farfield": "patch", "body": "wall", "inlet": "patch", "outlet": "patch", "wall": "wall"}
    faces, owner = [f for _a, _b, f in inner], [a for a, _b, _f in inner]
    patches = {}
    for name in sorted(outer):
        patches[name] = (len(faces), len(outer[name]))
        faces += [f for _c, f in outer[name]]
        owner += [c for c, _f in outer[name]]
    if shake:
        free = np.setdiff1d(np.arange(len(P)), np.unique([v for f in faces[len(inner):] for v in f]))
        P[free] += np.random.default_rng(seed).uniform(-1, 1, (len(free), 3)) * shake * min(np.diff(v).min() for v in (xs, ys, zs))
    pm = Path(ws) / "constant" / "polyMesh"
    pm.mkdir(parents=True, exist_ok=True)
    _foam(pm, "points", "vectorField", [f"({x:.12g} {y:.12g} {z:.12g})" for x, y, z in P])
    _foam(pm, "faces", "faceList", [f"4({' '.join(map(str, f))})" for f in faces])
    _foam(pm, "owner", "labelList", [str(c) for c in owner])
    _foam(pm, "neighbour", "labelList", [str(b) for _a, b, _f in inner])
    _foam(pm, "boundary", "polyBoundaryMesh", [
        f"    {name}\n    {{\n        type {kinds[name]};\n        nFaces {k};\n        startFace {s};\n    }}"
        for name, (s, k) in patches.items()])
    return {"points": P, "faces": np.array(faces), "owner": np.array(owner), "neighbour": np.array([b for _a, b, _f in inner]),
            "patches": patches, "cells": len(order)}


def layered(size: float, first: float, layers: int, core: int, growth: float = 1.3) -> np.ndarray:
    """Grid lines from 0 to `size` with `layers` growing cells on each end and `core` even ones between."""
    row = np.cumsum(first * growth ** np.arange(layers))
    return np.concatenate([[0.0], row, np.linspace(row[-1], size - row[-1], core + 1)[1:], size - row[::-1][1:], [size]])


__all__ = ["layered", "write_flow_grid"]
