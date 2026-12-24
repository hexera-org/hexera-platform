# Responsibility: How far a built mesh's boundary sits from the CAD surface, in mm - the largest gap, the 95th
#                 percentile and where the largest sits - and the places where the gap is past a size-relative bar
#                 (bad spots the engineer and the checker look at), for FEA and CFD meshes alike.
# Boundaries: reads the mesh's boundary triangles (mesh_facts.npz MX/MT/MF) and the part's surface: the CAD's fine
#             tessellation (cad_fine.npz beside the scene, made once per run in a child) or, for a triangle input,
#             the input's own triangles (the scene's). It measures; it never judges a mesh good or bad.
# Collaborates with: engineer/session.py (puts it in the build's numbers), engineer/picture_set.py (the bad-spot kind),
#                    engineer/closed_openings.py (the lids of the openings closed for a flow mesh),
#                    engineer/cfd_cut.py (the fine tessellation for its CAD line), engines/fea_engineer.py and
#                    engines/cfd_engineer.py (the delivered quality record).
"""THE GAP TO THE CAD, IN MILLIMETRES.

The volume against the CAD's (off_pct) says a mesh holds more or less than the part does, never where or by how much
at any one place: a boundary that floats 0.4 mm off a fillet and one that cuts 0.4 mm into it cancel in the volume.
This measures each place: points on every boundary triangle of the mesh (its corners, edge middles and centre, where a
flat element over a curved face sags most) and each one's exact distance to the part's surface.

THE BAR is the user's when they gave one: a checklist line that holds the gap to a tolerance ("within 0.1 mm of the
CAD") is the bar everywhere. Else it is relative to the element there, never a fixed mm: a flat element over a curve
always sags (by h^2 / 8R for an element h on a radius R), so a gap is only a bad spot past GAP_SHARE of the local
element's size - h^2 / 8R > h / 4 is h > 2R: the element is then wider than the curve's diameter, or the boundary left
the CAD. A CFD mesh is measured on its wall only (never its far-field box or the
top of its layers)."""
from __future__ import annotations

import json
import logging
import math
import sys
import threading
import weakref
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import closed_openings as LIDS
from meshpipeline.engines import cad_shape as SHAPE

logger = logging.getLogger(__name__)


class NotMeasured(RuntimeError):
    """The measure's own process made none: why."""


#: a gap past this share of the local element's size is a bad spot, when the user set no tolerance: the sag of a flat
#: element h over a radius R is h^2 / 8R, which passes h / 4 just when h > 2R (the element is wider than the curve)
GAP_SHARE = 0.25
#: from this many boundary triangles the reading runs in a process of its own
OWN_PROCESS_TRIANGLES = 5_000
#: the most boundary triangles measured (more are sampled, seeded, and the result says how many were)
MAX_TRIANGLES = 150_000
#: bad spots kept, worst (gap over the bar) first
MAX_SPOTS = 3
#: a bad spot's close-up radius in its elements' sizes at the least (the curve and the elements on it fill the
#: picture); it widens to take in the whole area the spot is
SPOT_ELEMENTS = 3.0
#: a CFD mesh with no wall tags: boundary triangles farther outside the part's box than this share of its diagonal
#: (the far-field box) are not the wall
OUTSIDE_SHARE = 0.02
FINE_FILE = "cad_fine.npz"
#: beside the scene once the child made no fine tessellation (_fine_file)
FINE_TRIED = "cad_fine.none"
#: why a spot is past its bar
COARSE, LEFT = "the elements are too coarse for the curve there", "the boundary is off its place there"
#: ...a part of the CAD with no element at all (22 Dec: four parts of an assembly, two of them 9,683 mm3, came out empty
#: and the volume was told 0.008% off, summed over the parts there were)
GONE = "the whole part is missing from the mesh: it has no elements"
#: ...a place of the CAD with no mesh at it, and a part whose volume is off with no such place
MISSING, VOLUME = "a piece of the part is missing from the mesh", "the part's volume is off by more than its size explains"
#: ...two faces of one part that lie on each other are one place: no metal and no room is between them, so a mesh that joins
#: them there misses nothing (23 Dec: a part right to 0.007% of its volume was refused for one). Within this share of the
#: part's size, beside what the drawing leaves of either
ON_EACH_OTHER = 1e-6
#: parts said one by one in a build's numbers
PARTS_SAID = 6

#: a CAD solid is the scene's part when their centres of mass agree within this share of the part's size, and their
#: volumes within this share of the volume (the nearest is taken); a drawn face is the scene's likewise, by its area
SAME_PART = 0.02
#: what is left of a scene's number kept to four digits
ROUNDED = 1e-3
#: a solid's faces close when their area vectors cancel to this share of its area
CLOSED = 1e-3
#: how well what a drawing leaves of its curves is known, a share of it: on sound meshes of 240 parts a fifth of it was the
#: most not explained once it was put back (22 Dec: a chair's 0.3 cm3 parts, drawn at the chair's size)
LEFT_KNOWN = 0.25
#: places looked at on the CAD for what the mesh misses: at least this many on each of its faces, this many in all
PLACES_PER_FACE, MAX_PLACES = 4, 60_000

_CACHE: dict[str, tuple[float, Any]] = {}
_READING = threading.Lock()


