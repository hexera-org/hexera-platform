"""Parts whose wall changes thickness: every solver file gives each piece its own wall, where the CAD has it.

A plate that goes on thinner, a milled pocket, a pad, a wall thinner behind a bend: the pieces are read onto one middle surface
and their walls differ. Each part here is built whole, and the four files a solver reads are read back: the area each wall has,
how far that wall lies off the nodes, and area times wall against the CAD's own volume."""
from __future__ import annotations

import re

import numpy as np
import pytest

gmsh = pytest.importorskip("gmsh")
pytest.importorskip("OCP")

from tests import shell_readback as SRB  # noqa: E402

from meshpipeline.engines import shell_run  # noqa: E402
from meshpipeline.engines import shell_writers as sw  # noqa: E402

FILES = (("shell.bdf", sw.read_bdf), ("shell.inp", SRB.read_inp), ("shell_abaqus.inp", SRB.read_inp), ("shell.cdb", SRB.read_cdb))


def _boxes(*of):
    return lambda occ: occ.fuse([(3, occ.addBox(*of[0]))], [(3, occ.addBox(*b)) for b in of[1:]])


def _pocket(occ):
    occ.cut([(3, occ.addBox(0, 0, 0, 300, 200, 10))], [(3, occ.addBox(60, 50, 6, 120, 90, 10))])




def _behind_a_bend(occ):
    # (a leg 8 thick, a bend, a leg 8 thick to its middle and 5 from there on, flush outside)
    occ.fuse([(3, occ.addBox(0, 0, 0, 100, 80, 8))],
             [*_quarter(occ, 12), (3, occ.addBox(112, 0, 20, 8, 80, 60)), (3, occ.addBox(115, 0, 80, 5, 80, 60))])


def _quarter(occ, r_in: float):
    ring = occ.cut([(3, occ.addCylinder(100, 0, 20, 0, 80, 0, 20))], [(3, occ.addCylinder(100, 0, 20, 0, 80, 0, r_in))])[0]
    return occ.intersect(ring, [(3, occ.addBox(100, 0, 0, 20, 80, 20))])[0]


def _in_a_bend(occ):
    # (the wall goes from 8 to 5 half way round the bend, flush outside)
    def half(r_in, low: bool):
        cut = occ.addBox(100, 0, 20, 60, 80, 60)
        occ.rotate([(3, cut)], 100, 0, 20, 0, 1, 0, np.pi / 4)                        # (its lower side lies along 45 degrees)
        q = _quarter(occ, r_in)
        return (occ.cut if low else occ.intersect)(q, [(3, cut)])[0]

    occ.fuse([(3, occ.addBox(0, 0, 0, 100, 80, 8))], [*half(12, True), *half(15, False), (3, occ.addBox(115, 0, 20, 5, 80, 100))])


#: part: how it is made, {(wall, how far its middle lies off the nodes, mm): its area on the nodes' surface, mm2}
PARTS = {
    "thinner, about one middle plane": (_boxes((0, 0, -5, 150, 120, 10), (150, 0, -3, 150, 120, 6)), {(10, 0): 18000, (6, 0): 18000}),
    "thinner, flush on one side": (_boxes((0, 0, 0, 150, 120, 10), (150, 0, 0, 150, 120, 6)), {(10, 0): 18000, (6, 2): 18000}),
    "thinner twice, flush above and flush below": (_boxes((0, 0, 0, 150, 120, 10), (150, 0, 0, 150, 60, 6), (150, 60, 4, 150, 60, 6)),
                                                   {(10, 0): 18000, (6, 2): 9000, (6, -2): 9000}),
    "three in a row": (_boxes((0, 0, -5, 100, 120, 10), (100, 0, -3, 100, 120, 6), (200, 0, -3, 100, 120, 3)),
                       {(10, 0): 12000, (6, 0): 12000, (3, 1.5): 12000}),
    "a milled pocket": (_pocket, {(10, 0): 49200, (6, 2): 10800}),
    "a pad": (_boxes((0, 0, 0, 300, 200, 6), (80, 60, 6, 90, 70, 4)), {(10, 0): 6300, (6, 2): 53700}),
    "a step under a wall that stands on it": (_boxes((0, 0, 0, 150, 120, 10), (150, 0, 0, 150, 120, 6), (145, 0, 0, 5, 120, 80)),
                                             {(10, 0): 17700, (6, 2): 18300, (5, 0): 9000}),
    "thinner behind a bend": (_behind_a_bend, {(8, 0): 14813, (5, 1.5): 4800}),
    "thinner half way round a bend": (_in_a_bend, None),
}


