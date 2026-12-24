# Responsibility: What was asked against what was built, on whichever mesher built it: the count, the limits, the layers, the wall's sizes, the kind of element and its order, each read off the finished mesh. A command the mesh does not show is turned not done, with both numbers.
# Boundaries: reads the build's facts and changes only its rows' words and marks; it meshes nothing and decides nothing: Opus does, and the user reads what is left (session._card_missed).
# Collaborates with: engineer/mesh_facts.py (what the mesh is), engineer/acceptance.py (the names a checklist line measures by), engines/count_aim.py (when a count is met), the routes (each writes its rows first).
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any

#: a mesher whose cells go by halves lands within this many halvings of a size asked on one place
HALVING = 0.5
#: a region holds cells and, where it takes in a wall, that wall: one size was asked of both
IN_REGION = {"fluid": "of the cells in", "wall": "on the wall in"}
#: a limit's field: (its words, the facts' own value for it, True when the mesh is to stay under it)
LIMITS: dict[str, tuple[str, Callable[[dict[str, Any]], Any], bool]] = {
    "max_non_ortho": ("non-orthogonality", lambda f: (f.get("quality") or {}).get("max_non_ortho"), True),
    "max_skewness": ("skewness", lambda f: (f.get("quality") or {}).get("max_skewness"), True),
    "max_aspect_ratio": ("aspect ratio", lambda f: (f.get("quality") or {}).get("max_aspect_ratio", (f.get("shape") or {}).get("max_aspect")), True),
    "max_growth": ("growth from one element to the next", lambda f: (f.get("growth") or {}).get("max"), True),
    "min_quality": ("quality", lambda f: (f.get("quality") or {}).get("min"), False),
}
#: the measure a checklist line judges the same thing by (engineer/acceptance.measure)
LINES = {"elements": "element_count", "first_mm": "first_layer", "total_mm": "layer_stack", "count": "layer_count", "size_mm": "element_size", "near_mm": "element_size",
         "kind": "kind_share", "order": "element_order", "max_aspect_ratio": "max_aspect", "max_growth": "growth"}
#: said for a limit this mesh has no number for (engineer/session words a line without a number)
NOT_MEASURED = "not measured"
KINDS = ("tetrahedra", "hexahedra", "prisms", "pyramids", "polyhedra")


#: said for a command the mesher itself says it did not carry out
NOT_DONE = "not done"
#: a command as the user reads it, where the mesh did not get it
COMMANDS = {"joints": "how the parts are joined", "ground": "the ground under the part", "domain": "the air around the part", "flow": "the way the flow runs",
            "structured": "a structured mesh there", "group": "the named group", "exports": "the files", "growth": "how fast the cells grow",
            "graded_size": "the finer zone", "expression_size": "the size by its formula", "size": "the size there", "layers": "the layers on the wall",
            "elements": "the kind of element", "small_features": "how small features are kept", "optimise": "the shape pass",
            "auto_refinement": "the finer cells by its rules", "mesh_faces_as_one": "the faces meshed as one", "quality_limits": "the limits",
            "count_target": "the number of elements", "volume_mesher": "how the inside is filled"}


@dataclass(frozen=True)
class Miss:
    """One thing asked that the mesh does not show: the command's field, what it is, asked and built as the user reads them. `at`: the
    places it was asked at; `of`: the fields it follows from, where it is no field of its own; `part`: as asked in the middle of the
    wall, and not everywhere (the command was carried out); `got`: the measured numbers, for a line of the checklist to judge by its bar."""
    field: str
    what: str
    asked: str
    built: str
    why: str = ""
    at: tuple[Any, ...] = ()
    of: tuple[str, ...] = ()
    part: bool = False
    got: tuple[float, ...] = ()

    @property
    def said(self) -> str:
        if self.built == NOT_MEASURED or self.part:
            return f"{self.what}: {self.asked} asked, {self.built}" + (f" ({self.why})" if self.why else "")
        return f"{self.what}: {self.built} built, {self.asked} asked" + (f" ({self.why})" if self.why else "")

    def row(self) -> dict[str, Any]:
        ask = f"{self.asked} {self.what}" if self.field in ("elements", "count") else f"{self.what} {self.asked}"
        return {"field": self.field, "what": ask, "asked": self.asked, "built": self.built, **({"note": self.why} if self.why else {}),
                **({"at": list(self.at)} if self.at else {}), **({"of": list(self.of)} if self.of else {}),
                **({"part": True} if self.part else {}), **({"got": list(self.got)} if self.got else {})}


