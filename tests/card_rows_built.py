# Responsibility: EVERY ROW OF THE CARD HELD AGAINST REAL MESHES, on every mesher (22 Dec): each row is changed on the card
#   itself to a value the mesher would not pick by itself, the mesh is built, and the value is read back off the finished
#   mesh or the mesher's own files. A row arrives, or is refused with a reason on its own row, or is IGNORED: a fault.
# Owns: the lab part, what each row is changed to, and how each is read back (`CHECKS`). Which rows there are is never listed
#   here: they are engineer/settable's, and tests/unit/engineer/test_card_rows_built.py fails for one with no check.
# Boundaries: the slow lab runner of real builds, in the mesher image: `python -m tests.card_rows_built <folder>
#   <engine>-<flow> [row ...]` writes <folder>/<engine>-<flow>.jsonl; `... table <folder>` prints row by mesher. The fast
#   checks that a route's command code takes a row are test_settable_is_what_the_routes_do.py's.
from __future__ import annotations

import copy
import json
import math
import sys
import time
import traceback
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import numpy as np

#: THE LAB PART (mm): a bar along z with a bore through it that narrows: curved and flat faces, a wall, a passage
OUT, WIDE, NARROW, LENGTH = 20.0, 15.0, 10.0, 200.0
CONE = (80.0, 120.0)
#: the sheet the thin-sheet rows are built on (mm)
SHEET = (100.0, 60.0, 3.0)
BASE = 4.0
ALL = ["all"]
#: the platform's own: a size within this share of the ask is as asked, on the row and here
SIZE_TOLERANCE = 0.25


def make(path: Path, part: str) -> Path:
    import gmsh
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        occ, (z0, z1) = gmsh.model.occ, CONE
        if part == "sheet":
            occ.addBox(0, 0, 0, *SHEET)
        else:
            a = occ.addCylinder(0, 0, 0, 0, 0, LENGTH, OUT)
            cut = [occ.addCylinder(0, 0, 0, 0, 0, z0, WIDE), occ.addCone(0, 0, z0, 0, 0, z1 - z0, WIDE, NARROW),
                   occ.addCylinder(0, 0, z1, 0, 0, LENGTH - z1, NARROW)]
            occ.cut([(3, a)], [(3, c) for c in cut])
        occ.synchronize()
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


# ---------------------------------------------------------------------------------------------- places on the lab part
def _r(p: np.ndarray) -> np.ndarray:
    return np.hypot(p[:, 0], p[:, 1])


def outer(p: np.ndarray) -> np.ndarray:
    return (_r(p) > 0.5 * (OUT + WIDE)) & (p[:, 2] > 0.5) & (p[:, 2] < LENGTH - 0.5)


def far_end(p: np.ndarray) -> np.ndarray:
    return p[:, 2] > LENGTH - 0.01


def end_middle(p: np.ndarray) -> np.ndarray:
    """The end face away from its two edges, where the layers of the faces beside it meet its own."""
    return far_end(p) & (np.abs(_r(p) - 0.5 * (OUT + NARROW)) < 0.2 * (OUT - NARROW))


def narrow(p: np.ndarray) -> np.ndarray:
    return (_r(p) < NARROW + 0.5) & (p[:, 2] > CONE[1] + 0.5) & (p[:, 2] < LENGTH - 0.5)


def bores(p: np.ndarray) -> np.ndarray:
    return (_r(p) < WIDE + 0.5) & ~far_end(p) & (p[:, 2] > 0.01)


def away(p: np.ndarray) -> np.ndarray:
    """Far from the place a fine zone starts at: the other end of the bar."""
    return p[:, 2] < 0.3 * LENGTH


PLACES = {"outer": outer, "far_end": far_end, "narrow": narrow, "bores": bores}
BOX = [-25.0, -25.0, 60.0, 25.0, 25.0, 100.0]


def in_box(p: np.ndarray) -> np.ndarray:
    lo, hi = np.asarray(BOX[:3]), np.asarray(BOX[3:])
    return ((p >= lo) & (p <= hi)).all(axis=1)


def wake(p: np.ndarray) -> np.ndarray:
    """Behind the bar in a flow along +x, past the finer band every mesher keeps round the body itself."""
    return (p[:, 0] > 2.2 * OUT) & (p[:, 0] < 4.0 * OUT) & (np.abs(p[:, 1]) < WIDE) & (p[:, 2] > 40) & (p[:, 2] < 160)


# ------------------------------------------------------------------------------------------ the plan, changed on its card
class Plan:
    """A plan's record, changed only the way its card changes it: card_form.edit_form checks a Save, card_form.take puts
    it on the record the run builds from."""

    def __init__(self, controls: list[dict], engine: str, flow: str, facts: dict) -> None:
        from meshpipeline.engineer.session import EngineerSession
        self._add = EngineerSession._add.__get__(self)
        self.engine, self.flow, self.purpose, self.facts, self.saves = engine, flow, "cfd" if flow else "fea", facts, 0
        self.t, self.routes = {"warnings": []}, {engine: object()}
        self.s: dict[str, Any] = {"controls": [{"id": f"C{i}", **copy.deepcopy(c)} for i, c in enumerate(controls)],
                                  "next_control": 50, "engine": engine, "card_plan": "", "card_plan_controls": [], "said": [],
                                  "looks": []}

    def _checker(self):
        from meshpipeline.engineer import catalog as CAT
        from meshpipeline.engineer.controls import Checker
        known = {p["id"] for p in self.facts["parts"]} | {f["id"] for f in self.facts["faces"]}
        return Checker(lambda r: r == "all" or r in known, LENGTH, [], set(), CAT.ENGINES,
                       cards=set(self.s.get("card_changes") or {}))

    def _measured_expect(self):
        return None

    def form(self) -> dict:
        from meshpipeline.application import card_form as CF
        return CF.plan_form(self.s, purpose=self.purpose, facts=self.facts, flow=self.flow)

    def save(self, *ops: dict) -> None:
        from meshpipeline.application import card_form as CF
        self.saves += 1
        name = f"S{self.saves}"
        _new, said, norm = CF.edit_form(self.form(), list(ops), kind="plan")
        with mock.patch.object(CF, "_log", lambda _sid: [{"id": name, "revision": self.saves + 1, "ops": norm, "said": said}]):
            CF.take(self, "lab")
        if refused := self.s["card_changes"][name]["refused"]:
            raise ValueError(f"the run's record refused it: {refused}")

    def row(self, key: str, where: list | None = None, member: str = "") -> dict | None:
        """The card's row of this key (at this place): one of its settings, or one inside a closed line."""
        from meshpipeline.application import card_details as CD
        form = self.form()
        return next((r for r in [*form["settings"], *CD.rows(form)] if r["key"] == key and not r.get("unset")
                     and (where is None or not r.get("where") or r["where"] == where)
                     and (not member or str(r["id"]).endswith(f".{member}"))), None)

    def change(self, key: str, value: Any, where: list | None = None, member: str = "") -> None:
        """The row changed on the card."""
        from meshpipeline.application import card_form as CF
        row = self.row(key, where, member)
        if key.startswith("limit."):
            return self.save({"op": "add_limit", "metric": key.partition(".")[2], "value": value})
        if key == "size.local" and row is None:
            return self.save({"op": "add_local_size", "where": where, "value": value})
        if row is None:
            raise LookupError(f"{key} is not on the card")
        if key in CF.SETTINGS:
            return self.save({"op": "set", "key": key, "value": value, "where": row.get("where")})
        return self.save({"op": "set_detail", "id": row["id"], "value": value})


