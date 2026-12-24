# Responsibility: THE SIZES OF THE BUILD INSIDE OPUS'S OWN SCRIPT (the_pipeline step 7): the size field the build itself meshes by,
#   written down where the build stopped and made again on the script's copy of the part: size() says it at any point, use_sizes()
#   meshes by it.
# Owns: written (in the build), Sizes (in the box), field_at (what a field says at points), from_points (a field of the distance
#   from points).
# Boundaries: copied into each run's lib folder and imported by the jailed child too: numpy and gmsh, nothing of the app. It
#   chooses no size: what cannot be carried is said, with the reason.
# Collaborates with: engineer/gmsh_script.py (given), engineer/gmsh_sizes.py (makes the field), sandbox/picture_child.py (the room).
from __future__ import annotations

import base64
import re
from collections.abc import Sequence
from typing import Any

import numpy as np

#: every kind of field the build makes, with its numbers
KINDS = {"Constant": ("VIn", "VOut", "IncludeBoundary"), "Distance": ("Sampling",), "Restrict": ("IncludeBoundary",),
         "Threshold": ("SizeMin", "SizeMax", "DistMin", "DistMax", "StopAtDistMax", "Sigmoid"), "Min": (), "Max": (), "MathEval": (), "Param": (),
         "Box": ("XMin", "XMax", "YMin", "YMax", "ZMin", "ZMax", "VIn", "VOut", "Thickness"),
         "Ball": ("XCenter", "YCenter", "ZCenter", "Radius", "VIn", "VOut", "Thickness"),
         "Cylinder": ("XCenter", "YCenter", "ZCenter", "XAxis", "YAxis", "ZAxis", "Radius", "VIn", "VOut"),
         "Frustum": tuple(f"{k}{i}" for i in (1, 2) for k in ("X", "Y", "Z", "InnerR", "OuterR", "InnerV", "OuterV"))}
#: the kinds with formulas, and the kinds that read another field
SAYS = {"MathEval": ("F",), "Param": ("FX", "FY", "FZ")}
OF_ONE = ("Threshold", "Restrict", "Param")
#: the lists of the part's own entities a field stands on
STAND_ON = {"VolumesList": 3, "SurfacesList": 2, "CurvesList": 1}
OPTIONS = ("Mesh.MeshSizeFactor", "Mesh.MeshSizeMin", "Mesh.MeshSizeMax")
#: the build's own meshers: what the inside is multiplied by is measured for its filler
MESHERS = ("Mesh.Algorithm", "Mesh.Algorithm3D")
#: what gmsh answers where a field says nothing
NOTHING = 1e22


def field_at(gmsh, field: int, points: Any) -> Any:
    """What a size field says at points (mm), read by gmsh's own plugin: the points are put on the model as a body of
    their own for as long as it takes. A field that says nothing at a point gives gmsh's largest number there."""
    model, points = gmsh.model, np.asarray(points, dtype=float).reshape(-1, 3)
    if not len(points):
        return np.zeros(0)
    body = model.addDiscreteEntity(0)
    first = int(model.mesh.getMaxNodeTag()) + 1
    tags = np.arange(first, first + len(points))
    view = -1
    try:
        model.mesh.addNodes(0, body, tags.tolist(), points.ravel().tolist())
        model.mesh.addElementsByType(body, 15, [], tags.tolist())
        view = gmsh.view.add("sizes asked")
        gmsh.view.addHomogeneousModelData(view, 0, model.getCurrent(), "NodeData", tags.tolist(), np.zeros(len(points)).tolist())
        for k, v in (("MeshSizeField", int(field)), ("Component", 0), ("View", gmsh.view.getIndex(view))):
            gmsh.plugin.setNumber("MeshSizeFieldView", k, v)
        gmsh.plugin.run("MeshSizeFieldView")
        _kind, on, data, _t, _n = gmsh.view.getHomogeneousModelData(view, 0)
        out = np.full(len(points), np.inf)
        out[np.asarray(on, dtype=np.int64) - first] = np.asarray(data, dtype=float)
        return out
    finally:
        if view >= 0:
            gmsh.view.remove(view)
        model.mesh.clear([(0, body)])
        model.removeEntities([(0, body)])
        model.geo.remove([(0, body)])          # (gmsh's own geometry keeps it otherwise, and brings it back)