def _num(v: Any) -> float | None:
    return float(v) if isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v) else None


def _off(got: Any, asked: float) -> bool:
    from meshpipeline.engines.bodyfit.size_rules import SIZE_TOLERANCE
    g = _num(got)
    return g is not None and abs(g - asked) > SIZE_TOLERANCE * asked


def _whole(c: dict[str, Any], facts: dict[str, Any]) -> bool:
    """Whether the command goes to the whole body or wall: "all", every part of it, or no place named."""
    where = [str(w) for w in c.get("where") or []]
    return not where or "all" in where or bool(facts.get("parts")) and set(facts["parts"]) <= set(where)


def _count(row: dict[str, Any], c: dict[str, Any], elements: Any, flow: bool) -> list[Miss]:
    """The count's row says asked and built, done only inside the platform's one count rule (engines/count_aim.met)."""
    from meshpipeline.engines import count_aim as CA
    if not _num(c.get("elements")) or not _num(elements):
        return []
    asked, n, what = int(float(c["elements"])), int(elements), "cells" if flow else "elements"
    met = CA.met(n, asked, CA.quote_of(c))
    if row.get("done"):
        moves = "" if met else f"a {'finer' if n < asked else 'coarser'} size on the whole {'wall' if flow else 'part'} moves it"
        row.update(done=met, asked={what: asked}, built={what: n},
                   note="; ".join(w for w in (CA.said(asked, n, what), moves, str(row.get("note") or "")) if w))
    return [] if met else [Miss("elements", what, f"about {asked:,}", f"{n:,}")]


def _limits(c: dict[str, Any], facts: dict[str, Any]) -> list[Miss]:
    out = []
    for k, (name, read, under) in LIMITS.items():
        lim, got = _num(c.get(k)), _num(read(facts))
        if lim is not None and facts and (got is None or (got > lim if under else got < lim)):
            out.append(Miss(k, name, f"{lim:g} at {'most' if under else 'least'}", NOT_MEASURED if got is None else f"{got:.4g}"))
    return out


def _stands(c: dict[str, Any], facts: dict[str, Any]) -> dict[str, Any]:
    """The layers as they stand where this command asked for them, by the layer count's own figures (engines/layer_census), whichever
    mesher built them: {first_mm, growth, total_mm, asked_mm, lower_pct, thinnest_mm, on, none_pct, why}, each where it was measured."""
    from meshpipeline.engineer.acceptance import layer_growth
    if not _whole(c, facts):                       # (layers on chosen faces: each group's own row)
        g: dict[str, Any] = next((g for g in facts.get("layer_groups") or [] if str(g.get("group")) == str(c.get("id"))), {})
        return {k: g.get(k) for k in ("first_mm", "growth", "asked_mm", "lower_pct")} | {"total_mm": g.get("stack_mm")}
    tall = facts.get("wall_layers") or {}
    first, stack, slow = tall.get("first_layer_mm") or {}, tall.get("whole_stack_mm") or {}, tall.get("slower_growth") or {}
    thin = [b.get("why") for b in (tall.get("thinner_first") or {}).get("by") or []][:1]
    return {"first_mm": first.get("built"), "growth": layer_growth(facts), "total_mm": stack.get("built"), "asked_mm": stack.get("asked"),
            "lower_pct": stack.get("lower_than_asked_pct"), "thinnest_mm": stack.get("thinnest"), "on": stack.get("thinnest_on"),
            "none_pct": tall.get("wall_with_no_layer_pct"),
            "why": slow.get("why") or (f"the first layer is thinner there, from {thin[0]}" if thin and thin[0] else "")}


