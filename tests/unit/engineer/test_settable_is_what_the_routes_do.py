# Responsibility: Verify that the card's one table of what each mesher carries out (engineer/settable) is what the routes
#   do: every row, place and limit of the card is given to each route's OWN command code; one in the table changes what is
#   built and its row says done, one not in the table changes nothing or its row says it was not applied. And that a base
#   size and an element count are never both in force, on any mesher.
# Boundaries: the routes' command code on plain inputs; the hex core round a body is planned by its real planner on a
#   small wing, the FEA solid meshed by gmsh on a small plate. No flow mesh is made.
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("gmsh")

from tests.engine_workspaces import with_flow_set  # noqa: E402
from tests.unit.engineer import synthetic_parts as SP  # noqa: E402
from tests.unit.engineer.test_engineer_hexcore_external import _plan as hexcore_plan  # noqa: E402

from meshpipeline.application import card_form as CF  # noqa: E402
from meshpipeline.engineer import settable as ST  # noqa: E402
from meshpipeline.engineer.controls import one_size  # noqa: E402
from meshpipeline.engineer.routes import foam_cfd as F  # noqa: E402
from meshpipeline.engineer.routes import hexcore_internal as HI  # noqa: E402
from meshpipeline.engineer.routes.hexcore import flow_round  # noqa: E402

SCENE = {"parts": [{"id": "P1"}, {"id": "P2"}], "edges": [{"id": "E1"}],
         "faces": [{"id": "F1", "parts": ["P1"]}, {"id": "F2", "parts": ["P2"]}]}
AREA = 3.14159265 * 0.0375 ** 2                     # a 75 mm bore
REC = {"openings": {"inlet": {"area": AREA}, "outlet": {"area": AREA}}, "bbox_min": [0, 0, 0],
       "roles": {"inlet": "inlet", "outlet": "outlet"}, "bbox_max": [0.2, 0.2, 0.1]}
BODY = {"bbox_min": [0.0, 0.0, 0.0], "bbox_max": [0.1, 0.2, 0.05]}
ALL, FACE, BOX = ["all"], ["F1"], [{"box": [10, 10, 10, 60, 60, 60]}]
SIZE = {"op": "size", "where": ALL, "size_mm": 4.0}
LAYERS = {"op": "layers", "where": ALL, "count": 3}

#: a row of the card -> (what is there already, the command with it set)
ROWS = {
    "size.base": ([], SIZE),
    "growth": ([], {"op": "growth", "rate": 1.15}),
    "refinement": ([], {"op": "auto_refinement", "on": False, "where": ALL}),
    "refinement.points_per_circle": ([], {"op": "auto_refinement", "on": True, "where": ALL, "points_per_circle": 60}),
    "refinement.through_thickness": ([], {"op": "auto_refinement", "on": True, "where": ALL,
                                          "elements_through_thickness": 4}),
    "layers.count": ([], {"op": "layers", "where": ALL, "count": 9}),
    "layers.first": ([LAYERS], {**LAYERS, "first_mm": 0.07}),
    "layers.growth": ([LAYERS], {**LAYERS, "growth": 1.37}),
    "layers.total": ([LAYERS], {**LAYERS, "total_mm": 0.9}),
    "flow.direction": ([], {"op": "flow", "direction": "+y"}),
    "ground": ([], {"op": "ground", "up": "+z", "on": True}),
    **{f"domain.{side}": ([], {"op": "domain", "unit": "lengths", side: 4.0})
       for side in ("upstream", "downstream", "sides", "top")},
    "elements.kind": ([], {"op": "elements", "kind": "hexahedra"}),
}
LIMIT = {"max_non_ortho": 55.0, "max_skewness": 2.5, "max_aspect_ratio": 40.0, "min_quality": 0.3, "max_growth": 1.12}
COUNT = {"op": "count_target", "elements": 700_000}


def _bodyfit_round(controls, tmp, monkeypatch):
    return hexcore_plan(tmp, controls)


