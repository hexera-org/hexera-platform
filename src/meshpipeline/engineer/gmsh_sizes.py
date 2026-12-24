# Responsibility: Carry the engineer's size commands out as gmsh's own size fields (Constant, Distance + Threshold, Box, Ball, MathEval, Restrict, Min, Max), and say for each command whether gmsh took it.
# Boundaries: runs inside a gmsh child; lengths are millimetres (the model is scaled to mm on load). It carries out
#             exactly what the commands say - it chooses no size of its own except the documented automatic
#             refinement, which the engineer switches on or off anywhere.
# Collaborates with: engineer/routes/gmsh_fea.py and engineer/routes/cfd_routes.py (call it), engineer/controls.py (the command shapes).
"""HOW THE COMMANDS BECOME ONE SIZE FIELD.

    base    = Min over parts of Constant(part's size)          - a part's own size through its volume
              (a part whose size is a graded/expression field "within" it takes that field instead)
              plus a blend off every face two parts share (the finer part's size growing into the coarser one)
    middle  = Max(base, every size asked COARSER than what is under it)   - Constant / Box / Ball / MathEval with 0
              outside (a cylinder or a cone region is a MathEval of how far a point is outside it: region_field)
    final   = Min(middle, every size asked FINER, every graded or expression size, automatic refinement)
              - each finer size grows away at the growth rate and stops where it reaches the size around it, from a
                face, an edge or a region in space alike; a grading whose far size is still finer than what is around
                it grows on from there at the same rate

Automatic refinement (on unless the engineer switches it off, anywhere): a curved face gets 2 pi r / points_per_circle, its
places that bend tighter than the rest of it their own (engineer/bends), a thin face half its measured thickness (two
elements through it), never finer than a tenth of its part's size but where a hole would fall flat at that; a face
whose own size would be within 5% of the size around it keeps that size. Every one of these numbers, the growth rate
and the size a part with none set grows back to, is told to the engineer before it decides (defaults_said).

A GRADED RAMP OWNS THE FACES IT CROSSES (live run 4, 16 Dec: a propeller tip graded smoothly to x=147, then stepped
0.20 -> 0.12 mm in a straight line at the CAD face seam, because the tip faces carried their own flat size): a size held
flat over a whole face (automatic refinement, a face's own size, a ramp that starts from a whole face) ends in a line
at that face's edge wherever a ramp passes through it. So where an explicit ramp (set_graded_size) reaches a face and
goes at least as fine there as that face's flat size, the flat size is left out and the ramp sizes the face - each
one said. A flat size finer than every ramp over its face (a hole the user wants finer) stays.

A FACE OR EDGE SIZED BY NAME IS THAT SIZE (holes sized on the card were built finer, because
automatic refinement wanted 12 elements round each and the finest size wins). Our own rule sizes only what nobody
sized: a named face leaves it, finer or coarser, and its row says what the rule would have taken. A finer size beside it, asked
or a neighbour's own, still grows into it at the growth rate, and the measured row says which. Automatic refinement switched on
for a face by name is asked too: there the finest wins.
"""
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

import numpy as np

from meshpipeline.cad.fork_map import shared
from meshpipeline.engineer import bends as BENDS
from meshpipeline.engineer.formula import for_gmsh
from meshpipeline.engineer.surface_detail import NamedSizes
from meshpipeline.engines.region_size import _f, growing_field, region_field
from meshpipeline.sandbox.picture_lib.part_sizes import field_at, from_points

#: the regions in space a size can be set in (engineer/controls.py checks their shapes)
REGION_KINDS = ("box", "sphere", "point", "cylinder", "cone")


#: automatic refinement's defaults (the engineer can change both with an auto_refinement command)
POINTS_PER_CIRCLE = 12
THROUGH_THICKNESS = 2
#: the points another Distance field must spare to be worth asking at every place gmsh sizes (_sampled): 0.3 s of laying them
WORTH_A_FIELD = 200_000
#: samples a Distance field takes per length of the size asked
SAMPLES_PER_SIZE = 2.5
#: faces whose bends one worker reads before it takes the next ones
BENDS_AT_ONCE = 16
#: automatic refinement never asks finer than this share of its part's size (a face set finer by name goes finer: the
#: route's defaults() tells the engineer so, with the size it means on this part)
AUTO_FLOOR_SHARE = 0.1
#: ... and leaves a face to the size around it when its own would be at least this share of it (no real refinement)
AUTO_SKIP_SHARE = 0.95
#: the growth rate when the engineer sets none (sizes grow about 1.2-1.5x per element; set_growth changes it, and the
#: route's defaults() states it)
DEFAULT_GROWTH = 1.3
#: with no part size set, a finer size grows back to the part's diagonal over this (the route's defaults() says the
#: size it is on this part; set_size on 'all' or a part replaces it)
BASE_DIVISIONS = 10
HUGE = 1.0e9
#: a ramp from a face this many of its own elements across is flat long enough to show as a line where it ends
PLATEAU_ROWS = 20


def _in_space(ref: Any) -> bool:
    """A region with a size of its own in space (a bare point is no region: its distance is measured from it)."""
    return isinstance(ref, dict) and (any(k in ref for k in ("box", "sphere", "cylinder", "cone"))
                                      or bool(ref.get("point") and ref.get("radius_mm")))


def _said(refs: Any) -> str:
    """Places as they are said: a face or an edge by its id, a region by what it is."""
    names = [str(r) if not isinstance(r, dict) else f"the {_ref_kind(r)[0]} region" for r in refs or []]
    many = {n: names.count(n) for n in dict.fromkeys(names)}
    return ", ".join(n if k == 1 else f"{k} {n.removeprefix('the ')}s" for n, k in many.items())


def _ref_kind(ref: Any) -> tuple[str, Any]:
    if isinstance(ref, dict):
        for key in REGION_KINDS:
            if key in ref:
                return key, ref
        return "unknown", ref
    s = str(ref)
    if s == "all":
        return "all", None
    if len(s) > 1 and s[0] in "PFE" and s[1:].isdigit():
        return {"P": "part", "F": "face", "E": "edge"}[s[0]], int(s[1:])
    return "unknown", ref


def unset_base_mm(diag_mm: Any) -> float:
    """The size a finer size grows back to on a part with no size of its own: its diagonal / BASE_DIVISIONS (mm)."""
    return float(diag_mm or 1.0) / BASE_DIVISIONS