@dataclass
class Cad:
    """The part's surface as fine triangles, and - when the CAD's solids are known - each part's own of them wound to
    its outside, with its volume."""
    X: np.ndarray
    T: np.ndarray
    what: str
    #: how far each triangle may be from the surface it stands for, mm (None: they are the surface)
    off: np.ndarray | None = None
    #: the CAD face each triangle is on (numbers of this record's own; None when not known)
    face: np.ndarray | None = None
    #: part id -> its triangles (nodes, wound outward) and which rows of T they are
    parts: dict[str, tuple[np.ndarray, np.ndarray]] = field(default_factory=dict)
    #: part id -> (its volume mm3, how far its own two readings of it are apart, % of it)
    volumes: dict[str, tuple[float, float]] = field(default_factory=dict)
    #: part id -> what its triangles leave out of its curves, mm3: a mesh is held to them, the volume to the curves
    left: dict[str, float] = field(default_factory=dict)

    @cached_property
    def by_part(self) -> tuple[SHAPE.Faces, dict[str, int]]:
        """The surface to look places up on: each part's own triangles as a group (its number given), all of them as
        group 0. Every group has nodes of its own: a face two parts share, or one the CAD winds inward, faces the other
        way in one of them, and a node's normal is its own triangles' only."""
        X, T, g, at = [self.X], [self.T], [np.zeros(len(self.T), np.int64)], len(self.X)
        off = np.zeros(len(self.T)) if self.off is None else self.off
        side = [np.full(len(self.T), -1, np.int64)]
        for k, (wound, rows) in enumerate(self.parts.values(), 1):
            side.append(np.full(len(rows), -1, np.int64) if self.face is None else k * self.faces + self.face[rows])
            used, own = np.unique(wound, return_inverse=True)
            X.append(self.X[used])
            T.append(own.reshape(-1, 3) + at)
            g.append(np.full(len(wound), k, np.int64))
            at += len(used)
        off = np.concatenate([off, *(off[rows] for _w, rows in self.parts.values())])
        return (SHAPE.Faces(np.vstack(X), np.vstack(T), np.concatenate(g), by_face=self.face is not None, off=off,
                            side=np.concatenate(side)), {p: k for k, p in enumerate(self.parts, 1)})

    def with_lids(self, lids: list[LIDS.Lid]) -> SHAPE.Faces:
        """by_part's surface with the lids of the openings closed for a flow mesh in its whole (group 0): each a face of its
        own, so a wall across an opening is held to its lid and never to the bore behind it."""
        on = self.by_part[0]
        if not lids:
            return on
        many = [len(lid.tri) for lid in lids]
        own = np.repeat((1 + len(self.parts)) * self.faces + np.arange(len(lids)), many)
        return SHAPE.Faces(np.concatenate([on.X, *(lid.tri.reshape(-1, 3) for lid in lids)]),
                           np.concatenate([on.T, np.arange(3 * sum(many)).reshape(-1, 3) + len(on.X)]),
                           np.concatenate([on.group, np.zeros(sum(many), np.int64)]), by_face=on.by_face,
                           off=np.concatenate([on.off, np.repeat([lid.off for lid in lids], many)]),
                           side=None if on.side is None else np.concatenate([on.side, own]))

    @cached_property
    def faces(self) -> int:
        """One more than its largest face number."""
        return 0 if self.face is None or not len(self.face) else int(self.face.max()) + 1

    def sides_of(self, part: str, faces: list[dict[str, Any]]) -> dict[int, int]:
        """The scene's faces of a part (their centre and area) -> the side each is in by_part. The two number faces
        their own way; one with no drawn face like it is left out. The nearest in its own size and area is the one: on
        that of the whole part, two small faces of one area 20 mm apart are the same (an aircraft, 22 Dec). Where the
        scene's centre, kept to four digits, cannot tell two apart (a foil's two sides), the one of its number is."""
        if self.face is None or part not in self.parts:
            return {}
        rows = self.parts[part][1]
        P = self.X[self.T[rows]]
        area = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
        tags, at = np.unique(self.face[rows], return_inverse=True)
        at = at.reshape(-1)
        whole = np.maximum(np.bincount(at, weights=area), 1e-300)
        centre = np.stack([np.bincount(at, weights=area * P.mean(axis=1)[:, k]) for k in range(3)], axis=1) / whole[:, None]
        size = max(float(np.linalg.norm(np.ptp(P.reshape(-1, 3), axis=0))), 1e-300)
        got = {}
        for f in faces:
            a, c = float(f.get("area_mm2") or 0.0), f.get("centre_mm")
            if a <= 0 or not c:
                continue
            away = np.abs(centre - np.asarray(c, float)).max(axis=1)
            other = np.abs(whole - a) / np.maximum(whole, a)
            alike = (away <= away.min() + ROUNDED * float(np.abs(c).max())) & (other <= other[away.argmin()] + ROUNDED)
            same = np.flatnonzero(alike & (tags == int(f["tag"])))
            k = int(same[0]) if len(same) else int((away / math.sqrt(a) + other).argmin())
            if max(away[k] / size, other[k]) <= SAME_PART:
                got[int(f["tag"])] = list(self.parts).index(part) * self.faces + self.faces + int(tags[k])
        return got


#: scene file -> the route of the session that holds it, for as long as there is one (at_hand)
_HOLDS: weakref.WeakValueDictionary[str, Any] = weakref.WeakValueDictionary()


def at_hand(scene_path: str | Path, route: Any) -> None:
    """THE CAD THE SCENE NAMES IS THE ONE THIS RUN HOLDS. A part read ahead of the run (in the API) leaves a scene whose
    job names the CAD where that process had it; the run finds its scene ready and no file there, so the fine copy was
    never made and the gap was measured against a coarse one (ten times too large a gap was said). The file of the run's
    own `route` takes its place in the scene's job - asked for when the fine copy is made and not before: giving it opens the
    part again, which held every message on an assembly of 100 bodies for 4 s (23 Dec)."""
    if route is not None:
        _HOLDS[str(scene_path)] = route


def _file_here(scene_path: str | Path) -> None:
    """The scene's job names a CAD that is here: the run's own (at_hand) when the one it named is gone."""
    job_path, route = Path(scene_path).parent / "job.json", _HOLDS.get(str(scene_path))
    if route is None or not job_path.exists():
        return
    try:
        job = json.loads(job_path.read_text(encoding="utf-8"))
        if not isinstance(job, dict) or Path(str(job.get("cad") or "")).is_file():
            return
        cad = str(getattr(route, "cad", "") or "")
        if cad and Path(cad).is_file():
            from meshpipeline.engineer.routes.base import write_json
            write_json(job_path, {**job, "cad": cad})
            (job_path.parent / FINE_TRIED).unlink(missing_ok=True)      # (that try had no file to read)
    except (OSError, ValueError):
        logger.info("cad gap: the scene's job was not read", exc_info=True)


def _fine_file(scene_path: str | Path) -> Path | None:
    """The part's fine tessellation kept beside the scene (cad_fine.npz), made once per run in a child
    (routes/gmsh_fea `fine`); None when the scene has no job to make it from or the child made none - which is noted
    beside the scene, so it is not tried again at every cut."""
    sdir = Path(scene_path).parent
    npz, tried = sdir / FINE_FILE, sdir / FINE_TRIED
    if not npz.exists():
        _file_here(scene_path)
    if not npz.exists() and not tried.exists():
        job_path = sdir / "job.json"
        if not job_path.exists():
            return None
        from meshpipeline.engineer.routes.base import run_child, write_json
        job = json.loads(job_path.read_text(encoding="utf-8"))
        fj = sdir / "fine_job.json"
        # (read as the scene read it, from the part it prepared: preparing it again was three quarters of this step)
        write_json(fj, {"cad": job["cad"], "unit_to_mm": job.get("unit_to_mm", 1.0), "out": str(sdir),
                        "reading": job.get("reading")})
        run_child("meshpipeline.engineer.routes.gmsh_fea", ["fine", str(fj)], log=sdir / "fine.log", watch=sdir)
        if not npz.exists():
            tried.touch()
    return npz if npz.exists() else None


def _own_triangles(sdir: Path) -> tuple[np.ndarray, np.ndarray] | None:
    """The scene's own triangles (nodes mm, triangles) when the part was read from a triangle file; None for a CAD."""
    try:
        if not (json.loads((sdir / "scene.json").read_text(encoding="utf-8")).get("loaded") or {}).get("surface"):
            return None
        a = np.load(sdir / "scene.npz")
        return np.asarray(a["X"], float), np.asarray(a["T"], np.int64)
    except (OSError, ValueError, KeyError):
        return None


