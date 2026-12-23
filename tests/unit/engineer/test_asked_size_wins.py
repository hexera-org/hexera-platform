# Responsibility: THE USER'S OWN SIZE BEATS OUR RULES (Areen, 22 Dec, live: four holes asked at 3.75 mm by hand on the card came out at 2.04, because the mesher keeps 12 elements round a circle): on the solid and the flat route a face or an edge sized by name is built at that size, coarser or finer, and its row says what wins where both cannot hold.
# Boundaries: real gmsh builds of small parts made here, in the route's own child process.
# Collaborates with: meshpipeline.engineer.gmsh_sizes, .routes.gmsh_fea, .routes.plane_fea, .surface_detail, .asked_places, engines/gmsh/circle_minimum.py; the flow walls: tests/unit/engines/test_named_sizes_on_the_wall.py.
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")

from meshpipeline.engineer.routes.gmsh_fea import GmshFea  # noqa: E402

BODY = 2.4
RADIUS = 4.0


class Part:
    """One part on the solid route: its scene, and a build of it to a few commands."""

    def __init__(self, at: Path, draw):
        self.dir, cad = at, at / "part.step"
        gmsh.initialize(["-noenv"], interruptible=False)
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.option.setString("Geometry.OCCTargetUnit", "MM")
            draw(gmsh.model.occ)
            gmsh.model.occ.synchronize()
            gmsh.write(str(cad))
        finally:
            gmsh.finalize()
        self.route = GmshFea(str(cad), 1.0)
        self.route.scene(at / "run")
        self.scene = json.loads(next((at / "run").rglob("scene.json")).read_text())
        self.n = 0

    def faces(self, *kinds: str) -> list[str]:
        return [f["id"] for f in self.scene["faces"] if f["kind"] in kinds]

    def build(self, *controls, body: float = BODY):
        """(the faces' and edges' measured sizes, the rows by id) of one build."""
        self.n += 1
        b = self.route.build(self.dir / "run", f"b{self.n}", [
            {"id": "K", "op": "elements", "kind": "tetrahedra", "order": 1},
            {"id": "ALL", "op": "size", "where": ["all"], "size_mm": body}, *controls])
        assert b.ok, b.error
        facts = json.loads(Path(b.facts_path).read_text())
        return facts, {r["id"]: r for r in b.applied}


def _size(cid: str, where, mm: float) -> dict:
    return {"id": cid, "op": "size", "where": list(where), "size_mm": mm}


@pytest.fixture(scope="module")
def plate(tmp_path_factory):
    def draw(o):
        o.cut([(3, o.addBox(-50, -30, 0, 100, 60, 10))],
              [(3, o.addCylinder(x, y, -1, 0, 0, 12, RADIUS)) for x in (-35, 35) for y in (-20, 20)])
    return Part(tmp_path_factory.mktemp("plate"), draw)


def test_a_hole_is_built_at_the_size_asked_of_it_and_the_ones_nobody_sized_keep_the_rule(plate):
    first, *rest = plate.faces("Cylinder")
    facts, rows = plate.build(_size("H", [first], 3.75))
    faces = facts["faces"]
    # (seven elements round it: the most even count at the size asked)
    round_it = 2 * math.pi * RADIUS / round(2 * math.pi * RADIUS / 3.75)
    assert faces[first]["median"] == pytest.approx(round_it, rel=0.08) and rows["H"]["done"]
    assert "12" in rows["H"]["note"] and "about 7" in rows["H"]["note"]
    assert all(faces[f]["median"] < 1.1 * 2 * math.pi * RADIUS / 12 for f in rest)


def test_a_hole_asked_coarser_than_gmshs_own_least_count_is_still_the_users(plate):
    """gmsh itself puts 7 points round every circle, whatever its sizes say."""
    first, *_ = plate.faces("Cylinder")
    facts, rows = plate.build(_size("H", [first], 5.1), body=5.0)     # (five of them go round it)
    rims = [e["id"] for e in plate.scene["edges"] if first in (e.get("faces") or []) and "ircle" in str(e.get("kind"))]
    assert [facts["edges"][e]["count"] for e in rims] == [5, 5] and facts["faces"][first]["median"] > 4.2 and rows["H"]["done"]


def test_a_finer_hole_is_the_users_too(plate):
    first, *_ = plate.faces("Cylinder")
    facts, rows = plate.build(_size("H", [first], 1.0))
    assert facts["faces"][first]["median"] == pytest.approx(1.0, rel=0.1) and rows["H"]["done"]


def test_a_finer_size_asked_beside_a_coarser_one_wins_on_the_edge_they_share_and_the_row_says_so(plate):
    first, *_ = plate.faces("Cylinder")
    rim = next(e["id"] for e in plate.scene["edges"] if first in (e.get("faces") or []) and "ircle" in str(e.get("kind")))
    facts, rows = plate.build(_size("H", [first], 3.75), _size("R", [rim], 0.8))
    assert facts["edges"][rim]["median"] == pytest.approx(0.8, rel=0.1) and rows["R"]["done"]
    assert facts["faces"][first]["median"] < 3.4 and "0.8" in rows["H"]["note"]