#: the points a field made here stands on, and the curve they were laid as: nothing of them is on the model any more
_LAID: dict[tuple[str, int], tuple[int, np.ndarray]] = {}


def from_points(gmsh, points: Any) -> int:
    """A field of the distance from `points`. gmsh measures it from what is on the model, and takes that once, when the field is
    first read: the points are put on it as the nodes of ONE curve of their own, the field is read, and the curve goes, so that
    none is meshed. (A point of the model for each of them comes off again only by a look at every edge of the part: 457 s and
    no end on an assembly of 10,500 faces, 24 Dec, and no build of it reached its first face. From gmsh's own geometry too:
    what is placed by hand is kept there, and it would come back with the next thing drawn in it.)"""
    model, points = gmsh.model, np.asarray(points, dtype=float).reshape(-1, 3)
    first = int(model.mesh.getMaxNodeTag()) + 1
    curve = model.addDiscreteEntity(1)
    try:
        model.mesh.addNodes(1, curve, list(range(first, first + len(points))), points.ravel().tolist())
        d = model.mesh.field.add("Distance")
        model.mesh.field.setNumbers(d, "CurvesList", [curve])
        model.mesh.field.setNumber(d, "Sampling", 0)          # (its nodes, and nothing between them)
        field_at(gmsh, d, points[:1])
    finally:
        model.mesh.clear([(1, curve)])
        model.removeEntities([(1, curve)])
        model.geo.remove([(1, curve)])
    _LAID[model.getCurrent(), int(d)] = int(curve), points
    return int(d)


def _stands_on(gmsh, t: int) -> tuple[list[list[int]], np.ndarray]:
    """What a distance field measures from: the part's own faces and edges, and points."""
    f = gmsh.model.mesh.field
    on = {name: [int(v) for v in f.getNumbers(t, name)] for name in ("SurfacesList", "CurvesList", "PointsList")}
    curve, points = _LAID.get((gmsh.model.getCurrent(), t), (0, np.zeros((0, 3))))
    if on["CurvesList"] != [curve]:             # (a field with this number made some other way)
        points = np.zeros((0, 3))
    elif len(points):
        on["CurvesList"] = []
    own = [gmsh.model.getValue(0, v, []) for v in on["PointsList"]]
    return [[STAND_ON[name], v] for name in ("SurfacesList", "CurvesList") for v in on[name]], np.vstack([points, np.reshape(own, (-1, 3))])


def _packed(points: np.ndarray) -> str:
    """Points in the text of a build's sizes (an assembly has a million of them)."""
    return base64.b64encode(points.astype("<f4").tobytes()).decode("ascii")


def _unpacked(text: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(text), dtype="<f4").reshape(-1, 3).astype(float)


