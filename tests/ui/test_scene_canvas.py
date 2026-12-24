# Responsibility: Prove the shared scene boot in a real browser - one render window per host with
#                 the light rig on it, the same light before and after a touch, one animation frame loop for every anchor, and a
#                 dispose() that actually gives the WebGL context back.
# Boundaries: no job, no payload and no API; it mounts the module on a bare div. It asserts the
#             module's own behaviour, pixels only for the light on the part.
from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from conftest import assert_clean

pytestmark = pytest.mark.ui

REPO = Path(__file__).parents[2]

# The scene's host: positioned, sized, and in the document, which is all mountCanvas asks of it.
_MOUNT = """(async () => {
  const { loadVtk } = await import('/static/js/viewer/scene/vtk_load.js');
  await loadVtk();
  const { mountCanvas } = await import('/static/js/viewer/scene/canvas.js');
  const { makeOverlay } = await import('/static/js/viewer/scene/overlay.js');
  const host = document.createElement('div');
  host.id = 'scene-host';
  host.style.cssText = 'position:relative;width:400px;height:300px';
  document.body.appendChild(host);
  const canvas = mountCanvas(host, {background: [0, 0, 0]});
  // a single point to look at, so the camera has something to frame and the overlay has
  // something to project
  const pd = vtk.Common.DataModel.vtkPolyData.newInstance();
  pd.getPoints().setData(Float32Array.from([0, 0, 0, 1, 0, 0, 0, 1, 0]), 3);
  pd.getPolys().setData(Uint32Array.from([3, 0, 1, 2]));
  const mp = vtk.Rendering.Core.vtkMapper.newInstance(); mp.setInputData(pd);
  const ac = vtk.Rendering.Core.vtkActor.newInstance(); ac.setMapper(mp);
  canvas.ren.addActor(ac);
  canvas.ren.resetCamera(); canvas.render();
  window._scene = {canvas, host, overlay: makeOverlay(canvas)};
  return true;
})()"""


def _mount(live) -> None:
    live.evaluate(_MOUNT, timeout=60)


def test_the_shared_boot_gives_one_lit_render_window(live):
    _mount(live)
    got = live.evaluate("""(() => {const s = window._scene;
      return {canvases: s.host.querySelectorAll('canvas').length,
              lights: s.canvas.ren.getLights().map(l => l.getIntensity()),
              kinds: s.canvas.ren.getLights().map(l => l.getLightType()),
              touched: s.canvas.touched,
              disposed: s.canvas.disposed(),
              size: s.canvas.apiRW.getSize()}; })()""")
    assert got["canvases"] == 1, "a mount must leave exactly one drawing surface on its host"
    # The rig on every scene: the light from where the user looks, a key, a fill and a faint rim, all of
    # them the camera's - and none that vtk made by itself, which moves wrongly at the first touch.
    rig = sorted(round(i, 3) for i in got["lights"])
    assert [0.14, 0.28, 0.62, 1] == rig, f"expected the rig alone, got intensities {rig}"
    assert set(got["kinds"]) == {"CameraLight"}, got["kinds"]
    assert got["touched"] is False
    assert got["disposed"] is False
    assert got["size"][0] > 0 and got["size"][1] > 0, "the render scale was never set"


# A cube seen from `dir`, its pixels, before the mouse has touched the scene or after a drag there and back.
_LIT = """(async () => {
  const s = window._scene, c = s.canvas, dir = __DIR__, V = window.vtk;
  if (!s.cube) {
    c.ren.removeAllViewProps();
    const src = V.Filters.Sources.vtkCubeSource.newInstance(), mp = V.Rendering.Core.vtkMapper.newInstance(), ac = V.Rendering.Core.vtkActor.newInstance();
    mp.setInputConnection(src.getOutputPort()); ac.setMapper(mp); c.ren.addActor(ac); s.cube = ac;
  }
  const look = () => { c.cam.setFocalPoint(0, 0, 0); c.cam.setPosition(...dir); c.cam.setViewUp(0, 0, 1); c.ren.resetCamera(); c.render(); };
  look();
  if (__TOUCH__) {
    const box = s.host.querySelector('canvas').getBoundingClientRect(), x = box.left + 200, y = box.top + 150;
    const ev = (t, dx) => new PointerEvent(t, {clientX: x + dx, clientY: y, button: 0, buttons: 1, bubbles: true, pointerId: 1, pointerType: 'mouse', isPrimary: true});
    const el = s.host.querySelector('canvas').parentElement, was = c.cam.getPosition().slice();
    el.dispatchEvent(ev('pointerdown', 0));
    for (const dx of [10, 25, 40]) { el.dispatchEvent(ev('pointermove', dx)); await new Promise(r => setTimeout(r, 40)); }
    el.dispatchEvent(ev('pointerup', 40));
    s.turned = Math.hypot(...c.cam.getPosition().map((v, i) => v - was[i]));
    look();
  }
  const shot = c.apiRW.captureNextImage('image/png'), im = new Image();
  c.render(); im.src = await shot; await im.decode();
  const cv = document.createElement('canvas'); cv.width = im.width; cv.height = im.height;
  const g = cv.getContext('2d'); g.drawImage(im, 0, 0);
  const d = g.getImageData(0, 0, im.width, im.height).data, out = [];
  for (let i = 0; i < d.length; i += 4 * 97) out.push(d[i], d[i + 1], d[i + 2]);
  return {px: out, turned: s.turned || 0};
})()"""


