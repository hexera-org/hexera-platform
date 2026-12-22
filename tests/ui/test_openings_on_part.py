# Responsibility: Verify that the openings of a flow through a part are changed on the part itself (Areen, 22 Dec: "you can
#   add inlets and outlets, they snap on, you can remove them"), on a pipe, a manifold with four outlets and a valve body
#   the part check really read: the toolbar's Add opening outlines the hole under the pointer and a click snaps to it; a
#   sticker's menu turns, renames and removes it; Undo brings it back; and each change is kept by the real server code -
#   over the check's reading, under what Opus sets later - recorded as the run's patches, and told to Opus once.
# Boundaries: the page over real mouse and key events; the confirm route with the session, the store and the database
#   stood in for (tests/unit/api/test_chatflow_upload_check.part); no model, no mesher.
from __future__ import annotations

import asyncio
import json
import time
from types import SimpleNamespace

import _flow_parts as FP
import pytest
from _shots import screenshot, set_viewport
from conftest import assert_clean
from fastapi import HTTPException
from tests.unit.api.test_chatflow_upload_check import SAID, SID, part  # noqa: F401 - the route's fixture

from meshpipeline.api.v1 import geometry as route
from meshpipeline.application import card_part as CARD
from meshpipeline.application import engineer_chat as EC
from meshpipeline.application import geometry_check as GC
from meshpipeline.application import plan_record as PLAN
from meshpipeline.application import purpose_map as pm
from meshpipeline.engineer.ws_tools import stage_inputs as SI

pytestmark = pytest.mark.ui
S = str(SID)
H = f"window._vdbg['gstage:{S}']"


class Stage:
    """The page's stage over the real confirm route: what the page sends is answered by route.confirm_check, and the
    check it reads is the one the server keeps."""

    def __init__(self, live, session, store):
        self.live, self.session, self.store, self.bodies = live, session, store, []

    def serve(self, wait: float = 6.0) -> int:
        """Answer what the page has sent (waiting for it), as the server does; how many."""
        n, end = 0, time.time() + wait
        while time.time() < end:
            asks = self.live.evaluate("(window.__asks || []).splice(0)")
            for a in asks:
                self.bodies.append(a["body"])
                try:
                    out = asyncio.run(route.confirm_check(SID, route.ConfirmIn(**a["body"]), "alice", "org-1"))
                    self.live.evaluate(f"window.__answers[{a['n']}].ok({json.dumps(out)})")
                except HTTPException as exc:
                    self.live.evaluate(f"window.__answers[{a['n']}].no(new Error({json.dumps(str(exc.detail))}))")
                n += 1
            if n and not self.live.evaluate("(window.__asks || []).length"):
                self.live.settle(0.6)
                if not self.live.evaluate("(window.__asks || []).length"):
                    return n
            time.sleep(0.05)
        return n

    def poll(self) -> None:
        """The page reads the check again, as its watch does."""
        got = GC.served_for_opus(S, GC.read_check(S))
        self.live.evaluate(f"window.__stage.update({json.dumps({**got, 'opus': True})})")

    def ev(self, js: str):
        return self.live.evaluate(js)

    def stickers(self) -> list[str]:
        self.ev(f"{H}.render(); {H}.visible()")
        return sorted(self.ev(f"""[...document.querySelectorAll('#gstage-{S} .gc-pin')].filter(e => e.style.display !== 'none')
                                 .map(e => e.textContent)"""))

    def patches(self) -> dict[str, str]:
        """The openings the card gives the run: its one record's."""
        return {p["name"]: p["type"] for p in self.run_patches() if p["type"] != "wall"}

    @staticmethod
    def run_patches() -> list[dict]:
        return CARD.patches_of(GC.read_check(S)["proposal"])

    def at(self, xyz_mm) -> tuple[float, float]:
        x, y = self.ev(f"{H}.screenOf({json.dumps([v / 1000 for v in xyz_mm])})")
        return x, y

    def press_sticker(self, oid: int) -> None:
        x, y = self.ev(f"""(() => {{ const e = [...document.querySelectorAll('#gstage-{S} .gc-pin')]
          .find(e => e.textContent.split(' ')[0] === '{oid}'), r = e.getBoundingClientRect();
          return [r.left + r.width / 2, r.top + r.height / 2]; }})()""")
        self.live.click(x, y)
        assert self.ev(f"{H}.port()") == oid

    def press(self, sel: str) -> None:
        x, y = self.ev(f"""(() => {{ const r = document.querySelector('#gstage-{S} {sel}').getBoundingClientRect();
          return [r.left + r.width / 2, r.top + r.height / 2]; }})()""")
        self.live.click(x, y)

    def camera(self) -> list[float]:
        return self.ev(f"[...{H}.camera(), ...{H}.cam().getFocalPoint()]")

    def told(self) -> str:
        """What Opus is told at the start of its next turn."""
        self.opus = getattr(self, "opus", SimpleNamespace(session_id=S, purpose="cfd", s={}, t={}))
        return SI.openings_changed_by_user(self.opus) or ""


