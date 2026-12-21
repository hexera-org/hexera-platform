// Responsibility: THE OPEN GAP of a scene the chat and the part panel lie over (Areen, 18 Dec: the see-through chat;
//                 21 Dec: the part panel floats over the render as on the mesh view). Once a part is shown in the
//                 workspace, the canvas runs under the chat, which is a veil over it, and under the panel, a glass card;
//                 the part is framed in the room between them, never behind either. The camera's window centre is moved
//                 by half their difference, and the fit is made for the open gap's shape - as the mesh viewer does
//                 (viewer.js seenInset).
// Boundaries: it moves the camera's window centre only and tells the caller the gap's aspect; picking and the screen
//             positions go through vtk's own projection, which includes that centre. With nothing over the canvas
//             (the chat folded, the panel folded, their own columns, a narrow window) the centre is the canvas's own.

/** How far, in CSS pixels, the chat (#stage) lies over the left of `host`; 0 when it does not. */
export function chatInset(host) {
  const c = host && host.getBoundingClientRect();
  if (!(c && c.width > 0 && c.height > 0)) return 0;
  const st = document.getElementById("stage");
  if (!st || st.hidden) return 0;
  const b = st.getBoundingClientRect(), cs = getComputedStyle(st);
  if (!(b.width > 0 && b.height > 0) || cs.display === "none" || cs.visibility === "hidden") return 0;
  if (!(b.bottom > c.top + 1 && b.top < c.bottom - 1 && b.left <= c.left + 1 && b.right > c.left)) return 0;
  const il = Math.min(b.right, c.right) - c.left;
  return c.width - il < 120 ? 0 : il;   // (no room beside it worth framing in: the canvas's own middle)
}

/** How far, in CSS pixels, the stage's own panel (the viewer's `.v-bar`) lies over the right of `host`; 0 when it does
 *  not (folded, hidden, or in a column of its own beside the canvas). */
export function panelInset(host) {
  const c = host && host.getBoundingClientRect();
  if (!(c && c.width > 0 && c.height > 0)) return 0;
  const box = host.parentElement, bar = box && box.querySelector(":scope > .v-bar");
  if (!bar || bar.hidden) return 0;
  const b = bar.getBoundingClientRect(), cs = getComputedStyle(bar);
  if (!(b.width > 0 && b.height > 0) || cs.display === "none" || cs.visibility === "hidden") return 0;
  if (!(b.bottom > c.top + 1 && b.top < c.bottom - 1 && b.right >= c.right - 24 && b.left < c.right)) return 0;
  return c.right - Math.max(b.left, c.left);
}

/** [left, right]: the chat's and the panel's insets over `host`, [0, 0] when the gap between them is too narrow to
 *  frame in (as viewer.js seenInset: under a quarter of the canvas). */
export function gapInsets(host) {
  const W = (host && host.clientWidth) || 1;
  const il = chatInset(host), ir = panelInset(host);
  return W - il - ir < 0.25 * W ? [il, 0] : [il, ir];
}

/** Keep `cam` centred on the open gap of `host`, now and as the chat or the panel moves (a width, a fold, the window).
 *  Returns { aspect() - the gap's width / height for a fit, which also sets the centre; stop() }. */
export function keepGap(host, cam, apiRW, render) {
  const W = () => host.clientWidth || 1;
  const centre = () => {
    const [il, ir] = gapInsets(host), want = (ir - il) / W();
    const now = cam.getWindowCenter();
    if (Math.abs(now[0] - want) > 1e-4 || now[1] !== 0) cam.setWindowCenter(want, 0);
    return il + ir;
  };
  const aspect = () => {
    const covered = centre(), w = W(), s = apiRW && apiRW.getSize && apiRW.getSize();
    return s && s[0] > 0 && s[1] > 0 ? (s[0] * (w - covered)) / w / s[1] : 1;
  };
  let raf = 0;
  const app = document.getElementById("app");
  const again = () => {
    if (!host.isConnected) { stop(); return; }
    if (raf) return;
    raf = requestAnimationFrame(() => {
      raf = 0;
      const was = cam.getWindowCenter()[0];
      centre();
      if (cam.getWindowCenter()[0] !== was) render();
    });
  };
  const mo = app && typeof MutationObserver === "function" ? new MutationObserver(again) : null;
  if (mo) mo.observe(app, { attributes: true, attributeFilter: ["class", "style"] });
  window.addEventListener("resize", again);
  function stop() { if (mo) mo.disconnect(); window.removeEventListener("resize", again); }
  return { aspect, stop };
}
