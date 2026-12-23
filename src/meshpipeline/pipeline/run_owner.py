# Responsibility: WHOSE RUN IT IS (split out of pipeline/opus_run.py, text unchanged): the run-level half of the one
#   ownership check - a recorded mid-run hand-off, else the owner recorded at the run's start, else the run's kind
#   (every CFD run Opus takes and every FEA solid; a kept route's kind; an unknown kind is Opus's once there is an
#   upload) - and the owner a run starting now records.
# Owns: owns, kind_owns, owner_of and the kept kinds they read.
# Boundaries: pure - no store, no session, no clock; it reads only the state or payload it is given (and the engines'
#   own predicates). pipeline/opus_run imports these names back, so every caller keeps its address.
"""WHOSE RUN IT IS (see pipeline/opus_run for the rest of the Opus run record)."""
from __future__ import annotations

import logging
from collections.abc import Mapping

# (opus_run's own logger: the warning `owns` gives keeps the name it was logged under)
logger = logging.getLogger("meshpipeline.pipeline.opus_run")

#: the state field the run's owner is recorded in at its start (pipeline/engine_select): OWNER_OPUS or OWNER_KEPT
RUN_OWNER = "run_owner"
OWNER_OPUS, OWNER_KEPT = "opus", "kept"
#: the state field a mid-run hand-off rides in: {"mesh_as": "solid" | "shell", "by": who handed it, "why": ...}
HANDOFF_KEY = "route_handoff"


def kind_owns(state: Mapping | None) -> bool:
    """The kind test both halves of the one ownership check read: every CFD run Opus takes
    (engines/cfd_engineer.applies, whichever mesher) and every FEA solid (engines/fea_driver: a structural 3D part
    meshed as a solid). A KEPT run is one whose kind is a kept route (_kept_kind: a shell or shell + solid, a 2D case,
    an ECXML thermal / electronics model's multi-region run, a drawing or thermal-model file). Anything else - an
    uploaded run with no purpose or flow kind, or a kind no route names - is Opus's once there is an upload (wave 9
    decision 3, parity with engineer_chat.owns' unknown owner: _unknown_owner), never the kept route's by default.
    Raises what the predicates raise (owns says what an unreadable payload means)."""
    s = state or {}
    from meshpipeline.engines import cfd_engineer as CE
    if CE.applies(s):
        return True
    from meshpipeline.engines import fea_driver as FD
    if FD.applies(s):
        return FD.mesh_as_of(s) == "solid"
    if _kept_kind(s):
        return False
    return _unknown_owner(s)


#: the purposes and flow kinds that are kept routes whatever else the run carries: the ECXML thermal / electronics
#: model's coupled fluid + solid run (engines/purposes "conjugate_heat_transfer", flow kind "multi-region")
_KEPT_PURPOSES = ("conjugate_heat_transfer",)
_KEPT_FLOW_KINDS = ("multi-region",)


def _kept_kind(state: Mapping) -> bool:
    """The run's kind names a kept route: a 2D case (plane stress, a 2D flow), a shell or shell + solid
    (fea_mesh_as / a shell model), or the multi-region thermal run. The file kinds Opus has no path for (a whole
    thermal model) are _unknown_owner's."""
    if str(state.get("dimensionality") or "").strip().upper() == "2D":
        return True
    if str(state.get("purpose") or "").strip() in _KEPT_PURPOSES:
        return True
    if str(state.get("flow_topology") or "").strip().lower() in _KEPT_FLOW_KINDS:
        return True
    from meshpipeline.engines import fea_driver as FD
    return FD.mesh_as_of(state) in ("shell", "mixed")


def owns(state: Mapping | None) -> bool:
    """The run is Opus's. Read in this order, so one answer holds for the whole run: a recorded mid-run hand-off
    (HANDOFF_KEY: a solid is Opus's, a shell the shell route's); else the owner recorded at the run's start
    (RUN_OWNER, pipeline/engine_select.node_engine_select); else the kind (kind_owns) read from the payload - so a run
    that fails, or whose mesh a check refuses, before Opus delivered is still Opus's, never the rule ladder's; an
    uploaded run with no purpose or flow kind is Opus's (kind_owns, wave 9 decision 3). Never raises: a payload that cannot be read is logged and read as UNKNOWN IS OPUS'S once the run has an upload (wave 6
    decision 4, mirroring application/engineer_chat._unknown_owner; _unknown_owner below). The start records the
    answer once, so the run never flips between the two."""
    s = state or {}
    handed = s.get(HANDOFF_KEY)
    if isinstance(handed, Mapping) and handed.get("mesh_as") in ("solid", "shell"):
        return handed.get("mesh_as") == "solid"
    recorded = str(s.get(RUN_OWNER) or "")
    if recorded in (OWNER_OPUS, OWNER_KEPT):
        return recorded == OWNER_OPUS
    try:
        return kind_owns(s)
    except Exception:  # noqa: BLE001 - a payload that cannot be read: decision 4 (_unknown_owner)
        mine = _unknown_owner(s)
        logger.warning("opus run: whose run this is could not be read - taken as %s",
                       "Opus's" if mine else "the kept route's (no upload)", exc_info=True)
        return mine


def _unknown_owner(state: Mapping) -> bool:
    """WHO OWNS A RUN WHOSE KIND COULD NOT BE READ (wave 6 decision 4, the run half of engineer_chat._unknown_owner):
    Opus's once the run has a geometry source - unless the upload is a file Opus has no path for (a format with a check
    mode of its own: a whole thermal model). No geometry source: the kept route (False). An upload whose record cannot
    be read: Opus's. Never raises."""
    try:
        geo = state.get("geometry")
        if not isinstance(geo, Mapping) or not geo:
            return False
        ref = geo.get("ref") if isinstance(geo.get("ref"), Mapping) else {}
        name = str(ref.get("suffix_hint") or ref.get("original_filename") or geo.get("local_path") or "").strip()
        if not (ref or name):
            return False
        from pathlib import PurePath

        from meshpipeline.contracts.intake_formats import format_for_suffix
        suffix = (name if name.startswith(".") else PurePath(name).suffix).lower()
        fmt = format_for_suffix(suffix) if suffix else None
        return fmt is None or not str(getattr(fmt, "check_mode", "") or "")
    except Exception:  # noqa: BLE001 - an upload whose record cannot be read: Opus's
        return True


def owner_of(state: Mapping | None) -> str:
    """RUN_OWNER's value for a run starting now (pipeline/engine_select records it)."""
    return OWNER_OPUS if owns({k: v for k, v in (state or {}).items() if k != RUN_OWNER}) else OWNER_KEPT


__all__ = ["HANDOFF_KEY", "OWNER_KEPT", "OWNER_OPUS", "RUN_OWNER", "kind_owns", "owner_of", "owns"]
