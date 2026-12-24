# Responsibility: WHAT THE CHAT IS TOLD OF THE PLAN'S THINNEST WALL, as plain data (text moved out of
#   application/mesh_lookup.py, which imports it back): the plan's thinnest wall (CHAT-F3) and a wall the size the user
#   typed holds (PLAN-fea-45), that wall while the plan with the notes is worked out (CHAT-N5), one plan zone in the
#   chat's words, and the decisions mesh_lookup's reads make over what they read: the plan kept with the notes, the
#   check's own full plan, the notes' state, the walls the costed notes hold.
# Boundaries: pure - the plans and the stored reading are handed in; no store, no session, no model.
# Collaborates with: application/mesh_lookup.py (the reads: notes_plan, kept_plan, notes_state, costed_held_walls; the
#   lookups), engines/fea_plan.py (held_walls and its words), agents/intake/reply_writer.py (the chat's thinnest wall),
#   rust/mesh-plan-reads-rs (the port).
"""The plan's thinnest wall and the plan reads' decisions (moved out of mesh_lookup.py, text unchanged)."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def _zone_size(z: Mapping) -> float | None:
    try:
        return float(z["size_m"]) * 1e3 if z.get("size_m") else None
    except (TypeError, ValueError):
        return None


#: the notes' state for the plan (notes_state)
NOTES_NONE, NOTES_CURRENT, NOTES_PENDING, NOTES_UNREAD, NOTES_NOT_COSTED, NOTES_UNKNOWN = (
    "none", "current", "pending", "unread", "not_costed", "unknown")
#: CHAT-N8: words typed before the plan was made (before the part check is confirmed) that ask something of the mesh
#: - not taken into any plan yet: they are taken when the check is confirmed
NOTES_TYPED = "typed"
PLAN_PENDING = ("the plan with the user's notes (the sizes they typed) is still being worked out, so no planned size is "
                "held for this place yet: say that plainly - it shows on the plan card in a moment, and they can ask "
                "again - and never give the part check's earlier sizes (made before their notes) as the plan, nor the "
                "size they typed as the size at this place (the plan goes finer where a hole, a curve or a thin wall "
                "needs it to build valid, so the size here is not known until it is worked out)")

#: the plan's own numbers on the thinnest wall (planned_thinnest_wall) - not said while the plan is worked out
_WALL_PLAN_KEYS = ("planned_size_mm", "planned_through_wall", "needed", "held_by_your_size", "rules_size_mm", "warning")


def wall_while_pending(wall: Mapping | None) -> dict:
    """CHAT-N5: the thinnest wall while the plan with the notes is worked out: where it is and how thick (the part's
    own measure, true whatever the plan) - the plan's numbers on it dropped, and said as not held yet. Pure."""
    if not isinstance(wall, Mapping):
        return {}
    if not any(k in wall for k in _WALL_PLAN_KEYS):
        return dict(wall)
    out = {k: v for k, v in wall.items() if k not in _WALL_PLAN_KEYS and k != "what_this_is"}
    return {**out, "planned": PLAN_PENDING}


def _zone_row(z: Mapping) -> dict:
    """One plan zone in the chat's words: kind, faces, planned size and, for a wall or a round place, the count the
    plan gives it there."""
    from meshpipeline.engines import fea_plan as FR
    row: dict[str, Any] = {"kind": str(z.get("kind") or ""), "faces": [str(f) for f in z.get("faces") or ()][:6]}
    size = _zone_size(z)
    if size:
        row["planned_size_mm"] = round(size, 4)
    if z.get("thickness_m"):
        t = float(z["thickness_m"]) * 1e3
        row["wall_mm"] = round(t, 4)
        if size:
            row["planned_through_wall"] = round(t / size, 2)
            row["needed"] = float(z.get("wall_elements") or FR.WALL_ELEMENTS)
    if z.get("radius_m"):
        r = float(z["radius_m"]) * 1e3
        row["radius_mm"] = round(r, 4)
        if size:
            row["planned_per_quarter_turn"] = round(FR.QUARTER * r / size, 2)
            row["needed_per_quarter"] = float(z.get("per_quarter") or FR.HOT_SPOT_PER_QUARTER)
    if isinstance(z.get("at_m"), (list, tuple)) and len(z["at_m"]) == 3:
        row["at_mm"] = [round(float(v) * 1e3, 2) for v in z["at_m"]]
    if z.get("rule"):
        row["rule"] = str(z["rule"])
    if z.get("why"):
        row["why"] = str(z["why"])[:200]
    return row


#: CHAT-F3: how the plan's thinnest wall is told at the plan step
PLAN_WALL_NOTE = ("the thinnest wall the plan holds, from the check's own measure of the part at that spot (rays across "
                  "the wall there - finer than the part panel's wall rays): its face, its thickness and the planned "
                  "count through it. Say this place when asked about the thinnest wall, as planned, never as built")

#: PLAN-fea-45: how a wall the user's typed size holds is told at the plan step
PLAN_WALL_HELD_NOTE = ("the size the user typed holds on this wall too (it is the user's size, not the rules' "
                       "size): the elements there are that size, so fewer than the rules' 2 go through it. Say it as a warning before the run, with the way "
                       "to get the finer size there; never say the rules' finer size as what will be built")


