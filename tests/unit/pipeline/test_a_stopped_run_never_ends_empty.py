"""A stopped run never ends empty (TIME-tmp1, the kept pass). On the fb8 lab both owner shapes ended with NO mesh: the
snapped pass was stopped while adding its wall layers, its snapped 4.3 M and 4.4 M-cell meshes written 10-15 min
before. Also LAD-cfd-3 (G5, G7), LAD-cfd-8 (G8) and WORD-tmp10."""
from __future__ import annotations

import pytest

# the kept pass

_LOG = ("Writing mesh to time 0\nWrote mesh in = 3 s.\nMesh refined in = 1244 s.\nSnapped mesh : cells:4278093  "
        "faces:13000000\nWriting mesh to time 0\nWrote mesh in = 9 s.\nMesh snapped in = 372 s.\nAdding layers\n")


def _poly(d):
    (d / "polyMesh").mkdir(parents=True, exist_ok=True)
    (d / "polyMesh" / "owner").write_text("x")


def test_a_snapped_mesh_written_whole_is_kept_when_the_layers_were_stopped(tmp_path):
    from meshpipeline.engines.snappy.native import RULE_KEPT_PASS, kept_snapped_phase
    _poly(tmp_path / "processor0" / "constant")
    got = kept_snapped_phase(tmp_path, _LOG, ranks=10)
    assert got == {"rule": RULE_KEPT_PASS, "phase": "snapped", "time": "constant", "cells": 4278093}
    assert kept_snapped_phase(tmp_path, _LOG + "Layers added in = 2 s.\n", ranks=10) is None    # it finished
    assert kept_snapped_phase(tmp_path, _LOG + "Writing mesh to time 0\n", ranks=10) is None    # stopped writing
    assert kept_snapped_phase(tmp_path, _LOG.replace("Mesh snapped in", "Snapping"), ranks=10) is None


def test_nothing_written_whole_over_constant_is_never_kept(tmp_path):
    # every run is -overwrite: a phase's time folder is never where the mesh is, so it is never read
    from meshpipeline.engines.snappy.native import kept_snapped_phase
    _poly(tmp_path / "processor0" / "2")
    assert kept_snapped_phase(tmp_path, _LOG, ranks=10) is None
    _poly(tmp_path / "processor0" / "constant")
    assert kept_snapped_phase(tmp_path, _LOG, ranks=10)["time"] == "constant"


# G7: the best sound pass, not the newest

def _mesh(ws, tag):
    d = ws / "constant" / "polyMesh"
    d.mkdir(parents=True, exist_ok=True)
    (d / "owner").write_text(tag)


# G5: the model-led loop never loses a valid mesh

def test_a_later_broken_run_puts_the_valid_mesh_back(tmp_path):
    from meshpipeline.agents.builder.tools import meshing as M
    _mesh(tmp_path, "valid")
    assert M._never_lose_a_valid_mesh(tmp_path, {"success": True}) == {"success": True}
    _mesh(tmp_path, "broken")
    out = M._never_lose_a_valid_mesh(tmp_path, {"success": False, "guidance": "Not valid."})
    assert out["restored_valid_mesh"] and "never lost" in out["guidance"]
    assert (tmp_path / "constant" / "polyMesh" / "owner").read_text() == "valid"
    # and it stays kept for the next run of the attempt
    _mesh(tmp_path, "broken again")
    M._never_lose_a_valid_mesh(tmp_path, {"success": False})
    assert (tmp_path / "constant" / "polyMesh" / "owner").read_text() == "valid"


def test_with_no_valid_mesh_nothing_is_put_back(tmp_path):
    from meshpipeline.agents.builder.tools import meshing as M
    _mesh(tmp_path, "broken")
    out = M._never_lose_a_valid_mesh(tmp_path, {"success": False})
    assert "restored_valid_mesh" not in out
    assert (tmp_path / "constant" / "polyMesh" / "owner").read_text() == "broken"


# G8: three more refusals of a sound mesh keep it, said

def test_a_box_short_of_the_size_asked_is_kept_and_said():
    from meshpipeline.pipeline.engine_fallback import GATE_CONCERN, deliverable_refusal
    c = deliverable_refusal("domain_extent", {"fatal": []},
                            {"misses": [{"direction": "x-", "requested": 5, "measured": 3.2}]})
    assert c["kind"] == GATE_CONCERN and "x- 3.2 body lengths against the 5 asked" in c["words"]
    c2 = deliverable_refusal("domain_extent", {"fatal": []}, {})
    assert "could not be measured" in c2["words"]
    assert deliverable_refusal("domain_extent", {"fatal": ["negative volume"]}, {}) is None   # never a broken mesh


def test_a_mesh_in_pieces_is_kept_and_said():
    from meshpipeline.pipeline.engine_fallback import deliverable_refusal
    c = deliverable_refusal("solvability", {"fatal": []}, {"disconnected": "3 regions"})
    assert "separate pieces" in c["words"]