def fine_cad(scene_path: str | Path) -> tuple[np.ndarray, np.ndarray] | None:
    """The part's fine tessellation: its nodes (mm) and triangles. A part read from triangles has no CAD to tessellate:
    its own are the finest there are."""
    own = _own_triangles(Path(scene_path).parent)
    if own is not None:
        return own
    npz = _fine_file(scene_path)
    if npz is None:
        return None
    a = np.load(npz)
    return np.asarray(a["X"], float), np.asarray(a["T"], np.int64)


def reference(scene) -> Cad | None:
    """The part's surface: a triangle input's own triangles, else the CAD's fine tessellation, else the scene's light
    one (said, with its own error). None when the part has none."""
    with _READING:
        return _reference(scene)


def prepare(scene) -> None:
    """Start on the part's fine tessellation while the mesher runs: the first build's reading then finds it made."""
    path = str(getattr(scene, "path", "") or "")
    facts = getattr(scene, "facts", None) or {}
    if not path or (facts.get("loaded") or {}).get("surface") or (Path(path).parent / FINE_FILE).exists():
        return
    _file_here(path)        # (here and not beside the build, which asks the route for the same file)

    def make() -> None:
        try:
            with _READING:
                _fine_file(path)
        except Exception:      # noqa: BLE001 - the reading makes it itself, or says it could not
            logger.info("cad gap: the fine tessellation was not made ahead", exc_info=True)
    threading.Thread(target=make, name="cad-fine", daemon=True).start()


def _reference(scene) -> Cad | None:
    path = str(getattr(scene, "path", ""))
    stamp = Path(path).stat().st_mtime if path and Path(path).exists() else 0.0
    got = _CACHE.get(path) if path else None
    if got is not None and got[0] == stamp:
        return got[1]
    facts = getattr(scene, "facts", None) or {}
    X, T = np.asarray(getattr(scene, "X", np.zeros((0, 3))), float), np.asarray(getattr(scene, "T", []), np.int64)
    T = T.reshape(-1, 3)
    if (facts.get("loaded") or {}).get("surface"):
        cad = _of_triangles(X, T, np.asarray(getattr(scene, "F", ()), np.int64), facts)
    else:
        cad = None
        try:
            npz = _fine_file(path) if path else None
            cad = _with_solids(np.load(npz), facts.get("parts") or []) if npz is not None else None
        except Exception:      # noqa: BLE001 - the light tessellation stands in, and the result says so
            logger.info("cad gap: no fine tessellation of the CAD", exc_info=True)
        if cad is None or not len(cad.T):
            cad = Cad(X, T, "the CAD's light tessellation (the fine one could not be made)", off=SHAPE.drawn_within(X, T))
    if cad is None or not len(cad.T):
        return None
    if path:
        # one run's part at a time: its reference is read once, not once per build
        _CACHE.clear()
        _CACHE[path] = (stamp, cad)
    return cad


def _of_triangles(X: np.ndarray, T: np.ndarray, F: np.ndarray, facts: dict[str, Any]) -> Cad:
    """A part read from triangles: they are its surface, and each part whose own of them close holds what they enclose."""
    cad = Cad(X, T, "the input's own triangle surface")
    if len(F) != len(T):
        return cad
    for p in facts.get("parts") or []:
        rows = np.nonzero(np.isin(F, [int(f["tag"]) for f in facts.get("faces") or []
                                      if str(p["id"]) in [str(q) for q in f.get("parts") or []]]))[0]
        if not len(rows):
            continue
        a, b, c = (X[T[rows, k]] - X[T[rows]].mean(axis=(0, 1)) for k in range(3))
        n = np.cross(b - a, c - a)
        held = float(np.einsum("ij,ij->", np.cross(a, b), c)) / 6.0
        if not held or np.linalg.norm(n.sum(axis=0)) > CLOSED * np.linalg.norm(n, axis=1).sum():
            continue
        cad.parts[str(p["id"])] = (T[rows][:, ::1 if held > 0 else -1], rows)
        cad.volumes[str(p["id"])] = (abs(held), 0.0)
    return cad


def _with_solids(a: Any, parts: list[dict[str, Any]]) -> Cad:
    cad = Cad(np.asarray(a["X"], float), np.asarray(a["T"], np.int64), "the CAD surface (its fine tessellation)")
    if "solids" not in a:
        return cad
    cad.off, cad.face = np.asarray(a["off"], float), np.asarray(a["face"], np.int64)
    sides, solids = np.asarray(a["sides"], np.int64), np.asarray(a["solids"], float)
    order = np.argsort(cad.face, kind="stable")
    first = np.searchsorted(cad.face[order], np.arange(int(max(cad.face.max(), sides[:, 1].max(initial=0))) + 2))
    if len(a["undrawn"]):
        cad.what = (f"the CAD surface (its fine tessellation; {len(a['undrawn'])} face(s), "
                    f"{float(a['undrawn'].sum()):.3g} mm2 in all, could not be drawn and are not looked at)")
    free = dict(enumerate(solids))
    for p in parts:
        box, centre = np.asarray(p.get("box_mm") or np.zeros(6), float), np.asarray(p.get("centre_mm") or np.zeros(3), float)
        size = float(np.linalg.norm(box[3:] - box[:3])) or 1.0
        volume = float(p.get("volume_mm3") or 0.0)
        off = {k: max(float(np.abs(s[3:6] - centre).max()) / size, abs(s[0] - volume) / max(s[0], volume, 1e-300))
               for k, s in free.items()}
        k = min(off, key=lambda q: off[q], default=None)
        if k is None or off[k] > SAME_PART:
            continue
        stated, held, opening = (float(v) for v in free.pop(k)[:3])
        rows, wound = [], []
        for _k, f, side in sides[sides[:, 0] == k]:
            r = order[first[f]:first[f + 1]]
            rows.append(r)
            wound.append(cad.T[r][:, ::int(side)])
        if not rows:
            continue
        cad.parts[str(p["id"])] = (np.vstack(wound), np.concatenate(rows))
        # WHAT ITS FACES ENCLOSE IS ITS VOLUME: the mesh is made on them, and the kernel's integral over freeform faces
        # was 0.7% off a nose cone's. (Faces that do not close, or one that could not be drawn, enclose nothing: then the
        # kernel's.)
        closed = opening < CLOSED and held > 0 and all(len(r) for r in rows)
        whole = held if closed else stated
        if whole > 0:
            # (known to: how well what the drawing leaves of its curves is - on faces that do not close, as well as the
            # kernel's own agrees)
            used, own = np.unique(cad.parts[str(p["id"])][0], return_inverse=True)
            left = SHAPE.bend_left(cad.X[used], own.reshape(-1, 3), cad.off[np.concatenate(rows)])
            cad.left[str(p["id"])] = left
            cad.volumes[str(p["id"])] = (whole, (LEFT_KNOWN * abs(left) if closed else abs(stated - held)) / whole * 100.0)
    return cad


def distances(points: np.ndarray, tris: np.ndarray) -> np.ndarray:
    """Each point's distance to the nearest place on the triangles (m, 3, 3)."""
    return SHAPE.nearest(points, tris)[0]


