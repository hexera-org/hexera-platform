"""A triangle file: split into faces once, and its size given first when the split takes long (engineer/gmsh_facts.load_surface)."""
from __future__ import annotations

import shutil
from types import SimpleNamespace

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer import gmsh_facts as GF  # noqa: E402
from meshpipeline.engineer import part_input as PI  # noqa: E402
from meshpipeline.engineer.routes import gmsh_fea as R  # noqa: E402
from meshpipeline.engineer.scene import Scene  # noqa: E402


def _tube(n: int = 40) -> np.ndarray:
    """A closed round bar of 10 by 60 mm: a skin that needs more than one map, and two ends."""
    a = 2 * np.pi * np.arange(n) / n
    ring = np.stack([10 * np.cos(a), 10 * np.sin(a)], axis=1)
    low, high = (np.column_stack([ring, np.full(n, z)]) for z in (0.0, 60.0))
    k, m = np.arange(n), (np.arange(n) + 1) % n
    end = [np.stack([np.broadcast_to([0.0, 0.0, z], (n, 3)), *pair], axis=1)
           for z, pair in ((0.0, (low[m], low[k])), (60.0, (high[k], high[m])))]
    return np.concatenate([np.stack([low[k], low[m], high[m]], axis=1), np.stack([low[k], high[m], high[k]], axis=1), *end])


@pytest.fixture()
def bar(tmp_path, monkeypatch):
    monkeypatch.setattr(GF.tempfile, "tempdir", str(tmp_path / "t"))
    (tmp_path / "t").mkdir()
    GF._write_stl(tmp_path / "bar.stl", _tube())
    return tmp_path / "bar.stl"


def _faces(stl):
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        gmsh.model.add("part")
        out = GF.load_surface(gmsh, stl)
        rows = [(d, t, tuple(map(int, gmsh.model.getAdjacencies(d, t)[1])), sum(map(len, gmsh.model.mesh.getElements(d, t)[1])))
                for d in (1, 2, 3) for _d, t in gmsh.model.getEntities(d)]
        holds = gmsh.model.getAttribute(GF.HOLDS)
        gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
        gmsh.model.mesh.generate(3)
        return out, rows, holds, sum(map(len, gmsh.model.mesh.getElements(3)[1]))
    finally:
        gmsh.finalize()


def test_a_split_made_once_gives_the_part_a_second_one_gave(bar, monkeypatch):
    """The split that was only tried, to see that it ends, was made again by whoever read the part: twice the minutes of a big file."""
    again: list = []
    real = gmsh.model.mesh.classifySurfaces
    monkeypatch.setattr(gmsh.model.mesh, "classifySurfaces", lambda *a, **k: again.append(1) or real(*a, **k))
    kept = _faces(bar)
    assert not again and kept[0]["volumes"] == 1 and kept[3] > 100
    made = _faces(bar)                  # (the split's outcome is known by now, not its faces: made here)
    assert again and made[:3] == kept[:3]


def test_the_size_comes_before_the_faces_when_those_take_long(bar, tmp_path, monkeypatch):
    seen: list = []
    split = GF._split_once

    def slow(*a):
        import time
        folder = tmp_path / "scene" / GF.BASICS
        for _ in range(200):
            if (folder / "scene.json").exists():
                break
            time.sleep(0.05)
        seen.append((Scene(folder / "scene.json"), (tmp_path / "scene" / GF.STEP).read_text()))
        return split(*a)
    monkeypatch.setattr(GF, "_split_once", slow)
    monkeypatch.setattr(GF, "FACES_FIRST_S", 0.0)
    (tmp_path / "scene").mkdir()
    R._scene({"cad": str(bar), "unit_to_mm": 1.0, "out": str(tmp_path / "scene"), "part": {"read_as": "surface", "reading": ""}})
    (early, step), whole = seen[0], Scene(tmp_path / "scene" / "scene.json")
    said = early.summary()
    assert step == "finding the faces of its surface" and said["not_measured_yet"][0] == GF.FACES_LATER
    assert said["reading"] == PI.FACES_COMING and "reading" not in whole.summary()
    assert not {"parts", "faces", "edges", "bonded"} & set(said)            # (never told as none)
    assert said["whole"]["volume_mm3"] == pytest.approx(whole.facts["parts"][0]["volume_mm3"], rel=1e-3)
    assert said["whole"]["area_mm2"] == pytest.approx(sum(f["area_mm2"] for f in whole.facts["faces"]), rel=1e-3)
    assert said["box_mm"] == pytest.approx(whole.summary()["box_mm"], abs=1e-6) and len(early.T) == len(_tube())
    assert whole.facts["faces"] and "whole" not in whole.summary() and "waiting" not in whole.facts["loaded"]