def defaults_said(diag_mm: Any) -> dict[str, Any]:
    """WHAT THE SIZER DOES WITH WHAT IS LEFT UNSET, as the routes tell the engineer before it decides (look_engines:
    defaults_when_unset; re-audit end_to_end R8): every number the sizer uses of its own, with the size it means on
    this part and the command that changes it."""
    base = unset_base_mm(diag_mm) if diag_mm else None
    here = f"{base:.4g} mm here (the part's diagonal / {BASE_DIVISIONS})" if base else \
        f"the part's diagonal / {BASE_DIVISIONS}"
    return {
        "automatic_refinement": {
            "on": True, "points_per_circle": POINTS_PER_CIRCLE, "elements_through_thickness": THROUGH_THICKNESS,
            "finest_share_of_part_size": AUTO_FLOOR_SHARE, "skips_face_at_share_of_size_around": AUTO_SKIP_SHARE,
            "words": (f"a curved face gets 2 pi r / {POINTS_PER_CIRCLE} (its places that bend tighter than the rest get their "
                      f"own), a thin face its wall / {THROUGH_THICKNESS}, never finer than {AUTO_FLOOR_SHARE:g} of its part's "
                      "size, except that a hole or a pin stays round whatever its size. It sizes only faces nobody sized: a face or "
                      "edge sized by name is built at that size, finer or coarser than this rule. Where the user's own size is "
                      "coarser than it, build it as asked and say once, in a few words, what it costs (about how many elements "
                      "are left round the hole or through the wall). A "
                      f"face whose own size would be {AUTO_SKIP_SHARE:g} or more of the size around it keeps that "
                      "size. set_automatic_refinement changes points_per_circle and elements_through_thickness, or "
                      "switches it off")},
        "growth": {"rate": DEFAULT_GROWTH, "words": f"sizes grow {DEFAULT_GROWTH:g}x per element away from a finer "
                                                     "place unless set_growth sets another rate"},
        "base_size": {"value_mm": round(base, 4) if base else None, "words": (
            "no part size unless set_size sets one ('all' or a part): with none, a finer size and automatic "
            f"refinement grow back to {here}")},
    }


