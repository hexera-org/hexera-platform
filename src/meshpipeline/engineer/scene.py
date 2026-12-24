# Responsibility: The part as the engineer sees it: numbered parts (P), faces (F) and edges (E) with what each is and how big, where each sits on the USER'S screen, and what a pick points at.
# Boundaries: facts only, read from what a route's child wrote (scene.json + scene.npz). It never reads the user's
#             words: "left", "top" and "that block" are the model's to resolve from these numbers.
# Collaborates with: engineer/gmsh_facts.py (writes the facts), engineer/tools.py (LOOK), engineer/pictures.py.
from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer import narrow_places as NARROW


def _unit(v: np.ndarray) -> np.ndarray:
    n = float(np.linalg.norm(v))
    return v / n if n > 0 else v


def view_basis(camera: dict[str, Any] | None, box: list[float]) -> dict[str, Any]:
    """The camera as right / up / forward directions. A user camera is {"eye", "target", "up"} in mm; without one,
    an isometric view from the front-right-top (z up) of the part."""
    lo, hi = np.asarray(box[:3], float), np.asarray(box[3:], float)
    centre = (lo + hi) / 2
    diag = float(np.linalg.norm(hi - lo)) or 1.0
    if camera and camera.get("eye") is not None and camera.get("target") is not None:
        eye, target = np.asarray(camera["eye"], float), np.asarray(camera["target"], float)
        up = np.asarray(camera.get("up") or [0, 0, 1], float)
        source = "the user's camera"
    else:
        target = centre
        eye = centre + np.array([1.0, -1.0, 0.8]) * diag
        up = np.array([0.0, 0.0, 1.0])
        source = "a default view from the front right, z up"
    fwd = _unit(target - eye)
    right = _unit(np.cross(fwd, up))
    if float(np.linalg.norm(right)) == 0:
        right = _unit(np.cross(fwd, np.array([0.0, 1.0, 0.0])))
    true_up = np.cross(right, fwd)
    return {"eye": eye, "target": target, "forward": fwd, "right": right, "up": true_up, "source": source,
            "diag": diag}


#: the named views a picture may ask for besides the user's own camera
NAMED_VIEWS = {
    "front": ([0, -1, 0], [0, 0, 1]), "back": ([0, 1, 0], [0, 0, 1]), "left": ([-1, 0, 0], [0, 0, 1]),
    "right": ([1, 0, 0], [0, 0, 1]), "top": ([0, 0, 1], [0, 1, 0]), "bottom": ([0, 0, -1], [0, 1, 0]),
    "iso": ([1, -1, 0.8], [0, 0, 1]), "iso_back": ([-1, 1, 0.8], [0, 0, 1]),
}


def named_camera(name: str, box: list[float]) -> dict[str, Any]:
    lo, hi = np.asarray(box[:3], float), np.asarray(box[3:], float)
    centre = (lo + hi) / 2
    diag = float(np.linalg.norm(hi - lo)) or 1.0
    d, up = NAMED_VIEWS.get(name, NAMED_VIEWS["iso"])
    return {"eye": list(centre + _unit(np.asarray(d, float)) * diag * 2), "target": list(centre), "up": up}


#: a click on a part whose faces have no number yet
NO_FACES_YET = ("the part's faces and edges are still being found, and have no number yet: a place is said by its body and by its "
                "millimetres; once they are found, look_part near that point names the face")
#: what is said in place of the gap to the next part
GAPS_NOT_MEASURED, NO_PART_ACROSS = "not measured", "no other part faces it at any point measured"
#: why a joined assembly counts otherwise than its file does
NOW_MORE = ("the parts are joined where they touch: bodies that overlap are cut into pieces, and where two meet they share faces, so "
            "the file's own numbers are other ones; tell the user the file's, and these only with the reason")
#: how many different values of each a part's finest things are told by, and the most places one value is told with
FINEST, FINEST_PLACES = 4, 8


