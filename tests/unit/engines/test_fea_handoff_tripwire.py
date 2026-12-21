# Responsibility: Verify Opus's shell hand-off never trips the Opus tripwire (wave 9 decision 2): the state
#   engines/fea_engineer gives the kept shell route (engines/fea_driver.drive) carries the recorded hand-off, so
#   pipeline/opus_run.owns reads the shell route's from the route's first line; the tripwire sits at the top of
#   fea_driver.drive, before the surface / closed-skin runs; and the reverse hand-off (fea_driver.solid_instead) carries
#   its hand-off into Opus's drive too.
# Boundaries: a real staged bracket and the real FE.drive -> FD.drive hand-off with TRIPWIRE_RAISES on (the unit tier's
#   autouse fixture); Opus's turn is stood in for, and the kept route is stopped at its first step after the tripwire.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

pytest.importorskip("gmsh")


class _Reached(Exception):
    """The kept route got past its tripwire to its first step."""


@pytest.fixture
def staged(tmp_path, monkeypatch):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import Recorded, checker_passes
    from tests.unit.engineer.test_engineer_live import _stage

    from meshpipeline.contracts import narration
    from meshpipeline.engineer import ports
    from meshpipeline.pipeline import engine_select as ES

    async def asay(publish, text, *, op_id="", quoted=()):
        return True

    async def say_chosen(job_id, name, why, *, op_id):
        return None
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr(ES, "say_chosen", say_chosen)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": Recorded([]))
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
    ws = tmp_path / "ws"
    _stage(SP.bracket_with_holes(tmp_path), ws)
    return ws


def _opus_state() -> dict:
    """An FEA solid run as the run's start records it: Opus's (pipeline/engine_select, RUN_OWNER)."""
    from meshpipeline.pipeline import opus_run as OR
    return {"purpose": "structural", OR.RUN_OWNER: OR.OWNER_OPUS, "job_id": "j1",
            "user_notes": [{"text": "Mesh it as a shell.", "source": "chat", "turn": 1}]}


def test_opus_shell_hand_off_reaches_the_kept_route_without_tripping(staged, monkeypatch):
    from tests.unit.engineer.test_engineer_live import _Run

    from meshpipeline.engineer.session import EngineerSession, TurnOutcome
    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.pipeline import opus_run as OR
    assert OR.TRIPWIRE_RAISES and OR.owns(_opus_state())
    got: dict = {}

    async def turn(self, words, **kw):
        self.t = {"best": None}
        return TurnOutcome(messages=["This sheet part reads as a shell."], handoff={"mesh_as": "shell"})

    def first_step(ws, state):
        got["state"] = state
        raise _Reached
    monkeypatch.setattr(EngineerSession, "turn", turn)
    monkeypatch.setattr(FD, "keep_spec", first_step)
    with pytest.raises(_Reached):
        asyncio.run(FE.drive(staged, _opus_state(), job_id="j1", publish=SimpleNamespace(), run=_Run()))
    # the real FD.drive ran past its entry tripwire: the hand-off rides on its state, so the run is the shell route's
    state = got["state"]
    assert state["fea_mesh_as"] == "shell" and state[OR.RUN_OWNER] == OR.OWNER_OPUS
    assert state[OR.HANDOFF_KEY] == {"mesh_as": "shell", "by": "engineer_handoff",
                                     "why": "the user's words ask for a shell"}
    assert OR.owns(state) is False and OR.FIRED == []
    # the same record the executor puts on the run's state later (handoff_patch)
    assert OR.handoff_of(staged) == state[OR.HANDOFF_KEY]


def test_the_tripwire_is_the_first_thing_the_kept_route_does(staged, monkeypatch):
    # an Opus state without the hand-off (what the hand-off used to pass) trips at drive's entry - before the surface
    # and closed-skin runs, which read the notes - and nothing of the kept route runs
    from tests.unit.engineer.test_engineer_live import _Run

    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.pipeline import opus_run as OR
    ran: list = []
    monkeypatch.setattr(FD, "keep_spec", lambda ws, state: ran.append("keep_spec"))
    monkeypatch.setattr(FD.TIMES, "start", lambda ws: ran.append("times"))
    with pytest.raises(OR.OpusTripwire):
        asyncio.run(FD.drive(staged, {**_opus_state(), "fea_mesh_as": "shell"}, job_id="j1",
                             publish=SimpleNamespace(), run=_Run()))
    assert ran == []
    OR.FIRED.clear()      # (tripped on purpose)


def test_the_shell_route_s_solid_instead_carries_its_hand_off_into_opus_drive(staged, monkeypatch):
    # the reverse direction: a kept shell run handed to Opus as a solid (NODE-2) is Opus's from Opus's first line
    from tests.unit.engineer.test_engineer_live import _Run

    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.pipeline import opus_run as OR
    got: dict = {}

    async def opus_drive(ws, state, **kw):
        got["state"] = state
        return True, "ok", None
    monkeypatch.setattr(FE, "drive", opus_drive)
    kept = {"purpose": "structural", "fea_mesh_as": "shell", OR.RUN_OWNER: OR.OWNER_KEPT}
    asyncio.run(FD.solid_instead(staged, kept, why="the walls could not be measured", job_id="j1",
                                 publish=SimpleNamespace(), run=_Run()))
    state = got["state"]
    assert state[OR.HANDOFF_KEY] == {"mesh_as": "solid", "by": FD.SOLID_INSTEAD,
                                     "why": "the walls could not be measured"}
    assert OR.owns(state) is True and OR.handoff_of(staged) == state[OR.HANDOFF_KEY]
