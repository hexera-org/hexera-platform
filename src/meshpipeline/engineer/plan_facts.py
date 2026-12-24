# Responsibility: THE FACTS THAT DECIDE WHETHER A PLAN CAN WORK ON THIS PART, as numbers with their place: what the part's
#   narrowest places are, and what the plan being made (sizes, layers, count) comes to at them. Opus reads them beside its
#   plan before Proceed. (22 Dec: 15 layers came to 48 mm on a blade 4 mm thick, and nobody saw it before the build.)
# Boundaries: pure; numbers and places only. Nothing here judges, warns, recommends or changes a value, names a kind of
#   part, or holds a limit: Opus decides what fits. A thing not measured is not said.
# Collaborates with: engineer/narrow_places.py (the points, measured as the part is read), engineer/wall_stack.py (what
#   layers come to on each mesher), engineer/gmsh_sizes.py (FEA's own sizes), engineer/ws_tools/plan_check.py (says them).
from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

import numpy as np

from meshpipeline.engineer import controls as CTRL
from meshpipeline.engineer import wall_stack as STACK
from meshpipeline.engineer.mesh_as import MIX, SOLID
from meshpipeline.engines.gmsh.fea_tiny import TINY_SHARE

#: the shares of the wall the part's thickness is said at (the least alone can be one sharp tip)
SHARES = (0.01, 0.05, 0.5)
#: an edge or a face shorter than this share of the part is a point the file writes as one
NO_LENGTH = 1e-7
#: the most size and layer lines said, the finest and thickest first (the rest are counted)
LINES = 6
USER, OPUS, MESHER = "the user's", "yours", "the mesher's own, nobody set it"


def _mm(v: float) -> str:
    return f"{float(v):.3g}" if abs(v) < 1000 else f"{float(v):.0f}"


def _share(v: float) -> str:
    return "none" if v <= 0 else "under 0.1%" if v < 0.001 else f"{100 * v:.2g}%" if v < 0.995 else "all"


class Near:
    """The measured points (narrow_places.KEYS): what is under and over the wall, all of it or the faces named."""

    def __init__(self, near: Mapping[str, Any], face_rows: Mapping[str, Mapping[str, Any]]):
        self.at, self.face = np.asarray(near["near_at"], float), np.asarray(near["near_face"])
        self.area = np.asarray(near["near_area"], float)
        self.solid, self.gap = np.asarray(near["near_solid"], float), np.asarray(near["near_gap"], float)
        self.across = np.asarray(near["near_across"])
        self.rows = face_rows

    def on(self, where: Any) -> np.ndarray:
        """Which points a command's places cover: all of them for 'all', a part's faces, a face; none for an edge or a
        region in space."""
        refs = [str(w) for w in where or ["all"] if isinstance(w, str)]
        if "all" in refs:
            return np.ones(len(self.face), dtype=bool)
        faces = {int(r[1:]) for r in refs if r[:1] == "F" and r[1:].isdigit()}
        parts = {r for r in refs if r[:1] == "P"}
        if parts:
            faces |= {int(f[1:]) for f, row in self.rows.items() if parts & set(row.get("parts") or [])}
        return np.isin(self.face, sorted(faces))

    def least(self, v: np.ndarray, on: np.ndarray) -> int | None:
        rows = np.nonzero(on & np.isfinite(v))[0]
        return int(rows[np.argmin(v[rows])]) if len(rows) else None

    def share(self, hit: np.ndarray, on: np.ndarray) -> float:
        whole = float(self.area[on].sum())
        return float(self.area[on & hit].sum()) / whole if whole > 0 else 0.0

    def at_share(self, v: np.ndarray, q: float) -> float | None:
        order = np.argsort(v, kind="stable")
        upto = np.cumsum(self.area[order])
        got = float(v[order][min(int(np.searchsorted(upto, q * upto[-1])), len(v) - 1)])
        return got if np.isfinite(got) else None

    def place(self, i: int, gap: bool = False) -> str:
        x, y, z = (f"{v:.4g}" for v in self.at[i])
        a, b = f"F{int(self.face[i])}", f"F{int(self.across[i])}"
        return f"at ({x}, {y}, {z}) " + ((f"between {a} and {b}" if a != b else f"across {a}") if gap else f"on {a}")


