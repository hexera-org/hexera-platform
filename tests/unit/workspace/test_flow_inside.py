# Responsibility: Verify a delivered flow mesh's inside for Section (application/flow_inside): made in a process of its own
#   while the mesh is delivered, kept with the build, never in the way of the mesh; and what the two Section routes answer
#   for a flow mesh: its head, its pieces, on its way, not made, stored without one.
# Boundaries: what is in the file is engines/flow_section's own tests'; a solid's inside is test_build_inside.py's.
from __future__ import annotations

import gzip
import json
import shutil
import tarfile
import threading
import time
import types
import uuid

import pytest
from tests.unit.engines.test_local_rework import _hex_grid
from tests.unit.workspace.test_build_inside import JOB, URL, _said, asked  # noqa: F401
from tests.unit.workspace.test_family_builds_load import SID, STUDY, _family, store  # noqa: F401

from meshpipeline.application import build_inside as BI
from meshpipeline.application import build_mesh as BM
from meshpipeline.application import flow_inside as FI
from meshpipeline.application.build_mesh import BuildMesh
from meshpipeline.engines.flow_section import INSIDE_FILE

BUILD = BuildMesh(number=0, job_id=JOB)
#: the cells of _hex_grid
CELLS = 8 ** 3
KEY = f"jobs/{JOB}/{INSIDE_FILE}"


@pytest.fixture
def case(tmp_path):
    """A finished flow mesh's folder, as a job's workspace: inside the jobs' folder."""
    ws = tmp_path / "jobs" / "a1"
    ws.mkdir(parents=True)
    _hex_grid(ws)
    yield ws
    _through()


@pytest.fixture(autouse=True)
def disk(tmp_path, monkeypatch):
    """The disk this machine's workers share."""
    import meshpipeline.settings.runtime as rtcfg
    (root := tmp_path / "disk").mkdir()
    monkeypatch.setattr(rtcfg, "JOBS_DIR", root)
    return root


def _through() -> None:
    """The task over, and every file it began through."""
    begun = [g.thread for g in list(FI._GOING.values())]
    FI.task_over()
    for t in begun:
        t.join(30)
        assert not t.is_alive()


def _made_by(monkeypatch, blob: bytes | None, *, hold: threading.Event | None = None):
    def made(ws, out):
        if hold is not None:
            hold.wait(20)
        if blob is None:
            return False
        out.write_bytes(blob)
        return True
    monkeypatch.setattr(FI, "made", made)


# ========================================================================================================= the making
def test_it_is_made_in_a_process_of_its_own_and_kept_with_the_build(case, store, disk):  # noqa: F811
    before = sorted(p.relative_to(case) for p in case.rglob("*"))
    FI.begin(case, BUILD)
    _through()
    assert store.objects[KEY][:4] == b"HXFS" and int.from_bytes(store.objects[KEY][4:8], "little") > 0
    assert sorted(p.relative_to(case) for p in case.rglob("*")) == before, "nothing is left where the case is packed from"
    assert [p.name for p in case.parent.iterdir()] == ["a1"] and not any(disk.iterdir())


def test_a_study_build_s_is_kept_under_the_study(case, store):  # noqa: F811
    FI.begin(case, BuildMesh(number=4, study_id="st_1"))
    _through()
    assert f"studies/st_1/b4/{INSIDE_FILE}" in store.objects


@pytest.mark.parametrize("what", ["no mesh", "a thermal model"])
def test_a_folder_without_a_flow_mesh_to_look_into_begins_nothing(tmp_path, case, store, what):  # noqa: F811
    from meshpipeline.engines.snapgrid.results import REPORT_NAME
    ws = case if what == "a thermal model" else tmp_path / "empty"
    if what == "a thermal model":
        (case / REPORT_NAME).write_text('{"regions": [{"name": "air", "type": "fluid"}]}')
    FI.begin(ws, BUILD)
    payload = {"surface": {}}
    FI.say(ws, payload)
    assert payload["surface"]["section"] == {"volume": False} and store.objects == {}


