# Responsibility: HOW A FLOW ROUND THE PART MEETS IT IS OPUS'S, FROM THE PICTURES (Areen, 23 Dec, an F1 wing: "literally everything
#   about it was wrong"): Opus is given the whole part drawn and measured before the plan, up, the direction, the ground and the
#   far field are set in one place, what the user holds stays, a tool answers with what the card itself shows, a plan that leaves
#   one of them open goes back once, and a study's builds have them too.
# Boundaries: a real engineer's session with its tools called by hand, over the live card's harness (test_card_part). No model.
# Collaborates with: engineer/flow_setup.py, engineer/part_seen.py, engineer/ws_tools/part_lies.py, engineer/controls.py.
from __future__ import annotations

import asyncio
import base64
import io
import time
from types import SimpleNamespace

import numpy as np
import pytest
from tests import flow_bodies as FB
from tests.unit.engineer import synthetic_parts as SP
from tests.unit.engineer.recorded import Recorded, checker_passes
from tests.unit.engineer.recorded_run import Run

from meshpipeline.application import card_form as CF
from meshpipeline.engineer import controls as CTL
from meshpipeline.engineer import flow_setup as FS
from meshpipeline.engineer import part_seen as PS
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.engineer.ws_tools import _commands as CMD
from meshpipeline.engineer.ws_tools import part_lies as PL

from .test_card_part import CAR, LIES, PIPE, SID, _set, live, part, route  # noqa: F401

SEES = {"from": "pictures", "why": "the slots open towards -z, between two end plates"}


def _tris(name="car", flow="+x", up="+z"):
    """A made-up body's skin, in mm."""
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    shape, out = FB.body(name, flow, up), []
    BRepMesh_IncrementalMesh(shape, 1.0)
    at = TopExp_Explorer(shape, TopAbs_FACE)
    while at.More():
        face, loc = TopoDS.Face_s(at.Current()), TopLoc_Location()
        mesh = BRep_Tool.Triangulation_s(face, loc)
        P = np.array([[p.X(), p.Y(), p.Z()] for p in (mesh.Node(i + 1).Transformed(loc.Transformation()) for i in range(mesh.NbNodes()))])
        T = np.array([mesh.Triangle(i + 1).Get() for i in range(mesh.NbTriangles())]) - 1
        out.append(P[T[:, ::-1] if face.Orientation() == TopAbs_REVERSED else T])
        at.Next()
    return np.concatenate(out)


@pytest.fixture
def opus(part, tmp_path):  # noqa: F811
    """`opus(facts, controls)`: the part's card is up, and Opus's turn runs on the conversation's own plan."""
    run, cad = Run(tmp_path, "external"), SP.two_blocks(tmp_path)

    async def turn(facts=CAR, controls=(), words="Mesh the air round it.", lies=()):
        card = await part.up(facts, list(controls), lies=lies)
        s = EngineerSession(tmp_path / "talk", purpose="cfd", routes={"bodyfit": run.route(cad)}, engineer=Recorded([]),
                            checker=checker_passes(), session_id=str(SID))
        s.on_flow(facts["flow"])
        s.s.update(controls=[*lies, *controls], engine="bodyfit", said=[words], part_seen=["skin", 0.001, facts["size_mm"]])
        s.t = {"mode": "talk", "words": words, "warnings": []}
        return s, card
    return turn


def _held(s, op):
    return FS.last(s.s["controls"], op)


# ------------------------------------------------------------------------------------------ what Opus is given
@pytest.mark.parametrize("name,flow,up", [("wing", "+z", "+y"), ("car", "-y", "+z"), ("building", "+x", "+y"), ("hull", "-x", "+z")])
def test_the_whole_part_is_drawn_and_every_end_of_it_measured_the_same_way(name, flow, up):
    from PIL import Image
    tris = _tris(name, flow, up)
    img = Image.open(io.BytesIO(PS.sheet(tris)))
    assert img.size == (1560, 876) and len(PS.PANELS) == 12 and len(img.convert("RGB").getcolors(1 << 24)) > 10
    ends = PS.ends(tris)
    assert set(ends) == {"+x", "-x", "+y", "-y", "+z", "-z"}
    below = ("-" if up[0] == "+" else "+") + up[1]
    if name == "car":
        assert ends[below]["places"] == 4                                 # (its wheels, a fact about that end and no more)
    if name == "building":
        assert ends[below]["flat"] == max(e["flat"] for e in ends.values()) > 0.95
    text = PS.lines(tris)
    # (a fact, never what it means: nothing in it says up, down, ground, a flow or what the part is)
    assert not [w for w in ("ground", "stands", "up is", "flow", "wind", "wing", "car", "support", "feet") if w in text.lower()], text
    size = tris.reshape(-1, 3).max(0) - tris.reshape(-1, 3).min(0)
    assert all(f"{v:.3g}" in text for v in size), text
    turned = PS.lines(tris, {"mirror": [False, False, True], "turned": [None, 2.5, None], "order": [0, 0, 0], "revolution": [False] * 3})
    assert "mirrored across a plane turned 2.5 degrees from the one square to y" in turned and "square to z" in turned


