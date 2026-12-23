# Responsibility: The judge's other candidates made while the first is (shell_adapter._Beside): the same meshes as one after
# another, one that stops at a place made in its turn, and nothing left running.
"""The candidates of a judged shell mesh, side by side."""
from __future__ import annotations

import os
import time

import pytest

pytest.importorskip("OCP")
pytest.importorskip("gmsh")

from meshpipeline.engines import mesh_requirements as MR  # noqa: E402
from meshpipeline.engines import shell_repair as REP  # noqa: E402
from meshpipeline.engines import shell_spot as SPOT  # noqa: E402
from meshpipeline.engines.gmsh import shell_adapter as SA  # noqa: E402

KW = {"mm_per_unit": 1.0, "log": None, "target": None, "correction": 1.0}


@pytest.fixture(autouse=True)
def _room(monkeypatch):
    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "4")
    monkeypatch.setattr(SPOT, "BESIDE", [False])


def _asked() -> dict:
    e = MR.empty()
    return {**e, "sizes": {**(e.get("sizes") or {}), "global_mm": 5.0}, "features": [{"kind": "bend", "rows": 3}]}


def _finished(monkeypatch, fn):
    monkeypatch.setattr(SA, "_finished", lambda brep, record, *, requirements, allowed, **kw: fn(requirements))


def test_the_other_candidates_are_made_while_the_first_is(monkeypatch, tmp_path):
    here = os.getpid()

    def made(req):
        time.sleep(1.0)
        return {"plain": req != _asked(), "classic": SA.FORCE_CLASSIC, "here": os.getpid() == here}, {}
    _finished(monkeypatch, made)
    monkeypatch.setattr(SA.SR, "plain", lambda req: {**req, "features": []})
    t0 = time.monotonic()
    b = SA._Beside("x.brep", {}, _asked(), 60.0, KW, str(tmp_path))
    first = SA._finished_as("x.brep", {}, (_asked(), True, False), 60.0, KW)
    plain, classic = b.take(SA.JUDGED_PLAIN), b.take(SA.JUDGED_CLASSIC)
    assert time.monotonic() - t0 < 2.5, "one after another they take three seconds"
    assert first[0] == {"plain": False, "classic": False, "here": True}
    assert plain[0] == {"plain": True, "classic": False, "here": False}
    assert classic[0] == {"plain": False, "classic": True, "here": False}
    assert b.take(SA.JUDGED_PLAIN) is None and not SA.FORCE_CLASSIC and REP.REPAIR_BAND


def test_one_that_stops_at_a_face_asks_nothing_and_is_made_in_its_turn(monkeypatch, tmp_path):
    told = tmp_path / "asked"
    monkeypatch.setattr(SPOT, "ANSWER", [lambda *a: told.write_text("asked") and {"how": "give_up", "why": "x"}])
    SPOT.begin(tmp_path / "s")

    def made(_req):
        SPOT.ask({"stage": "faces", "why": "held", "key": "k", "faces": ["Mid_1"], "cad_faces": [], "area_mm2": 1.0})
    _finished(monkeypatch, made)
    b = SA._Beside("x.brep", {}, _asked(), 60.0, KW, str(tmp_path))
    assert b.kids and all(b.take(n) is None for n in list(b.kids)) and not told.exists() and not SPOT.STATE["tries"]
    SPOT.begin(None)


def test_nothing_of_them_is_left_running(monkeypatch, tmp_path):
    _finished(monkeypatch, lambda _req: time.sleep(600))
    b = SA._Beside("x.brep", {}, _asked(), 60.0, KW, str(tmp_path))
    procs = [p for p, _o in b.kids.values()]
    assert procs and all(p.is_alive() for p in procs)
    b.stop()
    assert not any(p.is_alive() for p in procs) and not b.kids


def test_a_machine_with_no_core_to_spare_makes_them_one_after_another(monkeypatch, tmp_path):
    monkeypatch.setenv("HEXERA_SHELL_WORKERS", "1")
    assert not SA._Beside("x.brep", {}, _asked(), 60.0, KW, str(tmp_path)).kids
