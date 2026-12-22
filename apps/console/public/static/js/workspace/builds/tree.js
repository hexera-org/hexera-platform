// Responsibility: THE TREE OF A PART'S BUILDS, one component for the Pipeline, Compare and Plot windows (Areen, 21 and
//                 22 Dec: a file explorer, the same on the three tabs): the file, its builds, and under a family or a study
//                 each of its meshes, with how each stands; and the button in the window's header that shows or hides it.
//                 On the Pipeline a row opens that build's pipeline. With `ticks` (Compare, Plot) every row has a box at
//                 its right end and ticks the build instead: a mesh itself, a family's or study's row all its meshes,
//                 the file's row every build. A row with no mesh to draw has its box off and says why.
// Owns: what the three trees share, so switching tabs moves nothing: open or hidden (kept), the folders opened, the
//       file's name, and the study the Pipeline is reading (read more often than the list).
// Boundaries: DOM only. The builds and the ticks are the picker's (builds/picker.js); a row's click goes out through
//             onOpen(n). The look is css/ws_tree.css.
import { WITH_MESH, statusRole, statusWord } from "../frame/format.js";
import * as onePicker from "./picker.js";

const KEY = "hexera.pipeline.tree";
const SVG = "http://www.w3.org/2000/svg";
/** How a build stands, as the pipeline's own hexagon: a tick, a cross, a mark to look at, a turning edge, or an empty
 *  dashed one not started. */
const MARK = { ok: "M6.1 9.3 8.2 11.4 12 7.1", bad: "M6.8 6.8 11.2 11.2M11.2 6.8 6.8 11.2", warn: "M9 5.9V9.6M9 12V12.1" };
const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);
const standing = (st) => (st === "building" ? { role: "busy", word: "running" }
  : st ? { role: statusRole(st), word: statusWord(st) } : { role: "wait", word: "not started" });

const shared = { folds: new Map(), file: "", n: null, study: null, trees: new Set() };

function h(tag, props, ...kids) {
  const n = document.createElement(tag);
  for (const [k, v] of Object.entries(props || {})) if (v !== null && v !== undefined && v !== false) n.setAttribute(k, v === true ? "" : String(v));
  for (const c of kids.flat()) if (c) n.append(c);
  return n;
}
function icon(box, cls, ...paths) {
  const s = document.createElementNS(SVG, "svg");
  s.setAttribute("viewBox", box);
  paths.forEach((d, i) => {
    const p = document.createElementNS(SVG, "path");
    p.setAttribute("d", d);
    if (cls) { p.setAttribute("class", cls[i]); if (!i) p.setAttribute("pathLength", "6"); }
    s.append(p);
  });
  return s;
}
const isOpen = () => { try { return localStorage.getItem(KEY) !== "off"; } catch { return !shared.hidden; } };
const redraw = () => shared.trees.forEach((t) => t.draw());

/** The file every tree is headed with. */
export function setTreeFile(name) {
  const f = String(name || "").trim();
  if (f && f !== shared.file) { shared.file = f; redraw(); }
}
/** What the Pipeline has on screen: build `n`, or `study` {id, meshes: [{n, name, status}]}, the family it is reading. */
export function setTreeShown(n, study = null) {
  shared.n = n;
  shared.study = study;
  redraw();
}

/** One window's tree. `o`: {ticks, onOpen(n), onPoint(ns | null) - the builds of the row pointed at, picker}. Returns {btn (for the header), nav (left of the window's own
 *  work, inside `body`), attach(body), draw(), onKey(e), destroy()}. */
