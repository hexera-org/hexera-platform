# Responsibility: Where a measured point is on the part, in plain words: the faces it is on or nearest to and what they are, the sides of the part it is nearest, the nearest opening the user named; and the three things a closing message has to place - the worst angle, the worst shape and the largest miss.
# Boundaries: geometry only, from the part's drawn faces and the points the measuring wrote. It names no feature it did not measure ("a hole" is a full round face that curves inwards), judges nothing and writes no message: Opus does, from these words.
# Collaborates with: engineer/scene.py (the part's faces), engineer/session.py (what Opus reads of the mesh it delivers and of a stop), engineer/checker.py (reads the message against the same places), engineer/acceptance.py (what a check line measures).
"""A PLACE IS SAID FROM ITS POINT, NEVER FROM MEMORY OR A PICTURE (live manifold, 22 Dec: the worst angle, 68.9 degrees, sat at
the closed far end of the main pipe, x = 392.9 of 400 mm; the message said "near the 50 mm inlet end", which is at x = 0: the
record gave the point's three numbers and nothing else)."""
from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable, Mapping
from typing import Any

import numpy as np

logger = logging.getLogger(__name__)

#: a face's or an edge's kind in words
KIND_WORDS = {"Plane": "flat face", "Cylinder": "cylindrical face", "Cone": "conical face", "Sphere": "spherical face",
              "Torus": "rounded face", "Line": "straight edge", "Circle": "circular edge", "Ellipse": "curved edge"}
#: what a message has no use for: the corners a picture outlines, and what a place in words says better
_NOT_FOR_WORDS = ("corners_mm", "pair_mm", "pair_corners_mm", "touches_what")
#: the measured place a check line's number was read at, in the build's numbers (acceptance.MEASURES)
_READ_AT: dict[str, tuple[Any, ...]] = {
    "min_quality": ("worst_elements", 0), "inverted": ("worst_elements", 0), "max_non_ortho": ("worst_elements", 0),
    "gap_to_cad": ("gap_to_cad",), "growth": ("growth", "worst_at", 0),
    "first_layer": ("wall_layers", "first_layer_mm"), "layer_stack": ("wall_layers", "whole_stack_mm")}
#: a check line's places that are not on one spot
_WHOLE = {"all": "the whole part", "wall": "the whole wall", "fluid": "the fluid inside"}
NO_PLACE = "not measured: say no place for it"


def _no(v: float) -> str:
    return f"{float(v):.0f}" if abs(float(v)) >= 100 else f"{float(v):.3g}"


def _mm(v: float) -> str:
    return f"{_no(v)} mm"


def row_words(row: Mapping[str, Any]) -> str:
    """One face or edge (Scene.what's row) in words: what it is and its own size - never its id."""
    edge = str(row.get("id") or "")[:1] == "E"
    words = f"a {KIND_WORDS.get(str(row.get('kind') or ''), 'curved edge' if edge else 'curved face')}"
    if row.get("radius_mm") and str(row.get("kind") or "") in KIND_WORDS:       # (a free-form face has a radius at one point only)
        words += f" of radius {float(row['radius_mm']):g} mm"
    if edge and row.get("length_mm"):
        words += f", {float(row['length_mm']):g} mm long"
    return words


def _point(v: Any) -> bool:
    return isinstance(v, list | tuple) and len(v) == 3 and all(isinstance(x, int | float) and not isinstance(x, bool) for x in v)


def _on_part(refs: Any) -> list[str]:
    """The faces and edges among what a row names."""
    return [str(r) for r in ([refs] if isinstance(refs, str) else refs or []) if str(r)[:1] in ("F", "E") and str(r)[1:].isdigit()]


