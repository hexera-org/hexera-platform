# Responsibility: Verify on the FEA stage in a real browser that the stage says nothing of what the part is meshed as (Areen,
# 22 Dec: solid, thin sheet, a mix and 2D are a setting on the card): no row, pick, legend or drawing, whatever an older
# confirmation or view says, and the part goes on by itself sending no such choice. Its helpers open a stage for the other
# stage tests.
# Boundaries: the skin is built through the worker's own code from a tube made here; the FEA view is the server's shape,
# built here. Only the network is stood in for.
from __future__ import annotations

import json

import pytest
from conftest import assert_clean
from test_geometry_stage_open_ends import R_IN, R_OUT, _skin, _tube

pytestmark = pytest.mark.ui


def _check(**fea) -> dict:
    # the API names the stage once the user said the purpose (api/v1/geometry: fea_check.stage_route) - an FEA check
    # always carries route "fea"; with none, the watch waits for the user's words and opens no stage
    return {"status": "ready", "named": True, "skin": True, "route": "fea", "pictures": [], "proposal": {
        "part": "tube", "input_kind": "body-surface", "size_mm": [300.0, 100.0, 100.0], "unit": "mm",
        "unit_basis": "file", "notes": [], "openings": [], "faces": [], "holes": []},
        "fea": {"question": "Is this your part and are the units right?", "bodies": 1, "clean": True,
                "clean_summary": "watertight", "single_part_only": "", "can_proceed": True,
                "measure": {"measured": True, "basis": "cad", "thickness_min_mm": 8.0, "thickness_face": "Face_1",
                            "hot_spots": [], "counts": {}, "more": 0, "summary": "no hot spots", "notes": []},
                **fea}}


def _open(live, sid: str, check: dict, go: bool = False) -> None:
    check = {**check, "go": go} if go else check
    live.evaluate("""(async () => {
      const SKIN = __SKIN__, CHECK = __CHECK__;
      const real = window.fetch.bind(window);
      const json = (x) => Promise.resolve(new Response(JSON.stringify(x), {status: 200, headers: {'Content-Type': 'application/json'}}));
      window.fetch = (u, o) => String(u).includes('/geometry/__S__/check/skin') ? json(SKIN)
        : real(u, o);
      window.__confirmed = window.__confirmed || {};
      const { openGeometryStage } = await import('/static/js/viewer/geometry_stage.js');
      window.__stages = window.__stages || {};
      window.__stages['__S__'] = await openGeometryStage('__S__', CHECK,
        async (body) => { window.__confirmed['__S__'] = body; return {message: 'ok'}; },
        {anchorEl: document.getElementById('stage'), fallback: () => { window.__fellBack = true; }});
    })()""".replace("__SKIN__", json.dumps(_skin(_tube(R_OUT, R_IN)))).replace("__CHECK__", json.dumps(check))
                  .replace("__S__", sid), timeout=60)
    live.wait_for(f"window._vdbg && window._vdbg['gstage:{sid}']", timeout=90, what="the FEA stage to initialise")


def _proceed(live, sid: str) -> dict:
    """The confirmation the stage sent by itself (opened with `go`): nothing on the panel is pressed."""
    live.wait_for(f"window.__confirmed['{sid}']", timeout=20, what="the part to go on by itself")
    return live.evaluate(f"window.__confirmed['{sid}']")


def test_the_stage_says_nothing_of_what_the_part_is_meshed_as(live):
    # (an older version's view and confirmation, which said a shell: this page draws none of it)
    sid = "feaplain"
    older = {"shell": {"question": "Mesh as", "state": "ready", "mesh_as": "shell", "label": "Shell", "overlay": True}}
    _open(live, sid, _check(**older), go=True)
    body = _proceed(live, sid)
    assert not [k for k in body if "mesh_as" in k or "shell" in k]
    live.evaluate(f"window.__stages['{sid}'].update({json.dumps(dict(_check(**older), confirmed={'fea_mesh_as': 'shell'}))})")
    said = live.evaluate(f"document.querySelector('#gstage-{sid} .fea-panel').textContent").lower()
    assert "shell" not in said and "sheet" not in said and "mesh as" not in said
    assert not live.evaluate(f"window.__stages['{sid}'].awaitsSurface()")
    assert_clean(live, "a plain FEA stage")