def test_the_part_is_lit_the_same_before_and_after_a_touch_and_from_every_side(live):
    """The first drag used to throw one light off: the shading jumped, and from below the part went near black."""
    _mount(live)

    def seen(direction, touch):
        got = live.evaluate(_LIT.replace("__DIR__", str(direction)).replace("__TOUCH__", str(touch).lower()), timeout=60)
        return np.array(got["px"], dtype=float).reshape(-1, 3), got["turned"]
    front, below = [1, -1, 0.7], [1, -1, -0.7]
    before, _ = seen(front, False)
    after, turned = seen(front, True)
    assert turned > 0.01, "the drag did not turn the part, so nothing was tried"
    assert np.ptp(before) > 60, "nothing lit was drawn"
    assert np.abs(before - after).max() <= 1, "the first touch changed the light"
    under, _ = seen(below, True)
    assert under.max() > 0.8 * after.max(), (under.max(), after.max())


def test_the_headlight_alone_is_still_available(live):
    """`lights:false` is the escape hatch: a caller that wants vtk's default keeps it."""
    _mount(live)
    lights = live.evaluate("""(async () => {
      const { mountCanvas } = await import('/static/js/viewer/scene/canvas.js');
      const h = document.createElement('div');
      h.style.cssText = 'position:relative;width:200px;height:150px';
      document.body.appendChild(h);
      const c = mountCanvas(h, {lights: false});
      const n = c.ren.getLights().map(l => l.getIntensity());
      c.dispose(); h.remove(); return n; })()""", timeout=30)
    # vtk's own headlight and nothing else: none of the rig's three intensities
    assert not ({0.62, 0.28, 0.14} & {round(i, 3) for i in lights}), lights


def test_a_press_on_the_canvas_takes_the_camera_but_a_press_on_furniture_does_not(live):
    _mount(live)
    got = live.evaluate("""(() => {const s = window._scene, out = {};
      const fire = (el) => el.dispatchEvent(new PointerEvent('pointerdown', {bubbles: true}));
      const tool = document.createElement('button'); tool.className = 'vt';
      s.host.appendChild(tool);
      fire(tool); out.afterFurniture = s.canvas.touched;
      fire(s.host.querySelector('canvas')); out.afterCanvas = s.canvas.touched;
      return out; })()""")
    assert got["afterFurniture"] is False, "a press on an on-canvas control is not an orbit"
    assert got["afterCanvas"] is True


def test_the_resize_policy_reframes_until_the_user_takes_the_camera(live):
    _mount(live)
    got = live.evaluate("""(async () => {const s = window._scene, out = {};
      let fits = 0; s.canvas.fit = () => { fits++; };
      const settle = () => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(
        () => setTimeout(r, 60))));
      await settle(); fits = 0;
      s.host.style.width = '520px'; await settle();
      out.untouched = fits;
      s.canvas.touched = true; fits = 0;
      s.host.style.width = '360px'; await settle();
      out.touched = fits;
      return out; })()""", timeout=30)
    assert got["untouched"] >= 1, "a size change must re-frame while the camera is untouched"
    assert got["touched"] == 0, "once the user has the camera, a size change must not re-frame"


def test_one_loop_places_every_anchor_and_ends_with_the_last_one(live):
    _mount(live)
    got = live.evaluate("""(async () => {const s = window._scene, out = {};
      const el = document.createElement('div');
      el.style.position = 'absolute'; s.host.appendChild(el);
      const off = s.overlay.anchor(el, () => [0.3, 0.3, 0]);
      const frame = () => new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)));
      await frame(); await frame();
      out.running = s.overlay.running();
      out.count = s.overlay.count();
      out.left = el.style.left; out.top = el.style.top; out.shown = el.style.display;
      // a point behind the camera is hidden, not placed off the edge
      const behind = document.createElement('div'); s.host.appendChild(behind);
      const offBehind = s.overlay.anchor(behind, () => [0, 0, 1e6]);
      s.overlay.tick();
      out.behind = behind.style.display;
      off(); offBehind();
      out.afterRelease = s.overlay.count();
      return out; })()""", timeout=30)
    assert got["running"] is True, "an anchored overlay must be running a frame loop"
    assert got["count"] == 1
    assert got["shown"] == "", "an anchor in front of the camera is shown"
    assert got["left"].endswith("px") and got["top"].endswith("px")
    assert got["behind"] == "none", "a point outside the view must be hidden, not placed"
    assert got["afterRelease"] == 0


