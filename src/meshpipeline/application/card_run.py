# Responsibility: WHAT PROCEED GIVES THE RUN, AS VALUES (split out of application/card_part.py, text unchanged): the run's
#   inputs from one revision of the card - the openings that count, the patches, why the mesher cannot stand the part on
#   a ground - with the time it is confirmed at given.
# Owns: run_of_at, openings_of (openings_data), patches_of, _no_ground.
# Boundaries: pure - no store, no session row, no DB, no clock, no model. application/card_part.py imports these back and
#   keeps run_of, which reads the clock.
"""WHAT PROCEED GIVES THE RUN (see application/card_part.py for the part as each revision holds it)."""
from __future__ import annotations

from typing import Any

from meshpipeline.application.card_part_rows import _positive, _ruler, _size, default_rows, flow_direction, up_of

_OPENING_FIELDS = ("centroid_mm", "normal", "diameter_mm", "inner_diameter_mm", "flow_area_mm2")


class _Opening:
    """An opening as application/geometry_confirmation reads one (its confirm form's row)."""
    id: int
    name: str

    def __init__(self, **fields: Any):
        self.__dict__.update(fields)

    def model_copy(self, update: dict[str, Any]) -> _Opening:
        return _Opening(**{**self.__dict__, **update})


def openings_of(stage: dict[str, Any]) -> list[_Opening]:
    """The openings of a flow through the part that count: each one a role was set for, and every hole that is no opening
    (closed for the run), names kept apart."""
    from meshpipeline.application.geometry_confirmation import distinct_opening_names
    from meshpipeline.engineer.ws_tools.stage_inputs import CLOSED
    rows = []
    for o in stage.get("openings") or []:
        if not isinstance(o, dict) or o.get("id") is None or (not o.get("set") and o.get("role") != CLOSED):
            continue
        # (a rectangle keeps its sides alone: its equal-area diameter beside them would make a circle of it)
        sides = o.get("shape") != "circle"
        rows.append(_Opening(id=o["id"], name=str(o.get("name") or f"opening_{o['id']}")[:40], role=o.get("role"),
                             width_mm=o.get("width_mm") if sides else None,
                             height_mm=o.get("height_mm") if sides else None,
                             **{k: o.get(k) for k in _OPENING_FIELDS}))
    return distinct_opening_names(rows)


def patches_of(stage: dict[str, Any]) -> list[dict[str, Any]]:
    """The boundary patches a run is given: the set inlets and outlets of a flow through the part with where each is
    (application/geometry_confirmation.patches_from); [] round a body."""
    from types import SimpleNamespace

    from meshpipeline.application.geometry_confirmation import patches_from
    if stage.get("flow") != "internal":
        return []
    return patches_from(SimpleNamespace(flow="internal", openings=openings_of(stage)))


def _no_ground(form: dict[str, Any]) -> str:
    """Why the mesher on the card cannot stand the part on a ground, with the way on; "" when it can."""
    from meshpipeline.engineer.catalog import ENGINES
    from meshpipeline.engineer.settable import EXTERNAL, MESHERS
    from meshpipeline.engines.cfd_engineer import ROUTE_ENGINE
    from meshpipeline.engines.registry import ENGINE_CATALOG

    def says(name: str) -> str:
        return str((ENGINES.get(name) or {}).get("name_user_reads") or name)
    row: dict[str, Any] = next((r for r in form.get("settings") or []
                                if r.get("key") == "mesher" and not r.get("where")), {})
    name = str(row.get("value") or ROUTE_ENGINE)
    lays = [m for m, flow in MESHERS if flow == EXTERNAL and ENGINE_CATALOG[m].supports_ground_plane]
    if name in lays or name not in ENGINE_CATALOG:
        return ""
    return (f"{says(name)} cannot stand the part on a ground. Set On the ground to No, or choose "
            f"{' or '.join(map(says, lays))} as the mesher")