@pytest.fixture
def stage(live, part, monkeypatch):  # noqa: F811
    make, _turns, _queued = part

    def _open(name: str, reload: bool = False) -> Stage:
        session, store = make()
        session.messages = pm.with_route_set([{"role": "user", "content": SAID}], "internal_cfd")
        assert EC.owns(session) and PLAN.OF_FLOW["internal"] == PLAN.INTERNAL
        facts, skin = (json.loads(x) for x in FP.read(name))
        opus = {"analysis": PLAN.INTERNAL, "flow": "internal"}
        vision = {"part": name, "openings": [], "confidence": 0.8}
        proposal = GC._proposal(json.loads(json.dumps(facts)), dict(vision), words="", opus=opus)
        # (Opus took the suggested roles)
        opus[SI.INPUTS] = {"openings": {str(o["id"]): {"role": o["role"]} for o in proposal["openings"]}}
        proposal = GC._proposal(json.loads(json.dumps(facts)), dict(vision), words="", opus=opus)
        record = {"status": "ready", "named": True, "written_at": 1.0, "facts": facts, "vision": vision,
                  "proposal": proposal, "purpose_text": "", "opus_stage": opus, "snapshots": []}
        for key, v in (("scout.json", record), (GC.OPUS_STAGE, opus)):
            store.objects[GC.check_object_key(S, key)] = json.dumps(GC.jsonable(v)).encode()
        set_viewport(live)
        live.evaluate("""(async () => {
          const SKIN = __SKIN__, CHECK = __CHECK__, real = window.fetch.bind(window);
          window.fetch = (u, o) => String(u).includes('/geometry/__S__/check/skin')
            ? Promise.resolve(new Response(JSON.stringify(SKIN), {status: 200, headers: {'Content-Type': 'application/json'}}))
            : String(u).includes('/geometry/__S__/') ? Promise.resolve(new Response('{}', {status: 404})) : real(u, o);
          window.__asks = []; window.__answers = [];
          const ask = (body) => new Promise((ok, no) => { window.__asks.push({n: window.__answers.length, body});
            window.__answers.push({ok, no}); });
          const { openGeometryStage } = await import('/static/js/viewer/geometry_stage.js');
          window.__stage = await openGeometryStage('__S__', CHECK, ask,
            {anchorEl: document.getElementById('stage'), amendMs: 50, amend: (_s, body) => ask({...body, amend: true})});
        })()""".replace("__SKIN__", json.dumps(skin)).replace("__CHECK__", json.dumps(
            {**record, "skin": True, "pictures": [], "opus": True, **({"confirmed": {"openings": []}} if reload else {})})).replace("__S__", S), timeout=60)
        live.wait_for(f"window._vdbg && {H}", timeout=90, what="the part to be drawn")
        got = Stage(live, session, store)
        assert got.serve(2.0 if reload else 6.0) == (0 if reload else 1), "the check goes on by itself, once"
        return got
    yield _open
    live.evaluate("window.__stage && window.__stage.release()")


def test_a_pipe_its_ends_are_turned_and_renamed_on_their_stickers(stage, live):
    st = stage("pipe")
    assert st.stickers() == ["1 inlet", "2 outlet"] and st.patches() == {"inlet": "inlet", "outlet": "outlet"}
    assert st.told() == "", "nothing changed: nothing said"
    seen, cam = st.ev(f"getComputedStyle(document.querySelector('#gstage-{S} .gc-panel')).display"), st.camera()
    assert seen == "none", "no panel"
    st.press_sticker(1)
    screenshot(live, "ports_pipe_menu.png")
    st.press(".gc-port [data-v=outlet]")
    assert st.serve() and st.ev(f"document.querySelector('#gstage-{S} .gc-port-name').value") == "outlet_2"
    live.press("Escape", code="Escape", vk=27)
    st.press_sticker(2)
    st.press(".gc-port [data-v=inlet]")
    st.press(".gc-port-name")
    live.evaluate(f"document.querySelector('#gstage-{S} .gc-port-name').select()")
    live.evaluate("document.execCommand('insertText', false, 'coolant in')")
    live.press("Enter", code="Enter", vk=13)
    assert st.serve() and st.ev(f"{H}.port()") is None
    assert st.stickers() == ["1 outlet_2", "2 coolant in (inlet)"] or st.stickers() == ["1 outlet_2", "2 coolant in"], st.stickers()
    assert st.patches() == {"outlet_2": "outlet", "coolant in": "inlet"}
    assert st.camera() == cam, "an edit never moves the camera"
    # every read of the check after that says the same
    st.poll()
    assert st.stickers()[0] == "1 outlet_2" and st.patches() == {"outlet_2": "outlet", "coolant in": "inlet"}
    # Opus is told once, and its stage facts say whose they are
    said = st.told()
    assert "is now the outlet" in said and "is now the inlet" in said and st.told() == ""
    facts = SI.stage_text(GC.read_check(S)["proposal"])
    assert facts.count("set by the user on the part") == 2, facts
    screenshot(live, "ports_pipe_after.png")
    assert_clean(live, "the pipe's openings changed on the part")


