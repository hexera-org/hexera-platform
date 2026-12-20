# Responsibility: Verify ENG-10 never moves the AI mesh engineer's CFD run off the hex core: the run starts on bodyfit
#       (engines/cfd_engineer.start_engine, engine_source suggested_confirmed) and Opus reads the user's words itself,
#       so notes asking for a layer stack's total thickness, a cell growth or a size in a named place - none of which
#       the hex core's rule table sets - keep it there. A CFD engine the system picked for a run nobody else drives
#       still moves for them, as before.
# Boundaries: pipeline/engine_select (engine_for_asks, node_engine_select); the notes reading, the able engines and the
#       publishing are stubbed; engines/cfd_requirements.steer decides as it does in production.
from __future__ import annotations

import asyncio

import pytest
from tests.unit.engines.test_cfd_requirements import _read

from meshpipeline.engines import cfd_requirements as CR
from meshpipeline.engines import mesh_requirements as MR

ABLE = ["bodyfit", "snappy", "cfmesh"]

#: three asks the hex core's rule table has no setting for (cfd_requirements._cannot), each a typed number
ASKS = {
    "layer stack total thickness": {
        "notes": "layers 3 mm thick in total",
        "layers": [{"what": "total_thickness", "value": 3, "unit": "mm", "quote": "layers 3 mm thick in total"}]},
    "cell growth": {
        "notes": "cells grow by 1.1",
        "sizes": [{"what": "growth", "value": 1.1, "unit": "none", "quote": "cells grow by 1.1"}]},
    "size in a named place": {
        "notes": "2 mm cells around the wing",
        "local": [{"where": "the wing", "what": "size", "value": 2, "unit": "mm", "quote": "2 mm cells around the wing"}]},
}


def _section(ask: dict):
    fields = {k: v for k, v in ask.items() if k != "notes"}
    return MR.section("used", requirements=_read(ask["notes"], **fields)[0])


def _opus_run(ask: dict, **over) -> dict:
    # the engineer's run as the pipeline starts it: bodyfit pinned by start_engine, the system's suggestion confirmed
    return {"job_id": "j-opus-asks", "purpose": "external_cfd", "engine": "bodyfit",
            "engine_source": "suggested_confirmed",
            "user_notes": [{"text": ask["notes"], "source": "console"}],
            "engine_ladder": {"order": list(ABLE)}, **over}


@pytest.fixture
def ES(monkeypatch):
    from meshpipeline.engines import meshing_standard as MS
    from meshpipeline.pipeline import engine_fallback as lad
    from meshpipeline.pipeline import engine_select as es
    said: list[str] = []
    current: dict = {}

    async def _decide(*_a, **_k):
        return current["sec"]

    async def _pub(_job, text, _op):
        said.append(text)

    async def _seed(*_a, **_k):
        return {}
    monkeypatch.setattr(MS, "decide", _decide)
    monkeypatch.setattr(lad, "able_engines", lambda *_a, **_k: list(ABLE))
    monkeypatch.setattr(es, "_publish", _pub)
    monkeypatch.setattr(es, "_measured_ladder", _seed)
    monkeypatch.setattr(es, "_log_selection", lambda *_a, **_k: None)
    es.said, es.current = said, current
    return es


@pytest.mark.parametrize("name", sorted(ASKS))
def test_the_engineers_cfd_run_stays_on_the_hex_core_whatever_the_notes_ask(ES, name):
    ask = ASKS[name]
    ES.current["sec"] = _section(ask)
    # the rule would move a system pick for these words: the hex core's table has no setting for them
    assert CR.steer(ES.current["sec"], "bodyfit", ABLE)["engine"] != "bodyfit", name
    # ...but the run is Opus's: it reads the words itself, so nothing moves and nothing is said
    assert asyncio.run(ES.engine_for_asks(_opus_run(ask), "bodyfit")) == {}
    assert asyncio.run(ES.node_engine_select(_opus_run(ask))) == {}
    # flow through a part is the engineer's too
    assert asyncio.run(ES.engine_for_asks(_opus_run(ask, purpose="internal_cfd"), "bodyfit")) == {}
    assert ES.said == []


def test_only_a_kept_route_s_flow_run_still_moves_for_the_asks(ES, monkeypatch):
    from meshpipeline.pipeline import engine_fallback as lad
    monkeypatch.setattr(lad, "able_engines", lambda *_a, **_k: ["vmtk", "snappy", "cfmesh"])
    ask = ASKS["size in a named place"]
    ES.current["sec"] = _section(ask)
    # on Opus's run - whichever engine it is on - no rule moves it for the words (clean-out wave 2, R/D3)
    assert asyncio.run(ES.engine_for_asks(_opus_run(ask, engine="vmtk", purpose="internal_cfd"), "vmtk")) == {}
    # a kept route's run (a 2D flow on gmsh, read as kept by the real gate - never a forged owner) keeps ENG-10
    from meshpipeline.pipeline import opus_run
    monkeypatch.setattr(lad, "able_engines", lambda *_a, **_k: ["gmsh", "cfmesh"])
    st = _opus_run(ask, engine="gmsh", purpose="internal_cfd", dimensionality="2D")
    st = {**st, opus_run.RUN_OWNER: opus_run.owner_of({k: v for k, v in st.items() if k != opus_run.RUN_OWNER})}
    assert st[opus_run.RUN_OWNER] == opus_run.OWNER_KEPT
    up = asyncio.run(ES.engine_for_asks(st, "gmsh"))
    assert up["engine"] == "cfmesh" and up["engine_ladder"]["asks"]["from"] == "gmsh"