def test_an_unmeasured_shape_row_is_said_but_an_unmeasured_validity_row_is_not():
    from meshpipeline.pipeline.engine_fallback import deliverable_refusal
    q = {"fatal": [], "cells": 1000}
    c = deliverable_refusal("quality_floor", q, {"unmeasured": ["Worst non-orthogonality"],
                                                 "unmeasured_keys": ["max_non_ortho"]})
    assert c is not None and "Worst non-orthogonality could not be measured" in c["words"]
    assert deliverable_refusal("quality_floor", q, {"unmeasured": ["Wall"], "unmeasured_keys": ["wall_faces"]}) is None
    assert deliverable_refusal("quality_floor", {"cells": 1000}, {"unmeasured": ["x"],
                                                                  "unmeasured_keys": ["max_non_ortho"]}) is None


# WORD-tmp10

def test_a_step_aside_is_said_in_plain_words():
    from meshpipeline.pipeline.engine_fallback import plain_step_aside
    assert plain_step_aside("stopped by the time limit at route P round 0 before any round was sound; the other "
                            "meshers take the file as drawn instead") == \
        "it ran out of its time before it had a finished mesh"
    said = plain_step_aside("the wall crosses itself at route B round 2; the other meshers take the file as drawn")
    assert said == "the wall crosses itself"


def test_a_switch_note_says_the_cell_kinds_of_the_kept_route():
    # the 2D flow route's ladder (gmsh <-> cfMesh); the hex core's "wall layers with cubes" wording went with its rung
    # (clean-out decision 9: every 3D flow run is Opus's, no ladder walks there)
    from meshpipeline.engines.registry import get_spec
    from meshpipeline.pipeline.engine_fallback import _cells_change
    assert _cells_change(get_spec("gmsh"), get_spec("cfmesh")) == "tetrahedral cells instead of hex-dominant ones"


def test_no_mesh_no_check_lines():
    import inspect

    from meshpipeline.pipeline import executor as E
    src = inspect.getsource(E._judge)  # (node_executor puts a recorded hand-off on state, then judges)
    for line in ("Checking the mesh", "The mesh did not pass its checks"):
        at = src.index(f'"{line}"')
        assert "if _refusal is None" in src[max(0, at - 700):at], line
    # WORD-tmp11: nor over a sound mesh kept deliverable
    at = src.index('"The mesh did not pass its checks"')
    assert "_refused_deliverable is None" in src[max(0, at - 700):at]


# a delivered mesh ends on its delivery headline (follow-up 2)

def test_a_mesh_delivered_with_concerns_ends_on_the_delivery_headline():
    from meshpipeline.pipeline.graph import DELIVERED_WITH_CONCERNS, delivery_headline
    best = {"refused": "wall_function_layer", "requirement_caveats": [
        {"kind": "gate_concern", "words": "The wall-function first layer sits under a cell more than twice thinner on "
                                          "22% of the wall."},
        {"kind": "gate_concern", "words": "About 3.5% of your CAD surface is more than two cells from the mesh"}]}
    said = delivery_headline(best)
    assert said.startswith(f"{DELIVERED_WITH_CONCERNS}: The wall-function first layer")
    assert said.endswith("22% of the wall; and 1 more, listed with the result") and "did not pass" not in said
    assert delivery_headline({"requirement_caveats": []}) == ""
    assert delivery_headline({"refused": "solvability"}) == DELIVERED_WITH_CONCERNS


CONCERN_INPUTS = [
    ["The wall-function first layer sits under a cell more than twice thinner on 22% of the wall."],
    ["The far field is 4 body lengths, not the 5 asked.", "  About 3.5%  of your CAD surface is off  ",
     "Important: cells degrade at sharp edges"],
    [],
]


@pytest.mark.parametrize("concerns", CONCERN_INPUTS, ids=["one", "several", "none"])
def test_our_headline_is_the_results_word_for_word(concerns):
    """The delivery's concerns headline, word for word."""
    from meshpipeline.pipeline import graph as G
    expected = {
        0: "Delivered with concerns: The wall-function first layer sits under a cell more than twice thinner on 22% "
           "of the wall",
        1: "Delivered with concerns: The far field is 4 body lengths, not the 5 asked; and 2 more, listed with the "
           "result",
        2: "Delivered with concerns",
    }[CONCERN_INPUTS.index(concerns)]
    assert G.concerns_headline(concerns) == expected


def test_the_headline_uses_the_results_own_words():
    from meshpipeline.application.final_result import review_outcome_of
    from meshpipeline.pipeline.graph import DELIVERED_WITH_CONCERNS
    assert DELIVERED_WITH_CONCERNS == "Delivered with concerns"
    assert review_outcome_of({"status": "succeeded", "requirement_caveats": [{"kind": "gate_concern"}]}) ==         "delivered_with_concerns"
