# Responsibility: Verify HONEST BUILD STATUS (wave-6 A1, lead decision 1): a build nobody reviewed is "not_reviewed"
#   and one delivered with concerns or with an ask missed is "concerns" - never "passed" or "notes" ("Passed with
#   notes") - in the ledger, the projects list, a study worker's row, the study's "passes every check" ranking, the
#   plot's points and a version's refusal, which says the true reason ("its mesh was delivered without a review").
# Boundaries: pure functions and the version service on an in-memory store; the worker's turn with every port faked.
#   These are build records, made after a run or a study's Proceed: there is no "before the plan step" stage to them.
from __future__ import annotations

import asyncio
import json
import types
from pathlib import Path

import pytest

from meshpipeline.application import build_ledger_data as D
from meshpipeline.application import build_ledger_record as R
from meshpipeline.application import projects as P
from meshpipeline.application import study_pick as PICK
from meshpipeline.application import study_workers as W


# ------------------------------------------------------------------------------------------------------------ ledger
def _concerned(asks_missed: bool) -> dict:
    from meshpipeline.application.final_result import MEASURED_VERDICT
    if asks_missed:
        return {"status": "succeeded", "requirement_caveats": [
            {"kind": MEASURED_VERDICT, "outcome": "pass", "asks": {"total": 1, "missed": 1}}]}
    return {"status": "succeeded", "reviewer_verdict": "failed"}


@pytest.mark.parametrize("asks_missed,open_words", [(False, "a check or the review left points open"),
                                                    (True, "not everything asked for was met")])
def test_a_build_delivered_with_concerns_is_never_passed_with_notes(asks_missed, open_words):
    fr = _concerned(asks_missed)
    status = R.status_of("succeeded", fr)
    assert status == "concerns"
    assert R.STATUS_WORDS[status] == "Delivered with concerns"
    line = R.summary_of(status, {"cells": 3_400_000}, fr)
    assert line == f"Delivered at 3.4 M cells; {open_words}."
    assert "Passed" not in line


def test_the_contract_and_the_database_carry_the_concerns_status():
    from typing import get_args

    from meshpipeline.contracts.workspace import BuildStatus
    from meshpipeline.persistence.models import PART_BUILD_STATUSES
    assert "concerns" in get_args(BuildStatus) and "concerns" in PART_BUILD_STATUSES
    assert set(R.STATUS_WORDS) == set(get_args(BuildStatus))


def test_an_unreviewed_build_still_reads_not_reviewed():
    assert R.status_of("succeeded", {"status": "succeeded"}) == "not_reviewed"


# ----------------------------------------------------- wave 7 A2 (application D1): "notes" only with what is open named
def _measured(outcome: str, missed: list | None = None, **fr) -> dict:
    from meshpipeline.application.final_result import MEASURED_VERDICT
    return {"status": "succeeded", "reviewer_verdict": "passed", **fr, "requirement_caveats": [
        {"kind": MEASURED_VERDICT, "outcome": outcome, "missed": missed or []}]}


def test_a_plain_measured_pass_is_passed_not_passed_with_notes():
    # every record the limits decide carries a measured_verdict caveat, a clean pass too: it is a pass
    fr = _measured("pass")
    assert R.status_of("succeeded", fr) == "passed"
    assert R.summary_of("passed", {"cells": 3_400_000}, fr) == "Passed at 3.4 M cells."


def test_a_lead_line_from_opus_makes_no_notes():
    assert R.status_of("succeeded", _measured("pass", lead=["Opus: the wake is resolved."])) == "passed"
    assert R.status_of("succeeded", {"status": "succeeded", "reviewer_verdict": "passed",
                                     "lead": ["Opus line"]}) == "passed"


def test_notes_name_the_limits_past_their_mark():
    fr = _measured("concerns", [{"key": "max_skewness", "label": "Max skewness"},
                                {"key": "layer_coverage", "label": "Layer coverage"}])
    status = R.status_of("succeeded", fr)
    assert status == "notes" and R.STATUS_WORDS[status] == "Delivered with notes"
    assert R.summary_of(status, {"cells": 3_400_000}, fr) == \
        "Delivered with notes at 3.4 M cells; open: Max skewness, Layer coverage."


def test_a_mesh_held_under_its_need_is_notes_and_says_the_count():
    fr = _measured("pass", mesh_size={"cells": 15_000_000, "needs_cells": 18_000_000, "held": True})
    status = R.status_of("succeeded", fr)
    assert status == "notes"
    assert R.summary_of(status, {"cells": 15_000_000}, fr).endswith("; open: held under the 18.0 M cells the part needs.")