def test_a_mesh_of_several_regions_is_made_as_any_other(case, store):  # noqa: F811
    (case / "constant" / "regionProperties").write_text("regions ();")
    FI.begin(case, BUILD)
    _through()
    assert store.objects[KEY][:4] == b"HXFS"


def test_the_view_says_the_cells_are_to_be_had_whether_they_are_here_yet_or_not(case, store, monkeypatch):  # noqa: F811
    hold = threading.Event()
    _made_by(monkeypatch, b"HXFS", hold=hold)
    FI.begin(case, BUILD)
    said = []
    for _ in range(2):
        payload = {"surface": {"patches": []}}
        FI.say(case, payload)
        said.append(payload["surface"]["section"])
        hold.set()
        _wait(lambda: KEY in store.objects)
    assert said == [{"volume": True}] * 2
    FI.begin(case, BUILD)                          # (the delivery tried again)
    _through()
    FI.say(case, payload)
    assert payload["surface"]["section"] == {"volume": False}, "the next task starts with none"


def _wait(ready, s: float = 10.0) -> None:
    t = time.monotonic()
    while not ready():
        assert time.monotonic() - t < s
        time.sleep(0.01)


def test_without_the_memory_for_it_beside_the_rest_it_comes_after_them(case, store, monkeypatch):  # noqa: F811
    from meshpipeline.engines import cfd_exports, flow_section
    monkeypatch.setattr(flow_section, "need_bytes", lambda ws: 10)
    monkeypatch.setattr(FI, "_to_spare", lambda: 2 * cfd_exports.need_bytes(case) + 9)
    _made_by(monkeypatch, b"HXFS")
    FI.begin(case, BUILD)
    time.sleep(0.2)
    assert KEY not in store.objects
    FI.alone(case)
    _wait(lambda: KEY in store.objects)


@pytest.fixture
def slow_once(tmp_path, monkeypatch):
    """The maker's process: the first of them never ends by itself, the next ones write a file."""
    begun = tmp_path / "begun"
    (exe := tmp_path / "maker.sh").write_text(
        f'#!/bin/sh\necho x >> {begun}\n[ $(wc -l < {begun}) -gt 1 ] || exec sleep 60\nprintf HXFS > "$4"\n')
    exe.chmod(0o755)
    monkeypatch.setattr(FI, "sys", types.SimpleNamespace(executable=str(exe)))
    monkeypatch.setattr(FI, "_LOOK_S", 0.1)
    return lambda: len(begun.read_text().split()) if begun.exists() else 0


def test_it_gives_its_memory_to_the_next_delivery_and_is_made_again(case, store, monkeypatch, slow_once):  # noqa: F811
    from meshpipeline.engines import cfd_exports
    shutil.copytree(case, other := case.parent / "b1")
    m = BuildMesh(number=2, study_id="st_1")
    monkeypatch.setattr(FI, "_to_spare", lambda: 1e12)
    FI.begin(case, BUILD)
    _wait(lambda: slow_once() == 1)
    FI.task_over()
    monkeypatch.setattr(cfd_exports, "free_bytes", lambda: 1.9 * cfd_exports.need_bytes(other))
    said = []
    monkeypatch.setattr(FI.logger, "info", lambda text, *a: said.append(text % a))
    FI.begin(other, m)
    assert any("gives way: a mesh is being delivered beside it" in x for x in said), "before the delivery goes on"
    _through()
    assert KEY in store.objects and m.key(INSIDE_FILE) in store.objects and slow_once() == 3