def _bodyfit_through(controls, tmp, monkeypatch):
    applied: list = []
    monkeypatch.setattr(HI, "_on_faces", lambda faces, npz, size_m: {"points": [[0.0, 0.0, 0.0]], "m": size_m, "hold_m": 0.0})
    return HI.commands(controls, SCENE, tmp / "none.npz", applied), {r["id"]: r for r in applied}


def _foam_round(cls):
    def run(controls, tmp, monkeypatch):
        import meshpipeline.cad.analysis as A
        monkeypatch.setattr(A, "recommend_refinement", lambda analysis, max_cells=0: {"base_cell": 0.064, "afford_level": 2})
        applied, notes = [], []
        route = cls.__new__(cls)
        flow_round(tmp, {}, controls)                    # (the case's one record of the flow, which the box is laid from)
        record = json.loads((tmp / "far_field_request.json").read_text())
        box = F.far_box(BODY, controls, record, applied, up=record["up_axis"])
        got = route.strategy(controls, SCENE, BODY, applied, notes)
        ground = route.ground(controls, [], None, applied)
        route._last_rows(controls, applied)
        return {"box": box, "strategy": got, "ground": ground, "record": record}, {r["id"]: r for r in applied}
    return run


def _foam_through(cls):
    def run(controls, tmp, monkeypatch):
        import meshpipeline.cad.analysis as A
        monkeypatch.setattr(A, "recommend_refinement", lambda analysis, max_cells=0: {"base_cell": 0.064, "afford_level": 2})
        applied: list = []
        route = cls.__new__(cls)
        got = route.inside_strategy(controls, SCENE, REC, applied, [])
        route._last_rows(controls, applied)
        return got, {r["id"]: r for r in applied}
    return run


def _netgen(controls, tmp, monkeypatch):
    from meshpipeline.engineer.routes.gmsh_cfd import unused_rows
    from meshpipeline.engineer.routes.netgen_cfd import NetgenCfd
    applied: list = []
    got = NetgenCfd.__new__(NetgenCfd).inputs(controls, SCENE, applied, [])
    unused_rows(controls, applied)
    return got, {r["id"]: r for r in applied}


def _vmtk(controls, tmp, monkeypatch):
    from meshpipeline.engineer.routes.gmsh_cfd import unused_rows
    from meshpipeline.engineer.routes.vmtk_cfd import VmtkCfd
    (tmp / "vmtk_staging.json").write_text(json.dumps({"radius_m": {"min": 0.005, "median": 0.01, "max": 0.02}}))
    applied: list = []
    got = VmtkCfd.__new__(VmtkCfd).spec(tmp, controls, SCENE, applied, [])
    unused_rows(controls, applied)
    return got, {r["id"]: r for r in applied}


RUN = {("bodyfit", "external"): _bodyfit_round, ("bodyfit", "internal"): _bodyfit_through,
       ("snappy", "external"): _foam_round(F.SnappyCfd), ("snappy", "internal"): _foam_through(F.SnappyInside),
       ("cfmesh", "external"): _foam_round(F.CfMeshCfd), ("cfmesh", "internal"): _foam_through(F.CfMeshInside),
       ("netgen", "internal"): _netgen, ("vmtk", "internal"): _vmtk}
FLOWS = sorted(RUN)


@pytest.fixture
def act(tmp_path, monkeypatch):
    """`act(mesher, before, command)`: whether the command's row says done, and whether what is built changed."""
    def words_out(x):
        # (what is built, without the words said of it)
        if isinstance(x, dict):
            return {k: words_out(v) for k, v in x.items() if k not in ("id", "_limits_id", "wall_why", "layer_words",
                                                                       "layers_typed", "ground_words", "words")}
        return [words_out(v) for v in x] if isinstance(x, list | tuple) else x

    def run(mesher, before, command):
        before = [{"id": f"B{i}", **c} for i, c in enumerate(before)]
        # (a layer command replaces the one before it, as the card's does)
        after = [*(c for c in before if (c["op"], c.get("where")) != (command["op"], command.get("where"))),
                 {"id": "X", **command}]
        if mesher[1] == "external":
            before, after = with_flow_set(before), with_flow_set(after)
        was, _rows = RUN[mesher](before, tmp_path, monkeypatch)
        now, rows = RUN[mesher](after, tmp_path, monkeypatch)
        return bool(rows["X"]["done"]), words_out(was) != words_out(now), rows["X"]["note"]
    return run


