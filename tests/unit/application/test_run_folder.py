# Responsibility: Verify that the folder a run works in is whole in the store while the run goes on, and comes back whole on another
#   machine: what was finished, nothing half made, no byte changed, and nothing left behind when the run is over.
# Boundaries: a real folder and a store that is a folder; the graph and the database are tests/integration/test_a_run_goes_on.py's.
from __future__ import annotations

import json
import shutil
import threading
import time

import pytest
from tests.unit.engineer.going_run import Folder

import meshpipeline.settings.runtime as rtcfg
from meshpipeline.application import run_folder as RF
from meshpipeline.application.run_folder import RunFolder, Stands
from meshpipeline.engines import bucket_files as BF

JOB = "job-1"


@pytest.fixture
def run(tmp_path, monkeypatch):
    """A run's folder with a repaired part, a finished build and one that is being made."""
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", tmp_path / "ws")
    monkeypatch.setattr(BF, "_ledger", lambda: tmp_path / "ledger")
    root = tmp_path / "ws" / JOB
    engineer = root / "generation_1" / "attempt_1" / "engineer"
    (root / "geometry").mkdir(parents=True)
    (root / "geometry" / "part.step").write_text("as it came")
    (root / "geometry" / "part-repaired.step").write_text("repaired")
    for b, done in (("b1", True), ("b2", False)):
        (engineer / "builds" / b).mkdir(parents=True)
        (engineer / "builds" / b / "mesh.msh").write_bytes(b.encode() * 5000)
        if done:
            (engineer / "builds" / b / "result.json").write_text(json.dumps({"ok": True}))
    (engineer / "session.json").write_text(json.dumps({"builds": {"b1": {}}}))
    store = Folder(tmp_path / "store")
    return root, engineer, store


def _files(root):
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file() and p.name != RF.HERE}


def _copied(store, claim=1, **more):
    folder = RunFolder(JOB, claim, store=store, **more)
    folder.asks()
    assert folder.copies()
    return folder


def test_a_folder_lost_with_its_machine_comes_back_as_it_was_but_for_what_was_half_made(run):
    root, _engineer, store = run
    _copied(store, leave_out=[root / "geometry" / "part.step"])
    was = _files(root)
    shutil.rmtree(root)
    here, doc = RF.stands(JOB, 2, store=store)
    assert (here, doc is not None) == (Stands(1, 1), True)
    # (the part as it came is fetched for every worker; a build with no end is made again from its start)
    assert _files(root) == {k: v for k, v in was.items() if not k.endswith("part.step") and "/b2/" not in k}


def test_the_same_machine_goes_on_with_what_it_has(run):
    root, engineer, store = run
    folder = _copied(store)
    folder.begins()
    folder.ends()
    (engineer / "later.json").write_text("{}")
    here, doc = RF.stands(JOB, 2, store=store)
    assert doc is None and here.holds(1, 10 ** 6) and (engineer / "later.json").is_file()


def test_a_machine_that_had_the_run_before_another_one_does_not_go_on_with_its_old_folder(run):
    root, engineer, store = run
    first = _copied(store)
    first.begins()
    first.ends()
    old = _files(root)
    shutil.copytree(root, root.parent / "aside")
    # another machine had it since, and built on
    (engineer / "session.json").write_text(json.dumps({"builds": {"b1": {}, "b3": {}}}))
    _copied(store, claim=2)
    shutil.rmtree(root)
    shutil.move(root.parent / "aside", root)
    assert _files(root) == old
    here, _doc = RF.stands(JOB, 3, store=store)
    assert here == Stands(2, 1) and "b3" in (engineer / "session.json").read_text()


def test_a_step_counts_only_when_the_list_covers_it(run):
    _root, _engineer, store = run
    folder = _copied(store)
    n = folder.asks()                       # (saved, and its machine gone before the next copy)
    here, _doc = RF.stands(JOB, 2, store=store)
    assert here.holds(1, 1) and not here.holds(1, n) and not here.holds(2, 0)


def test_a_folder_of_a_moment_is_not_sent(run):
    """A build on its way to its machine and back, a mesh laid out for a check: what is in them is kept where it belongs."""
    from meshpipeline.engines.build_machine import SENT_FROM
    from meshpipeline.pipeline.delivery_checks import CHECKED_IN, SOLVED_IN
    root, engineer, store = run
    was = {k: v for k, v in _files(root).items() if "/b2/" not in k}
    for name in (f"{SENT_FROM}x1", CHECKED_IN, f"{SOLVED_IN}x2"):
        (engineer / name / "constant").mkdir(parents=True)
        (engineer / name / "constant" / "owner").write_text("the same mesh again")
    _copied(store)
    shutil.rmtree(root)
    RF.bring(root, RF.stands(JOB, 2, store=store)[1], store=store)
    assert _files(root) == was


def test_only_what_is_new_is_sent_again(run):
    root, engineer, store = run
    folder = _copied(store)
    time.sleep(0.01)
    long_ago = time.time_ns() - 60 * 10 ** 9
    import os
    for p in root.rglob("*"):
        if p.is_file():
            os.utime(p, ns=(long_ago, long_ago))
    folder.copies()
    before = {p.name for p in store.root.iterdir()}
    assert not folder.copies(), "a folder nothing changed in was sent again"
    (engineer / "session.json").write_text(json.dumps({"builds": {"b1": {}}, "more": 1}))
    assert folder.copies()
    new = [p for p in store.root.iterdir() if p.name not in before]
    assert len(new) == 1 and new[0].stat().st_size < 2000
    shutil.rmtree(root)
    RF.stands(JOB, 2, store=store)
    assert json.loads((engineer / "session.json").read_text())["more"] == 1 and (engineer / "builds/b1/mesh.msh").is_file()


