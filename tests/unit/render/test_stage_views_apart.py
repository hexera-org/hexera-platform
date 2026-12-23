# Responsibility: The pictures of the whole mesh a stopped build kept (render/stage_views_apart): made in a process of its own, the
#   same as a finished build's; not begun where the memory for them and the next fix is not free; ended, and only they lost,
#   when they take more than they may; and always with the reason in the run's picture record.
from __future__ import annotations

import json
import os

import pytest
from tests.unit.render.test_stage_views import Store, flow_case

from meshpipeline.render import stage_views as SV
from meshpipeline.render import stage_views_apart as APART


@pytest.fixture
def store(monkeypatch):
    from meshpipeline.contracts import object_storage as OS
    s = Store()
    monkeypatch.setattr(OS, "get_object_store", lambda: s)
    return s


def _notes(store):
    return json.loads(next(v for k, v in store.objects.items() if k.endswith("log.json")))


def test_the_pictures_are_a_finished_builds_own(tmp_path, store):
    d = flow_case(tmp_path)
    kept = APART.keep("j", {"id": "b1"}, d, tmp_path / "w")
    assert set(kept) == {"surface", "volume_cut", "far_field"} and SV.read_index("j", store=store)["b1"] == kept
    again = SV.keep_build("j", {"id": "b2", "ok": True, "mesh_path": str(d)}, tmp_path / "w", store=store)
    assert again == kept and not list((tmp_path / "w").iterdir())


def test_nothing_is_begun_where_the_room_is_not_free(tmp_path, store, monkeypatch):
    from meshpipeline.sandbox import safe_exec
    d = flow_case(tmp_path)
    reads, both = APART.needs(d)
    size = sum(f.stat().st_size for f in d.iterdir())
    assert reads == APART.EMPTY + APART.READS * size and both == reads + APART.MEASURES * size
    monkeypatch.setattr(safe_exec, "run_guarded", lambda *a, **k: pytest.fail("it was begun"))
    monkeypatch.setattr(SV, "_free_bytes", lambda: int(both) - 10)
    assert APART.keep("j", {"id": "b1"}, d, tmp_path / "w") == {}
    assert _notes(store)[-1]["what"] == "not kept" and "GB were free" in _notes(store)[-1]["why"]


def test_one_that_takes_more_than_it_may_is_ended_and_nothing_else(tmp_path, store, monkeypatch):
    d = flow_case(tmp_path)
    monkeypatch.setattr(APART, "EMPTY", 1e6)
    monkeypatch.setattr(APART, "_LOOK_S", 0.05)
    monkeypatch.setattr("meshpipeline.engineer.routes.base.STALL_S", 20.0)
    # its faces come through a pipe nobody fills: it holds its memory and still reads whenever it is looked at (a mesh of
    # eight cells is drawn between two looks)
    (d / "faces").unlink()
    os.mkfifo(d / "faces")
    assert APART.keep("j", {"id": "b1"}, d, tmp_path / "w") == {}
    assert "needed more than" in _notes(store)[-1]["why"]


def test_a_mesh_that_cannot_be_read_costs_its_pictures_alone(tmp_path, store):
    d = flow_case(tmp_path)
    (d / "faces").write_text("garbage")
    assert APART.keep("j", {"id": "b1"}, d, tmp_path / "w") == {} and _notes(store)[-1]["what"] == "not kept"