def test_a_file_whose_faces_come_soon_gives_no_size_of_its_own(bar):
    given: list = []
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        GF.load_surface(gmsh, bar, early=lambda *a: given.append(a))
    finally:
        gmsh.finalize()
    assert given == []


def test_opus_is_told_that_no_face_can_be_named_yet():
    from meshpipeline.engineer.session import EngineerSession
    scene = SimpleNamespace(facts={"loaded": {"whole": {"area_mm2": 1.0}}}, summary=lambda: {"whole": {"area_mm2": 1.0}})
    turn = SimpleNamespace(s={}, part_reading={"state": "running", "basics": True, "waiting": [GF.FACES_LATER, "wall thickness"]})
    said = EngineerSession._reading_said(turn, scene)
    assert "No face can be named yet" in said and "the faces of its surface and wall thickness" in said
    turn.part_reading = {"state": "done"}
    scene.facts, scene.summary = {"loaded": {}}, lambda: {"faces": 3}
    after = EngineerSession._reading_said(turn, scene)
    assert "HAS BEEN MEASURED" in after and "add it to the plan now" in after and EngineerSession._reading_said(turn, scene) == ""


def test_a_split_that_gave_up_before_proceed_is_not_waited_for_again_after_it(tmp_path, monkeypatch):
    """The run reads its own copy, in metres and on another machine: a bed of 600,000 triangles waited five minutes for the same
    answer before Proceed and again after it, and what was read was called the faces of the part."""
    tried: list = []
    monkeypatch.setattr(GF, "split_reason", lambda stl, limit: tried.append(stl) or "gmsh did not split the surface into faces")
    here = tmp_path / "talk"

    def read(folder, tris, k):
        folder.mkdir(parents=True, exist_ok=True)
        GF._write_stl(folder / "part.stl", tris)
        R._scene({"cad": str(folder / "part.stl"), "unit_to_mm": k, "out": str(folder / "scene"),
                  "part": {"read_as": "surface", "reading": PI.READINGS[PI.SURFACE]}})
        return Scene(folder / "scene" / "scene.json")
    first = read(here, _tube(), 1.0)
    assert len(tried) == 1
    for name, tris, more in (("run", 1e-3 * _tube(), 0), ("other", 1e-3 * _tube() * [1.0, 1.0, 1.1], 1), ("fewer", 1e-3 * _tube(30), 1)):
        run = tmp_path / name
        run.mkdir()
        shutil.copytree(here / "scene", run / "scene_before")
        got, before = read(run, tris, 1000.0), len(tried)
        assert len(tried) - 1 == more, name
        tried[:] = tried[:1]
        assert got.facts["loaded"]["geometry_note"] == first.facts["loaded"]["geometry_note"] and before
    # a build on that scene: told by the scene itself, wherever it is made
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        again = tmp_path / "elsewhere.stl"
        GF._write_stl(again, _tube())
        out = GF.load(gmsh, str(again), 1.0, scene=here / "scene" / "scene.json")
        gmsh.model.mesh.generate(3)
        assert out["volumes"] == 1 and sum(map(len, gmsh.model.mesh.getElements(3)[1])) > 100 and len(tried) == 1
    finally:
        gmsh.finalize()
    # and Opus reads that the faces are missing, never that this is all there is
    said = first.summary()["reading"]
    assert "could NOT be found (gmsh did not split" in said and "one face by name only" in said and "were found from" not in said


def test_the_faces_are_given_as_soon_as_they_follow_the_size(tmp_path, monkeypatch):
    """The basics were given once: a file whose size came first kept its faces to itself until its last wall was measured."""
    import json
    import time

    from meshpipeline.application import engineer_part as EP
    monkeypatch.setattr(EP, "LOOK_S", 0.02)
    monkeypatch.setattr(EP, "_scale_now", lambda sid: None)
    given: list = []

    def written(waiting, faces):
        folder = tmp_path / GF.BASICS
        folder.mkdir(exist_ok=True)
        (folder / "scene.json").write_text(json.dumps({"faces": faces, "loaded": {"waiting": waiting}}))

    def until(n):
        for _ in range(250):
            if len(given) >= n:
                return
            time.sleep(0.02)
    with EP._looked_at(tmp_path, "s1", lambda folder, read: given.append(read["waiting"]), lambda words: None):
        written([GF.FACES_LATER, "wall thickness"], [])
        until(1)
        time.sleep(0.2)                 # (the same ones are not given twice)
        written(["wall thickness"], [1])
        until(2)
    assert given == [[GF.FACES_LATER, "wall thickness"], ["wall thickness"]]
