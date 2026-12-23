# Responsibility: Say whether a run is Opus's, and hand a check's refusal of Opus's mesh back to it.
# Owns: owns(state) - the run-level half of the ONE ownership check (application/engineer_chat.owns is the session
#   half; both read the same kinds: engines/cfd_engineer.applies, engines/fea_driver.applies): every CFD
#   run Opus takes and every FEA run, recorded at the run's start (RUN_OWNER, pipeline/engine_select); builds(state) - whether Opus
#   built the mesh this attempt left (its workspace mark); what Opus planned for the near-wall layers
#   (layers_planned, read from its own delivered commands - never from the user's words); the hand-back record on
#   state (REFUSAL_KEY) and the words Opus's next turn reads from it (handback_words); the tripwire every older path
#   kept for the kept routes calls at its entry (never_on_opus: raises in the unit tier, logs ERROR elsewhere).
# Boundaries: no routing (pipeline/graph.py) and no judging (pipeline/executor.py); the session that reads the words is
#   engines/fea_engineer.drive_with (engineer/session.py).
# Collaborates with: engines/cfd_engineer, engines/fea_driver, engines/fea_engineer, pipeline/graph.py,
#   pipeline/executor.py, pipeline/engine_select.py, application/engineer_chat.owns.
from __future__ import annotations

import hashlib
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


def kind_owns(state: Mapping | None) -> bool:
    """The kind test both halves of the one ownership check read: every CFD run Opus takes
    (engines/cfd_engineer.applies, whichever mesher) and every FEA run (engines/fea_driver). A KEPT run is one whose kind is a kept route (_kept_kind:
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
        return True
    if _kept_kind(s):
        return False
    return _unknown_owner(s)


#: the purposes and flow kinds that are kept routes whatever else the run carries: the ECXML thermal / electronics
#: model's coupled fluid + solid run (engines/purposes "conjugate_heat_transfer", flow kind "multi-region")
_KEPT_PURPOSES = ("conjugate_heat_transfer",)
_KEPT_FLOW_KINDS = ("multi-region",)


def _kept_kind(state: Mapping) -> bool:
    """The run's kind names a kept route: the multi-region thermal run. The file kinds Opus has no path for (a whole
    thermal model) are _unknown_owner's."""
    if str(state.get("purpose") or "").strip() in _KEPT_PURPOSES:
        return True
    if str(state.get("flow_topology") or "").strip().lower() in _KEPT_FLOW_KINDS:
        return True
    return False


def owns(state: Mapping | None) -> bool:
    """The run is Opus's. Read in this order, so one answer holds for the whole run: the owner recorded at the run's start
    (RUN_OWNER, pipeline/engine_select.node_engine_select); else the kind (kind_owns) read from the payload - so a run
    that fails, or whose mesh a check refuses, before Opus delivered is still Opus's, never the rule ladder's; an
    uploaded run with no purpose or flow kind is Opus's (kind_owns, wave 9 decision 3). Never raises: a payload that cannot be read is logged and read as UNKNOWN IS OPUS'S once the run has an upload (wave 6
    decision 4, mirroring application/engineer_chat._unknown_owner; _unknown_owner below). The start records the
    answer once, so the run never flips between the two."""
    s = state or {}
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


def most_attempts(state: Mapping | None) -> int:
    """The most attempts this run may make: a kept route's ceiling (agents/builder/settings), 0 on Opus's run, which has
    none."""
    import meshpipeline.agents.builder.settings as bcfg
    return 0 if owns(state) else int(bcfg.BUILDER_MAX_TOTAL_ATTEMPTS)


#: the meshes of this run a check has refused, in the hand-back record: what each was built with (built_with)
REFUSED_MESHES = "refused_meshes"


def built_with(workspace: str | Path | None) -> str:
    """The mesh Opus delivered in this workspace, named by what it was built with: its engine and its commands. The same
    commands give the same mesh again, whatever its build is called. "" when none can be read."""
    if not workspace:
        return ""
    from meshpipeline.engines.cfd_engineer import MARK_KEY
    for name in ("mesh_quality.json", "quality.json"):
        path = Path(workspace) / name
        try:
            block = json.loads(path.read_text(encoding="utf-8")).get(MARK_KEY) if path.exists() else None
        except Exception:  # noqa: BLE001 - a file that cannot be read names nothing
            block = None
        if isinstance(block, Mapping):
            commands = [{k: v for k, v in c.items() if k != "id"} for c in block.get("controls") or () if isinstance(c, Mapping)]
            said = json.dumps([block.get("engine"), commands], sort_keys=True, default=str)
            return hashlib.sha256(said.encode("utf-8")).hexdigest()[:16]
    return ""


