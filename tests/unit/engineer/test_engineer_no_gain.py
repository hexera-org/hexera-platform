# Responsibility: Verify what Opus gets for tiny faces and for a fix at one place: its own width (set_small_features width_mm) reaches the route and is said face by face, merged faces that crash the mesher are built again as drawn, the tool texts point at the local fix, and a rework whose base no longer matches is refused before a rebuild is spent.
# Boundaries: real gmsh builds on synthetic parts; recorded model replies (tests/unit/engineer/recorded.py); no database.
from __future__ import annotations

import pytest

from meshpipeline.engineer import session as S

gmsh_needed = pytest.mark.skipif(not __import__("importlib").util.find_spec("gmsh"), reason="gmsh")


def test_the_tool_texts_point_at_the_local_fix_and_the_width():
    from meshpipeline.engineer import tools as T
    by = {t["function"]["name"]: t["function"] for t in T.ALL}
    assert "your own first fix when a build's bad elements are few" in by["rework_region"]["description"]
    assert "width_mm" in by["set_small_features"]["parameters"]["properties"]


@gmsh_needed
def test_the_engineers_width_merges_a_narrow_face_mesh9_alone_would_keep(tmp_path):
    import gmsh

    from meshpipeline.engineer.routes import gmsh_fea
    from meshpipeline.engines.gmsh import fea_tiny as TINY
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 0)
    try:
        occ = gmsh.model.occ
        box = occ.addBox(0, 0, 0, 20, 10, 5)
        strip = occ.addRectangle(0, 0, 5, 20, 0.5)                 # a 0.5 mm strip of the top face
        occ.fragment([(3, box)], [(2, strip)])
        occ.synchronize()
        loose = [(2, s) for _d, s in gmsh.model.getEntities(2) if not len(gmsh.model.getAdjacencies(2, s)[0])]
        if loose:
            occ.remove(loose, recursive=True)
            occ.synchronize()
        narrow = next(s for _d, s in gmsh.model.getEntities(2)
                      if abs(gmsh.model.getBoundingBox(2, s)[4] - 0.5) < 1e-6 and gmsh.model.getBoundingBox(2, s)[2] > 4.9)
        plan = TINY.cfd_plan(2.5)
        assert not TINY.active(TINY.plan_merges(gmsh, plan))                  # 0.5 mm is not under 0.5% of 2.5 mm
        got = TINY.plan_merges(gmsh, plan, width=1.0)
        assert narrow in got["faces"] and got["kept"] == []
        words = gmsh_fea._merge_words(1.0, got)
        assert f"F{narrow} (0.488 mm) into F{got['faces'][narrow]}" in words       # 2 x area / perimeter
        none = gmsh_fea._merge_words(0.2, TINY.plan_merges(gmsh, plan, width=0.2))
        assert "no face is narrower than 0.2 mm" in none
    finally:
        gmsh.finalize()


def test_kept_faces_are_said_with_why():
    from meshpipeline.engineer.routes import gmsh_fea
    words = gmsh_fea._merge_words(1.0, {"rows": [], "kept": [{"face": 29, "width_m": 0.497, "why": "it lies between "
                                                              "two parts"}]})
    assert "kept as drawn: F29 (0.497 mm, it lies between two parts)" in words


def test_a_rework_whose_base_no_longer_matches_is_refused_before_a_rebuild_is_spent(tmp_path):
    # clean-out E5: it quietly became a full remesh; now Opus is told why and chooses
    s = S.EngineerSession(tmp_path / "run", purpose="fea", routes={}, engineer=None, checker=None)
    s.s["engine"] = "gmsh"
    size = {"id": "C1", "op": "size", "where": ["all"], "size_mm": 2.0}
    s.s["builds"]["b1"] = {"ok": True, "controls": [size]}
    rework = {"id": "C2", "op": "rework", "base": "b1", "tool": "remesh_size", "where": {"faces": ["F1"]}}
    s.s["controls"] = [size, rework]
    assert s._rework_blocked() == ""
    s.s["controls"] = [{**size, "size_mm": 3.0}, rework]
    assert "b1 was meshed with other commands (size C1 changed since)" in s._rework_blocked()
    s.s["controls"] = [size, {**rework, "base": "b7"}]
    assert "no mesh b7" in s._rework_blocked()
    # the engine declares it (EngineSpec.reworks_kept_base_for); the other routes say it themselves
    s.s["engine"] = "hexcore"
    assert s._rework_blocked() == ""
    from meshpipeline.engines.registry import engines_reworking_a_kept_base
    assert engines_reworking_a_kept_base("fea") == ["gmsh"] and engines_reworking_a_kept_base("cfd") == []


def test_set_exports_offers_only_the_formats_that_are_built():
    # clean-out E9: LS-DYNA .k, MED and CGNS were offered and then said not built
    from meshpipeline.engineer import tools as T
    from meshpipeline.engineer.controls import EXPORTS_BUILT
    by = {t["function"]["name"]: t["function"] for t in T.ALL}
    assert by["set_exports"]["parameters"]["properties"]["formats"]["items"]["enum"] == list(EXPORTS_BUILT)
