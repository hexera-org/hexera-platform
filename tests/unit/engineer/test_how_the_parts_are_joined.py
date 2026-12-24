# Responsibility: How the parts of an assembly are joined is measured on the finished mesh and told: to Opus with the build and with the mesh it delivers, and to the user in the list under Opus's message, whatever Opus wrote (parts of a bolted joint came out glued and nobody said so).
# Boundaries: small boxes meshed for real; the session's Opus is recorded, its build, its delivery and the files are the product's own.
# Collaborates with: meshpipeline.engines.fea_joined, engines/fea_engineer_joints.py, engines/fea_engineer.py, engineer/session.py, application/pipeline_run.py.
from __future__ import annotations

import asyncio
import json
from pathlib import Path

import numpy as np
import pytest
from tests.unit.engineer.recorded import Recorded, checker_passes, decide, reply, session, user

from meshpipeline.engines import fea_engineer as FE
from meshpipeline.engines import fea_engineer_joints as J
from meshpipeline.engines import fea_joined as FJ

gmsh = pytest.importorskip("gmsh")

#: P1 and P2 touch on x = 10; P3 is 0.2 mm off P2; P4 stands on P1, clear of P2
BOXES = [(0, 0, 0, 10, 10, 10), (10, 0, 0, 10, 10, 10), (20.2, 0, 0, 10, 10, 10), (0, 0, 10, 8, 10, 10)]
NAMES = {"P1": "plate", "P2": "washer", "P3": "cover", "P4": "foot"}
SET = [{"id": "C1", "op": "joints", "how": "tie", "gap_mm": 0.5, "pairs": [["P2", "P3"]]},
       {"id": "C2", "op": "joints", "how": "contact", "pairs": [["P1", "P4"]], "sources": {"how": {"from": "user", "quote": "in contact"}}}]


def _boxes(path, boxes, *, mesh=True, hexes=False, one=True):
    """The boxes in millimetres, touching ones sharing their faces: meshed, or as a STEP file with each on its own."""
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("boxes")
        v = [(3, gmsh.model.occ.addBox(*b)) for b in boxes]
        if mesh and one:
            gmsh.model.occ.fragment(v[:1], v[1:])
        gmsh.model.occ.synchronize()
        if mesh:
            assert [t for _d, t in gmsh.model.getEntities(3)] == [t for _d, t in v]
            gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
            if hexes:
                for _d, c in gmsh.model.getEntities(1):
                    gmsh.model.mesh.setTransfiniteCurve(c, 4)
                for d, t in gmsh.model.getEntities(2) + gmsh.model.getEntities(3):
                    (gmsh.model.mesh.setTransfiniteSurface if d == 2 else gmsh.model.mesh.setTransfiniteVolume)(t)
                    if d == 2:
                        gmsh.model.mesh.setRecombine(2, t)
            gmsh.model.mesh.generate(3)
            gmsh.model.mesh.setOrder(1 if hexes else 2)
            gmsh.option.setNumber("Mesh.SaveAll", 1)
        gmsh.write(str(path))
    finally:
        gmsh.finalize()
    return path


def _deliver(tmp_path, boxes, controls, names=NAMES, **kw):
    tmp_path.mkdir(exist_ok=True)
    fig = FE.write_delivery(tmp_path, _boxes(tmp_path / "built_mm.msh", boxes, **kw), controls=controls, report="",
                            panel={"part_names": names})
    return fig["fea"]["assembly"], FE.joined_said(tmp_path)


def _by_pair(rows):
    return {"+".join(r["parts"]): r for r in rows}