def _height(c: dict[str, Any], n: float, got: dict[str, Any]) -> Miss | None:
    """THE HEIGHT OF ALL THE LAYERS, typed or what the first layer, the growth and the count on the card add up to, against the wall:
    on how much of it they stand lower, and how low at the lowest. No bar of ours says what is thin: the middle of the wall can have the
    whole height and most of it less, and a message that then says the mesh matches the card is wrong."""
    from meshpipeline.engines.bodyfit.plan import stack_height
    from meshpipeline.engines.layer_census import TOLD_SAME
    asked = _num(c.get("total_mm"))
    of: tuple[str, ...] = ()
    if not asked and _num(c.get("first_mm")):       # (a growth the card does not have is the mesher's: so is the height then)
        asked = stack_height(float(c["first_mm"]), float(c["growth"]), int(n)) if _num(c.get("growth")) else _num(got.get("asked_mm"))
        of = ("first_mm", "growth", "count")
    built, held = _num(got.get("total_mm")), _num(got.get("asked_mm"))
    if not asked or built is None:
        return None
    middle = built >= TOLD_SAME * asked and not _off(built, asked)
    # (the share was counted against the height the mesher was given: it is this one's when the two are told as one number)
    low = _num(got.get("lower_pct")) if held and abs(held - asked) <= (1.0 - TOLD_SAME) * asked else None
    if middle and not low:
        return None
    said = [] if middle else [f"{built:.3g} mm in the middle of the wall"]
    said += [f"lower on {low:g}% of the wall"] if low else []
    said += [f"{got['thinnest_mm']:.3g} mm at the thinnest" + (f" ({got['on']})" if got.get("on") else "")] if _num(got.get("thinnest_mm")) else []
    said += [f"no layers on {got['none_pct']:g}%"] if got.get("none_pct") else []
    return Miss("total_mm", "height of all layers", f"{asked:.3g} mm", ", ".join(said), str(got.get("why") or ""), of=of, part=middle)


def _on_faces(c: dict[str, Any], facts: dict[str, Any]) -> set[str]:
    """The CAD faces a layers command names, its parts' own among them."""
    parts = facts.get("part_faces") or {}
    return {str(f) for w in c.get("where") or [] if not isinstance(w, dict) for f in (parts.get(str(w)) or [w])}


def _short_on(c: dict[str, Any], n: float, facts: dict[str, Any], others: Sequence[dict[str, Any]]) -> tuple[list[str], list[str]] | None:
    """THE LAYERS EACH FACE OF THIS COMMAND HAS, READ FROM THE MESH, where they are fewer than asked: ([the faces that have them on less
    than half of themselves], [the others with a place of fewer]), each said with how much of it has how many, the worst first; None when no
    face was counted. A face another command has layers for is that command's (`others`: the layers commands, in their order)."""
    each = facts.get("layer_shares") or {}
    whole, now = _whole(c, facts), next((i for i, o in enumerate(others) if o is c), -1)
    named = {f for i, o in enumerate(others) if o is not c and not _whole(o, facts) and (whole or i > now) for f in _on_faces(o, facts)}
    mine = (set(each) if whole else _on_faces(c, facts) & set(each)) - named
    if not mine:
        return None
    fewer = {f: {int(k): float(v) for k, v in each[f].items() if int(k) < n and float(v) > 0} for f in mine}
    short = {f: sum(v.values()) for f, v in fewer.items() if v}

    def said(f: str) -> str:
        return f"{f} (" + ", ".join(f"{k or 'none'} on {'all' if v >= 100 else f'{v:g}%'} of it" for k, v in sorted(fewer[f].items())) + ")"
    worst = sorted(short, key=lambda f: (-short[f], int(f[1:]) if f[1:].isdigit() else 0))
    return [said(f) for f in worst if short[f] > 50.0], [said(f) for f in worst if short[f] <= 50.0]


