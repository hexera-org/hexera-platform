# Responsibility: Verify a triangle file that does not close is Opus's to tell and settle on an FEA run: no fixed-words
#   stop before Opus is asked - the surface is read, the reason is a turn fact, and every build says it.
# Boundaries: a real staged part and the real FE.drive with Opus's run state (pipeline/opus_run RUN_OWNER) and the unit
#   tier's tripwire on; Opus's turn is stood in for (EngineerSession.turn patched), the models are recorded.
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import numpy as np
import pytest

pytest.importorskip("gmsh")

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


def _drive(ws, state, turn, monkeypatch):
    from tests.unit.engineer.test_engineer_live import _Run

    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.engines import fea_engineer as FE
    from meshpipeline.pipeline import opus_run as OR
    assert OR.TRIPWIRE_RAISES and OR.owns(state)
    monkeypatch.setattr(EngineerSession, "turn", turn)
    return asyncio.run(FE.drive(ws, state, job_id="j1", publish=SimpleNamespace(), run=_Run()))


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
    assert "open STEP surface can be meshed as a thin sheet" in seen["facts"]
    assert seen["words"] == "Mesh it as a shell."
    assert not [t for op, t in said if op == FE.OP_STOPPED]
    # every build says the same reason, nothing meshed
    assert not seen["build"].ok and "too open to wrap" in seen["build"].error