# ------------------------------------------------------------------------------------------------------ the built mesh
def middle(v: np.ndarray, w: np.ndarray | None = None) -> float | None:
    if not len(v):
        return None
    if w is None:
        return float(np.median(v))
    o = np.argsort(v)
    c = np.cumsum(w[o])
    return float(v[o][min(int(np.searchsorted(c, 0.5 * c[-1])), len(v) - 1)])


class Built:
    """One finished build, read back: the wall's sizes, the layers walked cell by cell, the air's cells and the box."""

    def __init__(self, result: Any, folder: Path, flow: str, controls: list[dict] | None = None, polymesh: Path | None = None) -> None:
        self.r, self.folder, self.flow, self.controls, self._mesh = result, folder, flow, controls or [], None
        self.polymesh = polymesh or folder / "case" / "constant" / "polyMesh"
        self.rows = {str(a.get("id")): a for a in result.applied}
        self.facts = json.loads(Path(result.facts_path).read_text()) if result.ok else {}

    @property
    def wall(self) -> SimpleNamespace:
        from meshpipeline.engineer.mesh_facts import MeshFacts
        pool = MeshFacts(self.r.facts_path)._pools["surface"]
        return SimpleNamespace(C=np.asarray(pool.C), H=np.asarray(pool.H), W=np.asarray(pool.W))

    def size(self, at: Callable[[np.ndarray], np.ndarray] | None = None) -> float | None:
        """The middle of the elements' own edge there, by area (mm)."""
        w = self.wall
        on = np.ones(len(w.H), bool) if at is None else at(w.C)
        return middle(w.H[on], w.W[on])

    def slope(self) -> float | None:
        """How fast the size grows away from the fine place, per mm: a growth rate g grows it by g - 1."""
        w = self.wall
        on = bores(w.C) & (w.C[:, 2] < CONE[1]) if self.flow == "internal" else outer(w.C)
        d, h = (CONE[1] if self.flow == "internal" else LENGTH) - w.C[on][:, 2], w.H[on]
        bins = [(a + 1.0, float(np.median(h[(d >= a) & (d < a + 2)]))) for a in range(0, 120, 2) if ((d >= a) & (d < a + 2)).sum() >= 4]
        if len(bins) < 3:
            return None
        lo, hi = min(s for _x, s in bins), max(s for _x, s in bins)
        top = next(i for i, (_x, s) in enumerate(bins) if s >= lo + 0.85 * (hi - lo))
        zone = bins[: max(top + 1, 3)]
        return float(np.polyfit([x for x, _s in zone], [s for _x, s in zone], 1)[0])

    def off_wall(self) -> np.ndarray:
        """Each cell's distance to the wall (mm)."""
        from scipy.spatial import cKDTree
        return np.asarray(cKDTree(self.wall.C).query(self.mesh.cc)[0])

    def air_slope(self) -> float | None:
        """How fast the cells of a flow mesh grow off the wall, per mm: their own edge against the distance to the wall."""
        m, d = self.mesh, self.off_wall()
        near = d < (NARROW if self.flow == "internal" else 6.0 * OUT)
        d, h = d[near], m.edge[near]
        top = (self.layers()["total"] or 0.0)                     # (the layers' own heights are the layers' rows')
        at = np.linspace(top, d.max(), 40)
        bins = [(0.5 * (a + b), float(np.median(h[on]))) for a, b in zip(at[:-1], at[1:], strict=True)
                if (on := (d >= a) & (d < b)).sum() >= 20]
        if len(bins) < 3:
            return None
        lo, hi = min(x for _d, x in bins), max(x for _d, x in bins)
        end = next(i for i, (_d, x) in enumerate(bins) if x >= lo + 0.85 * (hi - lo))
        zone = bins[: max(end + 1, 3)]
        return float(np.polyfit([x for x, _h in zone], [y for _x, y in zone], 1)[0])

    def solver_files(self) -> str:
        """The solver files of this build, written as its delivery writes them."""
        from meshpipeline.engines.fea_engineer import write_delivery
        ws = self.folder / "delivered"
        if not ws.is_dir():
            ws.mkdir()
            write_delivery(ws, self.folder / "mesh.msh", controls=self.controls, report="")
        return "\n".join(p.read_text(errors="replace") for p in sorted(ws.rglob("*")) if p.suffix in (".inp", ".bdf"))

    @property
    def mesh(self) -> SimpleNamespace:
        if self._mesh is None:
            from meshpipeline.render.face_quality import _cell_geometry, _face_geometry, read_polymesh
            m = read_polymesh(self.polymesh)
            fc, fa = _face_geometry(m.points, m.face_flat, m.face_off)
            n = int(max(m.owner.max(), m.neighbour.max() if len(m.neighbour) else 0)) + 1
            cc, _nf, vol = _cell_geometry(fc, fa, m.owner, m.neighbour, n)
            k = 1e3                                                      # (a case is in metres)
            sides = np.bincount(m.owner, minlength=n) + np.bincount(m.neighbour, minlength=n)
            edge = np.cbrt(np.abs(vol)) * np.where(sides == 4, (6.0 * math.sqrt(2.0)) ** (1.0 / 3.0), 1.0)     # (a tetrahedron's own)
            self._mesh = SimpleNamespace(points=m.points * k, flat=m.face_flat, off=m.face_off, owner=m.owner, neighbour=m.neighbour,
                                         patches=m.patches, fc=fc * k, fa=fa * k * k, cc=cc * k, h=np.cbrt(np.abs(vol)) * k, edge=edge * k, n=n)
        return self._mesh

    @property
    def patches(self) -> set[str]:
        return {p.name for p in self.mesh.patches}

    def air(self, at: Callable[[np.ndarray], np.ndarray]) -> float | None:
        """The middle of the cells' own edge there, by the room they fill, over the layers on the wall."""
        m = self.mesh
        on = at(m.cc) & (self.off_wall() > 1.2 * (self.layers()["total"] or 0.0))
        return middle(m.edge[on], m.h[on] ** 3)

    @property
    def box(self) -> tuple[np.ndarray, np.ndarray]:
        p = self.mesh.points
        return p.min(axis=0), p.max(axis=0)

    def far_cells(self) -> float | None:
        """The cells on the box's own sides."""
        m, (lo, hi) = self.mesh, self.box
        b = np.arange(len(m.neighbour), len(m.owner))
        near = 1e-3 * (hi - lo)
        on = (np.abs(m.fc[b] - lo) < near).any(axis=1) | (np.abs(m.fc[b] - hi) < near).any(axis=1)
        return middle(m.h[m.owner[b[on]]])

    @property
    def margins(self) -> dict[str, float]:
        lo, hi = self.box
        body = ((-OUT, -OUT, 0.0), (OUT, OUT, LENGTH))
        return {f"{s}{a}": float(body[0][i] - lo[i] if s == "-" else hi[i] - body[1][i]) for i, a in enumerate("xyz") for s in "-+"}

    def stacks(self, at: Callable[[np.ndarray], np.ndarray] | None = None, most: int = 1500, deep: int = 16) -> np.ndarray:
        """The heights of the cells on the wall, one over the other (mm): from each wall face through its cell to the face
        across it that shares no corner with it, and on. A column ends where there is no such face."""
        from scipy.spatial import cKDTree
        m, w = self.mesh, self.wall
        b = np.arange(len(m.neighbour), len(m.owner))
        d, _i = cKDTree(w.C).query(m.fc[b])
        b = b[d < 1e-2]
        if at is not None:
            b = b[at(m.fc[b])]
        b = np.random.default_rng(0).permutation(b)[:most]
        if set(self.facts.get("kinds") or {}) == {"tetrahedra"}:
            return self._cut_stacks(b, deep)
        ni = len(m.neighbour)
        cells = np.concatenate([m.owner, m.neighbour])
        faces = np.concatenate([np.arange(len(m.owner)), np.arange(ni)])
        order = np.argsort(cells, kind="stable")
        starts, of = np.searchsorted(cells[order], np.arange(m.n + 1)), faces[order]

        def corners(f: int) -> set[int]:
            return set(m.flat[m.off[f]:m.off[f + 1]].tolist())
        out = np.full((len(b), deep), np.nan)
        for k, f in enumerate(b):
            c, normal = int(m.owner[f]), m.fa[f] / np.linalg.norm(m.fa[f])
            for i in range(deep):
                mine = corners(f)
                across = [g for g in of[starts[c]:starts[c + 1]] if g != f and not (mine & corners(g))]
                if len(across) != 1:
                    break
                g = int(across[0])
                out[k, i] = abs(float((m.fc[g] - m.fc[f]) @ normal))
                if g >= ni:
                    break
                c, f = int(m.neighbour[g] if m.owner[g] == c else m.owner[g]), g
        return out

    def _cut_stacks(self, b: np.ndarray, deep: int) -> np.ndarray:
        """The same heights where every prism of a layer is cut into tetrahedra: the points that stand straight over a corner of
        each wall face, one over the other (the points of the fill stand anywhere)."""
        from scipy.spatial import cKDTree
        m = self.mesh
        wall = np.arange(len(m.neighbour), len(m.owner))
        wall = wall[cKDTree(self.wall.C).query(m.fc[wall])[0] < 1e-2]
        up: dict[int, np.ndarray] = {}
        for f in wall:
            for p in m.flat[m.off[f]:m.off[f + 1]]:
                up[int(p)] = up.get(int(p), 0.0) - m.fa[f]                 # (a boundary face looks out of the fluid)
        tree, reach = cKDTree(m.points), 0.5 * NARROW
        out = np.full((len(b), deep), np.nan)
        for k, f in enumerate(b):
            p = int(m.flat[m.off[f]])
            n, near = up[p] / np.linalg.norm(up[p]), np.array(tree.query_ball_point(m.points[p], reach))
            v = m.points[near] - m.points[p]
            h = v @ n
            h = np.sort(h[(h > 1e-4) & (np.linalg.norm(v - np.outer(h, n), axis=1) < 0.05 * h)])
            rise = np.diff(np.concatenate([[0.0], h]))[:deep]
            out[k, :len(rise)] = rise
        return out

    def layers(self, at: Callable[[np.ndarray], np.ndarray] | None = None) -> dict[str, float | None]:
        """What stands on the wall: how many layers (a column's cells that rise by one steady ratio), the first, the ratio
        between two, the whole height."""
        h = self.stacks(at)
        if not len(h):
            return dict.fromkeys(("count", "first", "growth", "total"))
        with np.errstate(invalid="ignore", divide="ignore"):
            up = h[:, 1:] / h[:, :-1]
        n = np.zeros(len(h), int)
        for k in range(len(h)):
            if not math.isnan(h[k, 0]):
                i = 0
                while i < up.shape[1] and not math.isnan(up[k, i]) and abs(up[k, i] / up[k, 0] - 1.0) < 0.07 and up[k, i] < 1.9:
                    i += 1
                n[k] = i + 1
        count = int(np.bincount(n).argmax())
        with np.errstate(all="ignore"):
            self.seen = [round(float(x), 4) for x in np.nanmedian(h[:, :9], axis=0)]
        whole = h[n == count][:, :max(count, 1)]
        return {"count": float(count), "first": middle(h[:, 0][~np.isnan(h[:, 0])]), "growth": middle(up[:, 0][~np.isnan(up[:, 0])]),
                "total": middle(whole.sum(axis=1)) if count else 0.0}


