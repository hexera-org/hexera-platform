# Responsibility: Say whether a run is Opus's, and hand a check's refusal of Opus's mesh back to it.
# Owns: owns(state) - the run-level half of the ONE ownership check (application/engineer_chat.owns is the session
#   half; both read the same kinds: engines/cfd_engineer.applies, engines/fea_driver.applies / mesh_as_of): every CFD
#   run Opus takes and every FEA solid, recorded at the run's start (RUN_OWNER, pipeline/engine_select) and moved
#   only by a recorded mid-run hand-off (HANDOFF_KEY: a shell run handed to Opus as a solid, or a solid Opus handed
#   to the shell route); the hand-off record itself (note_handoff / handoff_patch); builds(state) - whether Opus
#   built the mesh this attempt left (its workspace mark); what Opus planned for the near-wall layers
#   (layers_planned, read from its own delivered commands - never from the user's words); the hand-back record on
#   state (REFUSAL_KEY) and the words Opus's next turn reads from it (handback_words); the tripwire every older path
#   kept for the kept routes calls at its entry (never_on_opus: raises in the unit tier, logs ERROR elsewhere).
# Boundaries: no routing (pipeline/graph.py) and no judging (pipeline/executor.py); the session that reads the words is
#   engines/fea_engineer.drive_with (engineer/session.py).
# Collaborates with: engines/cfd_engineer, engines/fea_driver, engines/fea_engineer, pipeline/graph.py,
#   pipeline/executor.py, pipeline/engine_select.py, application/engineer_chat.owns.
from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

#: the state field the hand-back record rides in: the check that refused Opus's delivered mesh and what it measured
REFUSAL_KEY = "engineer_refusal"
#: the state field the run's owner is recorded in at its start (pipeline/engine_select): OWNER_OPUS or OWNER_KEPT
RUN_OWNER = "run_owner"
OWNER_OPUS, OWNER_KEPT = "opus", "kept"
#: the state field a mid-run hand-off rides in: {"mesh_as": "solid" | "shell", "by": who handed it, "why": ...}
HANDOFF_KEY = "route_handoff"
#: the workspace file the hand-off is written to by the driver that hands over (engines/fea_driver.solid_instead,
#: engines/fea_engineer's shell hand-off); the executor puts it on the run's state (handoff_patch)
HANDOFF_FILE = "route_handoff.json"
#: the state key engines/fea_driver.SOLID_INSTEAD names (a shell run already handed to Opus as a solid: never twice)
SOLID_INSTEAD_KEY = "fea_solid_instead"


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


def builds(state: Mapping | None) -> bool:
    """Opus built (and so looked at) the mesh in this attempt's workspace: its delivery mark is there
    (engines/cfd_engineer.is_engineer_cfd, engines/fea_engineer.is_engineer_workspace). Never raises."""
    ws = str((state or {}).get("openfoam_workspace") or "")
    if ws in ("", "."):
        return False
    try:
        from meshpipeline.engines.cfd_engineer import is_engineer_cfd
        from meshpipeline.engines.fea_engineer import is_engineer_workspace
        return bool(is_engineer_workspace(ws) or is_engineer_cfd(ws))
    except Exception:  # noqa: BLE001 - a mark that cannot be read is no mark
        return False


def drives(state: Mapping | None) -> bool:
    """Opus builds this run's attempt on its engine (an engineer route: engines/cfd_engineer.driver_for, or the FEA
    solid's engines/fea_engineer.drive) - False for a typed engine Opus has no route for yet. Never raises."""
    s = state or {}
    try:
        from meshpipeline.engines import cfd_engineer as CE
        if CE.driver_for(s) is not None:
            return True
        from meshpipeline.engines import fea_driver as FD
        from meshpipeline.engines import fea_engineer as FE
        return FD.driver_for(s) is FE.drive
    except Exception:  # noqa: BLE001 - unknown: not Opus's build
        return False


def attempts_left(state: Mapping | None) -> bool:
    """Opus has another attempt in this run (the builder's regular attempts: agents/builder/settings
    MAX_BUILDER_RETRIES) - so a check's refusal of its mesh goes back to it rather than ending the run. One reading
    for the executor (R4) and the graph (node_engineer_refused)."""
    import meshpipeline.agents.builder.settings as bcfg
    return int((state or {}).get("retry_count", 0) or 0) <= bcfg.MAX_BUILDER_RETRIES


def note_handoff(workspace: str | Path, *, mesh_as: str, by: str, why: str = "") -> None:
    """A DRIVER HANDS THE RUN TO THE OTHER ROUTE MID-RUN (decision 3, 20 Dec): a shell run's stop hands the part to
    Opus as a solid (engines/fea_driver.solid_instead, NODE-2), or Opus hands a solid to the shell route
    (engines/fea_engineer). Written to the attempt's workspace, so the executor puts it on the run's state
    (handoff_patch) and owns reads it from then on. Best effort: a record not written is logged."""
    if mesh_as not in ("solid", "shell") or not workspace:
        return
    try:
        (Path(workspace) / HANDOFF_FILE).write_text(json.dumps({"mesh_as": mesh_as, "by": str(by or ""),
                                                                "why": str(why or "")}), encoding="utf-8")
    except OSError:
        logger.warning("opus run: the hand-off to the %s route was not written in %s", mesh_as, workspace,
                       exc_info=True)