def test_a_rim_sized_by_name_is_that_size(plate):
    rims = [e["id"] for e in plate.scene["edges"] if "ircle" in str(e.get("kind"))]
    facts, rows = plate.build(_size("R", rims[:2], 3.75))
    assert facts["edges"][rims[0]]["median"] == pytest.approx(2 * math.pi * RADIUS / 7, rel=0.08) and rows["R"]["done"]


def test_finer_round_curves_asked_for_by_name_is_an_ask_of_its_own(plate):
    first, second, *_ = plate.faces("Cylinder")
    facts, _rows = plate.build(_size("H", [first, second], 3.75),
                               {"id": "A", "op": "auto_refinement", "on": True, "where": [first], "points_per_circle": 24})
    assert facts["faces"][first]["median"] < 0.6 * facts["faces"][second]["median"]
    assert facts["faces"][second]["median"] > 3.2


def test_a_thin_wall_and_a_fillet_are_no_different_from_a_hole(tmp_path):
    def draw(o):
        b = o.addBox(0, 0, 0, 60, 40, 20)
        o.synchronize()
        top = [e for _d, e in gmsh.model.getEntities(1)
               if min(gmsh.model.getBoundingBox(1, e)[2], gmsh.model.getBoundingBox(1, e)[5]) > 19.9
               and gmsh.model.getBoundingBox(1, e)[3] - gmsh.model.getBoundingBox(1, e)[0] > 50]
        o.fillet([b], top[:1], [3])
    part = Part(tmp_path, draw)
    fillet, planes = part.faces("Cylinder"), part.faces("Plane")
    facts, rows = part.build(_size("F", fillet, 3.0), body=4.0)
    assert facts["faces"][fillet[0]]["median"] == pytest.approx(3.0, rel=0.12) and rows["F"]["done"]
    # (planes asked coarser beside a fillet nobody sized: it keeps its own finer size, which grows into them, and the row says it)
    facts, rows = part.build(_size("P", planes, 8.0), body=4.0)
    wide = max(planes, key=lambda f: facts["faces"][f]["count"])
    assert facts["faces"][wide]["median"] > 5.5 and facts["faces"][fillet[0]]["median"] < 2.0
    if not rows["P"]["done"]:
        assert "automatic refinement" in rows["P"]["note"]


def test_a_coarser_place_does_not_count_against_the_size_of_the_rest():
    """"2.4 mm everywhere" with a hole at 3.75: the hole is what was asked of it, not a miss of the 2.4."""
    from meshpipeline.engineer import asked_places as AP
    from meshpipeline.engineer.mesh_facts import MeshFacts
    ring = np.array([[4 * math.cos(a), 4 * math.sin(a), z] for z in (0.0, 5.0, 10.0) for a in np.linspace(0, 2 * math.pi, 9)[:-1]])
    tri = np.array([[8 * k + i, 8 * k + (i + 1) % 8, 8 * (k + 1) + i] for k in (0, 1) for i in range(8)])
    far = np.random.default_rng(2).uniform([20, 20, 0], [60, 60, 10], (300, 3))
    near = ring[tri].mean(axis=1)                                   # (a flow mesh's wall: its faces, by area)
    C, H = np.vstack([near, far]), np.r_[np.full(len(near), 3.6), np.full(300, 2.4)]
    scene = {"parts": [{"id": "P1"}], "faces": [{"id": "F7", "parts": ["P1"]}]}
    controls = [_size("ALL", ["all"], 2.4), _size("H", ["F7"], 3.75)]
    its = MeshFacts({"cfd": {}, "faces": {"F7": {}}, "finer": AP.finer(controls, scene, 0.3, wall=True)},
                    {"C": C, "H": H, "O": np.r_[np.full(len(near), 7), np.ones(300, int)], "W": np.r_[np.full(len(near), 90.0), np.ones(300)],
                     "MX": ring, "MT": tri, "MF": np.full(len(tri), 7)})
    got = its.size_where_asked(["wall"], 2.4)
    assert got["mm"] == pytest.approx(2.4) and got["mm_everywhere"] == pytest.approx(3.6) and got["left_out"][0]["id"] == "H"
    assert its.size_where_asked(["F7"], 3.75)["mm"] == pytest.approx(3.6)


def test_what_a_coarse_size_costs_is_opuss_to_say_once():
    """(No line of code speaks for it: what it is told before it plans.)"""
    from meshpipeline.engineer import gmsh_sizes as GS
    from meshpipeline.engineer.routes import built_sizes as BS
    for told in (json.dumps(GS.defaults_said(100.0)), BS.BY_NAME):
        assert "say once" in told and "round" in told