# ----------------------------------------------------------------------------------------- how a value read back is judged
Near = Callable[[Any, Any], bool]


def within(share: float) -> Near:
    return lambda got, want: got is not None and abs(got / want - 1.0) <= share


def halves(got: Any, want: Any) -> bool:
    """A mesher whose cells step by halves: the first at or under what was asked, within the share of a halving the platform's own
    row allows on one place (asked_built.HALVING)."""
    from meshpipeline.engineer.asked_built import HALVING
    return got is not None and want / 2.15 <= got <= want * 2.0 ** HALVING


def same(got: Any, want: Any) -> bool:
    return got == want


def by_eye(got: Any, want: Any) -> bool:
    """Nothing of the mesh is one number for it: the mesh is another one than without it, and its row's note says what was made."""
    return False


def _another(b: Any, without: Any) -> bool:
    def told(x: Any) -> tuple:
        q = x.facts.get("quality") or {}
        return x.r.elements, x.facts.get("nodes"), q.get("min"), q.get("p1")
    return told(b) != told(without)


SIZE = {"op": "size", "where": ALL, "size_mm": BASE}
LAYERS = {"op": "layers", "where": ALL, "count": 3, "first_mm": 0.2, "growth": 1.2}
FLOW = {"op": "flow", "direction": "+x"}
GROUND = {"op": "ground", "up": "+z", "on": True}
REFINE = {"op": "auto_refinement", "on": True, "where": ALL}
RAMP = {"op": "graded_size", "near_mm": 1.5, "far_mm": 6.0, "over_mm": 30.0}
FINE = {"op": "size", "size_mm": 0.8}


