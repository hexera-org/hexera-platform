# Responsibility: Verify which elements a sheet is made of (NOTE-11): the words that name a kind, how the notes and a
# team's standard combine on the ONE field (kind.shell), and that a run says what was chosen and why - "Triangles, from
# your settings" - with an all-triangle sheet that has no quad in it.
# Boundaries: the real sheet engine on a small built plate (gmsh + OCP, skipped without them); the notes' model
# stubbed. No solver, no store.
from __future__ import annotations

import json

import pytest
from tests import shell_readback as SRB

from meshpipeline.engines import mesh_requirements as MR
from meshpipeline.engines import meshing_standard as MS


def _answer(kinds=()) -> str:
    return json.dumps({"stated_unit": "none", "sizes": [], "limits": [], "other": [],
                       "element_kind": [{"what": w, "value": 0, "quote": q} for w, q in kinds]})


def _notes(text: str, kinds=()) -> dict:
    req, dropped, na = MR.check(_answer(kinds), text)
    return MR.section("used", requirements=req, dropped=dropped, not_applied=na, source="model")


# ------------------------------------------------------------------ the words that name an element kind (NOTE-11)
@pytest.mark.parametrize("text,kind", [
    ("Shell elements: triangles", "triangles"), ("Shell elements: trias", "triangles"), ("tri mesh", "triangles"),
    ("use triangles for shells", "triangles"), ("triangles only", "triangles"), ("tria mesh please", "triangles"),
    ("no quads", "triangles"), ("quads only", "quads"), ("no triangles", "quads"), ("all-quad mesh", "quads"),
    ("Shell elements: quads", "quads"), ("mesh it as a shell", ""), ("10 mm elements", "")])
def test_the_fixed_phrases_name_the_element_kind(text, kind):
    assert MR.kind_in_words(text) == kind


#: NOTE-28: words that PREFER quads - a saved standard's "Mostly quads; use triangles where they fit better." was
#: read as triangles only, and the stage asked to switch a quads user to Triangles
PREFERS_QUADS = ["Mostly quads; use triangles where they fit better.", "Mostly quads", "mostly quads, a few trias",
                 "use triangles where they fit better", "Use triangles where needed", "quad-dominant mesh",
                 "Quad dominant shell mesh", "quads preferred", "Prefer quads, triangles where necessary",
                 "Mainly quads with triangles where a quad can't be well shaped", "quads where possible",
                 "predominantly 4-node quads", "triangles only where needed", "trias where required"]


@pytest.mark.parametrize("text", PREFERS_QUADS)
def test_words_that_prefer_quads_are_quads_never_triangles(text):
    assert MR.prefers_quads(text) and MR.kind_in_words(text) == "quads"


@pytest.mark.parametrize("text", ["triangles only", "all trias", "no quads", "tria mesh", "Shell elements: triangles",
                                  "use triangles for shells"])
def test_only_words_that_ask_for_triangles_alone_are_triangles(text):
    assert not MR.prefers_quads(text) and MR.kind_in_words(text) == "triangles"


@pytest.mark.parametrize("text", PREFERS_QUADS[:6])
@pytest.mark.parametrize("model_read", ["", "triangles_only", "quads_only", "other"])
def test_a_preference_for_quads_is_read_as_the_quads_preference_whatever_the_model_did(text, model_read):
    kinds = [(model_read, text)] if model_read in ("triangles_only", "quads_only") else []
    answer = json.loads(_answer(kinds))
    if model_read == "other":
        answer["other"] = [{"quote": text, "kind": "mesh"}]
    req, dropped, na = MR.check(json.dumps(answer), text)
    assert req["kind"]["shell"] == "quads" and dropped == []
    assert [(r["field"], r["asked"]) for r in req["rows"]] == [("quads_only", MR.PREFERRED_WORDS)]
    # never told back as "not applied" or as guidance, and the mesher takes it as the preference (no strict quads)
    assert na == []
    from meshpipeline.engines import shell_requirements as SR

    assert SR.kind_of(req) is None


def test_the_founders_settings_line_starts_the_stage_on_quads():
    sec = _notes("Mostly quads; use triangles where they fit better.", [("triangles_only", "use triangles where they "
                                                                         "fit better")])
    req = MR.requirements_of(sec)
    assert req["kind"]["shell"] == "quads"
    assert "triangles only" not in " ".join(MR.words(sec))


@pytest.mark.parametrize("text", ["Shell elements: triangles", "trias", "tri mesh", "use triangles for shells"])
def test_a_kind_the_model_left_in_no_field_is_read_from_the_users_line(text):
    notes = f"Global size 10 mm.\n{'Shell elements: ' + text if text == 'trias' else text}"
    req, _d, na = MR.check(_answer(), notes)
    assert req["kind"]["shell"] == "triangles"
    assert [r["field"] for r in req["rows"]] == ["triangles_only"]
    # NOTE-12: the global size the (empty) reading left in no field is told, never silently dropped
    assert req["rows"][0]["asked"] == "shell elements: triangles only" and na == ["Global size 10 mm"]


def test_a_kind_the_model_did_read_is_never_overridden_by_the_phrases():
    req, _d, _na = MR.check(_answer([("quads_only", "quads only")]), "quads only. triangles only on the flange")
    assert req["kind"]["shell"] == "quads"


# ------------------------------------------------------------------ one field: settings < notes < the stage (STD-4)
def test_the_settings_switch_alone_makes_triangles_from_your_settings():
    sec = MS.merge(MS.switched(MR.section("none"), "triangles"), MR.section("none"))
    assert MR.requirements_of(sec)["kind"]["shell"] == "triangles"
    assert MS.elements_of(sec)["words"] == "Triangles, from your settings."
    assert "From your settings: shell elements: triangles only." in MR.words(sec)


