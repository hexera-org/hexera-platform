# Responsibility: Verify that a part has its true size from the upload to the card in every unit a file states, and that the
#   card says so where it does not: a file with no unit has the check's guess on it, marked as assumed with the length that
#   makes, and Proceed waits where the guess is not sure.
# Boundaries: the upload's own reading of the unit, the real part check on a file of known size and the real card
#   (test_card_part's harness, a flow round the part); what the run stages and meshes of it is test_run_reads_the_cad's.
# ruff: noqa: F811 - the fixtures `live`, `route` and `part` are imported from the harness
from __future__ import annotations

import dataclasses

import pytest

pytest.importorskip("OCP.STEPControl")

from tests._geometry_support import interpretation_ref, source_ref  # noqa: E402

from meshpipeline.api.v1.upload import _declared_unit_evidence  # noqa: E402
from meshpipeline.application import card_part as CARD  # noqa: E402
from meshpipeline.application import geometry_check as gc  # noqa: E402

from .test_card_part import part  # noqa: E402, F401
from .test_live_card_rule import live  # noqa: E402, F401
from .test_study_lead_proceed_route import route  # noqa: E402, F401

#: the part: 254 x 127 x 50.8 mm
TRUE = (254.0, 127.0, 50.8)


def _step(path, unit: str, sides) -> None:
    """The part of `sides` mm, written in `unit`."""
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.Interface import Interface_Static
    from OCP.STEPControl import STEPControl_AsIs, STEPControl_Controller, STEPControl_Writer
    STEPControl_Controller.Init_s()
    Interface_Static.SetCVal_s("write.step.unit", unit)
    try:
        w = STEPControl_Writer()
        w.Transfer(BRepPrimAPI_MakeBox(*sides).Shape(), STEPControl_AsIs)
        w.Write(str(path))
    finally:
        Interface_Static.SetCVal_s("write.step.unit", "MM")


def _stl(path, sides) -> None:
    """The part as triangles with these numbers: such a file has no unit."""
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepPrimAPI import BRepPrimAPI_MakeBox
    from OCP.StlAPI import StlAPI_Writer
    box = BRepPrimAPI_MakeBox(*sides).Shape()
    BRepMesh_IncrementalMesh(box, max(sides) / 100.0)
    StlAPI_Writer().Write(box, str(path))


@pytest.fixture
def upload(part, tmp_path, monkeypatch):
    """`upload(file)`: the file as the upload stores it, checked, and its card put up: (what the check measured, the card)."""
    from meshpipeline.contracts.object_storage import get_object_store

    async def go(path):
        source = source_ref(owner_id="alice", local_file=path, tmp_path=None, filename=path.name)
        get_object_store().upload_file(local_path=path, object_key=source.object_key)
        said = _declared_unit_evidence(path)
        known = said is not None and said.resolved and said.unit is not None
        read = interpretation_ref(geometry_source_id=source.source_id, unit=said.unit) if known else None
        sid = "0a0a0a0a-0000-4000-8000-000000000001"
        got = gc.run_geometry_check(session_id=sid, owner_id="alice", source=dataclasses.asdict(source),
                                    interpretation=dataclasses.asdict(read) if read else None)
        assert got["status"] == gc.STATUS_SCOUTED, got
        part.unit["unit"] = said.unit.value if known else ""
        part.live.repo.row.geometry_interpretation_id = "unit" if known else None
        facts = {**got["facts"], "flow": "external"}
        if guess := (got.get("proposal") or {}).get("unit_inference"):
            facts["unit_inference"] = guess
        return got, await part.up(facts)
    return go


def _unit_row(card: dict) -> dict:
    return next(r for r in card["form"]["settings"] if r["key"] == "part.unit")


@pytest.mark.parametrize("unit,value", [("MM", "mm"), ("INCH", "in"), ("M", "m")])
async def test_a_file_that_states_its_unit_has_its_true_size(upload, tmp_path, unit, value):
    _step(tmp_path / "block.step", unit, TRUE)
    got, card = await upload(tmp_path / "block.step")
    rows = {r["key"]: r for r in card["form"]["settings"]}
    assert got["facts"]["size_mm"] == pytest.approx(TRUE, rel=1e-6)
    assert rows["part.unit"]["value"] == value and not rows["part.unit"]["assumed"] and not card["missing"]
    assert rows["part.reference"]["value"] == pytest.approx(TRUE[0], rel=1e-5)


#: the numbers of a triangle file -> what the card says of its unit: millimetres fit, metres or inches would; the check's guess
#: stands where it is the unit every size is read in already, and else the user is asked
@pytest.mark.parametrize("shrunk,said,waits", [(1.0, ("mm", "assumed, 254 mm long"), False), (25.4, ("", ""), True),
                                               (1000.0, ("", ""), True)])
async def test_a_file_with_no_unit_says_so_on_the_card(upload, tmp_path, shrunk, said, waits):
    _stl(tmp_path / "block.stl", tuple(v / shrunk for v in TRUE))
    _got, card = await upload(tmp_path / "block.stl")
    row = next(r for r in card["form"]["settings"] if r["key"] == "part.unit")
    assert (row["value"], row["assumed"]) == said
    assert card["missing"] == (CARD.SET_UNIT if waits else "")