def goes_back(state: Mapping | None) -> bool:
    """A check that refused the mesh Opus delivered sends it back to Opus, however often one did before: there is no
    number of tries. Only the very mesh a check already refused does not go back again: Opus has read what that check
    found and delivers it all the same, so the run ends there. One reading for the executor (R4) and the graph."""
    rec = (state or {}).get(REFUSAL_KEY)
    before = rec.get(REFUSED_MESHES) if isinstance(rec, Mapping) else None
    this = built_with((state or {}).get("openfoam_workspace"))
    return not (this and this in (before or ()))


def refused_meshes(state: Mapping | None, *, also: str = "") -> dict[str, list[str]]:
    """The hand-back record's list of refused meshes, with `also` on it: every new record carries the ones before."""
    rec = (state or {}).get(REFUSAL_KEY)
    rows = [str(r) for r in (rec.get(REFUSED_MESHES) or ())] if isinstance(rec, Mapping) else []
    rows += [also] if also and also not in rows else []
    return {REFUSED_MESHES: rows} if rows else {}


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


def places_of(workspace: str | Path | None) -> dict[str, Any]:
    """WHERE the refused mesh is off, as its build measured it (the delivery's own numbers): its worst elements and the
    largest gap to the CAD, each with its point in mm and what it touches. {} when nothing with a place was measured."""
    for name in ("mesh_quality.json", "quality.json"):
        try:
            block = json.loads((Path(str(workspace)) / name).read_text(encoding="utf-8")).get("engineer") or {}
            n = block.get("numbers") or block.get("panel") or {}
        except (OSError, ValueError, AttributeError):
            continue
        rows = [w for w in (n.get("worst_elements") or [n.get("worst_where")]) if isinstance(w, Mapping) and w.get("at_mm")]
        gap = n.get("gap_to_cad") if isinstance(n.get("gap_to_cad"), Mapping) else {}
        out = {"worst_elements": [dict(w) for w in rows],
               "largest_gap_to_cad": {k: gap[k] for k in ("max_mm", "max_at_mm", "max_face") if gap.get(k) is not None}}
        return {k: v for k, v in out.items() if v}
    return {}


def refusal_of(state: Mapping) -> dict[str, Any]:
    """The hand-back record for the attempt the executor just judged: the check that refused Opus's mesh, what it
    proves, what it measured (the executor's facts, as measured - no sentence of ours) and the places the mesh is off."""
    from meshpipeline.engines.registry import get_spec
    gate = str(state.get("executor_failed_gate") or "")
    proves = ""
    try:
        from meshpipeline.pipeline.delivery_checks import PROVES
        proves = next((g.proves or "" for g in get_spec(str(state.get("engine") or "")).gates if g.key == gate),
                      PROVES.get(gate, ""))
    except Exception:  # noqa: BLE001 - the key is said instead
        proves = ""
    facts = state.get("executor_failure_facts")
    return {"gate": gate, "proves": proves or gate, "cause": str(state.get("executor_failure_cause") or ""),
            "facts": dict(facts) if isinstance(facts, Mapping) else {},
            **({"places": where} if (where := places_of(state.get("openfoam_workspace"))) else {}),
            "attempt": int(state.get("retry_count", 0) or 0),
            **refused_meshes(state, also=built_with(state.get("openfoam_workspace")))}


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
    if rec.get("places"):
        measured += ". Where that mesh is off: " + json.dumps(rec["places"], default=str, sort_keys=True)
    if rec.get("before_build"):
        # S2 / R8: the product's admission check refused the part on this engine before anything was built
        return (f"[The product's admission check refused this part on {rec.get('engine') or 'this engine'} before "
                f"any build: \"{rec.get('proves')}\". What it measured: {measured}. Decide: build it on another "
                "engine you have, or in a way this check allows; or, if no build can take the part as it is, tell "
                "the user plainly what the check found and what they can change (the part's CAD, its openings).]")
    return (f"[The product's check after your turn refused the mesh you chose (attempt {rec.get('attempt')}), so the user "
            f"was not given it: \"{rec.get('proves')}\" did not hold. What it measured: {measured}. Review it: fix what it found and "
            "deliver again, as often as something new is worth building; or, if no build can meet it, deliver your best "
            "mesh and tell the user plainly what the check found and why (this same mesh, delivered again, goes to the "
            "user with what the check found said beside it); or, if only the user can settle it (the part's size or "
            "unit, say), ask them.]")


__all__ = ["OWNER_KEPT", "OWNER_OPUS", "REFUSAL_KEY", "RUN_OWNER",
           "REFUSED_MESHES", "builds", "built_with", "drives", "goes_back", "handback_words", "is_current", "kind_owns",
           "layers_planned", "most_attempts", "owner_of", "owns", "places_of", "refusal_of", "refused_meshes"]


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
