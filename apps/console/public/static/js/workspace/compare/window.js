// Responsibility: The Compare window: every finished ticked mesh side by side (up to six), each new one added as it
// finishes - one alone, with a quiet line, until the next one finishes - chosen with the one build picker's tick boxes
// (builds/picker.js, the same ticks as the Builds list) in its own dropdown; Colour by, Lock cameras and Shared range
// (both on by default), one key. A click on a cell SELECTS that mesh (Areen, V2 21 Dec; one selected build, marked
// data-selected / aria-selected, said to whoever listens: the "hexera:compare-select" event and onSelect); Enter or
// "Open in Viewer" opens the selected one alone in the Viewer (registry.openInViewer; a build still building never
// opens). The builds Opus named (show({builds})) are shown until the user ticks. THE PANEL (v3 e3): the selected mesh's
// details (deps.buildDetails, against the other builds on screen) in a column on the right, drawn by panel.js, with
// Open in Viewer and Download; x or Escape closes it. A shape measure's shared key is the long thin bar of bar.js.
// Boundaries: data comes only through the workspace API it is handed (gridSurface, listBuilds); the meshes are drawn
// by grid.js in one WebGL context. Every state is drawn: nothing finished, one, loading, a build that will not
// load (the others still show), and more than six ticked.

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

/* Each build's size values in mm, whatever unit that build's mesh is in (FEA solids often ship metres). */
function unitScale(surf, m) {
  if (m.family !== "size") return 1;
  const md = metricMeta(surf, m.key);
  return displayUnit(m.key, md && md.unit).scale;
}

export const MAX_CELLS = picker.MAX_CELLS;
const SIZE_ORDER = MEASURES.map((m) => m.key);

export const ICON = `<svg viewBox="0 0 16 16" width="16" height="16" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.2"><rect x="1.5" y="2.5" width="5.5" height="11" rx="1"/><rect x="9" y="2.5" width="5.5" height="11" rx="1"/></svg>`;

/** The numbers to compare, in the order asked, without repeats or junk. */
export function pickBuilds(args, ctx) {
  const raw = (args && (args.builds || args.ref)) || (ctx && (ctx.ticked || ctx.builds)) || [];
  const list = (Array.isArray(raw) ? raw : [raw]).map(Number).filter((n) => Number.isInteger(n) && n > 0);
  return [...new Set(list)];
}

/** Columns for n cells: 2 side by side, 3 in a row, 4 as 2 x 2, 5-6 as 3 x 2. */
export const columnsFor = (n) => (n <= 3 ? Math.max(n, 1) : n === 4 ? 2 : 3);

/**
 * deps: { gridSurface(sid, n), listBuilds(sid), buildDetails(sid, n, vs), currentPart(), openWindow(id, args), loadVtk() }
 */
