# Responsibility: ONE LOOKUP AT THE PLAN STEP, as plain data (look_up_mesh before a run): what the plan for the next run
#   puts at the faces picked (`planned_at`) or at a place asked for (`planned_look`: faces, a body, a point placed by the
#   part's face map, a kind of place, or the overview), its basis (with the user's notes or before them), and the one
#   line a face's size is said in (`line`, `why_words`). Text moved unchanged out of application/mesh_lookup.py and
#   application/plan_sizes.py, which import these names back.
# Boundaries: pure - the plan, the card's rows and the part's names are handed in; the face map is read by the caller
#   (`planned_look_at` takes the face at the point already read).
# Collaborates with: application/mesh_lookup.py (plan_step_look, at_plan_step), application/plan_sizes.py (the Sizes
#   view), application/mesh_plan_reads.py (one plan zone in the chat's words), rust/plan-look-rs (the port).
"""One lookup at the plan step (moved out of mesh_lookup.py and plan_sizes.py, text unchanged)."""
from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Any

from meshpipeline.application.mesh_plan_reads import _zone_row, _zone_size

#: picks looked up at most per turn, and places listed in an overview
MAX_PICKS = 12
OVERVIEW_N = 3

PLANNED_NOTE = ("the run has not made the mesh yet: these are the PLANNED sizes for the picked faces - say them as "
                "planned, never as built. planned_size_mm is THE size at that face - say this one size, with its "
                "reason in a few words (set_by); other_zones_here only counts the coarser zones that also reach the "
                "face and do not set its size - name them only when the user asks what else sizes it; plan_made says "
                "whether the plan holds the user's notes; a requirement of theirs on that face "
                "(your_requirements_here) is what the run will use there when its status is applied")


def pick_ids(picks: Iterable[Any] | None) -> list[str]:
    """The ids of the picks a message carries ({"id", "label"} chips or bare ids), in order, once each."""
    out: list[str] = []
    for p in picks or ():
        pid = str(p.get("id") or "") if isinstance(p, Mapping) else str(p or "")
        if pid and pid not in out:
            out.append(pid)
    return out[:MAX_PICKS]


def _label(picks: Iterable[Any] | None) -> dict[str, str]:
    return {str(p.get("id")): str(p.get("label") or "") for p in picks or ()
            if isinstance(p, Mapping) and p.get("id") and p.get("label")}


def picked_named(picks: Iterable[Any] | None) -> list[dict]:
    """The picks a message carries as [{"face", "label"?}] - which place was picked, said when no numbers are held."""
    labels = _label(picks)
    return [{"face": pid, **({"label": labels[pid]} if labels.get(pid) else {})} for pid in pick_ids(picks)]