class Sizer:
    """Builds the background field from the commands, one command at a time, recording what became of each."""

    def __init__(self, gmsh, scene: dict[str, Any]):
        self.g = gmsh
        self.f = gmsh.model.mesh.field
        self.scene = scene
        self.vols = [t for _d, t in gmsh.model.getEntities(3)]
        self.part_faces = {int(p["tag"]): [int(f[1:]) for f in p["faces"]] for p in scene["parts"]}
        self.face = {int(f["tag"]): f for f in scene["faces"]}
        self.edge = {int(e["tag"]): e for e in scene["edges"]}
        self.applied: list[dict[str, Any]] = []
        self.growth = DEFAULT_GROWTH
        self.base: dict[int, tuple[float, str]] = {}
        self.replaced: dict[int, int] = {}       # part tag -> the field that sizes it instead of its Constant
        self.finer: list[int] = []
        self.coarser: list[int] = []
        self.auto: dict[int, bool] = {}           # face tag -> automatic refinement on/off
        self.ppc = POINTS_PER_CIRCLE
        self.through = THROUGH_THICKNESS
        self.ramps: list[dict[str, Any]] = []     # the explicit graded ramps, measured before any face size is set
        self.said: dict[int, float] = {}          # face tag -> a coarser size asked on it
        self.auto_said_on: set[int] = set()       # faces the engineer switched automatic refinement on by name
        self.by_name: dict[int, dict[str, Any]] = {}   # face tag -> its own size command: {size, row}
        self.bends: dict[tuple[int, float, float], BENDS.Bend | None] = {}
        self.on_edges: dict[int, tuple[int, float]] = {}   # edge tag -> (field, size) asked by name, 0 elsewhere (over the automatic ones)

    # -- small helpers -------------------------------------------------------------------------------------------
    def _done(self, c: dict, done: bool, note: str = "") -> None:
        self.applied.append({"id": c.get("id"), "op": c.get("op"), "done": bool(done), "note": note})

    def _owner_base(self, faces: Sequence[int] = (), curves: Sequence[int] = (), vols: Sequence[int] = ()) -> float:
        owners = set(vols)
        for s in faces:
            owners.update(int(p[1:]) for p in self.face.get(s, {}).get("parts", []))
        for c in curves:
            owners.update(int(p[1:]) for p in self.edge.get(c, {}).get("parts", []))
        sizes = [self.base[v][0] for v in owners if v in self.base]
        if sizes:
            return max(sizes)
        return max((b for b, _ in self.base.values()), default=unset_base_mm(self.scene.get("diag_mm")))

    def _sampling(self, dim: int, tags: list[int], size: float) -> int:
        span = 0.0
        for t in tags:
            x0, y0, z0, x1, y1, z1 = self.g.model.getBoundingBox(dim, t)
            span = max(span, math.dist((x0, y0, z0), (x1, y1, z1)))
        cap = 2000 if dim == 1 else 300
        return int(min(cap, max(20, SAMPLES_PER_SIZE * span / max(size, 1e-9))))

    def _distance(self, refs: list[Any]) -> tuple[int | None, list[int], list[int], list[int], float]:
        """A Distance field from parts, faces, edges and points named in refs; returns (field, faces, curves,
        volumes, extent). (A region in space has its own distance: _from_regions.)"""
        faces, curves, vols, points = [], [], [], []
        for r in refs:
            if _in_space(r):
                continue
            kind, v = _ref_kind(r)
            if kind == "part":
                vols.append(v)
                faces += self.part_faces.get(v, [])
            elif kind == "face":
                faces.append(v)
            elif kind == "edge":
                curves.append(v)
            elif kind == "point":
                tag = self.g.model.occ.addPoint(*[float(x) for x in v["point"]])
                points.append(tag)
            elif kind == "all":
                vols += self.vols
                for vv in self.vols:
                    faces += self.part_faces.get(vv, [])
        if points:
            self.g.model.occ.synchronize()
        if not (faces or curves or points):
            return None, [], [], [], 0.0
        d = self.f.add("Distance")
        if faces:
            self.f.setNumbers(d, "SurfacesList", sorted(set(faces)))
        if curves:
            self.f.setNumbers(d, "CurvesList", sorted(set(curves)))
        if points:
            self.f.setNumbers(d, "PointsList", points)
        return d, sorted(set(faces)), sorted(set(curves)), sorted(set(vols)), 0.0

    def _threshold(self, dist: int, near: float, far: float, d_min: float, d_max: float, stop: bool) -> int:
        th = self.f.add("Threshold")
        self.f.setNumber(th, "InField", dist)
        self.f.setNumber(th, "SizeMin", float(near))
        self.f.setNumber(th, "SizeMax", float(far))
        self.f.setNumber(th, "DistMin", float(d_min))
        self.f.setNumber(th, "DistMax", float(max(d_max, d_min + 1e-9)))
        if stop:
            self.f.setNumber(th, "StopAtDistMax", 1)
        return th

    def _restrict(self, field: int, vols: list[int]) -> int:
        r = self.f.add("Restrict")
        self.f.setNumber(r, "InField", field)
        self.f.setNumbers(r, "VolumesList", vols)
        faces = sorted({s for v in vols for s in self.part_faces.get(v, [])})
        if faces:
            self.f.setNumbers(r, "SurfacesList", faces)
        try:
            self.f.setNumber(r, "IncludeBoundary", 1)
        except Exception:      # noqa: BLE001 - an older gmsh without the option restricts to the volumes as listed
            pass
        return r

    def _region(self, ref: dict, inside: float, outside: float, thickness: float) -> int:
        return region_field(self.f, ref, inside, outside, thickness)

    def _from_regions(self, refs: list[Any], d: int | None) -> int | None:
        """How far a point is from the nearest of `refs`' regions in space (0 inside) and from distance field `d` (roller
        race, 22 Dec: a grading from six boxes round the contacts was dropped, "starts from nothing in this model")."""
        far = [self._region(r, 0.0, HUGE, HUGE) for r in refs if _in_space(r)]
        if not far:
            return d
        fields = far + ([d] if d is not None else [])
        if len(fields) == 1:
            return fields[0]
        least = self.f.add("Min")
        self.f.setNumbers(least, "FieldsList", fields)
        return least

    def _on_only(self, field: int, faces: list[Any] | None, size: float) -> int:
        """A region's size where it lies on these faces alone (every one when none is named), growing away from both."""
        on = [int(str(f)[1:]) for f in faces or [] if int(str(f)[1:]) in self.face]
        if not on:
            return field
        d = self.f.add("Distance")
        self.f.setNumbers(d, "SurfacesList", on)
        both = self.f.add("Max")
        self.f.setNumbers(both, "FieldsList", [field, self._threshold(self._sampled(d, on, [], size), size, HUGE, 0.0,
                                                                      self._grow(size, HUGE), False)])
        return both

    def _grow(self, size: float, around: float) -> float:
        return max(around - size, 0.0) / max(self.growth - 1.0, 1e-6)

    def _back(self, size: float, around: float) -> str:
        """How a finer size goes back to the one around it, said."""
        return (f"growing back to the {around:.4g} mm around it over {self._grow(size, around):.3g} mm "
                f"({self.growth:g}x per element)")

    # -- which ramp owns a face ----------------------------------------------------------------------------------
    def _box(self, dim: int, tag: int) -> tuple[float, ...]:
        try:
            return tuple(float(v) for v in self.g.model.getBoundingBox(dim, tag))
        except Exception:      # noqa: BLE001 - an entity gmsh does not know has no box
            return ()

    @staticmethod
    def _to_box(p: Sequence[float], b: Sequence[float]) -> float:
        return math.sqrt(sum(max(0.0, b[i] - p[i], p[i] - b[i + 3]) ** 2 for i in range(3)))

    def _ramp_spec(self, c: dict) -> dict[str, Any] | None:
        """An explicit ramp's sources (their boxes) and its sizes, before any field is made."""
        faces, curves, boxes = set(), set(), []
        for r in c.get("from") or []:
            kind, v = _ref_kind(r)
            if kind == "face" and v in self.face:
                faces.add(v)
                boxes.append(self._box(2, v))
            elif kind == "edge" and v in self.edge:
                curves.add(v)
                boxes.append(self._box(1, v))
            elif kind == "part" and v in self.vols:
                for s in self.part_faces.get(v, []):
                    faces.add(s)
                    boxes.append(self._box(2, s))
            elif kind == "point":
                p = [float(x) for x in v["point"]]
                boxes.append((*p, *p))
        boxes = [b for b in boxes if len(b) == 6]
        try:
            near, far, over = float(c["near_mm"]), float(c["far_mm"]), float(c["over_mm"])
        except (KeyError, TypeError, ValueError):
            return None
        if not boxes or far <= near or c.get("within"):
            return None
        over = max(over, (far - near) / max(self.growth - 1.0, 1e-6))
        return {"id": str(c.get("id") or ""), "faces": faces, "curves": curves, "boxes": boxes, "near": near,
                "far": far, "over": over, "from": [str(r) for r in c.get("from") or [] if not isinstance(r, dict)]}

    def _over_face(self, ramp: dict[str, Any], s: int) -> tuple[float, float] | None:
        """The ramp's finest and coarsest size over face s (box distances), or None where it does not reach."""
        fb = self._box(2, s)
        if len(fb) != 6:
            return None
        dmin = min(math.sqrt(sum(max(0.0, b[i] - fb[i + 3], fb[i] - b[i + 3]) ** 2 for i in range(3)))
                   for b in ramp["boxes"])
        if dmin >= ramp["over"]:
            return None
        corners = [(fb[0 + 3 * i], fb[1 + 3 * j], fb[2 + 3 * k]) for i in (0, 1) for j in (0, 1) for k in (0, 1)]
        dmax = max(min(self._to_box(p, b) for b in ramp["boxes"]) for p in corners)

        def at(d: float) -> float:
            return ramp["near"] + (ramp["far"] - ramp["near"]) * min(d, ramp["over"]) / ramp["over"]
        return at(dmin), at(dmax)

    def _owner(self, s: int, flat: float, *, but: str = "") -> tuple[dict[str, Any], tuple[float, float]] | None:
        """The explicit ramp that crosses face s and goes at least as fine there as `flat`, if any: that ramp sizes
        the face, and a flat size on it would only end in a line at the face's edge."""
        for ramp in self.ramps:
            if ramp["id"] == but or s in ramp["faces"]:
                continue
            span = self._over_face(ramp, s)
            if span and span[0] <= flat * 1.0001:
                return ramp, span
        return None

    @staticmethod
    def _ramp_words(ramp: dict[str, Any]) -> str:
        return f"the ramp from {', '.join(ramp['from'][:6])}{' …' if len(ramp['from']) > 6 else ''}"

    # -- the commands --------------------------------------------------------------------------------------------
    def run(self, controls: list[dict[str, Any]]) -> int | None:
        # (the whole part's, then a part's, then a face's: a place's own stands whichever was set last - 22 Dec, a base
        # size set after a part's own took that part with it)
        widest = {"all": 0, "part": 1}
        controls = sorted(controls, key=lambda c: min((widest.get(_ref_kind(r)[0], 2) for r in c.get("where") or ["all"]),
                                                      default=0))
        for c in controls:
            if c.get("op") == "growth":
                self.growth = float(c["rate"])
                self._done(c, True, f"sizes grow {self.growth:g}x per element away from a finer place")
        # part sizes first, so every other size knows what is under it
        for c in controls:
            if c.get("op") != "size":
                continue
            for r in c.get("where") or []:
                kind, v = _ref_kind(r)
                if kind == "all":
                    for vv in self.vols:
                        self.base[vv] = (float(c["size_mm"]), str(c.get("id")))
                elif kind == "part" and v in self.vols:
                    self.base[v] = (float(c["size_mm"]), str(c.get("id")))
        for v in self.vols:
            self.auto[v] = True
        # the explicit ramps first, so a face size knows whether a ramp already runs through its face
        for c in controls:
            if c.get("op") == "graded_size":
                spec = self._ramp_spec(c)
                if spec:
                    self.ramps.append(spec)
        # (whether each face is refined by itself, and to how many elements round a circle and through its wall: a place
        # named on its own has its own, 22 Dec - one hole at 48 took every hole on the part with it)
        face_auto = dict.fromkeys(self.face, True)
        self.turns: dict[int, float] = dict.fromkeys(self.face, float(self.ppc))
        self.walls: dict[int, float] = dict.fromkeys(self.face, float(self.through))
        level_scale = 1.0
        for c in controls:
            op = c.get("op")
            if op == "size":
                self._size(c)
            elif op == "graded_size":
                self._graded(c)
            elif op == "expression_size":
                self._expression(c)
            elif op == "auto_refinement":
                on = bool(c.get("on"))
                if c.get("level_scale"):
                    level_scale = float(c["level_scale"])
                touched = 0
                for r in c.get("where") or ["all"]:
                    kind, v = _ref_kind(r)
                    faces = (list(self.face) if kind == "all" else self.part_faces.get(v, []) if kind == "part"
                             else [v] if kind == "face" else [])
                    for s in faces:
                        face_auto[s] = on
                        self.turns[s] = float(c.get("points_per_circle") or self.turns[s])
                        self.walls[s] = float(c.get("elements_through_thickness") or self.walls[s])
                        touched += 1
                        if on and kind == "face":
                            self.auto_said_on.add(s)
                        else:
                            self.auto_said_on.discard(s)
                self._done(c, touched > 0, f"automatic refinement {'on' if on else 'off'} on {touched} face(s)"
                           if touched else "names no face or part of this model")
        if level_scale > 0 and abs(level_scale - 1.0) > 1e-9:
            # A MESH FAMILY'S LEVEL (application/version_service, 19 Dec lab plate: the coarse level took 2.5 mm on its
            # 5 mm faces from "half the wall" while the medium took none, and came out with more cells than the
            # medium): the automatic sizes step with the level, as every size the family sets does
            self.turns = {s: n / level_scale for s, n in self.turns.items()}
            self.walls = {s: n / level_scale for s, n in self.walls.items()}
        auto_fields = self._automatic(face_auto)
        return self._combine(auto_fields)

    def _size(self, c: dict) -> None:
        size = float(c["size_mm"])
        notes = []
        any_done = False
        named: list[int] = []
        for r in c.get("where") or []:
            kind, v = _ref_kind(r)
            if kind in ("all", "part"):
                any_done = any_done or kind == "all" or v in self.vols
                notes.append(f"{'every part' if kind == 'all' else r} at {size:g} mm")
                continue
            if kind in REGION_KINDS:
                under = self._owner_base()
                if size < under or c.get("only_finer"):
                    # (past its edge it grows at the growth rate until the size around it is finer: going to HUGE over the
                    # distance the size around needs jumped three times in one element, and made bad ones)
                    self.finer.append(self._on_only(self._region(v, size, HUGE, self._grow(size, HUGE)), c.get("only_on"), size))
                else:
                    self.coarser.append(self._region(v, size, 0.0, 0.0))
                any_done = True
                notes.append(f"the {kind} region at {size:g} mm" + (f", {self._back(size, under)}" if size < under else ""))
                continue
            if kind not in ("face", "edge"):
                notes.append(f"{r!r} is not a part, face or edge of this model")
                continue
            faces = [v] if kind == "face" else []
            curves = [v] if kind == "edge" else []
            if (kind == "face" and v not in self.face) or (kind == "edge" and v not in self.edge):
                notes.append(f"{r} is not in this model")
                continue
            under = self._owner_base(faces=faces, curves=curves)
            owned = self._owner(v, size) if kind == "face" and size < under else None
            if owned:
                ramp, (lo, hi) = owned
                notes.append(f"{r} at {size:g} mm left to {self._ramp_words(ramp)}, which crosses it at "
                             f"{lo:.3g}-{hi:.3g} mm (a flat size there would end in a line at its edge)")
                any_done = True
                continue
            if size < under:
                d, *_ = self._distance([r])
                if d is None:
                    continue
                d = self._sampled(d, faces, curves, size)
                self.finer.append(self._threshold(d, size, under, 0.0, self._grow(size, under), True))
            else:
                const = self.f.add("Constant")
                self.f.setNumber(const, "VIn", size)
                self.f.setNumber(const, "VOut", 0.0)
                self.f.setNumbers(const, "SurfacesList" if faces else "CurvesList", faces or curves)
                try:
                    self.f.setNumber(const, "IncludeBoundary", 1)
                except Exception:      # noqa: BLE001
                    pass
                self.coarser.append(const)
                self.said.update(dict.fromkeys(faces, size))
            if faces:
                named.append(v)
            else:
                on = self.f.add("Constant")
                self.f.setNumber(on, "VIn", size)
                self.f.setNumber(on, "VOut", 0.0)
                self.f.setNumbers(on, "CurvesList", curves)
                self.on_edges[v] = (on, size)
            any_done = True
            notes.append(f"{r} at {size:g} mm, " + (self._back(size, under) if size < under else
                                                    f"not finer than the {under:g} mm around it"))
        self._done(c, any_done, "; ".join(notes))
        self.by_name.update({v: {"size": size, "row": self.applied[-1]} for v in named})

    def _graded(self, c: dict) -> None:
        src = list(c.get("from") or [])
        near_asked = float(c.get("near_mm") or 0.0)
        # a ramp FROM a whole face is flat across that face: where another ramp already runs through that face at
        # least as fine, this one's flat start is left out there (the same rule as a face's own size)
        left = []
        for r in list(src):
            kind, v = _ref_kind(r)
            if kind == "face" and v in self.face:
                # (strictly finer: two ramps of the same size from neighbouring faces keep both)
                owned = self._owner(v, near_asked * 0.999, but=str(c.get("id") or ""))
                if owned:
                    src.remove(r)
                    left.append(f"{r} (left to {self._ramp_words(owned[0])}, {owned[1][0]:.3g}-{owned[1][1]:.3g} mm "
                                "there)")
        if left and not src:
            self._done(c, True, "every place it starts from is already graded by another ramp: "
                                + "; ".join(left))
            return
        c = {**c, "from": src}
        d, faces, curves, vols, _ = self._distance(src)
        near, far, over = float(c["near_mm"]), float(c["far_mm"]), float(c["over_mm"])
        # ONE SMOOTH RAMP, NEVER STEEPER THAN THE GROWTH LIMIT (live run 3, 15 Dec: 0.51 -> 0.30 -> 0.15 mm in bands
        # 1-2 elements wide at a propeller tip): a size that changes by (far - near) needs (far - near) / (growth - 1)
        # of distance at the growth rate; a shorter over_mm is stretched to that and said
        need = abs(far - near) / max(self.growth - 1.0, 1e-6)
        stretched = need > over * 1.0001
        over = max(over, need)
        if d is not None:
            d = self._sampled(d, faces, curves, min(near, far))
        d = self._from_regions(src, d)
        if d is None:
            self._done(c, False, "the grading starts from nothing in this model")
            return
        within = [v for r in c.get("within") or [] for kind, v in [_ref_kind(r)] if kind == "part" and v in self.vols]
        th = self._threshold(d, near, far, float(c.get("start_mm") or 0.0), over, stop=not within)
        if within:
            field = self._restrict(th, within)
            for v in within:
                self.replaced[v] = field
            self._done(c, True, f"{near:g} mm at {_said(c.get('from'))} to {far:g} mm "
                                f"{over:g} mm away, through {', '.join(f'P{v}' for v in within)}")
        else:
            self.finer.append(th)
            # A GRADING THAT ENDS FINER THAN WHAT IS AROUND IT GROWS ON at the growth rate, as every finer size does: it
            # stopped dead at over_mm and the next element took the body's size
            under = self._owner_base(faces=faces, curves=curves, vols=vols)
            start = max(over, float(c.get("start_mm") or 0.0))
            goes_on = near <= far < under
            if goes_on:
                self.finer.append(self._threshold(d, far, under, start, start + self._grow(far, under), True))
            # FLAT ACROSS A LONG FACE: a ramp from a whole face holds `near` over all of it and climbs from its edges,
            # which shows as a line there - said, with the way out
            long = [s for s in faces if (b := self._box(2, s)) and len(b) == 6
                    and math.dist(b[:3], b[3:]) > PLATEAU_ROWS * near]
            plateau = ""
            if long:
                span = max(math.dist(b[:3], b[3:]) for s in long if len(b := self._box(2, s)) == 6)
                plateau = (f"; it is flat at {near:g} mm across {', '.join(f'F{s}' for s in long[:6])} (up to "
                           f"{span:.3g} mm) and climbs from their edges, which can show as a line there: to taper "
                           "toward an end, grade from that end (its end faces, edges or a point)")
            self._done(c, True, f"{near:g} mm at {_said(c.get('from'))} growing to {far:g} mm "
                                f"{over:g} mm away" + (f" (over_mm stretched to {over:.3g} mm: the growth rate "
                                                       f"{self.growth:g} allows no steeper change)" if stretched else "")
                                + (f", then {self._back(far, under)}" if goes_on else "")
                                + plateau + (f"; not from {'; '.join(left)}" if left else ""))

    def _expression(self, c: dict) -> None:
        m = self.f.add("MathEval")
        try:
            self.f.setString(m, "F", for_gmsh(str(c["expression"])))
        except Exception as exc:      # noqa: BLE001 - a formula that does not read, or gmsh's own refusal, goes back
            self._done(c, False, f"gmsh refused the expression: {exc}")
            return
        within = [v for r in c.get("within") or [] for kind, v in [_ref_kind(r)] if kind == "part" and v in self.vols]
        if within:
            field = self._restrict(m, within)
            for v in within:
                self.replaced[v] = field
        else:
            self.finer.append(m)
        self._done(c, True, f"size = {c['expression']} (mm, x y z in mm)"
                            + (f" through {', '.join(f'P{v}' for v in within)}" if within else ""))

    def _corners(self, faces: list[int], spacing: float) -> tuple[list[int], set[int]]:
        """(the faces to sample, the corner points standing for the faces smaller than `spacing`)."""
        big, small = [], set()
        for s in faces:
            x = self.g.model.getBoundingBox(2, s)
            pts = {int(t) for _d, t in self.g.model.getBoundary([(2, s)], oriented=False, recursive=True)} \
                if math.dist(x[:3], x[3:]) < spacing else set()
            if pts:
                small |= pts
            else:
                big.append(s)
        return big, small

    def _sampled(self, d: int, faces: list[int], curves: list[int], size: float) -> int:
        """Distance field `d`, sampled finely enough for `size`; returns the field that gives the distance.
        EACH FACE AT ITS OWN SAMPLING (mesh hunt, 22 Dec): gmsh samples every face of a field at the field's one
        Sampling, and fills each triangle of the face's drawing at it. On a box of six pocketed panels one 848 mm panel
        asked 204 a way, 1,251 pocket faces got the same, 663 million points: 24 GB gone before a curve was meshed, and
        the kill was said as "no progress". The faces go in fields by the sampling their own span needs (the same
        spacing), and the least of those distances is the distance - where that spares WORTH_A_FIELD points: one long
        face among 33 small holes had all of them sampled as itself, 3 s before a curve was meshed.
        A FACE SMALLER THAN THE SPACING IS ITS CORNERS (22 Dec: a torus sliver 0.0015 mm across, which OpenCascade
        cannot draw, took 24 GB on its own): they give the distance as well as any sample of it would."""
        faces, small = self._corners(faces, size / SAMPLES_PER_SIZE)
        if small:
            self.f.setNumbers(d, "SurfacesList", faces)
            self.f.setNumbers(d, "PointsList", sorted({int(x) for x in self.f.getNumbers(d, "PointsList")} | small))
        if not (faces or curves):
            return d
        n = self._sampling(2 if faces else 1, faces or curves, size)
        self.f.setNumber(d, "Sampling", n)
        by: dict[int, list[int]] = {}
        for s in faces:
            k = 20
            while k < self._sampling(2, [s], size):
                k *= 2
            by.setdefault(min(k, n), []).append(s)
        if len(faces) * n * n - sum(len(of) * k * k for k, of in by.items()) < WORTH_A_FIELD:
            return d
        fields = [d]
        for i, k in enumerate(sorted(by)):
            if i:
                fields.append(self.f.add("Distance"))
            self.f.setNumbers(fields[-1], "SurfacesList", by[k])
            self.f.setNumber(fields[-1], "Sampling", k)
        if curves:
            self.f.setNumbers(d, "CurvesList", [])
            fields.append(self.f.add("Distance"))
            self.f.setNumbers(fields[-1], "CurvesList", curves)
            self.f.setNumber(fields[-1], "Sampling", self._sampling(1, curves, size))
        least = self.f.add("Min")
        self.f.setNumbers(least, "FieldsList", fields)
        return least

    def _automatic(self, face_auto: dict[int, bool]) -> list[int]:
        fields = []
        self.auto_rows: list[dict[str, Any]] = []
        self.bent_rows: list[dict[str, Any]] = []      # the tight places of a face, in boxes, with their own size
        self.ramp_owned: dict[str, list[str]] = {}
        # ONE FIELD PER SIZE, NOT PER FACE (17 Dec, a 255-face SolidWorks IGES: a Distance field for each of ~200
        # faces, every one asked at every point gmsh sized, meshed 101 edges in 529 s and never finished; the faces
        # that take the same size from the same ceiling share one field, which sizes them exactly the same)
        groups: dict[tuple[float, float], list[int]] = {}
        # (the places of a face that bend tighter than the rest of it, by the size around them and the step of their size)
        tight: dict[tuple[float, int], list[tuple[int, float, Any]]] = {}
        gave_way: dict[int, dict[tuple[float, str], list[int]]] = {}
        self._read_bends([s for s, on in face_auto.items() if on])
        for s, on in face_auto.items():
            if not on:
                continue
            asked = None if s in self.auto_said_on else self.by_name.get(s)
            if asked:
                rule = self._own_rule(s)
                if rule and rule[0] < asked["size"] * AUTO_SKIP_SHARE:
                    gave_way.setdefault(id(asked["row"]), {}).setdefault((round(rule[0], 3), rule[1](asked["size"])), []).append(s)
                continue
            under = self._owner_base(faces=[s])
            rule, bend = self._own_rule(s, whole=True), self._bend(s)
            places = [(h, at) for h, at in bend.places if h < min(under, rule[0] if rule else under) * AUTO_SKIP_SHARE] if bend else []
            if not rule and not places:
                continue
            size = min([h for h, _at in places] + ([rule[0]] if rule else []))
            owned = None if s in self.auto_said_on else self._owner(s, size)
            if owned:
                self.ramp_owned.setdefault(owned[0]["id"], []).append(f"F{s}")
                continue
            if rule:
                groups.setdefault((rule[0], under), []).append(s)
            for h, at in places:
                tight.setdefault((under, math.floor(BENDS.STEPS * math.log2(h))), []).append((s, h, at))
        for a in {id(n["row"]): n["row"] for n in self.by_name.values()}.values():
            for (rule_mm, cost), faces in sorted(gave_way.get(id(a), {}).items()):
                a["note"] += (f"; {', '.join(f'F{s}' for s in faces[:12])}{' …' if len(faces) > 12 else ''} as asked, over automatic "
                              f"refinement's own {rule_mm:.3g} mm: {cost}")
        for (size, under), faces in like_sizes(groups).items():
            self.auto_rows += [{"face": f"F{s}", "size_mm": round(size, 4)} for s in faces]
            d = self.f.add("Distance")
            self.f.setNumbers(d, "SurfacesList", faces)
            d = self._sampled(d, faces, [], size)
            fields.append(self._threshold(d, size, under, 0.0, self._grow(size, under), True))
        for (under, _k), of in tight.items():
            size = min(h for _s, h, _at in of)
            fields.append(self._threshold(from_points(self.g, np.vstack([at for _s, _h, at in of])), size, under, 0.0,
                                          self._grow(size, under), True))
            self.bent_rows += [{"face": f"F{s}", "size_mm": round(size, 4), "at": BENDS.boxes(at, size)} for s, _h, at in of]
        for rid, owned_faces in self.ramp_owned.items():
            ramp = next(r for r in self.ramps if r["id"] == rid)
            self.applied.append({"id": "automatic", "op": "auto_refinement", "done": True, "note": (
                f"automatic refinement left off {len(owned_faces)} face(s) {self._ramp_words(ramp)} crosses "
                f"({', '.join(owned_faces[:12])}{' …' if len(owned_faces) > 12 else ''}): the ramp sizes them, so "
                "no face ends in a line at its edge (switch it on by face name to keep it there)")})
        if self.auto_rows:
            # SAID, so the engineer knows what else sizes its faces (live run 3: a propeller blade's faces each took
            # one size from their own median wall - steps at every face seam the engineer's gradings could not
            # smooth, because the finest size wins)
            rows = sorted(self.auto_rows, key=lambda r: r["size_mm"])
            shown = ", ".join(f"{r['face']} {r['size_mm']:g} mm" for r in rows[:12])
            self.applied.append({"id": "automatic", "op": "auto_refinement", "done": True, "note": (
                f"automatic refinement sized {len(rows)} face(s) on its own, one size per face (curvature or half "
                f"its median wall): {shown}{' …' if len(rows) > 12 else ''}. The finest size wins, so on a part "
                "whose wall tapers across several faces these sizes step at each face seam: switch it off there "
                "(set_automatic_refinement) and grade from the thin end (set_graded_size) for one smooth ramp")})
        if self.bent_rows:
            least: dict[str, float] = {}
            for r in self.bent_rows:
                least[r["face"]] = min(r["size_mm"], least.get(r["face"], math.inf))
            shown = ", ".join(f"{f} {mm:g} mm" for f, mm in sorted(least.items(), key=lambda x: x[1])[:12])
            self.applied.append({"id": "automatic", "op": "auto_refinement", "done": True, "note": (
                f"automatic refinement made {len(least)} face(s) finer only where they bend tighter than the rest of them, down "
                f"to: {shown}{' …' if len(least) > 12 else ''}, growing back over the face and into the part")})
        return fields

    def _read_bends(self, faces: Sequence[int]) -> None:
        """What each of these faces' own bends ask, on every core: one face says nothing of another's, and one after the other
        they were 88 s of every build of an assembly of 10,500 faces (24 Dec)."""
        keys = [self._bend_key(s) for s in faces]
        # (a worker hands plain values back)
        self.bends.update({k: b and BENDS.Bend(*b) for k, b in
                           zip(keys, shared(self._bend_of, keys, "bends of the faces", BENDS_AT_ONCE), strict=True)})

    def _bend_key(self, s: int) -> tuple[int, float, float]:
        return s, self._owner_base(faces=[s]), self.turns[s]

    def _bend_of(self, key: tuple[int, float, float]) -> BENDS.Bend | None:
        (s, under, turns), f = key, self.face[key[0]]
        try:
            return BENDS.read(self.g, s, str(f.get("kind") or ""), f.get("radius_mm"), under=under, floor=under * AUTO_FLOOR_SHARE,
                              turns=turns)
        except Exception:      # noqa: BLE001 - a face the kernel cannot read keeps the size around it
            return None

    def _bend(self, s: int) -> BENDS.Bend | None:
        """What a face's own bends ask, read once (the elements round a circle and the size around it stand by then)."""
        key = self._bend_key(s)
        if key not in self.bends:
            self.bends[key] = self._bend_of(key)
        return self.bends[key]

    def _own_rule(self, s: int, whole: bool = False) -> tuple[float, Callable[[float], str]] | None:
        """The size automatic refinement would hold on a face by itself (`whole`: over all of it, its tight places apart), and
        what another size there comes to, in words; None when it would leave the face to the size around it."""
        f, under = self.face[s], self._owner_base(faces=[s])
        want: list[tuple[float, Callable[[float], str]]] = []
        bend = self._bend(s)
        if bend:
            size = bend.size if whole else bend.least
            turn, where = size * self.turns[s], " where it bends tightest" if bend.places and not whole else ""
            want.append((size, lambda mm: f"about {turn / mm:.0f} elements round a full circle{where}, not {self.turns[s]:g}"))
        if f.get("thickness_mm"):
            wall = float(f["thickness_mm"])
            want.append((max(wall / self.walls[s], under * AUTO_FLOOR_SHARE),
                         lambda mm: f"about {max(wall / mm, 1.0):.2g} through its {wall:.3g} mm wall, not {self.walls[s]:g}"))
        if not want:
            return None
        size, cost = min(want, key=lambda w: w[0])
        return None if size >= under * AUTO_SKIP_SHARE else (size, cost)

    def by_name_on_curves(self) -> dict[int, float]:
        """{curve: the size asked on it by name}, its own or that of a face it bounds (the finer of two), for what gmsh itself puts
        on a curve whatever size is asked (engines/gmsh/circle_minimum)."""
        out: dict[int, float] = {}
        for s, asked in self.by_name.items():
            if s in self.auto_said_on:
                continue
            for _d, c in self.g.model.getBoundary([(2, s)], combined=False, oriented=False):
                out[abs(int(c))] = min(float(asked["size"]), out.get(abs(int(c)), math.inf))
        return {**out, **{c: mm for c, (_on, mm) in self.on_edges.items()}}

    def on_faces(self, field: int | None, most: float) -> Any:
        """THE SIZES ASKED, AT POINTS OF THE PART'S FACES, for a surface made without gmsh's own surface mesher
        (engineer/surface_detail.Sizes): the size field gmsh itself would read there (22 Dec: a surface remeshed from
        triangles had one size, and every finer size the user asked was dropped), a part's or a face's own size where
        the field speaks by body - gmsh cannot tell a bare point's body - and never over `most`. Read before the faces
        are replaced: the field stands on them."""
        import numpy as np

        own = {s: min([self.base[v][0] for v in (int(p[1:]) for p in f.get("parts") or []) if v in self.base]
                      or [self._owner_base(faces=[s])]) for s, f in self.face.items()}
        own.update({s: max(v, own.get(s, 0.0)) for s, v in self.said.items()})
        within = [(int(self.f.getNumber(r, "InField")), set(self.part_faces.get(v, []))) for v, r in self.replaced.items()]

        def at(points: Any, faces: Any) -> Any:
            names, of = np.unique(np.asarray(faces), return_inverse=True)
            of = np.asarray(of).ravel()
            size = np.array([own.get(int(s), most) for s in names])[of]
            for inner, mine in within:              # (a part graded through: its ramp in place of its size)
                on = np.isin(of, np.flatnonzero([int(s) in mine for s in names]))
                if on.any():
                    size[on] = field_at(self.g, inner, np.asarray(points)[on])
            if field is not None:
                size = np.minimum(size, field_at(self.g, field, points))
            return np.clip(size, 1e-9 * most, most) * float(self.g.option.getNumber("Mesh.MeshSizeFactor"))
        return NamedSizes(at, frozenset(self.by_name) - self.auto_said_on)

    def _combine(self, auto_fields: list[int]) -> int | None:
        base_fields = []
        for v in self.vols:
            if v in self.replaced:
                if self.replaced[v] not in base_fields:
                    base_fields.append(self.replaced[v])
                continue
            if v not in self.base:
                continue
            const = self.f.add("Constant")
            self.f.setNumber(const, "VIn", self.base[v][0])
            self.f.setNumber(const, "VOut", HUGE)
            self.f.setNumbers(const, "VolumesList", [v])
            try:
                self.f.setNumber(const, "IncludeBoundary", 1)
            except Exception:      # noqa: BLE001
                pass
            base_fields.append(const)
        # bonded parts blend at the faces they share: the finer part's size grows into the coarser one
        # (one field for every shared face that blends the same two sizes: the least of their distances is what the least
        # of their sizes was taken from; each field is asked at every point gmsh sizes)
        blends: dict[tuple[float, float], list[int]] = {}
        for v in self.vols:
            for s in self.part_faces.get(v, []):
                others = [int(p[1:]) for p in self.face[s]["parts"] if int(p[1:]) != v]
                for o in others:
                    if v in self.base and o in self.base and self.base[o][0] < self.base[v][0]:
                        blends.setdefault((self.base[o][0], self.base[v][0]), []).append(s)
        for (fine, coarse), faces in blends.items():
            d = self.f.add("Distance")
            self.f.setNumbers(d, "SurfacesList", faces)
            d = self._sampled(d, faces, [], fine)
            base_fields.append(self._threshold(d, fine, coarse, 0.0, self._grow(fine, coarse), True))
        # A SIZE FOR WHAT NOTHING SIZES (mesh hunt, 22 Dec: a ball asked for nothing came out in 10 elements, 6% of its
        # volume gone; the far field round a wing in 3 edges where 10 were meant): refinement leaves a face to the size
        # around it and a finer place grows back to it, as defaults_said() tells the engineer, but nothing set it - every
        # field ends where its ramp does, and past that gmsh had no limit at all.
        for v in self.vols:
            if v not in self.base and v not in self.replaced:
                const = self.f.add("Constant")
                self.f.setNumber(const, "VIn", self._owner_base(vols=[v]))
                self.f.setNumber(const, "VOut", HUGE)
                self.f.setNumbers(const, "VolumesList", [v])
                self.f.setNumber(const, "IncludeBoundary", 1)
                base_fields.append(const)
        if not base_fields and not self.finer and not auto_fields and not self.coarser:
            return None
        base = None
        if base_fields:
            base = base_fields[0]
            if len(base_fields) > 1:
                base = self.f.add("Min")
                self.f.setNumbers(base, "FieldsList", base_fields)
        middle = base
        if self.coarser:
            middle = self.f.add("Max")
            self.f.setNumbers(middle, "FieldsList", ([base] if base is not None else []) + self.coarser)
        if auto_fields and self.on_edges:
            # (an edge sized by name keeps that size: a curved face beside it is refined on the face itself)
            least = self.f.add("Min")
            self.f.setNumbers(least, "FieldsList", auto_fields)
            held = self.f.add("Max")
            self.f.setNumbers(held, "FieldsList", [least, *(on for on, _mm in self.on_edges.values())])
            auto_fields = [held]
        finals = ([middle] if middle is not None else []) + self.finer + auto_fields
        if len(finals) == 1:
            return finals[0]
        top = self.f.add("Min")
        self.f.setNumbers(top, "FieldsList", finals)
        return top


