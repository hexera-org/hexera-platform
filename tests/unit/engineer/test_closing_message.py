# Tests for the closing message of a run: every number it can name comes with its measured place in words (engineer/places), it is
# asked to be short and never cut, and a mesh the run could not give is never said as ready.
from __future__ import annotations

import asyncio
import json
import types

import numpy as np
import pytest

from meshpipeline.engineer import places as PL
from meshpipeline.engineer import prompts as PR
from meshpipeline.engineer import tools as TL
from meshpipeline.engineer.scene import Scene
from meshpipeline.engineer.session import EngineerSession


def _tube(r: float, x0: float, x1: float, inwards: bool, n: int = 48) -> np.ndarray:
    """A round wall along x drawn as a CAD kernel draws it: long strips from end to end."""
    a = np.linspace(0, 2 * np.pi, n + 1)
    c = np.stack([np.cos(a), np.sin(a)], 1) * r
    out = []
    for p, q in zip(c[:-1], c[1:], strict=True):
        t = [[(x0, *p), (x1, *p), (x1, *q)], [(x0, *p), (x1, *q), (x0, *q)]]
        out += [x[::-1] for x in t] if not inwards else t
    return np.asarray(out, float)


def _disc(x: float, r: float, facing: float, n: int = 48) -> np.ndarray:
    a = np.linspace(0, 2 * np.pi, n + 1)
    out = [[(x, 0, 0), (x, r * np.cos(p), r * np.sin(p)), (x, r * np.cos(q), r * np.sin(q))] for p, q in zip(a[:-1], a[1:], strict=True)]
    return np.asarray([t if facing > 0 else t[::-1] for t in out], float)


@pytest.fixture()
def pipe(tmp_path) -> Scene:
    """A pipe 400 mm long, 60 mm across outside and 50 mm inside, open at x = 0 and closed by 5 mm at its far end: the live
    manifold's main pipe without its branches."""
    faces = {"F1": ("Cylinder", _tube(30, 0, 400, False), 30.0, ["E1", "E2", "E1", "E3"]),
             "F2": ("Cylinder", _tube(25, 0, 395, True), 25.0, ["E4", "E5", "E4", "E6"]),
             "F3": ("Plane", _disc(395, 25, -1), None, ["E6"]), "F4": ("Plane", _disc(400, 30, 1), None, ["E3"])}
    X = np.concatenate([f[1].reshape(-1, 3) for f in faces.values()])
    T = np.arange(len(X)).reshape(-1, 3)
    F = np.concatenate([np.full(len(f[1]), int(k[1:])) for k, f in faces.items()])
    np.savez(tmp_path / "scene.npz", X=X, T=T, F=F, L=np.zeros((0, 3)), Lc=np.zeros(0, int))
    rows = [{"id": k, "tag": int(k[1:]), "kind": kind, "radius_mm": r, "edges": edges, "parts": ["P1"],
             "box_mm": [*t.reshape(-1, 3).min(0), *t.reshape(-1, 3).max(0)]} for k, (kind, t, r, edges) in faces.items()]
    (tmp_path / "scene.json").write_text(json.dumps({"parts": [{"id": "P1", "faces": list(faces)}], "faces": rows,
                                                     "edges": [{"id": "E6", "kind": "Circle", "radius_mm": 25.0, "length_mm": 157.1,
                                                                "faces": ["F2", "F3"]}],
                                                     "box_mm": [0, -30, -30, 400, 30, 30], "diag_mm": 410.0}, default=float))
    return Scene(tmp_path / "scene.json")


INLET = [{"name": "inlet", "centre_mm": [0.0, 0.0, 0.0]}]


def test_the_live_manifolds_worst_angle_is_placed_at_the_closed_end_and_never_near_the_inlet(pipe):
    """Live, 22 Dec: 68.9 degrees at (392.9, -4.6, 21.9) was told "near the 50 mm inlet end of the main pipe"."""
    said = PL.Places(pipe, INLET).at([392.8998, -4.5947, 21.9082])
    assert said.startswith("2.1 mm from a flat face (50 by 50 mm)")
    assert "a cylindrical face of radius 25 mm (the inside of a round hole)" in said
    assert "7.1 mm from its +x side" in said and "400 mm along x" in said
    assert "the nearest opening is inlet, its middle 394 mm away" in said
    assert "F3" not in said and "F2" not in said


def test_a_point_on_a_long_round_wall_is_on_that_wall_and_not_on_the_one_outside_it(pipe):
    """Live snappy pipe, 22 Dec: by the drawn strips' middles, a point on the bore was said to be on the outside."""
    near = pipe.faces_near([380.0, 0.0, 24.98])
    assert [f for _d, f in near][0] == "F2" and near[0][0] < 0.1
    assert pipe.nearest([380.0, 0.0, 24.98])["face"] == "F2"
    assert pipe.nearest([380.0, 0.0, 29.97])["face"] == "F1"