def _layers(c: dict[str, Any], facts: dict[str, Any], row: dict[str, Any], others: Sequence[dict[str, Any]]) -> list[Miss]:
    from meshpipeline.contracts import stop_places as PLACES
    n, out = _num(c.get("count")), []
    if not n:
        return []
    whole, by_face, got = _whole(c, facts), facts.get("layers") or {}, _stands(c, facts)
    at = ("all",) if whole else tuple(c.get("where") or [])
    have = [v for v in (_num(by_face.get(str(w))) for w in at) if v is not None]
    short = _short_on(c, n, facts, others)
    if short is not None:
        if short[0]:
            out.append(Miss("count", "layers on the wall", f"{n:g}", "fewer on " + PLACES.words(short[0]), at=at))
        if row.get("done"):                      # (most of the face has them: carried out, and where it has fewer is told)
            counted = f"fewer than {n:g} on a part of {PLACES.words(short[1])}" if short[1] else "" if short[0] else "all of them everywhere, counted on the mesh"
            row["note"] = "; ".join(w for w in (str(row.get("note") or ""), counted) if w)
    elif have and min(have) < n - 0.5:
        out.append(Miss("count", "layers on the wall", f"{n:g}", f"{min(have):.3g} on average", at=at))
    asked, built = _num(c.get("first_mm")), _num(got.get("first_mm"))
    if asked and _off(built, asked):
        out.append(Miss("first_mm", "first layer", f"{asked:g} mm", f"{built:g} mm", at=at))
    asked, built = _num(c.get("growth")), _num(got.get("growth"))
    if asked and built and n > 1 and f"{built:.2f}" != f"{asked:.2f}":
        out.append(Miss("growth", "growth of the layers", f"{asked:g}", f"{built:.2f}", at=at))
    tall = _height(c, n, got)
    if tall is not None and (not tall.of or not out):
        out.append(replace(tall, at=at))
    elif tall is not None:                         # (one of the three it adds up from is off already: that is why, told with it)
        out[-1] = replace(out[-1], why=f"the height of all layers, {tall.asked} on the card, is {tall.built}")
    return out


def _box(c: dict[str, Any], facts: dict[str, Any]) -> list[Miss]:
    """The air's box as it was laid, each side asked against how far it lies from the body, and the largest cell in it."""
    from meshpipeline.engineer.asked_places import SAME
    from meshpipeline.engineer.controls import DOMAIN_SIDES
    cfd, out = facts.get("cfd") or {}, []
    reach, body = cfd.get("box_reach_mm") or {}, _num(cfd.get("body_length_mm"))
    lengths = str(c.get("unit") or "mm") == "lengths"
    for side in DOMAIN_SIDES:
        asked, got = _num(c.get(side)), _num(reach.get(side))
        if asked is None or got is None or lengths and not body:
            continue
        mm = asked * body if lengths and body else asked
        if abs(got - mm) > SAME * mm:
            of = f" ({asked:g} body lengths)" if lengths else ""
            out.append(Miss(side, f"box {'to the sides' if side == 'sides' else side}", f"{mm:.4g} mm{of}", f"{got:.4g} mm"))
    far, got = _num(c.get("far_cell_mm")), _num(((facts.get("air") or {}).get("all") or {}).get("max"))
    if far and got and abs(math.log2(got / far)) > HALVING:
        out.append(Miss("far_cell_mm", "largest cell far out", f"{far:g} mm", f"{got:.3g} mm"))
    return out