@dataclass(frozen=True)
class Check:
    """How one row is held: what it is changed to (or a function of what the mesh without it has), what is read back."""
    to: Any
    read: Callable[[Built], Any]
    near: Near
    #: what the plan has already, and the command that puts the row on the card when it is not there by itself
    before: tuple[dict, ...] | Callable[[str], tuple[dict, ...]] = ()
    start: dict | None = None
    size: float | None = BASE
    part: str = "bar"
    #: the places it goes to, by their names on the lab part, for a flow
    where: Callable[[str], list] | None = None
    member: str = ""
    #: a limit the mesh may keep already
    may_hold: bool = False
    #: it arrives only in another mesh than the one without it
    another: bool = False


def _fine_place(flow: str) -> str:
    return "narrow" if flow == "internal" else "far_end"


def _there(flow: str) -> list:
    return [_fine_place(flow)]


def _from(flow: str) -> list:
    """Where a graded size starts: inside a part it is the whole wetted wall, outside the end of the bar."""
    return ["all"] if flow == "internal" else [_fine_place(flow)]


def _near(b: Built) -> float | None:
    return b.size() if b.flow == "internal" else b.size(PLACES[_fine_place(b.flow)])


def _off(b: Built) -> float | None:
    return b.air_slope() if b.flow else b.slope()


def _held_deep(b: Built, op: str) -> dict | None:
    """Inside a part the bore ends long before a slope can be read off cells that double: the command that set how they grow, when
    the cells deep in the fluid are at the size it gives there (else None: the slope is read)."""
    c = next((c for c in reversed(b.controls) if c.get("op") == op), None)
    if b.flow != "internal" or c is None:
        return None
    m, d = b.mesh, b.off_wall()
    far = d >= middle(d, m.h ** 3)
    off, got, near = middle(d[far], m.h[far] ** 3), middle(m.edge[far], m.h[far] ** 3), float(c.get("near_mm") or b.size())
    per = (c["far_mm"] - near) / c["over_mm"] if c.get("over_mm") else c["rate"] - 1.0
    want = near + per * min(off, c.get("over_mm") or off)
    b.seen = [round(float(v), 3) for v in (off, got, want)]                 # (how deep, the size there, the size asked there)
    return c if within(SIZE_TOLERANCE)(got, want) else None


def _growth(b: Built) -> float | None:
    """(cubes only double, so between two doublings their slope is under the rate they follow: the rate is then the one in the
    mesher's own file, and the row is held to be another mesh than without it, Check.another)"""
    own = b.folder / "case" / "bodyfit_spec.json"
    if b.flow == "external" and own.is_file():
        return 1.0 + float(json.loads(own.read_text())["growth_rate"])
    if c := _held_deep(b, "growth"):
        return c["rate"]
    k = _off(b)
    return None if k is None else 1.0 + k


def _far(b: Built) -> float | None:
    if b.flow == "internal":                                   # (a bore ends before the far size: read off how fast it grows)
        if c := _held_deep(b, "graded_size"):
            return c["far_mm"]
        near, k = _near(b), b.air_slope()
        return None if near is None or k is None else near + k * RAMP["over_mm"]
    return b.size(lambda p: away(p) & outer(p))


def _over(b: Built) -> float | None:
    if c := _held_deep(b, "graded_size"):
        return c["over_mm"]
    return None if not (k := _off(b)) else (RAMP["far_mm"] - RAMP["near_mm"]) / k