def test_the_same_part_turned_has_the_same_facts_at_its_turned_ends():
    a, b = PS.ends(_tris("wing", "+x", "+z")), PS.ends(_tris("wing", "+z", "+y"))
    for was, now in (("+x", "+z"), ("-x", "-z"), ("+z", "+y"), ("-z", "-y")):
        assert a[was]["flat"] == pytest.approx(b[now]["flat"], abs=0.03) and a[was]["places"] == b[now]["places"], (was, now)


async def _turn_facts(s):
    return [i for i in await PL.how_it_lies(s) if i["key"] == PL.KEY]


@pytest.fixture
def drawn(monkeypatch):
    """The part's stored skin is a made-up car's; how long the drawing takes is the test's (`drawn.takes`)."""
    from meshpipeline.application import geometry_check as GC
    got = SimpleNamespace(takes=0.0, times=0, skin="skins/a")
    url = "data:image/png;base64," + base64.b64encode(PS.sheet(_tris())).decode()
    read = GC.read_check
    monkeypatch.setattr(GC, "read_check", lambda sid: {**(read(sid) or {}), "skin_key": got.skin})

    def draw(sid, stored):
        got.times += 1
        time.sleep(got.takes)
        return {"text": "HOW THE PART LIES", "pictures": [url]}
    monkeypatch.setattr(PL, "_drawn", draw)
    return got


async def test_opus_gets_the_sheet_once_for_each_reading_of_the_part(opus, drawn):
    s, _ = await opus()
    s.s.pop("part_seen")
    (item,) = await _turn_facts(s)
    assert item["pictures"][0].startswith("data:image/png;base64,") and s.s["part_seen"][0] == "skins/a"
    s.s["facts_said"] = {PL.KEY: 1}
    assert await _turn_facts(s) == [] and drawn.times == 1
    drawn.skin = "skins/b"                                                # (read again, in another unit say)
    assert len(await _turn_facts(s)) == 1 and drawn.times == 2


async def test_a_slow_drawing_never_holds_the_turn_and_comes_with_the_next_step(opus, drawn, monkeypatch):
    monkeypatch.setattr(PL, "HELD_S", 0.05)
    drawn.takes = 0.4
    s, _ = await opus()
    s.s.pop("part_seen")
    began = time.monotonic()
    assert await _turn_facts(s) == [] and time.monotonic() - began < 0.3 and not s.s.get("part_seen")
    await asyncio.sleep(0.6)
    assert len(await _turn_facts(s)) == 1 and drawn.times == 1


async def test_no_sheet_for_a_flow_through_the_part_and_none_in_a_run(opus, drawn):
    s, _ = await opus(PIPE)
    s.s.pop("part_seen")
    assert await _turn_facts(s) == []
    s, _ = await opus()
    s.s.pop("part_seen")
    s.t = {"mode": "talk", "running": True}
    assert await _turn_facts(s) == [] and drawn.times == 0


async def test_a_run_that_has_the_flow_still_to_set_sees_the_part_before_it_builds(opus, drawn):
    """Queued by an older release: nobody set the flow, and nobody may set it unseen."""
    s, _ = await opus()
    s.s.pop("part_seen")
    s.t, drawn.takes = {"mode": "build"}, PL.HELD_S + 0.3                  # (it is waited for here, however long it takes)
    (item,) = await _turn_facts(s)
    assert item["pictures"] and s.s["part_seen"]
    s.s["facts_said"] = {PL.KEY: 1}
    assert await _turn_facts(s) == [] and drawn.times == 1
    # (with no skin of the part Opus is told to look itself; with all of it set the run has nothing to say)
    s, _ = await opus()
    s.t, drawn.skin = {"mode": "build"}, ""
    assert await _turn_facts(s) == [{"key": PL.KEY, "text": PL.NO_SHEET}]
    s, _ = await opus(lies=LIES)
    s.t, drawn.skin = {"mode": "build"}, "skins/a"
    assert await _turn_facts(s) == [] and drawn.times == 1