def test_a_change_after_the_page_was_loaded_again_is_sent_too(stage, live):
    st = stage("pipe", reload=True)
    st.press_sticker(1)
    st.press(".gc-port [data-v=outlet]")
    assert st.serve() and st.patches() == {"outlet_2": "outlet", "outlet": "outlet"}
    assert_clean(live, "an opening changed after a reload")


def test_a_manifold_an_outlet_is_removed_undone_removed_and_snapped_back_on(stage, live, monkeypatch):
    st = stage("manifold")
    first = {"inlet": "inlet", **{f"outlet_{k}": "outlet" for k in range(1, 5)}}
    assert st.patches() == first
    cam = st.camera()
    screenshot(live, "ports_manifold_open.png")
    st.press_sticker(3)
    st.press(".gc-port-x")
    assert st.serve() and st.patches() == {k: v for k, v in first.items() if k != "outlet_2"}
    assert st.ev(f"{H}.said()") == "Removed outlet_2Undo" and len(st.stickers()) == 4
    screenshot(live, "ports_manifold_removed.png")
    st.press(".gc-said-line button")
    assert st.serve() and st.patches() == first and len(st.stickers()) == 5
    # removed again, and put back by the toolbar: the hole is outlined under the pointer, the click snaps to it
    st.press_sticker(3)
    st.press(".gc-port-x")
    st.serve()
    st.press(".vt-switch[data-switch=opening]")
    assert st.ev(f"{H}.adding()") and st.ev(f"{H}.said()") == "Click a hole or its rim"
    x, y = st.at([170, 0, 70])
    live._send("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": x, "y": y})
    live.wait_for(f"{H}.aimed() !== null", timeout=10, what="the hole under the pointer to be outlined")
    aimed = st.ev(f"{H}.aimed()")
    assert aimed["drawn"] and abs(aimed["d"] - 15.97) < 0.1 and abs(aimed["at"][0] - 170) < 0.1, aimed
    screenshot(live, "ports_manifold_aim.png")
    live.click(x, y)
    assert st.ev(f"{H}.adding()") is False and st.ev(f"{H}.port()") == 3, "its menu opens on it"
    assert st.serve() and st.patches() == first
    # a second inlet: one of the outlets turned
    st.press(".gc-port [data-v=inlet]")
    st.serve()
    assert st.patches() == {"inlet": "inlet", "inlet_2": "inlet", "outlet_1": "outlet", "outlet_3": "outlet",
                            "outlet_4": "outlet"}
    assert st.camera() == cam
    near = {p["name"]: p["near_mm"] for p in st.run_patches() if p.get("near_mm")}
    assert near["inlet_2"] == pytest.approx([170, 0, 70], abs=0.1)
    # OPUS'S LATER CHANGE, from the user's words, wins over theirs; a read of the check then shows it
    from meshpipeline.application import card_rule as CR
    monkeypatch.setattr(CR, "quoted", lambda session, said: "")
    out = SI.set_stage_openings(SimpleNamespace(session_id=S, t={}), {
        "said": "the second inlet is an outlet after all", "why": "turned", "openings": [
            {"id": 3, "role": "outlet", "name": "outlet_2"}]})
    assert out.get("kept"), out
    st.poll()
    st.serve()
    assert st.patches() == first and not [t for t in st.stickers() if "inlet_2" in t]
    assert "set by the user" not in SI.stage_text(GC.read_check(S)["proposal"]).split("#3 ")[1].split(";")[0]
    # ...and theirs after that wins again
    st.press_sticker(3)
    st.press(".gc-port-x")
    assert st.serve() and "outlet_2" not in st.patches()
    assert_clean(live, "the manifold's openings changed on the part")


