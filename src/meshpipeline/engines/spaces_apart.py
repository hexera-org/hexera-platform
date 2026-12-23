# Responsibility: Say that the fluid inside a part is separate spaces of which none joins an inlet to an outlet: no flow passes, so no mesh of it can be a flow case, whichever mesher fills it. One reading and one sentence for all of them.
# Owns: that sentence, which openings are cut off, and where the inlet's own space lies and how small it is.
# Boundaries: it reads the spaces a staging found (their openings, volume and a point in each); it finds none and decides nothing.
# Collaborates with: engines/bodyfit/internal.py, engines/bodyfit/fluid_solid.py (says it of the CAD kernel's spaces), engines/netgen/staging.py, engineer/script_fluid.py.
from __future__ import annotations

import numpy as np

CODE = "two_fluids"
#: INS-53: what it is for the stage: the user's to settle
RULE, KIND = "INS-53", "not_connected"
WORDS = ("{inlet} does not reach {outlets}: the inside of your part is {n} separate spaces ({groups}), "
         "so no flow can pass between them (a closed valve, or a wall across the passage)")
#: INT-tmp16 (where): the inlet's space under this share of the largest space's volume is a pocket, not the passage
SMALL_SPACE_SHARE = 0.05


def _cm3(v_m3: float) -> str:
    v = float(v_m3) * 1e6
    return f"{v:.2g}" if v < 10 else f"{v:,.0f}"


def inlet_space_where(spaces: list[dict], inlet: str) -> tuple[str, dict]:
    """INT-tmp16 (where): the space the inlet opens into, in one plain sentence - its volume and a point in it
    (millimetres) - and, when it is under SMALL_SPACE_SHARE of the largest space, that it is a small pocket the inlet
    may be marked on by mistake. ('', {}) when the spaces carry no volume (the wording stays as it was)."""
    try:
        vols = [float(sp.get("volume_m3") or 0.0) for sp in spaces]
    except (TypeError, ValueError):
        return "", {}
    k = next((i for i, sp in enumerate(spaces) if inlet in (sp.get("openings") or [])), None)
    if k is None or not vols[k] > 0.0:
        return "", {}
    facts: dict = {"inlet_space_cm3": round(vols[k] * 1e6, 4)}
    words = f"The space {inlet} opens into holds about {_cm3(vols[k])} cm3"
    pt = spaces[k].get("point")
    try:
        p = np.asarray(pt, float).reshape(3) * 1000.0
        if np.isfinite(p).all():
            facts["inlet_space_at_mm"] = [round(float(v), 1) for v in p]
            words += " near (" + ", ".join(f"{float(v):.0f}" for v in p) + ") mm"
    except (TypeError, ValueError):
        pass
    big = max(vols)
    if big > 0.0 and vols[k] < SMALL_SPACE_SHARE * big:
        facts["largest_space_cm3"] = round(big * 1e6, 4)
        words += (f", far less than the largest space inside your part ({_cm3(big)} cm3), so {inlet} may be marked "
                  "on a face that does not open into the passage")
    return words, facts


def unfed_spaces(fluid: dict, rec: dict) -> dict | None:
    """INT-tmp16 on the spaces of a staged wall or of an inside wrap: the fluid is separate spaces and NONE holds an inlet
    and an outlet, so each piece misses an inflow or an outflow. {"code", "words", "problem" (for the stage)}, or None when
    a space is fed (INT-tmp16 meshes it)."""
    spaces = [sp for sp in fluid.get("spaces") or [] if isinstance(sp, dict)]
    if len(spaces) < 2 or any(not isinstance(sp.get("openings"), list) for sp in spaces):
        return None                         # one space, or a space whose openings were not read: not judged
    roles = {str(k): str(v) for k, v in (rec.get("roles") or {}).items()}
    held = [sorted(str(n) for n in sp.get("openings") or []) for sp in spaces]
    if any({"inlet", "outlet"} <= {roles.get(n, "") for n in names} for names in held):
        return None
    inlets = sorted(n for n, r in roles.items() if r == "inlet")
    if not inlets:
        return None
    inlet = inlets[0]
    with_inlet = next((set(names) for names in held if inlet in names), {inlet})
    cut_off = sorted(n for n, r in roles.items() if r == "outlet" and n not in with_inlet)
    # INT-tmp16 (where): the space the inlet opens into, its size and place - the stage shows it, the user sees at once
    # whether the inlet is marked on the passage or on a pocket beside it
    where, where_facts = inlet_space_where(spaces, inlet)
    words = WORDS.format(inlet=inlet, outlets=" or ".join(cut_off) or "the other openings", n=len(spaces),
                         groups="; ".join(" + ".join(names) or "no opening" for names in held)) + "." + (f" {where}." if where else "")
    return {"code": CODE, "words": words,
            "problem": {"rule": RULE, "kind": KIND, "code": CODE, "users_to_settle": True, "words": words[:1].upper() + words[1:],
                        "inlet": inlet, "not_reached": cut_off, "spaces": held, **where_facts}}


__all__ = ["CODE", "KIND", "WORDS", "inlet_space_where", "unfed_spaces"]