def nearest(points: np.ndarray, tris: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Each point's distance to the nearest place on the triangles (m, 3, 3) and which triangle that is."""
    return SHAPE.nearest(points, tris)[:2]


@dataclass
class _Wall:
    """The boundary triangles that lie on the part: corners and midside nodes (mm), node numbers (which triangles
    touch) and the CAD face's number."""
    tri: np.ndarray
    mid: np.ndarray
    nodes: np.ndarray
    face: np.ndarray

    def rows(self, keep: np.ndarray) -> _Wall:
        return _Wall(self.tri[keep], self.mid[keep], self.nodes[keep], self.face[keep])


def _wall(mesh, box: list[float] | None, diag: float) -> _Wall:
    X, T, F = np.asarray(mesh.MX, float), np.asarray(mesh.MT, np.int64), np.asarray(mesh.MF, np.int64)
    T = T.reshape(-1, 3)
    tri = X[T] if len(T) else np.zeros((0, 3, 3))
    mid = SHAPE.midpoints(tri)
    bent = np.asarray(getattr(mesh, "MC", ()), np.int64)
    if len(bent):
        mid[bent] = np.asarray(mesh.MM, float)
    keep = np.ones(len(T), bool)
    tags = (mesh.facts or {}).get("wall_surface_tags")
    if tags is not None and len(F) == len(T):
        keep &= np.isin(F, np.asarray(list(tags), np.int64))
    if box is not None and len(box) == 6 and len(T):
        lo, hi = np.asarray(box[:3], float), np.asarray(box[3:], float)
        c = tri.mean(axis=1)
        keep &= np.linalg.norm(np.maximum(0.0, np.maximum(lo - c, c - hi)), axis=1) <= OUTSIDE_SHARE * diag
    return _Wall(tri, mid, T, F if len(F) == len(T) else np.zeros(len(T), np.int64)).rows(keep)


def _weighted_pct(v: np.ndarray, w: np.ndarray, q: float) -> float:
    order = np.argsort(v)
    cw = np.cumsum(w[order])
    if not len(cw) or cw[-1] <= 0:
        return float(np.percentile(v, q)) if len(v) else 0.0
    return float(v[order][min(int(np.searchsorted(cw, q / 100.0 * cw[-1])), len(v) - 1)])


def _r(v: float, nd: int = 4) -> float:
    return round(float(v), nd)


def measure(scene, mesh, tolerance: tuple[float, str] | None = None) -> dict[str, Any] | None:
    """The gap from the mesh's boundary to the part's surface (see against_cad)."""
    return against_cad(scene, mesh, tolerance)[0]


def against_cad(scene, mesh, tolerance: tuple[float, str] | None = None
                ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """THE MESH'S SHAPE AGAINST THE CAD'S, each element as it really is: (the gap, the volume).

    The gap: its max and area-weighted 95th percentile (mm), where the max sits and the face there, how much of it an
    element of that size must have on that curve (`size_explains_mm`), the share of the boundary past the bar, the
    bad spots past it - each with its reason: the elements are too coarse for the curve, or the boundary left the part
    - and the places of the CAD the mesh does not reach. `tolerance`: the user's (mm, the checklist line's id), the bar
    everywhere; else GAP_SHARE of the element there. None when the mesh has no boundary on the part or the part no
    surface.

    The volume: what the mesh holds against the CAD, whole and for the parts farthest off, and how much of that the
    elements' size explains. None when the mesh's own is not known (or it is a flow mesh, whose air is not the part)."""
    cad = reference(scene)
    if cad is None:
        return None, None
    diag = float(getattr(scene, "diag", 0.0) or 1.0)
    # a flow mesh (its facts carry "cfd"): the far-field box is not the wall
    flow = "cfd" in (mesh.facts or {})
    wall = _wall(mesh, list(getattr(scene, "box", []) or []) if flow else None, diag)
    if not len(wall.tri):
        return None, None
    total = len(wall.tri)
    flat = 0.5 * np.linalg.norm(np.cross(wall.tri[:, 1] - wall.tri[:, 0], wall.tri[:, 2] - wall.tri[:, 0]), axis=1)
    # A PART'S BOUNDARY IS HELD TO THAT PART: a face two parts share is looked at from both
    own = {} if flow else _boundaries(scene, cad, wall.face)
    ids = list(own)
    keep = np.ones(total, bool)
    if total > MAX_TRIANGLES:
        keep[:] = False
        keep[np.random.default_rng(0).choice(total, MAX_TRIANGLES, replace=False)] = True
    pick = np.nonzero(keep)[0]
    mine = [own[p][keep[own[p]]] for p in ids]
    alone = np.setdiff1d(pick, np.concatenate(mine)) if mine else pick
    row = np.concatenate([*mine, alone])
    faces, number = cad.by_part
    # A CLOSED OPENING IS A WALL THE CAD DOES NOT HAVE: a flow mesh's wall there is held to the opening's lid
    build = Path(mesh.path).parent if flow and getattr(mesh, "path", None) else None
    shut = LIDS.of_build(build) if build is not None else []
    lids = LIDS.lids(shut, cad.X, cad.T, cad.face)
    faces = cad.with_lids(lids)
    group = np.concatenate([*(np.full(len(r), number[p], np.int64) for p, r in zip(ids, mine, strict=True)),
                            np.zeros(len(alone), np.int64)])
    read = SHAPE.Read(wall.tri[row], wall.mid[row], faces, group, _sides(scene, cad, wall.face, ids, mine, len(row)))
    # (of a shared face's two looks the nearer one is the triangle's gap)
    order = np.lexsort((read.gap, row))
    one = order[np.unique(row[order], return_index=True)[1]]
    gap, size, at, must, beyond, drawn = (
        v[one] for v in (read.gap, read.size, read.at, read.explained, read.beyond, read.drawn_to))
    # A GAP IS WHAT IS PAST THE CAD DRAWING'S OWN ERROR: less than that is not known to be one, and a tolerance finer
    # than the drawing would be missed by a mesh that lies on the part
    gap = np.maximum(gap - drawn, 0.0)
    area = flat[pick]
    if shut:
        gap, closed = _on_the_lids(shut, lids, faces, wall.tri[pick], gap, area * float(flat.sum()) / max(float(area.sum()), 1e-300))
    bar = np.full(len(size), float(tolerance[0])) if tolerance else GAP_SHARE * size
    over = gap > bar
    i = int(gap.argmax())
    out: dict[str, Any] = {
        "max_mm": _r(gap[i]), "p95_mm": _r(_weighted_pct(gap, area, 95.0)),
        "median_mm": _r(_weighted_pct(gap, area, 50.0)),
        "max_at_mm": [_r(v) for v in at[i]], "element_size_at_max_mm": _r(size[i]),
        "size_explains_mm": _r(min(float(must[i]), float(gap[i]))),
        **({"known_to_mm": known} if (known := _r(_weighted_pct(drawn, area, 95.0))) else {}),
        "over_bar_pct": _r(100.0 * float(area[over].sum()) / max(float(area.sum()), 1e-300), 2),
        "bar": (f"{tolerance[0]:g} mm, your tolerance (line {tolerance[1]})" if tolerance
                else f"{GAP_SHARE:g} of the element size there"), "against": cad.what,
        "triangles_measured": int(len(pick)), **({"triangles_on_wall": int(total)} if total > len(pick) else {}),
        "meaning": "how far the mesh's boundary sits from the part's surface, mm (the largest, and 95% of the boundary "
                   "area within p95), its curved elements measured curved; size_explains_mm of the largest is what an "
                   "element that size leaves on a curve like that; known_to_mm is how near the CAD's surface could be "
                   "read (left out of every gap here: one smaller than that is not seen); past the bar it is a bad spot"}
    out.update(_place(scene, out["max_at_mm"], "max_face"))
    if shut:
        out[LIDS.KEY] = closed
    out["spots"] = _spots(scene, gap, size, at, over, bar, wall.nodes[pick], must, beyond > bar)
    if not ids:
        return out, None
    out["missed"], joined = _missed(scene, cad, wall, own, float(np.median(size)))
    if joined:
        out["joined_where_the_part_touches_itself"] = joined
    out["gone"] = _gone(scene, mesh)
    return out, _volume(mesh, cad, wall, flat, own, read, row, group, number)


def _on_the_lids(shut: list[dict[str, Any]], lids: list[LIDS.Lid], faces: SHAPE.Faces, tri: np.ndarray, gap: np.ndarray,
                 area: np.ndarray) -> tuple[np.ndarray, list[dict[str, Any]]]:
    """Every opening closed for this mesh, and how its wall lies on the opening's lid: (the gaps, a row per opening). WHERE
    THE RIM OF AN OPENING CLOSED ON THE CARD OR BY OPUS IS NOT FOUND nothing says where its lid belongs: the wall across it is told
    as not measured, and counted neither as right nor as off."""
    centre = tri.mean(axis=1)
    # (which lids of the surface are whose: an opening may have one at each edge of its mouth)
    whose, rows = np.full(len(faces.T), -1, np.int64), []
    of = {id(c): k for k, c in enumerate(shut)}
    whose[len(faces.T) - sum(len(lid.tri) for lid in lids):] = [of[id(lid.place)] for lid in lids for _t in lid.tri]
    gap = gap.copy()
    for k, c in enumerate(shut):
        size = 2.0 * math.sqrt(c["area_mm2"] / math.pi)
        row = {"at_mm": [_r(v) for v in c["at_mm"]], "area_mm2": _r(c["area_mm2"]), "round_size_mm": _r(size),
               "closed_by": c["closed_by"], **({"name_on_the_card": c["name"]} if c.get("name") else {})}
        near = np.nonzero(np.linalg.norm(centre - np.asarray(c["at_mm"], float), axis=1) <= 3.0 * size)[0]
        own = [lid for lid in lids if lid.place is c]
        if not own:
            if c["closed_by"] == LIDS.BUILD:
                # (a wall the build put where the CAD has no opening's rim excuses nothing)
                rows.append({**row, "no_rim_on_the_cad": True})
                continue
            here = near[np.linalg.norm(centre[near] - np.asarray(c["at_mm"], float), axis=1) <= 0.55 * size]
            gap[here] = 0.0
            rows.append({**row, "not_measured": "its rim was not found on the CAD, so how far its lid is off its place is not known"})
            continue
        which = SHAPE.nearest(centre[near], faces, np.zeros(len(near), np.int64))[1] if len(near) else np.zeros(0, np.int64)
        mine = near[whose[which] == k]
        flat = min(0.5 * float(np.linalg.norm(np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]), axis=1).sum()) for t in
                   (lid.tri for lid in own))
        # (half the lid covered: the others are openings of the part this mesh's space does not reach)
        on = float(area[mine].sum()) >= 0.5 * flat
        rows.append({**row, "a_wall_of_this_mesh": on, **({"off_its_lid_mm": _r(gap[mine].max())} if on else {})})
    return gap, rows