def planned_thinnest_wall(plan: Mapping | None, held: Mapping | None = None) -> dict:
    """CHAT-F3 (dev, 11 Dec, exercise_jion at 2 mm): the plan step said "the 2 mm thinnest wall would have about 1
    element" - the part panel's wall rays (2 mm) - while the plan holds a 1.68 mm thin spot on Face_7. The plan's
    thinnest wall (wall, thin spot or taper zone, by thickness): {"mm", "where", "face", "at_mm", "planned_size_mm",
    "planned_through_wall", "needed", "what_this_is"}; {} when the plan holds none.
    PLAN-fea-45 (dev, 12 Dec: "2 mm on the whole part" - the chat said 0.7603 mm and 2 through at Face_7, the mesh was
    built at 2 mm): a wall the user's typed size holds coarser - marked so in the plan (`crossed`, engines/fea_plan.
    user_sized), or `held` (fea_plan.held_walls of the plan the notes were costed with) when this plan was made
    before the notes - is said at the size held and the count it gives, with "held_by_your_size", "rules_size_mm" and
    the warning. Pure."""
    try:
        zones = [z for z in (plan or {}).get("zones") or () if isinstance(z, Mapping)
                 and str(z.get("kind") or "") in ("wall", "wall_spot", "taper") and z.get("thickness_m")]
        if not zones:
            return {}
        z = min(zones, key=lambda q: float(q["thickness_m"]))
        row = _zone_row(z)
        faces = row.get("faces") or []
        what = {"wall_spot": "a thin spot on ", "taper": "a band of "}.get(str(z.get("kind")), "the wall under ")
        out = {"mm": row.get("wall_mm"), "where": what + (" and ".join(faces[:2]) or "the part"),
               **({"face": faces[0]} if faces else {}),
               **{k: row[k] for k in ("at_mm", "planned_size_mm", "planned_through_wall", "needed") if k in row},
               "what_this_is": PLAN_WALL_NOTE}
        from meshpipeline.engines import fea_plan as FR
        mine = FR.held_walls([z])
        if mine is not None:
            mine["walls"] = int((FR.held_walls(zones) or mine)["walls"])     # every wall held, said with it
        if mine is None and isinstance(held, Mapping) and held.get("size_mm") and not (plan or {}).get("with_your_notes"):
            # a plan made before the notes: the size the notes hold the walls at, from the plan they were costed with
            size = float(held["size_mm"])
            if row.get("planned_size_mm") and float(row["planned_size_mm"]) < size * (1 - 1e-6) and row.get("wall_mm"):
                t = float(row["wall_mm"])
                mine = {**dict(held), "thickness_mm": t, "size_mm": size, "through": round(t / size, 2),
                        "rules_size_mm": row["planned_size_mm"], **({"faces": faces[:4]} if faces else {})}
        if mine:
            out.update(planned_size_mm=round(float(mine["size_mm"]), 4),
                       planned_through_wall=round(float(mine["through"]), 2), held_by_your_size=True,
                       needed=float(FR.WALL_ELEMENTS),          # (the rule's count; the held one is planned_through_wall)
                       **({"rules_size_mm": round(float(mine["rules_size_mm"]), 4)} if mine.get("rules_size_mm") else {}),
                       warning=FR.held_walls_words(mine), what_this_is=f"{PLAN_WALL_NOTE}. {PLAN_WALL_HELD_NOTE}")
        return out
    except Exception:  # noqa: BLE001 - no place said
        return {}


def notes_plan_of(got: Any, reading: Mapping) -> dict:
    """CHAT-F4: mesh_lookup.notes_plan over what it read - the plan kept with the notes (`got`, as json.loads read it)
    and the latest reading of the notes (`reading`, {} with none): the plan marked `with_your_notes` when it is kept
    for that reading and the reading is costed; {} otherwise. Pure (where it raises, notes_plan says {})."""
    if (not isinstance(got, dict) or not got.get("zones") or reading.get("status") != "done"
            or not reading.get("cost") or float(got.get("at") or 0) < float(reading.get("at") or 0)):
        return {}
    return {**got, "with_your_notes": True}


def full_plan_of(got: Mapping | None) -> dict:
    """mesh_lookup.kept_plan over the check's kept plans (application/fea_check._kept_plans, `got`): the full plan,
    made before the notes; {} when none is kept. Pure (where it raises, kept_plan says {})."""
    from meshpipeline.application import fea_check as FC
    if not got:
        return {}
    plan = got.get(FC.PLAN_FULL) or {}
    return dict(plan) if isinstance(plan, Mapping) else {}


def reading_state(stored: Mapping) -> str:
    """CHAT-N5: mesh_lookup.notes_state over the latest reading of the notes (`stored`, {} with none, past the reading's
    key): NOTES_PENDING (being read, or its cost pending), NOTES_UNREAD (no reading done), NOTES_CURRENT (costed); ""
    for a reading done with no cost and none pending - notes_state then asks whether it waits for the part's sizing.
    Pure."""
    status = str(stored.get("status") or "")
    if status == "reading":
        return NOTES_PENDING
    if status != "done":
        return NOTES_UNREAD
    if stored.get("cost"):
        return NOTES_CURRENT
    return NOTES_PENDING if stored.get("cost_pending") else ""


def held_of(reading: Mapping) -> dict | None:
    """PLAN-fea-45: mesh_lookup.costed_held_walls over the latest reading of the notes (`reading`, {} with none): the
    walls its costed plan holds under 2 through (the plan facts' own `thin_walls_held`); None with none. Pure (where it
    raises, costed_held_walls says None)."""
    plan = ((reading.get("cost") or {}).get("after") or {}).get("plan") or {}
    got = plan.get("thin_walls_held")
    return dict(got) if isinstance(got, Mapping) and got.get("size_mm") else None


__all__ = ["NOTES_CURRENT", "NOTES_NONE", "NOTES_NOT_COSTED", "NOTES_PENDING", "NOTES_TYPED", "NOTES_UNKNOWN",
           "NOTES_UNREAD", "PLAN_PENDING", "PLAN_WALL_HELD_NOTE", "PLAN_WALL_NOTE", "full_plan_of", "held_of",
           "notes_plan_of", "planned_thinnest_wall", "reading_state", "wall_while_pending"]