def handoff_of(workspace: str | Path | None) -> dict:
    """The hand-off record an attempt's driver wrote in its workspace ({} when none)."""
    if not workspace or str(workspace) == ".":
        return {}
    try:
        rec = json.loads((Path(workspace) / HANDOFF_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return dict(rec) if isinstance(rec, Mapping) and rec.get("mesh_as") in ("solid", "shell") else {}


def handoff_patch(state: Mapping | None) -> dict:
    """The state update a recorded hand-off makes ({} when the attempt handed nothing over): the hand-off itself (what
    owns reads), the mesh kind the run is meshed as from now on (fea_mesh_as, so the next attempt's driver is the route
    the run went to), and - for a shell run handed to Opus - the mark that it was handed once already
    (SOLID_INSTEAD_KEY: Opus never hands it back, the shell route never hands it again)."""
    s = state or {}
    rec = handoff_of(s.get("openfoam_workspace"))
    if not rec or (isinstance(s.get(HANDOFF_KEY), Mapping) and dict(s[HANDOFF_KEY]) == rec):
        return {}
    out: dict[str, Any] = {HANDOFF_KEY: rec, "fea_mesh_as": rec["mesh_as"]}
    if rec["mesh_as"] == "solid":
        out[SOLID_INSTEAD_KEY] = str(rec.get("why") or "handed to Opus as a solid")
    logger.warning("opus run: the run was handed to the %s route mid-run (%s) - job_id=%s", rec["mesh_as"],
                   rec.get("by"), s.get("job_id"))
    return out


def _engineer_block(workspace: str | Path | None) -> dict:
    """Opus's delivery block in a flow case's quality file ({} when Opus delivered nothing here)."""
    if not workspace:
        return {}
    try:
        from meshpipeline.engines.cfd_engineer import MARK_KEY
        q = json.loads((Path(workspace) / "mesh_quality.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001 - nothing delivered, nothing planned
        return {}
    block = q.get(MARK_KEY) if isinstance(q, Mapping) else None
    return dict(block) if isinstance(block, Mapping) and block.get("made_by") == "engineer" else {}


def layers_planned(state: Mapping | None) -> bool | None:
    """WHETHER OPUS PLANNED NEAR-WALL LAYERS on the flow mesh it delivered - from its own commands (the delivered
    build's `layers` commands: a count above none is a stack, every one at none is none), else what the engine it
    built with lays when no layers command is given (its declared DeliveredMesh.prism_layers). None when Opus
    delivered no flow mesh in this workspace (nothing planned to read). Never the user's words: Opus read them."""
    block = _engineer_block((state or {}).get("openfoam_workspace"))
    if not block:
        return None
    counts = []
    for c in block.get("controls") or ():
        if isinstance(c, Mapping) and c.get("op") == "layers":
            try:
                counts.append(int(c.get("count") or 0))
            except (TypeError, ValueError):
                continue
    if counts:
        return any(n > 0 for n in counts)
    try:
        from meshpipeline.engines.registry import get_spec
        dm = get_spec(str(block.get("engine") or (state or {}).get("engine") or "")).delivered_mesh
    except Exception:  # noqa: BLE001 - an unknown engine lays no stack we can name
        return False
    return bool(dm is not None and dm.prism_layers)


def refusal_of(state: Mapping) -> dict[str, Any]:
    """The hand-back record for the attempt the executor just judged: the check that refused Opus's mesh, what it
    proves, and what it measured (the executor's facts, as measured - no sentence of ours)."""
    from meshpipeline.engines.registry import get_spec
    gate = str(state.get("executor_failed_gate") or "")
    proves = ""
    try:
        proves = next((g.proves or "" for g in get_spec(str(state.get("engine") or "")).gates if g.key == gate), "")
    except Exception:  # noqa: BLE001 - the key is said instead
        proves = ""
    facts = state.get("executor_failure_facts")
    return {"gate": gate, "proves": proves or gate, "cause": str(state.get("executor_failure_cause") or ""),
            "facts": dict(facts) if isinstance(facts, Mapping) else {},
            "attempt": int(state.get("retry_count", 0) or 0)}


def is_current(rec: Mapping, state: Mapping | None) -> bool:
    """The refusal is the one this turn answers: written for the attempt just judged (node_engineer_refused) or
    refused before this build (geometry_admission), so its attempt is the run's attempt count as this turn starts - a
    replay of the same turn (graph.node_infra_retry / node_guard_replay step the count back) reads it again."""
    try:
        return int(rec.get("attempt", -1)) == int((state or {}).get("retry_count", 0) or 0)
    except (TypeError, ValueError):
        return False


def handback_words(state: Mapping | None) -> str:
    """What Opus's next turn reads when a check after its delivery refused its mesh ("" when none did): the check, what
    it measured, and that Opus decides - fix it and deliver again, or deliver its best mesh and tell the user plainly
    what the check found, or ask the user when only they can settle it (the part's size or unit)."""
    rec = (state or {}).get(REFUSAL_KEY)
    if not isinstance(rec, Mapping) or not rec.get("gate"):
        return ""
    if not is_current(rec, state):
        # A REFUSAL AN EARLIER TURN ALREADY READ (the record is never cleared: the builder may not write it): the turn
        # after a scoped repair's re-mesh builds the repaired part, not an answer to that refusal
        return ""
    measured = json.dumps(rec.get("facts") or {}, default=str, sort_keys=True)
    if rec.get("before_build"):
        # S2 / R8: the product's admission check refused the part on this engine before anything was built
        return (f"[The product's admission check refused this part on {rec.get('engine') or 'this engine'} before "
                f"any build: \"{rec.get('proves')}\". What it measured: {measured}. Decide: build it on another "
                "engine you have, or in a way this check allows; or, if no build can take the part as it is, tell "
                "the user plainly what the check found and what they can change (the part's CAD, its openings).]")
    return (f"[The product's check after your delivery refused the mesh you delivered (attempt {rec.get('attempt')}): "
            f"\"{rec.get('proves')}\" did not hold. What it measured: {measured}. Review it: fix what it found and "
            "deliver again; or, if no build can meet it, deliver your best mesh and tell the user plainly what the "
            "check found and why; or, if only the user can settle it (the part's size or unit, say), ask them.]")


__all__ = ["HANDOFF_FILE", "HANDOFF_KEY", "OWNER_KEPT", "OWNER_OPUS", "REFUSAL_KEY", "RUN_OWNER", "SOLID_INSTEAD_KEY",
           "attempts_left", "builds", "drives", "handback_words", "handoff_of", "is_current", "handoff_patch", "kind_owns", "layers_planned", "note_handoff",
           "owner_of", "owns", "refusal_of"]


# THE TRIPWIRE (clean-out 20 Dec): an older path kept for the kept routes (shell / mixed / 2D / ECXML / drawings) says,
# at its entry, that it is not on an Opus part. Each call sits AFTER the call site's own ownership guard, where the code
# believes it is on a kept route - so it fires only when a guard let an Opus part or run through (a leak).
#: set True by the unit tier (tests/unit/conftest.py: an autouse fixture): a tripped wire then RAISES. A module switch,
#: not PYTEST_CURRENT_TEST: the switch is set only by the test tier's own fixture, so no environment variable that leaks
#: into a deployed process can make the product raise, and a test can turn it off (or read FIRED) on its own.
TRIPWIRE_RAISES = False
#: every wire tripped in this process, (what, session id) - the unit tier asserts it stays empty, since a raise inside a
#: call site's own `except Exception` would otherwise be swallowed
FIRED: list[tuple[str, str]] = []


class OpusTripwire(AssertionError):
    """An older path was reached on an Opus part (tests only: TRIPWIRE_RAISES)."""


def _tripwire_subject(session_or_run: Any) -> tuple[bool, str]:
    """(Opus owns it, its session id) by the existing checks: a session id (the session row, engineer_chat.owns), a
    run's payload or state (a Mapping: owns), or a chat session (an object: engineer_chat.owns). Raises what they
    raise."""
    from meshpipeline.application import engineer_chat as EC
    subject = session_or_run
    if isinstance(subject, (str, bytes)) or type(subject).__name__ == "UUID":
        sid = subject.decode() if isinstance(subject, bytes) else str(subject)
        row, _going = EC._load_row(sid)
        return (row is not None and bool(EC.owns(row))), sid
    if isinstance(subject, Mapping):
        sid = str(subject.get("session_id") or subject.get("chat_session_id") or "")
        if not sid and subject.get("job_id"):
            sid = f"(job {subject.get('job_id')})"
        return owns(subject), sid
    if subject is None:
        return False, ""
    return bool(EC.owns(subject)), str(getattr(subject, "id", "") or "")


def never_on_opus(what: str, session_or_run: Any) -> bool:
    """THE TRIPWIRE: an older path kept for the kept routes is never reached on an Opus part. When Opus owns
    `session_or_run` (a session id, a chat session, or a run's payload / state): in the unit tier it raises
    OpusTripwire; in a deployed process it logs ERROR "opus tripwire: <what> reached on an Opus part" with the session
    id and carries on (never fatal). True when the wire tripped. Never raises from its own lookup: an owner that
    cannot be read is not a trip."""
    try:
        mine, sid = _tripwire_subject(session_or_run)
    except Exception:  # noqa: BLE001 - the tripwire's own lookup never stops a route
        logger.debug("opus tripwire: owner not read at %s", what, exc_info=True)
        return False
    if not mine:
        return False
    FIRED.append((str(what), sid))
    logger.error("opus tripwire: %s reached on an Opus part - session=%s", what, sid)
    if TRIPWIRE_RAISES:
        raise OpusTripwire(f"opus tripwire: {what} reached on an Opus part - session={sid}")
    return True