def read_build(scene, mesh, tolerance: tuple[float, str] | None = None
               ) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """against_cad on a build kept on disk, in a process of its own over the job's cores when the mesh is big enough to
    gain by it (its start is a second). When that process ends without one, NotMeasured says why: the same measure is never
    made again in here, where running out of memory would end the run."""
    facts, scene_path = getattr(mesh, "path", None), str(getattr(scene, "path", "") or "")
    if len(getattr(mesh, "MT", ())) < OWN_PROCESS_TRIANGLES or not facts or not Path(scene_path).exists():
        return against_cad(scene, mesh, tolerance)
    from meshpipeline.engineer.routes.base import STALLED, exit_words, run_child, write_json
    here = Path(facts).parent
    job, out = here / "shape_job.json", here / "shape.json"
    out.unlink(missing_ok=True)
    write_json(job, {"scene": scene_path, "facts": str(facts), "tolerance": list(tolerance) if tolerance else None,
                     "out": str(out)})
    with _READING:              # (the fine tessellation being made ahead is waited for, never made twice)
        code, seconds, tail = run_child("meshpipeline.engineer.cad_gap", [str(job)], log=here / "shape.log", watch=here)
    if code != 0 or not out.exists():
        last = (tail.strip().splitlines() or [""])[-1].strip()
        raise NotMeasured("the measuring ran out of memory" if code in (-9, 137) or "MemoryError" in last else
                          f"the measuring made no progress and was stopped after {seconds / 60:.0f} minutes" if code == STALLED else
                          f"the measuring ended without a result ({exit_words(code)}{': ' + last if last else ''})")
    got = json.loads(out.read_text(encoding="utf-8"))
    return got["gap"], got["volume"]


def not_measured(exc: Exception) -> str:
    """Why a mesh was not measured against the CAD, as its facts keep it."""
    if isinstance(exc, MemoryError):
        return "the measuring ran out of memory"
    return str(exc)[:300] if isinstance(exc, NotMeasured) else f"the measurement failed ({type(exc).__name__}: {exc}"[:300] + ")"


def _place(scene, at: list[float], key: str = "face") -> dict[str, Any]:
    try:
        face = scene.nearest(at).get("face")
        return {key: face} if face else {}
    except Exception:      # noqa: BLE001 - the place stands without its face
        return {}


def _boundaries(scene, cad: Cad, face: np.ndarray) -> dict[str, np.ndarray]:
    """Each part the CAD's solids are known for -> the mesh's boundary triangles on its faces."""
    of: dict[str, list[int]] = {}
    for f in (getattr(scene, "facts", None) or {}).get("faces") or []:
        for p in f.get("parts") or []:
            if str(p) in cad.parts:
                of.setdefault(str(p), []).append(int(f["tag"]))
    got = {p: np.nonzero(np.isin(face, tags))[0] for p, tags in of.items()}
    return {p: r for p, r in got.items() if len(r)}


def _sides(scene, cad: Cad, face: np.ndarray, parts: list[str], mine: list[np.ndarray], n: int) -> np.ndarray:
    """The CAD face each looked-at triangle is made on, by the part it is looked at for (-1: not known)."""
    out, at = np.full(n, -1, np.int64), 0
    scene_faces = (getattr(scene, "facts", None) or {}).get("faces") or []
    for p, rows in zip(parts, mine, strict=True):
        of = cad.sides_of(p, [f for f in scene_faces if p in map(str, f.get("parts") or [])])
        tags, back = np.unique(face[rows], return_inverse=True)
        out[at:at + len(rows)] = np.array([of.get(int(t), -1) for t in tags], np.int64)[back.reshape(-1)] if len(rows) else -1
        at += len(rows)
    return out