def planned_at(plan: Mapping | None, picks: Iterable[Any] | None, rows: Iterable[Mapping] = (), *,
               all_zones: bool = False) -> dict:
    """Before a run: per picked face, what the plan for the next run puts there - ONE size, the one the mesh will have
    (the finest zone reaching the face, else the base size), and what sets it (CHAT-N5: "0.4418 mm ... Other planned
    sizing checks there are: Hole curvature 0.589 mm, Junction 0.9159 mm, Section 1.0723 mm, Wall 3.2167 mm" - every
    zone said for a one-size question); the other zones reaching it are listed only with `all_zones` (asked for) -
    and the card's rows naming that face (the user's requirement, its status). {} with no pick."""
    ids = pick_ids(picks)
    if not ids:
        return {}
    labels = _label(picks)
    plan = plan if isinstance(plan, Mapping) else {}
    base = float(plan["base_size_m"]) * 1e3 if plan.get("base_size_m") else None
    zones = [z for z in plan.get("zones") or () if isinstance(z, Mapping)]
    req = [r for r in rows or () if isinstance(r, Mapping)]
    out: dict[str, Any] = {}
    for pid in ids:
        here = [z for z in zones if pid in [str(f) for f in z.get("faces") or ()]
                or any(str(f).startswith(pid + "_") for f in z.get("faces") or ())]
        here.sort(key=lambda z: _zone_size(z) or float("inf"))
        sized = [s for s in (_zone_size(z) for z in here) if s]
        row: dict[str, Any] = {**({"label": labels[pid]} if pid in labels else {})}
        if here:
            # CHAT-F4: the zones reaching the face, finest first - the FIRST is the one the mesher holds there;
            # CHAT-N5: that one is said (its count through a wall or round it too); the rest only when asked
            first = _zone_row(here[0])
            row["set_by"] = {k: first[k] for k in ("kind", "rule", "why", "wall_mm", "planned_through_wall", "radius_mm",
                                                   "planned_per_quarter_turn") if k in first}
            if all_zones:
                row["plan_zones"] = [{"kind": str(z.get("kind") or ""),
                                      **({"size_mm": round(s, 4)} if (s := _zone_size(z)) else {}),
                                      **({"rule": str(z["rule"])} if z.get("rule") else {}),
                                      **({"why": str(z["why"])[:200]} if z.get("why") else {})} for z in here[:6]]
            elif len(here) > 1:
                row["other_zones_here"] = len(here) - 1
        if sized:
            row["planned_size_mm"] = round(min(sized), 4)
            row["planned_size_is"] = (f"the size at this face: the finest zone reaching it ({here[0].get('kind')}) - "
                                      "the mesher holds the finest size over a face; the coarser zones listed "
                                      "do not apply on it")
        elif base:
            row["planned_size_mm"] = round(base, 4)
            row["planned_from"] = "the plan's overall size (no zone of the plan is on this face)"
        if row.get("planned_size_mm"):
            # CHAT-N8: the size and why, in the size map's own words for this face (application/plan_sizes.line) - the
            # chat, the Sizes view and the card say one size and one reason
            from meshpipeline.application import plan_sizes
            row["size_and_why"] = plan_sizes.line(row["planned_size_mm"], here[0] if sized else None, plan)
        mine = [r for r in req if pid in [str(i) for i in ((r.get("target") or {}).get("ids") or ())]]
        if mine:
            row["your_requirements_here"] = [{k: r[k] for k in ("what", "status", "why") if r.get(k)} for r in mine[:4]]
        if len(row) > (1 if pid in labels else 0):
            out[pid] = row
    if not out:
        return {}
    return {"what_this_is": PLANNED_NOTE, "faces": out, **_plan_basis(plan)}


#: CHAT-F4: what the plan's sizes were made with, said beside them
WITH_NOTES = ("this plan is the one the run would make with the user's notes as they stand (their sizes applied: "
              "every size held to the size they typed for the whole part, a curve or a hole finer only where it must "
              "be to build valid)")
BEFORE_NOTES = ("this plan is the check's own sizing, made BEFORE the user's notes were costed: a size they typed for "
                "the whole part is not in these numbers yet - the run holds every size to it (a curve or a hole finer "
                "only where it must be to build valid); say the planned sizes as the check's, and that their size "
                "will hold them")

#: CHAT-N5: the check's plan when the user typed nothing for it to hold
NO_NOTES = "this plan is the part check's own: the user has typed nothing that changes its sizes"


def _plan_basis(plan: Mapping) -> dict:
    """CHAT-F4: the plan's basis for the words - with the notes (and their whole-part size), or before them. Pure."""
    if plan.get("no_notes"):
        return {"plan_made": NO_NOTES}
    if plan.get("with_your_notes"):
        whole = plan.get("whole_mm")
        return {"plan_made": WITH_NOTES,
                **({"your_whole_part_size_mm": whole} if isinstance(whole, (list, tuple)) and whole else {})}
    return {"plan_made": BEFORE_NOTES}


#: CHAT-llm13: what a lookup at the plan step is told (before any run: the plan's own numbers, never measured ones)
PLANNED_LOOK_NOTE = ("the run has not made the mesh yet: these are the PLANNED numbers at that place, from the check's "
                     "plan for the next run - say them as planned, never as built. planned_size_mm: the element size "
                     "planned there; planned_through_wall: the wall's thickness over that size (the plan's rule asks "
                     "at least `needed`); planned_per_quarter_turn: a round place's radius over that size, a quarter "
                     "of the way round")