def _sizes(c: dict[str, Any], mesh: Any) -> list[Miss]:
    """A size asked of a flow mesh's wall, whole or on one face, measured where it was asked (asked_places)."""
    asked = _num(c.get("size_mm"))
    if not asked:
        return []
    if _whole(c, mesh.facts):
        got = mesh.size_where_asked(["all"], asked)
        return [Miss("size_mm", "size on the wall", f"{asked:g} mm", f"{got['mm']:.3g} mm", at=("all",),
                     got=(float(got["mm"]),))] if got and _off(got["mm"], asked) else []
    out = [Miss("size_mm", f"size {IN_REGION[g['of']]} the region", f"{asked:g} mm", f"{g['mm']:.3g} mm", at=(r,))
           for r in c.get("where") or [] if isinstance(r, dict) for g in mesh.sides_where_asked([r], asked)
           if g["mm"] > asked and _off(g["mm"], asked)]
    for f in [str(w) for w in c.get("where") or [] if not isinstance(w, dict) and str(w) in (mesh.facts.get("faces") or {})]:
        got = mesh.size_where_asked([f], asked)
        if got and got["mm"] > 0 and abs(math.log2(got["mm"] / asked)) > HALVING:
            out.append(Miss("size_mm", f"size on {f}", f"{asked:g} mm", f"{got['mm']:.3g} mm", at=(f,)))
    return out


def _grown(c: dict[str, Any], mesh: Any) -> list[Miss]:
    """How fast the cells were to grow off the wall, held against the cells deep in the fluid: cells that stay the wall's own
    size there, where the ask has them well over it, did not grow (lab, 22 Dec: 1.08 and 1.4 gave one mesh, both rows done)."""
    from meshpipeline.engines.bodyfit.size_rules import SIZE_TOLERANCE
    deep = (mesh.facts.get("air") or {}).get("deep") or {}
    off, got = _num(deep.get("off_wall_mm")), _num(deep.get("size_mm"))
    near = _num(c.get("near_mm")) or _num((mesh.size_where_asked(["all"]) or {}).get("mm"))
    if off is None or got is None or not near:
        return []
    far, over = _num(c.get("far_mm")), _num(c.get("over_mm"))
    want = near + (float(c.get("rate") or 1.0) - 1.0) * off if not (far and over) else near + (far - near) * min(off / over, 1.0)
    if want <= near * (1.0 + SIZE_TOLERANCE) or got > near * (1.0 + SIZE_TOLERANCE) or not _off(got, want):
        return []
    return [Miss("far_mm" if far else "rate", f"size {off:.3g} mm off the wall", f"{want:.3g} mm", f"{got:.3g} mm",
                 "its cells go up by doubling, and the next size has no room in there")]


def _elements(c: dict[str, Any], facts: dict[str, Any]) -> list[Miss]:
    from meshpipeline.engineer.acceptance import kind_asked
    kinds, out = facts.get("kinds") or {}, []
    kind = "hexahedra" if "hex" in str(c.get("kind") or "") else kind_asked(c.get("kind"))[0]
    if kinds and kind in KINDS and not kinds.get(kind):
        out.append(Miss("kind", "kind of element", kind, " and ".join(k for k, n in sorted(kinds.items(), key=lambda x: -x[1]) if n)))
    asked, got = _num(c.get("order")), _num(facts.get("order"))
    if asked and got and asked != got:
        out.append(Miss("order", "order of the elements", f"{asked:g}", f"{got:g}"))
    return out


def _joints(c: dict[str, Any], facts: dict[str, Any]) -> list[Miss]:
    """The pairs of parts this command joins that the finished mesh joins otherwise (engines/fea_joined.measured)."""
    rows = [r for r in (facts.get("joints") or {}).get("joined") or [] if r.get("command") == str(c.get("id")) and r.get("not_as_asked")]
    return [Miss("how", " and ".join(f"part {p[1:]}" for p in r["parts"]) + " joined as", str(c.get("how")), " and ".join([r["joined"], *(r.get("also") or [])]))
            for r in rows]