def test_what_a_place_is_on_is_said_from_what_the_element_touches(pipe):
    P = PL.Places(pipe, groups={"F2": "bore"})
    assert P.at([200, 0, 24.0], ["F2", "V3"]).startswith('on a cylindrical face of radius 25 mm (the inside of a round hole), named "bore"')
    edge = P.at([394.8, 0, 24.8], ["E6"])
    assert edge.startswith("on a circular edge of radius 25 mm, 157.1 mm long, between a cylindrical face of radius 25 mm")
    assert P.at([420.0, 0, 0]).endswith("20 mm beyond the part's +x side")
    assert P.of(["F3", "F4"]) == "a flat face (50 by 50 mm); a flat face (60 by 60 mm)"
    assert P.of(["wall"]) == "the whole wall" and P.of(["P1"]) == "the whole part"
    assert P.of([{"sphere": [200, 0, 0, 5]}]).startswith("the region set there, its middle 24.9 mm from a cylindrical face")


FLOW = {"ok": True, "elements": 416288, "scores": {"A1": 0.1, "A2": 0.9}, "verdicts": {"A1": False, "A2": False},
        "measured": {"A1": 2.9, "A2": 0.07}, "numbers": {
            "quality": {"max_non_ortho": 68.9283, "max_skewness": 2.92648},
            "worst_elements": [{"at_mm": [392.8998, -4.5947, 21.9082], "non_ortho_deg": 68.928, "corners_mm": [[0, 0, 0]]}],
            "worst_skewness": {"at_mm": [2.0, 0.0, 24.0], "skewness": 2.926},
            "wall_layers": {"first_layer_mm": {"asked": 0.59, "built": 0.55, "thinnest": 0.0698, "thinnest_at_mm": [250.0, 0, -24.9]}}}}
LINES = [{"id": "A1", "says": "2.5 mm on the wall", "kind": "asked", "measure": {"what": "element_size", "where": ["wall"]}, "target": 2.5},
         {"id": "A2", "says": "first layer 0.59 mm", "kind": "asked", "measure": {"what": "first_layer"}, "target": 0.59}]


def _session(tmp_path, pipe, build, lines=LINES, **t) -> EngineerSession:
    s = EngineerSession(tmp_path / "run", purpose="cfd", routes={}, engineer=None, checker=None)
    s._ensure_scene = lambda: pipe
    s._named = lambda: INLET
    s.s["builds"] = {"b1": build}
    s.t = {"mode": "build", "words": "mesh it", "best": "b1", "builds": ["b1"], "lines": lines, **t}
    return s


def test_the_mesh_a_message_tells_of_gives_the_worst_angle_the_worst_shape_and_the_largest_miss_with_their_places(tmp_path, pipe):
    got = _session(tmp_path, pipe, FLOW)._delivering("b1")
    worst = got["worst"]
    assert worst["worst_angle"]["degrees"] == 68.928 and "7.1 mm from its +x side" in worst["worst_angle"]["place"]
    assert worst["worst_shape"]["skewness"] == 2.926 and "2 mm from its -x side" in worst["worst_shape"]["place"]
    # the miss farthest past its own bar, where it was measured: not the first in the list
    assert worst["largest_miss"]["what"] == "first layer 0.59 mm" and "150 mm from its +x side" in worst["largest_miss"]["place"]
    # and every other point the record measured has its place beside it, without what a message has no use for
    assert "150 mm from its +x side" in got["numbers"]["wall_layers"]["first_layer_mm"]["thinnest_place"]
    assert "place" in got["numbers"]["worst_elements"][0] and "corners_mm" not in got["numbers"]["worst_elements"][0]


def test_a_number_nobody_placed_is_given_no_place(tmp_path, pipe):
    b = {**FLOW, "numbers": {"quality": {"max_non_ortho": 51.1, "max_skewness": 2.0}, "worst_elements": []}, "verdicts": {}, "scores": {}}
    worst = _session(tmp_path, pipe, b)._delivering("b1")["worst"]
    assert worst["worst_angle"] == {"degrees": 51.1, "place": PL.NO_PLACE, "is": worst["worst_angle"]["is"]}
    assert "largest_miss" not in worst


def test_a_message_may_say_the_numbers_of_the_places_it_was_given(tmp_path, pipe):
    s = _session(tmp_path, pipe, FLOW)
    said = "Mesh 1 is built, 416,288 cells. The worst angle is 68.9 degrees, 7.1 mm from the closed end of the pipe."
    assert s._number_faults(said, "report") == {}
    assert "number 9.9" in s._number_faults(said.replace("7.1", "9.9"), "report")