def _shell_wall(b: Built) -> float | None:
    """The thickness on the shell section of the sheet's own solver file."""
    for p in b.folder.rglob("*abaqus.inp"):
        lines = p.read_text().splitlines()
        i = next((i for i, x in enumerate(lines) if x.upper().startswith("*SHELL SECTION")), None)
        if i is not None:
            return 1e3 * float(lines[i + 1].split(",")[0])                    # (a delivered file is in metres)
    return None


def _curved(b: Built) -> Callable[[np.ndarray], np.ndarray]:
    return narrow if b.flow == "internal" else outer


def _round(b: Built) -> float | None:
    got = b.size(_curved(b))
    return 2 * math.pi * (NARROW if b.flow == "internal" else OUT) / got if got else None


def _stands_on(b: Built) -> str:
    """The way that is up, when the part stands on a side of the box ("" when it stands on none)."""
    side, m = min(b.margins.items(), key=lambda x: x[1])
    return "" if m > 0.05 * OUT else f"{'+' if side[0] == '-' else '-'}{side[1]}"


def _quality(metric: str) -> Callable[[Built], Any]:
    """The built mesh's own value for a limit, as its facts have it."""
    def read(b: Built) -> Any:
        q, shape = b.facts.get("quality") or {}, b.facts.get("shape") or {}
        got = {"max_growth": (b.facts.get("growth") or {}).get("max"), "min_quality": q.get("min"),
               "max_aspect_ratio": q.get("max_aspect_ratio", shape.get("max_aspect"))}.get(metric, q.get(metric))
        return float(got) if isinstance(got, int | float) else None
    return read


def _layer(what: str, at: Callable[[np.ndarray], np.ndarray] | None = None) -> Callable[[Built], Any]:
    return lambda b: b.layers(at)[what]


def _kinds(b: Built) -> str:
    k = b.facts.get("kinds") or {}
    return max(k, key=k.get) if k else ""


def _has(kind: str) -> Callable[[Built], str]:
    return lambda b: kind if (b.facts.get("kinds") or {}).get(kind) else _kinds(b)


def _note(op: str) -> Callable[[Built], str]:
    return lambda b: next((str(r.get("note")) for r in b.rows.values() if r.get("op") == op), "")


def _margin(side: str) -> Callable[[Built], Any]:
    return lambda b: b.margins[side] / (2 * OUT)


def _limit(floor: float, share: float) -> Callable[[Any], float]:
    return lambda own: round(max(own * share, floor), 3) if own else floor


def _enough(low: float, high: float) -> Near:
    return lambda got, want: got is not None and low * want <= got <= high * want


def _almost(by: float) -> Near:
    return lambda got, want: got is not None and abs(got - want) <= by