def _gone(scene, mesh) -> list[dict[str, Any]]:
    """The scene's solids the mesh has no element of, the largest first, each with its place."""
    have = ((mesh.facts or {}).get("volume") or {}).get("by_part_mm3") or {}
    if not have:
        return []
    solids = [p for p in (getattr(scene, "facts", None) or {}).get("parts") or [] if float(p.get("volume_mm3") or 0.0) > 0]
    whole = sum(float(p["volume_mm3"]) for p in solids)
    out = [{"part": str(p["id"]), "volume_mm3": _r(p["volume_mm3"]), "of_the_whole_pct": _r(100.0 * float(p["volume_mm3"]) / whole, 3),
            **({"at_mm": [_r(v) for v in p["centre_mm"]]} if p.get("centre_mm") else {})}
           for p in solids if not float(have.get(str(p["id"])) or 0.0)]
    return sorted(out, key=lambda r: -r["volume_mm3"])


def _touching(cad: Cad, part: str, points: np.ndarray, drawn: np.ndarray, face: int) -> np.ndarray:
    """Which of the places on one CAD face of a part lie on another face of that part too."""
    wound, rows = cad.parts[part]
    P = cad.X[wound]
    off = np.zeros(len(rows)) if cad.off is None else cad.off[rows]
    size = float(np.linalg.norm(np.ptp(P.reshape(-1, 3), axis=0)))
    reach = drawn.max() + off + ON_EACH_OTHER * size
    lo, hi = points.min(axis=0), points.max(axis=0)
    others = np.flatnonzero((cad.face[rows] != face) & (P.min(axis=1) <= hi + reach[:, None]).all(axis=1)
                            & (P.max(axis=1) >= lo - reach[:, None]).all(axis=1))
    if not len(others):
        return np.zeros(len(points), bool)
    far, which = nearest(points, P[others])
    return far <= drawn + off[others[which]] + ON_EACH_OTHER * size


def _missed(scene, cad: Cad, wall: _Wall, own: dict[str, np.ndarray], h: float) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """The places of the CAD the mesh does not reach, one per CAD face, the farthest first: looked for from the CAD's
    side, since a boss or a rib that is not in the mesh leaves the boundary round it where it was. `h`: the mesh's usual
    element, which sets how closely each face is looked over. And beside them the places where two faces of one part lie on
    each other and the mesh is joined through them: nothing is missing there, and a user who wants them apart must know."""
    rng = np.random.default_rng(0)
    ids = list(own)
    faces_of, number = cad.by_part
    part_of = {number[p]: p for p in ids}
    looked: list[tuple[np.ndarray, ...]] = []
    for p in ids:
        g = number[p]
        T, rows = cad.parts[p]
        P = cad.X[T]
        area = 0.5 * np.linalg.norm(np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0]), axis=1)
        faces = cad.face[rows] if cad.face is not None else np.zeros(len(rows), np.int64)
        order = np.argsort(faces, kind="stable")
        for k in np.split(order, np.nonzero(np.diff(faces[order]))[0] + 1):
            all_of_it = float(area[k].sum())
            n = min(max(PLACES_PER_FACE, int(all_of_it / max(h / 2.0, 1e-300) ** 2)), MAX_PLACES)
            pick = rng.choice(k, n, p=area[k] / all_of_it) if all_of_it > 0 else k[:1]
            u = rng.random((len(pick), 2))
            u = np.where(u.sum(axis=1, keepdims=True) > 1.0, 1.0 - u, u)
            looked.append((P[pick, 0] + u[:, :1] * (P[pick, 1] - P[pick, 0]) + u[:, 1:] * (P[pick, 2] - P[pick, 0]),
                           np.full(len(pick), g, np.int64), np.full(len(pick), faces[k[0]], np.int64),
                           np.zeros(len(pick)) if cad.off is None else cad.off[rows[pick]], pick))
    if not looked:
        return [], []
    pts, pg, on, drawn, from_ = (np.concatenate(v) for v in zip(*looked, strict=True))
    if len(pts) > MAX_PLACES:
        some = np.sort(rng.choice(len(pts), MAX_PLACES, replace=False))
        pts, pg, on, drawn, from_ = pts[some], pg[some], on[some], drawn[some], from_[some]
    # the whole boundary, each curved triangle as four: a quarter of its sag is left, and allowed for
    row = np.concatenate([own[p] for p in ids])
    group = np.concatenate([np.full(len(own[p]), number[p], np.int64) for p in ids])
    t, m = wall.tri[row], wall.mid[row]
    bow = np.linalg.norm(m - SHAPE.midpoints(t), axis=2).max(axis=1)
    size = np.linalg.norm(t - np.roll(t, 1, axis=1), axis=2).mean(axis=1)
    bent = np.nonzero(bow > 1e-6 * size)[0]
    straight = np.nonzero(bow <= 1e-6 * size)[0]
    tb, mb = t[bent], m[bent]
    four = np.stack([np.stack([tb[:, 0], mb[:, 0], mb[:, 2]], 1), np.stack([mb[:, 0], tb[:, 1], mb[:, 1]], 1),
                     np.stack([mb[:, 2], mb[:, 1], tb[:, 2]], 1), mb], axis=1).reshape(-1, 3, 3)
    whose = np.concatenate([straight, np.repeat(bent, 4)])
    boundary = np.concatenate([t[straight], four])
    boundary = SHAPE.Faces(boundary.reshape(-1, 3), np.arange(3 * len(boundary)).reshape(-1, 3), group[whose])
    far, which, near = SHAPE.nearest(pts, boundary, pg)
    mine = whose[np.maximum(which, 0)]
    past = np.nonzero((which >= 0) & (far > GAP_SHARE * size[mine]))[0]
    if not len(past):
        return [], []
    # (what the size of the triangle there explains, asked only where the CAD is past the bar)
    hit, at = np.unique(mine[past], return_inverse=True)
    # (...or, for a place past that triangle's edge - a flat end's, cut straight across its round rim - the size of those
    # it meets there)
    side = _sides(scene, cad, wall.face, ids, [own[p] for p in ids], len(row))
    node = wall.nodes[row]
    seen = np.zeros(int(node.max()) + 1, bool)
    seen[node[hit]] = True
    meet = np.nonzero(seen[node].any(axis=1))[0]
    must = np.zeros(len(row))
    must[meet] = SHAPE.Read(t[meet], m[meet], faces_of, group[meet], side[meet]).explained
    most = np.zeros(len(seen))
    np.maximum.at(most, node[meet], must[meet][:, None])
    n = np.cross(t[hit][:, 1] - t[hit][:, 0], t[hit][:, 2] - t[hit][:, 0])[at.reshape(-1)]
    out_of = np.einsum("ij,ij->i", pts[past] - near[past], n) / np.maximum(np.linalg.norm(n, axis=1), 1e-300)
    must = np.where(2.0 * out_of ** 2 < far[past] ** 2, most[node[mine[past]]].max(axis=1), must[mine[past]])
    allowed = SHAPE.ESTIMATE_GOOD_TO * (must + bow[mine[past]] / 4.0)
    past = past[far[past] - allowed - drawn[past] > GAP_SHARE * size[mine[past]]]
    joined: list[dict[str, Any]] = []
    if cad.face is not None:
        touch = np.zeros(len(past), bool)
        for g, f in np.unique(np.column_stack([pg[past], on[past]]), axis=0):
            here = np.flatnonzero((pg[past] == g) & (on[past] == f))
            touch[here] = _touching(cad, part_of[int(g)], pts[past[here]], drawn[past[here]], int(f))
            if touch[here].any():
                place = [_r(v) for v in pts[past[here[touch[here]][0]]]]
                row = {"at_mm": place, "part": part_of[int(g)], **_place(scene, place)}
                # (both faces are at one place, and the scene names one of them)
                if not any(r["part"] == row["part"] and r.get("face") and r["face"] == row.get("face") for r in joined):
                    joined.append(row)
        past = past[~touch]
    out: list[dict[str, Any]] = []
    for f in np.unique(on[past]):
        here = past[on[past] == f]
        k = here[far[here].argmax()]
        place = [_r(v) for v in pts[k]]
        # (how thick the part is there: a film thinner than the elements closes up when both its sides get the same nodes)
        P = cad.X[cad.parts[part_of[int(pg[k])]][0]]
        a, b, c = P[from_[k]]
        n = np.cross(b - a, c - a)
        thick = SHAPE.through(P, pts[k], n / max(float(np.linalg.norm(n)), 1e-300))
        out.append({"at_mm": place, "gap_mm": _r(far[k]), "element_mm": _r(size[mine[k]]), "part": part_of[int(pg[k])],
                    **({"thick_mm": _r(thick)} if thick is not None else {}),
                    "share_of_face_pct": _r(100.0 * len(here) / max(int((on == f).sum()), 1), 1), **_place(scene, place)})
    out.sort(key=lambda s: -s["gap_mm"])
    if len(out) > MAX_SPOTS:
        # (every face with a piece missing, for a fix that holds at all of them: the places are the worst few)
        out[0]["faces"] = sorted({str(s["face"]) for s in out if s.get("face")}, key=lambda f: (len(f), f))
    return out[:MAX_SPOTS], joined[:MAX_SPOTS]


