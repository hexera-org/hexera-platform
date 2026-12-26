# Responsibility: The plan card's display labels (purpose, engine, input and detail in words; the loose-surface Input
#   row; the engine named by what the model builds) and the loose-surface words its engine check says. Text moved
#   unchanged out of application/intake_brief.py, which imports these names back.
# Boundaries: pure - over the brief only.
# Collaborates with: application/intake_brief.py, application/brief_card.py and brief_checks.py;
#   rust/brief-labels-rs is checked against this module.
"""THE PLAN CARD'S LABELS: text moved unchanged out of application/intake_brief.py."""
from __future__ import annotations

from typing import Any


def _add_display_labels(brief: dict[str, Any]) -> None:
    from meshpipeline.engines.purposes import input_kind_label, purpose_label
    from meshpipeline.engines.registry import engine_label

    for key, to_label in (("purpose", purpose_label), ("engine", engine_label),
                          ("input_kind", input_kind_label)):
        raw = brief.get(key)
        if raw:
            brief[f"{key}_label"] = to_label(raw)
    if isinstance(brief.get("loose_surfaces"), dict) and brief.get("input_kind") in ("solid-body", "solid-assembly"):
        # LOOSE-3: never "Solid body" on a model that is mostly loose surfaces
        from meshpipeline.application.loose_surface import input_words
        brief["input_kind_label"] = input_words(brief["loose_surfaces"])
    # NOTE-spec20: a model with hex or mixed parts is named by what will be built
    from meshpipeline.application.model_spec import plan_engine_words

    if brief.get("engine_label") and plan_engine_words(brief.get("model_kinds")):
        brief["engine_label"] = plan_engine_words(brief.get("model_kinds"))
    if brief.get("engine_label") and brief.get("model_reading"):
        # NOTE-spec30: the engine is named once the words are read
        from meshpipeline.application.model_spec import READING_WORDS
        brief["engine_label"] = READING_WORDS

    # The tier always applies, so the brief states it even when defaulted rather than omitting the
    # row. Derived from the declared authority, not a second copy of the default rule.
    from meshpipeline.pipeline.enums import (
        DEFAULT_MESH_FIDELITY,
        MeshFidelitySource,
        fidelity_value_text,
    )
    requested = brief.get("mesh_fidelity")
    brief["mesh_fidelity_label"] = fidelity_value_text(
        effective=requested or DEFAULT_MESH_FIDELITY,
        source=MeshFidelitySource.USER if requested else MeshFidelitySource.DEFAULT)


def labelled(brief: dict[str, Any]) -> dict[str, Any]:
    """A copy of the brief with its display labels (_add_display_labels, which adds them in place). Pure."""
    out = dict(brief)
    _add_display_labels(out)
    return out


def loose_said(brief: dict[str, Any]) -> str | None:
    """How build_checks says a model of loose surfaces is meshed for flow around it (loose_surface.meshed_words of the
    brief's engine), when it says so: a mostly-loose model for external flow; None when it does not, or when the words
    could not be made (brief_checks.checks_of then says the gate could not be evaluated). Pure."""
    if not (brief.get("loose_surfaces") and str(brief.get("purpose")) == "external_cfd"):
        return None
    try:
        from meshpipeline.application.loose_surface import meshed_words
        return meshed_words(str(brief.get("engine")))
    except Exception:  # noqa: BLE001 - checks_of: the gate could not be evaluated
        return None


__all__ = ["labelled", "loose_said"]
