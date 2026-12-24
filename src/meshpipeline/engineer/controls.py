# Responsibility: The mesher's own controls as the engineer sets them (a size anywhere, a graded or expression size, automatic refinement on/off, layers, growth, element type and order, a count target, the engine), and the checks code makes on each: the places exist, the units are sane, and every number has a source.
# Boundaries: it checks; it never decides what the user meant. A value past a physical limit is WARNED about and kept
#             (the user wins); only a value no mesher can take (zero, negative, not a number) is refused.
# Collaborates with: engineer/tools.py (the ACT tools are made from these), engineer/gmsh_sizes.py (carries them out).
"""EVERY NUMBER HAS A SOURCE.

A number comes from one of three places, and the engineer says which with each command:

    {"from": "user",     "quote": "<the user's words, copied exactly>"}
    {"from": "measured", "look": "<the id of the LOOK result it came from, e.g. L4>"}
    {"from": "derived",  "how": "<the derivation in one line, e.g. 'plate measured 0.8 mm, so the boxes get 0.8 mm'>"}

Code checks only that the quote really is in the user's words, that the LOOK result exists, and that a derivation is
written out. It no longer asks that the number itself appear in the user's words - that old rule made every relative
ask ("same size as the plate", "half the base", "2x coarser than now") impossible.
"""
from __future__ import annotations

import json
import math
from collections.abc import Callable, Collection, Iterable, Mapping
from typing import Any

from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer.formula import check as check_formula

#: the shape passes the engineer can run (engineer/routes/gmsh_fea.OPTIMISERS, plus straight midside nodes on a
#: quadratic mesh)
OPTIMISE_METHODS = ("netgen", "relocate", "untangle", "gmsh", "straight_midsides", "mmg", "mend")
#: the region tools a rework runs (engines/gmsh/fea_region_tools.REGION_TOOLS)
REWORK_TOOLS = ("remesh_size", "improve_quality", "move_nodes", "smooth_sizes", "n_through_wall", "edge_band", "layers")
#: the volume meshers the engineer is offered (gmsh's own three). fTetWild stays out (Areen, 16 Dec); the route's
#: fTetWild path was removed (clean-out E10, 18 Dec)
VOLUME_MESHERS = ("delaunay", "hxt", "frontal")
#: physical limits the model is told and code warns on (never refuses)
GROWTH_USUAL = (1.05, 1.5)
#: the far-field box's sides a domain command can set (CFD)
#: extra solver files the engineer may ask for (set_exports); .inp, .bdf, .cdb and .msh are always written
EXPORT_FORMATS = ("unv", "k", "med", "cgns")
#: of those, the ones built today (the rest are said as not yet)
EXPORTS_BUILT = ("unv",)
#: how an assembly's parts may be joined (set_joints)
JOINT_KINDS = ("bonded", "contact", "tie")
#: a gap past this share of the part's size joins faces far apart: warned, kept (the user's number wins)
WIDE_GAP_SHARE = 0.05
#: the quality limits the engineer may set (set_quality_limits)
QUALITY_LIMITS = ("max_non_ortho", "max_skewness", "max_aspect_ratio", "min_quality", "max_growth")
DOMAIN_SIDES = ("upstream", "downstream", "sides", "top", "bottom")


def box_open(controls: Any) -> list[str]:
    """The sides of the box round the part nobody has set a distance for (`top` is the room above, and below in free air)."""
    dom = next((c for c in reversed(list(controls or [])) if isinstance(c, dict) and c.get("op") == "domain"), {})
    return [k for k in DOMAIN_SIDES if k != "bottom" and not (dom.get(k) or k == "top" and dom.get("bottom"))]


#: the cell sizes of the air a domain command sets: far out, and in the box behind the body
AIR_CELLS = ("far_cell_mm", "wake_cell_mm")
AXES = ("+x", "-x", "+y", "-y", "+z", "-z")


def base_size(c: dict[str, Any]) -> bool:
    """Whether a command is the base size: one size on the whole part."""
    return c.get("op") == "size" and c.get("where") == ["all"]