#: said when the plan holds nothing for the place asked
NO_PLAN = ("no plan is held for this part yet (the part check has not sized it): there are no planned numbers to look up "
           "- say so")


def _kind_word(kind: str) -> str:
    kind = str(kind or "").strip().lower().replace(" ", "_").rstrip("s")
    return {"thin_wall": "wall", "thin_spot": "wall_spot", "spot": "wall_spot", "band": "taper", "hole_wall": "hole",
            "flange": "part", "thinnest_wall": "wall"}.get(kind, kind)


def planned_look(plan: Mapping | None, where: Mapping | None, *, rows: Iterable[Mapping] = (),
                 names: Mapping[str, str] | None = None, face_at_mm: Any = None) -> dict:
    """ONE LOOKUP AT THE PLAN STEP (look_up_mesh before a run): the same places as `look` - faces or a body (its id or
    the name the user sees, `names` {id: name}), a point in mm (`face_at_mm(point) -> face id or None`, the part's
    face map), a kind of place, or nothing (the thinnest planned walls and the tightest round places) - answered
    from the check's plan for the next run. Pure but for `face_at_mm`; never raises."""
    try:
        w = dict(where or {})
        if not isinstance(plan, Mapping) or not plan:
            return {"not_held": NO_PLAN}
        n = max(1, min(int(w.get("n") or OVERVIEW_N), 12))
        zones = [z for z in plan.get("zones") or () if isinstance(z, Mapping)]
        base = float(plan["base_size_m"]) * 1e3 if plan.get("base_size_m") else None
        out: dict[str, Any] = {"what_this_is": PLANNED_LOOK_NOTE, **_plan_basis(plan)}
        if base:
            out["planned_base_size_mm"] = round(base, 4)
        ids = [str(f).strip().replace(" ", "_") for f in (w.get("faces") or ()) if str(f).strip()]
        body = str(w.get("body") or "").strip()
        if body:
            by_name = {str(v).casefold(): k for k, v in (names or {}).items()}
            ids.append(by_name.get(body.casefold(), body.replace(" ", "_")))
        if w.get("point_mm") and face_at_mm is not None:
            hit = face_at_mm([float(v) for v in list(w["point_mm"])[:3]])
            out["at_point"] = ({"face": hit} if hit else
                               {"not_held": "no face of the part is at that point"})
            if hit:
                ids.append(str(hit))
        if ids:
            got = planned_at(plan, [{"id": i} for i in ids], rows, all_zones=bool(w.get("all_zones")))
            out["at_faces"] = got.get("faces") if got else {
                "not_held": "the plan names none of these faces or bodies: " + ", ".join(ids[:6])}
            mine = [z for z in zones if any(str(f) in ids or any(str(f).startswith(i + "_") for i in ids)
                                            for f in z.get("faces") or ())]
            # CHAT-N5: the governing zone's count is on the face's own row (set_by); every zone's only when asked
            counted = [_zone_row(z) for z in mine if (z.get("thickness_m") or z.get("radius_m"))
                       and w.get("all_zones")]
            if counted:
                out["counts_there"] = counted[:n]
        if w.get("kind"):
            kind = _kind_word(str(w["kind"]))
            mine = [_zone_row(z) for z in zones if str(z.get("kind") or "") == kind]
            if kind == "wall":
                mine += [_zone_row(z) for z in zones if str(z.get("kind") or "") in ("wall_spot", "taper")]
            if kind in ("wall", "wall_spot", "taper"):
                # CHAT-F3: a wall is asked for as "the thinnest": by its thickness first (every thin spot is planned at
                # the same 2 through it, so the count alone put the 1.68 mm spot behind 2 mm walls)
                mine.sort(key=lambda r: (r.get("wall_mm") is None, r.get("wall_mm") or 0.0,
                                         r.get("planned_through_wall") or 0.0))
            else:
                mine.sort(key=lambda r: (r.get("planned_per_quarter_turn") is None,
                                         r.get("planned_per_quarter_turn") or 0.0, r.get("planned_size_mm") or 0.0))
            out["by_kind"] = ({"kind": kind, "places": mine[:n], "how_many": len(mine)} if mine else
                              {"not_held": f"the plan made no {w['kind']} of place on this part"})
        if not ids and not w.get("kind") and not w.get("point_mm"):
            walls = sorted((_zone_row(z) for z in zones if z.get("thickness_m")),
                           key=lambda r: (r.get("wall_mm") or 0.0, r.get("planned_through_wall") or 0.0))
            rounds = sorted((_zone_row(z) for z in zones if z.get("radius_m")),
                            key=lambda r: r.get("planned_per_quarter_turn") or 0.0)
            sizes = sorted(s for s in (_zone_size(z) for z in zones) if s)
            out["overview"] = {**({"thinnest_walls": walls[:n]} if walls else {}),
                               **({"tightest_round_places": rounds[:n]} if rounds else {}),
                               **({"finest_planned_size_mm": round(sizes[0], 4)} if sizes else {})}
        return out
    except Exception as exc:  # noqa: BLE001 - a lookup that fails is said, never a guess
        return {"not_held": f"the lookup failed ({type(exc).__name__})"}