def near_of(scene: Any) -> Near | None:
    """The scene's measured points, or None (a part still being read, one read before they were measured)."""
    near = getattr(scene, "near", None)
    if not isinstance(near, Mapping) or not len(near.get("near_at", ())):
        return None
    return Near(near, {str(f["id"]): f for f in (getattr(scene, "facts", None) or {}).get("faces") or []})


def _words(fluid: bool) -> tuple[str, str]:
    """What is under and over the wall: in a file that IS the fluid the two change places."""
    return ("the passage", "solid between passages") if fluid else ("the solid", "the space between facing walls")


def part_text(scene: Any, *, fluid: bool = False) -> str:
    """The part's own narrow places, before any plan: "" when they were not measured."""
    n = near_of(scene)
    if n is None:
        return ""
    whole = np.ones(len(n.face), dtype=bool)
    said = []
    for v, word, gap in ((n.solid, _words(fluid)[0], False), (n.gap, _words(fluid)[1], True)):
        i = n.least(v, whole)
        if i is None:
            continue
        shares = [(q, n.at_share(v, q)) for q in SHARES]
        more = ", ".join(f"{_mm(got)} mm or less on {100 * q:g}% of the surface" for q, got in shares if got is not None)
        said.append(f"{word}: {_mm(v[i])} mm at its narrowest, {n.place(i, gap)}" + (f"; {more}" if more else "")
                    + (f"; {_share(n.share(np.isfinite(v), whole))} of the surface faces another wall" if gap else ""))
    faces, edges = scene.facts.get("faces") or [], scene.facts.get("edges") or []
    small = []
    for rows, key, word in ((faces, "width_mm", "narrowest face {id}, {v} mm wide"),
                            (faces, "radius_mm", "tightest round face {id}, radius {v} mm"),
                            (edges, "length_mm", "shortest edge {id}, {v} mm")):
        held = [r for r in rows if isinstance(r.get(key), int | float) and r[key] > NO_LENGTH * float(scene.facts.get("diag_mm") or 0)]
        if held:
            r = min(held, key=lambda q: q[key])
            small.append(word.format(id=r["id"], v=_mm(r[key])))
    if small:
        said.append("smallest features in the file: " + "; ".join(small))
    return ("THE PART'S NARROW PLACES, measured as it was read (points spread over every face, millimetres): "
            + ". ".join(said) + ".") if said else ""


def _who(c: Mapping[str, Any], key: str) -> str:
    src = (c.get("sources") or {}).get(key)
    return USER if isinstance(src, dict) and src.get("from") in ("user", CTRL.FROM_CARD) else OPUS


def _places(where: Any) -> str:
    refs = [w if isinstance(w, str) else "a region" for w in where or ["all"]]
    return "the whole part" if "all" in refs else ", ".join(refs[:6]) + (f" and {len(refs) - 6} more" if len(refs) > 6 else "")


def _against(n: Near, on: np.ndarray, length: float, *, cfd: bool, inside: bool, fluid: bool, flat: bool,
             stack: bool = False) -> list[str]:
    """One length (an element's, a stack's) against what is under and over the wall it is on."""
    under, over = _words(fluid)
    out = []
    wall = "of this wall"
    if cfd and inside and not fluid:
        # (the flow is inside: its wall is the one that faces another, and the metal behind it is not meshed)
        on, wall = on & np.isfinite(n.gap), "of the passage's wall"
    for v, word, gap in ((n.solid, under, False), (n.gap, over, True)):
        if (gap and not cfd) or (not gap and (flat or (cfd and inside and not fluid))):
            continue
        i = n.least(v, on)
        if i is None:
            continue
        both = stack and gap != fluid          # (a stack grows from each of the two walls)
        what = "two such stacks" if both else "one stack" if stack else "one cell" if cfd else "one element"
        need = (2.0 if both else 1.0) * length
        out.append(f"{word} there down to {_mm(v[i])} mm, {n.place(i, gap)}"
                   + (f" ({v[i] / length:.2g} across it)" if not stack else "")
                   + f", and under {what}" + (f" ({_mm(need)} mm)" if stack else "")
                   + f" on {_share(n.share(v < need, on))} {wall}")
    return out


