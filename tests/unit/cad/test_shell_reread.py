# Responsibility: Verify RE-READ (cad/midsurface): shell_run's re-reads of the same part - without its short plates,
# then with its slivers kept - made in the warm extraction process reuse every stage the changed setting does not
# reach, and come out the same as made from nothing, to the byte.
# Boundaries: parts built in the test (tests/shell_fixtures.py); no cache (each reading is made, or re-read).
from __future__ import annotations

import json

import pytest

pytest.importorskip("OCP.BRepPrimAPI")

from tests import shell_fixtures as sf  # noqa: E402

from meshpipeline.cad import midsurface as ms  # noqa: E402

READS = [{}, {"plates": False}, {"slivers": False}]


def _same(a, b) -> None:
    ra = {k: v for k, v in json.loads((a / ms.RECORD_FILE).read_text()).items() if k != "seconds"}
    rb = {k: v for k, v in json.loads((b / ms.RECORD_FILE).read_text()).items() if k != "seconds"}
    assert ra == rb
    assert (a / ms.SURFACE_FILE).read_bytes() == (b / ms.SURFACE_FILE).read_bytes()


def test_the_re_reads_in_the_warm_process_are_the_fresh_readings(tmp_path):
    step = sf.write_step(sf.box_section(), tmp_path / "box.step")
    for k, kw in enumerate(READS):
        ms.extract_file(step, tmp_path / f"fresh{k}", mm_per_unit=1.0, deadline_s=300, **kw)
    with ms.warm_extractions():
        for k, kw in enumerate(READS):
            ms.extract_file(step, tmp_path / f"warm{k}", mm_per_unit=1.0, deadline_s=300, **kw)
        assert ms._WARM.get("n") == len(READS)          # (one process for all three)
    assert not ms._WARM
    for k in range(len(READS)):
        _same(tmp_path / f"fresh{k}", tmp_path / f"warm{k}")


def test_a_re_read_reads_the_walls_once(tmp_path, monkeypatch):
    monkeypatch.setenv("HEXERA_SHELL_REREAD", "1")
    step = sf.write_step(sf.t_joint(), tmp_path / "t.step")
    seen: list[str] = []
    real = ms.fork_map

    def counted(fn, items, **kw):
        seen.append(kw.get("what", ""))
        return real(fn, items, **kw)

    monkeypatch.setattr(ms, "fork_map", counted)
    ms.extract_file(step, tmp_path / "a", mm_per_unit=1.0, deadline_s=0)
    first = list(seen)
    seen.clear()
    ms.extract_file(step, tmp_path / "b", mm_per_unit=1.0, deadline_s=0, slivers=False)
    assert "wall pairs" in first and "wall pairs" not in seen and "mid-faces" not in seen
    monkeypatch.delenv("HEXERA_SHELL_REREAD")
    ms.extract_file(step, tmp_path / "c", mm_per_unit=1.0, deadline_s=0, slivers=False)
    _same(tmp_path / "b", tmp_path / "c")


def test_a_wall_that_stands_still_is_named_and_left_out_with_every_other_one_kept(tmp_path, monkeypatch):
    import time

    monkeypatch.setenv("HEXERA_SHELL_REREAD", "1")
    monkeypatch.setattr(ms, "STILL_S", 0.6)
    step = sf.write_step(sf.t_joint(), tmp_path / "t.step")
    made: list[tuple[str, int]] = []
    real_map, real_mid = ms.fork_map, ms.mid_faces

    def forked(fn, items, **kw):
        made.append((kw.get("what", ""), len(items)))
        return real_map(fn, items, **{**kw, "n_workers": 2} if kw.get("what") == "mid-faces" and len(items) > 1 else kw)

    def one_hangs(a, b, t, fuzzy):
        if abs(ms._area(a) - small) < 1e-9 or abs(ms._area(b) - small) < 1e-9:
            time.sleep(60)
        return real_mid(a, b, t, fuzzy)

    whole = ms.extract_file(step, tmp_path / "whole", mm_per_unit=1.0, deadline_s=0)
    walls = [p for p in whole["pairs"] if p["even"]]
    area = {f"Face_{k + 1}": ms._area(f) for k, f in enumerate(ms._faces(ms._read_once(step)))}
    small = min(area[f] for p in walls for f in p["faces"])
    hung = next(p["faces"] for p in walls if small in [area[f] for f in p["faces"]])
    ms._RR.clear()
    ms._READ_ONCE.clear()
    monkeypatch.setattr(ms, "fork_map", forked)
    monkeypatch.setattr(ms, "mid_faces", one_hangs)
    at = ms.extract_file(step, tmp_path / "a", mm_per_unit=1.0, deadline_s=0)["stopped_at"]
    assert at["step"] == "making the mid-face of a wall" and sorted(hung) in [sorted(w) for w in at["walls"]]
    assert at["still_s"] >= round(ms.ASLEEP * 0.6, 1) and at["made"] == at["of"] - len(at["walls"]) > 0 and at["at_mm"] and at["parts"]
    assert not list((tmp_path / "a").glob("extract_at_*"))
    made.clear()
    again = ms.extract_file(step, tmp_path / "b", mm_per_unit=1.0, deadline_s=0, walls_out=at["walls"])
    assert "stopped_at" not in again and ("mid-faces", 0) in made and ("wall pairs", 0) not in made
    (left,) = [p for p in again["pairs"] if sorted(p["faces"]) == sorted(hung)]
    assert not left["even"] and "left out" in left["why"]
