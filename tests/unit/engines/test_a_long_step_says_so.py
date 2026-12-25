# Responsibility: Pin that a step a mesh machine computes in for long is said on the page: its name, and that it goes on.
# Boundaries: the bucket is a stand-in; the runner's beacon, the worker's wait and the line's own rules are the platform's.
from __future__ import annotations

import asyncio
import json
import threading
import time

from meshpipeline.adapters.mesh_execution import cloud_run_client as crc
from meshpipeline.adapters.mesh_execution import gcs_exchange
from meshpipeline.contracts import mesh_progress
from meshpipeline.engines import mesher_stage
from meshpipeline.engines.signs_of_life import FILE as LIFE
from meshpipeline.runtime import mesh_runner


class _Bucket:
    """One beacon and one result."""

    def __init__(self) -> None:
        self.said: list[bytes] = []
        self.result: bytes | None = None

    def get_blob(self, _key):
        return _Blob(lambda: self.said[-1], len(self.said)) if self.said else None

    def blob(self, _key):
        return _Blob(lambda: self.result)


class _Blob:
    def __init__(self, read, generation: int = 0) -> None:
        self.download_as_bytes, self.generation = read, generation

    def exists(self) -> bool:
        return self.download_as_bytes() is not None


class _Page:
    def __init__(self) -> None:
        self.lines: list[str] = []

    async def anarrate(self, _kind, line, **kw):
        self.lines.append(line)

    async def amesh_stage(self, *_a, **_k):
        pass


def test_a_long_step_of_a_spot_fix_on_a_kept_mesh_is_named_and_said_again_while_it_computes(tmp_path, monkeypatch):
    bucket, page, stop = _Bucket(), _Page(), threading.Event()
    monkeypatch.setattr(gcs_exchange, "upload_progress", lambda _uri, doc: bucket.said.append(json.dumps(doc).encode()))
    monkeypatch.setattr(crc, "POLL_S", 0.02)
    monkeypatch.setattr(crc, "BEAT_S", 0.3)
    # the kept mesh's folder comes with the steps of the build before
    for key in ("wall", "cubes", "layers"):
        mesher_stage.note(tmp_path, key, key)

    def machine():
        mesher_stage.note(tmp_path, "layers", "adding wall layers")
        end = time.monotonic() + 1.5
        while time.monotonic() < end:           # our own code writes where it stands, and nothing else
            with (tmp_path / LIFE).open("a") as fh:
                fh.write("1 P prism_layers.py build:1\n")
            time.sleep(0.05)
        bucket.result = b"{}"

    async def run():
        with mesh_progress.relayed(page, tmp_path / "builds" / "b2", 2, unit="cells"):
            await asyncio.to_thread(crc._poll_gcs_json, bucket, "result", 60.0, "progress")
    beacon = threading.Thread(target=mesh_runner._beacon, args=(str(tmp_path), "out", stop), kwargs={"every_s": 0.02, "pulse_s": 0.1})
    work = threading.Thread(target=machine)
    beacon.start()
    work.start()
    try:
        asyncio.run(run())
    finally:
        stop.set()
        beacon.join()
        work.join()
    named = [i for i, line in enumerate(page.lines) if "layers" in line and not line.startswith("Still")]
    assert named and sum(line.startswith("Still") and "layers" in line for line in page.lines[named[-1]:]) >= 2, page.lines
