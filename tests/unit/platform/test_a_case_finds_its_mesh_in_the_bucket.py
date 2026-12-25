# Responsibility: Verify that a step which goes on from a finished mesh finds that mesh in the bucket its machine left it in: nothing
#   big is packed or sent for it, on every route; that what is brought is the very file; and that a missing one costs a sending only.
# Boundaries: the real sending, the real entry point of the mesh image and the real way home, over a bucket in memory; the mesher is
#   stood in, and a "big" file is a few hundred kilobytes.
from __future__ import annotations

import io
import json
import os
import shutil
import tarfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from tests.unit.platform.test_a_case_with_its_mesh_reaches_the_machine import (
    LIMITS,
    MESH,
    ROUTES,
    Machine,
    _case,
    _written,
)

from meshpipeline.adapters.mesh_execution import cloud_run_client as C
from meshpipeline.adapters.mesh_execution import gce_vm as G
from meshpipeline.adapters.mesh_execution import gcs_exchange
from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE
from meshpipeline.engines import bucket_files as BF
from meshpipeline.engines import dispatch
from meshpipeline.runtime import mesh_runner

POINTS = "constant/polyMesh/points"


@pytest.fixture
def machine(monkeypatch, tmp_path):
    monkeypatch.setattr(BF, "PACK_FROM_BYTES", 100_000)
    monkeypatch.setattr(BF, "_ledger", lambda: tmp_path / "ledger")
    return Machine(monkeypatch)


def _sent(ws, engine="bodyfit", run="a"):
    return C._exchange(ws, engine=engine, timeout=60, operation_key=run * 64, submit=True)


def _archive(machine, monkeypatch):
    """The names in the archive of the next case, the word beside it, and the files packed on their own for it, as they stand
    when its machine starts."""
    seen: dict = {}
    packed: list = []
    real = BF.pack
    monkeypatch.setattr(BF, "pack", lambda src, *a, **k: packed.append(src.name) or real(src, *a, **k))

    def look(key):
        data, word = machine.bucket.store[key]
        with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
            seen.update(names=tf.getnames(), word=word, bytes=len(data), objects=set(machine.bucket.store), packed=list(packed))
    machine.on_the_way, machine.packed = look, packed
    return seen


def _made(machine, tmp_path, monkeypatch):
    """A first step whose mesher makes a mesh, come home; its folder."""
    ws = tmp_path / "builds" / "b1"
    _written(ws, {"system/controlDict": b"x"})

    def makes(root, *, engine, timeout):
        _written(Path(root), {POINTS: MESH, "constant/polyMesh/owner": b"1"})
        return {"rc": 0, "timed_out": False, "log_tail": "", "returned_bytes": dispatch.returned_bytes(root)}
    monkeypatch.setattr(dispatch, "run_engine_local", makes)
    assert _sent(ws)["rc"] == 0 and (ws / POINTS).read_bytes() == MESH
    monkeypatch.setattr(dispatch, "run_engine_local", machine.mesher)
    return ws


def _next(ws, tmp_path):
    """The next step's case: the base's mesh copied into a folder of its own."""
    out = tmp_path / "builds" / "b2" / "case"
    shutil.copytree(ws / "constant", out / "constant")
    _written(out, {"system/controlDict": b"y"})
    return out


def test_the_next_step_names_the_mesh_and_sends_none_of_it(machine, tmp_path, monkeypatch):
    ws = _next(_made(machine, tmp_path, monkeypatch), tmp_path)
    objects, seen = {k for k in machine.bucket.store if ".kept/" in k}, _archive(machine, monkeypatch)
    assert _sent(ws, run="b")["rc"] == 0
    assert POINTS not in seen["names"] and BF.HELD_FILE in seen["names"] and not seen["packed"]
    assert seen["bytes"] < len(MESH) / 50 and seen["word"]["held"] == str(len(MESH))
    assert {k for k in seen["objects"] if ".kept/" in k} == objects
    assert machine.found[POINTS] == MESH and machine.found["system/controlDict"] == b"y"
    assert BF.HELD_FILE not in machine.found                # (the mesher sees the case as it was written)
    assert not (ws / BF.HELD_FILE).exists()