def test_every_mesher_the_card_offers_has_its_row_of_the_table():
    from meshpipeline.engineer import catalog as CAT
    assert set(FLOWS) | {("gmsh", "")} == set(ST.MESHERS)
    assert {e for e, _f in ST.MESHERS} == set(CAT.ENGINES)           # (thin sheet and 2D are settings, no mesher)
    # a row the table can name is a row of the card
    for mesher in ST.MESHERS:
        table = ST.of(*mesher)
        assert {r for r in table.rows if "@" not in r} <= set(CF.SETTINGS), mesher
        assert set(table.limits) <= set(CF.LIMITS), mesher


@pytest.mark.parametrize("mesher", FLOWS, ids="-".join)
def test_a_row_is_on_the_card_when_and_only_when_the_route_builds_it(act, mesher):
    table, wrong = ST.of(*mesher), []
    for key, (before, command) in ROWS.items():
        done, changed, note = act(mesher, before, command)
        # (a command with more than the row in it - layers - is done whatever becomes of the one field)
        used = changed and done
        if used != (key in table.rows):
            wrong.append((key, f"on the card: {key in table.rows}", f"changed {changed}, done {done}", note))
    assert not wrong, wrong


#: a line of the card (application/card_details) -> (what is there already, the command with it set)
RAMP = {"op": "graded_size", "from": ["all"], "near_mm": 1.5, "far_mm": 6.0, "over_mm": 30.0}
LINES = {
    "graded_size": ([], RAMP), "expression_size": ([SIZE], {"op": "expression_size", "expression": "0.5 + 0.02*x"}),
    "small_features": ([], {"op": "small_features", "merge": True}), "structured": ([], {"op": "structured", "faces": ["F1"]}),
    "group": ([], {"op": "group", "name": "grip", "faces": ["F1"]}), "joints": ([], {"op": "joints", "how": "contact"}),
    "mesh_faces_as_one": ([], {"op": "mesh_faces_as_one", "faces": ["F1", "F2"]}),
    "optimise": ([], {"op": "optimise", "method": "netgen"}), "elements.folded": ([], {"op": "elements", "kind": "tetrahedra", "folded": "stop"}), "layers.builder": ([LAYERS], {**LAYERS, "builder": "cell_by_cell"}),
    "auto_refinement.what": ([], {"op": "auto_refinement", "on": False, "where": ALL, "what": ["curvature"]}),
    "domain.far_cell_mm": ([], {"op": "domain", "unit": "lengths", "far_cell_mm": 9.0}),
    "domain.wake_cell_mm": ([], {"op": "domain", "unit": "lengths", "wake_cell_mm": 9.0}),
    # (its own inlet and outlet: made when the body stands on a ground)
    "domain.split_box": ([{"op": "ground", "up": "+z", "on": True}], {"op": "domain", "unit": "lengths", "split_box": True})}


def test_every_line_of_the_card_is_held_against_the_routes():
    """A command or field a tool gets later has a line on the card at once: it is held here too."""
    from meshpipeline.application import card_details as CD
    from meshpipeline.engineer.tools import COMMAND_TOOLS
    lines = {op if not CD._own_rows(op) else f"{op}.{f}" for op in COMMAND_TOOLS if op not in CD.ELSEWHERE for f in CD.fields(op) or [""]
             if f or not CD._own_rows(op)}
    assert lines == set(LINES) and all(ST.of(*m).details <= lines for m in ST.MESHERS), lines ^ set(LINES)


