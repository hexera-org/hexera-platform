# Responsibility: Verify a triangle file that does not close is Opus's to tell and settle on an FEA run (Areen, 22 Dec):
#   where it is open is a turn fact, nothing is filled or wrapped unless Opus chose it - in the run, or in the talk before
#   it - what it chose is carried out and told, and no stop in fixed words comes before Opus.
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
def _open_box(corner: bool = False):
    """The triangles of a 100 x 50 x 20 mm box, in metres, with no lid - or its lid on and one corner cut off, a hole that is
    not flat."""
    from meshpipeline.cad import triangle_solid as TS
    v = np.array([[0, 0, 0], [.1, 0, 0], [.1, .05, 0], [0, .05, 0],
                  [0, 0, .02], [.1, 0, .02], [.1, .05, .02], [0, .05, .02]], float)
    quads = [(0, 3, 2, 1), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7), *([(4, 5, 6, 7)] if corner else [])]
    t = np.array([v[[a, b, c]] for q in quads for a, b, c in ((q[0], q[1], q[2]), (q[0], q[2], q[3]))])
    if corner:
        for _ in range(3):                             # (each triangle in four, so the corner is a small one)
            m = [(t[:, i] + t[:, (i + 1) % 3]) / 2 for i in range(3)]
            t = np.concatenate([np.stack(x, axis=1) for x in ((t[:, 0], m[0], m[2]), (m[0], t[:, 1], m[1]),
                                                              (m[2], m[1], t[:, 2]), (m[0], m[1], m[2]))])
        t = t[~(np.linalg.norm(t, axis=2) < 1e-9).any(axis=1)]
    return TS.weld(t)[0][TS.weld(t)[1]]


def _open_triangle_file(ws, corner: bool = False):
    """It staged as the product stages a triangle file."""
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.cad.stl_io import write_stl_binary
    ws.mkdir(parents=True, exist_ok=True)
    write_stl_binary(ws / TS.SURFACE_FILE, _open_box(corner))
    return ws


SIZE = {"id": "C1", "op": "size", "where": ["all"], "size_mm": 6}
#: straight-sided elements: these are about the file being closed, and an element that folds when curved is a stop of its own
STRAIGHT = {"id": "C2", "op": "elements", "kind": "tetrahedra", "order": 1}
#: words that would name the answer
HINTS = ("should", "best", "recommend", "upload it", "STEP")


def test_an_open_triangle_file_is_a_fact_opus_reads_and_nothing_is_done_to_it(tmp_path, said, monkeypatch):
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_engineer as FE
    ws = _open_triangle_file(tmp_path / "ws")
    drawn = (ws / TS.SURFACE_FILE).read_bytes()
    seen: dict = {}

    async def turn(self, words, **kw):
        # (the run's facts ride in the turn's fact slot, never on the user's words: wave 12 decision 1)
        seen["words"], seen["facts"] = words, kw.get("pressed") or ""
        seen["part"] = self._ensure_scene().summary()
        seen["build"] = self._route().build(self.dir, "b1", [])
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["Your STL has no lid."])
    ok, _m, _o = _drive(ws, _opus_state(), turn, monkeypatch)
    assert not ok and seen["words"] == "Mesh it as a shell."
    # where it is open, in millimetres, in the turn's facts and with the part as the talk reads it
    hole = seen["part"]["does_not_close"]["holes"][0]
    assert hole["at_mm"] == [50, 25, 20] and hole["flat"] and hole["width_mm"] == pytest.approx(111.8034, abs=1e-3)
    assert seen["part"]["does_not_close"]["open_edges"] == 4
    assert '"open_edges": 4' in seen["facts"] and "read_cad_again" in seen["facts"] and "script" in seen["facts"]
    assert not [h for h in HINTS if h in seen["facts"]]
    # nothing said or done by code: the file as it was drawn, and a build that stops
    assert not [t for op, t in said if op in (FE.OP_STOPPED, FE.OP_TRIANGLES) and "no lid" not in t]
    assert (ws / TS.SURFACE_FILE).read_bytes() == drawn and not (ws / TS.SOLID_FILE).exists()
    rec = json.loads((ws / TS.RECORD_FILE).read_text())
    assert not rec["closed"] and rec["mended"] is None and rec["wrapped"] is None
    assert not seen["build"].ok


