# Responsibility: The build graph's step detail and views (application/build_graph_detail; UI brief item 4, Areen's
#   feedback points 3 and 4): each step's panel payload from the real records, a far-field box and boundary layers as
#   steps of their own, and the rule that no mesh view is served while the build runs.
from __future__ import annotations

import copy
import json

from tests.unit.workspace import build_graph_records as R

from meshpipeline.application import build_graph as BG
from meshpipeline.application import build_graph_detail as D


def _by(g: dict) -> dict:
    return {n["id"]: n for n in g["nodes"]}


def test_the_faces_meshed_as_one_stand_with_their_command_at_the_surface_step():
    note = "0 tiny face(s) meshed with a neighbour; no face merged: the narrowest face, F1, is 0.6 mm wide"
    row = {"controls": [{"id": "C1", "op": "size", "size_mm": 5.0}, {"id": "C2", "op": "small_features", "merge": True}],
           "applied": [{"id": "C1", "op": "size", "done": True, "note": "5 mm"}, {"id": "C2", "op": "small_features", "done": False, "note": note}]}
    size, merge = D._surface(row, {})["asked"]
    assert merge["did"] == note and "did" not in size


def _mended(done: bool = True) -> dict:
    """The same build, of a user who asked for the repair before it: the CAD's check is a step of it."""
    return BG.graph_of(R.build_row("passed" if done else "building"), trace=R.trace(done), events=R.events(done), check=R.CHECK,
                       repair=R.REPAIR_ON, outputs=R.OUTPUTS if done else None, now=R.NOW, views=R.VIEWS)


def test_every_step_carries_its_own_detail_from_the_records():
    by = _by(_mended())
    cad = by["cad"]["detail"]
    assert cad["file"] == "bracket_v4.step" and cad["counts"] == {"bodies": 1, "faces": 48, "edges": 126}
    assert cad["units"] == {"unit_to_mm": 1.0, "scale_to_m": 0.001, "assumed": False}
    assert cad["format"] == "step" and cad["schema"].startswith("AUTOMOTIVE_DESIGN") and cad["bytes"] == 2400000
    # each finding with where it is on the part, in the check's units; one with no place has none
    f = by["check"]["detail"]["findings"]
    assert f[0] == {"code": "open_edges", "severity": "error", "message": "2 edges are open", "count": 2,
                    "places": [{"at": [12.0, 4.0, 30.0]}]}
    assert "places" not in f[1] and by["check"]["detail"]["units"] == "mm"
    # sizes asked per face group (with Opus's note) and measured per part
    surf = by["surface"]["detail"]
    assert [a["id"] for a in surf["asked"]] == ["C1", "C7"] and surf["asked"][1]["note"] == "finer on the holes' rims"
    assert surf["measured_by_part"]["P1"]["median"] == 2.7 and surf["triangles"] == 51230
    assert not any("did" in a for a in surf["asked"])
    # the mesher chosen, and why as Opus recorded it
    vol = by["volume"]["detail"]
    assert vol["mesher"]["version"] == "4.15.2" and vol["threads"] == 16 and vol["mesh_seconds"] == 289.4
    assert vol["chosen"]["speed_mesher"] == "delaunay"
    chose = next(c for c in vol["chosen"]["commands"] if c["op"] == "volume_mesher")
    assert chose["algorithm"] == "delaunay" and chose["note"].startswith("Delaunay fills")
    assert chose["sources"] == [{"field": "algorithm", "from": "derived",
                                 "quote": "one solid, 48 faces, about 400k elements"}]
    assert [s["key"] for s in vol["steps"]] == ["volume", "optimising", "curving", "writing"]
    # the quality of the mesh handed over; while its fix was still at work, the first mesh's
    assert by["quality"]["detail"]["under_floor"] == 0
    q = _by(_mended(done=False))["quality"]["detail"]
    assert q["under_floor"] == 37 and q["worst_elements"][0]["at_mm"] == [41.2, 8.0, 12.5]
    # each review round where it came: what Opus saw, what it decided, what the next build changed, numbers before and after
    rounds = by["review"]["detail"]["rounds"] + by["review:last"]["detail"]["rounds"]
    assert [(r["build"], r["name"]) for r in rounds] == [("b1", "First mesh"), ("b2", "Fix 1")]
    r1 = rounds[0]
    assert r1["saw"]["summary"].startswith("Holes are right") and r1["decided"]["action"] == "rebuild"
    # (each check with what it is held to beside what was built, both with their unit)
    assert {x["says"]: (x.get("bar"), x.get("built")) for x in r1["saw"]["lines"]}["every element's scaled Jacobian at least 0.1"] == ("limit 0.1", "0.04")
    # (a changed setting says what it was and on how many faces)
    assert r1["changed"] == [{"key": "size", "id": "C7", "value": {"size_mm": 0.6, "where": {"faces": ["F12", "F13"]}},
                              "was": {"size_mm": 0.8}, "faces": 2, "note": "finer on the holes' rims"},
                             {"key": "optimise", "id": "C5", "value": {"method": "netgen"},
                              "note": "lift the slivers at the rib"}]
    assert r1["before"]["under_floor"] == 37 and r1["after"]["under_floor"] == 0 and r1["after_build"] == "b2"
    assert "after" not in rounds[1] and rounds[1]["decided"]["action"] == "deliver"
    assert by["fix:b2"]["detail"]["round"] == r1
    # the files with their sizes and links, and the formats asked
    ex = by["export"]["detail"]
    assert [f["bytes"] for f in ex["files"]] == [41200000, 38900000, 210000]
    assert ex["files"][0]["name"] == "mesh.inp"
    assert all(f["url"].startswith("https://") for f in ex["files"]) and ex["formats"] == ["inp", "bdf"]
    for n in by.values():
        assert set(n.get("detail") or {}) <= set(D.DETAIL_KEYS[n["kind"]]), n["id"]


