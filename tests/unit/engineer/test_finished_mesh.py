# Responsibility: Verify that a change of a delivered mesh works on that mesh, on any machine (engineer/finished_mesh): the
#   delivered build's folder kept after the hand-over, back in the next run's empty folder with every path of it pointed
#   there, one place reworked and every other element the one it was; and that a mesh whose files cannot be kept or had is
#   said to Opus and never ends a run.
# Boundaries: one real gmsh part through the run driver with recorded replies; the rest on small made-up folders. The hex
#   core's and the snappy case's own reworks need the mesh machine's programs.
from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from meshpipeline.artifact_keys import finished_mesh_key, finished_mesh_word_key
from meshpipeline.engineer import finished_mesh as FM

A, B = "0a0a0a0a-0000-4000-8000-0000000000a1", "0a0a0a0a-0000-4000-8000-0000000000b2"


class Store:
    """The object store: `streams` as the real one does, else only whole files."""

    def __init__(self, streams=True):
        self.held: dict[str, bytes] = {}
        self.said: list[str] = []
        if streams:
            self.upload_stream, self.open_pieces = self._up, self._pieces

    def _up(self, *, chunks, object_key, content_type=None):
        self.held[object_key] = b"".join(chunks)

    def _pieces(self, *, object_key):
        yield from (self.held[object_key][i:i + 1000] for i in range(0, len(self.held[object_key]), 1000))

    def upload_file(self, *, local_path, object_key, content_type=None, metadata=None):
        self.held[object_key] = Path(local_path).read_bytes()
        if object_key.endswith("finished_mesh.json"):
            self.said.append(json.loads(self.held[object_key])["state"])

    def create_object_if_absent(self, *, local_path, object_key, content_type=None):
        if object_key in self.held:
            return False
        self.held[object_key] = Path(local_path).read_bytes()
        return True

    def download_file(self, *, object_key, destination):
        Path(destination).write_bytes(self.held[object_key])

    def get_bytes(self, *, object_key):
        return self.held[object_key]

    def exists(self, *, object_key):
        return object_key in self.held

    def delete_object(self, *, object_key):
        self.held.pop(object_key, None)


@pytest.fixture
def base(tmp_path, monkeypatch):
    """This machine's workspaces, none of an earlier job in them."""
    import meshpipeline.settings.runtime as rtcfg
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", str(tmp_path / "here"))
    monkeypatch.setattr("meshpipeline.engines.fea_engineer._parent_folder", lambda job: None)
    return tmp_path / "here"


def flow_run(root: Path) -> Path:
    """The engineer's folder of a finished flow run: the staged part beside it, its delivered build b3 with its case."""
    ws = root / "job" / "generation_1" / "attempt_1"
    here = ws / "engineer"
    b = here / "builds" / "b3"
    pm = b / "case" / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    (here / "scene").mkdir()
    (here / "scene" / "scene.json").write_text("{}")
    (ws / "part.step").write_text("the part")
    for name in FM.POLYMESH:
        (pm / name).write_text(name * 5000)
    (b / "plan.json").write_text('{"wall_m": 0.002}')
    (b / "mesh_facts.json").write_text('{"elements": 7}')
    (b / "job.json").write_text(json.dumps({
        "out": str(b), "cad": str(ws / "part.step"), "base": str(ws), "scene": str(here / "scene" / "scene.json"),
        "controls": [{"op": "size", "size_mm": 4}], "inputs": [[str(here / "scene" / "scene.json"), "abc"]]}))
    (b / "case" / "processor0").mkdir()
    (b / "case" / "processor0" / "points").write_text("a piece")
    (b / "_rework_try_1").mkdir()
    (b / "_rework_try_1" / "x").write_text("a trial")
    os.utime(b / "plan.json", (1.0e9, 1.0e9))
    (here / "session.json").write_text(json.dumps({"delivered": "b3", "builds": {"b3": {
        "ok": True, "mesh_path": str(pm), "facts_path": str(b / "mesh_facts.json"), FM.KEPT_BY: A}}}))
    return here


def restored(root: Path, run: Path) -> SimpleNamespace:
    """The conversation's record in a new run's empty folder: the small files, and no mesh (engineer/record.restore)."""
    here = root / "new" / "generation_1" / "attempt_1" / "engineer"
    (here / "builds" / "b3").mkdir(parents=True)
    shutil.copytree(run / "scene", here / "scene")
    (here.parent / "part.step").write_text("the part")
    shutil.copy2(run / "builds" / "b3" / "job.json", here / "builds" / "b3")
    (here / "builds" / "b3" / "mesh_facts.json").write_text('{"elements": 7, "gap_to_cad": 0.1}')
    s = json.loads((run / "session.json").read_text())
    s["builds"]["b3"]["mesh_path"] = ""
    return SimpleNamespace(s=s, dir=here, saved=[], save=lambda: None)


