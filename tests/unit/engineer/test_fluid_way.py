"""The fluid inside a part found another way because Opus chose it (engineer/fluid_way): staged in a folder of its own from
the run's inputs, that way alone, with the stop left standing and the reason said where it fails too."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from meshpipeline.engineer import cfd_wall as CW
from meshpipeline.engineer import fluid_way as WAY
from meshpipeline.engineer.routes import hexcore_internal as HI
from meshpipeline.engines.bodyfit import internal as I
from meshpipeline.engines.workspace_facts import FLUID_WAY_FILE, read_fluid_way

WRAP = {"op": "fix_wall", "how": "wrap", "size_mm": 2.0, "id": "c1", "base": "b1"}
AGAIN = {"op": "fix_wall", "how": "again", "by": "part_triangles", "id": "c2", "base": "b1"}


def test_the_last_way_asked_for_is_the_one_and_an_unknown_one_is_none():
    assert WAY.of([]) is None and WAY.of([{"op": "fix_wall", "how": "faces"}]) is None
    assert WAY.of([WRAP, AGAIN]) is AGAIN and WAY.of([AGAIN, WRAP]) is WRAP
    assert WAY.of([{"op": "fix_wall", "how": "again", "by": "something else"}]) is None
    assert WAY.way(WRAP) == {"how": "wrap", "size_mm": 2.0} and WAY.way(AGAIN) == {"how": "part_triangles"}


def _route(run: Path, **more):
    base = run / "staged"
    base.mkdir(parents=True)
    (base / "input.stl").write_text("solid x\nendsolid x\n")
    (base / I.STAGED_FLUID).write_text("{}")                 # the run's own fluid is no input of the new one
    return SimpleNamespace(name="hexcore_internal", base=str(base), cad=None, k=1.0, threads=2, job_id="t",
                           state={"intake_patches": [{"name": "in", "type": "inlet"}]}, _staged_base=lambda d: (str(base), ""), **more)


@pytest.fixture
def staged(monkeypatch):
    """The staging itself: what it was given, and the answer it gives."""
    got = SimpleNamespace(ways=[], answer={"ok": True})

    async def stage_fluid(ws, state, *, job_id, publish, source_path=""):
        got.ways.append((read_fluid_way(ws), sorted(p.name for p in Path(ws).iterdir())))
        if got.answer["ok"]:
            (Path(ws) / I.STAGED_FLUID).write_text("{}")
        return got.answer
    monkeypatch.setattr(I, "stage_fluid", stage_fluid)
    monkeypatch.setattr(I, "read_staged", lambda ws: {} if (Path(ws) / I.STAGED_FLUID).exists() else None)
    monkeypatch.setattr(I, "staged_facts", lambda ws: {"fluid_built_as": "a wrap of the part's inside", "fluid_volume_cm3": 12.5,
                                                       "inside_wrap": {"alpha_mm": 2.0}})
    return got


def test_a_build_starts_from_the_fluid_of_the_way_he_chose_and_the_next_from_the_runs_own(tmp_path, staged):
    route, seen = _route(tmp_path), []

    def built(run_dir, build_id, controls, **kw):
        seen.append(Path(route.base))
        return "built"
    own = route.base
    assert HI.on_fluid(route, tmp_path, "b2", [WRAP], built) == "built"
    assert staged.ways == [({"how": "wrap", "size_mm": 2.0}, sorted(["input.stl", FLUID_WAY_FILE]))]
    assert seen[0] == WAY.folder(tmp_path, WRAP, route.state["intake_patches"]) and route.base == own
    # made once: the next build with it goes on from the same folder; another way is another folder
    HI.on_fluid(route, tmp_path, "b3", [WRAP], built)
    assert len(staged.ways) == 1 and seen[1] == seen[0]
    HI.on_fluid(route, tmp_path, "b4", [WRAP, AGAIN], built)
    assert staged.ways[-1][0] == {"how": "part_triangles"} and seen[2] != seen[0]
    HI.on_fluid(route, tmp_path, "b5", [], built)
    assert str(seen[3]) == own
    # and what was made is said on the command's row
    applied = [{"id": "c1", "ok": True}]
    CW.SCRIPT_FLUID.row(seen[0], [WRAP], applied)
    assert "a wrap of the part's inside, 12.5 cm3, 2 mm wrap size" in json.dumps(applied)


def test_a_way_that_fails_too_leaves_the_stop_standing_with_why_and_nothing_else_is_tried(tmp_path, staged):
    route, b1 = _route(tmp_path), tmp_path / "builds" / "b1"
    b1.mkdir(parents=True)
    (b1 / CW.FILE).write_text(json.dumps({"stage": CW.STAGE, "kind": "no_fluid", "why": "the fluid leaks", "places": []}))
    staged.answer = {"ok": False, "words": "The wrap could not get into outlet_2. Nothing was meshed."}
    got = HI.on_fluid(route, tmp_path, "b2", [WRAP], lambda *a, **k: pytest.fail("built on no fluid"))
    assert not got.ok and got.error == "The wrap could not get into outlet_2." and len(staged.ways) == 1
    stop = CW.read(tmp_path / "builds" / "b2")
    assert stop["why"] == "the fluid leaks" and stop["your_last_fix_stopped"] == got.error and stop["drop"] == "c1"
