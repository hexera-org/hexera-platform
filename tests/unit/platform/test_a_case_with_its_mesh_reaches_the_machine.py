# Responsibility: Verify that a case which goes on from a finished mesh reaches the mesh machine however big that mesh is, on every
#   route that does so, and that the limits on what is unpacked stay limits: what the sender measured, and the disk\'s room.
# Boundaries: the real sending, the real entry point of the mesh image and the real way home, over a bucket in memory; the mesher is
#   stood in. The limits are set low instead of the files being made big.
from __future__ import annotations

import io
import json
import random
import tarfile
from collections import namedtuple
from pathlib import Path
from types import SimpleNamespace

import pytest

from meshpipeline.adapters.mesh_execution import cloud_run_client as C
from meshpipeline.adapters.mesh_execution import gcs_exchange
from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE, note_native_payload
from meshpipeline.engines import build_machine as BM
from meshpipeline.engines import dispatch
from meshpipeline.engines.snappy import stages as ST
from meshpipeline.runtime import mesh_runner
from meshpipeline.sandbox import safe_extract as SX

_n = random.Random(1)
MESH = "\n".join(f"({_n.random():.6f} {_n.random():.6f} {_n.random():.6f})" for _ in range(8000)).encode()
#: each limit an archive has by itself, set below what the mesh needs
LIMITS = {"packed": ("WORKSPACE_ARCHIVE_MAX_BYTES", 20_000), "unpacked": ("WORKSPACE_ARCHIVE_MAX_TOTAL_BYTES", 100_000),
          "one file": ("WORKSPACE_ARCHIVE_MAX_FILE_BYTES", 90_000)}


class Bucket:
    """A bucket whose objects say their metadata only when they are asked for it, as the real one\'s do."""

    def __init__(self):
        self.store: dict[str, tuple[bytes, dict | None]] = {}

    def blob(self, key, **_kw):
        return Blob(self, key)

    def get_blob(self, key):
        return Blob(self, key) if key in self.store else None


class Blob:
    def __init__(self, bucket, key):
        self.bucket, self.key, self.metadata = bucket, key, None

    def exists(self):
        return self.key in self.bucket.store

    def reload(self, **_kw):
        self.metadata = self.bucket.store[self.key][1]

    def upload_from_string(self, data, **_kw):
        self.bucket.store[self.key] = (data if isinstance(data, bytes) else str(data).encode(), self.metadata)

    def upload_from_filename(self, path, **_kw):
        self.upload_from_string(Path(path).read_bytes())

    def download_as_bytes(self, **_kw):
        return self.bucket.store[self.key][0]

    def download_to_filename(self, path, **_kw):
        Path(path).write_bytes(self.bucket.store[self.key][0])

    def delete(self, **_kw):
        self.bucket.store.pop(self.key, None)

    def open(self, mode, **_kw):
        return _Written(self) if "w" in mode else io.BytesIO(self.bucket.store[self.key][0])

    @property
    def size(self):
        return len(self.bucket.store[self.key][0])


class _Written(io.BytesIO):
    """What is written to a blob as a stream: there once it is closed."""

    def __init__(self, blob):
        super().__init__()
        self.blob = blob

    def close(self):
        if not self.closed:
            self.blob.upload_from_string(self.getvalue())
        super().close()


class Machine:
    """The mesh machine: the image\'s own entry point on what was sent, `on_the_way` first; `found` is what its mesher had."""

    def __init__(self, monkeypatch):
        self.bucket, self.found, self.on_the_way = Bucket(), None, lambda key: None
        monkeypatch.setattr(gcs_exchange, "storage_client", lambda: SimpleNamespace(bucket=lambda _name: self.bucket))
        monkeypatch.setattr(C, "require_cloudrun_config", lambda: None)
        monkeypatch.setattr(C, "worker_room", lambda *a, **k: None)
        monkeypatch.setattr(C.provcfg, "GCP_MESH_BUCKET", "b", raising=False)
        monkeypatch.setattr(C, "_start_or_fall_back", self.start)
        monkeypatch.setattr(mesh_runner, "_beacon", lambda *a, **k: None)
        monkeypatch.setattr(dispatch, "run_engine_local", self.mesher)

    def start(self, _on_vm, bucket, in_key, out_key, *, engine, timeout, **_kw):
        self.on_the_way(in_key)
        mesh_runner.run(f"gs://{bucket}/{in_key}", f"gs://{bucket}/{out_key}", engine, timeout)
        return SimpleNamespace(operation_name="op"), None, timeout

    def mesher(self, ws, *, engine, timeout):
        root = Path(ws)
        if (root / ST.KEPT / "snapped.tgz").is_file():
            ST.put_back(root, "snapped")
        self.found = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
        return {"rc": 0, "timed_out": False, "log_tail": "", "returned_bytes": dispatch.returned_bytes(ws)}


@pytest.fixture
def machine(monkeypatch):
    return Machine(monkeypatch)


def _written(ws, files):
    for name, data in files.items():
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_bytes(data)


def _case(ws):
    _written(ws, {"system/controlDict": b"x", "constant/polyMesh/points": MESH, "constant/polyMesh/owner": b"1"})
    return "constant/polyMesh/points"


def _declared(ws):
    at = _case(ws)
    _written(ws, {"left_here.bin": MESH})
    note_native_payload(ws, ["system", "constant"])
    return at


def _stage(ws):
    _written(ws, {"system/controlDict": b"x", f"{ST.KEPT}/snapped/serial/points": MESH})
    ST.pack(ws, ranks=1)
    return "constant/polyMesh/points"