export function compareWindow(deps) {
  let root = null, ctxNow = null, scene = null, run = 0, offBands = null, offPick = null, pick = null;
  // a tile or a picker row opens that one build in the Viewer: the registry's one way (openInViewer), else the window
  const openOne = (n) => {
    if (deps.openInViewer) return deps.openInViewer(n);
    if (deps.openWindow) deps.openWindow("viewer", { builds: [n] });
    return null;
  };
  const state = { builds: [], lock: true, shared: true, measure: null, named: null, nums: "", selected: null };
  const selectFns = new Set();
  const label = (n) => picker.rowLabel(picker.groups(), n);
  // a build's short name, as its tile says it: a family's mesh by its own name ("Mesh 14"), a single build as "Build 2"
  const short = (n) => picker.meshLabel(picker.groups(), n) || label(n);

  function mount(el, ctx) {
    root = el; ctxNow = ctx;
    el.classList.add("ws-cmp");
    el.innerHTML = `
      <div class="ws-cmp-main">
      <header class="ws-cmp-h">
        <span class="ws-cmp-t">Compare</span>
        <span class="ws-cmp-pick"></span>
        <span class="ws-cmp-note" hidden></span>
        <span class="ws-cmp-sp"></span>
        <span class="ws-cmp-colour"></span>
        <button type="button" class="ws-cmp-tg" data-t="lock" aria-pressed="true"><i></i>Lock cameras</button>
        <button type="button" class="ws-cmp-tg" data-t="shared" aria-pressed="true"><i></i>Shared range</button>
      </header>
      <div class="ws-cmp-body">
        <div class="ws-cmp-grid"></div>
        <div class="ws-cmp-gl"></div>
        <p class="ws-cmp-empty" hidden></p>
      </div>
      <footer class="ws-cmp-key"></footer>
      </div>
      <aside class="ws-cmpp" aria-label="The selected mesh" hidden></aside>`;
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
      if (e.key === "Escape" && state.selected != null && !(t && t.closest("input, select, textarea, .bp-pop, .ws-menu"))) {
        e.preventDefault(); select(null); return;
      }
      if (t && t.closest("button, a, input, select, textarea, [role=checkbox], .bp-pop")) return;
      if (e.key === "Enter" && state.selected != null) { e.preventDefault(); openSelected(); }
    });
    bindSelect();
    // ONE DROPDOWN: the picker's list with its tick boxes; a name opens that build in the Viewer
    // the button says how many are compared, as e3 does ("4 builds ▾")
    const count = () => (state.nums ? state.nums.split(",").length : 0);
    pick = picker.mountPicker(el.querySelector(".ws-cmp-pick"), {
      label: () => (count() ? `${count()} build${count() === 1 ? "" : "s"}` : "Builds"), nameTitle: "Open in Viewer",
      onShow: (n) => openOne(n) });
    // a tick, or a mesh that has just finished: the cells follow (the builds Opus named give way to a tick)
    offPick = picker.subscribe((what) => {
      if (!root) return;
      if (what === "ticks") state.named = null;
      if (state.named) return;
      if (picked().join(",") !== state.nums) show({}, ctxNow);
    });
  }

  /* what the cells show: the builds Opus named, else every finished ticked mesh (the newest six) */
  function picked() {
    if (state.named) return state.named;
    const all = picker.tickedFinished();
    return all.slice(-MAX_CELLS);
  }

  function unmount() {
    run++;
    if (scene) { scene.dispose(); scene = null; }
    if (offBands) offBands();
    if (offPick) offPick();
    if (pick) pick.destroy();
    offPick = pick = null;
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
      const part = (deps.currentPart && deps.currentPart()) || {};
      const detail = { build: next, builds: on, sid: (ctxNow && ctxNow.sid) || part.sid || null };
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
    const part = (deps.currentPart && deps.currentPart()) || {};
    const sid = (ctxNow && ctxNow.sid) || part.sid;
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

  function empty(text) {
    if (scene) { scene.dispose(); scene = null; }
    q(".ws-cmp-grid").innerHTML = "";
    q(".ws-cmp-key").innerHTML = "";
    q(".ws-cmp-colour").innerHTML = "";
    q(".ws-cmp-t").textContent = "Compare";
    q(".ws-cmp-note").hidden = true;
    state.builds = [];
    select(null);
    const p = q(".ws-cmp-empty"); p.hidden = false; p.textContent = text;
    root.classList.add("is-empty");
    root.querySelectorAll(".ws-cmp-tg").forEach((b) => (b.hidden = true));
  }

  async function show(args, ctx) {
    if (!root) return;
    ctxNow = ctx || ctxNow;
    const my = ++run;
    const part = (deps.currentPart && deps.currentPart()) || {};
    const sid = (args && args.sid) || (ctxNow && ctxNow.sid) || part.sid;
    const named = args && !args.ticked && (args.builds || args.ref) ? pickBuilds(args, null) : null;
    if (named) state.named = named.length ? named : null;
    if (args && args.ticked) state.named = null;
    let nums = state.named || picker.tickedFinished();
    const over = nums.length > MAX_CELLS ? nums.length : 0;
    nums = state.named ? nums.slice(0, MAX_CELLS) : nums.slice(-MAX_CELLS);
    state.nums = nums.join(",");
    if (args && (args.colour_by || args.measure)) state.measure = args.colour_by || args.measure;
    // a range Opus set with show() lands on the shared key of a size measure (shape keys keep the viewer's scale)
    const r = args && args.range;
    if (Array.isArray(r) && r.length === 2 && Number.isFinite(r[0]) && Number.isFinite(r[1]) && r[1] > r[0]) {
      sharedSize = [r[0], r[1]]; sharedFor = state.measure;
    }
    const note = q(".ws-cmp-note");
    note.hidden = !over && nums.length !== 1;
    note.textContent = over ? `the ${state.named ? "first" : "newest"} ${MAX_CELLS} of ${over} ticked`
      : nums.length === 1 ? "the next one appears here when it finishes" : "";
    if (!nums.length || !sid) {
      empty("No finished build yet. Each one appears here when it finishes.");
      return;
    }
    root.classList.remove("is-empty");
    q(".ws-cmp-empty").hidden = true;
    root.querySelectorAll(".ws-cmp-tg").forEach((b) => (b.hidden = false));
    q(".ws-cmp-t").textContent = "Compare";
    if (pick) pick.redraw();
    const t0 = performance.now();
    if (scene) { scene.dispose(); scene = null; }
    // the cells at their final size at once, each saying which build is coming: nothing jumps when data arrives
    const grid = q(".ws-cmp-grid");
    grid.style.setProperty("--cols", String(columnsFor(nums.length)));
    grid.style.setProperty("--rows", String(Math.ceil(nums.length / columnsFor(nums.length))));
    grid.setAttribute("role", "listbox");
    grid.setAttribute("aria-label", "Meshes compared");
    grid.innerHTML = nums.map((n) => `
      <div class="ws-cmp-cell is-loading" data-n="${n}" role="option" aria-selected="false">
        <div class="ws-cmp-view"></div>
        <div class="ws-cmp-cap"><b>${label(n)}</b><span class="ws-cmp-facts">Loading…</span></div>
        <div class="ws-cmp-ck"></div>
      </div>`).join("");
    q(".ws-cmp-key").innerHTML = "";

    const factsP = Promise.resolve(deps.listBuilds ? deps.listBuilds(sid) : { builds: [] })
      .then((r) => Object.fromEntries(((r && r.builds) || []).map((b) => [b.number, b]))).catch(() => ({}));
    // the workspace API answers null when a call fails (it never throws): that is "could not be loaded" too
    const loaded = await Promise.all(nums.map((n) => Promise.resolve(deps.gridSurface(sid, n))
      .then((surf) => (surf ? { n, surf, patches: decodePatches(surf) } : { n, error: new Error("no answer") }))
      .catch((e) => ({ n, error: e }))));
    const facts = await factsP;
    try { if (deps.loadVtk) await deps.loadVtk(); } catch (e) { /* drawn as an error below */ }
    if (my !== run || !root) return;

    const ok = loaded.filter((b) => !b.error && b.patches && b.patches.length);
    loaded.forEach((b) => {
      const cell = grid.querySelector(`.ws-cmp-cell[data-n="${b.n}"]`);
      cell.classList.remove("is-loading");
      const f = facts[b.n] || {};
      cell.setAttribute("aria-label", label(b.n));
      if (!ok.includes(b)) {
        cell.classList.add("is-error");
        cell.querySelector(".ws-cmp-facts").textContent = b.error ? "Could not be loaded." : "No mesh to show.";
        cell.removeAttribute("title");
        cell.setAttribute("aria-disabled", "true");
        if (b.error) {
          const again = document.createElement("button");
          again.type = "button"; again.className = "ws-cmp-again"; again.textContent = "Try again";
          again.onclick = () => show(args, ctxNow);
          cell.querySelector(".ws-cmp-cap").appendChild(again);
        }
      }
      b.cells = f.facts && Number.isFinite(f.facts.cells) ? f.facts.cells : null;
      b.status = f.status_words || null;
    });
    if (!ok.length) { empty("None of these builds could be loaded. Open Builds and tick others."); return; }
    if (!window.vtk) { empty("The 3D view could not start in this browser."); return; }

    state.builds = ok;
    const cellEls = ok.map((b) => grid.querySelector(`.ws-cmp-cell[data-n="${b.n}"]`));
    try {
      scene = mountScene(q(".ws-cmp-gl"), cellEls, ok);
      scene.setLocked(state.lock);
    } catch (e) {
      console.warn("compare scene", e);
      empty("The 3D view could not start. Open each build in the Viewer instead.");
      return;
    }
    colourMenu();
    paint();
    // the selection stays on a mesh still shown; one gone from the cells is let go
    select(state.selected);
    root.dataset.ms = String(Math.round(performance.now() - t0));
  }

  /* COLOUR BY: Part, then the shape measures the builds have, then the size measures. */
  function available() {
    const seen = new Map();
    state.builds.forEach((b) => measuresOf(b.surf).forEach((m) => { if (!seen.has(m.key)) seen.set(m.key, m); }));
    const all = [...seen.values()];
    const shape = all.filter((m) => m.family === "shape");
    const size = all.filter((m) => m.family === "size").sort((a, b) => SIZE_ORDER.indexOf(a.key) - SIZE_ORDER.indexOf(b.key));
    return shape.concat(size);
  }
  function colourMenu() {
    const host = q(".ws-cmp-colour");
    host.innerHTML = "";
    const list = available();
    const keys = list.map((m) => m.key);
    if (!keys.includes(state.measure) && state.measure !== "part") {
      state.measure = keys.includes("scaled_jacobian") ? "scaled_jacobian" : (keys[0] || "part");
    }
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
      onPick: (v) => { state.measure = v; words(); paint(); } });
    words();
  }

  let sharedSize = null;   // the range dragged on the shared key, until the measure changes
  let sharedFor = null;
  function paint() {
    if (!scene || !root) return;
    const key = q(".ws-cmp-key");
    key.innerHTML = "";
    const cellEls = state.builds.map((b) => root.querySelector(`.ws-cmp-cell[data-n="${b.n}"]`));
    cellEls.forEach((c) => { c.querySelector(".ws-cmp-ck").innerHTML = ""; });
    const m = available().find((x) => x.key === state.measure) || null;
    if (sharedFor !== state.measure) { sharedSize = null; sharedFor = state.measure; }
    const vals = state.builds.map((b) => (m ? scaled(faceValues(b.surf, b.patches, m.key), unitScale(b.surf, m)) : null));
    // captions: cells, and the worst value of the measure shown
    state.builds.forEach((b, i) => {
      const bits = [];
      if (b.cells !== null) bits.push(`${fmtCount(b.cells)} cells`);
      if (m) {
        const w = worstOf(vals[i], m.low);
        bits.push(w === null ? "no values" : `${m.low ? "lowest" : "highest"} ${fmtValue(w, m.unit, m.key === "layers")}`);
      }
      cellEls[i].querySelector(".ws-cmp-facts").textContent = bits.join(" · ") || "\u00a0";
    });
    root.classList.toggle("is-part", !m);
    key.classList.toggle("is-bar", !!(m && m.family === "shape" && state.shared));
    if (!m) { state.builds.forEach((_, i) => scene.setColours(i, null)); scene.render(); return; }

    if (m.family === "shape") {
      const fm = flipFor(m);
      const raws = vals.map((v) => valueRange(v));
      const maxes = raws.map((r) => (r ? Math.max(fm.flip(r[0]), fm.flip(r[1])) : null));
      const rawAll = unionRange(raws);
      const sharedMax = Math.max(...maxes.filter((x) => x !== null), fm.max || 0);
      state.builds.forEach((b, i) => {
        const rp = shapeRamp(fm, state.shared ? sharedMax : maxes[i]);
        const v = vals[i];
        if (!v) { scene.setColours(i, null); return; }
        const rgb = new Uint8Array(v.length * 3);
        for (let k = 0; k < v.length; k++) {
          if (Number.isFinite(v[k])) rp.color(fm.flip(v[k]), rgb, k * 3);
          else { rgb[k * 3] = NO_VALUE[0]; rgb[k * 3 + 1] = NO_VALUE[1]; rgb[k * 3 + 2] = NO_VALUE[2]; }
        }
        scene.setColours(i, rgb);
        if (!state.shared) shapeKey(cellEls[i].querySelector(".ws-cmp-ck"), m, fm, rp, true, raws[i]);
      });
      if (state.shared) {
        const marks = state.builds.map((b, i) => ({ n: b.n, worst: worstOf(vals[i], m.low) }));
        drawShapeBar(key, { m, fm, rp: shapeRamp(fm, sharedMax), rawRange: rawAll, marks, selected: state.selected,
          name: short });
      }
    } else {
      const ranges = vals.map((v) => valueRange(v));
      const full = unionRange(ranges) || [0, 1];
      const draw = (i, r) => {
        const v = vals[i];
        if (!v) { scene.setColours(i, null); return; }
        scene.setColours(i, colourValues(v, { lo: r[0], hi: r[1], bands: bands(), limit: m.limit, low: m.low }));
      };
      if (state.shared) {
        const cur = sharedSize || full;
        state.builds.forEach((_, i) => draw(i, cur));
        const k = mountKey(key, {
          label: m.label, unit: m.unit, integer: m.key === "layers", horizontal: true,
          onRange: (r) => { sharedSize = r; state.builds.forEach((_, i) => draw(i, r)); k.update({ lo: r[0], hi: r[1] }); scene.render(); },
          onReset: () => { sharedSize = null; paint(); },
        });
        k.update({ lo: cur[0], hi: cur[1], bands: bands(), limit: m.limit, low: m.low });
      } else {
        state.builds.forEach((_, i) => {
          const r = ranges[i] || full;
          draw(i, r);
          const k = mountKey(cellEls[i].querySelector(".ws-cmp-ck"), { label: m.label, unit: m.unit,
            integer: m.key === "layers", horizontal: true, fixed: true, cls: "ws-mkey--cell" });
          k.update({ lo: r[0], hi: r[1], bands: bands(), limit: m.limit, low: m.low });
        });
      }
    }
    scene.render();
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
    gl.addEventListener("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY, t: performance.now() }; }, true);
    gl.addEventListener("pointerup", (e) => {
      if (!down || e.button !== 0 || !root) return;
      const moved = Math.hypot(e.clientX - down.x, e.clientY - down.y), dt = performance.now() - down.t;
      down = null;
      if (moved > 4 || dt > 450) return;
      const hit = state.builds.find((b) => {
        const c = root.querySelector(`.ws-cmp-cell[data-n="${b.n}"]`);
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
    _state: state, _scene: () => scene,
  };
}
