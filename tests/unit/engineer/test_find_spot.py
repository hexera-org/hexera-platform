# The place a gmsh build died at when it could not say (engineer/find_spot): one face, or part, at a time.
from __future__ import annotations

import json
import re
from pathlib import Path

from meshpipeline.engineer import find_spot as FIND
from meshpipeline.engineer.routes import base as B
from meshpipeline.engineer.spot import SURFACE, Stopped


def _folder(tmp_path: Path, faces: int = 9, parts: int = 3) -> Path:
    scene = tmp_path / "scene.json"
    scene.write_text(json.dumps({"faces": [{"id": f"F{i}"} for i in range(1, faces + 1)],
                                 "parts": [{"id": f"P{i}"} for i in range(1, parts + 1)]}))
    (tmp_path / "job.json").write_text(json.dumps({"scene": str(scene)}))
    return tmp_path


def _mesher(monkeypatch, kills=(), hangs=(), empty=()):
    """A mesher that ends (or hangs) on these faces; what it was asked for."""
    asked: list[int] = []

    def run_child(_module, args, *, stall_s, log):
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
    return asked


def test_the_suspects_go_first_and_the_one_that_ends_the_mesher_is_the_place(tmp_path, monkeypatch):
    asked = _mesher(monkeypatch, kills=(4,), empty=(3,))
    stop = FIND.complete(Stopped("died", [3, 4, 5], [], [], kind="crash"), _folder(tmp_path), cores=2, stall_s=9)
    assert stop.faces == [4] and stop.kind == "crash" and "F4: exit -11" in str(stop) and sorted(asked) == [3, 4, 5]


def test_with_no_suspect_every_face_is_gone_through_and_every_culprit_found(tmp_path, monkeypatch):
    asked = _mesher(monkeypatch, kills=(2,), hangs=(8,))
    stop = FIND.complete(Stopped("died", [], [], [], kind="crash"), _folder(tmp_path), cores=4, stall_s=9)
    assert stop.faces == [2, 8] and "quiet" in str(stop) and set(asked) == set(range(1, 10))


def test_when_the_surface_stood_the_parts_are_filled_one_at_a_time(tmp_path, monkeypatch):
    _mesher(monkeypatch, kills=(2,))
    (_folder(tmp_path) / SURFACE).write_bytes(b"x")
    stop = FIND.complete(Stopped("died", [], [1, 2, 3], [], kind="crash"), tmp_path, cores=1, stall_s=9)
    assert stop.parts == [2] and stop.faces == []


def test_nothing_failing_alone_is_said_and_the_suspects_stand(tmp_path, monkeypatch):
    _mesher(monkeypatch, empty=(6,))
    was = Stopped("died", [3, 4], [], [], kind="crash")
    stop = FIND.complete(was, _folder(tmp_path), cores=3, stall_s=9)
    assert stop.faces == [3, 4] and "F6 came out empty" in str(stop)
    _mesher(monkeypatch)
    assert re.search("each one works", str(FIND.complete(was, tmp_path, cores=3, stall_s=9)))
    assert FIND.complete(was, _folder(tmp_path, faces=1), cores=3, stall_s=9) is was
