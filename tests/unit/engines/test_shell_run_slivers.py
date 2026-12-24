# Responsibility: Hold that a sheet whose mesh failed is not read again by the code: Opus is told what the reading of the walls
# did (short plates read as walls, slivers dropped) and reads them otherwise itself, or the failure is said.
# Boundaries: the extraction and the mesher are replaced by stand-ins that record their calls; no OpenCASCADE run, no
# gmsh, no files but the run's own record.
from __future__ import annotations

import pytest

from meshpipeline.cad import midsurface as ms
from meshpipeline.engines import shell_run
from meshpipeline.engines import shell_spot as S
from meshpipeline.engines.gmsh import shell_adapter as sa

SLIVER_NOTE = "Part_1: 3 sliver face(s) under a tenth of a wall wide dropped and their neighbours sewn across them (SHELL-16)."


def _record(notes: list[str]) -> dict:
    return {"surface_faces": ["Mid_1"], "notes": notes, "bodies": [{"body": "Part_1", "verdict": "shell"}],
            "short_walls": [{"body": "Part_1"}], "sewn": [{"open_edges": 0}]}


@pytest.fixture()
def calls(monkeypatch):
    seen: dict = {"extract": [], "mesh": 0}

    def extract_file(step, out, *, mm_per_unit, plates=True, slivers=True, **_k):
        seen["extract"].append({"plates": plates, "slivers": slivers})
        return _record([] if not slivers else [SLIVER_NOTE])

    def mesh_run(out, **_k):
        seen["mesh"] += 1
        raise ValueError("gmsh could not mesh 3 face(s)")

    monkeypatch.setattr(ms, "extract_file", extract_file)
    monkeypatch.setattr(sa, "mesh_run", mesh_run)
    return seen


def test_the_code_reads_the_part_once_and_says_why_there_is_no_mesh(tmp_path, calls):
    rec = shell_run.run(tmp_path, tmp_path / "part.step", mm_per_unit=1.0)
    assert calls == {"extract": [{"plates": True, "slivers": True}], "mesh": 1}
    assert rec["made"] is False and "could not mesh 3 face(s)" in rec["why"]


def test_opus_is_told_what_the_reading_did_and_its_no_ends_it(tmp_path, calls, monkeypatch):
    asked = []
    said = iter([{"how": "walls", "step": S.step({"stage": "mid-surface"}), "more": {"slivers": False},
                  "name": "Slivers left out", "wrong": "Slivers stand where two walls meet.", "why": "sewn across slivers"},
                 {"how": "give_up", "why": "nothing here can work"}])

    def answer(spot, _tried, _pics):
        asked.append(spot)
        return next(said)

    monkeypatch.setattr(S, "ANSWER", [answer])
    monkeypatch.setattr(shell_run, "_part_file", lambda step, out: None)
    rec = shell_run.run(tmp_path, tmp_path / "part.step", mm_per_unit=1.0)
    assert asked[0]["slivers_dropped"] == [SLIVER_NOTE] and asked[0]["short_plates_read_as_walls_in"] == ["Part_1"]
    assert "slivers_dropped" not in asked[1]
    assert calls == {"extract": [{"plates": True, "slivers": True}, {"plates": True, "slivers": False}], "mesh": 2}
    assert rec["made"] is False and len(asked) == 2


def test_the_note_of_dropped_slivers_is_read():
    assert ms.sliver_notes(_record([SLIVER_NOTE, "something else"])) == [SLIVER_NOTE]