def test_every_pair_is_told_as_the_mesh_joins_it_and_the_one_nobody_asked_for_first(tmp_path):
    asm, said = _deliver(tmp_path, BOXES, SET)
    got = _by_pair(asm["joined"])
    assert {k: r["joined"] for k, r in got.items()} == {"P1+P2": FJ.GLUED, "P2+P3": FJ.TIED, "P1+P4": FJ.CONTACT}
    assert {k: r["set_by"] for k, r in got.items()} == {"P1+P2": FJ.NOBODY, "P2+P3": FJ.OPUS, "P1+P4": FJ.USER}
    glued = asm["joined"][0]
    # the fact itself: where, on which face, how much of it
    assert glued["parts"] == ["P1", "P2"] and glued["names"] == ["plate", "washer"] and len(glued["faces"]) == 1
    assert glued["area_mm2"] == pytest.approx(100.0) and glued["shared_nodes"] > 9
    assert glued["at_mm"][0] == pytest.approx(10.0) and all(0 < v < 10 for v in glued["at_mm"][1:])
    assert got["P2+P3"]["gap_mm"] == pytest.approx(0.2) and got["P1+P4"]["at_mm"][2] == pytest.approx(10.0)
    # the user's list: a plain sentence each, the unasked one first
    assert said[0].startswith("The plate and the washer share their nodes around x 10,")
    assert said[0].endswith("(100 mm² of shared face): they act as one glued piece there. Nobody asked for this: it is what parts "
                            "that touch get when nothing is set.")
    assert any(x.startswith("The washer and the cover are tied") and x.endswith("as if glued. Opus set this.") for x in said)
    assert any(x.startswith("The plate and the foot are in contact") and x.endswith("You asked for this.") for x in said)
    assert len(said) == 3


def test_parts_set_in_contact_that_still_share_a_line_of_nodes_are_told_as_glued_there(tmp_path):
    """P4 over the whole of P1 also stands on P2's edge: P1 and P4 are in contact, and both are one piece with P2 along that line."""
    asm, said = _deliver(tmp_path, [*BOXES[:3], (0, 0, 10, 10, 10, 10)], SET)
    r = asm["joined"][0]
    assert r["parts"] == ["P1", "P4"] and r["joined"] == FJ.GLUED and r["also"] == [FJ.CONTACT] and r["not_as_asked"]
    assert r["at_mm"][0] == pytest.approx(10.0) and r["at_mm"][2] == pytest.approx(10.0) and "area_mm2" not in r
    assert said[0].startswith(f"The plate and the foot share {r['shared_nodes']} of their nodes") and "You asked for contact here." in said[0]
    assert "in contact" in said[0]
    line = _by_pair(asm["joined"])["P2+P4"]                  # (no face between them: the pairs that meet on faces never had it)
    assert line["joined"] == FJ.GLUED and line["shared_nodes"] == r["shared_nodes"] and line["set_by"] == FJ.NOBODY


def test_a_gap_nothing_closes_is_told_and_so_is_a_contact_no_file_holds(tmp_path, monkeypatch):
    asm, said = _deliver(tmp_path / "gap", BOXES, [])
    assert _by_pair(asm["joined"])["P2+P3"]["joined"] == FJ.APART
    assert [r["joined"] for r in asm["joined"]] == [FJ.GLUED, FJ.GLUED, FJ.APART]
    assert "The washer and the cover are 0.2 mm apart" in said[-1] and said[-1].endswith("are not joined.")
    # hexahedra are written as one mesh: what was set in contact is glued, and said so
    asm, said = _deliver(tmp_path / "hex", [*BOXES[:3], (0, 0, 10, 10, 10, 10)], SET, hexes=True)
    assert asm["joined"][0]["parts"] == ["P1", "P4"] and asm["joined"][0]["not_as_asked"] and asm["joined"][0]["area_mm2"] == pytest.approx(100)
    assert "You asked for contact here." in said[0] and "tetrahedra only" in said[-1]
    tie = _by_pair(asm["joined"])["P2+P3"]
    assert tie["joined"] == FJ.APART and tie["not_as_asked"] and "The washer and the cover are not joined. Opus had set a tie here." in said

    def broken(*_a, **_k):
        raise RuntimeError("no assembly today")
    monkeypatch.setattr(J, "write", broken)
    asm, said = _deliver(tmp_path / "broken", BOXES, SET)
    assert asm["written"] == "one mesh" and asm["joined"][0]["not_as_asked"] and "RuntimeError" not in " ".join(said)
    assert "You asked for contact here." in said[0] and said[-1].startswith("The contacts and ties could not be written")