class Places:
    """One part's places in words. `openings`: the run's own openings ({name, centre_mm or near_mm}); `groups`: the names
    the user's faces go by ({face id: name})."""

    def __init__(self, scene: Any, openings: Iterable[Mapping[str, Any]] = (), groups: Mapping[str, str] | None = None):
        self.sc, self.groups = scene, dict(groups or {})
        self.rows = {r["id"]: r for r in [*scene.facts["faces"], *scene.facts["edges"]]}
        self.openings = [(str(o["name"]), np.asarray(at, float)) for o in openings
                         if _point(at := o.get("centre_mm") or o.get("near_mm"))]
        self._words: dict[str, str] = {}

    def face(self, face: str) -> str:
        """What a face is: its kind and size, which way it curves, whether it goes right round, the user's name for it."""
        if face not in self._words:
            row = self.rows[face]
            words, tris = row_words(row), self.sc.drawn(face)
            if len(tris):
                words += self._flat_size(tris) if row.get("kind") == "Plane" else self._curve(row, tris)
            self._words[face] = words + (f', named "{self.groups[face]}"' if face in self.groups else "")
        return self._words[face]

    @staticmethod
    def _normals(tris: np.ndarray) -> np.ndarray:
        return np.cross(tris[:, 1] - tris[:, 0], tris[:, 2] - tris[:, 0])

    def _flat_size(self, tris: np.ndarray) -> str:
        """A flat face's two sides, along the part's own directions in its plane."""
        n = self._normals(tris).sum(axis=0)
        if not np.linalg.norm(n):
            return ""
        n /= np.linalg.norm(n)
        u = np.eye(3)[int(np.argmin(np.abs(n)))]
        u = u - n * float(u @ n)
        u /= np.linalg.norm(u)
        sides = sorted((float(np.ptp(tris.reshape(-1, 3) @ d)) for d in (u, np.cross(n, u))), reverse=True)
        return f" ({_no(sides[0])} by {_mm(sides[1])})"

    def _curve(self, row: Mapping[str, Any], tris: np.ndarray) -> str:
        """Which way a round face curves (its outward normals point to its own middle on the inside of a hole), and whether it
        goes right round: the CAD then has its seam in the face's edges twice."""
        c = tris.mean(axis=1)
        n = self._normals(tris)
        area = np.linalg.norm(n, axis=1)
        middle = (c * area[:, None]).sum(axis=0) / (area.sum() or 1.0)
        inwards = float(((middle - c) * n).sum()) > 0
        edges = list(row.get("edges") or [])
        if str(row.get("kind") or "") not in KIND_WORDS:
            wide = sorted((float(v) for v in np.ptp(tris.reshape(-1, 3), axis=0)), reverse=True)
            return f" ({_no(wide[0])} by {_mm(wide[1])}, curving {'inwards' if inwards else 'outwards'})"
        if str(row.get("kind")) in ("Cylinder", "Cone") and len(set(edges)) < len(edges):
            return " (the inside of a round hole)" if inwards else " (the outside of a round part)"
        return f" (curving {'inwards' if inwards else 'outwards'})"

    def edge(self, edge: str) -> str:
        """What an edge is and the faces it is between."""
        row = self.rows[edge]
        between = [self.face(f) for f in dict.fromkeys(row.get("faces") or []) if f in self.rows][:2]
        return row_words(row) + (f", between {' and '.join(between)}" if len(between) == 2 else "")

    def sides(self, p: np.ndarray, most: int = 2) -> str:
        """The sides of the part a point is nearest, in shares of the part's own lengths, with the distance in mm."""
        lo, hi = np.asarray(self.sc.box[:3], float), np.asarray(self.sc.box[3:], float)
        rows: list[tuple[float, int, str]] = []
        out: list[str] = []
        for k, axis in enumerate("xyz"):
            long = float(hi[k] - lo[k])
            if long <= 0:
                continue
            for sign, inside in (("-", float(p[k] - lo[k])), ("+", float(hi[k] - p[k]))):
                if inside < 0:
                    out.append(f"{_mm(-inside)} beyond the part's {sign}{axis} side")
                rows.append((inside / long, k, f"{_mm(inside)} from its {sign}{axis} side"))
        if out:
            return " and ".join(out)
        near: dict[int, str] = {}
        for _share, k, words in sorted(rows):
            near.setdefault(k, words)
        near = dict(list(near.items())[:most])
        size = ", ".join(f"{_mm(hi[k] - lo[k])} along {'xyz'[k]}" for k in near)
        return f"on the part, {' and '.join(near.values())} (it is {size})" if near else ""

    def at(self, point: Any, on: Iterable[str] = ()) -> str:
        """Where a measured point is. `on`: the faces and edges the thing measured there lies on, when the measuring says."""
        p = np.asarray(point, float)
        refs = [r for r in _on_part(list(on)) if r in self.rows]
        edges, faces = [r for r in refs if r[0] == "E"], [r for r in refs if r[0] == "F"]
        there = [self.edge(e) for e in edges[:1]] or [self.face(f) for f in faces[:2]]
        beside = {f for e in edges for f in self.rows[e].get("faces") or []} | set(faces)
        near = self.sc.faces_near(p, leave=beside, most=1 if there else 2)
        said = [f"on {' and '.join(there)}"] if there else []
        said += [f"{_mm(d)} from {self.face(f)}" for d, f in near]
        parts = [", ".join(said), self.sides(p)]
        if self.openings:
            far, name = min((float(np.linalg.norm(at - p)), name) for name, at in self.openings)
            parts.append(f"the nearest opening is {name}, its middle {_mm(far)} away")
        return "; ".join(x for x in parts if x)

    def of(self, refs: Any) -> str:
        """The places a check line or a command names, in words: the same kind of face said once, with how many."""
        said: Counter[str] = Counter()
        parts = {str(r.get("id")): str(r.get("name") or "") for r in self.sc.facts.get("parts") or []}
        for r in refs or []:
            if isinstance(r, Mapping):
                its = next((list(v) for v in r.values() if isinstance(v, list | tuple) and len(v) >= 4), None)
                ends = np.asarray((its or [])[:6 if its and len(its) >= 6 else 3], float).reshape(-1, 3)
                said["the region set there" + (f", its middle {self.at(ends.mean(axis=0))}" if its else "")] += 1
            elif str(r) in parts:
                said[_WHOLE["all"] if len(parts) == 1 else f"the part {parts[str(r)] or 'named'}"] += 1
            elif str(r) in _WHOLE:
                said[_WHOLE[str(r)]] += 1
            elif str(r) in self.rows:
                said[self.edge(str(r)) if str(r)[:1] == "E" else self.face(str(r))] += 1
        return "; ".join(w if n == 1 else f"{n} places, each {w}" for w, n in said.items())

    def beside(self, got: Any) -> Any:
        """A piece of the record with its place in words beside every point it measured (at_mm -> place, max_at_mm ->
        max_place)."""
        if isinstance(got, Mapping):
            out: dict[str, Any] = {}
            for k, v in got.items():
                if k in _NOT_FOR_WORDS:
                    continue
                out[k] = self.beside(v)
                if str(k).endswith("at_mm") and _point(v):
                    out[f"{str(k)[:-len('at_mm')]}place"] = self.at(v, _on_part(got.get("touches")))
            return out
        if isinstance(got, list | tuple):
            return [self.beside(v) for v in got]
        return got

    def placed(self, row: dict[str, Any]) -> dict[str, Any]:
        """A worst element's row with its place in words."""
        return {**row, "place": self.at(row["at_mm"], _on_part(row.get("touches")))} if _point(row.get("at_mm")) else row

    def of_line(self, line: Mapping[str, Any], numbers: Mapping[str, Any]) -> str:
        """Where a check line's number was measured: the spot it was read at, else the places the line names; "" when neither."""
        m = line.get("measure") or {}
        got: Any = numbers
        for step in _READ_AT.get(str(m.get("what")), (None,)):
            try:
                got = got[step]
            except (KeyError, IndexError, TypeError):
                got = None
                break
        if isinstance(got, Mapping):
            spot = self.beside({k: v for k, v in got.items() if not isinstance(v, list) or _point(v) or k == "touches"})
            if place := next((v for k, v in spot.items() if str(k).endswith("place")), ""):
                return str(place)
        return self.of(m.get("where"))


