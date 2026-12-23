# Responsibility: What was asked against what was built, on whichever mesher built it: the count, the limits, the layers, the wall's sizes, the kind of element and its order, each read off the finished mesh. A command the mesh does not show is turned not done, with both numbers.
# Boundaries: reads the build's facts and changes only its rows' words and marks; it meshes nothing and decides nothing: Opus does, and the user reads what is left (session._card_missed).
# Collaborates with: engineer/mesh_facts.py (what the mesh is), engineer/acceptance.py (the names a checklist line measures by), engines/count_aim.py (when a count is met), the routes (each writes its rows first).
from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

#: a mesher whose cells go by halves lands within this many halvings of a size asked on one place
HALVING = 0.5
#: a limit's field: (its words, the facts' own value for it, True when the mesh is to stay under it)
LIMITS: dict[str, tuple[str, Callable[[dict[str, Any]], Any], bool]] = {
    "max_non_ortho": ("non-orthogonality", lambda f: (f.get("quality") or {}).get("max_non_ortho"), True),
    "max_skewness": ("skewness", lambda f: (f.get("quality") or {}).get("max_skewness"), True),
    "max_aspect_ratio": ("aspect ratio", lambda f: (f.get("quality") or {}).get("max_aspect_ratio", (f.get("shape") or {}).get("max_aspect")), True),
    "max_growth": ("growth from one element to the next", lambda f: (f.get("growth") or {}).get("max"), True),
    "min_quality": ("quality", lambda f: (f.get("quality") or {}).get("min"), False),
}
#: the measure a checklist line judges the same thing by (engineer/acceptance.measure)
LINES = {"elements": "element_count", "first_mm": "first_layer", "total_mm": "layer_stack", "count": "layer_count", "size_mm": "element_size",
         "kind": "kind_share", "order": "element_order", "max_aspect_ratio": "max_aspect", "max_growth": "growth"}
#: said for a limit this mesh has no number for (engineer/session words a line without a number)
NOT_MEASURED = "not measured"
KINDS = ("tetrahedra", "hexahedra", "prisms", "pyramids", "polyhedra")


@dataclass(frozen=True)
class Miss:
    """One thing asked that the mesh does not show: the command's field, what it is, asked and built as the user reads them."""
    field: str
    what: str
    asked: str
    built: str
    why: str = ""

    @property
    def said(self) -> str:
        built = self.built if self.built == NOT_MEASURED else f"{self.built} built"
        return f"{self.what}: {built}, {self.asked} asked" + (f" ({self.why})" if self.why else "")

    def row(self) -> dict[str, str]:
        ask = f"{self.asked} {self.what}" if self.field in ("elements", "count") else f"{self.what} {self.asked}"
        return {"field": self.field, "what": ask, "asked": self.asked, "built": self.built}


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


def _layers(c: dict[str, Any], facts: dict[str, Any]) -> list[Miss]:
    n, out = _num(c.get("count")), []
    if not n:
        return []
    whole, by_face = _whole(c, facts), facts.get("layers") or {}
    got = [v for v in (_num(by_face.get(str(w))) for w in (["all"] if whole else c.get("where") or [])) if v is not None]
    if got and min(got) < n - 0.5:
        out.append(Miss("count", "layers on the wall", f"{n:g}", f"{min(got):.3g} on average"))
    tall = facts.get("wall_layers") or {}
    for key, at, what in (("first_mm", "first_layer_mm", "first layer"), ("total_mm", "whole_stack_mm", "height of all layers")):
        asked, built = _num(c.get(key)), _num((tall.get(at) or {}).get("built"))
        if whole and asked and _off(built, asked):
            out.append(Miss(key, what, f"{asked:g} mm", f"{built:g} mm"))
    return out


def _sizes(c: dict[str, Any], mesh: Any) -> list[Miss]:
    """A size asked of a flow mesh's wall, whole or on one face, measured where it was asked (asked_places)."""
    asked = _num(c.get("size_mm"))
    if not asked:
        return []
    if _whole(c, mesh.facts):
        got = mesh.size_where_asked(["all"], asked)
        return [Miss("size_mm", "size on the wall", f"{asked:g} mm", f"{got['mm']:.3g} mm")] if got and _off(got["mm"], asked) else []
    out = [Miss("size_mm", "size in the region", f"{asked:g} mm", f"{mid:.3g} mm")
           for r in (mesh.facts.get("air") or {}).get("regions") or [] if str(r.get("id")) == str(c.get("id"))
           if (mid := _num((r.get("built") or {}).get("median"))) is not None and mid > asked and _off(mid, asked)]
    for f in [str(w) for w in c.get("where") or [] if not isinstance(w, dict) and str(w) in (mesh.facts.get("faces") or {})]:
        got = mesh.size_where_asked([f], asked)
        if got and got["mm"] > 0 and abs(math.log2(got["mm"] / asked)) > HALVING:
            out.append(Miss("size_mm", f"size on {f}", f"{asked:g} mm", f"{got['mm']:.3g} mm"))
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
            missed = _layers(c, facts)
        elif op == "elements":
            missed = _elements(c, facts)
        elif op in ("growth", "graded_size") and flow and facts:
            missed = _grown(c, mesh)
        elif op == "size" and flow and facts:
            missed = _sizes(c, mesh)            # (a solid's sizes: engineer/size_rows, place by place)
        else:
            continue
        if missed:
            row["missed"] = [m.row() for m in missed]
            if row.get("done"):
                row.update(done=False, note="not as asked - " + "; ".join(m.said for m in missed)
                           + f". What this mesher did: {row.get('note') or 'nothing said'}")


def on_the_card(build: dict[str, Any], lines: Sequence[tuple[dict[str, Any], str]], planned: Sequence[dict[str, Any]] = ()) -> list[dict[str, Any]]:
    """What the card has that this build does not show, whoever wrote the number, where no line of the checklist measures the same
    thing (its verdict is then the one said): [{source, id, what, asked, built}]. `lines`: each with where it comes from
    (engineer/asked_by); one of Opus's own never stands in for the user's number. `planned`: the commands as the plan was told - a
    number Opus chose is the card's only when it was there."""
    from meshpipeline.engineer import asked_by as AB
    from meshpipeline.engineer.controls import FROM_CARD
    judged = {source: {str((ln.get("measure") or {}).get("what")) for ln, by in lines if by in stand}
              for source, stand in ((AB.WORDS, AB.ASKED), (AB.CARD, AB.ASKED), (AB.PLAN, (*AB.ASKED, AB.PLAN)))}
    cmds = {str(c.get("id")): c for c in build.get("controls") or []}
    told_as = {str(c.get("id")): c for c in planned}
    out = []
    for r in build.get("applied") or []:
        c = cmds.get(str(r.get("id"))) or {}
        for m in r.get("missed") or []:
            field, plan = m["field"], told_as.get(str(r.get("id"))) or {}
            by = ((c.get("sources") or {}).get(field) or {}).get("from")
            source = (AB.WORDS if by == "user" else AB.CARD if by == FROM_CARD else
                      AB.PLAN if field in plan and plan[field] == c.get(field) else "")
            if source and LINES.get(field, field) not in judged[source]:
                out.append({"source": source, "id": f"{r.get('id')}.{field}", "what": m["what"], "asked": m["asked"], "built": m["built"]})
    return out


__all__ = ["LIMITS", "Miss", "on_the_card", "told"]
