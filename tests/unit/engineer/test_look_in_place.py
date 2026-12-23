"""A SCRIPT THAT ONLY LOOKS AT A FINISHED MESH IS A LOOK ON EVERY ROUTE (22 Dec, a hex core: the refusal said "not worth a build" and
lost all the script had printed). The words are those of a stop's look (sandbox/picture_jail.look_words), nothing is set or built for
it on a flow mesh, and a script whose cells do not fit comes back with what it printed too. (Solids and sheets: the same words in
test_finished_spot and test_sheet_finished_spot.)"""
from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest
from tests.unit.engineer.flow_routes import flow_routes
from tests.unit.engineer.test_engineer_hexcore_rework import CONTROLS, _base
from tests.unit.engines.test_local_rework import _hash, steep_over_the_layers

from meshpipeline.engineer.session import EngineerSession
from meshpipeline.sandbox import picture_jail

pytestmark = pytest.mark.skipif(not picture_jail.available()[0], reason="this machine cannot lock a script down")

LOOK = "for i in range(3):\n    print('row', i, 'of what I see')"
ALL = "\nit printed:\nrow 0 of what I see\nrow 1 of what I see\nrow 2 of what I see"
WORDS = "so nothing of the part changed and it counts as a look, not as a fix" + ALL


@pytest.fixture(scope="module")
def flow(tmp_path_factory):
    run = tmp_path_factory.mktemp("flow")
    b = _base(run)
    shutil.rmtree(b / "case" / "constant" / "polyMesh")
    (run / "part.step").write_text("")
    return run, steep_over_the_layers(b / "case").tolist()


def _session(run, route):
    s = EngineerSession.__new__(EngineerSession)
    s.dir, s.caps, s.t = run, SimpleNamespace(stall_s=600.0), {"mode": "talk"}
    s.s = {"builds": {"b1": {"controls": list(CONTROLS)}}, "controls": list(CONTROLS), "engine": route.name}
    s._route, s._checker = lambda: route, lambda: SimpleNamespace(review=lambda c: ([], []))
    s._add = lambda c: s.s["controls"].append(c) or {"set": "C2"}
    return s


@pytest.mark.parametrize("route", flow_routes())
def test_on_every_flow_route_a_look_is_a_look_and_all_it_printed_comes_back(route, flow):
    run, at = flow
    r = flow_routes()[route](run / "part.step", 1.0, threads=1)
    s, case = _session(run, r), run / "builds" / "b1" / "case"
    was = _hash(case)
    ask = lambda code: {"base": "b1", "tool": "script", "where": {"point": at, "radius_mm": 8.0}, "args": {"code": code}}  # noqa: E731
    for got in (s._t_rework_region(ask(LOOK), None), s._mend_finished({"op": "rework", **ask(LOOK)})):
        assert set(got) == {"ran"} and WORDS in got["ran"] and "b1 is as it was" in got["ran"], got
        assert "worth a build" not in got["ran"] and "not done" not in got["ran"]
    got = s._t_rework_region(ask(LOOK + "\nGONE = SPOT['cells']"), None)
    assert "have no new cell on them" in got["refused"] and ALL in got["refused"], got
    assert s.s["controls"] == CONTROLS and "rebuild_decided" not in s.t and _hash(case) == was