@pytest.mark.parametrize("mesher", FLOWS, ids="-".join)
def test_a_line_is_on_the_card_when_and_only_when_the_route_builds_it(act, mesher):
    table, wrong = ST.of(*mesher), []
    for key, (before, command) in LINES.items():
        done, changed, note = act(mesher, before, command)
        # (a command with another field in it is done whatever becomes of this one; the switched refinement says its places)
        used = changed and (done or "." in key)
        if used != (key in table.details):
            wrong.append((key, f"on the card: {key in table.details}", f"changed {changed}, done {done}", note))
    assert not wrong, wrong


@pytest.mark.parametrize("mesher", FLOWS, ids="-".join)
def test_a_size_and_layers_go_only_where_the_route_takes_them(act, mesher):
    table, wrong = ST.of(*mesher), []
    for op, command in (("size", SIZE), ("layers", {**LAYERS, "count": 9})):
        for kind, where in ((ST.FACES, FACE), (ST.REGION, BOX)):
            done, changed, note = act(mesher, [], {**command, "where": where})
            # (laid on the whole wall instead: built, and its row says it is not where it was asked)
            built = changed and (done or op in table.whole)
            if built != table.takes_place(op, kind):
                wrong.append((op, kind, done, changed, note))
            if op in table.whole and kind == ST.FACES:
                # (laid on the whole wall: the card says so, not the face)
                assert "whole" in note, (mesher, op, note)
    assert not wrong, wrong


@pytest.mark.parametrize("mesher", FLOWS, ids="-".join)
def test_a_limit_and_a_count_are_offered_when_and_only_when_the_route_keeps_them(act, mesher):
    table, wrong = ST.of(*mesher), []
    for metric, value in LIMIT.items():
        done, changed, note = act(mesher, [], {"op": "quality_limits", metric: value})
        # (the hex core holds the built mesh against every limit it is given, but has none for the shape value)
        keeps = done and changed and "no threshold of its own" not in note
        if mesher[0] == "bodyfit" and metric == "min_quality":
            keeps = False                                   # (test below: _limits_built leaves it out)
        if keeps != (metric in table.limits):
            wrong.append((metric, done, changed, note))
    done, changed, note = act(mesher, [], COUNT)
    if (done and changed) != table.count:
        wrong.append(("elements", done, changed, note))
    assert not wrong, wrong


def test_the_hex_core_holds_the_built_mesh_against_its_limits_and_not_against_a_shape_value(tmp_path):
    from meshpipeline.engineer.routes import hexcore as HC
    (tmp_path / "log.checkMesh").write_text("    Max aspect ratio = 90 OK.\n")
    row = {"id": "q", "op": "quality_limits", "done": True, "note": ""}
    out = HC._limits_built(tmp_path, {"_limits": dict(LIMIT), "_limits_id": "q"},
                           {"max_non_ortho": 60.0, "max_skewness": 2.0}, [row])
    assert {k: v["met"] for k, v in out.items()} == {"max_non_ortho": False, "max_skewness": True,
                                                     "max_aspect_ratio": False}
    assert set(out) | {"max_growth"} == set(ST.of("bodyfit", "external").limits) and not row["done"]


def test_snappy_takes_a_skewness_only_up_to_its_strict_checks(act):
    most = ST.of("snappy", "external").limits["max_skewness"]["max"]
    assert act(("snappy", "external"), [], {"op": "quality_limits", "max_skewness": most})[0]
    assert not act(("snappy", "external"), [], {"op": "quality_limits", "max_skewness": most + 0.1})[0]


@pytest.mark.parametrize(("mesher", "wins"), [(m, ST.of(*m).stack) for m in FLOWS
                                              if {"layers.first", "layers.total"} <= ST.of(*m).rows
                                              # (these two hand both to their planners: bodyfit/internal and netgen/plan
                                              # take the first layer when it is given)
                                              and m not in (("bodyfit", "internal"), ("netgen", "internal"))],
                         ids=lambda x: "-".join(x) if isinstance(x, tuple) else x)
