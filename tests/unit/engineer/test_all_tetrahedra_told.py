"""Tetrahedra chosen at a stop of the hex core take every hexahedron out of the mesh: said before Opus chooses, and told of the
finished mesh against the card, which says hex core."""
from __future__ import annotations

from meshpipeline.engineer.ready_mesh import SAID_ONLY
from meshpipeline.engineer.routes import hexcore_spot as HS
from meshpipeline.engines.bodyfit import hexcore as HX
from meshpipeline.engines.bodyfit import spot_fill as SF
from meshpipeline.engines.cfd_engineer import final_check

STOP = {"kind": "fill", "at_mm": [[1.0, 2.0, 3.0]], "all_mm": [[1.0, 2.0, 3.0]], "layers": 5, "filled_with": "hxt"}


def test_the_way_says_that_it_is_the_whole_mesh_before_it_is_chosen(tmp_path):
    says = HS.ways(STOP)["again"].says
    assert "no place" in says and "Every hexahedron of the mesh is left out" in says and "no hex core mesh" in says
    why, reach = HS.before({"how": "fill_with", "fill": "tetrahedra"}, tmp_path, tmp_path / "none.npz")
    assert not why and "the whole mesh, not only at the stop" in reach["fills"]


def test_a_place_given_with_it_is_refused():
    way = HS.ways(STOP)["again"]
    assert not {"at_mm", "faces", "where"} & {*way.takes, *way.needs}


def test_the_finished_mesh_is_told_as_no_hex_core_mesh():
    q = {"mesh_ok": True, "inverted": 0, "max_non_ortho": 60.0}
    assert final_check({}, {"quality": q}) == []
    (miss,) = final_check({}, {"quality": q, "no_hexahedra": SF.ALL_TETS_WORDS})
    assert miss[SAID_ONLY] and "hexahedra" in miss["what"] and miss["measured"] == 0
    assert SF.ALL_TETS_WORDS in HX.filler_words({"filler": HX.TETS, "why": HX.WHY_RULE, "words": SF.ALL_TETS_WORDS})


def test_only_the_last_filler_chosen_counts():
    one, two = {"how": "fill_with", "fill": "tetrahedra"}, {"how": "fill_with", "fill": "delaunay"}
    assert SF.all_tets({SF.FIXES: [two, one]}) and not SF.all_tets({SF.FIXES: [one, two]}) and not SF.all_tets({})