def test_it_gives_way_to_a_run_that_grows_beside_it(case, store, monkeypatch, slow_once):  # noqa: F811
    spare = [1e12]
    monkeypatch.setattr(FI, "_to_spare", lambda: spare[0])
    FI.begin(case, BUILD)
    _wait(lambda: slow_once() == 1)
    spare[0] = -1.0
    time.sleep(0.5)
    spare[0] = 1.0                                  # (some, and not enough for it)
    time.sleep(0.3)
    assert slow_once() == 1 and KEY not in store.objects
    spare[0] = 1e12
    _through()
    assert slow_once() == 2 and store.objects[KEY] == b"HXFS"


def test_two_in_memory_for_one_are_made_one_after_the_other(case, store, monkeypatch):  # noqa: F811
    from meshpipeline.engines import flow_section
    shutil.copytree(case, other := case.parent / "b1")
    m, hold, at = BuildMesh(number=2, study_id="st_1"), threading.Event(), []

    def made(ws, out):
        at.append(ws)
        hold.wait(20)
        out.write_bytes(b"HXFS")
        return True
    monkeypatch.setattr(flow_section, "need_bytes", lambda ws: 10)
    monkeypatch.setattr(FI, "_to_spare", lambda: 19)
    monkeypatch.setattr(FI, "_LOOK_S", 0.05)
    monkeypatch.setattr(FI, "made", made)
    for ws, b in ((case, BUILD), (other, m)):
        FI.begin(ws, b)
    FI.task_over()
    _wait(lambda: at)
    time.sleep(0.3)
    assert len(at) == 1, "the memory the first may still take is not given to the second"
    hold.set()
    _wait(lambda: KEY in store.objects and m.key(INSIDE_FILE) in store.objects)
    assert len(at) == 2


def test_memory_that_never_comes_leaves_it_to_be_made_when_it_is_asked_for(case, store, monkeypatch):  # noqa: F811
    from meshpipeline.engineer.routes import base
    monkeypatch.setattr(base, "STALL_S", 0.2)
    monkeypatch.setattr(FI, "_to_spare", lambda: 1.0)
    monkeypatch.setattr(FI, "_LOOK_S", 0.05)
    FI.begin(case, BUILD)
    _through()
    assert BM.mark_of(BUILD, FI.MARK)["lost"] is True and KEY not in store.objects


def test_what_is_to_spare_leaves_twice_what_the_guard_on_a_run_keeps(monkeypatch):
    from meshpipeline.sandbox import liveness
    monkeypatch.setattr(liveness, "memory_in_use", lambda: (10 << 30, 16 << 30))
    assert FI._to_spare() == pytest.approx((6 - 2 * (1 - liveness.MEMORY_GUARD_SHARE) * 16) * 2 ** 30)


def test_a_folder_goes_once_nothing_is_made_from_it(case, store, monkeypatch):  # noqa: F811
    hold = threading.Event()
    _made_by(monkeypatch, b"HXFS", hold=hold)
    FI.begin(case, BUILD)
    for folder in (case, case.parent):
        FI.after(folder, lambda f=folder: shutil.rmtree(f))
    assert case.is_dir()
    hold.set()
    _through()
    assert not case.parent.exists() and KEY in store.objects
    (other := case.parent.parent / "b").mkdir()
    FI.after(other, lambda: shutil.rmtree(other))
    assert not other.exists(), "with nothing on its way it goes at once"


def test_a_store_that_fails_costs_only_the_file(case, asked, monkeypatch):  # noqa: F811
    _made_by(monkeypatch, b"HXFS")

    keep = type(asked.store).upload_file

    def refuse(self, **kw):
        if kw["object_key"] == KEY:
            raise ConnectionError("no store")
        return keep(self, **kw)
    monkeypatch.setattr(type(asked.store), "upload_file", refuse)
    FI.begin(case, BUILD)
    _through()
    assert asked.c.get(URL).status_code == 404 and FI.at_work(BM.mark_of(BUILD, FI.MARK)) is False