def sizes_said(n: Near | None, controls: list[dict[str, Any]], *, wall: tuple[float, str] | None, **job: bool) -> list[str]:
    rows = [(float(c["size_mm"]), c.get("where"), _who(c, "size_mm")) for c in CTRL.in_force(controls)
            if c.get("op") == "size" and c.get("size_mm")]
    if wall and not any("all" in (w or []) for _s, w, _b in rows):
        rows.append((wall[0], ["all"], wall[1]))
    out = []
    for size, where, by in sorted(rows, key=lambda r: ("all" not in (r[1] or []), -r[0]))[:LINES]:
        line = f"{'cell' if job['cfd'] else 'element'} size {_mm(size)} mm on {_places(where)} ({by})"
        on = n.on(where) if n is not None else None
        if n is not None and on is not None and on.any():
            line += ": " + "; ".join(_against(n, on, size, **job))
        out.append(line.rstrip(": "))
    if len(rows) > LINES:
        out.append(f"and {len(rows) - LINES} more places with their own size")
    return out


def _top(mesher: str, s: Mapping[str, Any], wall_mm: float) -> str:
    """The last layer against the first cell outside it on the hex core, as the build itself works it out (routes/layer_fit):
    said before Proceed, since the card is built as it stands after it."""
    if mesher != "bodyfit" or not s.get("first_mm") or not s.get("growth"):
        return ""
    from meshpipeline.engineer.routes import layer_fit as FIT
    row = next(iter(FIT.of({"wall_m": wall_mm / 1e3, "layers": s["count"], "first_m": float(s["first_mm"]) / 1e3,
                            "layer_growth": s["growth"]})), {})
    if row.get("says"):
        return f" ({row['says']}; what closes it: {'; or '.join(row['choose'])})"
    return f" ({row['note']})" if row.get("note") else ""


def stacks_said(n: Near | None, got: Mapping[str, Any], controls: list[dict[str, Any]], *, mesher: str = "", **job: bool) -> list[str]:
    by_id = {c.get("id"): c for c in controls if c.get("op") == "layers"}
    out = []
    rows = [s for s in got.get("stacks") or [] if s.get("count")]
    for s in sorted(rows, key=lambda s: -(s.get("total_mm") or 0.0))[:LINES]:
        c = by_id.get(s.get("id")) or {}
        who = {k: MESHER if s["by"].get(k) != STACK.ASKED else _who(c, k) for k in ("count", "growth", "first_mm")}
        line = (f"{s['count']} layers on {_places(s.get('where'))} ({who['count']}), "
                + (f"growing {s['growth']:.3g} ({who['growth']}), " if s.get("growth") else ""))
        if s.get("first_mm"):
            line += f"first {_mm(s['first_mm'])} mm ({who['first_mm']})"
        else:
            line += f"first layer not known before the build ({got.get('rule') or MESHER})"
        if s.get("total_mm"):
            line += f": {_mm(s['total_mm'])} mm in all" + (f", the last {_mm(s['last_mm'])} mm" if s.get("last_mm") else "")
            if got.get("wall_mm"):
                line += f" beside a wall cell of {_mm(got['wall_mm'])} mm" + _top(mesher, s, float(got["wall_mm"]))
            on = n.on(s.get("where")) if n is not None else None
            if n is not None and on is not None and on.any():
                line += "; " + "; ".join(_against(n, on, float(s["total_mm"]), stack=True, **job))
        out.append(line.rstrip("; "))
    return out


def _joined(scene: Any, controls: list[dict[str, Any]]) -> list[str]:
    """What the clean-up of tiny features comes to: the width it joins faces under, how many of the part's are, and its
    narrowest (23 Dec: a plan said the narrow strips are meshed with their neighbours, and the setting joined none)."""
    c = next((c for c in reversed(CTRL.in_force(controls)) if c.get("op") == "small_features"), None)
    if c is None or not c.get("merge", True):
        return []
    facts = scene.facts
    least = NO_LENGTH * float(facts.get("diag_mm") or 0)
    has = lambda rows, key: sorted((float(r[key]), str(r["id"])) for r in rows or [] if isinstance(r.get(key), int | float) and r[key] > least)  # noqa: E731
    faces, edges = has(facts.get("faces"), "width_mm"), has(facts.get("edges"), "length_mm")
    if not faces:
        return []
    size = min((float(s["size_mm"]) for s in CTRL.in_force(controls) if s.get("op") == "size" and s.get("size_mm")
                and any(isinstance(w, str) and (w == "all" or w[:1] == "P") for w in s.get("where") or [])), default=None)
    under = lambda rows, v: sum(x < v for x, _id in rows)  # noqa: E731
    share = f"{100 * TINY_SHARE:g}% of the element size"
    width = float(c["width_mm"]) if c.get("width_mm") else TINY_SHARE * size if size else None
    said = ("the clean-up of tiny features joins a face to its neighbour when it is narrower than "
            + (f"{_mm(width)} mm ({_who(c, 'width_mm') if c.get('width_mm') else share + ', no width is set'})" if width else share))
    if width:
        said += f": {under(faces, width):,} of the part's {len(faces):,} faces are, and {under(edges, width):,} of its {len(edges):,} edges are shorter"
    said += f"; the narrowest face, {faces[0][1]}, is {_mm(faces[0][0])} mm wide"
    if size and (n := under(faces, size)):
        # (a face's length is its area over its width: twice the area over the edge round it)
        strips = [(float(r["area_mm2"]), float(r["width_mm"])) for r in facts["faces"]
                  if isinstance(r.get("width_mm"), int | float) and least < r["width_mm"] < size and r.get("area_mm2")]
        said += (f", and {n:,} faces are narrower than one {_mm(size)} mm element: together {_mm(sum(a / w for a, w in strips))} mm long and "
                 f"{_mm(sum(a for a, _w in strips))} mm2, and an element on one that stays is no larger across than the face is wide")
    return [said]


