# Responsibility: Verify a review that did not conclude on a validated kept-route mesh is said as not reviewed - never "Verdict: passed" (wave 5 B, reviewer R1, lead decision 3).
# Boundaries: agents/reviewer/visual (_nonverdict, _early_nonverdict) and application/final_result (the measured verdict, review_outcome_of); no model, no render.
from __future__ import annotations

import asyncio
from types import SimpleNamespace

from meshpipeline.agents.reviewer import visual
from meshpipeline.application import final_result as fr


class _Pub:
    def __init__(self):
        self.warned: list[str] = []

    async def awarn(self, text, op_id=""):
        self.warned.append(text)


def _inputs(pub: _Pub, tmp_path):
    # the fields _nonverdict reads off a review's inputs (VisualReviewInteractionInputs), past the executor check
    return SimpleNamespace(job_id="j", publish=pub, review_save_dir=tmp_path, manifest={}, retry_count=1, rerun=0)


def test_a_review_that_ran_out_of_time_on_a_validated_mesh_says_not_reviewed(tmp_path):
    pub = _Pub()
    note = visual._nonverdict_note("reviewer_exhausted")
    got = asyncio.run(visual._nonverdict(_inputs(pub, tmp_path), "reviewer_exhausted", note, "[X] out of time"))
    assert got["api_failure"] == "reviewer_exhausted" and got["review_not_done"] == note
    assert pub.warned == [note]


def test_the_early_refusal_judges_no_validated_mesh_and_says_nothing_of_a_review(tmp_path):
    got = asyncio.run(visual._early_nonverdict(
        job_id="j", publish=_Pub(), review_save_dir=tmp_path, manifest={}, retry_count=0,
        marker="reviewer_evidence_missing", note="not validated", chain="[X]"))
    assert got["api_failure"] == "reviewer_evidence_missing" and "review_not_done" not in got


def test_the_delivery_of_a_mesh_whose_review_did_not_conclude_reads_delivered_not_reviewed(tmp_path):
    note = visual._nonverdict_note("reviewer_exhausted")
    got = asyncio.run(visual._nonverdict(_inputs(_Pub(), tmp_path), "reviewer_exhausted", note, "[X]"))
    state = {"executor_success": True, "executor_failed_gate": "", "engine": "cfmesh", "purpose": "external_cfd",
             "mesh_manifest": {"quality": {"fatal": [], "cells": 1000}}, **got}
    outcome = fr.RunOutcome.from_graph_state(state)
    assert outcome.not_reviewed == note
    caveats = [fr.review_inconclusive_caveat(outcome), fr.measured_verdict_caveat(outcome)]
    assert caveats[1]["outcome"] == "pass" and caveats[1][fr.NOT_REVIEWED] == note
    record = {"status": "succeeded", "requirement_caveats": caveats}
    assert fr.review_outcome_of(record) == "delivered_not_reviewed"
    # the closing's verdict line (the sign-off's "Result" row reads it) never says passed
    res = fr.FinalResult(schema_version=fr.FINAL_RESULT_SCHEMA_VERSION, job_id="j", owner_id="o",
                         status=fr.TerminalStatus.succeeded, engine="cfmesh", purpose="external_cfd",
                         executor_success=True, required_ready=True, requirement_caveats=caveats)
    verdict = next(x for x in fr.render_message(res).splitlines() if x.startswith("Verdict: "))
    assert verdict.startswith("Verdict: delivered, not reviewed") and "passed" not in verdict, verdict
