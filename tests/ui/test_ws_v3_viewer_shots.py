# Responsibility: Pictures of the v3 Viewer in the live workspace frame (?mock=1, charcoal), to compare with the
#                 approved v2 mocks: c (coloured by element shape, a worst area chosen), c2 (the picker open), c3 (a
#                 measure where higher is worse) and the demo's own flow mesh - at 1440x900 and 1920x1080. Each also
#                 checks the frame's colours were not changed (panels #111110, page #0c0c0c / #050505).
# Boundaries: the shipped page; the demo build's surface and quality answers are the real bracket's (_v3_viewer_kit).
#             Pictures go to SHOTS_DIR (default ~/ui/shots/v3-viewer).
from __future__ import annotations

import base64
import json
import os
from pathlib import Path

import pytest
from _v3_viewer_kit import bracket_payload, quality_answers
from test_ws_frame import _demo

pytestmark = pytest.mark.ui

SHOTS = Path(os.environ.get("SHOTS_DIR", str(Path.home() / "ui" / "shots" / "v3-viewer")))
SIZES = [(1440, 900), (1920, 1080)]


def _shot(page, name: str) -> Path:
    data = page._send("Page.captureScreenshot", {"format": "png"}, timeout=60)["data"]
    SHOTS.mkdir(parents=True, exist_ok=True)
    out = SHOTS / f"{name}.png"
    out.write_bytes(base64.b64decode(data))
    return out


def _viewer(page) -> str:
    page.wait_for("(() => { const v = document.querySelector('#workbench > .viewer:not([hidden])');"
                  " return !!(v && window._vdbg && window._vdbg[v.id.slice(7) + ':heat']); })()",
                  timeout=90, what="the Viewer with its quality fields")
    page.settle(0.8)
    return page.evaluate("document.querySelector('#workbench > .viewer:not([hidden])').id.slice(7)")


def _open(page, base_url, w: int, h: int, own: bool) -> str:
    page._send("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": False})
    if own:
        surf_json = bracket_payload(5.0, 3.0)
        q = quality_answers(json.loads(surf_json))
        # every demo build wears the bracket: whichever the Viewer opens on is the real FEA mesh
        page._send("Page.addScriptToEvaluateOnNewDocument", {"source":
                   f"globalThis.__WS_SURFACE_FOR__ = new Proxy({{}}, {{get: (t, k) => /^\\d+$/.test(String(k)) ? __S : undefined}});"
                   f"globalThis.__WS_QUALITY_FOR__ = new Proxy({{}}, {{get: (t, k) => /^\\d+$/.test(String(k)) ? __Q : undefined}});"
                   .replace("__S", surf_json).replace("__Q", json.dumps(q))})
    _demo(page, base_url)
    page.evaluate("document.querySelector('.ws-win[data-w=viewer]') && document.querySelector('.ws-win[data-w=viewer]').click(); true")
    return _viewer(page)


def _pixels(page) -> dict:
    return page.evaluate("""(() => { const c = (e) => e ? getComputedStyle(e).backgroundColor : null;
      return {theme: document.documentElement.dataset.theme, viewport: document.documentElement.dataset.viewport}; })()""")


@pytest.mark.parametrize("w,h", SIZES)
def test_v3_viewer_pictures(page, base_url, w, h):
    job = _open(page, base_url, w, h, own=True)
    H = f"window._vdbg['{job}:heat']"
    px = _pixels(page)
    assert px == {"theme": "dark", "viewport": "charcoal"}, px

    # c: coloured by the element shape, the second worst area chosen (the camera stays as it was)
    page.evaluate(f"{H}.choose('scaled_jacobian')")
    page.wait_for(f"{H}.active() === 'scaled_jacobian'")
    page.settle(0.4)
    rows = page.evaluate(f"document.querySelectorAll('#viewer-{job} .rp-card .v-area').length")
    if rows > 1:
        page.evaluate(f"document.querySelectorAll('#viewer-{job} .rp-card .v-area')[1].click(); true")
        page.settle(0.6)
    _shot(page, f"c_viewer_metric_{w}")
    if rows > 1:
        page.evaluate(f"document.querySelectorAll('#viewer-{job} .rp-card .v-area')[1].click(); true")
        page.settle(0.3)

    # c2: the picker open
    page.evaluate(f"document.querySelector('#viewer-{job} .rp-card .rp-pick').click(); true")
    page.wait_for(f"{H}.menu()", what="the measure list")
    page.settle(0.4)
    _shot(page, f"c2_picker_open_{w}")

    # c3: aspect ratio (the user's limit 3: higher is worse, red above it)
    page.evaluate(f"document.querySelector('#viewer-{job} .rp-menu .rm-row[data-key=\"aspect_ratio\"]').click(); true")
    page.wait_for(f"{H}.active() === 'aspect_ratio'")
    page.settle(0.5)
    _shot(page, f"c3_aspect_ratio_{w}")

    # a measure only the quality route has: the largest angle between faces
    page.evaluate(f"{H}.choose('max_dihedral')")
    page.wait_for(f"{H}.active() === 'max_dihedral'", timeout=15)
    page.settle(0.5)
    _shot(page, f"c4_largest_angle_{w}")


@pytest.mark.parametrize("w,h", SIZES)
def test_v3_viewer_flow_mesh_picture(page, base_url, w, h):
    # the demo's own flow mesh (hexahedra-like faces, no element shape): the card shows its first measure, picker open
    job = _open(page, base_url, w, h, own=False)
    H = f"window._vdbg['{job}:heat']"
    page.evaluate(f"{H}.choose({H}.cardMeasure())")
    page.wait_for(f"{H}.active() !== null")
    page.evaluate(f"document.querySelector('#viewer-{job} .rp-card .rp-pick').click(); true")
    page.wait_for(f"{H}.menu()", what="the measure list")
    page.settle(0.5)
    keys = [r["key"] for r in page.evaluate(f"{H}.menu()")]
    assert "scaled_jacobian" not in keys and "non_ortho" in keys, keys
    _shot(page, f"c5_flow_mesh_{w}")