#: a row's key, a line's field, a limit, the count -> how it is held
CHECKS: dict[str, Check] = {
    "size.base": Check(lambda own: float(f"{own * 0.62:.3g}"), lambda b: b.size(None if b.flow == "internal" else outer), within(SIZE_TOLERANCE),
                       before=({**REFINE, "on": False},), start=SIZE, size=5.0),
    "size.local": Check(lambda own: float(f"{own * 0.42:.3g}"), lambda b: b.size(PLACES[_fine_place(b.flow)]), halves, where=_there),
    "size.local@region": Check(lambda own: float(f"{own * 0.42:.3g}"),
                               lambda b: b.air(in_box) if b.flow else b.size(lambda p: in_box(p) & outer(p)), halves,
                               start={"op": "size", "size_mm": 2.4}, where=lambda f: [{"box": BOX}], size=8.0),
    # (a solid grows away from a fine place along its skin; a flow mesh off a wall of one size)
    "growth": Check(1.08, _growth, _almost(0.035), before=lambda flow: ({**SIZE, "size_mm": 0.8 if flow == "internal" else 2.0},) if flow else (FINE,),
                    start={"op": "growth", "rate": 1.4}, another=True),
    "refinement": Check(False, lambda b: b.size(_curved(b)), lambda got, want: within(0.25)(got, 8.0), start=REFINE, size=8.0),
    "refinement.points_per_circle": Check(80, _round, _enough(0.85, 2.2), start={**REFINE, "points_per_circle": 24}, size=8.0),
    "refinement.through_thickness": Check(5, lambda b: (OUT - WIDE) / b.size(lambda p: outer(p) & (p[:, 2] < CONE[0])), _enough(0.8, 2.2),
                                          start={**REFINE, "elements_through_thickness": 2}),
    "auto_refinement@faces": Check(90, _round, _enough(0.85, 2.2), start={**REFINE, "points_per_circle": 24}, size=8.0,
                                   where=lambda f: ["outer"]),
    "auto_refinement.what": Check(False, lambda b: b.size(_curved(b)), lambda got, want: within(0.25)(got, 8.0),
                                  start={**REFINE, "what": ["curvature", "sharp_edges"]}, size=8.0, member="curvature"),
    "layers.count": Check(6, _layer("count"), _almost(0.6), start=LAYERS),
    "layers.first": Check(lambda own: float(f"{own * 0.55:.3g}") if own else 0.11, _layer("first"), within(SIZE_TOLERANCE), start=LAYERS),
    "layers.growth": Check(1.43, _layer("growth"), within(0.06), start=LAYERS),
    "layers.total": Check(lambda own: float(f"{own * 1.6:.3g}") if own else 1.35, _layer("total"), within(SIZE_TOLERANCE), start={"op": "layers", "where": ALL, "count": 3, "growth": 1.2, "total_mm": 0.7}),
    "layers@faces": Check(6, _layer("count", end_middle), _almost(0.6), before=(LAYERS,), start={**LAYERS, "count": 2},
                          where=lambda f: ["far_end"]),
    "layers.builder": Check("cell_by_cell", _note("layers"), lambda got, want: "cell by cell" in got, start={**LAYERS, "builder": "auto"}),
    "flow.direction": Check("-y", lambda b: max(b.margins, key=b.margins.get), same, start=FLOW),
    "ground": Check(True, lambda b: _stands_on(b) == "+z", same, start={**GROUND, "on": False}),
    **{f"domain.{side}": Check(to, _margin(at), within(0.1), start={"op": "domain", "unit": "lengths", side: 7.0})
       for side, to, at in (("upstream", 3.3, "-x"), ("downstream", 6.1, "+x"), ("sides", 4.4, "+y"), ("top", 5.3, "+z"))},
    "domain.far_cell_mm": Check(lambda own: float(f"{own * 0.45:.3g}"), Built.far_cells, halves),
    "domain.wake_cell_mm": Check(lambda own: float(f"{own * 2.4:.3g}"), lambda b: b.air(wake), halves),
    "domain.split_box": Check(lambda own: not own, lambda b: {"inlet", "outlet"} <= b.patches, same, before=(GROUND,)),
    "elements.kind": Check("hexahedra", _has("hexahedra"), same, start={"op": "elements", "kind": "tetrahedra"}),
    "elements.order": Check(1, lambda b: b.facts.get("order"), same, start={"op": "elements", "kind": "tetrahedra", "order": 2}),
    "volume_mesher": Check("frontal", _note("volume_mesher"),
                           lambda got, want: "frontal" in got.lower(), start={"op": "volume_mesher", "algorithm": "delaunay"}),
    "mesh_as": Check("thin_sheet", _kinds, lambda got, want: got[:4] in ("quad", "tria", "shel"),
                     start={"op": "mesh_as", "where": ALL, "as": "solid"}, part="sheet"),
    "mesh_as.thickness": Check(2.3, _shell_wall, within(0.01), part="sheet",
                               start={"op": "mesh_as", "where": ALL, "as": "thin_sheet", "thickness_mm": 3.0}),
    "graded_size.near_mm": Check(1.1, _near, halves, start=RAMP, where=_from, size=6.0),
    "graded_size.far_mm": Check(3.7, _far, within(0.25), start=RAMP, where=_from, size=6.0),
    "graded_size.over_mm": Check(90.0, _over, within(0.35),
                                 start=RAMP, where=_from, size=6.0),
    "expression_size.expression": Check("1.2 + 0.02*z", lambda b: b.size(lambda p: outer(p) & (p[:, 2] < 40)),
                                        lambda got, want: within(0.3)(got, 1.6), start={"op": "expression_size", "expression": "4.0"}),
    "small_features.merge": Check(True, lambda b: "", by_eye, start={"op": "small_features", "merge": False}),
    "small_features.size": Check(True, lambda b: "", by_eye, start={"op": "small_features", "merge": True, "size": False}),
    "small_features.width_mm": Check(0.4, lambda b: "", by_eye, start={"op": "small_features", "merge": True, "width_mm": 0.1}),
    "structured": Check(None, lambda b: "", by_eye, start={"op": "structured"}, where=lambda f: ["outer"]),
    "mesh_faces_as_one": Check(None, lambda b: "", by_eye, start={"op": "mesh_faces_as_one"}, where=lambda f: ["bores"]),
    "group.name": Check("probe_seven", lambda b: "probe_seven" if "probe_seven" in b.solver_files().lower() else "", same, start={"op": "group", "name": "grip"},
                        where=lambda f: ["far_end"]),
    "optimise.method": Check("relocate", lambda b: "", by_eye, start={"op": "optimise", "method": "netgen"}),
    "optimise.passes": Check(4, lambda b: "", by_eye, start={"op": "optimise", "method": "netgen", "passes": 1}),
    "count": Check(lambda own: int(round(own * 1.9, -3)), lambda b: float(b.r.elements), within(0.15), size=None),
    **{f"limit.{m}": Check(_limit(lo, share), _quality(m), lambda got, want: got is not None and got <= want, may_hold=True)
       for m, lo, share in (("max_non_ortho", 30.0, 0.85), ("max_skewness", 0.4, 0.8), ("max_aspect_ratio", 1.5, 0.8), ("max_growth", 1.05, 0.8))},
    "limit.min_quality": Check(lambda own: round(min((own or 0.3) * 1.5, 0.95), 3), _quality("min_quality"),
                               lambda got, want: got is not None and got >= want, may_hold=True),
}
#: rows held by real builds elsewhere (this part cannot show them): where
ELSEWHERE = {
    "mesher": "every build here names its mesher in its facts",
    "joints.how": "tests/unit/engineer/test_engineer_joints.py (it takes two parts)",
    # (one of its two values leaves no finished mesh to read, and the other is what is built with nothing said)
    "elements.folded": "tests/unit/engineer/test_curve_spot.py (it takes a wall thinner than its elements bulge): changed on the card "
                       "from stop, which left no mesh, to straight, read off the finished mesh",
    "joints.gap_mm": "tests/unit/engineer/test_engineer_joints.py (it takes two parts)",
    "mesh_as@faces": "tests/unit/engineer/test_mesh_as.py (part by part)",
    "mesh_as/cfmesh-external": "tests/unit/engineer/test_plane_2d.py (flow in 2D)",
}
#: the field a command's places are in, where it is not "where"
PLACED = {"graded_size": "from", "structured": "faces", "mesh_faces_as_one": "faces", "group": "faces"}
#: a row's key where the check is of the same row in another place, or of what the card calls a limit
ROW = {"auto_refinement@faces": "refinement.points_per_circle", "layers@faces": "layers.count", "count": "limit.elements"}
#: a base command only on the card of a mesher with this row
NEEDS = {"flow": "flow.direction", "auto_refinement": "refinement", "layers": "layers.count", "ground": "ground"}


def keys(engine: str, flow: str) -> list[str]:
    """Every row, line, limit and count of this mesher's card (engineer/settable), as CHECKS names them."""
    from meshpipeline.application import card_details as CD
    from meshpipeline.engineer import settable as ST
    t = ST.of(engine, flow)
    # (a local size on a face, and in a region: a mesher may take one of them only)
    out = [r for r in sorted(t.rows) if r != "size.local" or ST.FACES in t.sizes] + ([f"size.local@{ST.REGION}"] if ST.REGION in t.sizes else [])
    for d in sorted(t.details):
        out += [d] if "." in d else [f"{d}.{f}" for f in CD.fields(d)] or [d]
    return out + [f"limit.{m}" for m in sorted(t.limits)] + (["count"] if t.count else [])


