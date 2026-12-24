# Responsibility: WHAT THE CHAT IS TOLD OF A FILE WITH NO CLOSED SOLID (SURF-20), as plain data: the part check's own
#   reading of a B-rep file with no closed solid - what the file holds, what that means for an FEA mesh, where the
#   surface reading stands and the shell thickness said. Text moved out of application/surface_check.py, which imports
#   it back (with the reading's two kinds, which key the chat's table).
# Boundaries: pure over the stored check's facts and the conversation: no store, no session, no model. The reading's
#   helpers are surface_check's own, read at call time.
# Collaborates with: application/surface_check.py (the reading), application/fea_check.py (has_solid),
#   agents/intake/check_facts.py and agents/intake/message.py (its callers), rust/surface-chat-rs (the port).
"""SURF-20: the part check's reading of a file with no closed solid, as facts for the chat (text unchanged)."""
from __future__ import annotations

import logging

#: (surface_check's own logger: the line it writes is the one it wrote before the move)
logger = logging.getLogger("meshpipeline.application.surface_check")

SURFACE, GAP = "surface", "gap"


#: SURF-20: WHAT THE CHAT IS TOLD OF A FILE WITH NO CLOSED SOLID (dev, 11 Dec, sample_hard_top.3dm: "FEA on this" was
#: answered "Okay, an FEA mesh" while the part panel said "No closed solid - reading it as a surface"; asked "why is
#: this saying it's doing shell when I said FEA"). Facts for the model's own words, never a sentence to say
CHAT_RULE = "SURF-20"
CHAT_MEANS = ("the file holds surfaces only - no closed solid - so there is no volume to fill with solid elements: its "
              "FEA mesh can only be a shell mesh, 2-D plate elements on that surface (a shell mesh IS an FEA mesh, the "
              "usual one for thin sheet parts). A solid mesh needs the part as one closed solid")
_CHAT_READING = {SURFACE: "read as a surface: it is meshed as a shell",
                 GAP: "its faces nearly close into one but leave small gaps, so it is read neither as a solid nor as "
                      "a sheet until the gaps are closed or a shell is asked for",
                 "closed": "its faces close into one: it is meshed as a solid"}


def chat_fact(facts: dict | None, messages=None, *, live: bool = True) -> dict | None:
    """SURF-20: the part check's own reading of a B-rep file with no closed solid (`cad_without_solid`: the field the
    part panel's "No closed solid" line is built from), as facts for the chat - what the file holds, what that means
    for an FEA mesh, where the surface reading stands and the shell thickness said. None for every other file. Pure,
    but for nothing."""
    try:
        from meshpipeline.application.surface_check import (
            cad_without_solid,
            reading_of,
            reading_pending,
            said_shell,
            thickness_of,
            unread_why,
        )
        if not cad_without_solid(facts):
            return None
        r = reading_of(facts)
        kind = str((r or {}).get("kind") or "")
        from meshpipeline.application.fea_check import has_solid
        if kind == "closed" or (kind != SURFACE and has_solid(facts)):
            # faces that close are a solid's mesh: nothing to tell - by the surface reading, or, before it is made (no
            # analysis chosen yet), by the clean check the FEA stage itself goes by (dev, 18 Dec: one IGES was told
            # "not one closed solid, re-export a STEP" before a route and planned as a solid mesh after it)
            return None
        out: dict = {"rule": CHAT_RULE, "no_closed_solid": True, "what_that_means": CHAT_MEANS}
        if kind in _CHAT_READING:
            out["surface_reading"] = _CHAT_READING[kind]
            if kind == SURFACE or (kind == GAP and said_shell(facts, messages)):
                out["meshed_as"] = "shell"
        elif reading_pending(facts, live=live):
            out["surface_reading"] = "still being read as a surface, to mesh as a shell (it takes a few minutes)"
            out["meshed_as"] = "shell"
        else:
            why = unread_why(facts, live=live)
            if why:
                out["surface_reading"] = f"it could not be read as a surface: {why}"
        t = thickness_of(messages) if messages else None
        mm = getattr(t, "mm", None) if t is not None else None
        out["shell_thickness"] = (f"{mm:g} mm, as they said" if isinstance(mm, (int, float)) and mm > 0 else
                                  "not given yet - a shell needs one, which they can say in words")
        return out
    except Exception:  # noqa: BLE001 - no fact: the chat goes on without it
        logger.info("surface check: no chat fact (%s)", CHAT_RULE)
        return None


__all__ = ["CHAT_MEANS", "CHAT_RULE", "GAP", "SURFACE", "chat_fact"]