@pytest.mark.parametrize("corner,choice,mm3", [
    (False, {"close": "fill"}, 1e5), (True, {"close": "fill"}, 1e5), (True, {"close": "wrap", "distance_mm": 6.0}, None)],
    ids=["no_lid_filled", "not_flat_filled", "wrapped"])
def test_the_way_opus_chose_is_carried_out_and_told(tmp_path, said, monkeypatch, corner, choice, mm3):
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_driver as FD
    if corner and choice["close"] == "fill":
        pytest.importorskip("manifold3d")                # (what closes a hole that is not flat across its own edge)
    ws = _open_triangle_file(tmp_path / "ws", corner)
    drawn = (ws / TS.SURFACE_FILE).read_bytes()
    seen: dict = {}

    async def turn(self, words, **kw):
        seen["did"] = await self._t_read_cad_again({**choice, "why": "x"}, None)
        seen["build"] = self._route().build(self.dir, "b1", [SIZE, STRAIGHT])
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["done"])
    _drive(ws, _opus_state(), turn, monkeypatch)
    assert "refused" not in seen["did"], seen["did"]
    assert seen["build"].ok, seen["build"].error
    assert any("Where it was open: " in n for n in seen["build"].notes), seen["build"].notes      # (in the mesh's own facts)
    rec = json.loads((ws / TS.RECORD_FILE).read_text())
    assert rec["closed"] and rec["choice"] == choice and (ws / TS.UPLOADED_STL).read_bytes() == drawn
    assert FD.staged_solid(ws) == ws / TS.SOLID_FILE
    if mm3:
        assert rec["volume_m3"] * 1e9 == pytest.approx(mm3, rel=5e-3)
    else:
        assert rec["volume_m3"] * 1e9 > 1e5 and "6 mm outside" in seen["did"]["done_to_the_file"]
    # told: Opus reads what was done with its numbers, and it stays on the result
    from meshpipeline.contracts.user_notes import read_remarks
    assert ("(50, 25, 20) mm" if not corner else "Where it was open: ") in seen["did"]["done_to_the_file"]
    assert [r for r in read_remarks(ws, raw=True) if r["text"] == " ".join(rec["words"])]


def test_a_way_that_does_not_close_it_changes_nothing_and_says_why(tmp_path, said, monkeypatch):
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.engineer.session import TurnOutcome
    ws = _open_triangle_file(tmp_path / "ws")
    before, seen = {}, {}

    async def turn(self, words, **kw):
        before.update({p.name: p.read_bytes() for p in ws.iterdir() if p.is_file()})
        seen["wrap"] = await self._t_read_cad_again({"close": "wrap", "distance_mm": 1.0, "why": "x"}, None)
        seen["after"] = {p.name: p.read_bytes() for p in ws.iterdir() if p.is_file()}
        seen["no"] = [(await self._t_read_cad_again({**a, "why": "x"}, None))["refused"] for a in (
            {"close": "wrap"}, {"close": "fill", "distance_mm": 2}, {"heal": True}, {"surface": "triangles"}, {"close": "none"})]
        seen["reading"] = dict(self.s.get("reading") or {})
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["done"])
    _drive(ws, _opus_state(), turn, monkeypatch)
    assert "wrapped at 1 mm it holds" in seen["wrap"]["refused"] and "as it was before" in seen["wrap"]["refused"]
    assert seen["after"] == before and not (ws / TS.SOLID_FILE).exists() and seen["reading"] == {}
    assert "above 0" in seen["no"][0] and "goes with close wrap" in seen["no"][1]
    assert "does nothing" in seen["no"][2] and "does nothing" in seen["no"][3] and "already" in seen["no"][4]


def _talk(upload, tmp_path, k: float):
    """The talk before Proceed: the upload itself, no staged workspace."""
    from meshpipeline.engineer import part_input as PI
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engineer.session import EngineerSession
    route = GmshFea(str(upload), unit_to_mm=k, threads=2)
    route.part = PI.PartInput(str(upload), PI.SURFACE, k).job()
    s = EngineerSession(tmp_path / "talk", purpose="fea", routes={"gmsh": route}, engineer=None, checker=None)
    s.s["engine"] = "gmsh"
    return s