def _areas(path, reader) -> dict[tuple[float, float], float]:
    """{(wall, how far its middle lies off the nodes, mm): area, mm2} as the file itself says it (its lengths in metres)."""
    back, text = reader(path), path.read_text()
    off: dict[int, float] = {}
    if path.suffix == ".inp":                 # (a share of the wall, from its middle to the nodes)
        off = {int(p): -float(x) * back.walls[int(p)] for p, x in re.findall(r"ELSET=P_(\d+),.*OFFSET=(\S+)", text)}
    elif path.suffix == ".cdb":               # (from the middle to the nodes)
        off = {int(p): -float(x) for p, x in re.findall(r"SECTYPE,(\d+),[^\n]*\n(?:SECDATA[^\n]*\n)?SECOFFSET,USER,(\S+)", text)}
    out: dict[tuple[float, float], float] = {}
    for e, conn in back.elements.items():
        P = np.array([back.nodes[n] for n in conn])
        d = np.cross(P[2] - P[0], P[-1] - P[1]) if len(conn) == 4 else np.cross(P[1] - P[0], P[2] - P[0])
        p = back.prop[e]
        k = (round(1e3 * back.walls[p], 3), round(1e3 * (back.zoffs.get(e, 0.0) or off.get(p, 0.0)), 3) + 0.0)
        out[k] = out.get(k, 0.0) + 0.5e6 * float(np.linalg.norm(d))
    return out


@pytest.fixture(scope="module", params=list(PARTS))
def built(request, tmp_path_factory):
    make, areas = PARTS[request.param]
    ws = tmp_path_factory.mktemp("stepped")
    gmsh.initialize()
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        make(gmsh.model.occ)
        gmsh.model.occ.synchronize()
        (body,) = gmsh.model.getEntities(3)
        volume = gmsh.model.occ.getMass(*body)
        gmsh.write(str(ws / "part.step"))
    finally:
        gmsh.finalize()
    return ws, shell_run.run(ws, ws / "part.step", mm_per_unit=1.0), areas, volume


def test_every_solver_file_gives_each_piece_its_own_wall_where_the_cad_has_it(built):
    ws, rec, areas, volume = built
    assert rec["made"], rec.get("why")
    said = [_areas(ws / name, reader) for name, reader in FILES]
    assert all(s == pytest.approx(said[0], rel=1e-6) for s in said)
    if areas is not None:
        # (which side is up is the mesh's own choice, one for the whole part)
        assert any(said[0] == pytest.approx({(float(t), up * o + 0.0): a for (t, o), a in areas.items()}, rel=2e-3) for up in (1.0, -1.0))
    assert sum(t * a for (t, _o), a in said[0].items()) == pytest.approx(volume, rel=0.01)


def test_pieces_of_two_walls_share_the_nodes_they_meet_at(built):
    ws, _rec, _areas_, _volume = built
    back = sw.read_bdf(ws / "shell.bdf")
    of: dict[float, set] = {}
    for e, conn in back.elements.items():
        of.setdefault(back.walls[back.prop[e]], set()).update(conn)
    assert len(of) > 1 and all(any(len(a & b) > 2 for s, b in of.items() if s != t) for t, a in of.items())


def test_a_wall_that_lies_to_one_side_of_its_elements_is_told(built):
    ws, rec, _areas_, _volume = built
    said = _areas(ws / "shell.bdf", sw.read_bdf)
    aside: dict[tuple[float, float], float] = {}
    for (t, o), a in said.items():
        if o:
            aside[t, abs(o)] = aside.get((t, abs(o)), 0.0) + a
    assert {(r["wall_mm"], r["off_mm"]): r["area_mm2"] for r in rec["off_the_nodes"]} == {k: pytest.approx(a, abs=0.1) for k, a in aside.items()}
    lines = [f"The {t:g} mm wall lies {o:g} mm to one side of its elements ({a:,.0f} mm2)" for (t, o), a in aside.items()]
    assert all(line in rec["words"] for line in lines) and ("to one side" in rec["words"]) == bool(lines)
    for name, _reader in FILES:
        head = (ws / name).read_text()[:4000]
        assert all(line in head for line in lines) and ("to one side" in head) == bool(lines)


def test_the_result_names_the_largest_of_many_such_walls_and_counts_the_rest():
    rows = [{"wall_mm": 2.0 + k, "off_mm": 0.5 * k, "elements": 1, "area_mm2": 100.0 - k} for k in range(1, 6)]
    said = sw.off_the_nodes_words(rows, most=3)
    assert len(said) == 4 and said[:3] == sw.off_the_nodes_words(rows[:3]) and said[3].startswith("2 more such walls, up to 2.5 mm to one side")
    assert len(sw.off_the_nodes_words(rows)) == 5 and sw.off_the_nodes_words([], most=3) == []