def written(gmsh, top: int | None, inside: float = 1.0) -> dict[str, Any]:
    """The size field in force and the options beside it, as numbers and words; `inside`: what the build multiplies them by
    before it fills the volume. "why": it could not be written, and why."""
    f, rows = gmsh.model.mesh.field, {}
    got: dict[str, Any] = {"options": {k: float(gmsh.option.getNumber(k)) for k in (*OPTIONS, *MESHERS)}, "top": top, "why": "", "inside": float(inside)}

    def one(t: int) -> None:
        if t in rows:
            return
        kind = f.getType(t)
        if kind not in KINDS:
            raise ValueError(f"the build sizes by a field of gmsh's kind {kind}, which is not carried into a script")
        row: dict[str, Any] = {"kind": kind, "n": {k: float(f.getNumber(t, k)) for k in KINDS[kind]}, "of": [], "on": [], "points": "",
                               "says": {k: f.getString(t, k) for k in SAYS.get(kind, ())}}
        rows[t] = row
        if any(re.search(r"F\d", text) for text in row["says"].values()):
            raise ValueError("the build sizes by a formula over other fields, which is not carried into a script")
        if kind in ("Min", "Max"):
            row["of"] = [int(v) for v in f.getNumbers(t, "FieldsList")]
        elif kind in OF_ONE:
            row["of"] = [int(f.getNumber(t, "InField"))]
        if kind == "Param":                     # (the build's reading of a size far off the part: engines/gmsh/field_far.py)
            row["moved"] = {k: f.getString(t, k) for k in ("FX", "FY", "FZ")}
        if kind == "Distance":
            row["on"], points = _stands_on(gmsh, t)
            row["points"] = _packed(points)
        elif kind in ("Constant", "Restrict"):
            row["on"] = [[d, int(v)] for name, d in STAND_ON.items() for v in f.getNumbers(t, name)]
        for v in row["of"]:
            one(v)
    try:
        if top is not None:
            one(int(top))
    except Exception as exc:  # noqa: BLE001 - said to the script that asks
        got["why"] = str(exc) or type(exc).__name__
    return {**got, "fields": {str(k): v for k, v in rows.items()}}