def told(applied: Sequence[dict[str, Any]], controls: Sequence[dict[str, Any]], mesh: Any, elements: Any, *, flow: bool) -> None:
    """WHAT WAS ASKED AGAINST WHAT WAS BUILT, onto each command's row (Areen, 22 Dec: whatever is on the card is in the mesh,
    or is told). A mesher says its row done when it has written its case, and a case may not give what it asks: a row whose
    ask the finished mesh does not show is not done, said with both numbers, whichever mesher built it. A row its route
    already turned not done keeps its words, and what was missed is kept with it (`missed`)."""
    rows = {str(r.get("id")): r for r in applied}
    facts = getattr(mesh, "facts", None) or {}
    for c in controls:
        row, op = rows.get(str(c.get("id"))), c.get("op")
        if row is None or row.get("op") != op:
            continue
        if op == "count_target":
            missed = _count(row, c, elements, flow)
        elif op == "quality_limits":
            missed = _limits(c, facts)
        elif op == "layers":
            missed = _layers(c, facts, row, [o for o in controls if o.get("op") == op])
        elif op == "elements":
            missed = _elements(c, facts)
        elif op == "joints":
            missed = _joints(c, facts)
        elif op in ("growth", "graded_size") and flow and facts:
            missed = _grown(c, mesh)
        elif op == "size" and flow and facts:
            missed = _sizes(c, mesh)            # (a solid's sizes: engineer/size_rows, place by place)
        elif op == "domain" and flow and facts:
            missed = _box(c, facts)
        else:
            continue
        if missed:
            row["missed"] = [m.row() for m in missed]
            if row.get("done") and all(m.part for m in missed):
                row["note"] = f"{row.get('note') or ''}; not everywhere as asked - {'; '.join(m.said for m in missed)}".lstrip("; ")
            elif row.get("done"):
                row.update(done=False, note="not as asked - " + "; ".join(m.said for m in missed)
                           + f". What this mesher did: {row.get('note') or 'nothing said'}")


def _whose(c: dict[str, Any], plan: dict[str, Any], fields: Sequence[str]) -> str:
    """Whose these numbers of a command are (engineer/asked_by): the user's when each of them is, the plan's own when it had them as they
    are, "" when it did not (Opus set them on the way)."""
    from meshpipeline.engineer import asked_by as AB
    from meshpipeline.engineer.controls import FROM_CARD
    by = [str(((c.get("sources") or {}).get(f) or {}).get("from") or "") for f in fields]
    if by and all(b in ("user", FROM_CARD) for b in by):
        return AB.WORDS if "user" in by else AB.CARD
    return AB.PLAN if fields and all(f in plan and plan[f] == c.get(f) for f in fields) else ""


def _judges(line: dict[str, Any], what: str, at: Sequence[Any]) -> bool:
    """Whether a line of the checklist measures this, at the place it was asked."""
    m = line.get("measure") or {}
    if str(m.get("what")) != what:
        return False
    where = [str(w) for w in m.get("where") or []]
    return not at or {str(a) for a in at} <= set(where) or (
        [str(a) for a in at] == ["all"] and (not where or any(w == "all" or w.startswith("P") for w in where)))


def _same_wish(line: dict[str, Any], what: str, asked: Any, got: Sequence[Any], missed: bool = False) -> bool:
    """Whether a line of the checklist carries this very number for this measure, wherever it is measured, and what was built (`got`, the
    row's own numbers) is within ITS bar, or the line is `missed` itself and already says so: one wish has one verdict, said once. "About 3 mm" stood met at 2.65 mm in its line (25 %) and missed at
    2.68 mm in its command's row (10 %), and the user read "1 of the 2 things you asked for was not met" (22 Dec)."""
    from meshpipeline.engineer.acceptance import within
    return str((line.get("measure") or {}).get("what")) == what and any(
        line.get(bar) is not None and _as_was(line[bar], asked) for bar in ("target", "at_most", "at_least", "equals")) and (
        missed or (bool(got) and all(within(line, v) for v in got)))