def test_the_loop_stops_when_the_canvas_is_disposed(live):
    """The leak this replaces: four loops stopped only on `!document.body.contains(host)`, and
    openViewer HIDES a previous viewer rather than removing it - so the loop ran forever."""
    _mount(live)
    got = live.evaluate("""(async () => {const s = window._scene, out = {};
      let placed = 0;
      const el = document.createElement('div'); s.host.appendChild(el);
      s.overlay.anchor(el, () => { placed++; return [0, 0, 0]; });
      const frame = () => new Promise(r => requestAnimationFrame(() => setTimeout(r, 0)));
      await frame(); await frame();
      out.ranWhileLive = placed > 0;
      // the host STAYS in the document, exactly as a hidden viewer's does
      s.canvas.dispose();
      await frame(); await frame();
      const after = placed;
      await frame(); await frame();
      out.stillRunning = placed > after;
      return out; })()""", timeout=30)
    assert got["ranWhileLive"] is True
    assert got["stillRunning"] is False, (
        "the overlay kept projecting after its context was released - this is the leak")


def test_dispose_releases_the_context_and_is_idempotent(live):
    _mount(live)
    got = live.evaluate("""(() => {const s = window._scene, out = {};
      const gl = s.canvas.apiRW.get3DContext();
      out.first = s.canvas.dispose();
      out.second = s.canvas.dispose();
      out.disposed = s.canvas.disposed();
      out.canvases = s.host.querySelectorAll('canvas').length;
      out.lost = gl.isContextLost();
      // a render after dispose is a no-op rather than a throw
      let threw = false; try { s.canvas.render(); } catch (e) { threw = true; }
      out.threw = threw;
      return out; })()""")
    assert got["first"] is True and got["second"] is False, "dispose must be idempotent"
    assert got["disposed"] is True
    assert got["canvases"] == 0, "the drawing surface must be off the host after dispose"
    assert got["lost"] is True, "the WebGL context was not actually given back"
    assert got["threw"] is False
    assert_clean(live, "the scene module")


def test_dispose_is_called_only_by_a_view_that_owns_its_scene():
    """Tearing a scene down under a running render is the danger, so only a view that owns its
    canvas, and stops its own drawing first, may call `dispose()`: the parts checklist's 3D view
    (parts_view.js stops its overlay, then disposes), and the mesh viewer when the rest of a mesh does
    not come. Other code releases that view through the view's own `dispose`, never the canvas directly."""
    allowed = {"apps/console/public/static/js/viewer/parts_view.js", "apps/console/public/static/js/viewer/repair_view.js",
               "apps/console/public/static/js/viewer/viewer.js"}
    callers = []
    for path in sorted((REPO / "apps" / "console" / "public" / "static" / "js").rglob("*.js")):
        rel = path.relative_to(REPO).as_posix()
        if path.name == "canvas.js" or rel in allowed:
            continue
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if "canvas.dispose()" in line:
                callers.append(f"{rel}:{n}: {line.strip()}")
    assert not callers, (
        "mountCanvas().dispose() is called from outside a view that owns its scene:\n  "
        + "\n  ".join(callers))
    for owner in ("parts_view.js", "viewer.js"):
        text = (REPO / "apps/console/public/static/js/viewer" / owner).read_text().replace("; ", ";")
        assert text.count("canvas.dispose()") == text.count("overlay.stop();canvas.dispose()") > 0, (
            f"{owner} must stop drawing before it disposes")


def test_a_wheel_zoom_takes_the_camera_so_a_resize_does_not_throw_it_away(live):
    """ZOOM IS A CAMERA MOVE MADE WITHOUT PRESSING ANYTHING. Keying "the user has taken the
    camera" to pointerdown alone meant a wheel-only close-up survived until the next resize and
    then vanished - and a resize is not rare here, because the conversation drawer toggles one."""
    _mount(live)
    got = live.evaluate("""(() => {const s = window._scene, out = {};
      const wheel = (el) => el.dispatchEvent(new WheelEvent('wheel', {bubbles: true, deltaY: -120}));
      const tool = document.createElement('button'); tool.className = 'vt';
      s.host.appendChild(tool);
      wheel(tool); out.afterFurniture = s.canvas.touched;
      wheel(s.host.querySelector('canvas')); out.afterCanvas = s.canvas.touched;
      return out; })()""")
    assert got["afterFurniture"] is False, (
        "a scroll over a control scrolls that control's own content and says nothing about the part")
    assert got["afterCanvas"] is True, "a wheel zoom on the part is the user taking the camera"