def regions_again(gmsh, controls: list[dict[str, Any]], most: float) -> int | None:
    """The sizes asked in space (a box, a sphere, a cylinder, a cone, a ramp from a point, a formula) as a field of the
    model as it is now: its faces were made anew, and only these stand on none of them. The sizes on faces and edges are
    in the surface already, and the volume grows from it. None when none was asked."""
    f, made = gmsh.model.mesh.field, []
    growth = next((float(c["rate"]) for c in reversed(controls) if c.get("op") == "growth"), DEFAULT_GROWTH)
    for c in controls:
        if c.get("op") == "size" and float(c["size_mm"]) < most and not c.get("only_on"):      # (on faces: in the surface already)
            size = float(c["size_mm"])
            made += [growing_field(f, r, size, most, growth - 1.0)
                     for r in c.get("where") or [] if _ref_kind(r)[0] in REGION_KINDS]
        elif c.get("op") == "graded_size" and not c.get("within"):
            near, far, over = float(c["near_mm"]), float(c["far_mm"]), float(c["over_mm"])
            over = max(over, abs(far - near) / max(growth - 1.0, 1e-6), 1e-9)
            for r in c.get("from") or []:
                if _ref_kind(r)[0] == "point":
                    x, y, z = (_f(v) for v in r["point"])
                    away = f"sqrt((x-{x})*(x-{x})+(y-{y})*(y-{y})+(z-{z})*(z-{z}))-{_f(c.get('start_mm') or 0.0)}"
                    m = f.add("MathEval")
                    f.setString(m, "F", f"{_f(near)}+{_f(far - near)}*min(1,max(0,{away})/{_f(over)})")
                    made.append(m)
        elif c.get("op") == "expression_size" and not c.get("within"):
            m = f.add("MathEval")
            f.setString(m, "F", str(c["expression"]))
            made.append(m)
    if len(made) < 2:
        return made[0] if made else None
    top = f.add("Min")
    f.setNumbers(top, "FieldsList", made)
    return top