def test_parts_meshed_each_on_its_own_that_touch_are_told_as_held_by_nothing(tmp_path):
    asm, said = _deliver(tmp_path / "own", BOXES[:2], [], one=False)
    r = asm["joined"][0]
    assert r["joined"] == FJ.APART and r["gap_mm"] == 0 and r["set_by"] == FJ.NOBODY and asm["joints"] == []
    assert said[0].startswith("The plate and the washer touch around x 10,") and "are not joined: nothing holds them" in said[0]
    asm, said = _deliver(tmp_path / "tied", BOXES[:2], [{"id": "C1", "op": "joints", "how": "tie"}], one=False)
    assert asm["joined"][0]["joined"] == FJ.TIED and said[0].endswith("Opus set this.") and "gap" not in said[0]


def test_parts_that_meet_nowhere_and_a_mesh_not_measured_are_told_as_that(tmp_path, monkeypatch):
    asm, said = _deliver(tmp_path / "far", [BOXES[0], (40, 0, 0, 10, 10, 10)], [])
    assert asm["joined"] == [] and said == ["No part touches another one or is joined to it in this mesh: each is on its own."]

    def broken(*_a, **_k):
        raise RuntimeError("no measure today")
    monkeypatch.setattr(FJ, "measured", broken)
    asm, said = _deliver(tmp_path / "unread", BOXES, SET)
    assert asm["written"] == "assembly" and said == ["How the parts are joined in this mesh could not be measured."]
    assert any("was not measured (RuntimeError" in n for n in asm["notes"])


def test_one_part_has_no_such_list(tmp_path):
    one = tmp_path / "single"
    one.mkdir()
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.occ.addBox(0, 0, 0, 5, 5, 5)
        gmsh.model.occ.synchronize()
        gmsh.model.mesh.generate(3)
        gmsh.write(str(one / "m.msh"))
    finally:
        gmsh.finalize()
    assert "assembly" not in FE.write_delivery(one, one / "m.msh", controls=[], report="")["fea"] and FE.joined_said(one) == []


def test_many_pairs_are_short_and_none_is_left_out():
    rows = [{"parts": ["P1", f"P{k}"], "joined": FJ.GLUED if k % 2 else FJ.CONTACT, "set_by": FJ.NOBODY if k % 2 else FJ.OPUS,
             "shared_nodes": 9, "at_mm": [1, 2, 3]} for k in range(2, 82)]
    told = FJ.brief(rows)
    assert told["pairs"] == 80 and told[FJ.GLUED] == told["glued_and_nobody_asked"] == 40 and len(told["rows"]) == FJ.WHOLE
    named = {"+".join(r["parts"]) for r in told["rows"]} | {p for g in told["the_other_pairs"] for p in g["pairs"]}
    assert named == {f"P1+P{k}" for k in range(2, 82)} and len(json.dumps(told)) < 5000
    said = FJ.said(rows)
    assert len(said) == 2 and "40 pairs of parts share their nodes where they meet" in "".join(said)
    assert "part 1 and part 3" in "".join(said) and "and 20 more pairs" in said[0]


def test_nodes_three_parts_share_are_counted_for_every_two_of_them():
    el = np.array([[1, 2, 3, 4], [3, 4, 5, 6], [4, 7, 8, 9], [10, 11, 12, 0]])
    got = {k: v.tolist() for k, v in FJ.shared_nodes(el, [1, 2, 3, 4]).items()}
    assert got == {(1, 2): [3, 4], (1, 3): [4], (2, 3): [4]}


def test_a_name_every_part_has_names_none():
    assert FJ.names_of([{"id": "P1", "name": "Shapes/SOLID"}, {"id": "P2", "name": "Shapes/SOLID"}]) == {}
    assert FJ.names_of([{"id": "P1", "name": "Shapes/rig/bolt"}, {"id": "P2", "name": ""}]) == {"P1": "bolt"}
    twice = FJ.with_names([{"parts": ["P1", "P2"], "joined": FJ.GLUED, "set_by": FJ.OPUS, "area_mm2": 4.0, "at_mm": [0, 0, 0]},
                           {"parts": ["P1", "P3"], "joined": FJ.TIED, "set_by": FJ.OPUS}], {"P1": "plate", "P2": "bolt", "P3": "bolt"})
    assert FJ.said(twice)[0].startswith("The plate and the bolt (part 2) share their nodes")


