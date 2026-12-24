"""Netgen fills only the passages a flow can pass (mesh hunt, 22 Dec): engines/netgen/staging.fed_passages."""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from meshpipeline.cad.internal_surface import InternalSurfaceError
from meshpipeline.cad.stl_io import read_stl_triangles, write_stl_binary
from meshpipeline.engines.netgen.staging import fed_passages

PATCHES = [{"name": "inlet", "type": "inlet"}, {"name": "outlet", "type": "outlet"}, {"name": "wall", "type": "wall"}]


def _box(x0: float, length: float, ends: tuple[str, str]) -> dict[str, list]:
    """A closed square duct along x, its two ends on the patches named."""
    c = np.array([[x, y, z] for x in (x0, x0 + length) for y in (0.0, 0.01) for z in (0.0, 0.01)])
    quads = {ends[0]: [(0, 1, 3, 2)], ends[1]: [(4, 6, 7, 5)]}
    out: dict[str, list] = {}
    for name, qs in [*quads.items(), ("wall", [(0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])]:
        for a, b, d, e in qs:
            out.setdefault(name, []).extend([c[[a, b, d]], c[[a, d, e]]])
    return out


def _staged(tmp_path: Path, *boxes: dict[str, list]) -> dict:
    got: dict[str, list] = {}
    for b in boxes:
        for name, tris in b.items():
            got.setdefault(name, []).extend(tris)
    stls = {}
    for name, tris in got.items():
        stls[name] = str(tmp_path / f"{name}.stl")
        write_stl_binary(tmp_path / f"{name}.stl", [tuple(map(tuple, t)) for t in tris])
    return {"stls": stls, "openings": {n: {} for n in got if n != "wall"}}


def test_a_passage_alone_is_left_as_it_was_staged(tmp_path):
    t = _staged(tmp_path, _box(0.0, 0.05, ("inlet", "outlet")))
    assert fed_passages(tmp_path, t, "wall", PATCHES) == (t, [])


def test_a_closed_piece_no_opening_touches_is_not_filled_and_said(tmp_path):
    t = _staged(tmp_path, _box(0.0, 0.05, ("inlet", "outlet")), _box(0.1, 0.03, ("wall", "wall")))
    got, told = fed_passages(tmp_path, t, "wall", PATCHES)
    assert len(told) == 1 and "no confirmed opening touches" in told[0]
    x = np.concatenate([np.asarray(read_stl_triangles(Path(p))).reshape(-1, 3) for p in got["stls"].values()])
    assert x[:, 0].max() < 0.051 and got["bbox_max"][0] == pytest.approx(0.05)
    assert len(read_stl_triangles(Path(got["stls"]["wall"]))) == 8 and set(got["openings"]) == {"inlet", "outlet"}


def test_an_inlet_and_an_outlet_on_two_pieces_are_refused_with_the_reason(tmp_path):
    t = _staged(tmp_path, _box(0.0, 0.05, ("inlet", "wall")), _box(0.1, 0.05, ("outlet", "wall")))
    with pytest.raises(InternalSurfaceError, match="(?i)inlet does not reach outlet.*2 separate spaces"):
        fed_passages(tmp_path, t, "wall", PATCHES)


def test_two_streams_that_each_have_an_inlet_and_an_outlet_are_both_filled(tmp_path):
    t = _staged(tmp_path, _box(0.0, 0.05, ("inlet", "outlet")), _box(0.1, 0.05, ("inlet_2", "outlet_2")))
    more = [*PATCHES, {"name": "inlet_2", "type": "inlet"}, {"name": "outlet_2", "type": "outlet"}]
    got, told = fed_passages(tmp_path, t, "wall", more)
    assert got is t and "2 separate passages" in told[0]


def test_a_build_carries_the_kept_passages_and_is_held_to_them(tmp_path):
    """The build copies the staged folders by name: what was kept has to be inside one of them (the shaper and the
    valve lost it on the way: "the staged fluid's passages could not be measured")."""
    from meshpipeline.engineer.routes.netgen_cfd import NetgenCfd
    from meshpipeline.engines.cad_fidelity import cad_reference
    base = tmp_path / "base"
    (base / "_internal_stls").mkdir(parents=True)
    t = _staged(base / "_internal_stls", _box(0.0, 0.05, ("inlet", "outlet")), _box(0.1, 0.03, ("wall", "wall")))
    got, _told = fed_passages(base, t, "wall", PATCHES)
    (base / "netgen_staging.json").write_text("{}")
    route, case = NetgenCfd.__new__(NetgenCfd), tmp_path / "case"
    route.base = str(base)
    case.mkdir()
    assert route._stage(case, {}) == ""
    for p in got["stls"].values():
        assert (case / Path(p).relative_to(base)).is_file()
    held, words, fluid_side = cad_reference(case, "internal", PATCHES)
    assert held.points[:, 0].max() < 0.051 and fluid_side and "passages meshed" in words