def test_a_valve_body_a_drain_is_closed_and_an_added_place_is_sent_as_measured(stage, live):
    st = stage("valve")
    assert st.patches() == {"inlet": "inlet", "outlet_1": "outlet", "outlet_2": "outlet"}
    st.press_sticker(3)
    st.press(".gc-port-x")
    st.serve()
    assert st.patches() == {"inlet": "inlet", "outlet_1": "outlet"}
    # a place the check has no opening for: a flat side clicked is the face measured there, brought back as one
    before = len(GC.read_check(S)["proposal"]["openings"])
    o = st.ev(f"""(() => {{ const h = {H}; h.arm(true);
      const a = h.add([0.04, 0.01, 0.01], [1, 0, 0]); h.arm(false); return a; }})()""")
    assert o and st.serve()
    assert o["name"] in st.patches(), (o, st.patches())
    st.poll()
    assert len(GC.read_check(S)["proposal"]["openings"]) - before in (0, 1)
    assert any(t.startswith(f"{o['id']} ") for t in st.stickers())
    # a change that did not land says so on the part
    st.press_sticker(1)
    st.session.job_id = "run-1"
    st.press(".gc-port [data-v=outlet]")
    st.serve()
    live.wait_for(f"{H}.said().includes('already started')", timeout=10, what="the refusal to be said")
    st.session.job_id = None
    screenshot(live, "ports_valve_refused.png")
    live.console_errors_ok = True


#: the page after a run of this part: its mesh in the part's place, its plan's record in the chat, the card's requests
#: answered as api/v1/chat_card.py does (window.__card is the server's)
AFTER_A_RUN = """(async () => {
  const st = await import('/static/js/core/state.js'), json = (x) => new Response(JSON.stringify(x), {status: 200});
  st.set.sessionId('__S__'); st.set.opus(true); st.set.jobId('run-1');
  window.__card = __OVER__; window.__changes = [];
  const before = window.fetch;
  window.fetch = async (u, o) => {
    const m = /\\/chat\\/card\\/[^/]+(\\/change)?$/.exec(String(u));
    if (!m) return before(u, o);
    if (m[1]) { window.__changes.push(JSON.parse(o.body)); window.__card = __AGAIN__; }
    return json({card: window.__card, part_reading: null}); };
  const box = document.getElementById('gstage-__S__'), mesh = document.createElement('div');
  mesh.className = 'viewer'; mesh.id = 'viewer-run-1'; box.parentElement.appendChild(mesh); box.hidden = true;
  (await import('/static/js/shell/composer.js')).noteCard(window.__card);
})()"""


def test_after_a_run_the_part_comes_back_and_its_openings_are_changed_for_the_next_one(stage, live):
    from meshpipeline.application import card_form as CF
    from meshpipeline.application import card_rule as CR
    st = stage("pipe")
    first = st.patches()
    plan = {"id": "c_1", "revision": 3, "kind": "plan", "title": "Single mesh", "rows": [], "state": CR.APPROVED,
            "started": {"job_id": "run-1"}, "at": 1.0,
            "form": CF.plan_form({"engine": "bodyfit", "card_plan": "Hexahedra.", "controls": []}, purpose="cfd", flow="internal")}
    again = {**{k: v for k, v in plan.items() if k != "started"}, "id": "c_2", "revision": 1, "state": CR.WAITING}
    live.evaluate(AFTER_A_RUN.replace("__OVER__", json.dumps(CR.shown(plan, changeable=True)))
                  .replace("__AGAIN__", json.dumps(CR.shown(again))).replace("__S__", S))
    live.settle(0.4)
    here = f"document.getElementById('gstage-{S}').checkVisibility()"
    assert not st.ev(here) and not st.ev("document.querySelector('#live-card')?.checkVisibility() || false")
    # Change, on the record of what ran: the same plan waits again and the part is back
    live.evaluate("document.querySelector('#cc .lc-record .lc-link').click()")
    live.wait_for(f"{here} && document.querySelector('#live-card')?.checkVisibility()", what="the part and the card")
    live.settle(0.6)
    assert st.ev("window.__changes") == [{"id": "c_1", "revision": 3}]
    assert st.ev("document.querySelector('#live-card .lc-part').hidden"), "the part is on screen: nothing to show"
    # its openings are changed as before the first run, for the next one
    st.press_sticker(1)
    st.press(".gc-port [data-v=outlet]")
    assert st.serve()
    live.press("Escape", code="Escape", vk=27)
    st.press_sticker(2)
    st.press(".gc-port [data-v=inlet]")
    assert st.serve()
    live.press("Escape", code="Escape", vk=27)
    now = st.patches()
    assert sorted(first.values()) == sorted(now.values()) == ["inlet", "outlet"] and now != first, (first, now)
    assert "is now the outlet" in st.told()
    # the run's mesh opened again: the card offers the part, one click away
    live.evaluate(f"""document.getElementById('viewer-run-1').hidden = false;
      document.getElementById('gstage-{S}').hidden = true""")
    live.wait_for("!document.querySelector('#live-card .lc-part').hidden", what="Show the part")
    screenshot(live, "ports_after_a_run.png")
    live.evaluate("document.querySelector('#live-card .lc-part').click()")
    live.wait_for(f"{here} && document.querySelector('#live-card .lc-part').hidden", what="the part again")
    assert not live.page_errors, live.page_errors
