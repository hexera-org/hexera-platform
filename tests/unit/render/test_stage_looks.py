# Responsibility: Opus's view of each pipeline step (render/stage_looks) and pictures that come as a step ends
#   (ws_tools/stage_views_hook, stage_views.keep_surface): what makes an answer a camera on this part, the sheets it is
#   asked on, what is asked and kept for a finished build and for a surface whose volume is still being made, the look
#   and the view on the graph's node while the build runs, and that no answer leaves the page's own framing.
from __future__ import annotations

import asyncio
import json
import threading
import types
from pathlib import Path

import numpy as np
from tests.unit.render.test_stage_views import grid, tets_of
from tests.unit.workspace import build_graph_records as R

from meshpipeline.application import build_graph as BG
from meshpipeline.render import stage_looks as SL
from meshpipeline.render import stage_views as SV

BOX = [0.0, 100.0, 0.0, 20.0, 0.0, 10.0]


class Store:
    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
        self.objects[object_key] = Path(local_path).read_bytes()

    def get_bytes(self, *, object_key):
        return self.objects[object_key]


def _solid():
    P, H = grid(np.linspace(0, 100, 11), np.linspace(0, 20, 3), np.linspace(0, 10, 3))
    return SV.from_cells(P, [tets_of(P, H)])


def test_an_answer_is_kept_only_as_a_camera_on_this_part():
    ask = ["surface", "volume", "quality"]
    got = SL.check(json.dumps({"steps": [
        {"step": "surface", "from": [2, 0, 0], "up": [1, 0, 0], "zoom": 3, "look_at_mm": [500, 0, 0]},
        {"step": "volume", "from": [1, -1, 1], "zoom": 2, "look_at_mm": [50, 10, 5], "cut_axis": "x", "cut_at_mm": 30, "why": "the bore"},
        {"step": "quality", "from": [0, 0, 0]}, {"step": "layers", "from": [1, 0, 0]}, "x"]}), BOX, ask)
    assert set(got) == {"surface", "volume"}                       # no direction; a step not asked about
    assert got["surface"]["dir"] == [1.0, 0.0, 0.0] and got["surface"]["up"] == [0.0, 0.0, 1.0]
    assert "zoom" not in got["surface"]                              # zoomed at a point off the part: the whole part
    assert got["volume"]["zoom"] == 2 and got["volume"]["cut"] == {"axis": 0, "at": 30.0} and got["volume"]["why"] == "the bore"
    assert abs(np.dot(got["volume"]["dir"], got["volume"]["up"])) < 1e-4
    out = SL.check({"steps": [{"step": "volume", "from": [1, 0, 0], "cut_axis": "x", "cut_at_mm": 400}]}, BOX, ask)
    assert "cut" not in out["volume"] and SL.check("no json", BOX, ask) == {} and SL.check({"steps": 3}, BOX, ask) == {}


def test_a_finished_build_is_shown_to_opus_and_cut_where_it_chose(tmp_path, monkeypatch):
    v, store, seen = _solid(), Store(), {}

    def choose(sheets, box, steps):
        seen.update(names=[n for n, _i in sheets], box=box, steps=steps, sizes=[i.shape for _n, i in sheets])
        return SL.check({"steps": [{"step": "volume", "from": [1, 0.3, 0.3], "cut_axis": "x", "cut_at_mm": 25}]}, box, steps)

    monkeypatch.setattr(SV, "read_build", lambda *a, **k: v)
    build = {"id": "b1", "ok": True, "mesh_path": str(tmp_path / "mesh.msh")}
    SV.keep_build("j1", build, tmp_path, store=store, choose=choose)
    assert seen["steps"] == ["surface", "volume", "quality"] and np.allclose(seen["box"], BOX)
    assert seen["sizes"] == [(600, 1600, 3), (300, 1200, 3)]
    import gzip
    cut = json.loads(gzip.decompress(store.objects["jobs/j1/stage_views/b1/volume_cut.json.gz"]))["cut"]
    assert cut["axis"] == 0 and cut["at"] == 25.0
    assert SL.read("j1", store=store)["b1"]["volume"]["cut"] == {"axis": 0, "at": 25.0}
    # no answer: the views are kept, and the page frames them itself
    other = Store()
    SV.keep_build("j1", build, tmp_path, store=other, choose=lambda *a: {})
    assert SL.read("j1", store=other) == {} and "b1" in SV.read_index("j1", store=other)


