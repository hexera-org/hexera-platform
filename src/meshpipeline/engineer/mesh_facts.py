# Responsibility: The measured element size of a built mesh anywhere the engineer or the checker asks: on a part, face or edge, inside a region, or at points; with the mesh's counts, kinds and quality.
# Boundaries: reads what a route's build wrote (mesh_facts.json + .npz); measures, never judges.
# Collaborates with: engineer/gmsh_facts.py (writes them), engineer/tools.py, engineer/acceptance.py.
from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer.asked_places import Pool, measured
from meshpipeline.engines.cell_size import spread
from meshpipeline.engines.region_size import outside

#: how much of the mesh an element is, from its size alone (a build measured before each was kept)
_POWER = {"volume": 3, "surface": 2, "line": 1}


class MeshFacts:
    def __init__(self, facts: str | Path | dict[str, Any], arrays: Any = None):
        """`facts`: a build's facts file (its arrays beside it, or `arrays`), or a build's own facts and arrays before
        they are written."""
        self.path = Path() if isinstance(facts, dict) else Path(facts)
        self.facts: dict[str, Any] = facts if isinstance(facts, dict) else json.loads(self.path.read_text(encoding="utf-8"))
        a = arrays if isinstance(arrays, dict) else np.load(Path(arrays) if arrays else self.path.with_suffix(".npz"))
        self.C, self.H, self.O = a["C"], a["H"], a["O"]
        self.MX = a["MX"] if "MX" in a else np.zeros((0, 3))
        self.MT = a["MT"] if "MT" in a else np.zeros((0, 3), dtype=np.int64)
        self.MF = a["MF"] if "MF" in a else np.zeros(0, dtype=np.int64)
        self.wall = "cfd" in self.facts          # a flow mesh: C, H, O are its wall's faces, O the CAD face of each
        self._pools = self._read(a)
        # the hex core wall's own rules (engines/bodyfit/size_rules): places, the size wanted there, the rule
        self.rules = (a["RC"], a["RW"], a["RI"]) if "RC" in a else None

    # -- the elements of a place (engineer/asked_places) ---------------------------------------------------------
    def _read(self, a) -> dict[str, Pool]:
        def pool(kind: str, c: str, h: str, w: str, o: str) -> Pool:
            H = np.asarray(a[h], float)
            return Pool(kind, a[c], H, a[w] if w in a else H ** _POWER[kind], a[o] if o in a else np.zeros(len(H), int))
        if self.wall:
            got = {"surface": pool("surface", "C", "H", "W", "O")}
            # (its cells: engineer/fluid_cells. A build measured before 22 Dec kept no volumes: the cube of each cell's, no size)
            if "VW" in a and len(a["VC"]):
                got["volume"] = pool("volume", "VC", "VH", "VW", "")
        else:
            got = {"volume": pool("volume", "C", "H", "W", "O")}
            if "SC" in a:
                got["surface"] = pool("surface", "SC", "SH", "SW", "SO")
            elif len(self.MT):
                p = self.MX[self.MT]
                got["surface"] = Pool("surface", p.mean(axis=1), np.linalg.norm(p - np.roll(p, 1, axis=1), axis=2).mean(axis=1),
                                      np.linalg.norm(np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]), axis=1), self.MF)
        if "LC" in a:
            got["line"] = pool("line", "LC", "LH", "LW", "LO")
        return got

    def _middle(self) -> dict[str, float]:
        body = self._pools["surface" if self.wall else "volume"]
        return {"middle": float(f"{body.middle():.4g}")} if len(body.H) and body.W.sum() > 0 else {}

    def _faces_in(self, parts: set[str]) -> list[int]:
        """The CAD faces of these parts."""
        its = self.facts.get("part_faces") or {}
        return [int(str(f)[1:]) for p in parts for f in its.get(p) or []]

    def pools(self, ref: Any, but: Sequence[str] = ()) -> list[tuple[Pool, np.ndarray]]:
        """The elements of one place: a part's or a region's volume, a face's surface, an edge's line; on a flow mesh the
        wall of a part, "wall" all of it, "fluid" its cells, and the cells of a region."""
        body = self._pools["surface" if self.wall else "volume"]
        if isinstance(ref, dict):
            air = self._pools.get("volume") or body
            return [(air, inside_region(ref, air.C))]
        s = str(ref)
        if s == "fluid" and self.wall:
            air = self._pools.get("volume")
            return [(air, np.ones(len(air.H), bool))] if air is not None else []
        if s == "all" or (s == "wall" and self.wall):
            on = np.ones(len(body.H), bool)
            return [(body, on & ~self.is_of(body, {str(p) for p in but}) if but else on)]
        kind = {"P": body.kind, "F": "surface", "E": "line"}.get(s[:1])
        its = self._pools.get(kind or "")
        return [] if its is None else [(its, self.is_of(its, {s}))]

    def is_of(self, pool: Pool, names: set[str]) -> np.ndarray:
        """Which elements are of these parts, faces or edges themselves."""
        own = {"volume": "P", "surface": "F", "line": "E"}[pool.kind]
        tags = [int(n[1:]) for n in names if n[:1] == own and n[1:].isdigit()] if not (self.wall and own == "P") else []
        if own == "F":
            tags += self._faces_in({n for n in names if n[:1] == "P"})
        return np.isin(pool.O, tags)

    def in_parts(self, pool: Pool, parts: set[str]) -> np.ndarray:
        return self.is_of(pool, parts) if pool.kind != "line" else np.ones(len(pool.H), bool)

    def points_of(self, names: set[str], pool: Pool) -> np.ndarray:
        """Points on these faces and edges, close enough to tell how far an element is from them (a part's are its own
        elements: nothing is near it but the faces it shares, which the ask names)."""
        faces = [int(n[1:]) for n in names if n[:1] == "F" and n[1:].isdigit()]
        if self.wall and pool.kind == "volume":         # (a flow mesh's cells grow away from its walls, a part's too)
            faces += self._faces_in({n for n in names if n[:1] == "P"}) + ([int(f) for f in np.unique(self.MF)] if "wall" in names else [])
        edges = [int(n[1:]) for n in names if n[:1] == "E" and n[1:].isdigit()]
        at = []
        if faces and len(self.MT):
            on = self.MT[np.isin(self.MF, faces)]
            at += [self.MX[np.unique(on)], self.MX[on].mean(axis=1)]
        if edges and "line" in self._pools:
            its = self._pools["line"]
            at.append(its.C[np.isin(its.O, edges)])
        return np.vstack(at) if at else np.zeros((0, 3))

    def ruled(self, pool: Pool, under: float, slope: float = 0.0) -> list[tuple[str, np.ndarray]]:
        """Where a rule of the wall stage itself wanted cells under `under`: [(the rule in words, which elements)]; in the fluid,
        the cells on their way back from such a place (`slope` mm a mm)."""
        if self.rules is None or pool.kind == "line" or not len(pool.H):
            return []
        from scipy.spatial import cKDTree
        at, want, rule = self.rules
        names = self.facts.get("wall_rules") or []
        if pool.kind == "surface":
            near = cKDTree(at).query(pool.C)[1]
            fine = want[near] < under
        else:
            its = want < under
            if not its.any() or slope <= 0.0:
                return []
            at, want, rule = at[its], want[its], rule[its]
            d, near = cKDTree(at).query(pool.C, distance_upper_bound=float((under - want.min()) / slope))
            near = np.minimum(near, len(at) - 1)
            fine = want[near] + slope * d < under
        return [(str(names[k]), fine & (rule[near] == k)) for k in np.unique(rule[near][fine]) if k < len(names) and names[k]]

    def size_where_asked(self, refs: Sequence[Any], asked: float | None = None, but: Sequence[str] = ()) -> dict[str, Any] | None:
        """The size at these places, measured where it was asked (engineer/asked_places.measured)."""
        return measured(self, refs, asked, but=but)

    def summary(self) -> dict[str, Any]:
        f = self.facts
        out = {"elements": f.get("elements"), "nodes": f.get("nodes"), "kinds": f.get("kinds"),
               "quality": f.get("quality"), "order": f.get("order"),
               # (`middle`: half the body's volume, or the wall's area, is of finer elements than this)
               "size_everywhere_mm": {**self.size_of("all"), **self._middle()}}
        for key in ("layers", "wall_layers", "wall_sizes", "fill", "engine", "cfd", "fluid", "air", "layer_groups", "limits", "downloads",
                    "shape", "through_wall",
                    "joints"):
            if key in f:
                out[key] = f[key]
        return out

    def size_of(self, ref: Any) -> dict[str, Any]:
        """The measured element size (mm) on one place, by volume, area or length (engines/cell_size)."""
        s = str(ref)
        if isinstance(ref, dict) or s in ("all", "wall", "fluid"):
            for pool, on in self.pools(ref):
                return {**spread(pool.H[on], pool.W[on]), "of": "wall" if self.wall and pool.kind == "surface" else pool.kind}
            return {"count": 0, "note": f"{s} was not measured on this mesh"}
        for key in ("parts", "faces", "edges"):
            got = self.facts.get(key, {}).get(s)
            if got is not None:
                return dict(got)
        return {"count": 0, "note": f"{s} is not in this mesh"}

    def at_points(self, points: list[list[float]], k: int = 8) -> list[dict[str, Any]]:
        """The size round each point: the elements nearest it; on a flow mesh its wall's faces or its cells, whichever it is at."""
        out: list[dict[str, Any]] = []
        body = [p for p in map(self._pools.get, ("surface", "volume") if self.wall else ("volume",)) if p is not None and len(p.H)]
        for p in points:
            if not body:
                out.append({"point_mm": p, "size_mm": None})
                continue
            near = []
            for pool in body:
                d = np.linalg.norm(pool.C - np.asarray(p, float), axis=1)
                idx = np.argsort(d)[:k]
                near.append((float(d[idx[0]]), float(np.median(pool.H[idx])), pool.kind))
            d0, mid, kind = min(near)
            out.append({"point_mm": [round(float(v), 4) for v in p], "size_mm": float(f"{mid:.4g}"),
                        "nearest_element_mm": float(f"{d0:.4g}"), **({"of": "wall" if kind == "surface" else "fluid"} if self.wall else {})})
        return out


def inside_region(ref: dict[str, Any], C: np.ndarray, nearest: bool = True) -> np.ndarray:
    """Which centres C (mm) lie inside a region: a box, a sphere, a point with radius_mm, a cylinder or a cone.
    A region holding none takes its 8 nearest when `nearest` (a measure is never empty), else stays empty; a box stays
    empty either way."""
    d = outside(ref, C)
    inside = d <= 0.0
    if nearest and "box" not in ref and len(d) and not inside.any():
        inside[np.argsort(d, kind="stable")[:8]] = True
    return inside