def test_of_a_first_layer_and_a_total_height_the_card_shows_the_one_built(act, mesher, wins):
    both = {**LAYERS, "growth": 1.2, "first_mm": 0.07, "total_mm": 0.9}
    lone = {k: v for k, v in both.items() if k != ("total_mm" if wins == "layers.first" else "first_mm")}
    assert not act(mesher, [lone], both)[1]


# ---------------------------------------------------------------------------------- a real case for cfMesh's count
def test_a_count_on_cfmesh_round_a_body_sizes_its_wall(tmp_path, monkeypatch):
    from meshpipeline.engines import runtime as RT
    asked = []
    monkeypatch.setattr(RT, "get_engine", lambda name: SimpleNamespace(
        configure_mesh=lambda case, **kw: asked.append(kw) or {"success": True}))
    import meshpipeline.cad.analysis as A
    monkeypatch.setattr(A, "analyze_surface", lambda s: BODY)
    route = F.CfMeshCfd.__new__(F.CfMeshCfd)
    route.state, route._cad, route.k = {}, "", 1.0
    monkeypatch.setattr(route, "_stage", lambda case, job: flow_round(case, {}, with_flow_set([])), raising=False)
    monkeypatch.setattr(route, "_surface", lambda *a: None, raising=False)
    (tmp_path / "scene.json").write_text(json.dumps(SCENE))
    job = {"scene": str(tmp_path / "scene.json")}
    for controls in ([], [{"id": "n", **COUNT}]):
        route._configure(tmp_path, tmp_path, job, with_flow_set(controls), [], [])
    from meshpipeline.settings import policy
    assert [kw["cell_budget"] for kw in asked] == [int(policy.CELL_HARD_LIMIT), 700_000]
    assert "_cells" not in asked[1]["strategy"]
    # the wall cell the budget buys (engines/cfmesh: no size given), so a count is a size
    from meshpipeline.engines.cfmesh.cfmesh_runner import external_wall_cell
    assert external_wall_cell(1.0, 700_000, 3, 10.0) > 2.0 * external_wall_cell(1.0, 8_000_000, 3, 10.0)


# --------------------------------------------------------------------------------------------- the FEA solid
@pytest.fixture(scope="module")
def plate(tmp_path_factory):
    """`plate(controls)`: a small plate with holes meshed by the FEA route: (its facts' numbers, its rows)."""
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    tmp = tmp_path_factory.mktemp("plate")
    route = GmshFea(SP.plate_with_holes(tmp), 1.0)
    run = tmp / "run"
    route.scene(run)
    made: dict = {}

    def build(controls):
        key = json.dumps(controls, sort_keys=True)
        if key not in made:
            r = route.build(run, f"b{len(made) + 1}", [{"id": f"C{i}", **c} for i, c in enumerate(controls)])
            assert r.ok, r.error
            facts = json.loads(open(r.facts_path).read())
            made[key] = ({k: facts.get(k) for k in ("elements", "order", "kinds")}, {a["id"]: a for a in r.applied})
        return made[key]
    return build