def finest(facts: dict[str, Any]) -> dict[str, Any]:
    """The finest things the CAD draws, told before any mesh is planned: its shortest edges, narrowest faces, the faces that
    run out sharpest between two edges, and the sharpest corners between two faces (a groove goes into the part; one of 0
    degrees is a slit of no width), each value with every place it has. No limit says what is fine: whether any of it
    matters at the size planned is Opus's to say."""
    def told(kind: str, rows: list[dict[str, Any]], key: str, says: str, at: str) -> list[dict[str, Any]]:
        same: dict[float, list[dict[str, Any]]] = {}
        for r in sorted((r for r in rows if r.get(key) is not None), key=lambda r: r[key]):
            same.setdefault(float(r[key]), []).append(
                {kind: r["id"], "part": r["wedge_of"]} if key == "wedge_deg" and r.get("wedge_of") else
                {kind: r["id"], "parts": r.get("parts") or []})
            same[float(r[key])][-1].update({**({"at_mm": r[at]} if r.get(at) else {}),
                                            **({"groove": True} if key == "wedge_deg" and r.get("groove") else {})})
        return [{says: v, "places": p[:FINEST_PLACES], **({"more": len(p) - FINEST_PLACES} if len(p) > FINEST_PLACES else {})}
                for v, p in list(same.items())[:FINEST]]
    edges = [e for e in facts.get("edges") or [] if e.get("faces") and (e.get("length_mm") or 0) > 0]
    faces = [s for s in facts.get("faces") or [] if (s.get("width_mm") or 0) > 0]
    out = {"shortest_edges": told("edge", edges, "length_mm", "long_mm", "middle_mm"),
           "narrowest_faces": told("face", faces, "width_mm", "wide_mm", "centre_mm"),
           "sharpest_face_tips": told("face", faces, "sharpest_tip_deg", "deg", "tip_mm"),
           "sharpest_corners": told("edge", edges, "wedge_deg", "deg", "middle_mm")}
    return {k: v for k, v in out.items() if v}