def elsewhere(engine: str, flow: str, key: str) -> str:
    return ELSEWHERE.get(key) or ELSEWHERE.get(f"{key}/{engine}-{flow}") or ""


def _why(c: dict) -> dict:
    return {k: {"from": "derived", "how": f"{v} fits the part"} for k, v in c.items()
            if (isinstance(v, int | float) and not isinstance(v, bool)) or k in ("up", "direction")}


class Desk:
    """The plans of one mesher's lab: which commands each has before its row is changed on the card."""

    def __init__(self, engine: str, flow: str, scene: dict, names: dict[str, list[str]]) -> None:
        self.engine, self.flow, self.scene, self.names = engine, flow, scene, names

    def place(self, names: list) -> list:
        return [f for n in names for f in (self.names[n] if isinstance(n, str) and n in self.names else [n])]

    def plan(self, c: Check, start: dict | None) -> Plan:
        from meshpipeline.engineer import settable as ST
        table = ST.of(self.engine, self.flow)
        fine = {"where": self.place([_fine_place(self.flow)])}
        before = c.before(self.flow) if callable(c.before) else c.before
        size = {**SIZE, "size_mm": c.size} if c.size else None
        has = [*([size] if size and not any(b["op"] == "size" and "where" in b for b in before) else []),
               *([FLOW] if self.flow == "external" else []), *({**fine, **b} if b["op"] == "size" else b for b in before)]
        has = [x for x in has if NEEDS.get(x["op"], "mesher") in table.rows]
        if start:
            at = PLACED.get(start["op"], "where")
            start = {**start, **({at: self.place(c.where(self.flow))} if c.where else {})}
            has = [x for x in has if (x["op"], x.get("where")) != (start["op"], start.get("where"))] + [start]
        return Plan([{**x, "sources": _why(x)} for x in has], self.engine, self.flow, self.scene)


def changed(desk: Desk, key: str, to: Any) -> Plan:
    """The plan with this row changed on its card."""
    from meshpipeline.application.card_form import SETTINGS
    c, row = CHECKS[key], ROW.get(key, key.partition("@")[0])
    where = desk.place(c.where(desk.flow)) if c.where else None
    plan = desk.plan(c, None)
    if c.start and plan.row(row, where, c.member) is None or c.start and where:
        plan = desk.plan(c, c.start)
    shown = plan.row(row, where, c.member)
    if shown is not None and not shown["editable"]:
        # (a row Opus alone sets: the card says it and has no other choice for it)
        return desk.plan(c, {**c.start, SETTINGS[row][3]: to})
    if to is not None:
        plan.change(row, to, where if row in ("size.local", "layers.count", "refinement.points_per_circle") else None, c.member)
    return plan


# --------------------------------------------------------------------------------------------------------- the lab's builds
class Bench:
    """One mesher's route on a lab part, staged as the run stages it; builds plans one after another."""

    def __init__(self, folder: Path, engine: str, flow: str, part: str) -> None:
        self.folder, self.engine, self.flow = folder / f"{engine}-{flow or 'solid'}" / part, engine, flow
        self.folder.mkdir(parents=True)
        cad = make(self.folder / "part.step", part)
        self.route = self._cfd(cad) if flow else self._fea(cad)
        self.out = self.folder / "run"
        self.route.scene(self.out)
        at = next(iter(self.out.rglob("scene.json")))
        scene, z = json.loads(at.read_text()), np.load(at.with_suffix(".npz"))
        mid = z["X"][z["T"]].mean(axis=1)
        self.desk = Desk(engine, flow, scene, {n: [f"F{k}" for k in np.unique(z["F"]) if test(mid[z["F"] == k]).mean() > 0.9]
                                               for n, test in PLACES.items()})
        print("  faces:", {k: v[:6] for k, v in self.desk.names.items()}, flush=True)
        self.made: dict[str, Built] = {}

    def _fea(self, cad: Path) -> Any:
        from meshpipeline.engineer.routes.gmsh_fea import GmshFea
        return GmshFea(cad, 1.0)

    def _cfd(self, cad: Path) -> Any:
        import asyncio

        from meshpipeline.agents.builder import attempt as A
        from meshpipeline.contracts.geometry_source import MaterializedGeometry
        from meshpipeline.contracts.geometry_units import LengthUnit
        from meshpipeline.engines import cfd_engineer as CE
        from meshpipeline.engines.purposes import topology_of
        from meshpipeline.engines.registry import get_spec
        from tests._geometry_support import interpretation_ref, source_ref
        ws, purpose = self.folder / "ws", f"{self.flow}_cfd"
        ws.mkdir()
        ref = source_ref(filename=cad.name, local_file=cad)
        geo = MaterializedGeometry(ref=ref, local_path=cad,
                                   interpretation=interpretation_ref(geometry_source_id=ref.source_id, unit=LengthUnit.millimetre))
        openings = [{"name": "opening_1", "type": "inlet", "diameter_mm": 2 * WIDE, "near_mm": [0.0, 0.0, 0.0]},
                    {"name": "opening_2", "type": "outlet", "diameter_mm": 2 * NARROW, "near_mm": [0.0, 0.0, LENGTH]},
                    {"name": "wall", "type": "wall"}]
        state = {"purpose": purpose, "input_kind": "body-surface", "dimensionality": "3D", "engine": self.engine, "engine_params": {},
                 "intake_patches": openings if self.flow == "internal" else [], "flow_axis": "+x" if self.flow == "external" else None,
                 "reference_length_m": None, "requested_extents": None, "request_txt": "", "review_brief_txt": "", "domain": cad.name,
                 "flow_topology": topology_of(purpose), "geometry": geo.to_state(), "up_axis": "+z", "leak_closing": None,
                 "closed_holes": [], "reference_length_typed": None}
        get_spec(self.engine).scaffold_workspace(ws)
        A._stage_part(geo, ws, self.engine, state)
        A._stage_declared(ws, geo, state, self.engine)
        A._context_files(ws, state, str(geo.path))

        async def say(*a: Any, **k: Any) -> None:
            print("  said:", str(a)[:300], flush=True)
        job = CE.job_for(state)
        if self.flow == "internal":
            print("  found:", asyncio.run(job.find(ws, state, publish=say, job_id="", source_path=str(geo.path))), flush=True)
        return job.route(job.staged(ws), job.to_metres(ws) * 1000.0, ws=ws, state=state, job_id="")

    def build(self, plan: Plan) -> Built:
        controls = plan.s["controls"]
        key = json.dumps([{k: v for k, v in c.items() if k not in ("id", "sources", "why")} for c in controls], sort_keys=True)
        if key not in self.made:
            from meshpipeline.engineer.asked_built import told
            from meshpipeline.engineer.mesh_facts import MeshFacts
            bid = f"b{len(self.made) + 1}"
            r = self.route.build(self.out, bid, controls)
            if r.ok:
                told(r.applied, controls, MeshFacts(r.facts_path, r.arrays_path), r.elements, flow=bool(self.flow))
            at = self.route.polymesh(self.out / "builds" / bid / "case") if hasattr(self.route, "polymesh") else None
            self.made[key] = Built(r, self.out / "builds" / bid, self.flow, controls, at)
        return self.made[key]