@pytest.mark.parametrize("streams", [True, False])
def test_the_whole_build_is_back_in_an_empty_folder_and_names_nothing_elsewhere(base, tmp_path, streams):
    run, store = flow_run(tmp_path / "there"), Store(streams)
    got = FM.keep(A, run, store=store)
    assert got["state"] == "kept" and store.said == ["keeping", "kept"] and got["bytes"] > 100_000 > got["stored"]
    new = restored(tmp_path, run)
    shutil.rmtree(tmp_path / "there")
    assert FM.bring(new, store=store) == ""
    b, pm = new.dir / "builds" / "b3", new.dir / "builds" / "b3" / "case" / "constant" / "polyMesh"
    assert new.s["builds"]["b3"]["mesh_path"] == str(pm) and FM.whole(new.s["builds"]["b3"])
    assert (pm / "faces").read_text() == "faces" * 5000 and (b / "plan.json").stat().st_mtime == 1.0e9
    job = json.loads((b / "job.json").read_text())
    assert job["cad"] == str(new.dir.parent / "part.step") and job["base"] == str(new.dir.parent) and job["out"] == str(b)
    assert job["scene"] == job["inputs"][0][0] == str(new.dir / "scene" / "scene.json")
    # what the record has of it is the newer: a look since then measured more
    assert json.loads((b / "mesh_facts.json").read_text())["gap_to_cad"] == 0.1
    assert not (b / "_rework_try_1").exists() and not (b / "case" / "processor0").exists()
    assert not list(new.dir.glob(".finished*"))


def test_a_run_on_the_same_machine_takes_the_files_from_the_job_s_own_folder(base, tmp_path):
    run = flow_run(tmp_path / "there")
    shutil.copytree(run.parents[2], base / A)
    (new := restored(tmp_path, run)).s["builds"]["b3"].pop(FM.KEPT_BY)
    assert FM.bring(new, job=A, store=Store()) == "" and FM.whole(new.s["builds"]["b3"])


def test_only_the_run_that_delivered_the_mesh_keeps_it(base, tmp_path):
    run, store = flow_run(tmp_path / "there"), Store()
    assert FM.keep(B, run, store=store) == {} == FM.keep(A, tmp_path / "nowhere", store=store) and not store.held


def test_a_mesh_still_on_its_way_is_waited_for_and_one_cut_off_is_not(base, tmp_path, monkeypatch):
    run, store = flow_run(tmp_path / "there"), Store()
    FM.keep(A, run, store=store)
    kept, clock = store.held[finished_mesh_word_key(A)], [0.0]
    store.held[finished_mesh_word_key(A)] = b'{"state": "keeping", "at": 1}'
    monkeypatch.setattr(FM.time, "monotonic", lambda: clock[0])

    def sleep(s):
        clock[0] += s
        if clock[0] > 30:
            store.held[finished_mesh_word_key(A)] = kept
    assert FM.of_job(A, tmp_path / "x", store=store, sleep=sleep)[1] == "b3" and clock[0] > 30
    store.held[finished_mesh_word_key(A)] = b'{"state": "keeping", "at": 1}'
    with pytest.raises(FM.Missing, match="went away"):
        FM.of_job(A, tmp_path / "y", store=store, sleep=lambda s: clock.__setitem__(0, clock[0] + s))


class Broken(Store):
    def _up(self, **_k):
        raise OSError("no room")


def test_files_that_cannot_be_kept_or_had_are_said_and_never_end_the_run(base, tmp_path):
    run = flow_run(tmp_path / "there")
    for spoil, why in ((lambda st: None, "storing them failed (OSError)"),
                       (lambda st: st.held.clear(), "they were not kept when that run ended"),
                       (lambda st: st.held.update({finished_mesh_word_key(A): b'{"state": "kept", "bytes": 1e18}'}), "GB free"),
                       (lambda st: st.held.update({finished_mesh_word_key(A): b'{"state": "kept"}',
                                                   finished_mesh_key(A): b"not an archive"}), "reading them from the store failed")):
        store = Broken()
        assert FM.keep(A, run, store=store)["state"] == "not kept"
        spoil(store)
        new = restored(tmp_path / why[:5], run)
        said = FM.bring(new, store=store)
        assert why in said and new.s["builds"]["b3"]["mesh_path"] == ""
        assert (new.dir / "builds" / "b3" / "mesh_facts.json").exists()             # what was measured of it stays
        told = FM.missing_said("b3", said)
        assert "b3" in told and said in told and "cannot run" in told