def _build(module, *verb):
    def put(ws):
        run = ws.parent / "engineer"
        _written(run, {"scene/scene.json": b"{}", "builds/b1/mesh.msh": MESH, "builds/b3/mesh.msh": MESH,
                       "builds/b2/job.json": json.dumps({"rework_of": "b1"}).encode()})
        BM.pack(ws, module, [*verb, str(run / "builds" / "b2" / "job.json")], watch=False)
        return "run/builds/b1/mesh.msh"
    return put


ROUTES = {"hex core": ("bodyfit", _case), "declared files": ("vmtk", _declared), "snappy": ("snappy", _stage),
          "solid": ("gmsh", _build("meshpipeline.engineer.routes.gmsh_fea", "build")),
          "thin part": ("gmsh", _build("meshpipeline.engineer.routes.sheet_fea"))}


def _sent(ws, engine):
    return C._exchange(ws, engine=engine, timeout=60, operation_key="a" * 64, submit=True)


@pytest.mark.parametrize("past", list(LIMITS))
@pytest.mark.parametrize("name", list(ROUTES))
def test_a_mesh_past_the_general_limits_is_there_when_the_mesher_starts(name, past, machine, tmp_path, monkeypatch):
    engine, put = ROUTES[name]
    ws = tmp_path / "ws"
    ws.mkdir()
    at = put(ws)
    monkeypatch.setenv(LIMITS[past][0], str(LIMITS[past][1]))
    got = _sent(ws, engine)
    assert machine.found is not None, got["log_tail"]
    assert got["rc"] == 0 and machine.found[at] == MESH
    assert not {"left_here.bin", "run/builds/b3/mesh.msh"} & set(machine.found)


def test_more_than_the_sender_measured_is_refused_and_the_worker_reads_why(machine, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    _case(ws)

    def swapped(key):                                   # (an object that is not the one the word beside it was written for)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for n in ("points", "more"):
                info = tarfile.TarInfo(n)
                info.size = len(MESH)
                tf.addfile(info, io.BytesIO(MESH))
        machine.bucket.store[key] = (buf.getvalue(), machine.bucket.store[key][1])
    machine.on_the_way = swapped
    monkeypatch.setenv("WORKSPACE_ARCHIVE_MAX_TOTAL_BYTES", "1000")
    got = _sent(ws, "bodyfit")
    assert machine.found is None and got["rc"] == RC_INFRASTRUCTURE
    assert "could not unpack the case" in got["log_tail"] and f"over the {len(MESH) + 2} total cap" in got["log_tail"]
    assert (ws / "constant" / "polyMesh" / "points").read_bytes() == MESH


def test_an_archive_nobody_measured_keeps_the_general_limits(tmp_path, monkeypatch):
    base = SX.default_limits()
    for word in (None, {}, {"raw": "many"}, {"raw": -1}, {"raw": "5", "largest": "5", "packed": "5"}):
        assert SX.limits_for(word) == base
    lifted = SX.limits_for({"raw": str(10 ** 11), "largest": str(10 ** 10), "packed": str(10 ** 10)})
    assert (lifted.max_total_uncompressed_bytes, lifted.max_file_bytes, lifted.max_archive_bytes) == (10 ** 11, 10 ** 10, 10 ** 10)
    assert (lifted.max_entries, lifted.max_ratio, lifted.allow_symlinks) == (base.max_entries, base.max_ratio, False)
    # (a kept stage is held to the size it was packed at too)
    _stage(tmp_path)
    monkeypatch.setenv("WORKSPACE_ARCHIVE_MAX_TOTAL_BYTES", "1000")
    ST.write_record(tmp_path, sizes={})
    with pytest.raises(SX.WorkspaceExtractionError, match="over the 1000 total cap"):
        ST.put_back(tmp_path, "snapped")


def test_a_disk_too_small_is_said_before_a_byte_is_written(machine, tmp_path, monkeypatch):
    ws = tmp_path / "ws"
    ws.mkdir()
    _case(ws)
    free = namedtuple("Usage", "total used free")(9, 9, 100_000)
    machine.on_the_way = lambda _key: monkeypatch.setattr(SX.shutil, "disk_usage", lambda _p: free)
    opened: list = []
    monkeypatch.setattr(SX.tarfile.TarFile, "extractfile", lambda tf, m: opened.append(m.name))
    said = {}
    monkeypatch.setattr(gcs_exchange, "upload_result", lambda uri, where, result: said.update(result))
    machine.bucket.store["in"] = (C._tar_dir(ws), None)
    machine.on_the_way("in")
    mesh_runner.run("gs://b/in", "gs://b/out", "bodyfit", 60)
    assert "the disk has 0.0 GB free and unpacking needs 0.0 GB" in said["log_tail"]
    assert said["rc"] == RC_INFRASTRUCTURE and machine.found is None and not opened


def test_two_names_of_one_file_both_arrive_whole(tmp_path):
    """A file linked under a second name went into the archive as a link to the first, which the extractor refuses: the whole case."""
    ws, there = tmp_path / "ws", tmp_path / "there"
    (ws / "case").mkdir(parents=True)
    there.mkdir()
    (ws / "a.step").write_bytes(b"part" * 5000)
    for other in ("case/b.step", "case/c.step", "d.step"):
        (ws / other).hardlink_to(ws / "a.step")
    (ws / "case" / "other.txt").write_text("its own")
    packed = C._tar_dir(ws)
    sizes = C._submission_sizes(ws, packed)
    SX.safe_extract_tar(fileobj=io.BytesIO(packed), dest=there, limits=SX.limits_for(sizes))
    names = {p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()}
    assert names == {p.relative_to(there).as_posix() for p in there.rglob("*") if p.is_file()}
    assert all((there / n).read_bytes() == (ws / n).read_bytes() for n in names)