class Sizes:
    """size() and use_sizes() of a script's room, worked out at the first question."""

    def __init__(self, gmsh, told: dict[str, Any], part: str, ents: np.ndarray, place: np.ndarray, tags: Any):
        self.g, self.told, self.part, self.named, self.tags = gmsh, told, part, (ents, place), tags
        self.rows = {int(k): v for k, v in told["fields"].items()}
        self.model, self.made, self.to = "", {}, {}
        self.by_body = {t for t, r in self.rows.items() if r["kind"] in ("Constant", "Restrict")}
        self.under: dict[int, frozenset[int]] = {}

    # -------------------------------------------------------------------------------------------------- at points
    def size(self, points: Any, on: Any = None) -> np.ndarray:
        """The element size (mm) the build has in force at each point (n, 3)."""
        self._can()
        X = np.asarray(points, dtype=float).reshape(-1, 3)
        was, model = self.g.model.getCurrent(), self.g.model
        try:
            self._open()
            out = np.full(len(X), np.inf)
            if self.told["top"] is not None and len(X):
                for hit, mine in self._groups(X, on):
                    out[mine] = np.minimum(out[mine], field_at(self.g, self._build(int(self.told["top"]), hit, self.made, self.to), X[mine]))
        finally:
            model.setCurrent(was)
        o = self.told["options"]
        return np.clip(out, o["Mesh.MeshSizeMin"], o["Mesh.MeshSizeMax"]) * (o["Mesh.MeshSizeFactor"] or 1.0)

    def _can(self) -> None:
        if self.told["why"]:
            raise RuntimeError(f"the build's sizes cannot be given here: {self.told['why']}")

    def _open(self) -> None:
        """The part as the build read it, in a model of its own: whatever the script did to its part, the sizes stand on this one."""
        model = self.g.model
        if self.model:
            return model.setCurrent(self.model)
        model.add("the sizes of the build")
        model.occ.importShapes(self.part)
        model.occ.synchronize()
        self.to = self._found()[0]
        self.model = model.getCurrent()
        self.bodies = [t for _d, t in model.getEntities(3)]
        self.box = np.array([model.getBoundingBox(3, t) for t in self.bodies], dtype=float).reshape(-1, 6)
        self.across = float(np.linalg.norm(np.ptp(self.box.reshape(-1, 3), axis=0))) if len(self.box) else 1.0
        self.up = {(3, v): {(3, v)} for v in self.bodies}
        for d in (2, 1):
            for _d, t in model.getEntities(d):
                self.up[(d, t)] = {(d, t)}.union(*(self.up.get((d + 1, int(o)), set()) for o in model.getAdjacencies(d, t)[0]))

    def _found(self) -> tuple[dict[tuple[int, int], int], list[str]]:
        """({the build's (dimension, number): its number in this model}, the names that are not in it any more)."""
        ents, place = self.named
        tags = self.tags(self.g, ents, place)
        tags.known()
        here = {(int(d), int(t)): p for (d, t), p in zip(tags.here[0], tags.here[1], strict=True)}
        near = 1e-5 * (float(np.linalg.norm(np.ptp(place[:, :3], axis=0))) or 1.0)
        out, gone = {}, []
        for (d, t), p in zip(ents.tolist(), place, strict=True):
            if d:
                name = f"{' EFP'[d]}{t}"
                k = tags.get(name)
                if k is not None and np.linalg.norm(here[(d, k)][:3] - p[:3]) <= near:
                    out[(d, t)] = k
                else:
                    gone.append(name)
        return out, gone

    def _groups(self, X: np.ndarray, on: Any) -> list[tuple[frozenset[int], np.ndarray]]:
        """(the by-body fields that speak, the points they speak at): a size of one part, face or edge speaks only there, and gmsh
        cannot tell whose a bare point is."""
        if not self.by_body:
            return [(frozenset(), np.arange(len(X)))]
        if on is None:
            whose = self._whose(X)
        else:
            names = [on] * len(X) if isinstance(on, str) or not isinstance(on, Sequence | np.ndarray) else list(on)
            if len(names) != len(X):
                raise ValueError(f"size: on is one name, or one for each of the {len(X)} points")
            by: dict[Any, list[int]] = {}
            for i, n in enumerate(names):
                by.setdefault(n if isinstance(n, str) else int(n), []).append(i)
            whose = [(self._named(n), np.array(rows)) for n, rows in by.items()]
        out: dict[frozenset[int], list[np.ndarray]] = {}
        for ent, mine in whose:
            out.setdefault(frozenset(t for t in self.by_body if self._speaks(self.rows[t], ent)), []).append(mine)
        return [(hit, np.concatenate(mine)) for hit, mine in out.items()]

    def _named(self, name: Any) -> tuple[int, int]:
        name = name if isinstance(name, str) else f"F{name}"
        d = " EFP".find(name[:1]) if name[1:].isdigit() else -1
        if d < 1 or (d, int(name[1:])) not in self.to:
            raise KeyError(f"size: on={name!r} is no part, face or edge of this part")
        return d, self.to[(d, int(name[1:]))]

    def _speaks(self, row: dict[str, Any], ent: tuple[int, int]) -> bool:
        mine = {(d, self.to.get((d, t))) for d, t in row["on"]}
        return ent in mine or bool(row["n"]["IncludeBoundary"] and self.up.get(ent, set()) & mine)

    def _whose(self, X: np.ndarray) -> list[tuple[tuple[int, int], np.ndarray]]:
        """((3, body), its points): by the boxes where they settle it, else by the CAD kernel, and a point in none is the nearest's."""
        if len(self.bodies) < 2 or len({frozenset(t for t in self.by_body if self._speaks(self.rows[t], (3, v))) for v in self.bodies}) < 2:
            return [((3, v), np.arange(len(X))) for v in self.bodies[:1]]
        slack, model = 1e-6 * self.across, self.g.model
        off = np.linalg.norm(np.maximum(0, np.maximum(self.box[None, :, :3] - X[:, None], X[:, None] - self.box[None, :, 3:])), axis=2)
        out: dict[int, list[int]] = {}
        for i, p in enumerate(X.tolist()):
            may = np.flatnonzero(off[i] <= off[i].min() + slack).tolist()
            if len(may) > 1:
                may = [k for k in may if model.isInside(3, self.bodies[k], p)] or self._nearest(p, may, slack)
            for k in may:
                out.setdefault(self.bodies[k], []).append(i)
        return [((3, v), np.array(rows)) for v, rows in out.items()]

    def _nearest(self, p: list[float], may: list[int], slack: float) -> list[int]:
        model, far = self.g.model, []
        for k in may:
            faces = [abs(int(f)) for _d, f in model.getBoundary([(3, self.bodies[k])], combined=False, oriented=False)]
            far.append(min(float(np.linalg.norm(np.subtract(model.getClosestPoint(2, f, p)[0], p))) for f in faces))
        return [k for k, d in zip(may, far, strict=True) if d <= min(far) + slack]

    # -------------------------------------------------------------------------------------------------- the fields again
    def _below(self, t: int) -> frozenset[int]:
        if t not in self.under:
            self.under[t] = frozenset({t} & self.by_body).union(*(self._below(k) for k in self.rows[t]["of"]))
        return self.under[t]

    def _build(self, t: int, hit: frozenset[int] | None, made: dict[Any, int], to: dict[tuple[int, int], int]) -> int:
        """This field on the model in hand. `hit`: the by-body fields that speak, said for a bare point; None: as the build has it."""
        key = (t, None if hit is None else self._below(t) & hit)
        if key in made:
            return made[key]
        f, row = self.g.model.mesh.field, self.rows[t]
        kind, n = row["kind"], dict(row["n"])
        of = [self._build(k, hit, made, to) for k in row["of"]]
        if hit is not None and t in self.by_body:
            if kind == "Restrict" and t in hit:
                made[key] = of[0]
                return of[0]
            size = (n["VIn"] if t in hit else n["VOut"]) if kind == "Constant" else NOTHING
            kind, n, row = "Constant", {"VIn": size, "VOut": size}, {**row, "on": [], "points": "", "says": {}}
        new = f.add(kind)
        for k, v in n.items():
            f.setNumber(new, k, v)
        for name, d in STAND_ON.items():
            if on := [to[(e, k)] for e, k in row["on"] if e == d and (e, k) in to]:
                f.setNumbers(new, name, on)
        for k, text in row["says"].items():
            f.setString(new, k, text)
        if kind in ("Min", "Max"):
            f.setNumbers(new, "FieldsList", of)
        elif of:
            f.setNumber(new, "InField", of[0])
        for k, v in (row.get("moved") or {}).items():
            f.setString(new, k, v)
        if kind == "Distance" and row["points"]:
            by_points = from_points(self.g, _unpacked(row["points"]))
            if row["on"]:
                least = f.add("Min")
                f.setNumbers(least, "FieldsList", [new, by_points])
                new = least
            else:
                new = by_points
        made[key] = new
        return new

    # -------------------------------------------------------------------------------------------------- to mesh by
    def use(self) -> float:
        """The same sizes put on the script's own model as it stands now, and the Mesh.MeshSizeFactor the build fills the inside at
        (its faces at the one set here). Prints the names the sizes no longer reach."""
        self._can()
        opt, to, gone = self.g.option.setNumber, *self._found()
        opt("Mesh.LcIntegrationPrecision", 1e-3)
        for k in ("ExtendFromBoundary", "FromPoints", "FromCurvature"):
            opt(f"Mesh.MeshSize{k}", 0)
        for k, v in self.told["options"].items():
            opt(k, v)
        fills = (self.told["options"]["Mesh.MeshSizeFactor"] or 1.0) * self.told["inside"]
        if self.told["top"] is None:
            print("use_sizes: the build has no size set on this part")
            return fills
        self.g.model.mesh.field.setAsBackgroundMesh(self._build(int(self.told["top"]), None, {}, to))
        asked = {f"{' EFP'[d]}{t}" for r in self.rows.values() for d, t in r["on"]}
        lost = [n for n in gone if n in asked]
        if lost:
            print(f"use_sizes: {', '.join(lost)} is not in the model as it stands now, so the sizes on it reach nothing here; "
                  "size(points) still says them", flush=True)
        return fills
