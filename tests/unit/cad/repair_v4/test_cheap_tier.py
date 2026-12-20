# Responsibility: Pin what the cheap tier is for and what it may never do in product mode (`gmsh_prod` proxy for
#                 search/stages; `product_fea` + `gmsh_prod` for final verdicts; cheap never certifies clean).
# Boundaries: hermetic: member results are faked; no mesher runs.
from __future__ import annotations

import json

from meshpipeline.cad.repair.verdict import assemble
from meshpipeline.cad.repair.verdict.assemble import Declared, clean_of, default_members
from meshpipeline.cad.repair.verdict.faithful import FaithfulReport
from meshpipeline.cad.repair.verdict.panel import MemberResult
from meshpipeline.cad.repair.verdict.valid import ValidReport


def test_the_cheap_tier_meshes_gmsh_prod():
    assert [m.name for m in default_members("cheap")] == ["gmsh_prod"]


def test_the_cheap_tier_is_a_subset_of_the_final_panel_with_the_same_configs():
    final = {m.name: json.dumps(m.config, sort_keys=True) for m in assemble.final_members()}
    for m in default_members("cheap"):
        assert m.name in final and json.dumps(m.config, sort_keys=True) == final[m.name]
    assert len(default_members("cheap")) < len(assemble.final_members())


def test_the_full_and_final_panels_are_product_mode():
    assert [m.name for m in default_members("full")] == ["gmsh_prod"]
    assert [m.name for m in assemble.final_members()] == ["product_fea", "gmsh_prod"]


def _results(**status: str) -> list[MemberResult]:
    return [MemberResult(name=n, status=s, min_sicn=0.2 if s == "pass" else None) for n, s in status.items()]


def test_a_state_only_gmsh_prod_fails_is_no_longer_a_cheap_pass(monkeypatch):
    valid = ValidReport(True, [], [], "mm", 1, True)
    faithful = FaithfulReport(True, 0.0, 0.1, 1.0, 1.0, 1, 1)
    monkeypatch.setattr(assemble, "check_valid", lambda *a, **k: valid)
    monkeypatch.setattr(assemble, "check_faithful_steps", lambda *a, **k: faithful)
    v_miss = assemble._assemble(None, "s.step", "o.step", Declared(), "cheap", None, None,
                                lambda *a, **k: _results(gmsh_default="pass", gmsh_prod="fail"), "mm")
    v_ok = assemble._assemble(None, "s.step", "o.step", Declared(), "cheap", None, None,
                              lambda *a, **k: _results(gmsh_default="pass", gmsh_prod="pass"), "mm")
    assert assemble.score(v_miss)[1] == 1 and assemble.score(v_ok)[1] == 2
    assert assemble.score(v_miss) < assemble.score(v_ok)
    assert not v_miss.clean and not v_ok.clean
    assert not clean_of(tier="cheap", inconclusive=False, valid=valid, panel=_results(gmsh_prod="pass"),
                        faithful=faithful)


def test_the_agreement_cells_count_a_cheap_pass_only_when_every_cheap_member_passed():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[4] / "devtools/validation/v4_eval"))
    import arms

    cells = arms.cheap_full_cells([
        {"cheap_score": [1, 1, 0.2, 0.0, 0], "clean": True},
        {"cheap_score": [1, 0, 0.2, 0.0, 0], "clean": False},
    ])
    assert cells["cheap_pass_full_pass"] == 1 and cells["cheap_fail_full_fail"] == 1
    assert cells["cheap_pass_full_fail"] == 0


def _start(**status: str):
    from types import SimpleNamespace
    return SimpleNamespace(panel=_results(**status))


def test_the_adaptive_cheap_tier_keeps_gmsh_prod_for_any_start():
    for start in (
        None,
        _start(gmsh_prod="pass"),
        _start(gmsh_prod="fail"),
        _start(gmsh_prod="fail", m_unknown="fail"),
    ):
        got = assemble.adaptive_cheap_members(start)
        assert [m.name for m in got] == ["gmsh_prod"]


def test_the_search_judges_cheap_with_gmsh_prod(monkeypatch):
    from meshpipeline.cad.repair import search as S

    seen: list = []
    judge = S.default_judge(h_mm=1.0, cache=None)
    monkeypatch.setattr(S, "cheap_verdict",
                        lambda pool, step, original, **kw: seen.append([m.name for m in kw["members"]]) or None)
    cheap = S.adaptive_cheap(judge, _start(gmsh_prod="fail"))
    monkeypatch.setattr(S, "_judged", lambda fn, pool, ws, original, cache, **kw: fn(pool, "s", original, **kw))
    cheap(None, None, "o")
    assert seen == [["gmsh_prod"]]


def test_stages_judge_their_transactions_with_the_members_they_are_given(monkeypatch):
    from meshpipeline.cad.repair import stages

    seen: list = []
    monkeypatch.setattr(stages, "original_facts", lambda pool, brep: (6, 1))
    monkeypatch.setattr(stages, "step_for", lambda pool, brep: brep)

    def cheap(pool, step, original, **kw):
        seen.append([m.name for m in kw.get("members") or []])
        raise stages.InconclusiveVerdict("stop here")

    monkeypatch.setattr(stages, "cheap_verdict", cheap)
    ws = stages.Workspace(brep_path="s0", ids={}, labels={}, history=[], original="s0")
    members = assemble.adaptive_cheap_members(_start(gmsh_prod="fail"))
    assert stages._judged(None, ws, cheap_members=members) is None
    assert seen and all(s == ["gmsh_prod"] for s in seen)