def on_the_card(build: dict[str, Any], lines: Sequence[tuple[dict[str, Any], str]], planned: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """EVERY ROW OF THE CARD THIS BUILD DOES NOT SHOW, whoever wrote it: each measured one that is off, and each command its mesher says
    it did not carry out, where no line of the checklist measures the same thing at the same place (its verdict is then the one said):
    [{source, id, what, asked, built, note}]. `lines`: each with where it comes from (engineer/asked_by); one of Opus's own never stands
    in for the user's number. `planned`: the commands as the plan was told - a number Opus chose is the card's only when it was there."""
    from meshpipeline.engineer import asked_by as AB
    stand = {source: [ln for ln, by in lines if by in held]
             for source, held in ((AB.WORDS, AB.ASKED), (AB.CARD, AB.ASKED), (AB.PLAN, (*AB.ASKED, AB.PLAN)))}
    cmds = {str(c.get("id")): c for c in build.get("controls") or []}
    told_as = {str(c.get("id")): c for c in planned}
    off = {i for i, v in (build.get("verdicts") or {}).items() if v is False}
    out = []
    for r in build.get("applied") or []:
        cid = str(r.get("id"))
        c, plan = cmds.get(cid) or {}, told_as.get(cid) or {}
        for m in r.get("missed") or []:
            field = m["field"]
            of = m.get("of") or [field]
            source = _whose(c, plan, [f for f in of if f in c])
            if source in AB.ASKED and m.get("of"):
                source = AB.PLAN                    # (it follows from the user's numbers and is none of theirs: they never said it)
            if not source and plan.get("op") == c.get("op") and (m.get("part") or m.get("of")):
                source = AB.PLAN                    # (a layer number set otherwise since does not hide what the wall is short of)
            if source and not any(_judges(ln, LINES.get(field, field), m.get("at") or ())
                                  or _same_wish(ln, LINES.get(field, field), c.get(field), m.get("got") or (),
                                                "all" in (m.get("at") or ()) and ln.get("id") in off) for ln in stand[source]):
                out.append({"source": source, "id": f"{cid}.{field}", "what": m["what"], "asked": m["asked"], "built": m["built"],
                            "note": str(m.get("note") or ""),
                            # (as the card has it on the typical wall, in a row the user did not set: told, and no headline of its own)
                            **({"partly": True} if m.get("part") and source == AB.PLAN else {})})
        if r.get("done") or r.get("missed") or not c or c.get("op") != r.get("op"):
            continue
        set_by = [f for f in (c.get("sources") or {}) if f in c]
        source = next((s for s in (_whose(c, plan, [f]) for f in set_by) if s in AB.ASKED), AB.PLAN if plan else "")
        judged = [w for w, ops in AB.SET_BY.items() if c.get("op") in ops]
        if source and not any(_judges(ln, w, c.get("where") or ()) for ln in stand[source] for w in judged):
            out.append({"source": source, "id": cid, "what": COMMANDS.get(str(c.get("op")), str(c.get("op")).replace("_", " ")), "asked": "",
                        "built": NOT_DONE, "note": str(r.get("note") or "")})
    return out


#: a command's fields that ask for nothing of the mesh
_ASIDE = ("id", "op", "sources", "note", "warnings", "why", "even_so")
#: a number of a command as the user reads it; any other field goes by the command's own words and its name
FIELDS = {"first_mm": "first layer", "count": "number of layers", "total_mm": "height of all layers", "size_mm": "size", "elements": "number of elements"}
MESHERS_OWN = "left to the mesher"
#: the fields that ask for an element size; the last is the size away from the command's place
_ELEMENT_SIZES = ("size_mm", "near_mm", "far_mm")


def _set(field: str, v: Any) -> str:
    if v is None:
        return MESHERS_OWN
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int | float):
        return f"{v:g} mm" if field.endswith("_mm") else f"{v:,}" if field == "elements" else f"{v:g}"
    return v if isinstance(v, str) else ", ".join(str(x) for x in v) if isinstance(v, list) else str(v)


def _as_was(a: Any, b: Any) -> bool:
    x, y = _num(a), _num(b)
    return math.isclose(x, y, rel_tol=1e-6) if x is not None and y is not None else a == b


