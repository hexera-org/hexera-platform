# Responsibility: WHAT CASE THE CONVERSATION DECLARED (split out of agents/intake/agent.py, text unchanged): the
#   (purpose, input kind) the user confirmed on the stage, whether a whole thermal model was confirmed, and the case a
#   flow's own words settle when no stage was confirmed.
# Boundaries: pure over the conversation's messages.
# Collaborates with: agents/intake/agent.py (which imports these names back), application/geometry_confirmation.py,
#   application/purpose_map.py.
"""WHAT CASE THE CONVERSATION DECLARED (see agents/intake/agent.py for the turn that reads it)."""
from __future__ import annotations

from collections.abc import Mapping


def case_from_words(state_messages) -> tuple[str, str]:
    """(purpose, input kind) a flow's words settle on their own - "external flow around this tail plane" is
    external CFD on the part's surface - else ("", "")."""
    from meshpipeline.application import purpose_map as pm

    try:
        reading = pm.reading_for([m for m in state_messages or [] if isinstance(m, Mapping)])
    except Exception:  # noqa: BLE001 - words that cannot be read rank nothing
        return "", ""
    if reading.route == pm.ROUTE_FLOW and reading.topology in ("external", "internal"):
        return f"{reading.topology}_cfd", "body-surface"
    return "", ""


def declared_case(state_messages) -> tuple | None:
    from meshpipeline.application.geometry_confirmation import declared_case
    return declared_case(state_messages)


def thermal_declared(state_messages) -> bool:
    """Whether the user confirmed a whole thermal model on its panel - and the chat has not since
    restated what the file is (then the declared case no longer stands, and neither does this)."""
    from meshpipeline.application.geometry_confirmation import thermal_declared
    return thermal_declared(state_messages) and declared_case(state_messages) is not None


__all__ = ["case_from_words", "declared_case", "thermal_declared"]
