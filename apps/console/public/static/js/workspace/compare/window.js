// Responsibility: The Compare window: every ticked mesh side by side, as many as are ticked. The tree of the part's
// builds stands on the left (builds/tree.js, the same one as the Pipeline's) and its ticks are the only selector; Plot
// draws the same ones. Colour by, Lock cameras and Shared range (both on by default), one key. A click on a cell SELECTS
// that mesh (Areen, V2 21 Dec; one selected build, marked data-selected / aria-selected, said to whoever listens: the
// "hexera:compare-select" event and onSelect); Enter or "Open in Viewer" opens the selected one alone in the Viewer
// (registry.openInViewer). A view Opus opens (show({builds})) ticks its builds. THE PANEL (v3 e3): the selected mesh's
// details (deps.buildDetails, against the other builds compared) in a column on the right, drawn by panel.js, with
// Open in Viewer and Download; x or Escape closes it. A shape measure's shared key is the long thin bar of bar.js.
// MANY OR LARGE MESHES: tiles never get smaller than they can be read at, the grid scrolls instead; the 3D card holds
// only the tiles on screen and the row next to it; every mesh is read once (its range and worst value stay known, so the
// shared range and the key are over all of them) and the ones out of sight are let go past a share of this computer's
// memory, and read again when they are scrolled to.
// Boundaries: data comes only through the workspace API it is handed (gridSurface); the builds and their counts are the
// picker's; the meshes are drawn by grid.js in one WebGL context. Every state is drawn: nothing finished, none ticked,
// loading, a build that will not load (the others still show).

import { decodePatches, faceValues, measuresOf, worstOf } from "./payload.js";
import { flipFor, keyWindow, shapeRamp } from "./shape_ramp.js";
import { mountScene } from "./grid.js";
import { renderPanel } from "./panel.js";
import { drawShapeBar, markSelected } from "./bar.js";
import { mountMenu } from "../measures/menu.js";
import { mountKey } from "../measures/key.js";
import { colourValues, valueRange, unionRange, NO_VALUE, fmtValue, fmtCount } from "../measures/ramp.js";
import { MEASURES, scaled, displayUnit, metricMeta } from "../measures/defs.js";
import { bands, onBands } from "../measures/colour.js";
import * as picker from "../builds/picker.js";
import { createTree } from "../builds/tree.js";

/* Each build's size values in mm, whatever unit that build's mesh is in (FEA solids often ship metres). */
function unitScale(surf, m) {
  if (m.family !== "size") return 1;
  const md = metricMeta(surf, m.key);
  return displayUnit(m.key, md && md.unit).scale;
}

/** The smallest tile a mesh can be read in, and the shape a tile is best at (width over height). */
const MIN_W = 200, MIN_H = 150, SHAPE = 1.35, GAP = 8;
/** How many meshes are read at a time, and the bytes of read meshes kept: a share of this computer's own memory. */
const AT_ONCE = 3;
const KEPT_BYTES = ((typeof navigator !== "undefined" && navigator.deviceMemory) || 8) * 1e9 / 8;
const SIZE_ORDER = MEASURES.map((m) => m.key);

export const ICON = `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.2"><rect x="1.5" y="2.5" width="5.5" height="11" rx="1"/><rect x="9" y="2.5" width="5.5" height="11" rx="1"/></svg>`;

/** The builds a view names, without repeats or junk. */
export function pickBuilds(args) {
  const raw = (args && (args.builds || args.ref)) || [];
  const list = (Array.isArray(raw) ? raw : [raw]).map(Number).filter((n) => Number.isInteger(n) && n > 0);
  return [...new Set(list)];
}

/** The grid for n tiles in w x h px: {cols, rowH, scrolls}. The columns that give each part the most room, side by side
 *  unless fewer columns give clearly more; when the tiles would be too small to read, they keep their size and scroll. */
export function layoutFor(n, w, h) {
  const most = Math.max(1, Math.min(n, Math.floor((w + GAP) / (MIN_W + GAP))));
  const wide = (c) => (w - GAP * (c - 1)) / c, high = (c) => (h - GAP * (Math.ceil(n / c) - 1)) / Math.ceil(n / c);
  const room = (c) => Math.min(wide(c) / SHAPE, high(c)) * Math.sqrt(n / (c * Math.ceil(n / c)));   // (a row not full counts less)
  let cols = most;
  for (let c = most - 1; c >= 1; c--) if (room(c) > 1.25 * room(cols)) cols = c;
  if (n === 1 || high(cols) >= MIN_H) return { cols, rowH: Math.max(MIN_H, high(cols)), scrolls: high(cols) < MIN_H };
  return { cols: most, rowH: Math.max(MIN_H, wide(most) / SHAPE), scrolls: true };
}

