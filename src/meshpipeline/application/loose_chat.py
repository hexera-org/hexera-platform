# Responsibility: WHAT THE CHAT IS TOLD OF LOOSE SURFACES, as plain data: LOOSE-1 (solids with faces in no solid beside
#   them: the numbers and what they mean, from the check's own measure) and LOOSE-3 (a model that is mostly loose
#   surfaces: what it is and how it is meshed for flow around it, the plan card's own words). Text moved out of
#   application/loose_surface.py, which imports it back.
# Boundaries: pure over the stored check's facts: no store, no session, no model, no shape.
# Collaborates with: application/loose_surface.py (the measure, the stage's line, the run's caveat),
#   agents/intake/check_facts.py (the chat's facts), application/fea_check.py (the plan card's rows),
#   engines/registry.py (the engines' names), rust/loose-chat-rs (the port).
"""LOOSE-1 and LOOSE-3 for the chat's writers (moved out of loose_surface.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping

RULE = "LOOSE-1"
#: where the fact sits on the FEA measurement record (cad/fea_measure FACT_KEY)
KEY = "loose_surface"

#: what the user can do, in plain words (the shell lane, which would mesh the surfaces beside the solids, is not built)
WAY_OUT = ("To mesh the whole model, close those surfaces into solids in your CAD, or send the surfaces as a file of "
           "their own: a file of surfaces only is meshed as a shell.")


def _pct(share: float) -> str:
    v = 100.0 * float(share)
    return f"{v:.1f}%" if v < 99.95 else "100%"


def of_facts(facts: Mapping | None) -> dict | None:
    """The fact as the check stored it, or None."""
    from meshpipeline.cad.fea_measure import FACT_KEY

    rec = (facts or {}).get(FACT_KEY) if isinstance(facts, Mapping) else None
    got = rec.get(KEY) if isinstance(rec, Mapping) else None
    return dict(got) if isinstance(got, Mapping) and got.get("loose_faces") else None


def chat_fact(facts: Mapping | None) -> dict | None:
    """LOOSE-1 for the chat's writers: the numbers and what they mean, from the check's own measure. None for a file
    with no loose face."""
    fact = of_facts(facts)
    if not fact:
        return None
    out = {"rule": RULE, "solids": fact.get("solids"), "faces": fact.get("faces"),
           "faces_in_no_solid": fact.get("loose_faces"), "share_of_surface_area": _pct(fact.get("area_share") or 0),
           "what_that_means": ("a solid mesh fills only the solids; the faces in no solid are loose surfaces a solid "
                               "mesh cannot fill, so they are left out of it - say so plainly and never promise to "
                               "mesh, refine or keep anything on them"),
           "way_out": WAY_OUT}
    if fact.get("thinnest_left_out"):
        out["thinnest_wall_on_a_loose_surface"] = fact["thinnest_left_out"]
    if fact.get("hot_spots_left_out"):
        out["hot_spots_on_loose_surfaces"] = fact["hot_spots_left_out"]
    return out


# ------------------------------------------------- LOOSE-3: the plan card and the chat say it on every route ----
#: LOOSE-3 (dev, 11 Dec, the yacht as external CFD, 20,437 of 20,641 faces in no solid): the plan card said "Input:
#: Solid body" and "Hex core can mesh this part for External CFD". A wrapped mesh is never silent: on a model that is
#: mostly loose surfaces (the check's LOOSE-2 count) the card's Input row says so, and for flow around it the Checked
#: line says how it will be meshed - the same words in the chat's facts.
RULE_CARD = "LOOSE-3"
#: the share of faces in no solid past which the model is "loose surfaces" (geometry_check.MOSTLY_LOOSE, the File row)
MOSTLY_LOOSE = 0.5
#: the check's LOOSE-2 count on its facts (geometry_check.LOOSE_FACES_KEY)
COUNT_KEY = "loose_faces"
HEX_CORE = "bodyfit"


def mostly_loose(facts: Mapping | None) -> dict | None:
    """The check's LOOSE-2 count ({"faces", "loose", "solids"}) when most of the model's faces are in no solid, else
    None. Pure."""
    got = (facts or {}).get(COUNT_KEY) if isinstance(facts, Mapping) else None
    if not isinstance(got, Mapping):
        return None
    try:
        faces, loose = int(got.get("faces") or 0), int(got.get("loose") or 0)
    except (TypeError, ValueError):
        return None
    if faces <= 0 or loose / faces <= MOSTLY_LOOSE:
        return None
    return {"faces": faces, "loose": loose, "solids": int(got.get("solids") or 0)}


def input_words(count: Mapping) -> str:
    """The card's Input row: 'Loose surfaces (20,437 of 20,641 faces are in no solid)'."""
    return f"Loose surfaces ({int(count['loose']):,} of {int(count['faces']):,} faces are in no solid)"


def meshed_words(engine: str) -> str:
    """How a model of loose surfaces is meshed for flow around it, in plain words, by the engine the plan names
    (engines/bodyfit: the CAD wall stops "not closed" and the wrap runs, engines/bodyfit/wrapped_run.wanted; the other
    flow engines mesh the surfaces as drawn). Pure."""
    from meshpipeline.engines.registry import engine_label
    name = engine_label(str(engine or ""), start=True) if engine else "The mesher"
    if str(engine) == HEX_CORE:
        return (f"{name} wraps the loose surfaces into one closed wall first, then meshes the flow around that "
                "wall")
    return f"{name} meshes the flow around the loose surfaces as drawn; gaps between them can stop it"


def chat_count_fact(facts: Mapping | None) -> dict | None:
    """LOOSE-3 for the chat's writers: what the model is, and how it is meshed for flow around it with hex core or
    with another flow engine - the card's own words. None unless most of the model is loose surfaces."""
    count = mostly_loose(facts)
    if not count:
        return None
    return {"rule": RULE_CARD, "the_model_is": input_words(count),
            "how_it_is_meshed_for_flow_around_it": {"with hex core": meshed_words(HEX_CORE),
                                                    "with snappyHexMesh or cfMesh": meshed_words("snappy")},
            "say": "a wrapped mesh is never silent: say the surfaces are wrapped when the engine wraps them"}


__all__ = ["COUNT_KEY", "HEX_CORE", "KEY", "MOSTLY_LOOSE", "RULE", "RULE_CARD", "WAY_OUT", "chat_count_fact", "chat_fact",
           "input_words", "meshed_words", "mostly_loose", "of_facts"]