async def test_a_plan_that_leaves_it_open_goes_back_once_and_says_what(opus):
    s, card = await opus()
    assert not card["can_approve"]
    s.t["reply_plan"] = "4 mm round the car"
    back = PL.flow_is_set(s, "The plan.")
    assert "which way is up" in back["refused"].lower() and "Proceed stays closed" in back["refused"]
    assert PL.flow_is_set(s, "The plan.") is None                         # (once: the card asks the user then)
    s, _ = await opus(lies=LIES)
    s.t["reply_plan"] = "4 mm round the car"
    assert PL.flow_is_set(s, "The plan.") is None


# ------------------------------------------------------------------------------------------ what Opus sets
async def test_it_sets_them_from_the_pictures_and_hears_what_the_card_shows(opus):
    s, _ = await opus()
    got = s._t_set_ground({"up": "+y", "on": False, "sources": {"up": SEES, "on": SEES}}, None)
    got = s._t_set_flow({"direction": "+z", "sources": {"direction": {**SEES, "sure": False}}}, None)
    assert not got.get("refused") and "not_so" not in got and got["where"] == FS.IN_PLAN
    assert (got["card"]["Direction"], got["card"]["Up"], got["card"]["On the ground"]) == ("+z", "+y", "No")
    assert _held(s, "flow")["sources"]["direction"]["sure"] is False
    assert FS.open_of(s) == "how far the far field reaches" and "not set" in got["card"]["Ahead"]
    got = s._t_set_domain({"upstream": 4, "downstream": 9, "sides": 3, "unit": "lengths", "sources": dict.fromkeys(("upstream", "downstream", "sides"), SEES)}, None)
    assert "far field" in FS.open_of(s) and got["card"]["Behind"] == "9 body lengths" and "not set" in got["card"][CF.ABOVE_AND_BELOW]
    got = s._t_set_domain({"top": 0.02, "sources": {"top": SEES}}, None)
    # (too little room is said to Opus as the card says it to the user; the number stays as set)
    assert FS.open_of(s) == "" and "%" in got["tight"] and _held(s, "domain")["top"] == 0.02


async def test_a_picture_is_a_source_only_once_one_was_given_and_with_what_shows_it(opus):
    s, _ = await opus()
    s.s.pop("part_seen")
    assert "no picture" in str(s._t_set_flow({"direction": "+z", "sources": {"direction": SEES}}, None)["refused"])
    s.s["part_seen"] = ["skin"]
    assert "what in the pictures" in str(s._t_set_flow({"direction": "+z", "sources": {"direction": {"from": "pictures"}}}, None)["refused"])
    assert not _held(s, "flow")


async def test_which_way_is_up_alone_does_not_say_what_the_part_stands_on(opus):
    s, _ = await opus(lies=LIES[2:])
    s._t_set_ground({"up": "+y", "sources": {"up": SEES}}, None)
    s._t_set_flow({"direction": "+z", "sources": {"direction": SEES}}, None)
    assert _held(s, "ground")["on"] is None and "ground" in FS.open_of(s) and "up" not in FS.open_of(s)
    # (and set later, the way up stays)
    s._t_set_ground({"on": True, "sources": {"on": SEES}}, None)
    assert (_held(s, "ground")["up"], _held(s, "ground")["on"]) == ("+y", True) and FS.open_of(s) == ""


async def test_a_flow_into_the_ground_is_refused_and_what_stood_stays(opus):
    s, _ = await opus(lies=LIES)
    got = s._t_set_flow({"direction": "-z", "sources": {"direction": SEES}}, None)
    assert "into the ground" in str(got["refused"]) and _held(s, "flow")["direction"] == "+x"


