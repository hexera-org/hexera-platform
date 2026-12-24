# Responsibility: WHAT THE CARD SHOWS OF THE FLOW IS WHAT EVERY MESHER BUILDS (Areen, 23 Dec, an F1 wing drawn with y up): made-up
#   parts lying in their files different ways, their card's rows drawn by the page's own rule, and the case the hex core and
#   snappyHexMesh write for them: the same box, the wake behind the part, the floor under it, the length along the flow, and
#   nothing of it left along +x or +z. A part whose flow nobody set stops before a case is written.
# Boundaries: the real plan and configure steps on synthetic solids; no mesh is made. The page's rule is its own module, run in node.
# Collaborates with: engineer/routes/hexcore.py (flow_round, not_set), engineer/routes/foam_cfd.py, js/core/far_field.js, card_flow.js.
from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from tests import flow_bodies as FB

from meshpipeline.application import card_form as CF
from meshpipeline.application import card_part as CARD
from meshpipeline.cad.stl_io import write_stl_binary
from meshpipeline.engineer.routes import foam_cfd as FOAM
from meshpipeline.engineer.routes import hexcore as HC
from meshpipeline.engines.ground_contact import raised_shares

CORE = Path(__file__).resolve().parents[3] / "apps/console/public/static/js/core"
LENGTHS = {"unit": "lengths", "upstream": 4.0, "downstream": 9.0, "sides": 3.0, "top": 2.5}
#: (more room ahead than behind: the wake lies behind the body all the same)
MM = {"unit": "mm", "upstream": 2100.0, "downstream": 900.0, "sides": 700.0, "top": 800.0}
#: (body, flow, up, how far the box reaches)
CASES = [("wing", "+z", "+y", LENGTHS), ("wing", "+y", "-x", MM), ("car", "-y", "+z", LENGTHS), ("building", "+x", "+y", LENGTHS)]
SEES = {"from": "pictures", "why": "what the pictures of the part show"}


def _controls(name, flow, up, far):
    return [{"id": "C1", "op": "flow", "direction": flow, "sources": {"direction": SEES}},
            {"id": "C2", "op": "ground", "up": up, "on": FB.BODIES[name], "sources": {"up": SEES, "on": SEES}},
            {"id": "C3", "op": "domain", **far, "sources": {k: SEES for k in far if k != "unit"}}]


@pytest.fixture(scope="module", params=CASES, ids=lambda c: f"{c[0]} {c[1]} up {c[2]}")
def lying(request, tmp_path_factory):
    """A made-up part lying in its file, read once: its scene, its skin and its bounds in metres."""
    name, flow, up, far = request.param
    d = tmp_path_factory.mktemp("lying")
    step = FB.write_step(name, d / "part.step", flow=flow, up=up)
    route = HC.HexCore(step, 1.0, base=None, state={"flow_topology": "external"}, job_id="j")
    route.scene(d / "run")
    scene = d / "run" / "scene" / "scene.json"
    a = np.load(scene.with_suffix(".npz"))
    pts = a["X"] * 1e-3
    (d / "attempt").mkdir()
    write_stl_binary(d / "attempt" / "input.stl", pts[a["T"]])
    return SimpleNamespace(dir=d, step=step, cad=route.cad, scene=scene, name=name, flow=flow, up=up, ground=FB.BODIES[name],
                           controls=_controls(name, flow, up, far), lo=pts.min(0), hi=pts.max(0), tris=pts[a["T"]])


def _page_box(p) -> tuple[np.ndarray, np.ndarray]:
    """The box the page draws from the card's rows, in metres: its own modules, in node."""
    if (node := shutil.which("node")) is None:
        pytest.skip("node is not here")
    s = {"controls": p.controls, "engine": "bodyfit", "purpose": "cfd", "flow": "external"}
    form = CF.plan_form(s, purpose="cfd", facts=json.loads(p.scene.read_text()), flow="external")
    stage = {"flow": "external", "size_mm": [float(v) for v in (p.hi - p.lo) * 1000], "floor_share": raised_shares(p.tris)}
    form = CF.with_live(form, CARD.live_rows(SimpleNamespace(job_id=None, id="x"), form, {"stage": stage}))
    for r in form["settings"]:
        r.setdefault("id", CF.setting_id(r["key"], r.get("where")))
    bounds = [float(v) for k in range(3) for v in (p.lo[k], p.hi[k])]
    d = p.dir / "page"
    shutil.rmtree(d, ignore_errors=True)
    shutil.copytree(CORE, d)
    (d / "package.json").write_text('{"type": "module"}')
    (d / "t.js").write_text(f"""import {{ farFieldBox }} from "./far_field.js"; import {{ flowOfCard }} from "./card_flow.js";
        const flow = flowOfCard({json.dumps({"form": form}, default=str)}, null, (v) => (typeof v === "number" ? v : null));
        console.log(JSON.stringify(farFieldBox({json.dumps(bounds)}, flow)));""")
    got = json.loads(subprocess.run([node, "t.js"], cwd=d, capture_output=True, text=True, check=True, timeout=60).stdout)
    return np.array(got["lo"]), np.array(got["hi"])