def test_the_next_task_starts_while_it_is_made_and_the_machine_stays_for_it(case, store, monkeypatch, disk):  # noqa: F811
    hold, seen = threading.Event(), []
    (gone := disk / "flow_inside_x").mkdir()        # (what a maker that was killed left behind)
    (gone / "going").touch()
    (disk / "flow_inside_y").mkdir()                # (one just begun)

    def made(ws, out):
        seen.append(FI.being_made())
        hold.wait(20)
        out.write_bytes(b"HXFS")
        return True
    monkeypatch.setattr(FI, "made", made)
    assert FI.being_made() == 1
    FI.begin(case, BUILD)
    _wait(lambda: seen)
    t = next(iter(FI._GOING.values())).thread
    FI.task_over()
    assert t.is_alive() and seen == [2] and not gone.exists() and KEY not in store.objects
    hold.set()
    t.join(20)
    assert KEY in store.objects and FI._GOING == {} and FI.being_made() == 1


def test_the_next_mesh_in_the_same_folder_keeps_its_own(case, store, monkeypatch):  # noqa: F811
    hold, blobs = threading.Event(), [b"first", b"second"]

    def made(ws, out):
        blob = blobs.pop(0)
        if blob == b"first":
            hold.wait(20)
        out.write_bytes(blob)
        return True
    monkeypatch.setattr(FI, "made", made)
    FI.begin(case, BUILD)
    first = FI._GOING[case]
    FI.begin(case, BUILD)
    assert FI._GOING[case] is first, "the delivery tried again"
    FI.task_over()
    FI.begin(case, BUILD)
    assert FI._GOING[case] is not first
    hold.set()
    _through()
    assert store.objects[KEY] == b"second" and FI._GOING == {}


def test_a_file_of_an_attempt_that_delivered_nothing_is_not_this_mesh_s(case, store, monkeypatch):  # noqa: F811
    store.objects[KEY] = b"the other mesh's"
    _made_by(monkeypatch, None)
    FI.begin(case, BUILD)
    _through()
    assert KEY not in store.objects


# ======================================================================================================== the delivery
def test_a_job_s_delivery_begins_it_before_its_view_and_frees_its_memory_after(case, store, monkeypatch):  # noqa: F811
    from meshpipeline.application import artifact_uploader as AU
    seen = []
    monkeypatch.setattr(FI, "begin", lambda ws, m: seen.append(("begin", ws, m)))
    monkeypatch.setattr(FI, "alone", lambda ws: seen.append(("alone", ws)))
    monkeypatch.setattr(AU, "_planned", lambda *a, **k: seen.append(("planned",)) or [])
    AU._build_plan(uuid.UUID(JOB), case, [], "bodyfit", inside_of=BUILD)
    assert seen == [("begin", case, BUILD), ("planned",), ("alone", case)]
    seen.clear()
    AU._build_plan(uuid.UUID(JOB), case, [], "gmsh", inside_of=BUILD)
    AU._build_plan(uuid.UUID(JOB), case, [], "bodyfit")
    assert ("begin", case, BUILD) not in seen, "a solid has its own; a view made again begins none"


def test_a_view_kept_without_its_downloads_says_it_too(case, store, monkeypatch):  # noqa: F811
    from meshpipeline.application import study_workers as SW
    from meshpipeline.application import viewer_payload as VP
    monkeypatch.setattr(VP, "build_viewer_payload", lambda ws: {"engine": "bodyfit", "surface": {"patches": []}})
    m = BuildMesh(number=3, study_id="st_1")
    FI.begin(case, m)
    assert SW.keep_view(case, "st_1", 3) == m.key("viewer_data.json")
    assert json.loads(store.objects[m.key("viewer_data.json")])["surface"]["section"] == {"volume": True}


def test_a_view_made_again_says_what_the_first_said(case, store, monkeypatch):  # noqa: F811
    m, payload = BuildMesh(number=3, study_id="st_1"), {"surface": {}}
    for marked in (False, True):
        if marked:
            store.put_json(m.key(FI.MARK), {"at": 1.0})
        with FI.again(case, m):
            FI.say(case, payload)
        assert payload["surface"]["section"] == {"volume": marked} and FI._GOING == {}