#: automatic sizes this close to each other (the largest over the smallest) are one size
LIKE_SIZES = 1.04


def like_sizes(groups: dict[tuple[float, float], list[int]]) -> dict[tuple[float, float], list[int]]:
    """Faces by (size, the size around them), sizes within LIKE_SIZES of each other brought to their mean by face count:
    no face moves more than 4%, up as often as down, and the count stays (22 Dec: a turned part's walls of nearly one
    thickness made 22 fields, each asked at every point of its curves, faces and volume). A size with no neighbour is
    kept exactly."""
    out: dict[tuple[float, float], list[int]] = {}
    near: list[tuple[float, list[int]]] = []

    def close(under: float) -> None:
        if len(near) == 1:
            size = near[0][0]
        else:
            size = math.exp(sum(math.log(s) * len(f) for s, f in near) / sum(len(f) for _s, f in near))
        out[(size, under)] = [x for _s, f in near for x in f]
        near.clear()
    last = None
    for size, under in sorted(groups, key=lambda k: (k[1], k[0])):
        if near and (under != last or size > LIKE_SIZES * near[0][0]):
            close(last)
        near.append((size, groups[(size, under)]))
        last = under
    if near:
        close(last)
    return out


#: the size field the mesh reads now (gmsh sets it and cannot say it): a later step that asks for finer sizes at a few
#: spots puts them under it (engineer/surface_cross)
_BACKGROUND: list[int | None] = [None]
#: ...and the one in force, which a fix at a spot puts over it
_IN_FORCE: list[int | None] = [None]


