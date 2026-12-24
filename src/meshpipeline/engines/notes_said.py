# Responsibility: WHAT A READING OF THE NOTES SAYS BEFORE MESHING, in plain lines (`words`: what was read, one short line
#   each, then what was not applied), and why a row of the reading can never be applied on a route or a kind of mesh
#   (`not_on_route`: the result row's own reason).
# Boundaries: pure; plain data in, words out. It reads no store, no clock and no model.
# Collaborates with: engines/mesh_requirements.py (which imports these back: its callers read them there),
#   engines/notes_rules.py (the lines' own words), contracts/mesh_controls.py (what each lane does with a control),
#   engines/fea_requirements.py and engines/shell_requirements.py (what a solid or a shell never takes),
#   rust/notes-said-rs (the port).
"""What a reading of the notes says before meshing (moved out of engines/mesh_requirements.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping

from meshpipeline.contracts import mesh_controls as _MC
from meshpipeline.contracts.run_outcome import DEFAULT_LEAD
from meshpipeline.engines.notes_rules import (
    NOT_HERE_LEAD,
    UNREAD_WORDS,
    not_applied_line,
    not_mesh_words,
    strictness_words,
)

#: the field of a row so moved: what it was, never applied anywhere (engines/*_requirements report it, unplaced_row)
NOT_PLACED = "not_placed:"
NOT_PLACED_WHY = ("this mesh cannot set that on some faces only, so it was not applied - and not applied to the whole "
                  "mesh either; a value asked for the whole mesh applies everywhere")


def words(sec: Mapping | None) -> list[str]:
    """Before meshing, in plain words: what was read from the notes, one short line each; then what was not applied."""
    if not sec or sec.get("status") == "none":
        return []
    if isinstance(sec.get("lines"), list):
        # merged with the team's meshing standard (engines/meshing_standard): said by where each came from
        return [str(w) for w in sec["lines"]]
    # NOTE-15: what the product acted on outside the reading (the engine the notes name, ...), one line each
    acted = [str(e["line"]) for e in sec.get("acted") or [] if isinstance(e, Mapping) and e.get("line")]
    if sec.get("status") != "used":
        return [str(sec.get("note") or UNREAD_WORDS), *acted]
    req = sec.get("requirements") or {}
    here = str(sec.get(HERE_KEY) or "")
    out = []
    for r in req.get("rows") or []:
        # NOTE-new1: a row this kind of mesh never takes is never said as applied - the result's own reason, now
        why = not_on_route(str(r.get("field") or ""), "fea", here, r, req) if here else ""
        if why:
            out.append(f"{NOT_HERE_LEAD}: {r['asked']} - {why}.")
        elif r.get("proposed") is True:
            # NOTE-xx: a row nobody typed is the default, never "from your notes"
            out.append(f"{DEFAULT_LEAD}: {r['asked']}.")
        else:
            out.append(f"From your notes: {r['asked']}.")
    out += strictness_words(sec.get("requirements"))
    if sec.get("source") == "saved" and sec.get("note"):
        out.append(str(sec["note"]))
    out += acted
    out += [f"Not applied: {d}." for d in sec.get("dropped") or []]
    out += [not_applied_line(q) for q in sec.get("not_applied") or []]
    out += not_mesh_words((sec.get("requirements") or {}).get("not_mesh"))
    return out


#: NOTE-new1: the kind of FEA mesh the run builds ("solid", "shell", "mixed"), kept on the reading it says
HERE_KEY = "mesh_as"
_NO_LAYERS_HERE = "a solid or shell mesh has no boundary layers or wall cells; they are a CFD setting"


def not_on_route(field: str, route: str, here: str = "", row: Mapping | None = None, req: Mapping | None = None) -> str:
    """Why a row of `field` cannot be applied on this route at all - the same reason the result's row gives - else
    "": on a solid or shell (route "fea") boundary layers and a size at the walls; on any route a control every one of
    the route's lanes declares NotHere (contracts/mesh_controls: files in millimetres). NOTE-new1: with the kind of
    FEA mesh the run builds (`here`, "solid" or "shell") and the row, what that kind never takes (a skew limit on a
    solid's tetrahedra, a thickness on either: engines/fea_requirements and shell_requirements never_here)."""
    f = str(field or "")
    if f.startswith(NOT_PLACED):
        return NOT_PLACED_WHY            # NOTE-34: typed with a pick, placed nowhere (_picked_kinds)
    if route == "fea" and (f == "near_wall" or f.startswith("layers:")):
        return _NO_LAYERS_HERE
    if route == "fea" and here in ("solid", "shell") and row is not None:
        if here == "solid":
            from meshpipeline.engines.fea_requirements import never_here
        else:
            from meshpipeline.engines.shell_requirements import never_here
        why = never_here(row, req)
        if why:
            return why
    if f.startswith("control:") and route in ("fea", "flow"):
        c = _MC.CONTROLS.get(f.split(":", 1)[1])
        lanes = [ln for ln, (_e, r) in _MC.LANES.items() if r == route]
        got = [c.lanes.get(ln) for ln in lanes] if c else []
        if got and all(isinstance(x, _MC.NotHere) for x in got):
            return str(got[0].why)  # type: ignore[union-attr]
    return ""


__all__ = ["not_on_route", "words"]
