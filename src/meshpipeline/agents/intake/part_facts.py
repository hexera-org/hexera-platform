# Responsibility: THE PART'S FACTS FOR A REPLY, as plain data (text moved out of agents/intake/reply_writer.py, which
#   imports it back): each body's size, typical wall, thin axis, holes and bores trimmed for a reply; the reply's part
#   facts put together from the model's facts, what else the check measured and the look at the part; and what the
#   stored check measured of the shape - its features by kind and the panel's thinnest wall with its face.
# Boundaries: pure - the model's facts, the stored check, its parts table and the look are handed in; no store, no
#   session, no model.
# Collaborates with: agents/intake/reply_writer.py (part_facts, _check_facts: the reads), agents/intake/check_facts.py
#   (the rest of the check's facts), agents/intake/reply_note.py (face_words), rust/part-facts-rs (the port).
"""The part facts a reply is told (moved out of reply_writer.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from meshpipeline.agents.intake.reply_note import face_words


def fact_bodies(got: Mapping) -> list[dict]:
    """reply_writer.part_facts' bodies: what the geometry check measured of each of the model's first six bodies
    (`got`: model_spec._facts), trimmed for a reply - its size, typical wall, thin axis, holes and bores. Pure."""
    bodies = []
    for b in list(got.get("bodies") or ())[:6]:
        if not isinstance(b, Mapping):
            continue
        row: dict[str, Any] = {"name": str(b.get("name") or b.get("id") or "")}
        if b.get("size_mm"):
            row["size_mm"] = [round(float(v), 2) for v in b["size_mm"] if isinstance(v, (int, float))]
        if b.get("thickness_mm"):
            try:
                wall = round(float(b["thickness_mm"]), 3)
                # (with no wall measured the check gives the box's smallest side: that is no wall)
                if not row.get("size_mm") or wall < 0.999 * min(row["size_mm"]):
                    row["typical_wall_mm"] = wall
            except (TypeError, ValueError):
                pass
        if b.get("thin_axis"):
            row["thin_along"] = b["thin_axis"]
        holes = [{"diameter_mm": h.get("diameter_mm"), "count": h.get("count")}
                 for h in b.get("holes") or () if isinstance(h, Mapping) and h.get("diameter_mm")]
        if holes:
            row["holes"] = holes[:8]
        if b.get("bore_diameters_mm"):
            row["bores_mm"] = list(b["bore_diameters_mm"])[:8]
        bodies.append(row)
    return bodies


def part_facts_from(got: Mapping, bodies: list[dict], extra: Mapping, seen: Mapping | None) -> dict:
    """reply_writer.part_facts put together: the bodies (`fact_bodies` of `got`), what else the check measured
    (`extra`: reply_writer._check_facts) and the look at the part (`seen`: reply_writer.part_seen_of). Pure."""
    if not bodies:
        # a file of surfaces has no body: what the check read of the file still reaches the chat (SURF-20)
        bare = {k: extra[k] for k in ("the_file", "mostly_loose_surfaces", "edges_and_loose_faces") if extra.get(k)}
        return {**({"seen": seen} if seen else {}), **bare}
    out: dict[str, Any] = {"bodies": bodies, "body_count": len(got.get("bodies") or ())}
    if any("typical_wall_mm" in b for b in bodies):
        # CHAT-llm12: a body's typical wall is the middle of its walls, not its thinnest (the thinnest is
        # `thinnest_wall`, measured face by face)
        out["typical_wall_is"] = "the body's typical (middle) wall thickness - not its thinnest"
    if seen:
        out["seen"] = seen
    return {**out, **extra}


def measured_facts(check: Mapping, seen: Mapping | None) -> dict:
    """reply_writer._check_facts' first facts: the stored check's features by kind with their names (`seen`: its
    parts table, part_matches.parts_seen) and the panel's thinnest wall with its face. Pure (where it raises,
    _check_facts says {})."""
    out: dict[str, Any] = {}
    kinds: dict[str, int] = {}
    names: list[str] = []
    for r in (seen or {}).get("table") or ():
        if isinstance(r, Mapping) and r.get("feature"):
            k = str(r.get("kind") or "feature")
            kinds[k] = kinds.get(k, 0) + int(r.get("count") or 1)
            if r.get("name") and len(names) < 12:
                names.append(str(r["name"]))
    if kinds:
        out["features_by_kind"] = kinds
        out["feature_names"] = names
    # CHAT-llm12: THE THINNEST WALL, AS THE PART PANEL SHOWS IT (cad/fea_measure: rays along the inward normal
    # from every face) - its value and its face; the bodies' typical walls are labelled typical, never smallest
    from meshpipeline.cad.fea_measure import FACT_KEY
    rec = (check.get("facts") or {}).get(FACT_KEY)
    if isinstance(rec, Mapping):
        got_t = rec.get("thickness")
        thick: Mapping = got_t if isinstance(got_t, Mapping) else {}
        if thick.get("min_mm") is not None:
            out["thinnest_wall"] = {"mm": round(float(thick["min_mm"]), 2),
                                    **({"where": face_words(str(thick["face"]))} if thick.get("face") else {}),
                                    "measured": "the part check's wall measurement, as the part panel shows it"}
    return out


__all__ = ["fact_bodies", "measured_facts", "part_facts_from"]