class Scene:
    def __init__(self, scene_json: Path):
        self.path = Path(scene_json)
        self.facts: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
        arrays = np.load(self.path.with_suffix(".npz"))
        self.X, self.T, self.F = arrays["X"], arrays["T"], arrays["F"]
        self.L, self.Lc = arrays["L"], arrays["Lc"]
        #: how thin the part is and how close its walls stand, point by point ({}: not measured)
        self.near: dict[str, np.ndarray] = {k: arrays[k] for k in NARROW.KEYS if k in arrays.files}
        self.by_id: dict[str, dict[str, Any]] = {}
        for key in ("parts", "faces", "edges"):
            for row in self.facts[key]:
                self.by_id[row["id"]] = row

    @property
    def box(self) -> list[float]:
        return list(self.facts["box_mm"])

    @property
    def diag(self) -> float:
        return float(self.facts["diag_mm"])

    def surface_points(self, refs: list[Any] | None = None) -> np.ndarray:
        """The part's surface as drawn, as points (mm): the whole of it, or of the parts and faces named."""
        faces: set[int] = set()
        for r in refs or []:
            row = self.by_id.get(str(r)) or {}
            faces |= {int(f[1:]) for f in row.get("faces") or []} if BODIES.is_part(str(r)) else \
                {int(row["tag"])} if row and str(r)[:1] == "F" else set()
        tris = self.T[np.isin(self.F, sorted(faces))] if faces else self.T
        return np.asarray(self.X, float)[np.unique(tris)] if len(tris) else np.asarray(self.X, float)

    def exists(self, ref: str) -> bool:
        return ref == "all" or ref in self.by_id

    # -- where things are on the user's screen --------------------------------------------------------------------
    def on_screen(self, point: list[float], basis: dict[str, Any]) -> dict[str, float]:
        """Where a point sits in the picture the camera makes: x -1 left edge .. +1 right edge, y -1 bottom .. +1
        top, depth 0 nearest .. 1 farthest point of the part."""
        p = np.asarray(point, float)
        half = basis["diag"] / 2
        rel = p - basis["target"]
        lo, hi = np.asarray(self.box[:3]), np.asarray(self.box[3:])
        corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
        depths = (corners - basis["eye"]) @ basis["forward"]
        d = float((p - basis["eye"]) @ basis["forward"])
        span = float(depths.max() - depths.min()) or 1.0
        return {"x": round(float(rel @ basis["right"]) / half, 3), "y": round(float(rel @ basis["up"]) / half, 3),
                "depth": round((d - float(depths.min())) / span, 3)}

    def _where(self, row: dict[str, Any]) -> list[float]:
        return row.get("centre_mm") or row.get("middle_mm") or [0, 0, 0]

    def with_screen(self, row: dict[str, Any], basis: dict[str, Any] | None) -> dict[str, Any]:
        # (while some of it is not measured yet, what is none is left out: none would read as "there is none")
        waiting = bool((self.facts.get("loaded") or {}).get("waiting"))
        out = {k: v for k, v in row.items() if k != "tag" and not (waiting and v is None)}
        if basis is not None:
            out["on_screen"] = self.on_screen(self._where(row), basis)
            n = row.get("outward_normal")
            if n:
                out["faces_the_camera"] = bool(float(np.dot(n, -basis["forward"])) > 0.05)
        return out

    def wall_of(self, part: dict[str, Any]) -> dict[str, float]:
        """How thin a part is, measured: its wall (twice its volume over its surface: a plate's own thickness, less on a
        chunky part) and how many times wider than that wall it is; {} when it holds no volume."""
        area = float(part.get("area_mm2") or 0.0) or \
            sum(float((self.by_id.get(f) or {}).get("area_mm2") or 0.0) for f in dict.fromkeys(part.get("faces") or []))
        volume = float(part.get("volume_mm3") or 0.0)
        if area <= 0.0 or volume <= 0.0:
            return {}
        wall = 2.0 * volume / area
        return {"wall_mm": float(f"{wall:.4g}"), "times_wider": float(f"{(volume / wall) ** 0.5 / wall:.3g}")}

    @functools.cached_property
    def _across(self) -> dict[str, dict[str, Any]]:
        return NARROW.nearest_across(self.near, {f["id"]: f.get("parts") or [] for f in self.facts["faces"]})

    def _next_part(self, ref: str) -> dict[str, Any] | str:
        """The part that stands nearest across open space, as measured; said as well where none was met or nothing is measured yet
        (three things that would all read as "no gap" when left out)."""
        return self._across.get(ref) or (NO_PART_ACROSS if self.near else GAPS_NOT_MEASURED)

    def parts(self, basis: dict[str, Any] | None) -> list[dict[str, Any]]:
        rows = []
        for p in self.facts["parts"]:
            b = p["box_mm"]
            row = self.with_screen(p, basis)
            row["size_mm"] = [round(b[3] - b[0], 4), round(b[4] - b[1], 4), round(b[5] - b[2], 4)]
            row["face_count"] = len(p["faces"])
            row.update(self.wall_of(p))
            if len(self.facts["parts"]) > 1:
                row["next_part_across_a_gap"] = self._next_part(p["id"])
            row.pop("faces", None)
            rows.append(row)
        return rows

    def faces_edges(self, refs: list[str] | None, near: dict[str, Any] | None, basis: dict[str, Any] | None,
                    want: str = "both", limit: int = 80) -> dict[str, Any]:
        """Faces and edges of the named parts/faces (a part's own; a face and its edges), or those nearest a point;
        largest first, at most `limit` of each."""
        if self.faces_to_come():
            return {"not_known_yet": NO_FACES_YET}
        faces, edges = [], []
        if near is not None:
            p = np.asarray(near.get("point") or [0, 0, 0], float)
            r = float(near.get("radius_mm") or self.diag / 10)
            for f in self.facts["faces"]:
                if self._dist_box(p, f["box_mm"]) <= r:
                    faces.append(f)
            for e in self.facts["edges"]:
                if self._dist_box(p, e["box_mm"]) <= r:
                    edges.append(e)
        else:
            chosen = set(refs or ["all"])
            for f in self.facts["faces"]:
                if "all" in chosen or f["id"] in chosen or chosen & set(f["parts"]):
                    faces.append(f)
            face_ids = {f["id"] for f in faces}
            for e in self.facts["edges"]:
                if "all" in chosen or e["id"] in chosen or chosen & set(e["parts"]) or face_ids & set(e["faces"]):
                    edges.append(e)
        faces.sort(key=lambda f: -float(f.get("area_mm2") or 0))
        edges.sort(key=lambda e: -float(e.get("length_mm") or 0))
        out: dict[str, Any] = {}
        if want in ("both", "faces"):
            open_to = {"gap_mm": None} if self.near else {}         # (none: no wall faces it at any point measured)
            out["faces"] = [{**self.with_screen(f, basis), **self._across.get(f["id"], open_to)} for f in faces[:limit]]
            if len(faces) > limit:
                out["more_faces"] = len(faces) - limit
        if want in ("both", "edges"):
            out["edges"] = [self.with_screen(e, basis) for e in edges[:limit]]
            if len(edges) > limit:
                out["more_edges"] = len(edges) - limit
        return out

    @staticmethod
    def _dist_box(p: np.ndarray, b: list[float]) -> float:
        lo, hi = np.asarray(b[:3]), np.asarray(b[3:])
        return float(np.linalg.norm(np.maximum(0, np.maximum(lo - p, p - hi))))

    # -- what a pick points at -----------------------------------------------------------------------------------
    def drawn(self, face: str) -> np.ndarray:
        """A face's triangles (n, 3, 3), as the part is drawn."""
        return np.asarray(self.X, float)[self.T[self.F == int(face[1:])]]

    def faces_near(self, point: Any, leave: Any = (), most: int = 2) -> list[tuple[float, str]]:
        """The faces nearest a point, each with its exact distance (mm), nearest first. (A long round face is drawn as strips
        whose middles are far from its ends: by the triangles' middles a point on the wall of a long bore was
        said to be on the outside of the pipe)"""
        gone = set(leave)
        return self._nearest_of([r for r in self.facts["faces"] if r["id"] not in gone], self.drawn, point, most)

    def _nearest_of(self, rows: list[dict[str, Any]], drawn: Any, point: Any, most: int) -> list[tuple[float, str]]:
        """Of these faces or bodies (`drawn`: one's triangles by its id), those nearest a point, by their triangles."""
        from meshpipeline.cad.scout_probe import _point_triangle_distance as distance
        p = np.asarray(point, float)
        best: list[tuple[float, str]] = []
        for low, one in sorted((self._dist_box(p, r["box_mm"]) if r.get("box_mm") else 0.0, str(r["id"])) for r in rows):
            if len(best) == most and low >= best[-1][0]:
                break
            if len(tris := drawn(one)):
                best = sorted([*best, (float(np.nanmin(distance(p, tris))), one)])[:most]
        return best

    # -- a part whose faces have no number yet (an assembly before its join, a triangle file before its split) ---
    def faces_to_come(self) -> bool:
        return not self.facts["faces"] and bool((self.facts.get("loaded") or {}).get("waiting"))

    def _body_at(self, point: Any) -> dict[str, Any]:
        """What a place is on while no face has a number: the body nearest it, when there are any."""
        def drawn(body: str) -> np.ndarray:
            return np.asarray(self.X, float)[self.T[np.isin(self.F, [int(f[1:]) for f in self.by_id[body]["faces"]])]]
        near = self._nearest_of(self.facts["parts"], drawn, point, 1)
        return {**({"body": near[0][1], "body_gap_mm": round(near[0][0], 4)} if near else {}), "not_found": NO_FACES_YET}

    def nearest(self, point: list[float]) -> dict[str, Any]:
        """The face and the edge nearest a picked point (geometry, not words)."""
        p = np.asarray(point, float)
        out: dict[str, Any] = {"point_mm": [round(float(v), 4) for v in p]}
        if near := self.faces_near(p, most=1):
            out["face"], out["face_gap_mm"] = near[0][1], round(near[0][0], 4)
        elif self.faces_to_come():
            return {**out, **self._body_at(p)}
        if len(self.L):
            j = int(np.argmin(np.linalg.norm(self.L - p, axis=1)))
            out["edge"] = f"E{int(self.Lc[j])}"
            out["edge_gap_mm"] = round(float(np.linalg.norm(self.L[j] - p)), 4)
        return out

    def match_face(self, sig: dict[str, Any]) -> str | None:
        """The face of this part a picked face is (geometry, not words): the console's face map gives its area and
        centre; the face with the same area (5%) nearest that centre (2% of the part's size) is it. The map's unit is
        tried as metres first, then as the part's own unit. None when no face fits."""
        got = self._matched(sig)
        return got[0] if got else None

    def _matched(self, sig: dict[str, Any]) -> tuple[str, float] | None:
        """match_face's face, with the millimetres per unit of the map it fitted in."""
        try:
            area = float(sig["area_m2"])
            cen = np.asarray(sig["centroid_m"], float).reshape(3)
        except (KeyError, TypeError, ValueError):
            return None
        best: tuple[float, str] | None = None
        for k in (1000.0, 1.0, 25.4):
            for f in self.facts["faces"]:
                a = float(f.get("area_mm2") or 0.0)
                if a <= 0 or abs(a - area * k * k) > 0.05 * a:
                    continue
                d = float(np.linalg.norm(np.asarray(f.get("centre_mm") or [0, 0, 0], float) - cen * k))
                if d <= 0.02 * self.diag and (best is None or d < best[0]):
                    best = (d, str(f["id"]))
            if best is not None:
                return best[1], k
        return None

    def what(self, refs: list[str]) -> list[dict[str, Any]]:
        """What each named face or edge IS, from the part's facts: its kind and its own size (a 1.5 mm radius cylinder,
        a 40 mm long line), and how thin the wall behind a face is (17 Dec, Areen: "why doesn't Opus see the squashed
        elements and fix them?" - slivers in a 1.4 mm wall beside 3 mm holes, the wall never said). The place a worst
        element is said at comes from here, never a guess (live run 1)."""
        rows = {r["id"]: r for r in [*self.facts["faces"], *self.facts["edges"]]}
        keep = ("id", "kind", "radius_mm", "area_mm2", "length_mm", "thickness_mm", "centre_mm", "middle_mm", "parts",
                "neighbours")
        return [{k: rows[r][k] for k in keep if rows[r].get(k) not in (None, [])} for r in refs or () if r in rows]

    def describe_pick(self, pick: dict[str, Any]) -> dict[str, Any]:
        """A pick in the engineer's own ids and millimetres: the face it is, and where on it they clicked with how wide
        their view was there (contracts/user_notes.where_clicked says it). A click on no face, or on one that was not
        found, says the nearest face and how far it is. A mark (`point`) is its nearest face and edge."""
        if pick.get("point") is not None:
            got = self.nearest(pick["point"])
            got.update({k: v for k, v in pick.items() if k != "point"})
            return got
        got, to_mm = {k: v for k, v in pick.items() if k not in ("sig", "point_m", "view_m")}, 1000.0
        if isinstance(pick.get("sig"), dict):
            found = self._matched(pick["sig"])
            got["face"], to_mm = found if found else (got.get("face"), to_mm)
            if not got["face"]:
                got["not_found"] = "no face of this part has that face's area and centre: LOOK and ask if unsure"
        if pick.get("point_m"):
            got["point_mm"] = [round(float(v) * to_mm, 4) for v in pick["point_m"]]
            if pick.get("view_m"):
                got["view_mm"] = float(f"{float(pick['view_m']) * to_mm:.3g}")
            if not got.get("face") and (near := self.faces_near(got["point_mm"], most=1)):
                got["nearest_face"], got["face_gap_mm"] = near[0][1], round(near[0][0], 4)
        if self.faces_to_come():
            # (a click while the part is still being read: its place in space stands, and finds its face once there are any)
            got = {k: v for k, v in got.items() if k not in ("face", "label")}       # (the page's own numbers: none of ours)
            got.update(self._body_at(got["point_mm"]) if got.get("point_mm") else {"not_found": NO_FACES_YET})
        return got

    def summary(self) -> dict[str, Any]:
        f = self.facts
        out = {"parts": len(f["parts"]), "faces": len(f["faces"]), "edges": len(f["edges"]),
               "box_mm": f["box_mm"], "diag_mm": f["diag_mm"], "bonded": f.get("loaded", {}).get("bonded")}
        if drawn := finest(f):
            out["finest_in_the_cad"] = drawn
        if f.get("loaded", {}).get("bond_words"):
            # parts not in the one conformal mesh: left out as asked, or not joined and nobody has said what to do there, which
            # stops a build (engineer/gmsh_prep.bond)
            out["apart"] = [f"P{t}" for t in f["loaded"].get("apart") or []]
            out["bond_words"] = f["loaded"]["bond_words"]
            if f["loaded"].get("not_joined"):
                out["not_joined"] = [{**r, "meets": [x["part"] for x in r["meets"]]} for r in f["loaded"]["not_joined"]]
        if f.get("loaded", {}).get("read_words"):
            out["read_words"] = f["loaded"]["read_words"]      # (what the reading could not do as asked)
        # HOW THE PART WAS READ (17 Dec): any reading but the exact CAD one says so in one plain line, a size that
        # differs from the geometry check's is said, and a part read from the check's facts alone carries them
        loaded = f.get("loaded") or {}
        if loaded.get("size_known") is False:
            del out["box_mm"], out["diag_mm"]       # nobody has measured it yet
        if loaded.get("read_as") == "facts":
            for k in ("parts", "faces", "edges", "bonded", "finest_in_the_cad"):
                out.pop(k, None)                    # not counted: never said as none
        if loaded.get("waiting"):
            out["not_measured_yet"] = list(loaded["waiting"])      # (none in a face's or an edge's facts says nothing about it)
            if loaded.get("whole"):
                out["whole"] = loaded["whole"]
                for k in ("parts", "faces", "edges", "bonded", "finest_in_the_cad"):
                    out.pop(k, None)                # (still being found: never said as none)
        drawn = dict(loaded.get("as_drawn") or {})
        if BODIES.as_drawn(f):
            for k in ("parts", "faces", "edges", "bonded", "finest_in_the_cad"):
                out.pop(k, None)                    # (counted once they are joined)
            out = {**drawn, **out}
        elif drawn and (drawn["bodies"], drawn["faces"]) != (len(f["parts"]), len(f["faces"])):
            out["in_the_file"] = {**drawn, "why": NOW_MORE}
        if loaded.get("file"):
            out["file"] = loaded["file"]
        if loaded.get("reading"):
            out["reading"] = loaded["reading"]
        if (loaded.get("check") or {}).get("says"):
            out["size_against_check"] = loaded["check"]["says"]
        if loaded.get("check_facts"):
            out["check_measured"] = loaded["check_facts"]
        if loaded.get("faces_open"):
            out["faces_open"] = loaded["faces_open"]
        if loaded.get("open_surface"):
            # A TRIANGLE FILE THAT DOES NOT CLOSE (22 Dec): where, with the plan as in the run (gmsh_facts.load_surface)
            out["does_not_close"] = loaded["open_surface"]
        if loaded.get("closed_here") and not loaded.get("read_words"):
            out["done_to_the_triangles"] = loaded["closed_here"]
        if loaded.get("unit"):
            # A FILE THAT STATES NO UNIT (17 Dec): the check's guess, how sure it is and the other reading
            out["unit"] = loaded["unit"]
        if loaded.get("solid_from_faces"):
            out["solid_from_faces"] = (f"the file holds faces only (no solid); {loaded['solid_from_faces']} solid(s) "
                                       "made from the faces that close, as the run reads it")
        return out

