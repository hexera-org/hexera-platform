# Responsibility: THE NAMES A RUN MAY USE ARE ALL THE NAMES ITS CARD AND ITS FLOW BRING. A row of the card that names a
# boundary (the ground, a symmetry plane, the openings, the box's own inlet and outlet, a 2D section's front and back)
# adds that name to the run's; the part's wall and the far field keep the mesher's own beside it. Every flow on every
# flow mesher: its own case writer writes the case, the check before the mesh lets it run, every patch of the mesh has
# its role, and the check after the mesh passes. (Live, 22 Dec: with the ground on the card, every hex core run round a
# part was refused in 2 seconds: "the case writes 'body', which no approved patch names".)
# Boundaries: the card's rows and the case writers are the real ones; the native meshers are stood in for by the boundary
# their written case asks for (tests/unit/contracts/test_approved_equals_delivered.py).
# Collaborates with: engines/declared_boundary.boundary_of, engines/case_contract, engines/contract, engines/boundary_types.
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from tests.unit.contracts import test_approved_equals_delivered as AED

from meshpipeline.application import card_part as CARD
from meshpipeline.application import plan_record as PLAN
from meshpipeline.engineer import settable
from meshpipeline.engines import case_contract
from meshpipeline.engines.boundary_types import ROLE_REQUIRED_FOAM_TYPE, roles_of
from meshpipeline.engines.contract import check_contract
from meshpipeline.engines.declared_boundary import boundary_of, kind_of
from meshpipeline.engines.registry import get_spec
from meshpipeline.engines.workspace_facts import contract_patches

world = AED.world

_SET = {"set": True, "shape": "circle"}
STAGE = {"flow": "external", "input_kind": "solid-body", "size_mm": [400.0, 200.0, 150.0], "scale_to_m": 0.001,
         "up_axis": "+z", "flow_axis": "+x"}
PORTS = [{**_SET, "id": 1, "name": "feed", "role": "inlet", "diameter_mm": 50.0, "centroid_mm": [0.0, 0.0, 0.0]},
         {**_SET, "id": 2, "name": "drain", "role": "outlet", "diameter_mm": 25.0, "centroid_mm": [100.0, 0.0, 0.0]},
         {**_SET, "id": 3, "name": "bleed", "role": "outlet", "diameter_mm": 12.0, "centroid_mm": [200.0, 0.0, 0.0]}]
SYMMETRY = {"name": "symmetry", "type": "symmetry"}
ROUND = [m for m, flow in settable.MESHERS if flow == settable.EXTERNAL]
THROUGH = [m for m, flow in settable.MESHERS if flow == settable.INTERNAL]
FLAT = [m for m in ROUND if "2D" in get_spec(m).input_contract.dimensionalities]


def _card(mesher: str, **stage) -> list[dict]:
    """The boundary names Proceed gives a run from this card."""
    stage = {**STAGE, **stage}
    form = {"settings": [{"key": "mesher", "value": mesher}]}
    return CARD.run_of(form, {"analysis": PLAN.OF_FLOW[stage["flow"]], "stage": stage})["patches"]


def _cases():
    """(mesher, flow, the rows the card brings names with): every flow each mesher makes."""
    for m in ROUND:
        spec, both = get_spec(m), []
        yield m, "free air", lambda m=m: _card(m)
        if spec.supports_ground_plane:
            yield m, "on the ground", lambda m=m: _card(m, grounded=True)
            both.append(lambda m=m: _card(m, grounded=True))
        if spec.supports_symmetry_plane:
            yield m, "half", lambda m=m: [*_card(m), SYMMETRY]
            both.append(lambda: [SYMMETRY])
        if len(both) > 1:
            yield m, "half on the ground", lambda both=both: [p for rows in both for p in rows()]
    for m in FLAT:
        yield m, "2D", lambda m=m: _card(m)
        yield m, "2D, its front and back named", lambda m=m: [*_card(m), {"name": "sides_2d", "type": "empty"}]
    for m in THROUGH:
        yield m, "inside", lambda m=m: _card(m, flow="internal", openings=PORTS)


CASES = list(_cases())


def _workspace(ws, patches, *, internal: bool, two_d: bool) -> None:
    from meshpipeline.agents.builder.workspace import _write_workspace_context_files
    ws.mkdir(parents=True, exist_ok=True)
    AED._write_parts(ws / "input.stl", [])
    _write_workspace_context_files(
        workspace=ws, source_path="", request_txt="x", intake_patches=patches, dimensionality="2D" if two_d else "3D",
        flow_topology="internal" if internal else "external", purpose="internal_cfd" if internal else "external_cfd")