def run_of_at(form: dict[str, Any] | None, part: dict[str, Any], confirmed_at: float) -> dict[str, Any]:
    """WHAT PROCEED GIVES THE RUN, from one revision of the card: {"analysis", "input_kind", "patches"} and, for a flow
    around the part, "flow_axis", "reference_length_m" (a typed one: otherwise the mesher measures the body, as the card
    shows it) and "requested_extents" (in body lengths, each side as shown); with "record", what the run's staging reads
    of the part (which way is up, the holes and leaks to close). Pure: `confirmed_at` is the
    time it is confirmed at (card_part.run_of gives the clock's)."""
    from meshpipeline.application import plan_record as PLAN
    from meshpipeline.application.card_form import with_live
    from meshpipeline.application.fea_check import STAGE_FEA
    from meshpipeline.application.geometry_check import rescaled_lengths
    from meshpipeline.engines.ground_plane import GROUND_PATCH, GROUND_ROLE
    to = str(part.get("analysis") or "")
    if to not in PLAN.RUN_PURPOSE:
        raise ValueError("the card does not say what the part is meshed for")
    if to == PLAN.FEA:
        return {"analysis": to, "input_kind": "solid-body", "patches": [], "record": {"check_mode": STAGE_FEA}}
    stage = dict(part.get("stage") or {})
    now, was = _positive(part.get("scale_to_m")), _positive(stage.get("scale_to_m"))
    if now and was and abs(now / was - 1.0) > 1e-9:
        stage = {**rescaled_lengths({k: v for k, v in stage.items() if k != "scale_to_m"}, now / was), "scale_to_m": now}
    flow = PLAN.ANALYSES[to][1]
    # (a flow around the part is meshed from its outside, whatever the file is)
    kind = "body-surface" if flow == "external" else str(stage.get("input_kind") or "")
    if not kind:
        raise ValueError("the card does not say what the file is")
    record: dict[str, Any] = {"flow": flow, "input_kind": kind, "part": str(stage.get("part") or "")[:80],
                              "size_mm": stage.get("size_mm"), "seed_point_mm": None, "openings": [],
                              "scale_to_m": now or was, "unit": part.get("unit") or None,
                              "up_axis": stage.get("up_axis") or None, "check_mode": ""}
    out: dict[str, Any] = {"analysis": to, "input_kind": kind, "patches": patches_of(stage), "record": record}
    if flow == "internal":
        leaks = stage.get("leaks")
        record.update(openings=[dict(vars(o)) for o in openings_of(stage)], seed_point_mm=stage.get("seed_point_mm"))
        if isinstance(leaks, dict) and leaks.get("found"):
            record["close_leaks_mm"] = 0 if leaks.get("off") else _positive(leaks.get("close_up_to_mm")) or 0
    else:
        shown = with_live(form or {"settings": []}, default_rows(form or {}, stage))
        rows = {r.get("key"): r for r in shown.get("settings") or [] if not r.get("where")}
        axis = str((rows.get("flow.direction") or {}).get("value") or flow_direction(stage))
        out["flow_axis"] = axis
        grounded = bool((rows.get("ground") or {}).get("value"))
        record["up_axis"] = up_of(form, stage)
        if grounded:
            if why := _no_ground(shown):
                raise ValueError(why)
            # (the ground's name beside the others: the part's wall and the far field are the mesher's own,
            # engines/declared_boundary.boundary_of)
            out["patches"] = [*out["patches"], {"name": GROUND_PATCH, "type": GROUND_ROLE}]
        ref = _positive(stage.get("reference_length_mm")) if stage.get("reference_length_typed") else None
        if ref:
            out["reference_length_m"] = ref / 1000.0
        size = _size(stage)
        ruler = _ruler(stage, size, axis)[0] if size else None
        ext = {}
        for name, key in (("upstream", "domain.upstream"), ("downstream", "domain.downstream"),
                          ("lateral", "domain.sides"), ("vertical", "domain.top")):
            value = _positive((rows.get(key) or {}).get("value"))
            if value and (rows[key].get("unit") != "mm" or ruler):
                ext[name] = float(f"{value / ruler if rows[key].get('unit') == 'mm' and ruler else value:.6g}")
        if ext:
            out["requested_extents"] = ext
        air = stage.get("air_region")
        record.update(flow_axis=axis, grounded=grounded, reference_length_mm=ref,
                      reference_length_typed=bool(ref),
                      air_region=int(air.get("answer") or 0) == 0 if isinstance(air, dict) else None)
    record.update(patches=out["patches"], confirmed_at=confirmed_at)
    return out


def openings_data(stage: dict[str, Any]) -> list[dict[str, Any]]:
    """openings_of with each opening as a dict of its fields."""
    return [dict(vars(o)) for o in openings_of(stage)]


__all__ = ["_no_ground", "openings_data", "patches_of", "run_of_at"]
