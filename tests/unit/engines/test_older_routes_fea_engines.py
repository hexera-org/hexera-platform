# Responsibility: Pin the FEA engine clean-out (wave 2, group I): the gmsh driver meshes a plan by the rules FEA adapter
# only when engines/fea_driver.write_plan wrote it (fea.md R4), never because a kept route left fea_plan.json behind;
# the AI mesh engineer's mesh is judged against the growth its build set, not the rules plan's (fea.md R1); an
# unread count names no model it was not (R2).
# Boundaries: the gmsh driver's entry point with the adapter stood in for; tetrahedra made in numpy; no gmsh mesh.
from __future__ import annotations

import json

from meshpipeline.engines import fea_driver as FD
from meshpipeline.engines import fea_plan as P
from meshpipeline.engines.gmsh import driver as D
from meshpipeline.engines.gmsh import fea_adapter


def _adapter_calls(monkeypatch) -> list:
    calls: list = []
    monkeypatch.setattr(fea_adapter, "mesh", lambda ws: calls.append(ws) or 0)
    return calls


def test_a_delivered_shell_record_left_in_the_workspace_never_runs_the_rules_adapter(tmp_path, monkeypatch):
    calls = _adapter_calls(monkeypatch)
    # engines/shell_delivery writes fea_plan.json as the shell result's record, with no adapter marker
    (tmp_path / P.PLAN_FILE).write_text(json.dumps({"route": "shell"}))
    rc = D.main(str(tmp_path))
    assert calls == [] and rc != 0          # the builder spec path ran (no gmsh_spec.json here), not the adapter


def test_a_plan_written_for_the_adapter_is_meshed_by_it(tmp_path, monkeypatch):
    calls = _adapter_calls(monkeypatch)
    FD.write_plan(tmp_path, {"element": {"order": 2}, "base_size_m": 0.002})
    assert (tmp_path / P.ADAPTER_FILE).exists()
    assert D.main(str(tmp_path)) == 0 and len(calls) == 1


def _graded_block(rate: float, n: int = 8, m: int = 4):
    """A block of tetrahedra (each hex cell cut in six) whose cells grow `rate` times per layer along x."""
    import numpy as np

    xs = np.cumsum([0.0] + [rate ** i for i in range(n)])
    pts = np.array([(x, y, z) for x in xs for y in range(m + 1) for z in range(m + 1)], dtype=float)

    def at(i, j, k):
        return (i * (m + 1) + j) * (m + 1) + k

    six = [(0, 1, 3, 7), (0, 3, 2, 7), (0, 2, 6, 7), (0, 6, 4, 7), (0, 4, 5, 7), (0, 5, 1, 7)]
    tets = []
    for i in range(n):
        for j in range(m):
            for k in range(m):
                c = [at(i + a, j + b, k + d) for a in (0, 1) for b in (0, 1) for d in (0, 1)]
                tets += [[c[q] for q in t] for t in six]
    return pts, np.array(tets, dtype=np.int64)


def test_the_size_jumps_are_judged_against_the_growth_the_build_set():
    # fea.md R1: a mesh graded at 1.8 a layer is past the rules growth (1.3) but within a build's own 1.6
    from meshpipeline.engines import fea_grading as FG

    rules = FG.size_jumps(*_graded_block(1.8))
    own = FG.size_jumps(*_graded_block(1.8), limit=1.6)
    assert rules["limit"] == FG.GRADE_LIMIT and not rules["smooth"]
    assert own["limit"] == 1.6 and own["note_at"] == FG.note_at(1.6) and own["smooth"]
    assert "1.6x a layer" in FG.words(own)


def test_the_engineers_delivery_reads_its_own_growth_op():
    from meshpipeline.engineer.gmsh_sizes import DEFAULT_GROWTH
    from meshpipeline.engines import fea_engineer as FE

    assert FE.build_growth([]) == DEFAULT_GROWTH
    assert FE.build_growth([{"op": "growth", "rate": 1.4}, {"op": "size", "size_mm": 2},
                            {"op": "growth", "rate": 1.55}]) == 1.55
    assert FE.build_growth([{"op": "growth", "rate": "x"}]) == DEFAULT_GROWTH


def test_an_unread_count_does_not_say_opus_read_the_notes():
    # fea.md R2: the count call is engines/fea_ai on the kept routes, not the AI mesh engineer
    said = P.target_words({"target_unread": True})
    assert said == [P.UNREAD_WORDS] and "Opus" not in said[0] and "rules' own plan" in said[0]