def _hexcore(ws, patches, internal: bool) -> None:
    """The hex core's own plan of this case."""
    if internal:
        ports = [{"name": p["name"], "role": p["type"]} for p in patches if p["type"] != "wall"]
        wall = next(p["name"] for p in patches if p["type"] == "wall")
        (ws / "bodyfit_spec.json").write_text(json.dumps({"flow": "internal", "wall_name": wall, "ports": ports}))
        return
    from tests.unit.engines.test_bodyfit_ground import _body

    from meshpipeline.engines.bodyfit.driver import plan_case
    _body("block", ws)
    plan_case(ws, {"intake_patches": patches, "up_axis": "+z"})


def _netgen(ws, patches) -> None:
    """The staged fluid Netgen meshes: one solid per patch, under its declared name."""
    AED._write_parts(ws / "fluid_boundary.stl", [p["name"] for p in patches])
    (ws / "netgen_staging.json").write_text(json.dumps(
        {"wall_name": next(p["name"] for p in patches if p["type"] == "wall")}))


@pytest.mark.parametrize("mesher,flow,rows", CASES, ids=[f"{m}: {f}" for m, f, _r in CASES])
def test_every_name_the_mesher_writes_is_allowed_and_has_its_role(world, tmp_path, mesher, flow, rows):
    internal, two_d = flow == "inside", flow.startswith("2D")
    patches = rows()
    ws = tmp_path / "case"
    _workspace(ws, patches, internal=internal, two_d=two_d)
    whole = mesher in ("snappy", "cfmesh", "vmtk")          # their finish is run too
    if whole:
        sc = AED.Scenario(flow, mesher, "internal_cfd" if internal else "external_cfd", "body-surface",
                          "2D" if two_d else "3D", patches, engine_params=AED._engine_params(mesher))
        AED.RUNNERS[mesher](world, sc, ws, patches)
        assert world.mesher.runs, "the mesher was never started"
    elif mesher == "netgen":
        _netgen(ws, patches)
    else:
        _hexcore(ws, patches, internal)

    # before the mesh: nothing is refused, and every name on the card is written
    problems, case = case_contract.check(ws, mesher)
    assert problems == [] and case_contract.launch_check(ws, mesher) is None
    case = case or case_contract.read_case_boundary(ws, mesher)
    written = {n: r for n, r in case.patches.items() if n not in case.engine_owned}
    assert {p["name"] for p in patches} <= set(written)
    if patches:
        assert set(boundary_of(contract_patches(ws), written)) == set(written)

    # after it: every patch of the mesh has its role, the card's word for the ones the card names
    if whole and mesher != "vmtk":
        assert AED.finalize_and_gate(sc, ws, patches) == []
        roles = json.loads((ws / "mesh_manifest.json").read_text())["patch_types"]
    else:
        if mesher != "vmtk":
            AED._write_polymesh(ws, {n: ROLE_REQUIRED_FOAM_TYPE.get(r, "patch") for n, r in written.items()}, empty=set())
        roles = roles_of(ws, mesher, written, patches, internal=internal)
    assert set(roles) == set(written) and {p["name"]: p["type"] for p in patches}.items() <= roles.items()
    assert check_contract(patches, list(written), roles) == (True, "")
    if not internal:
        kinds = sorted(kind_of(n, r) for n, r in roles.items())
        assert kinds.count("wall") == 1 and "farfield" in roles.values(), roles
        assert not {"inlet", "outlet"} & set(roles.values())


def test_the_box_with_its_own_inlet_and_outlet_adds_its_names_beside_the_ground(tmp_path):
    from meshpipeline.engineer.routes.hexcore import _with_ground
    patches = _card("bodyfit", grounded=True)
    _workspace(tmp_path / "c", patches, internal=False, two_d=False)
    state = _with_ground({"intake_patches": patches, "up_axis": "+z"}, None, {"op": "domain", "split_box": True})
    _hexcore(tmp_path / "c", state["intake_patches"], False)
    problems, case = case_contract.check(tmp_path / "c", "bodyfit")
    assert problems == [] and {"inlet", "outlet", "sides", "top", "ground"} < set(case.patches)
    AED._write_polymesh(tmp_path / "c", {n: ROLE_REQUIRED_FOAM_TYPE.get(r, "patch") for n, r in case.patches.items()},
                        empty=set())
    roles = roles_of(tmp_path / "c", "bodyfit", case.patches, patches, internal=False)
    assert (roles["inlet"], roles["outlet"], roles["sides"], roles["top"]) == ("inlet", "outlet", "farfield", "farfield")
    assert check_contract(patches, list(roles), roles) == (True, "")