def background(gmsh, field: int) -> None:
    from meshpipeline.engines.gmsh.field_far import near
    field = near(gmsh, field)
    use(gmsh, field)
    _BACKGROUND[0] = field


def use(gmsh, field: int) -> None:
    """These sizes from now on, the route's own kept as they are (background_now)."""
    gmsh.model.mesh.field.setAsBackgroundMesh(field)
    _IN_FORCE[0] = field


def in_force() -> int | None:
    return _IN_FORCE[0]


def background_now() -> int | None:
    return _BACKGROUND[0]


#: how exactly gmsh sums the size field along a curve to space its nodes, in elements. At its own 1e-9 the edge step grew
#: with the elements on the edges times the size fields: 79 s of 138 s of a turned part's build, and over 45 minutes of an
#: 8.8-million-element box's (22 Dec; 110 s at 1e-5, 26 s here). A thousandth of an element is far closer than any mesh is
#: to its sizes: 30 parts kept their counts, shapes and volumes
CURVE_PRECISION = 1e-3


def set_background(gmsh, field: int | None) -> None:
    gmsh.option.setNumber("Mesh.LcIntegrationPrecision", CURVE_PRECISION)
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromPoints", 0)
    gmsh.option.setNumber("Mesh.MeshSizeFromCurvature", 0)
    _BACKGROUND[0] = _IN_FORCE[0] = None
    if field is not None:
        background(gmsh, field)