def test_the_settings_switch_on_quads_changes_nothing():
    notes = MR.section("none")
    assert MS.merge(MS.switched(MR.section("none"), "quads"), notes) is notes
    assert MS.snapshot("", None, shell_elements="quads") is None
    assert MS.snapshot("Global size 10 mm", None) == {"text": "Global size 10 mm"}


def test_the_notes_win_over_the_settings_switch():
    tri = _notes("triangles only", [("triangles_only", "triangles only")])
    sec = MS.merge(MS.switched(MR.section("none"), "quads"), tri)
    assert MS.elements_of(sec) == {"kind": "triangles", "from": "notes", "words": "Triangles, from your notes."}
    quads = _notes("quads only", [("quads_only", "quads only")])
    sec = MS.merge(MS.switched(MR.section("none"), "triangles"), quads)
    assert MS.elements_of(sec)["words"] == "Quads only, from your notes."


# ------------------------------------------------------------------ a run makes and says it


# ------------------------------------------------------------------ the decks (SHWRITE-2) and the clean-up
def _square(trias_only: bool):
    import numpy as np

    from meshpipeline.engines.shell_mesh import ShellMesh

    xyz = np.array([[0, 0, 0], [10, 0, 0], [10, 10, 0], [0, 10, 0]], dtype=float)
    if trias_only:
        quads, trias = np.zeros((0, 4), dtype=np.int64), np.array([[0, 1, 2], [0, 2, 3]], dtype=np.int64)
    else:
        quads, trias = np.array([[0, 1, 2, 3]], dtype=np.int64), np.zeros((0, 3), dtype=np.int64)
    n = len(quads) + len(trias)
    m = ShellMesh(xyz=xyz, quads=quads, trias=trias, wall=np.full(n, 2.0), mid=["Mid_1"] * n, part=["Part_1"] * n)
    m.groups["Face_1"] = np.arange(n)
    return m


def test_an_all_triangle_calculix_deck_is_s6_with_the_corner_numbers_kept(tmp_path):
    from meshpipeline.engines import shell_writers as sw

    sw.write_all(tmp_path, _square(True))
    back = SRB.read_inp(tmp_path / "shell.inp")
    assert sorted(len(c) for c in back.elements.values()) == [6, 6]
    assert len(back.nodes) == 4 + 5                       # four corners, five edges
    assert back.nodes[1] == (0.0, 0.0, 0.0) and back.nodes[3] == (0.01, 0.01, 0.0)
    assert back.elements[1][3:] == (5, 6, 7)              # the mid-side nodes after the corners
    text = (tmp_path / "shell.inp").read_text()
    assert "*ELEMENT, TYPE=S6" in text and "TYPE=S3" not in text
    assert "*ELEMENT, TYPE=S3" in (tmp_path / "shell_abaqus.inp").read_text()
    assert "2 SHELL181 triangles (3-node: K repeated as L)" in (tmp_path / "shell.cdb").read_text()
    assert "$ Mesh only: 0 CQUAD4 and 2 CTRIA3" in (tmp_path / "shell.bdf").read_text()


def test_a_quad_shell_deck_is_as_before(tmp_path):
    from meshpipeline.engines import shell_writers as sw

    sw.write_all(tmp_path, _square(False))
    text = (tmp_path / "shell.inp").read_text()
    assert "*ELEMENT, TYPE=S4" in text and "S6" not in text and "All triangles" not in text
    assert "SHELL181 triangles" not in (tmp_path / "shell.cdb").read_text()


def test_a_cap_taken_in_on_an_all_triangle_shell_is_cut_into_triangles_only():
    import numpy as np

    from meshpipeline.engines import shell_quality as SQ

    # a cap (apex a sliver off its long edge) beside a fair triangle: as one polygon the best cut is a quad
    xyz = np.array([[0, 0, 0], [10, 0, 0], [5, 0.05, 0], [5, -6, 0]], dtype=float)
    T = np.array([[0, 1, 2], [1, 0, 3]], dtype=np.int64)
    Q = np.zeros((0, 4), dtype=np.int64)
    q_any, t_any, *_ = SQ.absorb_caps(xyz, Q, T, [], [0, 0], np.array([2.0]))
    q_tri, t_tri, _qf, _tf, gone = SQ.absorb_caps(xyz, Q, T, [], [0, 0], np.array([2.0]), quads_too=False)
    assert len(q_tri) == 0
    assert len(q_any) + len(t_any) >= 1 and (gone == 0 or len(t_tri) >= 1)


def test_the_settings_page_keeps_its_switch():
    from meshpipeline.application import meshing_standard_service as svc

    assert svc.EMPTY["shell_elements"] == "quads"
    assert svc.view_of("", None, shell_elements="triangles")["shell_elements"] == "triangles"
    assert svc.view_of("x", None, shell_elements="nonsense")["shell_elements"] == "quads"
    assert MS.standard_of({MS.STATE_KEY: MS.snapshot("", None, shell_elements="triangles")}) == {
        "text": "", "shell_elements": "triangles"}
    assert MS.standard_of({MS.STATE_KEY: {"text": "", "shell_elements": "quads"}}) is None


def test_the_api_takes_only_quads_or_triangles():
    from pydantic import ValidationError

    from meshpipeline.api.v1.organization import MeshingStandardIn

    assert MeshingStandardIn(text="x").shell_elements == "quads"
    assert MeshingStandardIn(text="", shell_elements="triangles").shell_elements == "triangles"
    with pytest.raises(ValidationError):
        MeshingStandardIn(text="", shell_elements="tets")