def test_an_fea_solid_builds_every_row_the_card_shows_for_it(plate):
    base = {"op": "size", "where": ALL, "size_mm": 2.0}
    rows = {
        "size.base": base, "size.local": {"op": "size", "where": ["F1"], "size_mm": 0.7},
        "growth": {"op": "growth", "rate": 1.08},
        "refinement.points_per_circle": {"op": "auto_refinement", "on": True, "where": ALL, "points_per_circle": 48},
        "refinement.through_thickness": {"op": "auto_refinement", "on": True, "where": ALL,
                                         "elements_through_thickness": 5},
        "refinement": {"op": "auto_refinement", "on": False, "where": ALL},
        "elements.order": {"op": "elements", "kind": "tetrahedra", "order": 1},
    }
    plain, _none = plate([])
    for key, command in rows.items():
        # (growth shows between two sizes)
        before = [{"op": "size", "where": ["F1"], "size_mm": 0.7}] if key == "growth" else []
        was = plate(before)[0] if before else plain
        now, said = plate([*before, command])
        # (gmsh's own count drifts a little from run to run: a row's change is more than that)
        moved = abs(now["elements"] / was["elements"] - 1.0)
        assert said[f"C{len(before)}"]["done"] and (now["order"] != was["order"] or moved > 0.05), (key, was, now, said)
    # and every line of it is carried out: none is a kind the route says it has no setting for
    # (joints need two parts, and one surface of two faces two that run on from each other: tests/unit/engineer/
    # test_engineer_joints.py and test_engineer_fea_tools.py build those)
    named = {"graded_size": {**RAMP, "from": ["F1"]}, "joints": None, "mesh_faces_as_one": None}
    for key in sorted(ST.of("gmsh").details):
        command = named.get(key, LINES[key][1])
        if command:
            _facts, said = plate([base, command])
            assert "has no setting" not in said["C1"]["note"] and said["C1"]["op"] == key.split(".")[0], said["C1"]
    count = plate([{"op": "count_target", "elements": 60_000}])
    assert count[1]["C0"]["done"] and abs(count[0]["elements"] / 60_000 - 1.0) < 0.5, count
    table = ST.of("gmsh")
    # (what it is meshed as: test_mesh_as, test_plane_2d)
    assert set(rows) | {"mesher", "volume_mesher", "elements.kind", "mesh_as", "mesh_as.thickness"} == {r for r in table.rows if "@" not in r}
    from meshpipeline.engineer.routes.gmsh_fea import _limits
    for metric in LIMIT:
        applied: list = []
        _limits([{"id": "q", "op": "quality_limits", metric: LIMIT[metric]}],
                {"shape": {"max_aspect": 2.0}, "quality": {"min": 0.5}, "growth": {"max": 1.1}}, applied)
        assert bool(applied[0]["measured"]) == (metric in table.limits), metric


#: the rows an FEA part has beside ROWS -> the command with it set
FEA_ROWS = {**{k: c for k, (_b, c) in ROWS.items() if k in ("size.base", "growth", "refinement", "refinement.points_per_circle",
                                                            "refinement.through_thickness")},
            "size.local": {"op": "size", "where": ["F1"], "size_mm": 0.7},
            "elements.kind": {"op": "elements", "kind": "triangles"}}
FEA_LINES = {**{k: c for k, (_b, c) in LINES.items() if "." not in k}, "graded_size": {**RAMP, "from": ["F1"]}}


def _held_against(table, act):
    """What of the card is wrong: `act(command)` -> (its row says done, what is built changed)."""
    wrong = [(k, k in on, *act(c)) for asked, on in ((FEA_ROWS, table.rows), (FEA_LINES, table.details), (
        {m: {"op": "quality_limits", m: v} for m, v in LIMIT.items()}, table.limits)) for k, c in asked.items()]
    return [w for w in wrong if w[1] != (w[2] and w[3])]


def test_a_thin_sheet_builds_every_row_the_card_shows_for_it_and_no_other(tmp_path):
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    from meshpipeline.engineer.routes.sheet_fea import Plan
    scene = json.loads(GmshFea(SP.plate_with_holes(tmp_path), 1.0).scene(tmp_path / "run").read_text())
    sheet = {"id": "S", "op": "mesh_as", "where": ALL, "as": "thin_sheet"}

    def plan(*more):
        p = Plan([sheet, *more], scene, {"P1": "Part_1"}, {f["id"]: f["id"] for f in scene["faces"]})
        return json.dumps([p.inputs(), p.groups], default=str), p.rows.get("X", {"done": True})
    was, _none = plan()

    def act(command):
        now, row = plan({"id": "X", **command})
        return bool(row["done"]), now != was
    table = ST.meshed_as(ST.of("gmsh"), ["thin_sheet"])
    assert not (wrong := _held_against(table, act)), wrong
    assert {"mesh_as", "mesh_as.thickness", "mesh_as@faces"} <= table.rows and ST.meshed_as(ST.of("gmsh"), ["solid"]) == ST.of("gmsh")