def test_a_part_read_again_with_other_face_numbers_leaves_the_old_mesh_away(base, tmp_path):
    new = restored(tmp_path, flow_run(tmp_path / "there"))
    assert "other numbers" in FM.other_faces(new)
    assert FM.KEPT_BY not in new.s["builds"]["b3"] and FM.bring(new, store=Store()) != ""


# ------------------------------------------------------------------------------------ the real thing, through the driver
def elements(path: Path) -> dict[int, np.ndarray]:
    import gmsh
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.merge(str(path))
        ids, xyz, _ = gmsh.model.mesh.getNodes()
        at = np.full(int(ids.max()) + 1, -1)
        at[ids] = np.arange(len(ids))
        _k, (tags,), (conn,) = gmsh.model.mesh.getElements(3)
        return dict(zip(tags.tolist(), xyz.reshape(-1, 3)[at[conn.reshape(len(tags), -1)]], strict=True))
    finally:
        gmsh.finalize()


def test_a_place_marked_on_the_delivered_mesh_changes_only_that_place_on_another_machine(base, tmp_path, monkeypatch):
    pytest.importorskip("gmsh")
    from tests.unit.engineer import synthetic_parts as SP
    from tests.unit.engineer.recorded import Recorded, checker_passes, decide, reply, result
    from tests.unit.engineer.test_engineer_live import _replies, _Run, _stage

    from meshpipeline.contracts import narration, object_storage
    from meshpipeline.engineer import ports
    from meshpipeline.engines import fea_engineer as FE
    store, box, sid = Store(), {}, "0a0a0a0a-0000-4000-8000-0000000000ff"
    monkeypatch.setattr(object_storage, "get_object_store", lambda: store)
    monkeypatch.setattr(ports, "router_engineer", lambda job_id="", user_id="": box["eng"])
    monkeypatch.setattr(ports, "router_checker", lambda job_id="", user_id="": checker_passes())

    async def asay(*_a, **_k):
        return True
    monkeypatch.setattr(narration, "asay", asay)
    part = SP.bracket_with_holes(tmp_path)

    def run(root, job, notes, replies):
        ws = root / job / "generation_1" / "attempt_1"
        _stage(part, ws)
        box["eng"] = Recorded(replies)
        state = {"purpose": "structural", "session_id": sid, "user_notes": notes}
        assert asyncio.run(FE.drive(ws, state, job_id=job, publish=None, run=_Run()))[0]
        return ws / "engineer", json.loads((ws / "engineer" / "session.json").read_text())
    said: dict = {}

    def cut(messages):
        said["rework"] = result(messages, "rework_region")
        return reply(("look_views", {"show": ["iso"]}), decide())
    first, s = run(tmp_path / "there", A, [{"text": "4 mm please", "source": "chat", "turn": 1}], _replies(4.0, "4 mm", "4 mm."))
    assert s["builds"]["b1"][FM.KEPT_BY] == A and FM.keep(A, first, store=store)["state"] == "kept"
    before = elements(first / "builds" / "b1" / "mesh.msh")
    shutil.rmtree(tmp_path / "there")

    line = {"id": "A1", "says": "finer there", "kind": "asked", "measure": {"what": "element_size", "where": ["all"]},
            "target": 4.0, "tolerance_pct": 95}
    rework = {"base": "b1", "tool": "remesh_size", "where": {"point": [2, 2, 10], "radius_mm": 4}, "args": {"size_mm": 2.0}}
    here, s = run(base, B, [{"text": "finer at this corner", "source": "console", "change_of": A}],
                  [reply(("rework_region", rework), ("state_plan", {"message": "Finer there.", "acceptance": [line]}), ("build", {})),
                   cut, reply(("report", {"message": "Finer at that corner."}))])
    assert "refused" not in said["rework"] and s["delivered"] == "b2" and s["builds"]["b2"]["ok"], s["builds"]["b2"]
    assert (here / "builds" / "b1" / "mesh.msh").exists() and s["builds"]["b2"][FM.KEPT_BY] == B
    after = elements(here / "builds" / "b2" / "mesh.msh")
    both = set(before) & set(after)
    assert all(np.array_equal(before[i], after[i]) for i in both)
    gone = [before[i].mean(axis=0) for i in set(before) - both]
    assert 0 < len(gone) < 0.5 * len(before) and len(after) > len(before)
    assert max(np.linalg.norm(g - [2, 2, 10]) for g in gone) < 40         # (the place and what grades into it, of an 80 mm part)