@pytest.mark.parametrize("wide", [True, False], ids=["a_way_that_closes", "a_wrap_too_thin_here"])
def test_what_opus_chose_in_the_talk_holds_for_the_run_and_nobody_is_asked_twice(tmp_path, said, monkeypatch, wide):
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.cad.stl_io import write_stl_binary
    from meshpipeline.engineer.session import TurnOutcome
    from meshpipeline.engines import fea_engineer as FE
    upload = tmp_path / "upload.stl"
    write_stl_binary(upload, _open_box() * 1000.0)
    drawn = upload.read_bytes()
    s = _talk(upload, tmp_path, 1.0)
    assert s._ensure_scene().summary()["does_not_close"]["holes"][0]["at_mm"] == [50, 25, 20]
    got = asyncio.run(s._t_read_cad_again({"close": "fill", "why": "x"}, None))
    assert "refused" not in got, got
    assert "does_not_close" not in got["part"] and "111.8 mm across" in got["done_to_the_file"].replace("111.803", "111.8")
    assert upload.read_bytes() == drawn and s.s["reading"] == {"close": "fill"}
    reading = dict(s.s["reading"]) if wide else {"close": "wrap", "distance_mm": 1.0}

    ws = _open_triangle_file(tmp_path / "ws")
    seen: dict = {}

    async def turn(self, words, **kw):
        seen["facts"], seen["reading"] = kw.get("pressed") or "", dict(self.s.get("reading") or {})
        seen["build"] = self._route().build(self.dir, "b1", [SIZE, STRAIGHT])
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["done"])
    here = ws / FE.ENGINEER_DIR
    here.mkdir(parents=True)
    held = json.loads((s.dir / "session.json").read_text()) if (s.dir / "session.json").exists() else dict(s.s)
    (here / "session.json").write_text(json.dumps({**held, "reading": reading}, default=str))
    _drive(ws, _opus_state(), turn, monkeypatch)
    rec = json.loads((ws / TS.RECORD_FILE).read_text())
    told = [t for op, t in said if op == FE.OP_TRIANGLES]
    if wide:
        assert rec["closed"] and rec["choice"] == {"close": "fill"} and seen["build"].ok, seen["build"].error
        assert "DOES NOT CLOSE" not in seen["facts"] and len(told) == 1 and "filled" in told[0]
        assert seen["reading"] == {"close": "fill"}
    else:
        assert not rec["closed"] and not told and seen["reading"] == {}
        assert "wrapped at 1 mm it holds" in seen["facts"] and '"open_edges": 4' in seen["facts"]


def test_a_record_kept_before_this_version_still_opens(tmp_path, said, monkeypatch):
    """Version 1 kept why a file could be neither closed nor wrapped, and no places."""
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.engineer.session import TurnOutcome
    ws = _open_triangle_file(tmp_path / "ws")
    (ws / TS.RECORD_FILE).write_text(json.dumps({
        "version": 1, "closed": False, "mended": None, "wrapped": None, "solid": None, "solid_note": "", "words": [],
        "error": "ValueError: the wrap holds 1 mm3, less than the 100 mm3 the triangles show"}))
    seen: dict = {}

    async def turn(self, words, **kw):
        seen["facts"] = kw.get("pressed") or ""
        seen["did"] = await self._t_read_cad_again({"close": "fill", "why": "x"}, None)
        self.t = {"best": None, "ending_by": "engineer"}
        return TurnOutcome(messages=["done"])
    _drive(ws, _opus_state(), turn, monkeypatch)
    assert "the wrap holds 1 mm3" in seen["facts"] and "refused" not in seen["did"]


def test_a_hole_a_new_surface_fills_is_told_with_its_place():
    """fix_spot's resurface on faces that leave a part open (engineer/kernel_surface): the filling is said, never silent."""
    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.engineer import kernel_surface as KS
    xyz, f = TS.weld(_open_box() * 1000.0)
    said: list[str] = []
    KS._group({1: (xyz, f)}, {7: [1]}, 6.0, said, {}, "as_drawn")
    assert said == ["part 7's faces leave its surface open, and that was filled: 111.8 mm across at (50, 25, 20) mm"]