/**
 * deps: { gridSurface(sid, n), buildDetails(sid, n, vs), currentPart(), openWindow(id, args), loadVtk() }
 */
export function compareWindow(deps) {
  let root = null, ctxNow = null, scene = null, offBands = null, offPick = null, tree = null, ro = null;
  // a tile opens that one build in the Viewer: the registry's one way (openInViewer), else the window
  const openOne = (n) => {
    if (deps.openInViewer) return deps.openInViewer(n);
    if (deps.openWindow) deps.openWindow("viewer", { builds: [n] });
    return null;
  };
  // nums: the ticked builds, in the grid's order; builds: the ones of them read (store entries)
  const state = { nums: [], builds: [], lock: true, shared: true, measure: null, selected: null, sid: null, broken: "" };
  // build number -> what was read of it: {n, measures, stats, bytes, patches, surf (both null once let go), error}
  const store = new Map();
  const loading = new Set(), coloured = new Map();
  let waiting = [], clock = 0;
  const selectFns = new Set();
  const label = (n) => picker.rowLabel(picker.groups(), n);
  // a build's short name, as its tile says it: a family's mesh by its own name ("Mesh 14"), a single build as "Build 2"
  const short = (n) => picker.meshLabel(picker.groups(), n) || label(n);

  function mount(el, ctx) {
    root = el; ctxNow = ctx;
    el.classList.add("wpl-win", "ws-cmp");
    el.innerHTML = `
      <header class="wpl-head ws-cmp-h">
        <h2 class="wpl-title ws-cmp-t">Compare</h2>
        <span class="ws-cmp-sp"></span>
        <span class="ws-cmp-colour"></span>
        <button type="button" class="ws-cmp-tg" data-t="lock" aria-pressed="true"><i></i>Lock cameras</button>
        <button type="button" class="ws-cmp-tg" data-t="shared" aria-pressed="true"><i></i>Shared range</button>
      </header>
      <div class="wpl-body">
        <div class="wpl-main ws-cmp-main">
          <div class="ws-cmp-body">
            <div class="ws-cmp-scroll"><div class="ws-cmp-grid" role="listbox" aria-label="Meshes compared"></div></div>
            <div class="ws-cmp-gl"></div>
            <p class="ws-cmp-empty" hidden></p>
          </div>
          <footer class="ws-cmp-key"></footer>
        </div>
        <aside class="ws-cmpp" aria-label="The selected mesh" hidden></aside>
      </div>`;
    tree = createTree({ ticks: true });
    q(".wpl-head").prepend(tree.btn);
    q(".wpl-body").prepend(tree.nav);
    tree.attach(q(".wpl-body"));
    el.querySelectorAll(".ws-cmp-tg").forEach((b) => {
      b.onclick = () => {
        const on = b.getAttribute("aria-pressed") !== "true";
        b.setAttribute("aria-pressed", String(on));
        if (b.dataset.t === "lock") { state.lock = on; if (scene) scene.setLocked(on); }
        else { state.shared = on; paint(); }
      };
    });
    offBands = onBands(() => paint());
    // THE SELECTED MESH: a click on a cell picks it (bindSelect), Enter or the button opens it, Escape lets it go. The
    // window takes focus on a pick (never scrolled), so Enter is heard while it has it
    el.tabIndex = -1;
    el.addEventListener("keydown", (e) => {
      const t = e.target && e.target.closest ? e.target : null;
      // Escape from anywhere in the window but a field or an open list (the panel's own buttons included) lets it go
      if (e.key === "Escape" && state.selected != null && !(t && t.closest("input, select, textarea, .ws-menu"))) {
        e.preventDefault(); select(null); return;
      }
      if (t && t.closest("button, a, input, select, textarea, [role=checkbox]")) return;
      if (e.key === "Enter" && state.selected != null) { e.preventDefault(); openSelected(); }
    });
    bindSelect();
    // the ticks, or a mesh that has just finished: the cells follow
    offPick = picker.subscribe((what) => { if (root && what !== "started") sync(); });
    const box = q(".ws-cmp-scroll");
    if (typeof ResizeObserver === "function") { ro = new ResizeObserver(() => relayout()); ro.observe(box); }
    box.addEventListener("scroll", () => near(true));
    // THE CANVAS LIES OVER THE GRID: when the grid scrolls the wheel scrolls it, and Ctrl with the wheel (or a pinch)
    // zooms the part; with nothing to scroll the wheel zooms, as in the Viewer
    q(".ws-cmp-gl").addEventListener("wheel", (e) => {
      if (e.ctrlKey || box.scrollHeight <= box.clientHeight + 1) return;
      e.stopImmediatePropagation();
      e.preventDefault();
      box.scrollTop += e.deltaMode === 1 ? e.deltaY * 32 : e.deltaY;
    }, { capture: true, passive: false });
    // (after the view that opened the window, if one did, has ticked its own builds)
    queueMicrotask(() => { if (root) sync(); });
  }

  function unmount() {
    if (scene) { scene.dispose(); scene = null; }
    if (offBands) offBands();
    if (offPick) offPick();
    if (tree) tree.destroy();
    if (ro) ro.disconnect();
    offPick = tree = ro = null;
    clearTimeout(timer); timer = 0;
    store.clear(); coloured.clear(); loading.clear();
    settle();
    root = null;
    state.selected = null;
    detailsFor = "";
  }

  /* ---------------------------------------------------------------- the selected mesh */

  /** Select build n (null: none). Only a mesh on screen can be selected. Marks its cell, shows the button and, when
   *  the choice changed, says so: fn({build, builds, sid}) for each onSelect and the window event
   *  "hexera:compare-select" with the same detail (a panel added later listens to either). */
  function select(n, { focus = false } = {}) {
    const on = state.builds.map((b) => b.n);
    const next = n != null && on.includes(Number(n)) ? Number(n) : null;
    const changed = next !== state.selected;
    state.selected = next;
    if (root) {
      root.querySelectorAll(".ws-cmp-cell").forEach((c) => {
        const me = next != null && Number(c.dataset.n) === next;
        if (me) c.dataset.selected = "true"; else delete c.dataset.selected;
        if (c.getAttribute("role") === "option") c.setAttribute("aria-selected", String(me));
      });
      panel(next);
      markSelected(q(".ws-cmp-key"), next);
      if (focus && next != null && document.activeElement !== root) { try { root.focus({ preventScroll: true }); } catch { /* none */ } }
    }
    if (changed) {
      const detail = { build: next, builds: on, sid: state.sid };
      for (const fn of [...selectFns]) { try { fn(detail); } catch (e) { console.warn("compare select", e); } }
      try { window.dispatchEvent(new CustomEvent("hexera:compare-select", { detail })); } catch { /* no window */ }
    }
    return next;
  }

  /* THE PANEL: the selected mesh's details, read once per selection (and again when the builds beside it change, as
     "differs from the others" is against them). Drawn at once with its name, then filled when the record comes. */
  let detailsFor = "", detailsRun = 0;
  function panel(n) {
    const host = q(".ws-cmpp");
    if (!host) return;
    if (n == null) { host.hidden = true; host.innerHTML = ""; detailsFor = ""; root.classList.remove("has-panel"); return; }
    const vs = state.builds.map((b) => b.n).filter((x) => x !== n);
    const key = `${n}|${vs.join(",")}`;
    if (key === detailsFor && !host.hidden) return;
    detailsFor = key;
    const my = ++detailsRun;
    const row = picker.rows().find((r) => r.number === n);
    // (no details route handed in: the panel shows the name and the actions only, never a "Loading…" that never ends)
    const view = { n, label: label(n), name: short, details: deps.buildDetails ? null : {}, error: false, canOpen: !(row && row.status === "building") };
    const on = { open: () => openSelected(), close: () => select(null) };
    host.hidden = false;
    root.classList.add("has-panel");
    renderPanel(host, view, on);
    const sid = state.sid;
    if (!deps.buildDetails || !sid) { if (!view.details) renderPanel(host, { ...view, details: {} }, on); return; }
    Promise.resolve(deps.buildDetails(sid, n, vs)).catch(() => null).then((d) => {
      if (my !== detailsRun || !root || state.selected !== n) return;
      renderPanel(host, { ...view, details: d || null, error: !d }, on);
    });
  }

  /* the selected mesh alone in the Viewer: the registry's one way, which never opens a build still building */
  function openSelected() {
    const n = state.selected;
    if (n == null) return null;
    const row = picker.rows().find((r) => r.number === n);
    if (row && row.status === "building") return null;
    return openOne(n);
  }

  const q = (s) => root && root.querySelector(s);

  const cellOf = (n) => q(`.ws-cmp-cell[data-n="${n}"]`);

  /* one plain line in place of the grid ("": the grid is back). The scene stays, so the camera is as it was left */
  function say(text) {
    const p = q(".ws-cmp-empty");
    p.hidden = !text; p.textContent = text;
    root.classList.toggle("is-empty", !!text);
    root.querySelectorAll(".ws-cmp-tg, .ws-cmp-colour").forEach((b) => (b.hidden = !!text));
  }

  /** A view: the builds it names are ticked, its measure and range set. Resolves when the tiles on screen are drawn. */
  async function show(args, ctx) {
    if (!root) return;
    ctxNow = ctx || ctxNow;
    if (args && (args.colour_by || args.measure)) state.measure = args.colour_by || args.measure;
    // a range Opus set with show() lands on the shared key of a size measure (shape keys keep the viewer's scale)
    const r = args && args.range;
    if (Array.isArray(r) && r.length === 2 && Number.isFinite(r[0]) && Number.isFinite(r[1]) && r[1] > r[0]) {
      sharedSize = [r[0], r[1]]; sharedFor = state.measure;
    }
    if (args && (args.builds || args.ref)) picker.setTicked(pickBuilds(args));
    sync((args && args.sid) || null);
    paint();
    await settled();
  }

  /** The cells follow the ticks: a build ticked gets its cell, one let go loses it, the others are not touched. */
  function sync(asked) {
    const part = (deps.currentPart && deps.currentPart()) || {};
    const sid = asked || (ctxNow && ctxNow.sid) || part.sid || null;
    if (sid !== state.sid) { state.sid = sid; store.clear(); coloured.clear(); loading.clear(); }
    const nums = sid ? picker.ticked() : [];
    const grid = q(".ws-cmp-grid");
    [...grid.children].forEach((c) => { if (!nums.includes(Number(c.dataset.n))) c.remove(); });
    nums.forEach((n, i) => {
      let c = cellOf(n);
      if (!c) {
        c = document.createElement("div");
        c.className = "ws-cmp-cell is-loading"; c.dataset.n = n;
        c.setAttribute("role", "option"); c.setAttribute("aria-selected", "false");
        c.innerHTML = `<div class="ws-cmp-view"></div><div class="ws-cmp-cap"><b></b><span class="ws-cmp-facts">Loading\u2026</span></div>`
          + `<div class="ws-cmp-ck"></div>`;
      }
      c.querySelector("b").textContent = label(n);
      c.setAttribute("aria-label", label(n));
      if (grid.children[i] !== c) grid.insertBefore(c, grid.children[i] || null);
    });
    state.nums = nums;
    inSight = inSight.filter((n) => nums.includes(n));
    // a build that could not be read is tried again the next time it is ticked
    for (const [n, e] of store) if (e.error && !nums.includes(n)) store.delete(n);
    say(state.broken || (nums.length ? "" : picker.finishedMeshes(picker.groups()).length ? "Tick a build in the list to compare it."
      : "No finished build yet. Each one appears here when it finishes."));
    relayout();
  }

  /* the tiles' sizes from the room there is, then what of them is on screen */
  function relayout() {
    if (!root) return;
    const box = q(".ws-cmp-scroll"), grid = q(".ws-cmp-grid"), n = state.nums.length;
    const cs = getComputedStyle(grid), pad = (k) => parseFloat(cs[k]) || 0;
    const w = box.clientWidth - pad("paddingLeft") - pad("paddingRight"), h = box.clientHeight - pad("paddingTop") - pad("paddingBottom");
    if (w > 0 && h > 0 && n) {
      const g = layoutFor(n, w, h), was = `${grid.style.getPropertyValue("--cols")} ${grid.style.getPropertyValue("--rowh")}`;
      grid.style.setProperty("--cols", String(g.cols));
      grid.style.setProperty("--rowh", `${Math.floor(g.rowH)}px`);
      // the last tile stretches over the row's empty places: no hole
      [...grid.children].forEach((c, i) => { c.style.gridColumn = i === n - 1 && n % g.cols ? `span ${g.cols - (n % g.cols) + 1}` : ""; });
      q(".ws-cmp-gl").style.right = `${box.offsetWidth - box.clientWidth}px`;
      // the tiles have moved: the selected one stays in sight (its panel opening is what moved them)
      const c = was !== `${g.cols} ${Math.floor(g.rowH)}px` && state.selected != null && cellOf(state.selected);
      if (c) {
        const t = c.getBoundingClientRect(), b = box.getBoundingClientRect();
        if (t.top < b.top) box.scrollTop -= b.top - t.top + pad("paddingTop");
        else if (t.bottom > b.bottom) box.scrollTop += t.bottom - b.bottom + pad("paddingBottom");
      }
    }
    near();
  }

  /* THE TILES ON SCREEN and the row next to them are the ones drawn: read first, held by the 3D card */
  let inSight = [];
  function near(scrolled = false) {
    const box = q(".ws-cmp-scroll").getBoundingClientRect(), was = inSight.join();
    // (another tab is on screen: the meshes stay as they are, and nothing is read)
    if (!(box.width > 0 && box.height > 0)) { settle(); return; }
    inSight = state.nums.filter((n) => {
      const r = cellOf(n).getBoundingClientRect();
      return r.bottom > box.top - r.height && r.top < box.bottom + r.height;
    });
    clock++;
    inSight.forEach((n) => { const e = store.get(n); if (e) e.seen = clock; });
    if (scrolled && inSight.join() === was) { if (scene) scene.layout(); return; }
    draw();
    pump();
  }

  /* what is still to be read: the tiles on screen first, then the rest once each, for the range they all share */
  function pump() {
    if (!root || !state.sid || state.broken || !inSight.length) { settle(); return; }
    const next = inSight.concat(state.nums).find((n) => !loading.has(n)
      && (!store.has(n) || (inSight.includes(n) && !store.get(n).error && !store.get(n).patches)));
    if (next === undefined || loading.size >= AT_ONCE) { settle(); return; }
    read(next);
    pump();
  }
  async function read(n) {
    const sid = state.sid;
    loading.add(n);
    let e;
    try {
      const vtk = deps.loadVtk ? Promise.resolve(deps.loadVtk()).catch(() => null) : null;
      // the workspace API answers null when a call fails (it never throws): that is "could not be loaded" too
      const surf = await deps.gridSurface(sid, n);
      await vtk;
      e = surf ? entry(n, surf) : { n, error: "Could not be loaded." };
    } catch { e = { n, error: "Could not be loaded." }; }
    if (!root || sid !== state.sid || !loading.delete(n)) return;
    // (let go while it was read: a failure then is not held against it)
    if (e.error && !state.nums.includes(n)) { pump(); return; }
    const had = store.get(n);
    if (had && had.stats && e.stats) e.stats = had.stats;
    e.seen = inSight.includes(n) ? ++clock : 0;
    store.set(n, e);
    trim();
    pump();
    soon(inSight.includes(n) || !loading.size ? 0 : 400);
  }
  /* meshes that arrive together are drawn together; one out of sight only widens the shared range, which can wait */
  let timer = 0, due = 0;
  function soon(ms) {
    const at = performance.now() + ms;
    if (timer && due <= at) return;
    clearTimeout(timer);
    due = at;
    timer = setTimeout(() => { timer = 0; draw(); settle(); }, ms);
  }
  function entry(n, surf) {
    const patches = decodePatches(surf);
    if (!patches.length) return { n, error: "No mesh to show." };
    // (the points are decoded: only the measures are kept of what the server sent)
    const kept = { ...surf, patches: null };
    const text = Object.values((surf.quality_fields || {}).patches || {}).flatMap((p) => Object.values(p || {}));
    return { n, surf: kept, patches, measures: measuresOf(surf), stats: new Map(),
             bytes: patches.reduce((s, p) => s + p.pts.byteLength + p.polys.byteLength, 0) + text.reduce((s, t) => s + (t ? t.length || 0 : 0), 0) };
  }
  /* past the share of memory kept, the meshes longest out of sight are let go; what the key and the captions say of
     them is counted first */
  function trim() {
    const held = [...store.values()].filter((e) => e.patches).sort((a, b) => a.seen - b.seen);
    let sum = held.reduce((s, e) => s + e.bytes, 0);
    for (const e of held) {
      if (sum <= (deps.keptBytes || KEPT_BYTES)) return;
      if (inSight.includes(e.n)) continue;
      e.measures.forEach((m) => statOf(e, m));
      e.surf = e.patches = e.vals = null;
      sum -= e.bytes;
    }
  }
  const settled = () => new Promise((ok) => { waiting.push(ok); settle(); });
  function settle() {
    if (root && !state.broken && (timer || inSight.some((n) => !store.has(n)))) return;
    waiting.splice(0).forEach((ok) => ok());
  }

  /* the meshes read are put in their tiles; the others say how they stand */
  function draw() {
    if (!root) return;
    state.builds = state.nums.map((n) => store.get(n)).filter((e) => e && !e.error);
    state.nums.forEach((n) => {
      const c = cellOf(n), e = store.get(n), err = e && e.error;
      c.classList.toggle("is-loading", !e || (!err && !e.patches && inSight.includes(n)));
      c.classList.toggle("is-error", !!err);
      if (err) c.setAttribute("aria-disabled", "true"); else c.removeAttribute("aria-disabled");
      const again = c.querySelector(".ws-cmp-again");
      if (err) c.querySelector(".ws-cmp-facts").textContent = err;
      if (again && !err) again.remove();
      if (err && !again) {
        const b = document.createElement("button");
        b.type = "button"; b.className = "ws-cmp-again"; b.textContent = "Try again";
        b.onclick = () => { store.delete(n); b.remove(); c.querySelector(".ws-cmp-facts").textContent = "Loading\u2026"; draw(); pump(); };
        c.querySelector(".ws-cmp-cap").appendChild(b);
      }
    });
    const list = inSight.map((n) => store.get(n)).filter((e) => e && e.patches);
    if (list.length && !scene) {
      try {
        if (!window.vtk) throw new Error("no vtk");
        scene = mountScene(q(".ws-cmp-gl"));
        scene.setLocked(state.lock);
      } catch (e) {
        console.warn("compare scene", e);
        state.broken = "The 3D view could not start in this browser.";
        say(state.broken);
        return;
      }
    }
    if (scene) {
      scene.place(list.map((e) => ({ n: e.n, el: cellOf(e.n), patches: e.patches })), state.nums);
      for (const n of [...coloured.keys()]) if (!scene.has(n)) coloured.delete(n);
    }
    colourMenu();
    paint();
    // the selection stays on a mesh still compared; one let go is unselected
    select(state.selected);
  }

  /* a build's range and worst value of a measure (in the measure's own terms, sizes in mm), counted once */
  function valsOf(e, m) {
    if (!e.vals || e.vals.key !== m.key) e.vals = { key: m.key, v: scaled(faceValues(e.surf, e.patches, m.key), unitScale(e.surf, m)) };
    return e.vals.v;
  }
  function statOf(e, m) {
    if (!e.stats.has(m.key)) {
      const v = e.patches ? valsOf(e, m) : null;
      e.stats.set(m.key, { range: v ? valueRange(v) : null, worst: worstOf(v, m.low) });
    }
    return e.stats.get(m.key);
  }

  /* COLOUR BY: Part, then the shape measures the builds have, then the size measures. */
  function available() {
    const seen = new Map();
    state.builds.forEach((b) => b.measures.forEach((m) => { if (!seen.has(m.key)) seen.set(m.key, m); }));
    const all = [...seen.values()];
    const shape = all.filter((m) => m.family === "shape");
    const size = all.filter((m) => m.family === "size").sort((a, b) => SIZE_ORDER.indexOf(a.key) - SIZE_ORDER.indexOf(b.key));
    return shape.concat(size);
  }
  function colourMenu() {
    const host = q(".ws-cmp-colour");
    const list = available();
    const keys = list.map((m) => m.key);
    if (!keys.length || (host.firstChild && host.dataset.has === `${keys}|${state.measure}`)) return;
    // (a measure asked for by name waits for the builds still being read)
    if (!keys.includes(state.measure) && state.measure !== "part" && !(state.measure && state.nums.some((n) => !store.has(n)))) {
      state.measure = keys.includes("scaled_jacobian") ? "scaled_jacobian" : (keys[0] || "part");
    }
    host.innerHTML = "";
    host.dataset.has = `${keys}|${state.measure}`;
    const items = [{ value: "part", label: "Part" }].concat(list.map((m) => ({ value: m.key, label: m.label })));
    const label = () => `Colour by ${(items.find((i) => i.value === state.measure) || items[0]).label}`;
    // "Colour by" quiet, the measure's name in full words (it gives way with an ellipsis when the header is tight)
    const words = () => {
      const l = menu.el.querySelector(".ws-menu-l"), name = (items.find((i) => i.value === state.measure) || items[0]).label;
      l.innerHTML = `<span class="ws-cmp-cb">Colour by</span> <span class="ws-cmp-cm"></span>`;
      l.querySelector(".ws-cmp-cm").textContent = name;
      l.title = label();
    };
    const menu = mountMenu(host, { label: label(), items, value: state.measure, cls: "ws-menu--colour",
      onPick: (v) => { state.measure = v; host.dataset.has = `${keys}|${v}`; words(); paint(); } });
    words();
  }

  let sharedSize = null;   // the range dragged on the shared key, until the measure changes
  let sharedFor = null;
  function paint() {
    if (!root) return;
    const key = q(".ws-cmp-key");
    key.innerHTML = "";
    const cells = state.builds.map((b) => cellOf(b.n)), rows = new Map(picker.rows().map((r) => [r.number, r]));
    root.querySelectorAll(".ws-cmp-ck").forEach((c) => { c.innerHTML = ""; });
    const m = available().find((x) => x.key === state.measure) || null;
    if (sharedFor !== state.measure) { sharedSize = null; sharedFor = state.measure; }
    const stats = state.builds.map((b) => (m ? statOf(b, m) : null)), ranges = stats.map((s) => s && s.range);
    // captions: cells, and the worst value of the measure shown
    state.builds.forEach((b, i) => {
      const bits = [], count = ((rows.get(b.n) || {}).facts || {}).cells;
      if (Number.isFinite(count)) bits.push(`${fmtCount(count)} cells`);
      if (m) {
        const w = stats[i].worst;
        bits.push(w === null ? "no values" : `${m.low ? "lowest" : "highest"} ${fmtValue(w, m.unit, m.key === "layers")}`);
      }
      cells[i].querySelector(".ws-cmp-facts").textContent = bits.join(" · ") || "\u00a0";
    });
    root.classList.toggle("is-part", !m);
    key.classList.toggle("is-bar", !!(m && m.family === "shape" && state.shared && state.builds.length));
    if (!state.builds.length) { if (scene) scene.render(); return; }
    // a build's faces are coloured again only when what they are coloured by has changed
    const colour = (b, sig, rgb) => {
      if (!scene || !scene.has(b.n) || !b.patches || coloured.get(b.n) === sig) return;
      coloured.set(b.n, sig);
      scene.setColours(b.n, rgb());
    };
    const total = state.nums.length;
    if (!m) { state.builds.forEach((b) => colour(b, "part", () => null)); if (scene) scene.render(); return; }

    if (m.family === "shape") {
      const fm = flipFor(m);
      const maxes = ranges.map((r) => (r ? Math.max(fm.flip(r[0]), fm.flip(r[1])) : null));
      const sharedMax = Math.max(...maxes.filter((x) => x !== null), fm.max || 0);
      state.builds.forEach((b, i) => {
        const to = state.shared ? sharedMax : maxes[i], rp = shapeRamp(fm, to);
        colour(b, `${m.key}|${to}`, () => {
          const v = valsOf(b, m);
          if (!v) return null;
          const rgb = new Uint8Array(v.length * 3);
          for (let k = 0; k < v.length; k++) {
            if (Number.isFinite(v[k])) rp.color(fm.flip(v[k]), rgb, k * 3);
            else { rgb[k * 3] = NO_VALUE[0]; rgb[k * 3 + 1] = NO_VALUE[1]; rgb[k * 3 + 2] = NO_VALUE[2]; }
          }
          return rgb;
        });
        if (!state.shared && ranges[i]) shapeKey(cells[i].querySelector(".ws-cmp-ck"), m, fm, rp, true, ranges[i]);
      });
      if (state.shared) {
        const marks = state.builds.map((b, i) => ({ n: b.n, worst: stats[i].worst }));
        drawShapeBar(key, { m, fm, rp: shapeRamp(fm, sharedMax), rawRange: unionRange(ranges), marks, total, selected: state.selected,
          name: short });
      }
    } else {
      const full = unionRange(ranges) || [0, 1];
      const fill = (b, r) => colour(b, `${m.key}|${r}|${bands()}`, () => {
        const v = valsOf(b, m);
        return v ? colourValues(v, { lo: r[0], hi: r[1], bands: bands(), limit: m.limit, low: m.low }) : null;
      });
      if (state.shared) {
        const cur = sharedSize || full;
        state.builds.forEach((b) => fill(b, cur));
        const k = mountKey(key, {
          label: m.label, unit: m.unit, integer: m.key === "layers", horizontal: true,
          onRange: (r) => { sharedSize = r; state.builds.forEach((b) => fill(b, r)); k.update({ lo: r[0], hi: r[1] }); if (scene) scene.render(); },
          onReset: () => { sharedSize = null; paint(); },
        });
        k.update({ lo: cur[0], hi: cur[1], bands: bands(), limit: m.limit, low: m.low });
      } else {
        state.builds.forEach((b, i) => {
          const r = ranges[i] || full;
          fill(b, r);
          const k = mountKey(cells[i].querySelector(".ws-cmp-ck"), { label: m.label, unit: m.unit,
            integer: m.key === "layers", horizontal: true, fixed: true, cls: "ws-mkey--cell" });
          k.update({ lo: r[0], hi: r[1], bands: bands(), limit: m.limit, low: m.low });
        });
      }
    }
    if (scene) scene.render();
  }

  function shapeKey(host, m, fm, rp, cell, rawRange) {
    // the ramp works on the flipped value (distance from a perfect element); the ticks read in the measure's own terms.
    // The ends are the field's own range (with the limit), the bar the faces' own colours over it
    const [lo, hi, limitEnd] = keyWindow(m, fm, rawRange);
    if (m.low) {
      // A LOWER-IS-WORSE MEASURE READS LOW TO HIGH, AS THE VIEWER'S BAR DOES (Areen, V2 21 Dec: "0 to 1"): the flipped
      // window [lo, hi] is drawn mirrored - its hi end (the measure's lowest value) on the left - and the key is handed
      // the measure's own numbers, so the ticks, the limit and the ends sit where the values are
      const best = m.best ?? 1;
      const k = mountKey(host, { label: m.label, unit: m.unit, horizontal: true, fixed: true,
        cls: cell ? "ws-mkey--cell" : "", background: () => rp.cssRange("to left", lo, hi) });
      // an end that is the limit itself is said once, by the limit's own words (here the low end)
      k.update({ lo: best - hi, hi: best - lo, limit: m.limit, low: false, loText: limitEnd ? "" : null });
      return k;
    }
    const k = mountKey(host, { label: m.label, unit: m.unit, horizontal: true, fixed: true,
      cls: cell ? "ws-mkey--cell" : "", background: () => rp.cssRange("to right", lo, hi) });
    // an end that is the limit itself is said once, by the limit's own words
    k.update({ lo, hi, limit: fm.limit, low: false, hiText: limitEnd ? "" : null });
    return k;
  }

  /* A CLICK ON A CELL selects that mesh; a drag still turns the camera. Bound once: the cells are found at the click. */
  function bindSelect() {
    const gl = q(".ws-cmp-gl");
    let down = null;
    gl.addEventListener("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY, t: e.timeStamp }; }, true);   // (when it happened, not when a busy page got to it)
    gl.addEventListener("pointerup", (e) => {
      if (!down || e.button !== 0 || !root) return;
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y), dt = e.timeStamp - down.t;
      down = null;
      if (moved > 4 || dt > 450) return;
      const hit = state.builds.find((b) => {
        const c = cellOf(b.n);
        const r = c && c.getBoundingClientRect();
        return r && e.clientX >= r.left && e.clientX <= r.right && e.clientY >= r.top && e.clientY <= r.bottom;
      });
      if (hit) select(hit.n, { focus: true });
    }, true);
  }

  return {
    id: "compare", label: "Compare", icon: ICON, order: 30,
    mount, show, unmount,
    /** The selected build's number, or null. */
    selected: () => state.selected,
    select: (n) => select(n),
    open: () => openSelected(),
    /** fn({build, builds, sid}) each time the selection changes. Returns the off. */
    onSelect: (fn) => { selectFns.add(fn); return () => selectFns.delete(fn); },
    _state: state, _scene: () => scene, _held: () => [...store.values()].filter((e) => e.patches).map((e) => e.n),
  };
}