def test_what_no_record_holds_is_left_out():
    t = R.trace()
    for b in t["builds"]:
        b.pop("numbers")
        b.pop("tool")
    g = BG.graph_of(R.build_row(), trace=t, events=R.events(), check=R.CHECK, repair=R.REPAIR_OFF)
    vol = _by(g)["volume"]["detail"]
    assert "mesher" not in vol and "nodes" not in vol and vol["elements"] == 412377
    assert "before" not in _by(g)["review"]["detail"]["rounds"][0]


def test_a_repair_that_ran_says_each_problem_and_where_it_was():
    repair = {"choice": "auto", "ran": True, "engine": "v5", "outcome": "repaired", "max_change_mm": 0.4,
              "problems": [{"id": "p1", "type": "open_edges", "type_text": "Open edges", "status": "fixed",
                            "reason_text": "Closed", "change_mm": 0.4, "over_allowed": False,
                            "location": {"faces": ["12", "13"], "bodies": [], "points": [[1.0, 2.0, 3.0]]}}],
              "changes": ["Closed a 0.4 mm gap between two faces"]}
    g = BG.graph_of(R.build_row(), trace=R.trace(), events=R.events(), check=R.CHECK, repair=repair)
    d = _by(g)["repair"]["detail"]
    assert d["ran"] is True and d["engine"] == "v5" and d["changes"] == ["Closed a 0.4 mm gap between two faces"]
    assert d["problems"] == [{"id": "p1", "type": "open_edges", "says": "Open edges", "status": "fixed",
                              "why": "Closed", "change_mm": 0.4,
                              "location": {"faces": ["12", "13"], "points": [[1.0, 2.0, 3.0]]}}]


def test_each_step_has_the_stored_view_of_the_part_as_it_was_there():
    by = _by(_mended())
    assert by["cad"]["views"] == [{"kind": "cad_skin", "url": R.VIEWS["cad_skin"]}]
    assert by["check"]["views"] == [{"kind": "findings", "url": R.VIEWS["findings"]}]
    # the stored mesh is the delivered build's: its views are the delivered fix round's, not the first build's
    assert [v["kind"] for v in by["fix:b2"]["views"]][:3] == ["surface_mesh", "section", "quality_colours"]
    # ...and the steps', which speak of that mesh too; Opus's review of the first one shows that one's quality
    assert [v["url"] for v in by["surface"]["views"]] == [R.VIEWS["surface_mesh"], R.VIEWS["round_surface@b2"]]
    assert [v["url"] for v in by["volume"]["views"]] == [R.VIEWS["section"], R.VIEWS["volume_cut@b2"]]
    assert [v["url"] for v in by["quality"]["views"]] == [R.VIEWS["quality_colours"], R.VIEWS["round_quality@b2"]]
    assert by["review"]["views"] == [{"kind": "round_quality", "url": R.VIEWS["round_quality@b1"]}]
    assert by["review:last"]["views"] == [{"kind": "round_quality", "url": R.VIEWS["round_quality@b2"]}]
    live = _by(_mended(done=False))
    assert live["surface"]["views"] == [{"kind": "round_surface", "url": R.VIEWS["round_surface@b1"]}]
    assert [v["kind"] for v in by["fix:b2"]["views"]][3:] == ["round_quality", "volume_cut", "round_surface"]
    assert all(v["url"].endswith(("b2/surface", "b2/volume_cut")) for v in by["fix:b2"]["views"][3:])
    assert "views" not in by["repair"] and "views" not in by["export"]


def test_while_the_build_runs_only_finished_steps_have_a_view():
    g = _mended(done=False)
    seen = {n["id"]: n["status"] for n in g["nodes"] if n.get("views")}
    assert {"cad", "check", "surface"} <= set(seen) and set(seen.values()) == {"done"}, seen
    # the delivered mesh's own views come only with the delivery
    assert not {v["kind"] for n in g["nodes"] for v in n.get("views") or []} & set(D.MESH_VIEWS)