async def test_one_distance_set_leaves_the_others_and_two_units_never_mix(opus):
    s, _ = await opus(lies=LIES[:2])
    s._t_set_domain({"upstream": 4, "downstream": 12, "unit": "lengths", "sources": {"upstream": SEES, "downstream": SEES}}, None)
    s._t_set_domain({"downstream": 20, "sources": {"downstream": SEES}}, None)
    far = _held(s, "domain")
    assert (far["upstream"], far["downstream"], far["unit"]) == (4, 20, "lengths")
    got = s._t_set_domain({"sides": 500, "unit": "mm", "sources": {"sides": SEES}}, None)
    assert "lengths" in str(got["refused"]) and "sides" not in _held(s, "domain")


# ------------------------------------------------------------------------------------------ what the user holds
async def test_what_the_user_said_or_saved_stays_until_they_ask_for_another(opus):
    said = {"from": "user", "quote": "along -x"}
    s, _ = await opus(lies=LIES[1:], controls=[{"id": "C9", "op": "flow", "direction": "-x", "sources": {"direction": said}}],
                      words="The air goes along -x")
    got = s._t_set_flow({"direction": "+y", "sources": {"direction": SEES}}, None)
    assert "it stays" in str(got["refused"]) and _held(s, "flow")["direction"] == "-x" and got["card"]["Direction"] == "−x"
    # (its own quote again is no new word; new words are)
    s.s["said"].append("No, along +y please")
    s.t["words"] = "No, along +y please"
    got = s._t_set_flow({"direction": "+y", "sources": {"direction": {"from": "user", "quote": "along +y"}}}, None)
    assert not got.get("refused") and _held(s, "flow")["direction"] == "+y"


async def test_a_row_in_the_user_s_hand_stays_theirs_and_opus_is_told(opus):
    s, _ = await opus(lies=LIES)
    CF.hold_in_hand(str(SID), [{"key": "flow.direction", "label": "Flow direction", "value": "-y"}])
    got = s._t_set_flow({"direction": "+y", "sources": {"direction": SEES}}, None)
    assert "not saved yet" in str(got["refused"]) and "never that you changed it" in str(got["refused"])
    assert _held(s, "flow")["direction"] == "+x"
    # (another row of the same set-up is not held with it, and their words of this very message win over their hand)
    assert not s._t_set_ground({"on": False, "sources": {"on": SEES}}, None).get("refused")
    s.t["words"] = "make it +y"
    s.s["said"].append("make it +y")
    assert not s._t_set_flow({"direction": "+y", "sources": {"direction": {"from": "user", "quote": "make it +y"}}}, None).get("refused")


async def test_every_other_row_in_their_hand_stays_theirs_too(opus):
    s, _ = await opus(lies=LIES)
    CF.hold_in_hand(str(SID), [{"key": "mesher", "label": "Mesher", "value": "snappy"}, {"key": "size.base", "label": "Element size", "value": 3}])
    got = s._t_set_engine({"engine": "bodyfit", "meaning": "hexahedra"}, None)
    assert "not saved yet" in got["refused"]
    size = {"where": ["all"], "size_mm": 5, "sources": {"size_mm": {"from": "derived", "how": "a twentieth of its length"}}}
    assert "not saved yet" in str(s._t_set_size(size, None)["refused"])
    # (the value they have it at is no change, and once their hand is off it Opus sets it as ever)
    CF.hold_in_hand(str(SID), [])
    assert not s._t_set_size(size, None).get("refused")


async def test_a_save_made_while_opus_answers_is_told_and_nothing_is_claimed(opus, part):  # noqa: F811
    s, card = await opus(lies=LIES)
    await part.save(card, [_set("flow.direction", "-y")])
    got = s._t_set_ground({"on": False, "sources": {"on": SEES}}, None)
    assert got["where"] == FS.NOT_YET


# ------------------------------------------------------------------------------------------ every build has it
async def test_every_build_of_a_study_has_the_part_s_flow_and_one_without_any_does_not_start(opus):
    own = [{"op": "size", "where": ["all"], "size_mm": 4.0}]
    s, _ = await opus()
    assert "up" in CMD.flow_open(s, [own])
    s, _ = await opus(lies=LIES)
    commands, _kept = CTL.with_the_users(s.s["controls"], own)
    assert CMD.flow_open(s, [commands]) == "" and {c["op"] for c in commands} >= {"flow", "ground", "size"}
    # (a build that says its own direction keeps it)
    turned, _kept = CTL.with_the_users(s.s["controls"], [*own, {"op": "flow", "direction": "-y"}])
    assert [c["direction"] for c in turned if c["op"] == "flow"] == ["-y"]
