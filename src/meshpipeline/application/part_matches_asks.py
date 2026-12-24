# Responsibility: EVERY ASK THE NOTES' READER HOLDS, as the run will meet it (applied as a setting, never taken by this
#   kind of mesh, no setting of ours, refused by the checks), and the kind of FEA mesh the part check settled.
# Boundaries: pure; nothing here reads the store, the clock or a model.
# Collaborates with: application/part_matches_view.py and application/part_matches.py (which import these back),
#   application/part_matches_notes.py (the words of each way an ask is met), engines/mesh_requirements.py (what a mesh
#   never takes), application/shell_check.py (shell or solid), rust/part-matches-asks-rs (the port).
"""The reader's asks on the parts checklist (moved out of application/part_matches_view.py, text unchanged)."""
from __future__ import annotations

import re
from collections.abc import Mapping

from meshpipeline.application.part_matches_notes import (
    ASK_DROPPED,
    ASK_NO_SETTING,
    ASK_NOT_HERE,
    ASK_SET,
    NO_SETTING_WHY,
    ROUTE_CFD,
)

_QUOTED_SPAN = re.compile(r"[\"“]([^\"”]+)[\"”]")


def mesh_kind(check: Mapping | None) -> str:
    """"shell" when the part check settled a shell mesh, else "" (the reading's own kind). Never raises."""
    try:
        from meshpipeline.application.shell_check import wants_shell
        return "shell" if wants_shell((check or {}).get("facts")) else ""
    except Exception:  # noqa: BLE001 - not known: the reading's own kind
        return ""


def reader_asks(sec: Mapping | None, *, route: str, here: str = "") -> list[dict]:
    """CHAT-new1: EVERY ASK THE NOTES' READER HOLDS, as the run will meet it - {"what": the ask in the run box's words
    ("5 boundary layers", "global element size 5 mm"), "quote": the user's words it was read from, "how": ASK_SET
    (applied as a setting), ASK_NOT_HERE (this kind of mesh never takes it), ASK_NO_SETTING (no setting of ours
    matches it) or ASK_DROPPED (read, and refused by the checks), "why" (for the last three), "field"}. Only the user's
    own asks: never a row of the team's settings, never one we proposed. `here`: the kind of mesh at this step
    ("shell"), else the reading's own. Pure."""
    from meshpipeline.engines import mesh_requirements as MR
    if not isinstance(sec, Mapping) or sec.get("status") != "used":
        return []
    req = sec.get("requirements") or {}
    flow = route == ROUTE_CFD
    kind = here or str(sec.get(MR.HERE_KEY) or "")
    out: list[dict] = []
    for r in req.get("rows") or ():
        if not isinstance(r, Mapping) or not str(r.get("asked") or "").strip():
            continue
        if r.get("from", "notes") != "notes" or r.get("proposed") is True:
            continue
        field = str(r.get("field") or "")
        why = MR.not_on_route(field, "flow" if flow else "fea", "" if flow else kind, r, req)
        # (NOTE-spec27: the whole-mesh size as a number too - the plan card's size row reads it before any costing)
        whole = (req.get("sizes") or {}).get("global_mm") if field == "global" else None
        out.append({"what": str(r["asked"]), "quote": str(r.get("quote") or ""), "field": field,
                    "how": ASK_NOT_HERE if why else ASK_SET, **({"why": why} if why else {}),
                    **({"mm": float(whole)} if isinstance(whole, (int, float)) and not isinstance(whole, bool)
                       and whole > 0 else {})})
    for d in sec.get("dropped") or ():
        text = str(d or "").strip()
        if text:
            m = _QUOTED_SPAN.search(text)
            out.append({"what": text, "quote": m.group(1) if m else "", "how": ASK_DROPPED,
                        "why": re.sub(r":\s*not applied\.?$", "", text)})
    for q in sec.get("not_applied") or ():
        if str(q or "").strip():
            out.append({"what": str(q), "quote": str(q), "how": ASK_NO_SETTING, "why": NO_SETTING_WHY})
    for e in req.get("not_mesh") or ():
        if isinstance(e, Mapping) and str(e.get("quote") or "").strip():
            out.append({"what": str(e["quote"]), "quote": str(e["quote"]), "how": ASK_NOT_HERE,
                        "why": str(e.get("instead") or MR.NOT_MESH_DEFAULT)})
    return out


__all__ = ["mesh_kind", "reader_asks"]
