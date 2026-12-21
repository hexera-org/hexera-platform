# Responsibility: Pin the fallback ladder's words after re-audit 5 pipeline D1-D4 (wave 6 C): no line tells the user to
#   type, say or ask for something in their notes, or to run again (decision 3); no product "we / our" (only the
#   support line "did not complete on our side" stays); the offer's change list never puts a possessive on an engine's
#   description; and a failed kept run is never blamed on the review (a review never fails a run, VER-5).
# Boundaries: pipeline/engine_fallback's string literals and its pure word builders (deliverable_refusal, ladder,
#   offer, final_record) over real kept-route states; nothing meshes.
from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

import meshpipeline
from meshpipeline.pipeline import engine_fallback as lad
from meshpipeline.pipeline import opus_run

SRC = Path(meshpipeline.__file__).parent / "pipeline" / "engine_fallback.py"
TYPED = re.compile(r"(Say|Reply|reply) \\?\"|\bsay so\b|\bsay if\b|in your notes|in this chat what|tell me|"
                   r"run again|type the|ask for (a )?finer", re.I)
PRODUCT_WE = re.compile(r"\b(we|our|ours|us)\b", re.I)
#: support / infrastructure lines (decision 3: they stay)
SUPPORT = ("the mesh run did not complete on our side",)


def _said() -> list[tuple[int, str]]:
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                docs.add(id(first.value))
    return [(n.lineno, n.value) for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]


def test_no_ladder_line_names_something_to_type_or_a_run_again():
    bad = [(n, s) for n, s in _said() if TYPED.search(s)]
    assert not bad, bad


def test_no_ladder_line_speaks_as_the_product_we():
    # Decision.why strings are the log's ("the engine is not ours to change"), never the user's; checked by name below
    bad = [(n, s) for n, s in _said() if PRODUCT_WE.search(s) and s not in SUPPORT and "ours to change" not in s]
    assert not bad, bad


SOUND = {"fatal": [], "cells": 1000, "max_non_ortho": 70.0, "skew_fraction": 0.01}


@pytest.mark.parametrize("gate, q, facts", [
    ("some_new_gate", SOUND, {"checks": [{"key": "skew_fraction", "label": "skew", "measured": 0.2, "op": "<=",
                                          "threshold": 0.1}]}),
    ("some_new_gate", SOUND, {}),
    ("quality_floor", SOUND, {"checks": [{"key": "max_non_ortho", "measured": 80.0}]}),
    ("solvability", SOUND, {"residual": 0.5, "iters": 100}),
    ("domain_extent", SOUND, {"misses": [{"direction": "upstream", "requested": 5, "measured": 3}]}),
    ("port_areas", SOUND, {"misses": [{"name": "inlet", "delivered_m2": 1e-4, "expected_m2": 2e-4}]}),
    ("patch_contract", SOUND, {"missing": [], "extra": ["baffle"]}),
])
def test_each_concern_s_words_and_way_on_are_plain(gate, q, facts):
    c = lad.deliverable_refusal(gate, q, facts)
    assert c is not None
    for text in (c["words"], c.get("way_on") or ""):
        assert not TYPED.search(text) and not PRODUCT_WE.search(text), text


def test_the_concern_with_no_words_of_its_own_says_the_bar_not_our_bar():
    c = lad.deliverable_refusal("some_new_gate", SOUND, {"checks": [{"key": "skew_fraction", "label": "skew",
                                                                     "measured": 0.2, "op": "<=", "threshold": 0.1}]})
    assert "(the bar: <= 0.1)" in c["words"] and "misses the bar here" in c["words"]
    assert c["way_on"].endswith(lad._NEW_RUN)
    assert lad.check_words("") == "one check"


def _cht(engine: str, upload: str = "board.ecxml", **kw) -> dict:
    from meshpipeline.engines.registry import resolve_engine_params
    s = {"job_id": "j", "engine_source": lad.SOURCE_SUGGESTED, "retry_count": 1, "executor_success": False,
         "executor_failed_gate": "finalize", "executor_failure_cause": "mesh_quality",
         "executor_failure_facts": {"meshers_started": 1}, "request_txt": "A mesh, standard detail.",
         "review_brief_txt": "", "engine_ladder": {}, "builder_deadline_epoch": 0.0, "pipeline_deadline_epoch": 0.0,
         "engine": engine, "purpose": "conjugate_heat_transfer", "input_kind": "solid-assembly",
         "dimensionality": "3D", "intake_patches": [], "engine_params": resolve_engine_params(engine, {}),
         "geometry": {"local_path": "/x/board.step", "ref": {"original_filename": upload}}}
    s.update(kw)
    assert opus_run.owner_of(s) == opus_run.OWNER_KEPT
    return {**s, opus_run.RUN_OWNER: opus_run.OWNER_KEPT}


def test_an_engine_whose_settings_take_their_defaults_is_said_without_a_broken_possessive():
    # D3: engine_label is a description ("cube mesh, one per region"); "<label>'s own settings" read broken
    st = _cht("snapgrid")
    changes = [c for r in lad.ladder(st) for c in r.changes]
    assert "its own settings would take their defaults" in changes
    assert not [c for c in changes if "'s own settings" in c]


def test_a_failed_kept_run_with_a_review_fail_is_never_blamed_on_the_review():
    # D4: the only way in - a kept run whose measured limits failed (succeeded=False) while executor_success held and
    # the review said FAIL. The offer is the one the run gets with no review FAIL: none - the run's own account names
    # the measured limits it missed
    findings = [{"axis_key": "prism_layers", "passed": False, "blocking": True}]
    st = _cht("snappy_multiregion", executor_success=True, executor_failed_gate="", reviewer_verdict="FAIL",
              reviewer_axis_findings=findings, request_txt="6 prism layers on every wall",
              engine_source="user_direct")
    assert lad.classify(st).kind == lad.REVIEW
    assert lad.final_record(st, succeeded=False, system_failure=False)["offer"] is None
    no_review = {**st, "reviewer_verdict": "", "reviewer_axis_findings": []}
    assert lad.final_record(no_review, succeeded=False, system_failure=False)["offer"] is None
    assert "review" not in lad._LAYER_SHAPED and not hasattr(lad, "_review_failed_only_layers")
