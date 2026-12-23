# Responsibility: Describe the repair catalogue in words, one line per operation, for a model prompt.
# Owns: the words. The NAMES are `operations.catalogue`'s; which optional operations are present is
#       read from the same consent flags, the same way, so the words never offer what the
#       catalogue does not hold (pinned by tests/unit/agents/test_catalogue_pinned_to_operations.py).
# Boundaries: text only. It imports no kernel and no operation, so `agents/` can re-export it
#             (agents -> cad is the allowed direction) without loading the repair core.
# Collaborates with: cad/repair/operations.py (the catalogue described), cad/repair/model_author.py
#                    and agents/repair_review/_wire.py (the prompts that carry it).
from __future__ import annotations

from meshpipeline.contracts.repair_redirect import (  # noqa: F401 - re-exported
    _BASE,
    CLOSE_GAPS,
    FRAGMENT,
    REBUILD,
    RESOLVE_GAP,
    SPLIT_CLOSED,
    catalogue_lines,
)


def catalogue_text(*, split_closed_faces: bool | None = None,
                   fragment_bodies: bool | None = None,
                   rebuild_face: bool | None = None,
                   close_wire_gaps: bool | None = None,
                   resolve_sub_mesh_gap: bool | None = None) -> str:
    """One line per catalogued operation, for the given consent (the deployment's flags when not
    told)."""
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
    return catalogue_lines(split_closed_faces, fragment_bodies, rebuild_face, close_wire_gaps,
                           resolve_sub_mesh_gap)
