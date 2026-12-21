# Responsibility: Pin wave 11 (re-audit 10, contracts_cad D3-D7, application_b D1-D2): text the application sends to
# a model carries no product "we / our / us" (allowed only in support / infra lines) and no fixed cfMesh framing.
# Boundaries: module constants and pure text builders; no model call.
from __future__ import annotations

import re

WE = re.compile(r"\b(we|our|ours|us)\b", re.I)


def test_the_said_kind_prompt_speaks_for_no_one() -> None:
    from meshpipeline.contracts import said_kind
    assert not WE.search(said_kind.SYSTEM), WE.findall(said_kind.SYSTEM)
    assert "an offer the application made" in said_kind.SYSTEM


def test_the_notes_marks_and_context_speak_for_no_one() -> None:
    from meshpipeline.contracts import user_notes as U
    assert not WE.search(U.COUNTS_BEFORE_MARK)
    block = U.context_block([{"text": "it is a bracket"}], consumer="reviewer")
    assert "what the user said about their simulation" in block and not WE.search(block)


def test_the_web_search_distiller_is_framed_for_any_meshing_agent() -> None:
    from meshpipeline.agent_tools.shared import web_search
    assert "cfMesh" not in web_search._DISTILL_SYSTEM and "meshing agent" in web_search._DISTILL_SYSTEM


def test_the_held_wall_notes_speak_for_no_one() -> None:
    from meshpipeline.application import mesh_lookup as ML
    assert not WE.search(ML.PLAN_WALL_HELD_NOTE), ML.PLAN_WALL_HELD_NOTE
    assert not WE.search(ML.WALL_HELD_BUILT_NOTE), ML.WALL_HELD_BUILT_NOTE
