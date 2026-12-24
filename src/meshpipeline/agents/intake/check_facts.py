# Responsibility: WHAT ELSE THE STORED CHECK SAYS OF THE PART FOR A REPLY, as plain data (text moved out of
#   agents/intake/reply_writer.py, which imports it back): the stress raisers it found, the plan's own thinnest wall
#   when it is thinner than the panel's (or the wall while the plan with the notes is worked out), a file with no
#   closed solid (SURF-20), surfaces in no solid (LOOSE-1), a model mostly of loose surfaces (LOOSE-3), the edges and
#   loose faces the Health view counts, whether the CAD was found clean and the check's own one-line reading.
# Boundaries: pure - the stored check, the facts so far and the plan's thinnest wall are handed in; no store, no
#   session, no model.
# Collaborates with: agents/intake/reply_writer.py (_check_facts: the reads), agents/intake/part_facts.py (the first
#   facts), application/fea_check.py, application/surface_chat.py, application/loose_chat.py and cad/edge_health.py
#   (the words), rust/check-facts-rs (the port).
"""The stored check's other facts a reply is told (moved out of reply_writer.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def raisers_of(check: Mapping, so_far: Mapping) -> dict:
    """reply_writer._check_facts' facts so far (`so_far`), with the stress raisers the check's FEA measurement found.
    Pure (where it raises, _check_facts says {})."""
    out = dict(so_far)
    from meshpipeline.cad.fea_measure import FACT_KEY
    rec = (check.get("facts") or {}).get(FACT_KEY)
    if isinstance(rec, Mapping):
        counts = {str(k): int(v) for k, v in (rec.get("counts") or {}).items() if v}
        if counts:
            from meshpipeline.application.fea_check import hot_spot_words
            out["stress_raisers_found"] = hot_spot_words(counts)
    return out


def file_facts(check: Mapping, so_far: Mapping, planned: Mapping) -> dict:
    """reply_writer._check_facts' facts so far (`so_far`), with the plan's own thinnest wall (`planned`:
    mesh_lookup.planned_thinnest_wall, or the wall while the notes are worked out) and what the check read of the
    file. Pure (where it raises, _check_facts says {})."""
    out: dict[str, Any] = dict(so_far)
    rays = out.get("thinnest_wall") or {}
    if planned.get("mm") and (not rays.get("mm") or float(planned["mm"]) < float(rays["mm"]) - 0.005):
        if rays:
            out["wall_rays_thinnest"] = rays
        out["thinnest_wall"] = planned
    # SURF-20: A FILE WITH NO CLOSED SOLID - the check's own reading (the part panel's "No closed solid" line):
    # its FEA mesh can only be a shell, and that is still an FEA mesh (dev, 11 Dec, sample_hard_top.3dm)
    from meshpipeline.application import surface_check
    from meshpipeline.application.fea_check import check_live
    file_fact = surface_check.chat_fact(check.get("facts") or {}, live=check_live(check))
    if file_fact:
        out["the_file"] = file_fact
    # LOOSE-1: solids with surfaces in no solid beside them - what a solid mesh leaves out, by share of the area
    from meshpipeline.application import loose_surface
    loose = loose_surface.chat_fact(check.get("facts") or {})
    if loose:
        out["surfaces_in_no_solid"] = loose
    # LOOSE-3: a model that is mostly loose surfaces - what it is and how it is meshed, the plan card's words
    mostly = loose_surface.chat_count_fact(check.get("facts") or {})
    if mostly:
        out["mostly_loose_surfaces"] = mostly
    # VIEW-1: the part's edges and loose faces, counted as the stage's Health view shows them
    from meshpipeline.cad import edge_health
    edges = edge_health.words((check.get("facts") or {}).get(edge_health.FACT_KEY))
    if edges:
        out["edges_and_loose_faces"] = edges
    prop = check.get("proposal") or {}
    if "defect_code" in prop:
        out["cad_clean"] = not prop.get("defect_code")
    said = prop.get("understanding")
    if isinstance(said, str) and 0 < len(said) <= 300:
        out["check_reads_it_as"] = said
    return out


__all__ = ["file_facts", "raisers_of"]