def length(v_mm: float) -> str:
    """A length in the stage's words, as a token the stage says in the unit and rounding of the panel's own lengths
    ("{mm:4.5}" -> "4.5 mm", "0.177 in": apps/console/public/static/js/render/fea_form.lengthsIn). One reading, rounded once, on the screen:
    the server never picks the unit the words are said in. Pure."""
    v = float(v_mm)
    return "{mm:%s}" % (f"{v:.6g}" if math.isfinite(v) and v > 0 else "0")


def _typed(plan: Mapping) -> str:
    """The size the user typed for the whole part, held by the plan with their notes ("5 mm", "2-5 mm"), or ""."""
    whole = plan.get("whole_mm") if plan.get("with_your_notes") else None
    if not isinstance(whole, (list, tuple)) or len(whole) != 2:
        return ""
    try:
        lo, hi = float(whole[0]), float(whole[1])
    except (TypeError, ValueError):
        return ""
    return length(lo) if abs(hi - lo) <= 1e-9 * max(hi, 1.0) else f"{length(lo)} to {length(hi)}"


def plain_lengths(text: str) -> str:
    """The words with their length tokens said in mm ("{mm:4.5} hole" -> "4.5 mm hole"), for a reader with no stage
    unit (the chat's facts). Pure."""
    import re

    return re.sub(r"\{mm:([-+0-9.eE]+)\}", lambda m: f"{_mm(float(m.group(1)))} mm", str(text or ""))


def _mm(v: float) -> str:
    """A length in mm as the chat has always been told it: three significant figures, no trailing zeros ("1.18",
    "12", "0.05", "1234"). Pure."""
    v = float(v)
    if v <= 0 or not math.isfinite(v):
        return "0"
    digits = max(0, 2 - int(math.floor(math.log10(v))))
    return f"{round(v, digits):.{digits}f}".rstrip("0").rstrip(".")


def _moved_by_the_user(zone: Mapping) -> bool:
    """A zone a size of the user's changed (engines/fea_plan: `user` with the rules' own size kept beside it) - one
    their range left as the rules sized it is still the rules'. Pure."""
    try:
        size, rule = float(zone.get("size_m") or 0.0), float(zone.get("rule_size_m") or 0.0)
    except (TypeError, ValueError):
        return False
    return bool(zone.get("user")) and rule > 0 and abs(rule - size) > 1e-9 * max(size, rule)


def _in_typed(zone: Mapping, plan: Mapping) -> bool:
    whole: Any = plan.get("whole_mm")             # (anything else than two numbers: the except below)
    try:
        return float(whole[0]) - 1e-6 <= float(zone["size_m"]) * 1e3 <= float(whole[1]) + 1e-6
    except (TypeError, ValueError, KeyError, IndexError):
        return False