def test_a_study_build_s_is_begun_with_its_view(case, store, monkeypatch):  # noqa: F811
    from contextlib import contextmanager

    from meshpipeline.application import study_workers as SW
    from meshpipeline.application import viewer_payload as VP
    from meshpipeline.engines import cfd_exports
    m, seen = BuildMesh(number=4, study_id="st_1"), []

    @contextmanager
    def beside(ws):
        yield lambda: seen.append("downloads")
    monkeypatch.setattr(cfd_exports, "beside", beside)
    monkeypatch.setattr(SW, "finalize_like_a_job", lambda ws, engine, route: False)
    monkeypatch.setattr(VP, "delivered_surface", lambda ws: seen.append("view") or {"is_mesh": True})
    monkeypatch.setattr(FI, "begin", lambda ws, of: seen.append((ws.name, of)))
    here, kept = case.parent / "work", []
    SW.measure_delivered(here, case / "constant" / "polyMesh", {"engine": "bodyfit"}, "b1", types.SimpleNamespace(),
                         keep=lambda ws, engine: kept.append(engine), inside_of=m)
    begun = ("_measure", m)
    assert seen == [begun, "view", "downloads", begun] and kept == ["bodyfit"], "and once more, should the view have failed"
    seen.clear()
    SW.measure_delivered(here, case / "constant" / "polyMesh", {"engine": "bodyfit"}, "b1", types.SimpleNamespace())
    assert seen == ["view", "downloads"], "a view made again begins none"


@pytest.mark.parametrize("task, runs", [("run_simulation", "run_pipeline"), ("study_worker_turn", "run_worker")])
@pytest.mark.parametrize("fails", [False, True])
def test_the_worker_s_task_ends_with_its_result_whatever_is_still_made(case, store, monkeypatch, task, runs, fails):  # noqa: F811
    from meshpipeline.adapters.pipeline_execution import celery as C
    from meshpipeline.application import study_workers as SW
    hold = threading.Event()
    _made_by(monkeypatch, b"HXFS", hold=hold)

    def run(*a, **k):
        FI.begin(case, BUILD)
        if fails:
            raise RuntimeError("stopped")
        return {"status": "x"}
    monkeypatch.setattr(C, "held_for_update", lambda request, kwargs: None)
    monkeypatch.setattr(C if runs == "run_pipeline" else SW, runs, run)
    if fails:
        with pytest.raises(RuntimeError, match="stopped"):
            getattr(C, task)(job_id=JOB, study_id="s", build=1)
    else:
        assert getattr(C, task)(job_id=JOB, study_id="s", build=1) == {"status": "x"}
    assert FI._GOING[case].left and KEY not in store.objects
    hold.set()
    _wait(lambda: KEY in store.objects and not FI._GOING)


# ========================================================================================================== the routes
def test_the_page_gets_the_head_and_then_each_piece(case, asked):  # noqa: F811
    FI.begin(case, BUILD)
    _through()
    blob = asked.store.objects[KEY]
    n = int.from_bytes(blob[4:8], "little")
    r = asked.c.get(URL)
    assert r.status_code == 200 and r.headers["content-encoding"] == "gzip"
    head = r.json()
    assert r.content == gzip.decompress(blob[8:8 + n]) and head["cells"] == CELLS
    at = head["at"]
    assert not any(blob[8 + n:at])
    for size in [head["skin"], *(size for axis in head["axes"] for slab in axis["slabs"] for size in slab[4:])]:
        p = asked.c.get(URL, params={"at": at, "bytes": size})
        assert p.status_code == 200 and p.content == gzip.decompress(blob[at:at + size])
        assert "immutable" in p.headers["cache-control"] and "private" in p.headers["cache-control"]
        at += size
    assert at == len(blob), "every byte of the file is in a piece"
    assert asked.c.get(URL, params={"at": len(blob) - 5, "bytes": 6}).status_code == 416
    assert asked.c.get(URL, params={"at": len(blob) + 5, "bytes": 1}).status_code == 416
    assert asked.c.get(URL, params={"at": 8}).status_code == 422
    assert asked.calls == []