def test_a_succeeded_job_with_no_review_outcome_is_never_passed():
    for fr in ({}, None, {"requirement_caveats": [{"x": 1}]}):
        assert R.status_of("succeeded", fr) == "not_reviewed"


# ------------------------------------------------------------------------------------------------------------ projects
@pytest.mark.parametrize("outcome", ["delivered_not_reviewed", None])
def test_a_run_nobody_reviewed_is_never_passed_in_the_projects_list(outcome):
    got = P.mark("succeeded", outcome)
    assert got == {"tone": "ok", "status_words": "Ready", "verdict": "Delivered, not reviewed"}


def test_a_reviewed_pass_is_still_passed_in_the_projects_list():
    assert P.mark("succeeded", "passed")["verdict"] == "Passed" and P.mark("succeeded", "passed")["tone"] == "ok"


# ------------------------------------------------------------------------------------------------------------ study
def _build(n: int, status: str, shape: float) -> dict:
    return {"number": n, "status": status, "facts": {"cells": 1000 * n, "worst_shape": shape},
            "checks": [{"name": "cells", "field": "cells", "op": "<=", "limit": 1e9, "value": 1000 * n,
                        "result": "passed"}]}


@pytest.mark.parametrize("status,where", [("not_reviewed", "not_measured"), ("concerns", "failed")])
def test_a_study_build_nobody_reviewed_or_with_concerns_never_passes_every_check(status, where):
    j = PICK.judge(_build(1, status, 0.9))
    assert j["delivered"] and not j["passes"] and "review" in j[where]
    best = PICK.best_by_aim([_build(1, status, 0.9), _build(2, "passed", 0.3)],
                            {"field": "worst_shape", "better": "high"})
    assert [r["build"] for r in best["ranked"]] == [2]          # the better unreviewed build is never "best"
    alone = PICK.best_by_aim([_build(1, status, 0.9)], {"field": "worst_shape", "better": "high"})
    assert alone["ranked"] == [] and alone["closest"]["build"] == 1 and "review" in alone["closest"][where]


def test_a_study_build_with_notes_still_passes():
    assert PICK.judge(_build(1, "notes", 0.5))["passes"]


def test_the_cell_cap_turns_only_a_pass_into_notes_and_asks_nobody_to_type():
    for status, now in (("passed", "notes"), ("concerns", "concerns"), ("not_reviewed", "not_reviewed")):
        got = W.held_to_ceiling({"status": status, "facts": {"cells": 30}}, 10)
        assert got["status"] == now and got["facts"]["past_ceiling"] == 10
        assert "type" not in got["caveat"] and "It is delivered as built." in got["caveat"]


def test_the_plot_never_calls_an_unreviewed_build_passing():
    builds = [{**_build(1, "not_reviewed", 0.9)}, {**_build(2, "concerns", 0.8)}, {**_build(3, "passed", 0.3)}]
    pts = {p["build"]: p for p in D.series_of({"kind": "scatter", "x": "cells", "y": "worst_shape"}, builds)["points"]}
    assert pts[1]["fails"] == ["review"] and pts[1]["unmeasured"] == ["review"]
    assert pts[2]["fails"] == ["review"] and "unmeasured" not in pts[2]
    assert pts[3]["fails"] == []