#: what says which command one is: where it goes and, for a kind with no place, what it is
AIMS = ("where", "from", "within", "faces", "parts", "pairs", "method", "expression")
#: kinds done one after the other, each on what the one before left: a later one never replaces an earlier
STEPS = ("fix_spot", "fix_split", "fix_curving", "fix_wall", "rework", "optimise")


def aimed(c: Mapping[str, Any]) -> str:
    """WHICH COMMAND THIS IS: a later one of the same kind on the same places replaces it. Two zones, joints or groups on
    different places are two commands; a group is its name (the same name again replaces it), a mesh family's own size
    step stands beside the plan's refinement, and a step (STEPS) is only itself."""
    def place(v: Any) -> Any:
        return sorted(v) if isinstance(v, list) and all(isinstance(w, str) for w in v) else v
    op = c.get("op")
    if op in STEPS:
        what = {k: v for k, v in c.items() if k not in ("op", "id", "sources", "note", "warnings")}
    elif op == "group":
        what = {"name": c.get("name")}
    else:
        what = {**{k: place(c[k]) for k in AIMS if c.get(k)}, **({"level": True} if c.get("level_scale") else {})}
    return json.dumps([op, what], sort_keys=True, default=str)


def latest(controls: Iterable[Any] | None) -> list[dict[str, Any]]:
    """The commands with the ones a later command replaced gone, in the order each was last set."""
    seen: dict[str, dict[str, Any]] = {}
    for c in controls or []:
        if isinstance(c, dict) and c.get("op"):
            key = aimed(c)
            seen.pop(key, None)
            seen[key] = c
    return list(seen.values())


def in_force(controls: Iterable[Any] | None) -> list[dict[str, Any]]:
    """THE COMMANDS A BUILD IS GIVEN, so every mesher makes what the plan and the card say (22 Dec: an FEA solid kept a
    face's old finer size beside the coarser one set after it, and the finer one was built). A place given a size again on
    its own leaves the group it had one with."""
    out: list[dict[str, Any]] = []
    taken: set[str] = set()
    for c in reversed(latest(controls)):
        if c["op"] == "size":
            where = [w for w in c.get("where") or [] if not isinstance(w, str) or w not in taken]
            taken.update(w for w in where if isinstance(w, str))
            if not where:
                continue
            c = {**c, "where": where}
        out.append(c)
    return out[::-1]


#: commands that make no element: the files written, and the limits a mesh is held to
OFF_THE_MESH = ("exports", "quality_limits", "rework")


def changed_since(was: Iterable[Any] | None, now: Iterable[Any] | None) -> str:
    """The commands that shape the mesh and are not the same in two builds, by name, "" when the elements asked for are the
    same: what a change at one place of the first one's mesh would leave undone. A place's name counts where a command goes
    by it."""
    def shaping(controls: Iterable[Any] | None) -> dict[str, str]:
        rows = [c for c in controls or [] if isinstance(c, dict) and c.get("op") not in OFF_THE_MESH]
        named = {w for c in rows for k in AIMS for w in _listed(c.get(k)) if isinstance(w, str)}
        return {json.dumps({k: v for k, v in c.items() if k not in ("id", "sources", "note", "warnings")}, sort_keys=True, default=str):
                f"{c.get('op')} {c.get('id') or ''}".strip() for c in rows if c.get("op") != "group" or c.get("name") in named}
    a, b = shaping(was), shaping(now)
    new, gone = {n for k, n in b.items() if k not in a}, {n for k, n in a.items() if k not in b}
    return ", ".join([*(f"{n} changed since" for n in sorted(new & gone)), *(f"{n} set since" for n in sorted(new - gone)),
                      *(f"{n} gone since" for n in sorted(gone - new))])


def users(c: dict[str, Any]) -> bool:
    """Whether the user gave this command's numbers, in words or on the card."""
    return any(isinstance(s, dict) and s.get("from") in ("user", FROM_CARD) for s in (c.get("sources") or {}).values())