def test_a_build_of_the_part_reads_the_same_file(case, asked):  # noqa: F811
    _family(asked.led)
    FI.begin(case, BuildMesh(number=2, study_id=STUDY))
    _through()
    r = asked.c.get(f"/api/v1/parts/{SID}/builds/2/section.bin")
    assert r.status_code == 200 and r.json()["cells"] == CELLS


def test_on_its_way_for_as_long_as_its_worker_lives(case, asked, monkeypatch):  # noqa: F811
    from meshpipeline.application import study_service
    hold = threading.Event()
    _made_by(monkeypatch, b"HXFS\x01\x00\x00\x00x", hold=hold)
    monkeypatch.setattr(study_service, "BEAT_S", 0.2)
    FI.begin(case, BUILD)
    _wait(lambda: BM.mark_of(BUILD, FI.MARK))
    for _ in range(5):
        time.sleep(0.2)
        assert asked.c.get(URL).status_code == 202
    hold.set()
    _through()
    assert asked.c.get(URL, params={"at": 8, "bytes": 1}).status_code == 200 and asked.calls == []


def _stored(asked, case, key: str) -> None:  # noqa: F811
    """The case as its delivery stores it: under the mesher's own folder, a solver file in it."""
    (case / "export_fluent.zip").write_bytes(b"not read")
    with tarfile.open(case.parent / "case.tar.gz", "w:gz") as tar:
        tar.add(case, arcname="bodyfit_case")
    asked.store.objects[key] = (case.parent / "case.tar.gz").read_bytes()


@pytest.mark.parametrize("study", [False, True])
@pytest.mark.parametrize("ended", ["its machine went", "it was stopped"])
def test_one_lost_with_its_worker_is_made_from_the_stored_case(case, asked, monkeypatch, disk, study, ended):  # noqa: F811
    m = BuildMesh(number=4, study_id="st_1") if study else BUILD
    FI.begin(case, m)
    _through()
    whole = asked.store.objects.pop(m.key(INSIDE_FILE))
    _stored(asked, case, m.key("outputs/bodyfit_case.tar.gz" if study else "bodyfit_case.tar.gz"))
    asked.store.put_json(m.key(FI.MARK), {"at": 1.0} if ended == "its machine went" else {"at": time.time(), "lost": True})
    with pytest.raises(BI.InsideBeingMade):
        BI._made_or_asked(m)
    with pytest.raises(BI.InsideBeingMade):
        BI._made_or_asked(m)
    assert asked.calls == [{"job_id": m.job_id, "study_id": m.study_id, "build": m.number}], "asked for once"
    assert BI.make_inside(**asked.calls[0]) == {"status": "made"}
    assert asked.store.objects[m.key(INSIDE_FILE)] == whole and BI._made_or_asked(m) == m.key(INSIDE_FILE)
    assert BI.make_inside(**asked.calls[0]) == {"status": "kept already"} and not any(disk.iterdir())


def test_a_lost_one_waits_for_memory_and_is_given_up_only_when_the_mesh_has_none(case, asked, monkeypatch):  # noqa: F811
    from meshpipeline.engines import cfd_exports
    _made_by(monkeypatch, None)
    FI.begin(case, BUILD)
    _through()
    _stored(asked, case, f"jobs/{JOB}/bodyfit_case.tar.gz")
    asked.then = lambda kw: BI.make_inside(**kw)
    with monkeypatch.context() as mp:
        mp.setattr(cfd_exports, "free_bytes", lambda: 2.0 * 2 ** 30)
        assert asked.c.get(URL).status_code == 202
        r = asked.c.get(URL)
        assert (r.status_code, _said(r)) == (503, BI.NO_ROOM)
    monkeypatch.setattr(BI, "FAILED_AGAIN_S", 0)
    assert asked.c.get(URL).status_code == 202 and len(asked.calls) == 2
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (404, "The inside of this mesh could not be made.")
    assert asked.c.get(URL).status_code == 404 and len(asked.calls) == 2, "and is not asked for again"