def test_a_2d_model_builds_every_row_the_card_shows_for_it_and_no_other(tmp_path):
    from meshpipeline.engineer.routes.gmsh_fea import GmshFea
    route = GmshFea(SP.plate_with_holes(tmp_path), 1.0)
    run = tmp_path / "run"
    route.scene(run)
    flat = {"id": "S", "op": "mesh_as", "where": ALL, "as": "plane_stress"}

    def build(*more):
        r = route.build(run, f"b{len(list((run / 'builds').glob('*'))) + 1}", [flat, *more])
        assert r.ok, r.error
        kinds = json.loads(open(r.facts_path).read())["kinds"]
        named = [r.mesh_path and open(r.mesh_path.rsplit("/", 1)[0] + "/plane.json").read().count('"name"')]
        return (kinds, named), next((a for a in r.applied if a["id"] == "X"), {"done": True, "note": ""})
    was, _none = build({"id": "B", "op": "size", "where": ["F1"], "size_mm": 0.7})

    def act(command):
        before = [] if command.get("where") == ["F1"] else [{"id": "B", "op": "size", "where": ["F1"], "size_mm": 0.7}]
        if command["op"] == "auto_refinement":              # (off at the part's own size, gmsh folds a triangle at a hole: a stop)
            before.append({"id": "A", "op": "size", "where": ALL, "size_mm": 2.0})
        now, row = build(*before, {"id": "X", **command})
        if command["op"] == "quality_limits":               # (measured and said met or not: the mesh is as it was)
            return bool(row.get("measured")), True
        return bool(row["done"]), now != (was if before == [{"id": "B", "op": "size", "where": ["F1"], "size_mm": 0.7}] else build(*before)[0])
    table = ST.meshed_as(ST.of("gmsh"), ["plane_stress"])
    assert not (wrong := _held_against(table, act)), wrong


# ------------------------------------------------------------------------------------- one of a size and a count
_USER = {"from": "user", "quote": "x"}
_OPUS = {"from": "derived", "how": "the wall measured 40 mm across, 10 cells over it"}


def _size(src):
    return {**SIZE, "sources": {"size_mm": src}}


def _count(src):
    return {**COUNT, "sources": {"elements": src}}


@pytest.mark.parametrize(("controls", "left"), [
    ([_size(_OPUS), _count(_OPUS)], "size"), ([_count(_OPUS), _size(_OPUS)], "size"),
    ([_size(_USER), _count(_OPUS)], "size"), ([_count(_OPUS), _size(_USER)], "size"),
    ([_size(_OPUS), _count(_USER)], "count_target"), ([_count(_USER), _size(_OPUS)], "count_target"),
    ([_size(_USER), _count(_USER)], "count_target"), ([_count(_USER), _size(_USER)], "size")])
def test_the_base_size_wins_and_the_last_one_the_user_set_is_in_force(controls, left):
    face = {**_size(_USER), "where": ["F1"]}
    kept, gone = one_size([face, *controls])
    assert [c["op"] for c in kept] == ["size", left] and len(gone) == 1 and kept[0] is face


def test_a_record_never_holds_both_and_opus_is_told_which_went(tmp_path):
    from tests.unit.workspace.test_card_form import Record
    s = {"controls": [], "next_control": 1, "said": ["4 mm", "2 million cells"], "looks": [], "engine": "snappy"}
    rec = Record(s, "cfd")
    rec.t = {"warnings": []}
    user = {"from": "user", "quote": "4 mm"}
    assert rec._add({**SIZE, "sources": {"size_mm": user}})["set"]
    got = rec._add({**COUNT, "sources": {"elements": _OPUS}})
    assert "the base size of 4 mm is in force" in got["refused"][0] and [c["op"] for c in s["controls"]] == ["size"]
    got = rec._add({**COUNT, "sources": {"elements": {"from": "user", "quote": "2 million cells"}}})
    assert [c["op"] for c in s["controls"]] == ["count_target"] and "the base size of 4 mm is gone" in str(got["warnings"])
