# Responsibility: The pieces the proposer and the interpreter share - the catalogue, one bounded call, JSON parsing.
# Boundaries: it never executes anything; the review session judges every proposal under its own caps.
from __future__ import annotations

import asyncio
import logging

from meshpipeline.cad.repair.catalogue_words import catalogue_text
from meshpipeline.contracts.repair_redirect import (  # noqa: F401 - re-exported
    CLOSE_GAPS,
    FRAGMENT,
    MEASURE_KEYS_MAX,
    REBUILD,
    RESOLVE_GAP,
    SPLIT_CLOSED,
    TEXT_MAX,
    catalogue_names,
    clip_measurements,
    clip_text,
    limits_words,
    parse_object,
    story_of,
    tried_of,
)

logger = logging.getLogger(__name__)



def catalogue(*, split_closed_faces: bool | None = None,
              fragment_bodies: bool | None = None,
              rebuild_face: bool | None = None,
              close_wire_gaps: bool | None = None,
              resolve_sub_mesh_gap: bool | None = None) -> tuple[str, ...]:
    """The catalogue names for the given consent (the deployment's flags when not told). Pinned to
    `operations.catalogue` in every flag state by test_catalogue_pinned_to_operations.py."""
    import meshpipeline.settings.cad_repair as rcfg

    if split_closed_faces is None:
        split_closed_faces = bool(rcfg.CAD_REPAIR_SPLIT_CLOSED_FACES)
    if fragment_bodies is None:
        fragment_bodies = bool(rcfg.CAD_REPAIR_FRAGMENT_BODIES)
    if rebuild_face is None:
        rebuild_face = bool(rcfg.CAD_REPAIR_REBUILD_FACE)
    if close_wire_gaps is None:
        close_wire_gaps = bool(rcfg.CAD_REPAIR_CLOSE_WIRE_GAPS)
    if resolve_sub_mesh_gap is None:
        resolve_sub_mesh_gap = bool(getattr(rcfg, "CAD_REPAIR_RESOLVE_SUB_MESH_GAP", False))
    return catalogue_names(split_closed_faces, fragment_bodies, rebuild_face, close_wire_gaps,
                           resolve_sub_mesh_gap)


CATALOGUE: tuple[str, ...] = catalogue()

#: The catalogue names that fill a hole, as strings so this layer does not import `cad.repair`.
#: Pinned to `operations.FILL_OPS` by tests/unit/agents/test_catalogue_pinned_to_operations.py.
FILL_CATALOGUE: tuple[str, ...] = ("fill_planar_hole", "fill_nonplanar_hole")

def catalogue_limits(*, rebuild_face: bool | None = None,
                     close_wire_gaps: bool | None = None) -> str:
    """What the catalogue can NOT do, in words, for the given consent (CAD_REPAIR_REBUILD_FACE
    and CAD_REPAIR_CLOSE_WIRE_GAPS read when not told). Flags off is the prior text, byte for byte;
    on, it also says a face the mesher reports overlapping facets on may be re-trimmed, and an
    open wire's loose vertices may be moved together by at most the run's tolerance - the
    admitted ops that redraw a face or move a vertex, so the limits must not claim otherwise."""
    import meshpipeline.settings.cad_repair as rcfg

    if rebuild_face is None:
        rebuild_face = bool(rcfg.CAD_REPAIR_REBUILD_FACE)
    if close_wire_gaps is None:
        close_wire_gaps = bool(rcfg.CAD_REPAIR_CLOSE_WIRE_GAPS)
    return limits_words(rebuild_face, close_wire_gaps)


CATALOGUE_LIMITS = catalogue_limits()

#: `catalogue_text` LIVES IN `cad/repair/catalogue_words.py` (the model author in `cad/repair` needs it
#: and cad may not import agents); re-exported here so this module's callers are untouched.
CATALOGUE_TEXT = catalogue_text()


def configured() -> bool:
    from meshpipeline.contracts import model_inference
    return model_inference._router is not None


async def ask(system: str, user: str, *, job_id: str, timeout_s: float) -> dict | None:
    """One bounded model call; the reply's JSON object, or None for any failure at all."""
    from meshpipeline.contracts.model_inference import call_repair_review_model
    messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    try:
        result = await asyncio.wait_for(
            call_repair_review_model(messages, job_id=job_id), timeout=timeout_s)
    except Exception as exc:  # noqa: BLE001 - total: a failed call is a decline, never a raise
        logger.warning("repair review model call failed: %s", type(exc).__name__)
        return None
    if not getattr(result, "ok", True):
        return None
    return parse_object(getattr(result, "assistant_text", "") or "")






def trim_rationale(text: object, limit: int = 200) -> str:
    out = " ".join(str(text or "").split())
    if len(out) <= limit:
        return out
    cut = out[:limit]
    head = cut.rsplit(" ", 1)[0] if " " in cut and out[limit] != " " else cut
    return head.rstrip(" ,;:-")


DEFECTS_MAX = 40


def clip_defects(entities: list[dict] | tuple[dict, ...] | None, limit: int = DEFECTS_MAX) -> list[dict]:
    """The scan's located defects, bounded: at most `limit` entries, each with clipped text."""
    out: list[dict] = []
    for e in list(entities or ())[:limit]:
        if not isinstance(e, dict):
            continue
        out.append({"fingerprint": str(e.get("fingerprint") or ""), "code": str(e.get("code") or ""),
                    "entity": f"{e.get('entity_type')}#{e.get('entity_index')}",
                    "severity": e.get("severity"), "region": e.get("region"),
                    "message": clip_text(e.get("message")),
                    "measurements": clip_measurements(e.get("measurements"))})
    return out