@pytest.mark.parametrize("lost", [False, True])
def test_a_mesh_no_worker_can_hold_is_said_at_once(case, asked, monkeypatch, disk, lost):  # noqa: F811
    from meshpipeline.engines import flow_section
    from meshpipeline.sandbox import liveness
    monkeypatch.setattr(FI, "made", lambda ws, out: pytest.fail("not tried"))
    if lost:                                    # (its worker went before it had looked)
        asked.store.put_json(BUILD.key(FI.MARK), {"at": 1.0})
        _stored(asked, case, f"jobs/{JOB}/bodyfit_case.tar.gz")
        asked.then = lambda kw: BI.make_inside(**kw)
    need = flow_section.need_bytes(case)
    monkeypatch.setattr(liveness, "memory_in_use", lambda: (0, int(need / (1 - 2 * (1 - liveness.MEMORY_GUARD_SHARE))) - 1))
    if lost:
        assert asked.c.get(URL).status_code == 202
    else:
        FI.begin(case, BUILD)
        _through()
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (404, "This mesh is too large to be cut open here yet.")
    assert len(asked.calls) == lost and not any(disk.iterdir())


def test_one_lost_with_a_case_that_was_never_stored_is_said(case, asked, monkeypatch):  # noqa: F811
    _made_by(monkeypatch, None)
    FI.begin(case, BUILD)
    _through()
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (404, "The inside of this mesh could not be made.") and asked.calls == []
    assert asked.c.get(URL, params={"at": 8, "bytes": 1}).status_code == 404


@pytest.mark.parametrize("bundle", ["bodyfit_case.tar.gz", "openfoam_case.tar.gz", "openfoam_multiregion_case.tar.gz",
                                    "vmtk_case.tar.gz", "netgen_case.tar.gz"])
def test_a_flow_mesh_from_before_is_never_asked_to_be_made(asked, monkeypatch, bundle):  # noqa: F811
    import meshpipeline.persistence.repositories.artifact_repository as arepo

    class Rows:
        async def get_by_logical_key(self, db, job_id, key):
            return types.SimpleNamespace(storage_key=f"jobs/{JOB}/{bundle}") if key == "mesh_bundle" else None
    monkeypatch.setattr(arepo, "ArtifactRepository", Rows)
    asked.store.objects[f"jobs/{JOB}/mesh.msh"] = b"its surface"
    r = asked.c.get(URL)
    assert (r.status_code, _said(r)) == (404, "This mesh was stored without its inside. A new build has it.")
    assert asked.calls == []
    monkeypatch.setattr(BI, "_flow_bundles", set)
    assert asked.c.get(URL).status_code == 202 and len(asked.calls) == 1, "a solid's is, as before"


def test_a_study_s_flow_mesh_from_before_is_never_asked_to_be_made(asked):  # noqa: F811
    m = BuildMesh(number=2, study_id="st_9")
    asked.store.put_json("studies/st_9/b2/outputs.json", {"engine": "snappy", "outputs": [
        {"artifact_type": "mesh", "logical_key": "mesh", "storage_key": "studies/st_9/b2/outputs/mesh.msh"}]})
    asked.store.objects["studies/st_9/b2/outputs/mesh.msh"] = b"its surface"
    with pytest.raises(BI.NoInside, match="stored without its inside"):
        BI._made_or_asked(m)
    assert asked.calls == []