def _hexcore(p, controls) -> dict:
    out = p.dir / "hexcore"
    shutil.rmtree(out, ignore_errors=True)
    HC.write_json(out / "job.json", _job(p, out, controls))
    HC.main(["hexcore", "plan", str(out / "job.json")])
    got = json.loads((out / "result.json").read_text())
    return {"why": "" if got["planned"] else got["error"], "case": out / "case",
            "plan": json.loads((out / "plan.json").read_text()) if got["planned"] else {}}


def _snappy(p, controls) -> dict:
    out = p.dir / "snappy"
    shutil.rmtree(out, ignore_errors=True)
    case = out / "case"
    case.mkdir(parents=True)
    route = FOAM.SnappyCfd(p.step, 1.0, base=p.dir / "attempt", state={"flow_topology": "external"}, job_id="j")
    got, plan = route._configure(p.dir / "run", case, _job(p, out, controls), controls, [], [])
    return {"why": "" if got.get("success") else str(got.get("error")), "case": case, "plan": plan, "got": got}


def _job(p, out, controls) -> dict:
    return {"cad": p.cad, "unit_to_mm": 1.0, "out": str(out), "controls": controls, "scene": str(p.scene),
            "base": str(p.dir / "attempt"), "state": {"flow_topology": "external"}}


def _blocks(case: Path) -> tuple[np.ndarray, dict[str, list[list[int]]]]:
    """(the corners, patch -> its faces) of the case's blockMeshDict."""
    text = (case / "system" / "blockMeshDict").read_text()
    pts = re.findall(r"\(\s*([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s*\)", text.split("vertices")[1].split(");")[0])
    faces = {n: [[int(v) for v in f.split()] for f in re.findall(r"\((\d+ \d+ \d+ \d+)\)", b)]
             for n, b in re.findall(r"(\w+) \{ type \w+; faces \((.*?)\); \}", text)}
    return np.array(pts, float), faces


def _along(p) -> tuple[int, int, int, int]:
    """(the flow's axis and sign, up's axis and sign)."""
    return "xyz".index(p.flow[1]), 1 if p.flow[0] == "+" else -1, "xyz".index(p.up[1]), 1 if p.up[0] == "+" else -1


@pytest.mark.parametrize("mesher", [_hexcore, _snappy], ids=["hex core", "snappy"])
def test_the_box_the_wake_the_floor_and_the_length_are_the_card_s(lying, mesher):
    p = lying
    got = mesher(p, p.controls)
    assert got["why"] == ""
    plan, (ax, sign, vert, over) = got["plan"], _along(p)
    if mesher is _snappy:
        pts, faces = _blocks(got["case"])
        lo, hi = pts.min(0), pts.max(0)
        assert plan["domain_min"][vert] == pytest.approx(lo[vert]) or p.ground
        wake = got["got"]["wake"]
        assert (wake["axis"], wake["sign"]) == ("xyz"[ax], p.flow[0])
        behind = [(np.array(t["box_min"]), np.array(t["box_max"])) for t in wake["tiers"]]
        # (the floor is the ground's own face, at the end that is down)
        if p.ground:
            (floor,) = faces["ground"]
            assert np.ptp(pts[floor][:, vert]) == 0 and pts[floor][0, vert] == (lo if over > 0 else hi)[vert]
        else:
            assert "ground" not in faces
    else:
        lo, hi = np.array(plan["domain_min"]), np.array(plan["domain_max"])
        assert (plan["flow_axis"], plan["flow_sign"]) == (ax, sign)
        behind = [(np.array(plan["wake_min"]), np.array(plan["wake_max"]))]
        assert bool(plan.get("ground")) == p.ground and (not p.ground or plan["ground"]["axis"] == vert)
    # the same box as the page's, its floor too: a little up into the car, whose wheels only touch the ground along lines
    page = np.array(_page_box(p))
    assert np.abs(np.array([lo, hi]) - page).max() < 2e-6, (lo, hi, page)
    into = abs(page[0 if over > 0 else 1, vert] - (p.lo if over > 0 else p.hi)[vert])
    assert (1e-3 < into < 0.04 * (p.hi - p.lo)[vert]) == (p.name == "car") or not p.ground, into
    # the wake runs away from the part's far end along the flow, and no further to any other side than round the part
    for a, b in behind:
        tail, reach = (p.hi[ax], b[ax]) if sign > 0 else (-p.lo[ax], -a[ax])
        assert reach > tail + 0.5 * (p.hi - p.lo)[ax], (a, b)
        for k in {0, 1, 2} - {ax}:
            assert a[k] <= p.lo[k] + 0.03 * (p.hi - p.lo)[k] and b[k] >= p.hi[k] and b[k] - a[k] < 4 * (p.hi - p.lo)[k] + 0.2
    assert plan["ruler_m"] == pytest.approx((p.hi - p.lo)[ax], rel=1e-6)
    # the case's one record of it, which the finishing and the delivered files read
    said = json.loads((got["case"] / "far_field_request.json").read_text())
    assert (said["flow_axis"], said["up_axis"]) == (p.flow, p.up)