# -------------------------------------------------------------------------------------------------- the worker's turn
def _run_worker(tmp_path, monkeypatch, *, unreviewed: bool, misses: list) -> dict:
    from meshpipeline.application import engineer_part as EP
    from meshpipeline.engineer import ports as PORTS
    from meshpipeline.engineer import record as REC
    from meshpipeline.engineer import session as ES

    here = tmp_path / "w"
    mesh = tmp_path / "mesh.msh"
    mesh.write_text("mesh")

    def restore(sid, dest):
        Path(dest).mkdir(parents=True, exist_ok=True)
        (Path(dest) / "session.json").write_text(json.dumps({"purpose": "fea"}))
        return True

    class Session:
        def __init__(self, folder, **k):
            self.s = {"builds": {"b1": {"final_check": misses, "controls": []}}, "controls": []}
            self.t = {"builds": ["b1"], **({"unreviewed": {"said": "This mesh was not reviewed."}}
                                         if unreviewed else {})}

        async def turn(self, words, pressed=""):
            return types.SimpleNamespace(delivered="b1", mesh_path=str(mesh))

        def save(self):
            pass

    monkeypatch.setattr(W, "_session_info", lambda sid: (None, "fea", [], {}))
    monkeypatch.setattr(W, "worker_dir", lambda *a: here)
    monkeypatch.setattr(REC, "restore", restore)
    monkeypatch.setattr(REC, "save", lambda *a: None)
    monkeypatch.setattr(EP, "talk_part", lambda *a, **k: types.SimpleNamespace(name="gmsh", route=object(),
                                                                                 check=None))
    monkeypatch.setattr(PORTS, "router_engineer", lambda *a: None)
    monkeypatch.setattr(PORTS, "router_checker", lambda *a: None)
    monkeypatch.setattr(ES, "EngineerSession", Session)
    monkeypatch.setattr(W.SS, "worker_report_of", lambda *a: {})
    monkeypatch.setattr(W.SS, "stopping", lambda *a: False)
    monkeypatch.setattr(W.WR, "keep_all_pictures", lambda *a: [])
    monkeypatch.setattr(W.WR, "build_pictures", lambda *a: [])
    monkeypatch.setattr(W.WR, "record_of", lambda *a: {})
    monkeypatch.setattr(W.WR, "keep_record", lambda *a: None)
    monkeypatch.setattr(W, "keep_commands", lambda *a: "")
    monkeypatch.setattr(W, "keep_mesh", lambda *a: "")
    monkeypatch.setattr(W, "keep_base", lambda *a: "")
    monkeypatch.setattr(W, "measure_delivered", lambda *a, **k: {})
    monkeypatch.setattr(W, "facts_of_record", lambda rec, controls: {"facts": {"cells": 1000}})
    return W.engineer_runner(study={"id": "st_1", "session_id": "s1", "owner_id": "o", "name": "Study"}, build=2,
                             round_n=1, brief={"commands": [], "mode": "fix"}, doing=lambda *a, **k: None)


@pytest.mark.parametrize("unreviewed,misses,status", [
    (True, [], "not_reviewed"), (False, [{"what": "worst shape"}], "concerns"),
    (True, [{"what": "worst shape"}], "concerns"), (False, [], "passed")])
def test_a_study_worker_s_build_status_says_whether_it_was_reviewed(unreviewed, misses, status, tmp_path,
                                                                    monkeypatch):
    got = _run_worker(tmp_path, monkeypatch, unreviewed=unreviewed, misses=misses)
    assert got["status"] == status
    assert got.get("reviewed", True) is (not unreviewed)


# ------------------------------------------------------------------------------------------------------------ versions
def test_an_unreviewed_build_is_refused_as_a_version_with_the_true_reason(monkeypatch):
    from meshpipeline.application import version_service as V

    async def build(session_id, n):
        return {"number": n, "status": "not_reviewed" if n == 3 else "not_delivered"}
    monkeypatch.setattr(V, "_build", build)
    with pytest.raises(V.VersionError) as got:
        asyncio.run(V.propose("s1", name="Mesh", build=3, number="1.0"))
    assert "its mesh was delivered without a review" in str(got.value)
    assert "no delivered mesh" not in str(got.value)
    with pytest.raises(V.VersionError, match="has no delivered mesh to tag"):
        asyncio.run(V.propose("s1", name="Mesh", build=4, number="1.0"))


def test_a_build_with_a_mesh_is_delivered_for_a_family_whatever_its_review():
    from meshpipeline.application import version_service as V
    for status in ("passed", "notes", "concerns", "not_reviewed"):
        assert V._delivered({"status": status})
    assert V._not_a_base({"status": "not_reviewed"}) == "its mesh was delivered without a review"
    assert V._not_a_base({"status": "concerns"}) == "" and not V._delivered({"status": "not_delivered"})


def test_an_unreviewed_build_is_refused_as_a_family_base_with_the_true_reason(monkeypatch):
    from meshpipeline.application import version_service as V

    async def build(session_id, n):
        return {"number": n, "status": "not_reviewed", "facts": {"cells": 1000}}
    monkeypatch.setattr(V, "_build", build)
    with pytest.raises(V.VersionError) as got:
        asyncio.run(V.propose_family("s1", base_build=3, ratio=1.5,
                                     commands=[{"op": "size", "where": "all", "size_mm": 2}]))
    assert "build #3 can't be a member: its mesh was delivered without a review" in str(got.value)
    assert "delivered no mesh" not in str(got.value)