def test_a_flow_build_has_its_far_field_and_layers_as_steps_of_their_own():
    t = copy.deepcopy(R.trace())
    b = t["builds"][0]
    b["controls"] = [{"id": "C1", "op": "size", "size_mm": 4.0, "where": "everywhere"},
                     {"id": "C2", "op": "flow", "direction": "+x",
                      "sources": {"direction": {"from": "user", "quote": "air comes along x"}}},
                     {"id": "C3", "op": "domain", "upstream": 3, "downstream": 8, "unit": "lengths"},
                     {"id": "C4", "op": "layers", "count": 5, "first_mm": 0.02, "where": {"faces": ["F2"]}}]
    b["steps"] = [{"key": "surface", "start": R.at(46), "end": R.at(60)},
                  {"key": "background", "start": R.at(60), "end": R.at(70)},
                  {"key": "castellating", "start": R.at(70), "end": R.at(120)},
                  {"key": "snapping", "start": R.at(120), "end": R.at(180)},
                  {"key": "layers", "start": R.at(180), "end": R.at(240)},
                  {"key": "writing", "start": R.at(240), "end": R.at(255)}]
    b["numbers"]["layer_groups"] = [{"faces": ["F2"], "asked": 5, "cover": 0.93}]
    b["cfd"] = {"engine": "snappy", "patches": ["inlet", "outlet", "farfield", "wall"],
                "box_mm": [-360, -120, -90, 1080, 160, 120], "layer_coverage_pct": 94.1,
                "layer_shares": {"asked": 5, "every_pct": 91.2, "fewer_pct": 4.3, "none_pct": 4.5}}
    b["layers_built"] = 4.6
    t["builds"] = [b]
    t.pop("delivered")
    g = BG.graph_of(R.build_row(), trace=t, events=[], check=R.CHECK)
    by = _by(g)
    ids = [n["id"] for n in g["nodes"]]
    assert ids.index("surface") < ids.index("far_field") < ids.index("volume") < ids.index("layers")
    assert [s["key"] for s in by["far_field"]["steps"]] == ["background"]
    assert [s["key"] for s in by["volume"]["steps"]] == ["castellating", "snapping", "writing"]
    assert [s["key"] for s in by["layers"]["steps"]] == ["layers"] and by["layers"]["seconds"] == 60.0
    assert [a["op"] for a in by["far_field"]["detail"]["asked"]] == ["flow", "domain"]
    assert by["far_field"]["detail"]["asked"][0]["sources"][0]["quote"] == "air comes along x"
    assert by["layers"]["detail"]["found"] == [{"faces": ["F2"], "asked": 5, "cover": 0.93}]
    assert by["layers"]["detail"]["cover_pct"] == 94.1 and by["layers"]["detail"]["built"] == 4.6
    assert by["layers"]["detail"]["shares"]["none_pct"] == 4.5
    assert by["far_field"]["detail"]["box_mm"] == [-360, -120, -90, 1080, 160, 120]
    assert by["far_field"]["detail"]["patches"] == ["inlet", "outlet", "farfield", "wall"]
    wires = {(e["from"], e["to"]) for e in g["edges"]}
    assert {("far_field", "volume"), ("volume", "layers"), ("layers", "quality")} <= wires
    assert ("volume", "quality") not in wires
    json.dumps(g)


def test_while_layers_run_the_fill_is_done_and_the_layers_running():
    t = copy.deepcopy(R.trace(done=False))
    t["builds"] = []
    ev = [json.dumps({"ts": R.iso(s), "stage": "", **kw}) for s, kw in (
        (41, {"type": "meshing", "engine": "snappy"}), (46, {"type": "mesh_stage", "key": "surface"}),
        (70, {"type": "mesh_stage", "key": "castellating"}), (120, {"type": "mesh_stage", "key": "layers"}))]
    g = BG.graph_of(R.build_row("building"), trace=t, events=ev, check=R.CHECK)
    by = _by(g)
    assert by["volume"]["status"] == "done" and by["layers"]["status"] == "running"


def test_the_trace_keeps_a_flow_meshs_own_facts_from_its_facts_file(tmp_path):
    from meshpipeline.engineer import build_trace as BT
    f = tmp_path / "mesh_facts.json"
    f.write_text(json.dumps({"cfd": {"engine": "snappy", "patches": ["inlet", "wall"], "box_mm": [0, 0, 0, 1, 1, 1],
                                     "layer_coverage_pct": 94.1, "internal_only": 1},
                             "layers": {"all": 4.6, "F2": 4.6}}))
    row = BT._build("b1", {"ok": True, "facts_path": str(f)}, [], None)
    assert row["cfd"] == {"engine": "snappy", "patches": ["inlet", "wall"], "box_mm": [0, 0, 0, 1, 1, 1],
                          "layer_coverage_pct": 94.1}
    assert row["layers_built"] == 4.6
    assert "cfd" not in BT._build("b2", {"ok": True, "facts_path": str(tmp_path / "none.json")}, [], None)


def test_a_step_files_schema_is_read_from_its_header(tmp_path):
    from meshpipeline.application.geometry_check import file_schema
    p = tmp_path / "a.step"
    p.write_bytes(b"ISO-10303-21;\nHEADER;\nFILE_SCHEMA (('AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF'));\n")
    assert file_schema(p) == "AP242_MANAGED_MODEL_BASED_3D_ENGINEERING_MIM_LF"
    assert file_schema(tmp_path / "missing.step") is None