def _volume(mesh, cad: Cad, wall: _Wall, flat: np.ndarray, own: dict[str, np.ndarray], read: Any, row: np.ndarray,
            group: np.ndarray, number: dict[str, int]) -> dict[str, Any] | None:
    have = ((mesh.facts or {}).get("volume") or {}).get("by_part_mm3") or {}
    rows: list[dict[str, Any]] = []
    for p in own:
        mine = np.nonzero(group == number[p])[0]
        if p not in have or p not in cad.volumes or not len(mine):
            continue
        whole, known = cad.volumes[p]
        # (a sampled boundary stands for all of it, by its area)
        share = float(flat[own[p]].sum()) / max(float(flat[row[mine]].sum()), 1e-300)
        # (the mesh is held to the CAD's drawing, which itself leaves a sliver of the curves out)
        area = flat[row[mine]]
        lost = read.lost_to_size[mine] * share + cad.left.get(p, 0.0) * area / max(float(area.sum()), 1e-300)
        finer = float((lost * np.where(read.curved[mine], 1.0 / 16.0, 0.25)).sum())
        tags, at = np.unique(wall.face[row[mine]], return_inverse=True)
        per = np.abs(np.bincount(at.reshape(-1), weights=lost))
        k = int(per.argmax())
        # (where what the size does not explain is most: the face, and its place farthest off)
        past = np.bincount(at.reshape(-1), weights=read.beyond[mine] * flat[row[mine]])
        far = np.nonzero(at.reshape(-1) == int(past.argmax()))[0]
        far = mine[far[read.beyond[mine][far].argmax()]]
        off, size, got = float(have[p]) - whole, -float(lost.sum()), float(have[p])
        pct = lambda v, of=whole: _r(100.0 * v / max(of, 1e-300), 3)      # noqa: E731
        # past this the rest is a fault: how well both volumes, and what the size takes, are known
        bar = SHAPE.READ_WITHIN_PCT + known + pct(float(read.lost_known_within[mine].sum()) * share)
        rows.append({"part": p, "mesh_mm3": got, "cad_mm3": _r(whole, 6), "off_pct": pct(off), "size_explains_pct": pct(size),
                     "beyond_size_pct": pct(off - size), "beyond_bar_pct": _r(bar, 3),
                     "half_the_size_leaves_pct": pct(-finer), "cad_known_within_pct": _r(known, 3),
                     **({"beyond_most_at": {"face": f"F{int(tags[int(past.argmax())])}", "mm": _r(read.gap[far]),
                                            "at_mm": [_r(v) for v in read.at[far]]}} if past.max() > 0 else {}),
                     **({"most_of_it_at": {"face": f"F{int(tags[k])}",
                                           "element_mm": _r(np.median(read.size[mine][at.reshape(-1) == k]))}}
                        if per[k] > 0 else {})})
    # (a part with no element is all missing: left out of the sum, the mesh would read as whole)
    rows += [{"part": p, "mesh_mm3": 0.0, "cad_mm3": _r(whole, 6), "off_pct": -100.0, "size_explains_pct": 0.0,
              "beyond_size_pct": -100.0, "beyond_bar_pct": _r(SHAPE.READ_WITHIN_PCT + known, 3), "half_the_size_leaves_pct": 0.0,
              "cad_known_within_pct": _r(known, 3)} for p, (whole, known) in cad.volumes.items() if have and p not in have]
    if not rows:
        return None
    total = sum(r["cad_mm3"] for r in rows)
    whole_pct = lambda key: _r(sum(r[key] * r["cad_mm3"] for r in rows) / max(total, 1e-300), 3)      # noqa: E731
    return {"cad_mm3": _r(total, 6), "off_pct": whole_pct("off_pct"), "size_explains_pct": whole_pct("size_explains_pct"),
            "beyond_size_pct": whole_pct("beyond_size_pct"), "beyond_bar_pct": whole_pct("beyond_bar_pct"), "parts": rows,
            "meaning": "the mesh's volume against the CAD's (+ more, - less), its curved elements measured curved; "
                       "size_explains_pct of it is what elements this size leave on this part's curves (half the size "
                       "leaves half_the_size_leaves_pct), beyond_size_pct is not the size: past its bar a piece of the "
                       "part is missing or the boundary is off its place"}