#: a rebuild that came out as an earlier build stops at its wall and says so (engineer/routes/built_sizes.same_words)
SAME = "not built again"


def hold(bench: Bench, key: str) -> dict[str, Any]:
    """One row: changed on the card, built, read back. The verdict, with what was asked, built, and built without it."""
    from meshpipeline.application.card_form import SETTINGS
    c, row = CHECKS[key], ROW.get(key, key.partition("@")[0])
    without = bench.build(bench.desk.plan(c, None))
    if not without.r.ok:
        return {"row": key, "verdict": "no mesh without it", "note": without.r.error[:400]}
    own = c.read(without)
    to = c.to(own) if callable(c.to) else c.to
    plan = changed(bench.desk, key, to)
    b = bench.build(plan)
    op = "count_target" if key == "count" else "quality_limits" if row.startswith("limit.") else SETTINGS[row][2] if row in SETTINGS else row.partition(".")[0]
    told = next((x for x in reversed(b.r.applied) if x.get("op") == op), {})
    out = {"row": key, "asked": to, "own": own, "done": told.get("done"), "note": str(told.get("note") or "")[:700],
           "elements": b.r.elements, "own_elements": without.r.elements, "engine": b.facts.get("engine"), "build": b.folder.name}
    if not b.r.ok:
        why = b.r.error or ""
        return {**out, "verdict": "told: it changes nothing here" if why.startswith(SAME) else "no mesh, with a reason" if why else "IGNORED",
                "note": why[:700]}
    got = out["built"] = c.read(b)
    out["seen"] = getattr(b, "seen", None)
    unmoved = c.another and not _another(b, without)
    if c.near(got, to) and not (unmoved and b.flow != "internal"):           # (inside, the size deep in the fluid was read)
        return {**out, "verdict": "the same without it" if unmoved or c.near(own, to) and not c.may_hold else "arrives"}
    if told.get("done") is False:
        return {**out, "verdict": "refused with a reason"}
    if c.near is by_eye and _another(b, without):
        return {**out, "verdict": "arrives", "built": "another mesh, as its note says"}
    return {**out, "verdict": "IGNORED"}


def run(folder: Path, mesher: str, only: list[str]) -> None:
    engine, _, flow = mesher.partition("-")
    flow = "" if flow == "solid" else flow
    folder.mkdir(parents=True, exist_ok=True)
    benches: dict[str, Bench] = {}
    for key in only or keys(engine, flow):
        t = time.time()
        if at := elsewhere(engine, flow, key):
            got = {"row": key, "verdict": "elsewhere", "note": at}
        else:
            try:
                part = CHECKS[key].part
                if part not in benches:
                    benches[part] = Bench(folder, engine, flow, part)
                got = hold(benches[part], key)
            except Exception as exc:  # noqa: BLE001 - one row's trouble never hides the others'
                got = {"row": key, "verdict": "the lab failed", "note": f"{type(exc).__name__}: {exc}"[:600], "at": traceback.format_exc()[-900:]}
        got = {"mesher": mesher, **got, "s": round(time.time() - t)}
        print(json.dumps(got, default=str), flush=True)
        with (folder / f"{mesher}.jsonl").open("a") as f:
            f.write(json.dumps(got, default=str) + "\n")


def table(folder: Path) -> str:
    """Row by mesher, the last verdict of each."""
    got: dict[str, dict[str, dict]] = {}
    for p in sorted([*folder.glob("*.jsonl"), *folder.glob("*/*.jsonl")]):                      # (a build has files of its own below)
        for line in p.read_text().splitlines():
            r = json.loads(line)
            got.setdefault(r["row"], {})[r["mesher"]] = r
    meshers = sorted({m for r in got.values() for m in r})

    def short(v: Any) -> str:
        return f"{v:.4g}" if isinstance(v, float) else str(v)
    out = ["| row | " + " | ".join(meshers) + " |", "|" + "---|" * (len(meshers) + 1)]
    for row in sorted(got):
        cells = ["-" if (r := got[row].get(m)) is None else r["verdict"] + (
            f" ({short(r['asked'])}: {short(r.get('built'))}, own {short(r.get('own'))})" if "asked" in r else "") for m in meshers]
        out.append(f"| {row} | " + " | ".join(cells) + " |")
    return "\n".join(out)


if __name__ == "__main__":
    if sys.argv[1] == "table":
        print(table(Path(sys.argv[2])))
    else:
        run(Path(sys.argv[1]), sys.argv[2], sys.argv[3:])