export function createTree(o = {}) {
  const picker = o.picker === undefined ? onePicker : o.picker, ticks = !!o.ticks;
  const btn = h("button", { type: "button", class: "wpl-tree-btn", title: "Show or hide the builds", "aria-label": "Show or hide the builds" },
    icon("0 0 16 16", null, "M2.5 3.5h11v9h-11z", "M6.5 3.5v9"));
  const nav = h("nav", { class: `wpl-tree${ticks ? " has-ticks" : ""}`, "aria-label": "The part's builds" });
  let body = null, off = null;

  function show() {
    const on = isOpen();
    if (body) body.classList.toggle("no-tree", !on);
    btn.setAttribute("aria-pressed", String(on));
  }

  /* the builds as the picker groups them; the study the Pipeline reads by its own members, with a row for each mesh it
     plans and has not started */
  function groupsNow() {
    const st = shared.study;
    const known = (picker ? picker.groups() : []).map((g) => ({
      key: g.key, name: `Build ${g.k}`, kind: cap(g.kindWords.replace(/^mesh /i, "")), many: g.kind !== "single",
      meshes: st && g.study === st.id
        ? st.meshes.map((m) => ({ ...m, count: (g.meshes.find((x) => x.n === m.n) || {}).count || "" }))
        : g.meshes.map((m) => ({ n: m.n, name: m.name, status: m.row.status, count: m.count })),
    }));
    if (known.length || !st) return known;
    return [{ key: `s:${st.id}`, name: "Build", kind: "", many: true, meshes: st.meshes }];
  }

  const mark = (role) => h("span", { class: "wpl-tm", "data-role": role, "aria-hidden": "true" },
    icon("0 0 18 18", ["wpl-th", "wpl-ti"], "M9 1.5 15.5 5.25V12.75L9 16.5 2.5 12.75V5.25Z", ...(MARK[role] ? [MARK[role]] : [])));

  /* a row's box: "true" / "false" / "mixed", or off with the reason when none of its meshes can be drawn */
  const has = (m) => WITH_MESH.has(m.status);
  const why = (m) => (!m.status ? "not started yet" : m.status === "building" ? "still building, no mesh yet" : `${statusWord(m.status).toLowerCase()}, so it has no mesh`);
  function tickOf(meshes, on) {
    const ns = meshes.filter(has).map((m) => m.n);
    if (!ns.length) return { off: meshes.length === 1 ? why(meshes[0]) : "no mesh yet", state: "false", ns };
    const k = ns.filter((n) => on.has(n)).length;
    return { state: k === 0 ? "false" : k === ns.length ? "true" : "mixed", ns };
  }
  const boxed = (t) => (t ? { "aria-checked": t.state, "aria-disabled": t.off ? "true" : null, "data-ticks": t.ns.join(",") } : {});
  const box = (t) => (t ? h("i", { class: "wpl-box", "aria-hidden": "true" }) : null);

  function draw() {
    const act = document.activeElement, had = nav.contains(act) ? act : null;
    const back = !had ? null : had.dataset.mesh ? `[data-mesh="${had.dataset.mesh}"]`
      : had.dataset.fold ? `[data-fold="${CSS.escape(had.dataset.fold)}"]` : had.matches(".wpl-tree-part") ? ".wpl-tree-part" : null;
    const at = nav.scrollTop, groups = groupsNow(), on = new Set(ticks && picker ? picker.ticked() : []);
    const newest = groups.length ? Math.max(...groups.flatMap((g) => g.meshes.map((m) => m.n || 0))) : null;
    const here = shared.n ?? newest;                // (before the Pipeline has been opened: the build it opens on)
    const leaf = (m, name) => {
      const { role, word } = standing(m.status), t = ticks ? tickOf([m], on) : null;
      return h("button", { type: "button", class: "wpl-row wpl-mesh", role: "treeitem", tabindex: -1, "data-mesh": m.n, "data-role": role,
                           "aria-current": !ticks && m.n !== null && m.n === shared.n ? "true" : null, disabled: !ticks && m.n === null,
                           title: t && t.off ? cap(t.off) : cap(word), "aria-label": `${name}, ${t && t.off ? t.off : word}`, ...boxed(t) },
        mark(role), h("span", { class: "wpl-tn" }, name), m.count ? h("span", { class: "wpl-tc" }, m.count) : null, box(t));
    };
    // (is-in: the way from the part to the mesh on the Pipeline's screen, drawn brighter there)
    const branch = (inside, lit) => h("li", { role: "none", class: lit && !ticks ? "is-in" : null }, inside);
    const items = groups.map((g) => {
      if (!g.many) return branch(leaf(g.meshes[0], g.name), g.meshes[0].n === shared.n);
      const holds = g.meshes.some((m) => m.n !== null && m.n === here);
      const open = shared.folds.has(g.key) ? shared.folds.get(g.key) : holds;
      const t = ticks ? tickOf(g.meshes, on) : null;
      return branch([
        h("button", { type: "button", class: "wpl-row wpl-folder", role: "treeitem", tabindex: -1, "data-fold": g.key,
                      "aria-expanded": String(open), title: t && t.off ? cap(t.off) : null, ...boxed(t) },
          h("i", { class: "wpl-chev", "aria-hidden": "true" }), h("span", { class: "wpl-tn" }, g.name),
          g.kind ? h("span", { class: "wpl-tk" }, g.kind) : null,
          h("span", { class: "wpl-tc" }, `${g.meshes.filter(has).length}/${g.meshes.length}`), box(t),
          // one segment a mesh: how the whole study stands, read without opening it
          h("span", { class: "wpl-tb", "aria-hidden": "true" }, g.meshes.map((m) => h("i", { "data-role": standing(m.status).role })))),
        open ? h("ul", { role: "group" }, g.meshes.map((m) => branch(leaf(m, m.name), m.n !== null && m.n === shared.n))) : null], holds);
    });
    const all = ticks ? tickOf(groups.flatMap((g) => g.meshes), on) : null, file = shared.file;
    nav.replaceChildren(...(items.length ? [
      h("div", { class: "wpl-tree-part", title: file || null, ...(ticks ? { role: "checkbox", tabindex: 0, "aria-label": `All builds of ${file || "the part"}` } : {}), ...boxed(all) },
        h("span", {}, file || "Part"), box(all)),
      h("ul", { class: "wpl-tree-list", role: "tree", "aria-label": "Builds" }, items)] : []));
    nav.scrollTop = at;
    const stop = (back && nav.querySelector(back)) || nav.querySelector('[aria-current="true"]') || nav.querySelector(".wpl-row:not(:disabled)");
    if (stop) { stop.tabIndex = 0; if (back) stop.focus({ preventScroll: true }); }
  }

  function fold(row) { shared.folds.set(row.dataset.fold, row.getAttribute("aria-expanded") !== "true"); redraw(); }
  function tick(row) {
    if (row.getAttribute("aria-disabled") === "true") return;
    picker.setTicks(row.dataset.ticks.split(",").map(Number), row.getAttribute("aria-checked") !== "true");
  }
  function onClick(e) {
    const row = e.target.closest(".wpl-row, .wpl-tree-part");
    if (!row) return;
    if (row.dataset.fold && (!ticks || e.target.closest(".wpl-chev"))) fold(row);
    else if (ticks) tick(row);
    else if (row.dataset.mesh && o.onOpen) o.onOpen(Number(row.dataset.mesh));
  }
  function onKey(e) {
    const at = e.target.closest(".wpl-row, .wpl-tree-part");
    if (!at) return;
    const all = [...nav.querySelectorAll(ticks ? ".wpl-tree-part, .wpl-row" : ".wpl-row:not(:disabled)")], i = all.indexOf(at);
    let to = null;
    if (e.key === "ArrowDown") to = all[i + 1];
    else if (e.key === "ArrowUp") to = all[i - 1];
    else if (e.key === "Home") to = all[0];
    else if (e.key === "End") to = all[all.length - 1];
    else if (at.dataset.fold && ((e.key === "ArrowRight" && at.getAttribute("aria-expanded") === "false")
      || (e.key === "ArrowLeft" && at.getAttribute("aria-expanded") === "true"))) { e.preventDefault(); fold(at); return; }
    else if (e.key === "ArrowRight") to = at.dataset.fold ? all[i + 1] : null;
    else if (e.key === "ArrowLeft") { const f = at.closest("ul[role=group]"); to = f && f.parentElement.querySelector(".wpl-folder"); }
    // (a row is a button, so Enter and Space press it; the file's row is not)
    else if ((e.key === " " || e.key === "Enter") && at.matches(".wpl-tree-part")) { e.preventDefault(); tick(at); return; }
    else return;
    e.preventDefault();
    if (!to) return;
    if (at.matches(".wpl-row")) at.tabIndex = -1;
    to.tabIndex = 0;
    to.focus();
  }

  btn.addEventListener("click", () => {
    shared.hidden = isOpen();
    try { localStorage.setItem(KEY, shared.hidden ? "off" : "on"); } catch { /* not kept */ }
    shared.trees.forEach((t) => t.show());
  });
  nav.addEventListener("click", onClick);
  nav.addEventListener("keydown", onKey);
  if (o.onPoint) {
    let was = "";
    const at = (row) => {
      const of = (row && row.dataset.ticks) || "";
      if (of === was) return;
      was = of;
      o.onPoint(of ? of.split(",").map(Number) : null);
    };
    const row = (e) => e.target.closest(".wpl-row, .wpl-tree-part");
    nav.addEventListener("pointerover", (e) => at(row(e)));
    nav.addEventListener("pointerleave", () => at(null));
    // (from the keyboard too; a row left focused by a click is not pointed at)
    nav.addEventListener("focusin", (e) => { if (e.target.matches(":focus-visible")) at(row(e)); });
    nav.addEventListener("focusout", () => at(null));
  }
  const me = { btn, nav, draw, show,
    /** The window's body: the tree hides in it by its class. */
    attach: (el) => { body = el; shared.trees.add(me); if (!off && picker) off = picker.subscribe((what) => { if (what !== "started") draw(); }); show(); draw(); },
    destroy: () => { shared.trees.delete(me); if (off) off(); off = null; } };
  return me;
}