def _listed(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def with_the_users(plan: Iterable[Any] | None, commands: Iterable[Any]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """WHAT THE USER SET HOLDS IN EVERY BUILD OF A STUDY OR FAMILY (22 Dec: +y saved on the card, and a family round the part
    built along +z, because its own commands said no direction): (`commands` with each of the plan's commands the user gave
    a number of, and these say nothing of, in front of them, those). One on the same places in `commands` stands instead,
    and a size or a count of the whole mesh stands instead of either."""
    commands = [dict(c) for c in commands or [] if isinstance(c, Mapping)]
    now = in_force(plan)
    have = {aimed(c) for c in commands}
    sized = any(base_size(c) or c.get("op") == "count_target" for c in commands)
    kept = [c for c in now if users(c) and aimed(c) not in have and not (sized and (base_size(c) or c["op"] == "count_target"))]
    # (how the flow meets the part is the part's, whoever set it: every build has it unless it says its own)
    setup = [c for c in now if c["op"] in FLOW_SETUP and c not in kept and aimed(c) not in have]
    # (a group one of them names goes with it)
    places = {w for c in kept for k in AIMS for w in _listed(c.get(k)) if isinstance(w, str)}
    groups = [c for c in now if c["op"] == "group" and c.get("name") in places and c not in kept and aimed(c) not in have]
    return [*(dict(c) for c in (*setup, *groups, *kept)), *commands], kept


def one_size(controls: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """A BASE SIZE AND AN ELEMENT COUNT SET THE SAME THING, so only one is in force, on every mesher: (the commands with
    the other gone, the ones that went). The base size wins, unless the count is the user's and the size is not; when
    the user gave both, the one they gave last."""
    size = next((i for i in range(len(controls) - 1, -1, -1) if base_size(controls[i])), None)
    count = next((i for i in range(len(controls) - 1, -1, -1) if controls[i].get("op") == "count_target"), None)
    if size is None or count is None:
        return controls, []
    count_wins = users(controls[count]) and (not users(controls[size]) or count > size)

    def out(c: dict[str, Any]) -> bool:
        return base_size(c) if count_wins else c.get("op") == "count_target"
    return [c for c in controls if not out(c)], [c for c in controls if out(c)]


def cells_need_ok() -> int:
    """The count past which a count target needs the user's OK: the cells built without asking, read where it lives
    (settings/policy.CELL_BUILD_WITHOUT_ASKING), never copied (clean-out wave 3, end_to_end R11)."""
    from meshpipeline.settings.policy import CELL_BUILD_WITHOUT_ASKING
    return int(CELL_BUILD_WITHOUT_ASKING)


def quote_found(quote: str, said: list[str]) -> bool:
    """Provenance, not intent: is this exact quote in what the user wrote (spacing and letter case aside)?"""
    q = " ".join(str(quote or "").split()).casefold()
    return bool(q) and any(q in " ".join(str(s or "").split()).casefold() for s in said)


#: A NUMBER THE USER SET ON THE CARD (brief item 5): {"from": "card", "change": "<the card change's id>"} - written by
#: code only (application/card_form.take), good when that change is one the record has taken
FROM_CARD = "card"
#: WHAT OPUS SAW IN THE PICTURES OF THE PART, with its reason: {"from": "pictures", "why": "...", "sure": false when they leave
#: it open}. How a flow meets the part (which way is up, where it comes from, what the part stands on, how much air round it) is
#: read off the part as a whole and off no single number; the reason stands beside the row on the card, and one it is not sure of is
#: marked there to be checked
FROM_PICTURES = "pictures"
#: the commands that say how a flow round the part meets it, and nothing else does
FLOW_SETUP = ("flow", "ground", "domain")


def check_source(src: Any, *, said: list[str], looks: set[str], cards: set[str] | frozenset[str] = frozenset(),
                 seen: bool = False) -> str:
    """'' when the source is good, else what is wrong with it (the model reads this and fixes it). `seen`: the pictures of the
    part were given to Opus."""
    if not isinstance(src, dict):
        return "give a source: from user (quote), from measured (look id), from pictures (why) or from derived (how)"
    kind = src.get("from")
    if kind == FROM_CARD:
        return "" if str(src.get("change") or "") in cards else (
            "from card is the card's own source, set by the card: give from user, measured or derived")
    if kind == "user":
        if not quote_found(str(src.get("quote") or ""), said):
            return (f"the quote {src.get('quote')!r} is not in the user's words; copy their words exactly, or say "
                    "how you derived the number")
        return ""
    if kind == "measured":
        if str(src.get("look") or "") not in looks:
            return f"no LOOK result {src.get('look')!r} in this job; name the look id the number came from"
        return ""
    if kind == "derived":
        if len(str(src.get("how") or "").strip()) < 8:
            return "write the derivation out in one line (which measurement or words, and the arithmetic)"
        return ""
    if kind == FROM_PICTURES:
        if not (seen or looks):
            return "no picture of the part was given to you yet: look at it first, or give another source"
        if len(str(src.get("why") or "").strip()) < 8:
            return "say in one short line what in the pictures shows it (why)"
        return ""
    return "a source is from user, from measured, from pictures or from derived"


def spot_modules() -> tuple[Any, ...]:
    """The modules that fix a spot a build stopped at, one per mesher (each: OP, HOWS, problems, ways, own, step)."""
    from meshpipeline.engineer import foam_spot, plane_spot, sheet_spot, spot, surface_fix
    from meshpipeline.engineer.routes import hexcore_spot
    return spot, hexcore_spot, foam_spot, surface_fix.CFMESH, surface_fix.NETGEN, sheet_spot, plane_spot


def _num(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def size_or_mesher(c: dict[str, Any], meshers: Collection[str], *, needed: bool) -> list[str]:
    """What is wrong with a size and a mesher given for faces: each one given holds, and one is `needed`."""
    out = []
    if (size := c.get("size_mm")) is not None and not (_num(size) or 0) > 0:
        out.append(f"size_mm {size!r}: a length above 0 mm")
    if (by := c.get("mesher")) not in (None, "") and by not in meshers:
        out.append(f"mesher {by!r}: one of " + ", ".join(meshers))
    return out or (["size_mm above 0, or mesher: one of " + ", ".join(meshers)] if needed and size is None and not by else [])


def _region_problem(r: dict[str, Any]) -> str:
    if "box" in r:
        return "" if isinstance(r["box"], list) and len(r["box"]) == 6 and all(_num(v) is not None for v in r["box"]) \
            else "a box is [xmin, ymin, zmin, xmax, ymax, zmax] in mm"
    if "sphere" in r:
        ok = isinstance(r["sphere"], list) and len(r["sphere"]) == 4 and all(_num(v) is not None for v in r["sphere"])
        return "" if ok and float(r["sphere"][3]) > 0 else "a sphere is [x, y, z, radius] in mm"
    if "point" in r:
        ok = isinstance(r["point"], list) and len(r["point"]) == 3 and all(_num(v) is not None for v in r["point"])
        return "" if ok and (_num(r.get("radius_mm")) or 0) > 0 else "a point needs [x, y, z] and radius_mm"
    if "cylinder" in r:
        ok = isinstance(r["cylinder"], list) and len(r["cylinder"]) == 7 and all(_num(v) is not None
                                                                                for v in r["cylinder"])
        return "" if ok and float(r["cylinder"][6]) > 0 else "a cylinder is [x1, y1, z1, x2, y2, z2, radius] in mm"
    if "cone" in r:
        c = r["cone"]
        ok = isinstance(c, list) and len(c) == 8 and all(_num(v) is not None for v in c)
        ok = ok and min(float(c[6]), float(c[7])) >= 0 and max(float(c[6]), float(c[7])) > 0 \
            and any(float(c[i]) != float(c[i + 3]) for i in range(3))
        return "" if ok else ("a cone is [x1, y1, z1, x2, y2, z2, radius1, radius2] in mm: two different end points, "
                              "a radius at each end (0 at a tip), not both 0")
    return "a place is a part (P3), a face (F12), an edge (E7), 'all', or a region {box|sphere|cylinder|cone|point}"


class Checker:
    """Checks one command at a time against the scene, the user's words and the LOOK log."""

    def __init__(self, exists: Callable[[str], bool], diag_mm: float, said: list[str], looks: set[str],
                 engines: dict[str, dict[str, Any]], cards: set[str] | frozenset[str] = frozenset(), seen: bool = False):
        self.cards, self.seen = set(cards), seen
        self.exists = exists
        self.diag = float(diag_mm or 1.0)
        self.said = said
        self.looks = looks
        self.engines = engines

    def places(self, refs: Any, what: str) -> str:
        if not isinstance(refs, list) or not refs:
            return f"{what}: name at least one place"
        for r in refs:
            if isinstance(r, dict) and "called" in r:
                return f"{what}: no part of this file is called {r['called']!r}"      # (the ones that are stand here by their ids)
            if isinstance(r, dict):
                p = _region_problem(r)
                if p:
                    return f"{what}: {p}"
            elif not self.exists(str(r)):
                return f"{what}: {r!r} is not a part, face or edge of this model (LOOK to find the right number)"
        return ""

    def length(self, c: dict[str, Any], key: str, warnings: list[str]) -> str:
        v = _num(c.get(key))
        if v is None or v <= 0:
            return f"{key} must be a length above 0 mm"
        if v < self.diag * 1e-5:
            warnings.append(f"{key} {v:g} mm is under 1/100000 of the part's {self.diag:g} mm size: expect a huge "
                            "mesh or a mesher failure; tell the user")
        if v > self.diag * 2:
            warnings.append(f"{key} {v:g} mm is bigger than the whole part ({self.diag:g} mm)")
        return self.source(c, key)

    def source(self, c: dict[str, Any], key: str) -> str:
        src = (c.get("sources") or {}).get(key)
        why = check_source(src, said=self.said, looks=self.looks, cards=self.cards, seen=self.seen)
        return f"{key}: {why}" if why else ""

    def review(self, c: dict[str, Any]) -> tuple[list[str], list[str]]:
        """(problems that refuse the command, warnings that keep it)."""
        op = c.get("op")
        p: list[str] = []
        w: list[str] = []

        def add(msg: str) -> None:
            if msg:
                p.append(msg)

        if op == "size":
            add(self.places(c.get("where"), "where"))
            add(self.length(c, "size_mm", w))
        elif op == "graded_size":
            add(self.places(c.get("from"), "from"))
            if c.get("within"):
                add(self.places(c.get("within"), "within"))
            for key in ("near_mm", "far_mm", "over_mm"):
                add(self.length(c, key, w))
            near, far, over = (_num(c.get(k)) or 0 for k in ("near_mm", "far_mm", "over_mm"))
            if near and far and over and far > near:
                rate = (far - near) / over
                if rate > 0.5:
                    w.append(f"growing from {near:g} to {far:g} mm over {over:g} mm is a jump of more than about "
                             "1.5x per element; the mesher will smooth it")
        elif op == "quality_limits":
            given = [k for k in QUALITY_LIMITS if c.get(k) is not None]
            if not given:
                add("quality_limits: give at least one limit (" + ", ".join(QUALITY_LIMITS) + ")")
            for k in given:
                try:
                    v = float(c[k])
                except (TypeError, ValueError):
                    add(f"{k}: a number")
                    continue
                if v <= 0 or (k == "min_quality" and v > 1) or (k == "max_non_ortho" and v >= 90) or \
                        (k == "max_growth" and v <= 1) or (k == "max_aspect_ratio" and v < 1):
                    add(f"{k}: {v:g} is not a limit a mesh can keep")
        elif op == "expression_size":
            # (read before it is set: a word gmsh's reader does not know ends the mesher at the build, roller race, 22 Dec)
            why = check_formula(c.get("expression"))
            if why:
                add(f"expression: {why}")
            if c.get("within"):
                add(self.places(c.get("within"), "within"))
            add(self.source(c, "expression"))
        elif op == "auto_refinement":
            if not isinstance(c.get("on"), bool):
                add("on: true or false")
            if c.get("where"):
                add(self.places(c.get("where"), "where"))
            for key in ("points_per_circle", "elements_through_thickness"):
                if c.get(key) is not None:
                    v = _num(c.get(key))
                    if v is None or v < 1:
                        add(f"{key} must be 1 or more")
                    else:
                        add(self.source(c, key))
            if c.get("level_scale") is not None and not ((_num(c.get("level_scale")) or 0) > 0):
                add("level_scale: a mesh family level's size scale, above 0")
        elif op == "layers":
            add(self.places(c.get("where"), "where"))
            n = _num(c.get("count"))
            if n is None or n < 0 or n != int(n):
                add("count: a whole number of layers (0 removes them)")
            elif n:
                add(self.source(c, "count"))
                for key in ("first_mm", "total_mm"):
                    if c.get(key) is not None:
                        add(self.length(c, key, w))
                if c.get("growth") is not None:
                    g = _num(c.get("growth"))
                    if g is None or g <= 1.0:
                        add("growth must be above 1")
                    else:
                        add(self.source(c, "growth"))
                        if not GROWTH_USUAL[0] <= g <= GROWTH_USUAL[1]:
                            w.append(f"layer growth {g:g} is outside the usual {GROWTH_USUAL[0]}-{GROWTH_USUAL[1]}")
        elif op == "mesh_as":
            from meshpipeline.engineer.mesh_as import FLOW_2D, KINDS
            if str(c.get("as") or "") not in (*KINDS, FLOW_2D):
                add("as: one of " + ", ".join((*KINDS, FLOW_2D)))
            places = [str(p) for p in c.get("where") or []]
            if not places or any(p != "all" and not BODIES.is_part(p) for p in places):
                add("where: parts (P1...) or 'all'")
            elif [p for p in places if p != "all"]:
                add(self.places([p for p in places if p != "all"], "where"))
            if c.get("thickness_mm") is not None:
                add(self.length(c, "thickness_mm", w))
        elif op == "growth":
            g = _num(c.get("rate"))
            if g is None or g <= 1.0:
                add("rate must be above 1 (sizes grow about 1.2-1.5x per element)")
            else:
                add(self.source(c, "rate"))
                if not GROWTH_USUAL[0] <= g <= GROWTH_USUAL[1]:
                    w.append(f"growth {g:g} is outside the usual {GROWTH_USUAL[0]}-{GROWTH_USUAL[1]} per element")
        elif op == "elements":
            if not str(c.get("kind") or "").strip():
                add("kind: the element shape to make")
            if c.get("order") is not None and _num(c.get("order")) not in (1, 2):
                add("order is 1 (linear) or 2 (quadratic)")
            if c.get("folded") is not None and c["folded"] not in ("straight", "stop"):
                add("folded is straight or stop")
        elif op == "flow":
            if str(c.get("direction") or "") not in ("+x", "-x", "+y", "-y", "+z", "-z"):
                add("direction: one of +x -x +y -y +z -z")
            else:
                add(self.source(c, "direction"))
        elif op == "count_target":
            n = _num(c.get("elements"))
            if n is None or n < 1:
                add("elements: a count above 0")
            else:
                add(self.source(c, "elements"))
                ok = cells_need_ok()
                # (a count the user typed, in words or on the card, is theirs to ask for)
                if n > ok and (c.get("sources") or {}).get("elements", {}).get("from") not in ("user", FROM_CARD):
                    add(f"{int(n):,} elements is above about {ok:,}: that needs the user's OK - ask them")
                w.append("counts are approximate: the mesher scales every size together to get near it")
        elif op == "optimise":
            if str(c.get("method") or "") not in OPTIMISE_METHODS:
                add("method: one of " + ", ".join(OPTIMISE_METHODS))
            if c.get("passes") is not None and (_num(c.get("passes")) or 0) < 1:
                add("passes: 1 or more")
        elif op == "fix_spot":
            # (one tool, a module per mesher: the engine in use is held to its own by engineer/session._t_fix_spot)
            mods = [m for m in spot_modules() if c.get("how") in m.HOWS]
            if not mods:
                add("how: one of " + ", ".join(dict.fromkeys(h for m in spot_modules() for h in m.HOWS)))
            else:
                for said in min((m.problems(c) for m in mods), key=len):
                    add(said)
                for key in ("parts", "faces"):
                    if c.get(key):
                        add(self.places(c.get(key), key))
        elif op == "fix_curving":
            from meshpipeline.engineer import curve_spot
            for said in curve_spot.problems(c):
                add(said)
            for key in ("parts", "faces"):
                if c.get(key):
                    add(self.places(c.get(key), key))
        elif op == "fix_split":
            from meshpipeline.engineer import split_spot
            for said in split_spot.problems(c):
                add(said)
        elif op == "rework":
            if str(c.get("tool") or "") not in (*REWORK_TOOLS, "script"):          # (script: fix_spot's alone)
                add("tool: one of " + ", ".join(REWORK_TOOLS))
            if not str(c.get("base") or "").startswith("b"):
                add("base: the build whose mesh is reworked (b3...)")
            w_ = c.get("where") or {}
            if not (w_.get("faces") or w_.get("box") or (w_.get("point") and w_.get("radius_mm")) or w_.get("places") or w_.get("bad")):
                add("where: faces [F12...], a box [x0,y0,z0,x1,y1,z1] mm, or a point [x,y,z] with radius_mm")
            elif w_.get("faces"):
                add(self.places(list(w_["faces"]), "where.faces"))
        elif op == "fix_wall":
            from meshpipeline.engineer.cfd_wall import HOWS as WALL_HOWS
            from meshpipeline.engines.bodyfit.wall_spot import MESHERS as WALL_MESHERS
            from meshpipeline.engines.workspace_facts import FLUID_WAYS
            how = c.get("how")
            if how not in WALL_HOWS:
                add("how: one of " + ", ".join(WALL_HOWS))
            if how in ("remesh", "script"):
                named = [str(f) for f in c.get("faces") or []]
                if not named or any(f[:1] not in ("F", "W") or not f[1:].isdigit() for f in named):
                    add("faces: the spot's own, W23 (its places' wall_face) or the part's F12")
                elif part := [f for f in named if f.startswith("F")]:
                    add(self.places(part, "faces"))
            if how in ("remesh", "wrap"):
                for said in size_or_mesher(c, WALL_MESHERS, needed=how == "remesh"):
                    add(said)
            if how == "again" and c.get("by") not in FLUID_WAYS:
                add("by: one of " + ", ".join(FLUID_WAYS))
            if how in ("script", "triangles", "fluid") and not str(c.get("code") or "").strip():
                add("code: the python to run")
            if how in ("wrap", "repair") and not str(c.get("note") or "").strip():
                add("why: the reason, told to the user")
        elif op == "script":
            if not str(c.get("code") or "").strip():
                add("code: the python to run")
        elif op == "small_features":
            if not isinstance(c.get("merge", True), bool) or not isinstance(c.get("size", True), bool):
                add("merge and size are true or false")
        elif op == "structured":
            places = [str(p) for p in (c.get("faces") or []) + (c.get("parts") or [])]
            if not places:
                add("faces (F12...) or parts (P1...) to mesh structured")
            else:
                add(self.places(places, "faces" if c.get("faces") else "parts"))
        elif op == "exports":
            got = [str(f).lower() for f in c.get("formats") or []]
            left = c.get("leave_out")
            if left:
                from meshpipeline.engines.cfd_exports import EXPORT_ARTIFACTS
                if got or any(k not in {a[0] for a in EXPORT_ARTIFACTS} for k in left):
                    add("leave_out: a flow mesh's downloads, " + ", ".join(a[0] for a in EXPORT_ARTIFACTS))
            elif not got or any(f not in EXPORT_FORMATS for f in got):
                add("formats: one or more of " + ", ".join(EXPORT_FORMATS))
        elif op == "group":
            if not str(c.get("name") or "").strip():
                add("name: what the group is called in the solver files (fixed, load_face, bolts...)")
            places = [str(p) for p in (c.get("faces") or []) + (c.get("parts") or [])]
            if not places or (c.get("faces") and c.get("parts")):
                add("faces (F12...) or parts (P1...), one or the other")
            else:
                add(self.places(places, "faces" if c.get("faces") else "parts"))
        elif op == "joints":
            if str(c.get("how") or "") not in JOINT_KINDS:
                add("how: one of " + ", ".join(JOINT_KINDS))
            pairs = c.get("pairs")
            if pairs is not None:
                if not isinstance(pairs, list) or not pairs:
                    add("pairs: a list of part pairs [['P1', 'P2'], ...], or leave it out for every pair that meets")
                else:
                    for pr in pairs:
                        if not isinstance(pr, list) or len(pr) != 2 or not all(BODIES.is_part(str(r)) for r in pr) \
                                or str(pr[0]) == str(pr[1]):
                            add(f"pairs: {pr!r} is not two different parts like ['P1', 'P2']")
                            break
                        bad = self.places([str(r) for r in pr], "pairs")
                        if bad:
                            add(bad)
                            break
            if c.get("gap_mm") is not None:
                add(self.length(c, "gap_mm", w))
                g = _num(c.get("gap_mm"))
                if g is not None and g > WIDE_GAP_SHARE * self.diag:
                    w.append(f"gap_mm {g:g} mm is over {WIDE_GAP_SHARE:.0%} of the part's {self.diag:g} mm size: faces "
                             "that far apart get joined; kept as set - tell the user")
        elif op == "volume_mesher":
            if str(c.get("algorithm") or "") not in VOLUME_MESHERS:
                add("algorithm: one of " + ", ".join(VOLUME_MESHERS))
        elif op == "mesh_faces_as_one":
            faces = c.get("faces")
            if not isinstance(faces, list) or len(faces) < 2 or not all(str(f).startswith("F") for f in faces):
                add("faces: two or more faces (F12, F13...) that touch")
            else:
                add(self.places(faces, "faces"))
        elif op == "domain":
            if str(c.get("unit") or "mm") not in ("mm", "lengths"):
                add("unit: mm, or lengths (the body's length along the flow)")
            keys = [k for k in DOMAIN_SIDES if c.get(k) is not None]
            for k in keys:
                v = _num(c.get(k))
                if v is None or v <= 0:
                    add(f"{k} must be above 0")
                else:
                    add(self.source(c, k))
            cells = [k for k in AIR_CELLS if c.get(k) is not None]
            for k in cells:
                add(self.length(c, k, w))
            if not keys and not cells and c.get("split_box") is None:
                add("give at least one of " + ", ".join((*DOMAIN_SIDES, *AIR_CELLS)) + " or split_box")
        elif op == "ground":
            if c.get("up") is not None:
                add(self.source(c, "up") if str(c["up"]) in AXES else "up: which way is up in the file (+z, -y ...)")
            elif c.get("on") is None:
                add("up: which way is up in the file (+z, -y ...), and on: whether the part stands on the ground")
            if c.get("on") not in (None, True, False):
                add("on: true or false")
            elif "on" in (c.get("sources") or {}):
                add(self.source(c, "on"))
        elif op == "engine":
            name = str(c.get("name") or "")
            if name not in self.engines:
                add(f"engine: one of {', '.join(sorted(self.engines))}")
        else:
            add(f"unknown command {op!r}")
        return p, w
