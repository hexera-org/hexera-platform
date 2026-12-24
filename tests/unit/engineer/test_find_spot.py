# The place a gmsh build died at when it could not say (engineer/find_spot): each suspect on its own, and the stop is never kept
# from Opus for it.
from __future__ import annotations

import json
import os
import re
import sys
import time
from pathlib import Path
from types import SimpleNamespace

from meshpipeline.engineer import find_spot as FIND
from meshpipeline.engineer.routes import base as B
from meshpipeline.engineer.spot import SURFACE, Stopped


def _folder(tmp_path: Path, faces: int = 9, parts: int = 3, ran_s: float = 60.0) -> Path:
    scene = tmp_path / "scene.json"
    scene.write_text(json.dumps({"faces": [{"id": f"F{i}"} for i in range(1, faces + 1)],
                                 "parts": [{"id": f"P{i}"} for i in range(1, parts + 1)]}))
    (tmp_path / "job.json").write_text(json.dumps({"scene": str(scene)}))
    (tmp_path / "build.log").write_text("")
    end = time.time()
    os.utime(tmp_path / "job.json", (end - ran_s, end - ran_s))
    os.utime(tmp_path / "build.log", (end, end))
    return tmp_path


def _mesher(monkeypatch, kills=(), hangs=(), empty=()):
    """A mesher that ends (or hangs) on these faces; what it was asked for."""
    asked: list[int] = []

    def run_child(_module, args, *, stall_s, log, reader):
        lines, code = [], 0
        for t in json.loads(Path(args[0]).read_text())["find"]:
            asked.append(t)
            lines.append(f"find: {t} begins")
            if t in kills or t in hangs:
                code = -11 if t in kills else B.STALLED
                break
            lines.append(f"find: {t} " + ("failed: it was left empty" if t in empty else "meshed"))
        else:
            lines.append("find: all")
        log.write_text("\n".join(lines))
        return code, 0.1, ""
    monkeypatch.setattr(B, "run_child", run_child)
    _a_machine(monkeypatch)
    return asked


def _a_machine(monkeypatch, used_gb: float = 4.0, of_gb: float = 64.0, biggest_gb: float = 1.0) -> None:
    """The machine a build runs on, not the one these tests run on: its memory, and the biggest program there so far."""
    monkeypatch.setattr("meshpipeline.sandbox.liveness.memory_in_use", lambda: (int(used_gb * 2**30), int(of_gb * 2**30)))
    monkeypatch.setattr("resource.getrusage", lambda _who: SimpleNamespace(ru_maxrss=int(biggest_gb * 2**20)))


def test_as_many_are_looked_at_at_once_as_the_memory_left_holds(monkeypatch):
    _a_machine(monkeypatch, used_gb=4, of_gb=64, biggest_gb=20)
    assert [FIND._room(c) for c in (1, 2, 32)] == [1, 2, 3]
    _a_machine(monkeypatch, used_gb=60, of_gb=64, biggest_gb=20)
    assert FIND._room(32) == 1
    _a_machine(monkeypatch, biggest_gb=0)                                # (no program has run yet)
    assert FIND._room(32) == 32


def test_the_suspect_that_ends_the_mesher_is_the_place_and_no_other_face_is_looked_at(tmp_path, monkeypatch):
    asked = _mesher(monkeypatch, kills=(4,), empty=(3,))
    stop = FIND.complete(Stopped("died", [3, 4, 5], [], [], kind="crash"), _folder(tmp_path), cores=4, stall_s=9)
    assert stop.faces == [4] and stop.kind == "crash" and "F4: ended by signal 11 (SIGSEGV)" in str(stop) and sorted(asked) == [3, 4, 5]


def test_with_no_suspect_or_too_many_the_stop_goes_to_opus_at_once(tmp_path, monkeypatch):
    """An assembly of 86 parts (22 Dec): its parts are filled together, so every one of them is a suspect."""
    asked = _mesher(monkeypatch, kills=(2,))
    for was in (Stopped("died", [], [], [], kind="crash"), Stopped("died", [], list(range(1, 87)), [], kind="crash")):
        folder = _folder(tmp_path, parts=86)
        if was.parts:
            (folder / SURFACE).write_bytes(b"x")
        assert FIND.complete(was, folder, cores=32, stall_s=9) is was
    assert asked == []


def test_the_looking_ends_after_as_long_as_the_build_itself_ran(tmp_path, monkeypatch):
    """Real programs that never end: the stop goes on with what is known."""
    _a_machine(monkeypatch)
    busy = "import time\nwhile True:\n    print('busy', flush=True)\n    time.sleep(0.1)"
    monkeypatch.setattr(B, "run_child", lambda _m, _a, *, stall_s, log, reader: B.run_watched(
        [sys.executable, "-c", busy], log=log, stall_s=stall_s, reader=reader, poll_s=0.1))
    t0, was = time.monotonic(), Stopped("died", [3, 4], [], [], kind="crash")
    assert FIND.complete(was, _folder(tmp_path, ran_s=2.0), cores=4, stall_s=60) is was
    assert 1.5 < time.monotonic() - t0 < 20


def test_when_the_surface_stood_the_parts_are_filled_one_at_a_time(tmp_path, monkeypatch):
    _mesher(monkeypatch, kills=(2,))
    (_folder(tmp_path) / SURFACE).write_bytes(b"x")
    stop = FIND.complete(Stopped("died", [], [1, 2, 3], [], kind="crash"), tmp_path, cores=4, stall_s=9)
    assert stop.parts == [2] and stop.faces == []


def test_nothing_failing_alone_is_said_and_the_suspects_stand(tmp_path, monkeypatch):
    _mesher(monkeypatch, empty=(4,))
    was = Stopped("died", [3, 4], [], [], kind="crash")
    stop = FIND.complete(was, _folder(tmp_path), cores=3, stall_s=9)
    assert stop.faces == [3, 4] and "F4 came out empty" in str(stop)
    _mesher(monkeypatch)
    assert re.search("each one works", str(FIND.complete(was, tmp_path, cores=3, stall_s=9)))
    assert FIND.complete(was, _folder(tmp_path, faces=1), cores=3, stall_s=9) is was