def of_run(session: Any) -> Places | None:
    """The places of a run's part, with its openings and the names its faces go by; None when the part is not read (a message
    then says no place)."""
    try:
        groups = {f: str(c["name"]) for c in session.s["controls"] if c.get("op") == "group" for f in c.get("faces") or []}
        return Places(session._ensure_scene(), session._named(), groups)
    except Exception:      # noqa: BLE001 - the places are words beside the numbers; the numbers stand
        logger.info("engineer: the part's places were not read", exc_info=True)
        return None


def worst(places: Places | None, build: Mapping[str, Any], rows: list[dict[str, Any]], lines: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    """THE THREE THINGS A CLOSING MESSAGE PLACES, each with its measured number and its place in words, or with no place when
    none was measured: {"worst_angle" (a flow mesh), "worst_shape", "largest_miss"}. `rows`: what the mesh is short of
    (session._not_met); the largest is the one farthest past its own bar."""
    n = build.get("numbers") or {}
    q = n.get("quality") or {}
    elements = [e for e in n.get("worst_elements") or [] if isinstance(e, Mapping)]

    def placed(row: Mapping[str, Any] | None) -> str:
        at = (row or {}).get("at_mm")
        return places.at(at, _on_part((row or {}).get("touches"))) if places is not None and _point(at) else NO_PLACE

    out: dict[str, Any] = {}
    if q.get("max_non_ortho") is not None:
        row = next((e for e in elements if e.get("non_ortho_deg") is not None), None)
        out["worst_angle"] = {"degrees": (row or {}).get("non_ortho_deg", q["max_non_ortho"]), "place": placed(row),
                              "is": "non-orthogonality: 0 is a face square to the line between its two cells"}
        skew = n.get("worst_skewness")
        if q.get("max_skewness") is not None:
            out["worst_shape"] = {"skewness": (skew or {}).get("skewness", q["max_skewness"]), "place": placed(skew),
                                  "is": "skewness: 0 is best"}
    elif q.get("min") is not None:
        row = elements[0] if elements else None
        out["worst_shape"] = {"shape": (row or {}).get("shape", q["min"]), "limit": q.get("limit"), "place": placed(row),
                              "is": "1 is ideal, under 0 is inverted"}
    if rows:
        off = build.get("scores") or {}
        row = max(rows, key=lambda r: float(off.get(r.get("id")) or 0.0))
        line = next((ln for ln in lines if ln.get("id") == row.get("id")), None)
        where = places.of_line(line, n) if places is not None and line is not None else ""
        out["largest_miss"] = {k: row.get(k) for k in ("what", "asked", "built")} | {"place": where or row.get("where") or NO_PLACE}
    return out


def stopped(places: Places | None, raw: Mapping[str, Any], step: str) -> dict[str, Any]:
    """WHERE A BUILD STOPPED, for the message that tells it: the step, its reason and its place in words."""
    from meshpipeline.contracts import fix_spot as FX
    spots = [s for s in raw.get("places") or [] if isinstance(s, Mapping)] or [{"at_mm": p} for p in raw.get("at_mm") or []]
    first = next((s for s in spots if _point(s.get("at_mm"))), None)
    where = ""
    if places is not None:      # (the stop's own faces are those of all its places: only a place's own say what it is on)
        where = places.at(first["at_mm"], _on_part(first.get("faces"))[:2]) if first else places.of(_on_part(raw.get("faces"))[:2])
    more = max(len(spots), int(raw.get("places_in_all") or 0)) - 1
    return {"step": step, "reason": FX.ends(raw.get("why")), "place": where or NO_PLACE, **({"more_places": more} if where and more > 0 else {})}
