// Responsibility: THE OPENINGS ARE CHANGED ON THE PART ITSELF (Areen, 22 Dec: "you can add inlets and outlets, they snap
// on, you can remove them"): the small menu on an opening's sticker (inlet, outlet, its name, remove), the outline of
// the hole a click would take while an opening is added, and the one line under the toolbar that says what to click,
// what was removed (with Undo) or why a change was not kept.
// Owns: those three elements. Boundaries: it reads and changes nothing itself - the stage (viewer/geometry_stage.js)
// hands in what an opening is now and what each press does.
import { bindSeg, segHtml, setSeg } from "./toolbar.js";
import { shield } from "./view_controls.js";
import { esc } from "../core/format.js";
import { attr } from "../render/geometry_form.js";

/** The name a role gives an opening nobody named: "outlet", or the first number free ("outlet_2") once others say the
 *  role (`taken`: names in use). */
export function roleName(role, taken) {
  const have = new Set(taken.map((n) => String(n).trim().toLowerCase()));
  const numbered = [...have].some((n) => n.startsWith(role + "_") && /^\d+$/.test(n.slice(role.length + 1)));
  if (!have.has(role) && !numbered) return role;
  let k = have.has(role) ? 2 : 1;
  while (have.has(`${role}_${k}`)) k += 1;
  return `${role}_${k}`;
}
/** Whether a name only says a role or a number (the check's own, never the user's words). */
export const plainName = (name) => /^\s*$|^(inlet|outlet|opening|not_an_opening)([_ ]?\d+)?$/i.test(String(name || ""));

/** The outline of a hole or a flat face, as a closed loop of points a hair in front of it (metres). `diag`: the part's. */
export function rimOf(o, diag) {
  const c = o.centroid_m || (o.centroid_mm || [0, 0, 0]).map((v) => v / 1000), n = o.normal || [0, 0, 1];
  const off = n.map((v) => v * 0.002 * diag);
  if ((o.loop_m || []).length > 2) return o.loop_m.map((q) => q.map((v, i) => v + off[i]));
  const r = (o.diameter_mm || Math.max(o.width_mm || 0, o.height_mm || 0)) / 2000;
  if (!(r > 0)) return [];
  const a = Math.abs(n[2]) < 0.9 ? [0, 0, 1] : [1, 0, 0];
  const cross = (p, q) => [p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0]];
  const u = cross(n, a), L = Math.hypot(...u) || 1, e1 = u.map((v) => v / L), e2 = cross(n, e1);
  return Array.from({ length: 64 }, (_, k) => {
    const t = (2 * Math.PI * k) / 64;
    return c.map((v, i) => v + off[i] + r * (Math.cos(t) * e1[i] + Math.sin(t) * e2[i]));
  });
}

/**
 * @param {object} s  {host, overlay, opening(id) -> {id, name, role} or null, sticker(id) -> element,
 *                     setRole(id, role), rename(id, name), remove(id), closed()}
 */
export function openingTools(s) {
  const { host } = s;
  let menu = null, at = null, line = null, lineTimer = 0;

  function place() {
    if (!menu || at == null) return;
    const el = s.sticker(at);
    if (!s.opening(at) || !el) { close(); return; }
    if (el.style.display === "none") { menu.style.visibility = "hidden"; return; }     // turned out of the view
    menu.style.visibility = "";
    const x = parseFloat(el.style.left) || 0, y = parseFloat(el.style.top) || 0, bar = host.querySelector(".vt");
    // under its sticker, above it when there is no room, inside the canvas and never under the toolbar
    const top = y + 14 + menu.offsetHeight < host.clientHeight ? y + 14 : y - 14 - menu.offsetHeight;
    menu.style.left = Math.max(8, Math.min(x - menu.offsetWidth / 2, host.clientWidth - menu.offsetWidth - 8)) + "px";
    menu.style.top = Math.max(bar ? bar.offsetTop + bar.offsetHeight + 8 : 8, top) + "px";
  }
  function open(id) {
    const o = s.opening(id);
    if (!o) return;
    close();
    at = id;
    menu = document.createElement("div");
    menu.className = "v-ov gc-port"; menu.setAttribute("role", "dialog"); menu.setAttribute("aria-label", `Opening ${id}`);
    menu.innerHTML = `${segHtml("port-role", [["inlet", "Inlet"], ["outlet", "Outlet"]], o.role, "What it is")}
      <input class="gc-port-name" value="${attr(o.name)}" maxlength="40" aria-label="Name" spellcheck="false">
      <button type="button" class="vo-item gc-port-x">Remove</button>`;
    host.appendChild(menu);
    shield(menu);
    const name = menu.querySelector(".gc-port-name");
    bindSeg(menu, "port-role", (role) => { s.setRole(at, role); name.value = (s.opening(at) || {}).name || name.value; });
    const keep = () => { const v = name.value.trim(), was = (s.opening(at) || {}).name;
      if (v && v !== was) s.rename(at, v); else name.value = was || ""; };
    name.onchange = keep;
    name.onkeydown = (e) => { e.stopPropagation(); if (e.key === "Enter") { keep(); close(); } if (e.key === "Escape") close(); };
    menu.querySelector(".gc-port-x").onclick = () => { const id2 = at; close(); s.remove(id2); };
    place();
  }
  function close() {
    if (!menu) return;
    const name = menu.querySelector(".gc-port-name"), id = at, m = menu, o = s.opening(id);
    menu = null; at = null;                       // (first: the name kept below draws the stage again)
    if (o && name.value.trim() && name.value.trim() !== o.name) s.rename(id, name.value.trim());
    m.remove();
    s.closed();
  }
  /** The openings changed under the menu (Opus set one): it says them as they are, or goes with its opening. */
  function follow() {
    if (!menu) return;
    const o = s.opening(at), name = menu.querySelector(".gc-port-name");
    if (!o) { menu.remove(); menu = null; at = null; s.closed(); return; }
    setSeg(menu, "port-role", o.role);
    if (document.activeElement !== name) name.value = o.name;
  }

  /** The one line under the toolbar. `undo`: a function, with the word Undo beside it. `ms`: gone after so long. */
  function say(text, { undo = null, ms = 0 } = {}) {
    clearTimeout(lineTimer);
    if (!text) { if (line) line.remove(); line = null; return; }
    if (!line) { line = document.createElement("div"); line.className = "gs-legend gc-said-line"; line.setAttribute("role", "status");
      host.appendChild(line); shield(line); }
    line.innerHTML = `<span>${esc(text)}</span>${undo ? '<button type="button" class="vo-link">Undo</button>' : ""}`;
    if (undo) line.querySelector("button").onclick = () => { say(""); undo(); };
    const bar = host.querySelector(".vt");
    if (bar) { line.style.left = bar.offsetLeft + "px"; line.style.top = bar.offsetTop + bar.offsetHeight + 8 + "px"; }
    if (ms) lineTimer = setTimeout(() => say(""), ms);
  }

  const off = s.overlay.each(place);
  // a press anywhere outside the canvas closes the menu (the stage closes it for a press on the part)
  const away = (e) => { if (menu && !host.contains(e.target)) close(); };
  document.addEventListener("pointerdown", away, true);
  return { open, close, follow, say, at: () => at, line: () => (line ? line.textContent.trim() : ""),
           stop: () => { off(); clearTimeout(lineTimer); document.removeEventListener("pointerdown", away, true);
             if (menu) menu.remove(); if (line) line.remove(); menu = null; line = null; } };
}