def why_words(zone: Mapping | None, plan: Mapping) -> str:
    """Why a face has its size, in plain words: "set by the 4.5 mm hole", "the size you typed for the
    whole part", "finer than your 2 mm: the 4.5 mm hole needs it to mesh validly", "the part's overall size" (lengths
    as `length` tokens). Never a zone id or a rule. Pure."""
    typed = _typed(plan)
    if zone is None or str(zone.get("kind") or "") == "part":
        return "the size you typed for the whole part" if typed else "the part's overall size"
    kind = str(zone.get("kind") or "")
    if kind in ("area", "mark_spot"):
        return "the size you asked for here"
    if not zone.get("valid_held") and _moved_by_the_user(zone):
        return "the size you typed for the whole part" if typed and _in_typed(zone, plan) else "the size you asked for here"
    r = float(zone["radius_m"]) * 1e3 if zone.get("radius_m") else None
    t = float(zone["thickness_m"]) * 1e3 if zone.get("thickness_m") else None
    where = {
        "hole": f"the {length(2 * r)} hole" if r else "a hole",
        "fillet": f"the {length(r)} fillet" if r else "a fillet",
        "round": f"the {length(r)} round" if r else "a round",
        "relief": f"the {length(r)} relief" if r else "a relief",
        "wall": f"the {length(t)} wall" if t else "a thin wall",
        "wall_spot": f"a {length(t)} thin spot" if t else "a thin spot",
        "taper": f"a wall tapering to {length(t)}" if t else "a tapering wall",
        "notch": "a notch", "corner": "a sharp corner", "edge": "a sharp edge",
        "junction": "where parts meet", "section": "a thin section",
    }.get(kind, "")
    if zone.get("valid_held"):
        # the user's size holds everywhere but where the elements would not build valid: said as theirs, and why not
        needs = f"{where} needs it to mesh validly" if where else "needed here to mesh validly"
        return f"finer than your {typed}: {needs}" if typed else needs
    # dev 14 Dec: "5 mm - finest zone here, from the 10 mm wall" read as the part's finest size (its holes were 1.05 mm)
    return f"set by {where}" if where else "a finer zone here"


def line(size_mm: float, zone: Mapping | None, plan: Mapping, *, tokens: bool = False) -> str:
    """The one line for a face: its size and why, "1.18 mm - set by the 4.5 mm hole". In plain mm for
    every reader with no stage unit (the chat: application/mesh_lookup's size_and_why); with `tokens` the lengths are
    `length` tokens the stage says in the panel's unit ("{mm:1.18} - ... the {mm:4.5} hole"). Pure."""
    said = f"{length(size_mm)} - {why_words(zone, plan)}"
    return said if tokens else plain_lengths(said)


def look_point(where: Mapping | None) -> list[float] | None:
    """The point `planned_look` places by the part's face map (what it hands `face_at_mm`), or None when it places none
    (no point asked, or one it cannot read: planned_look meets that itself). Pure."""
    try:
        w = dict(where or {})
        return [float(v) for v in list(w["point_mm"])[:3]] if w.get("point_mm") else None
    except Exception:  # noqa: BLE001 - planned_look meets the same error itself
        return None


def planned_look_at(plan: Mapping | None, where: Mapping | None, rows: Iterable[Mapping] = (),
                    names: Mapping[str, str] | None = None, hit: str | None = None) -> dict:
    """`planned_look` with the face at its point already read (`hit`: the face's id, None off the part). Pure."""
    return planned_look(plan, where, rows=rows, names=names, face_at_mm=lambda _at: hit)


__all__ = ["BEFORE_NOTES", "MAX_PICKS", "NO_NOTES", "NO_PLAN", "OVERVIEW_N", "PLANNED_LOOK_NOTE", "PLANNED_NOTE",
           "WITH_NOTES", "length", "line", "look_point", "pick_ids", "picked_named", "plain_lengths", "planned_at",
           "planned_look_at", "why_words"]