@pytest.mark.parametrize("name", list(ROUTES))
def test_on_every_route_the_second_step_from_one_mesh_sends_none_of_it(name, machine, tmp_path, monkeypatch):
    engine, put = ROUTES[name]
    seen = _archive(machine, monkeypatch)
    for limit, value in LIMITS.values():
        monkeypatch.setenv(limit, str(value))
    for run in "ab":
        ws = tmp_path / run / "ws"
        ws.mkdir(parents=True)
        at = put(ws)
        machine.found = None
        machine.packed.clear()          # (its own mesh goes home packed too)
        got = _sent(ws, engine, run)
        assert machine.found is not None, got["log_tail"]
        assert machine.found[at] == MESH
        if name != "snappy":            # (its kept stage is one packed file, new each time it is packed)
            assert at not in seen["names"]
            assert seen["packed"] == ([Path(at).name] if run == "a" else [])


def test_a_mesh_the_bucket_lost_is_sent_again(machine, tmp_path, monkeypatch):
    ws = _next(_made(machine, tmp_path, monkeypatch), tmp_path)
    for k in [k for k in machine.bucket.store if ".kept/" in k]:
        del machine.bucket.store[k]
    assert _sent(ws, run="b")["rc"] == 0 and machine.found[POINTS] == MESH


def test_a_mesh_changed_since_is_sent_as_it_is_now(machine, tmp_path, monkeypatch):
    ws = _next(_made(machine, tmp_path, monkeypatch), tmp_path)
    now = MESH[:-9] + b"000000000"
    (ws / POINTS).write_bytes(now)
    assert _sent(ws, run="b")["rc"] == 0 and machine.found[POINTS] == now


@pytest.mark.parametrize("wrong", ["another file", "gone on the way", "more than was measured", "another bucket"])
def test_what_is_brought_is_the_very_file_or_the_run_says_why(wrong, machine, tmp_path, monkeypatch):
    ws = _next(_made(machine, tmp_path, monkeypatch), tmp_path)
    (key,) = [k for k in machine.bucket.store if ".kept/" in k]

    def spoil(in_key):
        data, word = machine.bucket.store[in_key]
        if wrong == "another file":
            (tmp_path / "other").write_bytes(MESH[::-1])
            sink = io.BytesIO()
            BF.pack(tmp_path / "other", sink)
            machine.bucket.store[key] = (sink.getvalue(), None)
        elif wrong == "gone on the way":
            del machine.bucket.store[key]
        else:
            if wrong == "another bucket":
                buf = io.BytesIO()
                BF.write_record(tmp_path, [BF.Kept(**{**vars(BF.known(BF.digest(ws / POINTS), rel=POINTS, mode=0o644)), "bucket": "c"})],
                                BF.HELD_FILE)
                with tarfile.open(fileobj=buf, mode="w:gz") as tf:
                    tf.add(tmp_path / BF.HELD_FILE, arcname=BF.HELD_FILE)
                data = buf.getvalue()
            machine.bucket.store[in_key] = (data, {**word, "held": "1000"} if wrong == "more than was measured" else word)
    machine.on_the_way = spoil
    got = _sent(ws, run="b")
    assert machine.found is None and got["rc"] == RC_INFRASTRUCTURE
    assert "its mesh could not be brought from the bucket" in got["log_tail"]
    # ... and the next try sends the file again
    seen = _archive(machine, monkeypatch)
    assert _sent(ws, run="c")["rc"] == 0 and machine.found[POINTS] == MESH and seen["packed"] == ["points"]


def test_a_disk_too_small_for_the_mesh_is_said(machine, tmp_path, monkeypatch):
    ws = _next(_made(machine, tmp_path, monkeypatch), tmp_path)
    machine.on_the_way = lambda _key: monkeypatch.setattr(BF.shutil, "disk_usage", lambda _p: SimpleNamespace(free=100_000))
    assert "the disk has 0.0 GB free and the case's mesh needs 0.0 GB" in _sent(ws, run="b")["log_tail"]