def _amount(scene: Any, controls: list[dict[str, Any]]) -> list[str]:
    """A count asked, beside what there is to fill: only when one is set."""
    c = next((c for c in CTRL.in_force(controls) if c.get("op") == "count_target" and c.get("elements")), None)
    if c is None:
        return []
    facts = scene.facts
    b = facts.get("box_mm") or []
    volume = sum(float(p.get("volume_mm3") or 0.0) for p in facts.get("parts") or [])
    area = sum(float(f.get("area_mm2") or 0.0) for f in facts.get("faces") or [])
    amount = lambda v: f"{v:,.0f}" if v >= 1000 else f"{v:.4g}"  # noqa: E731
    has = [f"its surface {amount(area)} mm2" if area else "", f"its solid {amount(volume)} mm3" if volume else "",
           "its box " + " x ".join(_mm(b[i + 3] - b[i]) for i in range(3)) + " mm" if len(b) == 6 else ""]
    return [f"count asked {int(c['elements']):,} ({_who(c, 'elements')}); for " + ", ".join(h for h in has if h)]


def plan_text(scene: Any, *, mesher: str, purpose: str, inside: bool, controls: list[dict[str, Any]],
              fluid: bool = False, bore_mm: float | None = None,
              own_stacks: Callable[..., dict[str, Any]] = STACK.own_stacks) -> str:
    """What the plan as it is set comes to on this part, "" when there is nothing of it to say."""
    facts, cfd = getattr(scene, "facts", None) or {}, purpose == "cfd"
    n, box = near_of(scene), facts.get("box_mm") or []
    lines: list[str] = []
    wall: tuple[float, str] | None = None
    got: dict[str, Any] = {}
    if cfd or any(c.get("op") == "layers" for c in controls):
        got = own_stacks(mesher, inside=inside, controls=controls, parts=[str(p["id"]) for p in facts.get("parts") or []],
                         extent_mm=max(float(box[i + 3]) - float(box[i]) for i in range(3)) if len(box) == 6 else None,
                         width_mm=facts.get("narrow_width_mm"), bore_mm=bore_mm)
        if got.get("wall_mm") and got.get("wall_by") == STACK.OWN:
            wall = (float(got["wall_mm"]), MESHER)
    kind = next((str(c.get("as")) for c in reversed(controls) if c.get("op") == "mesh_as"), "")
    job = {"cfd": cfd, "inside": inside, "fluid": fluid, "flat": kind not in ("", SOLID, MIX)}
    lines += sizes_said(n, controls, wall=wall, **job)
    if not cfd:
        c = next((c for c in reversed(CTRL.in_force(controls)) if c.get("op") == "auto_refinement"), {})
        if c.get("elements_through_thickness"):
            lines.append(f"elements through thin walls {c['elements_through_thickness']} ({_who(c, 'elements_through_thickness')})")
        elif c.get("on") is False:
            lines.append("automatic refinement of thin walls and curves is off")
        lines += _joined(scene, controls)
    lines += stacks_said(n, got, controls, mesher=mesher, **job)
    lines += _amount(scene, controls)
    return (f"THE PLAN AGAINST THE PART, as it is set now ({mesher}): " + ". ".join(lines) + ".") if lines else ""


__all__ = ["Near", "near_of", "part_text", "plan_text"]
