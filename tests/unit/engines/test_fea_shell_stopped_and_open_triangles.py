# Responsibility: Verify wave 10 decision 5 on Opus's FEA solid run: (R1) a run the kept shell route already stopped on
#   and handed to Opus as a solid tells Opus why as a turn fact, refuses set_engine("shell") and a shell build with
#   that reason, and a shell hand-off that still comes is said plainly ("the shell route already stopped on this part:
#   <why>"), never no_mesh_words; (R2) a triangle file that does not close is Opus's to tell and settle - no fixed-words
#   stop before Opus is asked: the surface is read, the reason is a turn fact, every build says it, and Opus may hand it
#   to the kept shell route, which is reached past its tripwire.
# Boundaries: a real staged part and the real FE.drive with Opus's run state (pipeline/opus_run RUN_OWNER) and the unit
#   tier's tripwire on; Opus's turn is stood in for (EngineerSession.turn patched), the models are recorded; the kept
#   route is stopped at its first step after its tripwire.
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("gmsh")

WHY = "the walls could not be measured (ValueError)"


class _Reached(Exception):
    """The kept route got past its tripwire to its first step."""


@pytest.fixture
def said(monkeypatch):
    from tests.unit.engineer.recorded import Recorded, checker_passes

    from meshpipeline.contracts import narration
    from meshpipeline.engineer import ports
    from meshpipeline.pipeline import engine_select as ES
    lines: list[tuple[str, str]] = []

    async def asay(publish, text, *, op_id="", quoted=()):
        lines.append((op_id, text))
        return True

    async def say_chosen(job_id, name, why, *, op_id):
        return None
    monkeypatch.setattr(narration, "asay", asay)
    monkeypatch.setattr(ES, "say_chosen", say_chosen)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": Recorded([]))
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())
    return lines


@pytest.fixture
def bracket(tmp_path):
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.test_engineer_live import _stage
    ws = tmp_path / "ws"
    _stage(SP.bracket_with_holes(tmp_path), ws)
    return ws


def _opus_state(**more) -> dict:
    from meshpipeline.pipeline import opus_run as OR
    return {"purpose": "structural", OR.RUN_OWNER: OR.OWNER_OPUS, "job_id": "j1",
            "user_notes": [{"text": "Mesh it as a shell.", "source": "chat", "turn": 1}], **more}


def _handed_back_state() -> dict:
    """The state fea_driver.solid_instead gives Opus after the kept shell route stopped (NODE-2)."""
    from meshpipeline.pipeline import opus_run as OR
    return _opus_state(fea_mesh_as="solid", **{OR.SOLID_INSTEAD_KEY: WHY,
                                               OR.HANDOFF_KEY: {"mesh_as": "solid", "by": OR.SOLID_INSTEAD_KEY,
                                                                "why": WHY}})


def _drive(ws, state, turn, monkeypatch):
    from tests.unit.engineer.test_engineer_live import _Run

    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.pipeline import opus_run as OR
    assert OR.TRIPWIRE_RAISES and OR.owns(state)
    monkeypatch.setattr(EngineerSession, "turn", turn)
    return asyncio.run(FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run()))


# ------------------------------------------------------------------------------------------------------------ R1
def test_a_part_the_shell_route_stopped_on_is_told_to_opus_and_shell_is_refused(bracket, said, monkeypatch):
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_engineer as FE
    seen: dict = {}

    async def turn(self, words, **kw):
        # (the run's facts ride in the turn's fact slot, never on the user's words: wave 12 decision 1)
        seen["words"], seen["facts"] = words, kw.get("pressed") or ""
        seen["set_engine"] = self._t_set_engine({"engine": "shell", "as_asked": True}, {})
        seen["stopped"] = self.shell_stopped
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["The shell route stopped on this part, so this run meshes it as a solid."])
    ok, _m, _o = _drive(bracket, _handed_back_state(), turn, monkeypatch)
    assert not ok
    assert FE.SHELL_STOPPED_FACT.format(why=WHY) in seen["facts"] and seen["stopped"] == WHY
    assert seen["set_engine"] == {"refused": f"the shell route already stopped on this part: {WHY}. This run is a "
                                             "solid: set_engine to a solid mesher and build, or tell the user plainly "
                                             "what happened"}


def test_a_shell_build_on_such_a_run_is_refused_with_the_reason(tmp_path):
    from meshpipeline.engineer.session import EngineerSession
    s = EngineerSession(tmp_path / "run", purpose="fea", routes={"gmsh": SimpleNamespace()}, engineer=None,
                        checker=None)
    s.s["engine"] = "shell"
    s.t = {**getattr(s, "t", {}), "echo": True, "builds": [], "picks": []}
    out = SimpleNamespace(handoff=None)
    s.shell_stopped = WHY
    got = asyncio.run(s._t_build({}, out))
    assert got == {"refused": s._shell_stopped_why()} and WHY in got["refused"] and out.handoff is None
    # with no stop recorded, the same build hands over as before
    s.shell_stopped = ""
    got = asyncio.run(s._t_build({}, out))
    assert "handed_over" in got[0] and out.handoff["route"] == "shell"


