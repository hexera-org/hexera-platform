# Responsibility: A sound mesh is never refused over a name: a surface file that merely lies in the case is no boundary, and a
#   boundary OpenFOAM spells another way than the card is the same boundary, on every mesher that writes an OpenFOAM case.
# Boundaries: hand-written boundary files; no mesher. A boundary of the card that has no faces is still said.
# Collaborates with: meshpipeline.engines.boundary_types, engines/manifest, engines/cfd_engineer.ROUTE_OF.
from __future__ import annotations

import pytest

from meshpipeline.engines import manifest as M
from meshpipeline.engines.boundary_types import roles_of
from meshpipeline.engines.cfd_engineer import ROUTE_OF

MESHERS = sorted(set(ROUTE_OF.values()))


def _case(tmp_path, patches):
    b = tmp_path / "constant" / "polyMesh"
    b.mkdir(parents=True)
    rows, at = [], 100
    for name, kind, faces in patches:
        rows.append(f"    {name}\n    {{\n        type {kind};\n        nFaces {faces};\n        startFace {at};\n    }}\n")
        at += faces
    (b / "boundary").write_text(f"{len(rows)}\n(\n" + "".join(rows) + ")\n")
    return tmp_path


def _missing(ws, names, card, *, engine, internal=False):
    roles = roles_of(ws, engine, names, card, internal=internal)
    seen = M._validation_block(set(roles.values()), True, M._patch_face_counts(ws), roles)
    return [n for n, has in seen["patch_validation"].items() if not has], seen


@pytest.mark.parametrize("engine", MESHERS)
def test_a_file_a_fix_left_in_the_case_is_no_boundary(tmp_path, engine):
    ws = _case(tmp_path, [("body", "wall", 40), ("farfield", "patch", 60)])
    empty, seen = _missing(ws, ["body", "farfield", "fix0"], [], engine=engine)
    assert not empty and seen["has_wall"] and seen["has_inflow"] and seen["body_has_faces"]


@pytest.mark.parametrize("engine", MESHERS)
def test_a_name_openfoam_spells_its_own_way_is_the_same_boundary(tmp_path, engine):
    ws = _case(tmp_path, [("car_wall", "wall", 40), ("farfield", "patch", 60)])
    empty, seen = _missing(ws, ["car_wall", "farfield"], [{"name": "car wall", "type": "wall"}], engine=engine)
    assert not empty and seen["body_has_faces"]


@pytest.mark.parametrize("engine", MESHERS)
def test_an_opening_of_the_card_without_faces_is_still_said(tmp_path, engine):
    card = [{"name": "in", "type": "inlet"}, {"name": "out", "type": "outlet"}]
    ws = _case(tmp_path, [("wall", "wall", 40), ("in", "patch", 6)])
    empty, _ = _missing(ws, ["wall", "in"], card, engine=engine, internal=True)
    assert empty == ["out"]
