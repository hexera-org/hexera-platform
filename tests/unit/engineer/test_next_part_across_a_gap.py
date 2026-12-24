# Responsibility: Verify that a part and a face say what stands next to them across open space, however narrow (23 Dec: two parts
#   0.01 mm apart read like two that have nothing beside them: the ray over a face was followed in its own part only), and that
#   "not measured" and "nothing there" are said as such.
# Boundaries: a small assembly, really read; how the points are measured is test_measured_on_all_cores' and test_plan_check's.
from __future__ import annotations

import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402
from meshpipeline.engineer.scene import GAPS_NOT_MEASURED, NO_PART_ACROSS, Scene  # noqa: E402

GAP = 0.0101


@pytest.fixture(scope="module")
def scene(tmp_path_factory) -> Scene:
    """Two blocks a hundredth of a millimetre apart, one behind the first where nothing sees it, and one far off to the side."""
    run = tmp_path_factory.mktemp("gap")
    gmsh.initialize(["-noenv"])
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        for box in ((0, 0, 0, 20, 20, 20), (20 + GAP, 0, 0, 30, 20, 20), (-300, 200, 300, 5, 5, 5)):
            gmsh.model.occ.addBox(*box)
        gmsh.model.occ.synchronize()
        gmsh.write(str(run / "blocks.step"))
    finally:
        gmsh.finalize()
    GmshFea(run / "blocks.step", threads=1).scene(run)
    return Scene(next(p for p in run.rglob("scene.json") if p.parent.name != "basics"))


def test_a_part_says_which_one_stands_next_to_it_and_how_far(scene):
    rows = {r["id"]: r for r in scene.parts(None)}
    one, two, alone = (rows[p]["next_part_across_a_gap"] for p in ("P1", "P2", "P3"))
    assert (one["part"], two["part"], alone) == ("P2", "P1", NO_PART_ACROSS)
    assert one["gap_mm"] == two["gap_mm"] == pytest.approx(GAP, rel=1e-3) and one["faces"] == two["faces"][::-1]
    assert rows["P1"]["touches"] == [] and one["at_mm"][0] == pytest.approx(20.0, abs=0.02)


def test_a_face_says_the_wall_across_or_that_there_is_none(scene):
    a, b = scene.parts(None)[0]["next_part_across_a_gap"]["faces"]
    rows = {r["id"]: r for r in scene.faces_edges(["P1"], None, None, "faces")["faces"]}
    assert rows[a]["gap_mm"] == pytest.approx(GAP, rel=1e-3) and rows[a]["gap_to"] == b
    assert [r["gap_mm"] for f, r in rows.items() if f != a] == [None] * 5


def test_before_it_is_measured_that_is_said(scene):
    early = Scene(scene.path)
    early.near = {}
    assert {r["next_part_across_a_gap"] for r in early.parts(None)} == {GAPS_NOT_MEASURED}
    assert all("gap_mm" not in r for r in early.faces_edges(["all"], None, None, "faces")["faces"])