@pytest.mark.parametrize("mesher", [_hexcore, _snappy], ids=["hex core", "snappy"])
@pytest.mark.parametrize("left_out,words", [("flow", "the way the flow runs"), ("ground", "which way is up"),
                                            ("domain", "how far the far field reaches")])
def test_nothing_is_built_and_nothing_is_assumed_while_one_of_them_is_not_set(lying, mesher, left_out, words):
    got = mesher(lying, [c for c in lying.controls if c["op"] != left_out])
    assert words in got["why"] and "nothing is assumed" in got["why"]
    assert not (got["case"] / "system" / "blockMeshDict").exists()


def test_the_box_s_own_inlet_and_outlet_lie_across_the_flow_that_was_set(lying):
    if not lying.ground:
        pytest.skip("the box is split into its sides on a ground")
    controls = [*lying.controls[:-1], {**lying.controls[-1], "split_box": True}]
    got = _hexcore(lying, controls)
    assert got["why"] == ""
    ax, sign, vert, over = _along(lying)
    from meshpipeline.engines.bodyfit.box_patches import face_keys
    plan = got["plan"]
    lo, hi = np.array(plan["domain_min"]), np.array(plan["domain_max"])

    def side(k, end):
        c = (lo + hi) / 2
        c[k] = lo[k] if end < 0 else hi[k]
        return str(face_keys([c], lo, hi, plan["flow_axis"], plan["flow_sign"], plan["ground"])[0])
    assert (side(ax, -sign), side(ax, sign), side(vert, over)) == ("inlet", "outlet", "top")
    assert {side(k, e) for k in {0, 1, 2} - {ax, vert} for e in (-1, 1)} == {"sides"}


def test_a_run_that_began_before_anybody_set_the_flow_is_asked_and_goes_on(tmp_path, monkeypatch):
    """A run queued by an older release has no direction, no up and no far field, and the sheet of pictures comes with a plan's
    turn alone: its build stops with the tools that set them, Opus's own look is a picture too, and the next build is laid."""
    from tests.unit.engineer.recorded import Recorded, checker_passes, decide, reply
    from tests.unit.engineer.test_older_routes_review_honesty import LINE

    from meshpipeline.engineer import session as S
    from meshpipeline.engineer.routes import hexcore_spot as SC
    route = HC.HexCore(FB.write_step("wing", tmp_path / "part.step", flow="+z", up="+y"), 1.0, base=None,
                       state={"flow_topology": "external"}, job_id="j")
    laid = []
    monkeypatch.setattr(SC, "arm", lambda _run, out, controls, **kw: laid.append(
        json.loads((out / "case" / "far_field_request.json").read_text())) or "far enough for this test")
    sees = {"from": "pictures", "why": "the plates stand upright and the slots open that way"}
    sides = ("upstream", "downstream", "sides", "top")
    eng = Recorded([reply(("state_plan", {"message": "Hexahedra round the body.", "acceptance": [LINE]}), ("build", {})),
                    reply(("look_parts", {})), reply(decide("rebuild")),
                    reply(("set_flow", {"direction": "+z", "sources": {"direction": sees}}),
                          ("set_ground", {"up": "+y", "on": False, "sources": {"up": sees, "on": sees}}),
                          ("set_domain", {"unit": "lengths", "upstream": 4, "downstream": 9, "sides": 4, "top": 4,
                                          "sources": dict.fromkeys(sides, sees)}), ("build", {}))],
                   when_empty=reply(("report", {"message": "No mesh came out."})))
    s = S.EngineerSession(tmp_path / "run", purpose="cfd", routes={"bodyfit": route}, engineer=eng, checker=checker_passes(),
                          caps=S.Caps(rounds=5))
    asyncio.run(s.turn("a mesh of the air round it"))
    said = {}
    for m in (m for messages, _tools in eng.requests for m in messages if m.get("role") == "tool"):
        said.setdefault(m["name"], {})[m["tool_call_id"], str(m["content"])] = str(m["content"])
    first, *later = said["build"].values()
    assert all(w in first for w in ("set_flow", "set_ground", "set_domain", "nothing is assumed")), first
    assert not [w for name in ("set_flow", "set_ground", "set_domain") for w in said[name].values() if "refused" in w]
    assert later and "nothing is assumed" not in str(later), later
    assert [(r["flow_axis"], r["up_axis"]) for r in laid] == [("+z", "+y")], later