def test_what_the_card_does_name_is_still_the_whole_list_of_its_kind():
    walls = [{"name": "left", "type": "wall"}, {"name": "right", "type": "wall"}, {"name": "ground", "type": "wall"}]
    built = {"left": "wall", "right": "wall", "ground": "wall", "farfield": "patch"}
    case = SimpleNamespace(patches=built, kind="openfoam", undeclared_ok_roles=(), engine_owned=frozenset())
    assert case_contract.compare(walls, case) == []
    case.patches = {**built, "body": "wall"}
    assert case_contract.compare(walls, case) == ["the case writes 'body', which no approved patch names"]
    case.patches = {n: t for n, t in built.items() if n != "right"}
    assert ["'right'" in p and "not written" in p for p in case_contract.compare(walls, case)] == [True]
    ports = _card("bodyfit", flow="internal", openings=PORTS)
    ok = {p["name"]: p["type"] for p in ports}
    assert check_contract(ports, list(ok), ok) == (True, "")
    assert not check_contract(ports, [*ok, "leak"], {**ok, "leak": "outlet"})[0]
    assert not check_contract(ports, [*ok, "shell"], {**ok, "shell": "wall"})[0]


@pytest.mark.parametrize("mesher", [m for m in ROUND if not get_spec(m).supports_ground_plane])
def test_a_mesher_that_lays_no_ground_starts_nothing_and_says_the_way_on(mesher):
    with pytest.raises(ValueError, match="cannot stand the part on a ground. Set On the ground to No, or choose hex core"):
        _card(mesher, grounded=True)
    assert _card(mesher, grounded=False) == []


@pytest.mark.parametrize("mesher", ROUND)
def test_the_card_holds_proceed_while_its_mesher_cannot_lay_the_ground_it_has_on(mesher):
    """Prod, 24 Dec: the part check guessed the part stands on the ground, Opus planned cfMesh, the card said Proceed
    was ready and every press answered 409. What the card lacks is what the press refuses, in the same words."""
    form = {"settings": [{"key": "mesher", "value": mesher}]}
    part = {"analysis": PLAN.OF_FLOW["external"], "stage": {**STAGE, "grounded": True}}
    due, row = CARD.lacks(form, part)
    if get_spec(mesher).supports_ground_plane:
        assert (due, row) == ("", "")
        return
    with pytest.raises(ValueError) as refused:
        CARD.run_of(form, part)
    assert (due, row) == (f"{refused.value}. Proceed opens then.", CARD.GROUND)
    # (the way on the card says: the ground set to No opens Proceed)
    assert CARD.lacks({"settings": [*form["settings"], {"key": "ground", "value": False}]}, part) == ("", "")


def _by_opus(mesher: str, up: str, on: bool = True) -> dict:
    """The card's form with the ground as Opus's own command set it, from the user's words."""
    from meshpipeline.application import card_form as CF
    return CF.plan_form({"engine": mesher, "engine_as_asked": True, "said": ["x"], "looks": [], "next_control": 9, "controls": [
        {"id": "C0", "op": "size", "where": ["all"], "size_mm": 4.0}, {"id": "C1", "op": "ground", "up": up, "on": on}]},
        purpose="cfd", flow="external")


@pytest.mark.parametrize("up", ["+z", "+y", "-y"])
@pytest.mark.parametrize("mesher", ROUND)
def test_a_ground_opus_set_from_the_words_is_on_the_card_of_every_mesher_and_in_its_run(mesher, up):
    """22 Dec: on a Snappy or cfMesh card the row turned to "No" and the part was meshed in free air."""
    stage = {k: v for k, v in STAGE.items() if k != "up_axis"}
    form = _by_opus(mesher, up)
    assert [r["value"] for r in form["settings"] if r["key"] == "ground"] == [True]
    assert not [r for r in CARD.default_rows(form, stage) if r["key"] == "ground"] and "ground" not in (form["left_out"] or "")
    part = {"analysis": PLAN.OF_FLOW["external"], "stage": stage}
    if get_spec(mesher).supports_ground_plane:
        run = CARD.run_of(form, part)
        assert run["patches"] == [{"name": "ground", "type": "wall"}] and run["record"]["up_axis"] == up
    else:
        with pytest.raises(ValueError, match="cannot stand the part on a ground"):
            CARD.run_of(form, part)
    free = CARD.run_of(_by_opus(mesher, up, on=False), part)
    assert free["patches"] == []


def test_every_flow_mesher_of_the_card_is_in_this_test():
    assert {(m, "inside" if flow == settable.INTERNAL else "free air") for m, flow in settable.MESHERS if flow} <= {
        (m, f) for m, f, _r in CASES}
    assert {f for _m, f, _r in CASES} >= {"on the ground", "half", "half on the ground", "2D", "inside"}