def test_a_shell_hand_off_that_still_comes_is_said_plainly_never_no_mesh_words(bracket, said, monkeypatch):
    from meshpipeline.engineer.session import TurnOutcome, no_mesh_words
    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.engines import fea_engineer as FE
    ran: list = []

    async def kept_drive(*a, **k):
        ran.append("shell route")
        return True, "", None
    monkeypatch.setattr(FD, "drive", kept_drive)

    async def turn(self, words, **kw):
        self.t = {"best": None}
        return TurnOutcome(messages=["This reads as a shell."], handoff={"mesh_as": "shell"})
    ok, _m, _o = _drive(bracket, _handed_back_state(), turn, monkeypatch)
    assert not ok and ran == []
    stops = [t for op, t in said if op == FE.OP_STOPPED]
    assert stops == [FE.shell_stopped_words(WHY)]
    assert stops[0].startswith(f"The shell route already stopped on this part: {WHY}.")
    assert stops[0] != no_mesh_words({}, {}) and "No mesh could be built" not in stops[0]


# ------------------------------------------------------------------------------------------------------------ R2
def _open_triangle_file(ws):
    """An STL that does not close (a box with no lid), staged as the product stages a triangle file, with the triangle
    record cad/triangle_solid.stage writes when it can neither close nor wrap it."""
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.cad.stl_io import write_stl_binary
    ws.mkdir(parents=True, exist_ok=True)
    v = np.array([[0, 0, 0], [.1, 0, 0], [.1, .05, 0], [0, .05, 0],
                  [0, 0, .02], [.1, 0, .02], [.1, .05, .02], [0, .05, .02]], float)
    tris = []
    for a, b, c, e in ((0, 3, 2, 1), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7)):
        tris += [v[[a, b, c]], v[[a, c, e]]]
    write_stl_binary(ws / TS.SURFACE_FILE, np.array(tris))
    (ws / TS.RECORD_FILE).write_text(json.dumps({
        "version": TS.VERSION, "closed": False, "mended": None, "wrapped": None, "solid": None, "solid_note": "",
        "words": [], "error": "ValueError: the wrap holds 1 mm3, less than the 100 mm3 the triangles show: the "
                              "surface is too open to wrap into the part"}))
    return ws


def test_an_open_triangle_file_is_opus_s_to_tell_never_a_fixed_stop(tmp_path, said, monkeypatch):
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_engineer as FE
    ws = _open_triangle_file(tmp_path / "ws")
    seen: dict = {}
    ending = "Your STL does not close, so no solid mesh can be built from it. Upload it closed, or as a STEP."

    async def turn(self, words, **kw):
        # (the run's facts ride in the turn's fact slot, never on the user's words: wave 12 decision 1)
        seen["words"], seen["facts"] = words, kw.get("pressed") or ""
        route = self.routes["gmsh"]
        seen["build"] = route.build(self.dir, "b1", [])
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=[ending])
    ok, _m, _o = _drive(ws, _opus_state(), turn, monkeypatch)
    assert not ok
    # Opus was asked: the reason is its turn fact, no fixed words were said before it
    assert "does NOT close into a solid" in seen["facts"] and "too open to wrap" in seen["facts"]
    assert "set_engine shell" in seen["facts"]
    assert seen["words"] == "Mesh it as a shell."
    assert not [t for op, t in said if op == FE.OP_STOPPED]
    # every build says the same reason, nothing meshed
    assert not seen["build"].ok and "too open to wrap" in seen["build"].error


def test_opus_may_hand_an_open_triangle_file_to_the_kept_shell_route(tmp_path, said, monkeypatch):
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_driver as FD
    from meshpipeline.pipeline import opus_run as OR
    ws = _open_triangle_file(tmp_path / "ws")
    got: dict = {}

    async def turn(self, words, **kw):
        got["set_engine"] = self._t_set_engine({"engine": "shell", "as_asked": True}, {})
        self.t = {"best": None}
        return TurnOutcome(messages=["This surface reads as a shell."], handoff={"mesh_as": "shell"})

    def first_step(ws_, state):
        got["state"] = state
        raise _Reached
    monkeypatch.setattr(FD, "keep_spec", first_step)
    with pytest.raises(_Reached):
        _drive(ws, _opus_state(), turn, monkeypatch)
    assert "refused" not in got["set_engine"]
    assert got["state"]["fea_mesh_as"] == "shell" and OR.owns(got["state"]) is False and OR.FIRED == []