def test_opus_reads_it_with_the_build_and_before_it_writes_and_the_user_whatever_it_writes(tmp_path):
    """The whole way: a real build by a recorded Opus that says nothing of the joints, the delivery's files, the closing message."""
    from meshpipeline.application import pipeline_run as PR
    from meshpipeline.render import mesh_report as MR

    cad = _boxes(tmp_path / "four.step", BOXES, mesh=False)
    eng = Recorded([reply(("look_parts", {})),
                    reply(("set_size", {"where": ["all"], "size_mm": 4.0, "sources": {"size_mm": user("4 mm")}}),
                          ("set_joints", {"how": "contact", "pairs": [["P1", "P4"]]}),
                          ("set_joints", {"how": "tie", "pairs": [["P2", "P3"]]}),
                          ("state_plan", {"message": "4 mm everywhere. Engine: gmsh.", "acceptance": [
                              {"id": "A1", "says": "4 mm", "kind": "asked", "measure": {"what": "element_size", "where": ["all"]},
                               "target": 4.0, "tolerance_pct": 60}]}),
                          ("build", {})),
                    reply(("look_views", {"show": ["iso"]}), decide("deliver")),
                    reply(("report", {"message": "Your mesh is ready."}))])
    s = session(tmp_path, cad, eng, checker_passes())
    for p in s._ensure_scene().facts["parts"]:
        p["name"] = "Shapes/" + NAMES[p["id"]]
    out = asyncio.run(s.turn("mesh it at 4 mm"))
    assert out.delivered

    def told(tool):
        """The answer of the last call of this tool, as Opus got it."""
        ids = {c["id"]: c["function"]["name"] for req in eng.requests for m in req[0] for c in m.get("tool_calls") or []}
        rows = [m for m in eng.requests[-1][0] if m.get("role") == "tool" and ids.get(m.get("tool_call_id")) == tool]
        return json.loads(rows[-1]["content"])
    for got in (told("build")["joined_parts"], told("decide")["delivering"]["joined_parts"]):
        assert got["pairs"] == 3 and got["glued_and_nobody_asked"] == 1
        assert got["rows"][0]["names"] == ["plate", "washer"] and got["rows"][0]["joined"] == FJ.GLUED
        assert {r["joined"] for r in got["rows"]} == {FJ.GLUED, FJ.TIED, FJ.CONTACT}
    whole = json.loads(open(s.s["builds"][out.delivered]["facts_path"], encoding="utf-8").read())["joints"][FJ.ROWS]
    assert len(whole) == 3
    ws = tmp_path / "ws"
    ws.mkdir()
    FE.EngineerJob().deliver(ws, Path(out.mesh_path), build=s.s["builds"][out.delivered], report=out.messages[-1], floor={},
                             delivered=out.delivered)
    FE.keep_report(ws, out.messages[-1])
    report, listed = PR._engineer_said({"openfoam_workspace": str(ws)})
    assert "glued" not in report
    assert listed.splitlines()[0] == FE.JOINED_TITLE
    assert listed.splitlines()[1].startswith("- The plate and the washer share their nodes") and len(listed.splitlines()) == 4
    page = MR._joints(FE.engineer_results(ws))
    assert "The plate and the washer share their nodes" in page and "washer (part 2)" in page


def test_a_joints_command_the_mesh_does_not_show_is_not_done():
    from types import SimpleNamespace

    from meshpipeline.engineer import asked_built as AB
    row = {"id": "C2", "op": "joints", "done": True, "note": "a contact pair"}
    facts = {"joints": {FJ.ROWS: [{"parts": ["P1", "P4"], "joined": FJ.GLUED, "command": "C2", "asked": "contact", "not_as_asked": True}]}}
    AB.told([row], [SET[1]], SimpleNamespace(facts=facts), 100, flow=False)
    assert not row["done"] and "part 1 and part 4 joined as: glued built, contact asked" in row["note"]
    assert AB.on_the_card({"applied": [row], "controls": [SET[1]]}, [])[0]["what"] == "part 1 and part 4 joined as contact"
