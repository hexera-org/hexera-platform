# Responsibility: "Mesh as" is one row of the FEA card and of the flow card (Areen, 22 Dec): what it shows for each choice,
# what a Save writes, and that changing it leaves every other row as it was.
from __future__ import annotations

import pytest

from meshpipeline.application import card_form as CF
from meshpipeline.engineer import mesh_as as MA

FACTS = {"parts": [{"id": "P1"}, {"id": "P2"}],
         "faces": [{"id": "F1", "parts": ["P1"], "area_mm2": 100, "thickness_mm": 2.0},
                   {"id": "F2", "parts": ["P2"], "area_mm2": 100, "thickness_mm": 5.0}]}
CTL = [{"id": "C1", "op": "size", "where": ["all"], "size_mm": 4.0}, {"id": "C2", "op": "growth", "rate": 1.25},
       {"id": "C3", "op": "volume_mesher", "algorithm": "hxt"}, {"id": "C4", "op": "elements", "kind": "tetrahedra", "order": 2}]


def form(ctl, engine="gmsh", purpose="fea", flow=""):
    return CF.plan_form({"engine": engine, "controls": ctl}, purpose=purpose, facts=FACTS, flow=flow)


def rows(f):
    return {(r["key"], tuple(r.get("where") or [])): r["value"] for r in CF.page_form(f)["settings"]}


def as_(kind, where=("all",), **k):
    return {"id": "M" + kind + "".join(where), "op": "mesh_as", "where": list(where), "as": kind, **k}


def test_a_solid_card_says_so_and_has_no_thickness():
    r = rows(form(CTL))
    assert r[("mesh_as", ("all",))] == MA.SOLID
    assert not [k for k in r if k[0] == "mesh_as.thickness"]
    assert r[("volume_mesher", ())] == "hxt"


def test_a_sheet_card_keeps_the_rest_and_shows_the_sheets_own_rows():
    solid, sheet = rows(form(CTL)), rows(form([*CTL, as_(MA.SHEET)]))
    assert sheet[("mesh_as", ("all",))] == MA.SHEET
    assert ("volume_mesher", ()) not in sheet
    assert sheet[("elements.kind", ())] == "quads" and sheet[("elements.order", ())] == 1
    for key in (("size.base", ()), ("growth", ())):
        assert sheet[key] == solid[key]


def test_one_part_a_sheet_shows_its_own_wall():
    r = rows(form([*CTL, as_(MA.SHEET, ("P1",))]))
    assert r[("mesh_as", ("all",))] == MA.SOLID and r[("mesh_as", ("P1",))] == MA.SHEET
    assert r[("mesh_as.thickness", ("P1",))] == 2.0
    assert ("volume_mesher", ()) in r


@pytest.mark.parametrize("kind", [MA.SHEET, MA.MIX, MA.PLANE_STRESS, MA.PLANE_STRAIN])
def test_a_save_writes_the_one_command_and_back(kind):
    s = {"engine": "gmsh", "controls": [*CTL, as_(MA.SHEET, ("P1",))]}
    acts = CF.actions(s, {"op": "set", "key": "mesh_as", "where": ["all"], "value": kind}, "e1")
    added = [a[1] for a in acts if a[0] == "add"]
    assert [a for a in added if a["op"] == "mesh_as"][0]["as"] == kind
    assert {a["op"] for a in added} == {"mesh_as"}, "nothing else of the card is written"
    assert ("remove", ("mesh_as", None)) in acts


def test_a_flow_card_on_cfmesh_can_be_2d():
    f = form([CTL[0]], engine="cfmesh", purpose="cfd", flow="external")
    r = rows(f)
    assert r[("mesh_as", ("all",))] == MA.SOLID
    row = next(s for s in CF.page_form(f)["settings"] if s["key"] == "mesh_as")
    assert [c["value"] for c in row["allowed"]] == [MA.SOLID, MA.FLOW_2D]
    assert not [k for k in rows(form([CTL[0]], engine="bodyfit", purpose="cfd", flow="external")) if k[0] == "mesh_as"]


def test_the_saved_card_shows_the_rows_of_what_was_picked_and_gives_them_back():
    f = form(CTL)
    before = rows(f)

    def pick(f, value, where=("all",)):
        got = CF.edit_form(f, [{"op": "set", "key": "mesh_as", "where": list(where), "value": value}], kind="plan")
        return got[0] if isinstance(got, tuple) else got.get("form", got)
    sheet = pick(f, MA.SHEET)
    r = rows(sheet)
    assert r[("mesh_as", ("all",))] == MA.SHEET and ("volume_mesher", ()) not in r and r[("elements.kind", ())] == "quads"
    back = rows(pick(sheet, MA.SOLID))
    assert back == before


def test_a_part_with_one_wall_shows_it_once_it_is_a_sheet():
    facts = {"parts": [{"id": "P1"}], "faces": [FACTS["faces"][0]]}
    f = CF.plan_form({"engine": "gmsh", "controls": CTL}, purpose="fea", facts=facts)
    assert not [r for r in CF.page_form(f)["settings"] if r["key"] == "mesh_as.thickness"] and "hickness" not in str(f.get("left_out"))
    new = CF.edit_form(f, [{"op": "set", "key": "mesh_as", "where": ["all"], "value": MA.SHEET}], kind="plan")[0]
    assert rows(new)[("mesh_as.thickness", ("all",))] == 2.0