def test_a_solid_meshs_worst_shape_is_placed_too(tmp_path, pipe):
    b = {"ok": True, "elements": 70861, "numbers": {"quality": {"min": 0.182, "limit": 0.1}, "worst_elements": [
        {"rank": 1, "shape": 0.1823, "at_mm": [300.0, 0.0, 29.0], "touches": ["F1"]}]}}
    worst = _session(tmp_path, pipe, b, lines=[])._delivering("b1")["worst"]
    assert set(worst) == {"worst_shape"} and worst["worst_shape"]["place"].startswith("on a cylindrical face of radius 30 mm")


def test_a_run_that_stopped_is_told_with_the_step_and_its_place(tmp_path, pipe):
    from meshpipeline.contracts import fix_spot as FX
    s = _session(tmp_path, pipe, {"ok": False, "error": "facets cross"}, lines=[], best=None)
    FX.write(tmp_path / "run" / "builds" / "b1", {"why": "2 facets cross\n2 facets cross", "kind": "crossing", "count": 2, "faces": ["F2", "F3"],
                                                  "places": [{"at_mm": [394.0, 0.0, 24.0], "faces": ["F2", "F3"]}, {"at_mm": [1.0, 0, 24]}]})
    s._step_of = lambda raw: types.SimpleNamespace(step=lambda r: "filling the part", ways=lambda r: {})
    row = s._tries()[0]
    assert row["made_a_mesh"] is False and row["stopped"]["step"] == "filling the part"
    assert row["stopped"]["reason"] == "2 facets cross (said 2 times)" and row["stopped"]["more_places"] == 1
    assert "6 mm from its +x side" in row["stopped"]["place"] and "F2" not in row["stopped"]["place"]
    # the ending is written from it, by Opus: the code adds and cuts nothing
    asked: list = []

    async def opus(messages, tools):
        asked.append(messages)
        words = "No mesh came out. The fill stopped at the closed end of the pipe, 6 mm from it, where two faces cross. Shall I try finer there?"
        return types.SimpleNamespace(ok=True, assistant_text="", tool_calls=[types.SimpleNamespace(name="report", arguments=json.dumps({"message": words}))])
    s.engineer = opus
    said = asyncio.run(s._ending_words("deliver", "the steps ran out"))
    assert said.startswith("No mesh came out.") and said.endswith("finer there?")
    facts = asked[0][1]["content"]
    assert "nothing_delivered\": true" in facts and "filling the part" in facts and "6 mm from its +x side" in facts


def test_opus_is_asked_to_be_short_and_to_take_places_from_the_record_only():
    how = TL.REPORT_HOW
    assert "two to five short sentences" in how and "under Details beside your message" in how
    assert "what it has otherwise than the card" in how and "what needs a look, and where" in how and "NO MESH TO GIVE" in how
    assert "one short offer; else none" in how
    assert "`place`" in how and "said without one" in how
    assert "`place` your record gives with that number" in PR.CHECKER_REPORT and "never ask it for what was met" in PR.CHECKER_REPORT
    told = next(t for t in TL.ALL if t["function"]["name"] == "report")["function"]["description"]
    assert how in told
    example = json.loads(told.split("Example input: ", 1)[1])["message"]
    assert example.count(". ") + 1 <= 5


def test_the_words_of_opus_are_never_cut(tmp_path, pipe):
    s = _session(tmp_path, pipe, {**FLOW, "verdicts": {}, "scores": {}}, lines=[])
    long = "Mesh 1 is built, 416,288 cells. " + "It follows the pipe. " * 60
    out = types.SimpleNamespace(messages=[], pictures=[])
    s._mark_delivered = lambda out: None
    s._say = lambda out, words: out.messages.append(words)
    s._unreviewed = lambda bid: None
    asyncio.run(s._deliver(out, long))
    assert out.messages == [long]


def test_a_mesh_the_run_could_not_give_is_never_said_as_ready(tmp_path):
    """Live snappy pipe, 22 Dec: "Mesh 1 is ready" stood over "Mesh generation did not complete successfully"."""
    from meshpipeline.application import pipeline_run as RUN
    from meshpipeline.contracts.user_notes import record_remark
    state = {"openfoam_workspace": str(tmp_path)}
    record_remark(tmp_path, "Mesh 1 is ready.", by="mesh_engineer", whole=True, lines=True, of_mesh=True)
    assert RUN._engineer_said(state, delivered=True) == ["Mesh 1 is ready."]
    assert RUN._engineer_said(state, delivered=False) == []
    record_remark(tmp_path, "No mesh came out: the fill stopped.", by="mesh_engineer", whole=True, lines=True)
    assert RUN._engineer_said(state, delivered=False) == ["No mesh came out: the fill stopped."]