def _areas(nodes: np.ndarray) -> np.ndarray:
    """Which area each triangle is in: triangles that share a node are one area (union-find over the nodes)."""
    parent = np.arange(len(nodes))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = int(parent[i])
        return i

    first: dict[int, int] = {}
    for k, row in enumerate(nodes.tolist()):
        for n in row:
            j = first.setdefault(n, k)
            a, b = root(k), root(j)
            if a != b:
                parent[max(a, b)] = min(a, b)
    return np.array([root(k) for k in range(len(nodes))], dtype=np.int64)


def _spots(scene, gap: np.ndarray, size: np.ndarray, at: np.ndarray, over: np.ndarray, bar: np.ndarray,
           nodes: np.ndarray, must: np.ndarray, left: np.ndarray) -> list[dict[str, Any]]:
    """The places past the bar: each area of touching past-bar triangles is one spot (one place off the CAD is one
    close-up, however the mesh falls on it), at its worst triangle (gap over its bar), those the elements' size does
    not explain (`left`) first, then the worst."""
    idx = np.nonzero(over)[0]
    if not len(idx):
        return []
    area = _areas(nodes[idx])
    ratio = gap[idx] / np.maximum(bar[idx], 1e-12)
    spots: list[dict[str, Any]] = []
    # worst first; ties go to the lower triangle number, so any numpy picks the same place
    for j in idx[np.lexsort((idx, -ratio, ~left[idx]))]:
        a = area[np.searchsorted(idx, j)]
        if any(s["_area"] == a for s in spots):
            continue
        p = at[j]
        members = idx[area == a]
        reach = float(np.linalg.norm(at[members] - p, axis=1).max())
        r = max(SPOT_ELEMENTS * float(size[j]), 3.0 * float(gap[j]), reach + float(size[j]))
        row = {"at_mm": [_r(v) for v in p], "radius_mm": _r(r), "gap_mm": _r(gap[j]), "element_mm": _r(size[j]),
               "bar_mm": _r(bar[j]), "triangles_past_bar": int(len(members)), "_area": a,
               "size_explains_mm": _r(min(float(must[j]), float(gap[j]))), "reason": LEFT if left[j] else COARSE,
               **_place(scene, [_r(v) for v in p])}
        spots.append(row)
        if len(spots) >= MAX_SPOTS:
            break
    for s in spots:
        s.pop("_area")
    return spots


def faults(gap: dict[str, Any] | None, volume: dict[str, Any] | None) -> list[dict[str, Any]]:
    """What is not the CAD's shape beyond what the elements' size explains, worst first: a part with no element, a place
    the boundary has left, a place of the CAD the mesh does not reach, or a part whose volume is off with no such place
    found."""
    gone = [str(g["part"]) for g in (gap or {}).get("gone") or []]
    out = [{"what": GONE, "part": g["part"], "volume_mm3": g["volume_mm3"], "of_the_whole_pct": g["of_the_whole_pct"], "pct": -100.0,
            **({"at_mm": g["at_mm"]} if g.get("at_mm") else {})} for g in ((gap or {}).get("gone") or [])[:PARTS_SAID]]
    if len(gone) > PARTS_SAID:
        out[0]["parts"] = gone
    out += [{"what": LEFT, "mm": s["gap_mm"], "size_explains_mm": s["size_explains_mm"], "element_mm": s["element_mm"],
            "at_mm": s["at_mm"], **({"face": s["face"]} if s.get("face") else {})}
           for s in (gap or {}).get("spots") or [] if s.get("reason") == LEFT]
    out += [{"what": MISSING, "mm": s["gap_mm"], "element_mm": s["element_mm"], "at_mm": s["at_mm"], "part": s["part"],
             **{k: s[k] for k in ("face", "thick_mm", "faces") if s.get(k)}} for s in (gap or {}).get("missed") or []
            if str(s["part"]) not in gone]
    for p in (volume or {}).get("parts") or []:
        if abs(p["beyond_size_pct"]) > p["beyond_bar_pct"] and str(p["part"]) not in gone:
            worst = p.get("beyond_most_at") or {}
            out.append({"what": VOLUME, "pct": p["beyond_size_pct"], "off_pct": p["off_pct"],
                        "size_explains_pct": p["size_explains_pct"], "part": p["part"],
                        **({"face": worst["face"], "at_mm": worst["at_mm"], "mm_there": worst["mm"]} if worst else {})})
    return out


def fault_miss(f: dict[str, Any]) -> dict[str, Any]:
    """A shape fault as the product check's miss: what, how much, and its place; its own sentence where it has one."""
    pct = "pct" in f
    size = float(f.get("element_mm") or 0.0)
    return {"what": f["what"], "measured": f["pct"] if pct else f["mm"], "unit": "%" if pct else " mm", "floor": 0,
            "op": "==", "short": min(1.0, abs(float(f["pct"])) / 100.0) if pct else
            min(1.0, float(f["mm"]) / size) if size > 0 else 1.0,
            "where": {k: v for k, v in (("at_mm", f.get("at_mm")), ("touches", [f["face"]] if f.get("face") else None),
                                        ("part", f.get("part"))) if v}, **({"words": f["words"]} if f.get("words") else {})}


def volume_brief(v: dict[str, Any] | None) -> dict[str, Any] | None:
    """The volume as the build's numbers carry it: whole, and by part for the PARTS_SAID farthest from their CAD."""
    if not isinstance(v, dict) or not v.get("parts"):
        return v
    rows = sorted(v["parts"], key=lambda p: -abs(p["off_pct"]))
    out = {k: x for k, x in v.items() if k not in ("by_part_mm3", "parts")} | {"parts": rows[:PARTS_SAID]}
    if len(rows) > PARTS_SAID:
        out["other_parts"] = f"{len(rows) - PARTS_SAID} more, each within {abs(rows[PARTS_SAID]['off_pct']):g}% of its CAD"
    return out


def keep(facts_path: str | Path, new: dict[str, Any]) -> None:
    """The shape's facts written into the build's mesh_facts.json, so every later read of the build has them."""
    p = Path(facts_path)
    facts = json.loads(p.read_text(encoding="utf-8"))
    facts.update(new)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(facts, default=float), encoding="utf-8")
    tmp.replace(p)


def brief(gap: dict[str, Any] | None) -> dict[str, Any] | None:
    """The gap as the build's numbers carry it (the spots are listed with the build's other bad spots)."""
    if not gap:
        return None
    return ({k: v for k, v in gap.items() if k not in ("spots", "missed", LIDS.KEY)}
            | {"spots_past_bar": len(gap.get("spots") or []), "places_missed": len(gap.get("missed") or [])})


def _main(job_path: str) -> int:
    from meshpipeline.engineer.mesh_facts import MeshFacts
    from meshpipeline.engineer.scene import Scene
    SHAPE.ON_ITS_OWN = True
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    gap, volume = against_cad(Scene(Path(job["scene"])), MeshFacts(job["facts"]),
                              tuple(job["tolerance"]) if job.get("tolerance") else None)
    tmp = Path(job["out"]).with_suffix(".tmp")
    tmp.write_text(json.dumps({"gap": gap, "volume": volume}, default=float), encoding="utf-8")
    tmp.replace(job["out"])
    return 0


if __name__ == "__main__":
    sys.exit(_main(sys.argv[1]))