def since_proceed(card: Sequence[dict[str, Any]], build: dict[str, Any], first: Sequence[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """THE CARD AS THE USER APPROVED IT AGAINST THE COMMANDS THIS BUILD WAS GIVEN (the pipeline, step 4: the card is the order):
    every number set otherwise, every command left out and every one the `first` build already had that the card has not, each with
    the reason Opus gave: rows as on_the_card's. What the user asked for since is theirs and no miss. A step that mends a built
    mesh (controls.STEPS) is no row of a card."""
    from meshpipeline.engineer import asked_by as AB
    from meshpipeline.engineer import controls as CTL
    was, now = CTL.latest(card), CTL.latest(build.get("controls") or [])
    at, ids = {CTL.aimed(c): c for c in now}, {str(c.get("id")): c for c in now}
    measured = {(str(r.get("id")), str(m.get("field"))): m.get("built") for r in build.get("applied") or [] for m in r.get("missed") or []}
    out, matched = [], set()

    def source(c: dict[str, Any], field: str) -> dict[str, Any]:
        s = (c.get("sources") or {}).get(field)
        return s if isinstance(s, dict) else {}

    def whose(c: dict[str, Any], fields: Sequence[str]) -> str:
        by = {source(c, f).get("from") for f in fields}
        return AB.WORDS if "user" in by else AB.CARD if CTL.FROM_CARD in by else AB.PLAN

    def stands(c: dict[str, Any], field: str) -> bool:
        """Whether a number of the user's in a command left out is still asked by another command of this build, at its place."""
        at_place = {str(w) for w in c.get("where") or c.get("from") or []}
        for o in now:
            aim = {str(w) for w in o.get("where") or o.get("from") or []}
            for k in _ELEMENT_SIZES if field in _ELEMENT_SIZES else (field,):
                if k not in o or not _as_was(o[k], c.get(field)) or source(o, k).get("from") not in ("user", CTL.FROM_CARD):
                    continue
                if field == "far_mm":               # (the general size: another command's far size, or one for the whole part)
                    if k == field or not aim or any(w == "all" or w.startswith("P") for w in aim):
                        return True
                elif k != "far_mm" and (not aim or "all" in aim or (at_place and at_place <= aim)):
                    return True
        return False

    def named(c: dict[str, Any], field: str = "") -> str:
        of = COMMANDS.get(str(c.get("op")), str(c.get("op")).replace("_", " "))
        return FIELDS.get(field) or (f"{of}: {field.removesuffix('_mm').replace('_', ' ')}" if field else of)

    for c in was:
        same = at.get(CTL.aimed(c)) or ids.get(str(c.get("id")))
        if same is None or same.get("op") != c.get("op"):
            if c.get("op") not in CTL.STEPS:
                # (one number of the user's does not make the rest of the command theirs once that number is asked elsewhere)
                gone = [f for f in c.get("sources") or {} if not stands(c, f)]
                out.append({"source": whose(c, gone), "id": f"{c.get('id')}.card", "what": named(c), "asked": "",
                            "built": NOT_DONE, "note": "on the card, and left out after Proceed"})
            continue
        matched.add(id(same))
        for f in dict.fromkeys([*c, *same]):
            if f in _ASIDE or _as_was(c.get(f), same.get(f)) or source(same, f).get("from") in ("user", CTL.FROM_CARD):
                continue
            how = str(source(same, f).get("how") or same.get("note") or "").strip()
            out.append({"source": whose(c, [f]), "id": f"{c.get('id')}.{f}", "what": f"{named(c, f)} {_set(f, c.get(f))}", "asked": _set(f, c.get(f)),
                        "built": str(measured.get((str(same.get("id")), f)) or _set(f, same.get(f))),
                        "note": "set otherwise after Proceed" + (f": {how}" if how else "")})
    early = {CTL.aimed(c) for c in first or []}
    for c in now:
        if id(c) in matched or c.get("op") in CTL.STEPS or CTL.aimed(c) not in early or CTL.users(c):
            continue
        has = ", ".join(_set(f, v) for f, v in c.items() if f not in _ASIDE and f not in CTL.AIMS and v is not None)
        out.append({"source": AB.PLAN, "id": f"{c.get('id')}.added", "what": f"{named(c)}, which the card does not have", "asked": "", "built": has or "set",
                    "note": "set after Proceed, before the first build"})
    return out


__all__ = ["LIMITS", "NOT_DONE", "Miss", "on_the_card", "since_proceed", "told"]