def test_the_surface_of_a_build_still_at_work_is_on_its_step(tmp_path):
    import gmsh

    from meshpipeline.engineer import gmsh_prep as PREP
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 100, 20, 10)
        gmsh.model.occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 8)
        gmsh.model.mesh.generate(2)
        PREP.keep_surface(gmsh, tmp_path)
        n = len(gmsh.model.mesh.getElementsByType(2)[0])
    finally:
        gmsh.finalize()
    store = Store()
    choose = lambda sheets, box, steps: SL.check({"steps": [{"step": s, "from": [0, -1, 0]} for s in steps]}, box, steps)  # noqa: E731
    kept = SV.keep_surface("j1", "b1", tmp_path / PREP.STAGE_SURFACE, tmp_path, choose=choose, store=store)
    assert kept["surface"] and SL.read("j1", store=store)["b1"]["surface"]["dir"] == [0.0, -1.0, 0.0]
    import gzip
    assert json.loads(gzip.decompress(store.objects["jobs/j1/stage_views/b1/surface.json.gz"]))["faces"] == n
    # a build that ended meanwhile keeps its own
    ended = Store()
    assert SV.keep_surface("j1", "b1", tmp_path / PREP.STAGE_SURFACE, tmp_path, store=ended, still=lambda: False) == {}
    assert not ended.objects


def test_a_running_builds_finished_step_has_its_picture_and_look():
    ts = [json.dumps(e) for e in ({"type": "meshing", "ts": 1.0}, {"type": "mesh_stage", "key": "surface", "ts": 2.0},
                                  {"type": "mesh_stage", "key": "volume", "ts": 9.0})]
    look = {"dir": [1.0, 0.0, 0.0], "up": [0.0, 0.0, 1.0]}
    g = BG.graph_of(R.build_row("building"), events=ts, views={"round_surface@b1": "/s", "round_quality@b1": "/s"},
                    looks={"b1": {"surface": look, "volume": look}, SL.PART: {"cad": look}})
    by = {n["id"]: n for n in g["nodes"]}
    assert by["surface"]["status"] == "done" and by["surface"]["views"] == [{"kind": "round_surface", "url": "/s"}]
    assert by["surface"]["look"] == look
    assert "views" not in by.get("volume", {})                       # the step still running shows nothing


def test_the_hooks_follow_a_build_from_its_start(tmp_path, monkeypatch):
    from meshpipeline.engineer.gmsh_prep import STAGE_SURFACE
    from meshpipeline.engineer.ws_tools import stage_views_hook as H
    monkeypatch.setattr(H, "POLL_S", 0.02)
    P, H8 = grid(np.linspace(0, 10, 3), np.linspace(0, 10, 3), np.linspace(0, 10, 3))
    T = SV._fan(*(lambda v: SV._faces_of(v, v.n_internal + np.flatnonzero(v.wall)))(SV.from_cells(P, [tets_of(P, H8)])))[0]
    (tmp_path / "scene").mkdir()
    np.savez(tmp_path / "scene" / "scene.npz", X=P, T=T)
    (tmp_path / "builds" / "b1").mkdir(parents=True)
    got, asked, there = {}, [], threading.Event()
    monkeypatch.setattr(SL, "keep", lambda job, b, looks, folder, store=None: got.update({b: looks}))
    monkeypatch.setattr(SV, "store_views", lambda *a, **k: there.set() or {"surface": 1})

    async def ask(sheets, box, steps, *, words="", job_id=""):
        asked.append((steps, words, job_id))
        return SL.check({"steps": [{"step": s, "from": [1, 1, 1]} for s in steps]}, box, steps)

    monkeypatch.setattr(SL, "ask", ask)
    s = types.SimpleNamespace(dir=tmp_path, job_id="j7", t={"words": "fine on the hole"})

    async def run():
        await H.watch_steps(s, "b1")
        np.savez(tmp_path / "builds" / "b1" / STAGE_SURFACE, P=P, T=T)
        assert await asyncio.to_thread(there.wait, 10)
        for _ in range(200):
            if len(got) == 2:
                break
            await asyncio.sleep(0.02)
        await H.keep_stage_views(s, {"id": "b1", "job_id": "j7", "ok": False})
        await H.stage_views_done("j7", "s")

    asyncio.run(run())
    assert set(got) == {SL.PART, "b1"} and set(got["b1"]) == {"surface"} and set(got[SL.PART]) == {"cad"}
    assert sorted(a[0][0] for a in asked) == ["cad", "surface"] and {a[1:] for a in asked} == {("fine on the hole", "j7")}
    assert not H._RUNNING and not H._PENDING and not H._PARTS