def test_a_big_file_the_bucket_has_already_is_named_and_not_sent(run, monkeypatch):
    import hashlib
    import io

    from meshpipeline.contracts import kept_objects as KO
    root, engineer, store = run
    monkeypatch.setattr(BF, "PACK_FROM_BYTES", 5000)
    mesh = engineer / "builds" / "b1" / "mesh.msh"
    packed = io.BytesIO()
    raw, gz, md5, crc = BF.pack(mesh, packed)
    BF.remember([BF.Kept(rel="mesh.msh", bucket="exchange", key="k", bytes=raw, gz_bytes=gz, gz_md5=md5, mode=0o644, fetch=True,
                         crc32=crc, sha256=hashlib.sha256(mesh.read_bytes()).hexdigest())])
    monkeypatch.setattr(KO, "_reader", lambda bucket, key: io.BytesIO(packed.getvalue()))
    _copied(store)
    was = mesh.read_bytes()
    rows = RF._list(store, JOB, 1)["files"]
    assert rows["generation_1/attempt_1/engineer/builds/b1/mesh.msh"]["held"]["key"] == "k"
    assert len(list(store.root.iterdir())) == 2, "the mesh was sent though the bucket has it"
    shutil.rmtree(root)
    RF.stands(JOB, 2, store=store)
    assert mesh.read_bytes() == was
    # ... and when the bucket has it no more, nothing is taken for the whole folder
    monkeypatch.setattr(KO, "_reader", lambda bucket, key: io.BytesIO(b""))
    shutil.rmtree(root)
    assert RF.stands(JOB, 2, store=store) == (RF.NOTHING, None)


def test_a_folder_that_did_not_come_back_whole_counts_for_nothing_even_for_the_next_worker_here(run, monkeypatch):
    root, _engineer, store = run
    _copied(store)
    shutil.rmtree(root)
    monkeypatch.setattr(RF, "_unpacked", lambda *a: (_ for _ in ()).throw(OSError("the store is away")))
    assert RF.stands(JOB, 2, store=store) == (RF.NOTHING, None)
    monkeypatch.undo()
    monkeypatch.setattr(rtcfg, "WORKSPACE_BASE", root.parent)
    assert RF.stands(JOB, 3, store=store)[0] == Stands(1, 1)


def test_a_finished_statement_never_comes_back_without_what_it_speaks_of(run):
    """While builds are written as fast as they can be, every copy holds each build it calls finished, whole."""
    root, engineer, store = run
    over = threading.Event()

    def builds():
        for i in range(3, 400):
            out = engineer / "builds" / f"b{i}"
            out.mkdir()
            (out / "mesh.msh").write_bytes(f"b{i}".encode() * 3000)
            (out / "result.json").write_text(json.dumps({"ok": True, "bytes": len(f"b{i}") * 3000}))
            s = json.loads((engineer / "session.json").read_text())
            s["builds"][f"b{i}"] = {}
            tmp = engineer / "session.json.tmp"
            tmp.write_text(json.dumps(s))
            tmp.replace(engineer / "session.json")
            if over.is_set():
                return
    folder = RunFolder(JOB, 1, store=store)
    writer = threading.Thread(target=builds)
    writer.start()
    try:
        for _ in range(6):
            folder.asks()
            folder.copies()
            doc = RF._list(store, JOB, 1)
            there = store.root.parent / "elsewhere"
            shutil.rmtree(there, ignore_errors=True)
            RF.bring(there, {**doc, "root": str(there)}, store=store)
            at = there / "generation_1" / "attempt_1" / "engineer"
            for b in json.loads((at / "session.json").read_text())["builds"]:
                said = json.loads((at / "builds" / b / "result.json").read_text())
                assert b == "b1" or (at / "builds" / b / "mesh.msh").stat().st_size == said["bytes"]
    finally:
        over.set()
        writer.join()


def test_nothing_is_left_of_a_run_that_is_over(run):
    _root, engineer, store = run
    folder = _copied(store)
    (engineer / "more.txt").write_text("more")
    folder.copies()
    _copied(store, claim=2)
    assert RF.let_go(JOB, 2, store=store) and not list(store.root.iterdir())


def test_a_store_that_is_away_never_ends_the_run_and_is_asked_again(run, monkeypatch):
    _root, _engineer, store = run
    monkeypatch.setattr(RF, "AGAIN_S", (0.05,))
    monkeypatch.setattr(RF, "BEAT_S", 0.05)
    fails = [3]
    there = store.upload_file

    def upload_file(**kw):
        if fails[0]:
            fails[0] -= 1
            raise OSError("away")
        return there(**kw)
    monkeypatch.setattr(store, "upload_file", upload_file)
    folder = RunFolder(JOB, 1, store=store)
    n = folder.asks()
    folder.begins()
    until = time.monotonic() + 20
    while folder._done < n and time.monotonic() < until:
        time.sleep(0.02)
    folder.ends()
    assert RF._list(store, JOB, 1)["covers"] == n