def test_a_bucket_that_takes_no_file_of_its_own_still_gets_the_case(machine, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    _case(ws)
    seen = _archive(machine, monkeypatch)

    def refused(_bucket, _key):
        raise OSError("no")
    monkeypatch.setattr(gcs_exchange, "kept_writer", refused)
    assert _sent(ws)["rc"] == 0 and machine.found[POINTS] == MESH
    assert POINTS in seen["names"] and BF.HELD_FILE not in seen["names"]


def test_what_is_known_is_forgotten_with_the_buckets_own_time(tmp_path, monkeypatch):
    monkeypatch.setattr(BF, "_ledger", lambda: tmp_path / "ledger")
    row = BF.Kept(rel="p", bucket="b", key="k", bytes=5, gz_bytes=4, gz_md5="m", mode=0o644, crc32=7, sha256="c" * 64)
    BF.remember([row, BF.Kept(rel="q", bucket="b", key="k", bytes=5, gz_bytes=4, gz_md5="m", mode=0o644)])
    assert [p.name for p in (tmp_path / "ledger").iterdir()] == ["c" * 64]
    got = BF.known("c" * 64, rel="r", mode=0o600)
    assert (got.rel, got.key, got.mode, got.fetch, got.sha256) == ("r", "k", 0o600, True, "c" * 64)
    os.utime(tmp_path / "ledger" / ("c" * 64), (1, 1))
    BF.remember([])
    assert BF.known("c" * 64, rel="r", mode=0o600) is None


def test_a_machine_whose_run_ended_early_is_still_its_jobs(monkeypatch):
    """A run that ends before its mesher starts leaves a word of when, so its machine takes the next run."""
    from meshpipeline.artifact_keys import progress_key_beside, result_key_beside
    vm = {"name": "m", "metadata": {"items": [{"key": "input-uri", "value": "gs://b/jobs/k/input.tar.gz"},
                                              {"key": "output-uri", "value": "gs://b/jobs/k/output.tar.gz"}]}}
    at = datetime.now(UTC) - timedelta(seconds=40)
    for key in (result_key_beside("jobs/k/output.tar.gz"), progress_key_beside("jobs/k/output.tar.gz")):
        store = {key: SimpleNamespace(updated=at)}
        bucket = SimpleNamespace(get_blob=store.get, blob=lambda k, s=store: SimpleNamespace(exists=lambda: k in s))
        monkeypatch.setattr(gcs_exchange, "storage_client", lambda b=bucket: SimpleNamespace(bucket=lambda _n: b))
        done, idle = G._last_run(vm)
        assert done and 39 < idle < 60
    # ... and the runner's first word comes before the case is unpacked
    said: list = []

    def unpacking(_uri):
        said.append("unpacking")
        raise SystemExit
    monkeypatch.setattr(gcs_exchange, "upload_progress", lambda uri, stage: said.append(stage["key"]))
    monkeypatch.setattr(gcs_exchange, "download_workspace", unpacking)
    with pytest.raises(SystemExit):
        mesh_runner.run("gs://b/in", "gs://b/out", "bodyfit", 60)
    assert said == ["starting", "unpacking"]


def test_the_record_of_a_result_says_what_each_file_is(tmp_path):
    p = tmp_path / "mesh.inp"
    p.write_bytes(MESH)
    row = BF.Kept(rel="mesh.inp", bucket="b", key="k", bytes=5, gz_bytes=4, gz_md5="m", mode=0o644, sha256=BF.digest(p))
    BF.write_record(tmp_path, [row])
    assert BF.read_record(tmp_path)["mesh.inp"].sha256 == row.sha256 and len(row.sha256) == 64
    doc = json.loads((tmp_path / BF.KEPT_FILE).read_text())
    del doc["files"]["mesh.inp"]["sha256"]                  # (a result from before the content was noted)
    (tmp_path / BF.KEPT_FILE).write_text(json.dumps(doc))
    assert BF.read_record(tmp_path)["mesh.inp"].sha256 == ""
