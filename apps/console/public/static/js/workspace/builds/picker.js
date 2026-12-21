// Responsibility: THE ONE BUILD PICKER (Areen, 21 Dec; wave 8 lead decisions 1 and 2): a part's builds grouped the way
//                 they were made - Build 1, 2, 3 in start order, each a single mesh, a family or a mesh study, a family's
//                 or study's meshes inside it (the server's slot name - Coarse / Medium / Fine - or "Mesh k"), a rebuild on its slot's row with
//                 its replaced tries folded under it - drawn as the same plain list in the Pipeline and Viewer headers
//                 (a dropdown), the Builds list (inline) and the Compare tab (a dropdown). Its tick boxes are ONE
//                 shared state: every finished mesh is ticked unless the user unticked it (the newest MAX_CELLS when
//                 there are more), kept per part.
// Owns: the grouping (groupBuilds), the ticks (effectiveTicks and the part's store), the list's DOM (renderList) and the
//       dropdown (mountPicker).
// Boundaries: no network. The rows and studies come in through setBuilds (the workspace frame reads them); a click
//             goes out through the caller's onShow(ledger number). A ledger row keeps its own number (the chat's
//             "#14"); the build numbers here are a display grouping only (lead decision 1). Plain words, muted text,
//             no colour on a status.
import { esc } from "../../core/format.js";
import { WITH_MESH, statusWord } from "../frame/format.js";

/** The most meshes Compare draws at once (compare/window.js reads it from here). */
export const MAX_CELLS = 6;
const KIND_WORDS = { single: "Single mesh", family: "Family", study: "Mesh study" };

const cap = (s) => String(s || "").charAt(0).toUpperCase() + String(s || "").slice(1);
const delivered = (row) => !!row && WITH_MESH.has(row.status);
/* a mesh that passed its review, with or without notes: the only one a group counts as "done" */
const passed = (row) => !!row && (row.status === "passed" || row.status === "notes");

/** "845k", "1.2M", "640": a count short enough for a row. */
export function shortCount(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v <= 0) return "";
  if (v >= 1e6) return `${(v / 1e6).toFixed(v >= 1e7 ? 0 : 1)}M`;
  if (v >= 1e3) return `${Math.round(v / 1e3)}k`;
  return String(Math.round(v));
}

/* "Done" only for a mesh that passed its review; one delivered with concerns or not reviewed says so (never "Done",
   as it is never "Passed": R2, the honest status) */
function meshStatus(row) {
  if (row.status === "building") return Number(row.try) > 1 ? "Rebuilding" : "Building";
  if (row.status === "passed" || row.status === "notes") return "Done";
  return statusWord(row.status);
}

/** The meshes of one family or study: one per slot, its newest try the slot's mesh, earlier tries under it. A row the
 *  server did not place falls back to its order in the study; a family's unplaced row while others are placed is a
 *  rebuild its plan has not named yet, and waits (a family never shows more rows than slots). */
function slotsOf(rows, kind) {
  const sorted = rows.slice().sort((a, b) => a.number - b.number);
  const placed = sorted.filter((r) => Number.isInteger(r.slot));
  const bySlot = new Map();
  if (!placed.length) sorted.forEach((r, i) => bySlot.set(i, [r]));
  else {
    for (const r of placed) { if (!bySlot.has(r.slot)) bySlot.set(r.slot, []); bySlot.get(r.slot).push(r); }
    if (kind !== "family") {
      let next = Math.max(...placed.map((r) => r.slot)) + 1;
      for (const r of sorted) if (!Number.isInteger(r.slot)) bySlot.set(next++, [r]);
    }
  }
  const slots = [...bySlot.keys()].sort((a, b) => a - b);
  return slots.map((slot, i) => {
    const tries = bySlot.get(slot).sort((a, b) => (Number(a.try) || 0) - (Number(b.try) || 0) || a.number - b.number);
    const row = tries[tries.length - 1];
    const named = tries.map((t) => t.slot_name).find(Boolean);
    // the server's slot name or "Mesh k": a row the server did not place is never guessed Coarse / Medium / Fine
    // (application/build_slots: "unplaced, never guessed"; wave 9 decision 5)
    const name = kind === "family" && named ? cap(named) : `Mesh ${i + 1}`;
    const earlier = tries.slice(0, -1).map((t, k) => ({
      row: t, n: t.number, try: Number(t.try) || k + 1,
      words: `try ${Number(t.try) || k + 1} (replaced)${tries[k + 1].why ? `: ${tries[k + 1].why}` : ""}`,
    }));
    return { slot, name, row, n: row.number, status: meshStatus(row), count: delivered(row) ? shortCount((row.facts || {}).cells) : "",
             earlier };
  });
}

/** A family's or study's status in the real words (wave 9 decision 4): "Done" only when every mesh passed its review
 *  (with or without notes); else "k of n done" - k counting only those - and each other finished mesh by its own word:
 *  "0 of 3 done · 3 not reviewed", "2 of 3 done · 1 delivered with concerns". A mesh still building is the rest. */
function groupStatus(meshes, building) {
  const done = meshes.filter((m) => passed(m.row)).length;
  if (!building && done === meshes.length) return "Done";
  const said = new Map();
  for (const m of meshes) {
    if (passed(m.row) || m.row.status === "building") continue;
    const w = m.status.toLowerCase();
    said.set(w, (said.get(w) || 0) + 1);
  }
  return [`${done} of ${meshes.length} done`, ...[...said].map(([w, c]) => `${c} ${w}`)].join(" \u00b7 ");
}

/** THE GROUPING: [{k, key, kind, kindWords, meshes: [{name, n, row, status, count, earlier}], status, count, building,
 *  newest}], Build 1 first. `rows`: the builds list's rows (ledger numbers); `studies`: the part's studies (for a row
 *  whose kind the server did not send). */
export function groupBuilds(rows, studies = []) {
  const kindOf = (id, row) => {
    const k = row.study_kind || ((studies || []).find((s) => s && s.id === id) || {}).kind;
    return k === "family" ? "family" : "study";
  };
  const groups = [];
  const byStudy = new Map();
  for (const r of (rows || []).filter((x) => x && Number.isInteger(x.number))) {
    if (!r.study_id) { groups.push({ key: `b:${r.number}`, first: r.number, rows: [r], kind: "single" }); continue; }
    let g = byStudy.get(r.study_id);
    if (!g) { g = { key: `s:${r.study_id}`, study: r.study_id, first: r.number, rows: [], kind: kindOf(r.study_id, r) }; byStudy.set(r.study_id, g); groups.push(g); }
    g.rows.push(r);
    g.first = Math.min(g.first, r.number);
    if (r.study_kind) g.kind = r.study_kind === "family" ? "family" : "study";
  }
  groups.sort((a, b) => a.first - b.first);
  return groups.map((g, i) => {
    const meshes = g.kind === "single"
      ? [{ slot: 0, name: "", row: g.rows[0], n: g.rows[0].number, status: meshStatus(g.rows[0]),
           count: delivered(g.rows[0]) ? shortCount((g.rows[0].facts || {}).cells) : "", earlier: [] }]
      : slotsOf(g.rows, g.kind);
    const building = g.rows.some((r) => r.status === "building");
    const status = g.kind === "single" ? meshes[0].status : groupStatus(meshes, building);
    return { k: i + 1, key: g.key, study: g.study || null, kind: g.kind, kindWords: KIND_WORDS[g.kind], meshes, status,
             count: g.kind === "single" ? meshes[0].count : "", building, newest: Math.max(...g.rows.map((r) => r.number)) };
  });
}

/** Where ledger row `n` sits: {group, mesh, earlier} (earlier: a replaced try), else null. */
export function findRow(groups, n) {
  for (const g of groups || []) for (const m of g.meshes) {
    if (m.n === n) return { group: g, mesh: m, earlier: null };
    const e = m.earlier.find((x) => x.n === n);
    if (e) return { group: g, mesh: m, earlier: e };
  }
  return null;
}

/** "Build 2", "Build 2 · Medium", "Build 2 · Medium, try 1": what a window's header says for ledger row `n`; "" for a
 *  row not known here (the ledger number is never said: wave 9 decision 5). */
export function rowLabel(groups, n) {
  const at = findRow(groups, n);
  if (!at) return "";
  const base = `Build ${at.group.k}`;
  if (at.group.kind === "single") return base;
  return `${base} · ${at.mesh.name}${at.earlier ? `, try ${at.earlier.try}` : ""}`;
}

/** THE ONE NAME OF A BUILD IN WORDS THE USER READS (wave 9 decision 5): ledger row `n` named the way the picker names
 *  it - "Build 3", or "Build 2 · Medium" for a family's or study's mesh - in the chat's run blocks, the compare cells,
 *  the plot and the checks windows alike. A ledger number ("#14") stays internal: API fields, data-* and logs only.
 *  Before the part's builds are read (or for a row not among them) it is plain "Build"; nameHtml's span is renamed in
 *  place the moment they are. */
export const UNNAMED = "Build";
export function buildName(n) {
  return rowLabel(S.groups, Number(n)) || UNNAMED;
}
/** buildName as HTML: a span that is renamed in place whenever the part's builds are read again (setBuilds). */
export function nameHtml(n) {
  const k = Number(n);
  return Number.isInteger(k) ? `<span class="bp-said" data-build-name="${k}">${esc(buildName(k))}</span>` : esc(UNNAMED);
}
/** "Build 1 and Build 2 · Fine", "Build 1, Build 3 and Build 4": a list of builds in words. */
export function namesList(numbers) {
  const b = (numbers || []).map(buildName);
  return b.length <= 2 ? b.join(" and ") : `${b.slice(0, -1).join(", ")} and ${b[b.length - 1]}`;
}
function renameSaid() {
  if (typeof document === "undefined") return;
  document.querySelectorAll("[data-build-name]").forEach((el) => {
    const t = buildName(el.dataset.buildName);
    if (el.textContent !== t) el.textContent = t;
  });
}

/** "Medium", "Medium, try 2", "Mesh 3": a family's or study's mesh as its run block names it (a rebuild keeps its slot's
 *  name, never a new number); "" for a single build or a row not known here. */
export function meshLabel(groups, n) {
  const at = findRow(groups, n);
  if (!at || at.group.kind === "single") return "";
  const t = at.earlier ? at.earlier.try : Number(at.mesh.row.try) || 1;
  return `${at.mesh.name}${t > 1 || at.earlier ? `, try ${t}` : ""}`;
}

/** The ledger numbers of every slot's mesh that finished, oldest first. */
export function finishedMeshes(groups) {
  return (groups || []).flatMap((g) => g.meshes).filter((m) => delivered(m.row)).map((m) => m.n).sort((a, b) => a - b);
}

/** THE TICKS: the newest `max` finished meshes the user did not untick, plus every mesh the user ticked. */
export function effectiveTicks(groups, on = new Set(), off = new Set(), max = MAX_CELLS) {
  const auto = finishedMeshes(groups).slice(-max).filter((n) => !off.has(n));
  const all = new Set((groups || []).flatMap((g) => g.meshes.map((m) => m.n)));
  return new Set([...auto, ...[...on].filter((n) => all.has(n))]);
}

/* ---------------------------------------------------------------- the part's one shared state */

const S = { sid: null, rows: [], studies: [], groups: [], on: new Set(), off: new Set(), seen: null, subs: new Set() };
const KEY = (sid) => `hexera.picks.${sid}`;

function emit(what, n) { for (const fn of [...S.subs]) { try { fn(what, n); } catch (e) { console.warn("build picker", e); } } }

/** A new part: its kept ticks are read; nothing is known of its builds yet. */
export function setPart(sid) {
  if (sid === S.sid) return;
  Object.assign(S, { sid, rows: [], studies: [], groups: [], on: new Set(), off: new Set(), seen: null });
  try {
    const kept = JSON.parse(localStorage.getItem(KEY(sid)) || "{}") || {};
    S.on = new Set((kept.on || []).map(Number)); S.off = new Set((kept.off || []).map(Number));
  } catch { /* none kept */ }
  emit("builds");
}

/** The part's rows (and studies) as read now. A row first seen building after the first read is a build just started:
 *  the windows that follow the newest build jump to it ("started"). */
export function setBuilds(rows, studies = S.studies) {
  S.rows = (rows || []).slice();
  S.studies = studies || [];
  S.groups = groupBuilds(S.rows, S.studies);
  // (only the server's own rows: a row a push drew before its record was read is followed once its record is there)
  const real = S.rows.filter((r) => !r.live);
  const started = S.seen ? real.filter((r) => !S.seen.has(r.number) && r.status === "building").map((r) => r.number) : [];
  S.seen = new Set(real.map((r) => r.number));
  renameSaid();
  emit("builds");
  if (started.length) emit("started", Math.max(...started));
}

export const groups = () => S.groups;
export const rows = () => S.rows;
/** The ticked ledger numbers, ascending. */
export function ticked() { return [...effectiveTicks(S.groups, S.on, S.off)].sort((a, b) => a - b); }
/** The ticked meshes that finished: what Compare shows. */
export function tickedFinished() { const t = new Set(ticked()); return finishedMeshes(S.groups).filter((n) => t.has(n)); }

/** Tick or untick ledger rows (a build's row ticks all its meshes). Kept per part. */
export function setTicks(numbers, on) {
  for (const n of numbers) {
    if (on) { S.on.add(n); S.off.delete(n); } else { S.off.add(n); S.on.delete(n); }
  }
  try { if (S.sid) localStorage.setItem(KEY(S.sid), JSON.stringify({ on: [...S.on], off: [...S.off] })); } catch { /* not kept */ }
  emit("ticks");
}

/** fn(what, n): "builds" (the rows changed), "ticks", "started" (n: the build that just started). Returns the off. */
export function subscribe(fn) { S.subs.add(fn); return () => S.subs.delete(fn); }

/* ---------------------------------------------------------------- the list */

function tickHtml(state, nums, label) {
  return `<span class="bp-tick" role="checkbox" tabindex="0" aria-checked="${state}" aria-label="${esc(label)}"`
    + ` data-ticks="${nums.join(",")}"></span>`;
}

/** The list's HTML. `o`: {groups, ticked:Set, shown (ledger n), open:Set (group keys opened), nameTitle (the words a
 *  name says on hover when a click opens it in the Viewer: on every row but one still building, which opens nothing)}. */
export function listHtml(o) {
  const t = o.ticked || new Set(), open = o.open || new Set();
  const tip = (row) => (o.nameTitle && row && row.status !== "building" ? ` title="${esc(o.nameTitle)}"` : "");
  if (!(o.groups || []).length) return `<p class="bp-none">No builds yet.</p>`;
  const rowsHtml = [];
  for (const g of o.groups) {
    const nums = g.meshes.map((m) => m.n), on = nums.filter((n) => t.has(n)).length;
    const state = on === 0 ? "false" : on === nums.length ? "true" : "mixed";
    const many = g.kind !== "single";
    const isOpen = many && (open.has(g.key) || g.meshes.some((m) => m.n === o.shown || m.earlier.some((e) => e.n === o.shown)));
    const shown = !many && g.meshes[0].n === o.shown;
    rowsHtml.push(`<div class="bp-row bp-build${shown ? " is-shown" : ""}" data-key="${esc(g.key)}" data-n="${g.newest}">`
      + tickHtml(state, nums, `Tick Build ${g.k}`)
      + `<button type="button" class="bp-name" data-show="${many ? g.meshes[g.meshes.length - 1].n : g.meshes[0].n}"`
      + (many && g.study ? ` data-group="${esc(g.study)}"` : "")
      + `${tip((many ? g.meshes[g.meshes.length - 1] : g.meshes[0]).row)}>Build ${g.k}</button>`
      + `<span class="bp-kind">${esc(g.kindWords)}`
      + (many ? ` <button type="button" class="bp-fold" data-fold="${esc(g.key)}" aria-expanded="${isOpen}"`
               + ` aria-label="${isOpen ? "Fold" : "Open"} Build ${g.k}">${isOpen ? "\u25BE" : "\u25B8"}</button>` : "")
      + `</span><span class="bp-status">${esc(g.status)}</span><span class="bp-count">${esc(g.count)}</span></div>`);
    if (!isOpen) continue;
    for (const m of g.meshes) {
      rowsHtml.push(`<div class="bp-row bp-mesh${m.n === o.shown ? " is-shown" : ""}" data-n="${m.n}">`
        + tickHtml(t.has(m.n) ? "true" : "false", [m.n], `Tick Build ${g.k} ${m.name}`)
        + `<button type="button" class="bp-name" data-show="${m.n}"${tip(m.row)}>${esc(m.name)}</button><span class="bp-kind"></span>`
        + `<span class="bp-status">${esc(m.status)}</span><span class="bp-count">${esc(m.count)}</span></div>`);
      if (!m.earlier.length) continue;
      const tryOpen = open.has(`t:${m.n}`) || m.earlier.some((e) => e.n === o.shown);
      rowsHtml.push(`<div class="bp-tries"><button type="button" class="bp-fold bp-tries-fold" data-fold="t:${m.n}"`
        + ` aria-expanded="${tryOpen}">${tryOpen ? "\u25BE" : "\u25B8"} ${m.earlier.length === 1 ? "1 earlier try" : `${m.earlier.length} earlier tries`}</button></div>`);
      if (tryOpen) {
        for (const e of m.earlier) {
          rowsHtml.push(`<div class="bp-row bp-try${e.n === o.shown ? " is-shown" : ""}" data-n="${e.n}"><span></span>`
            + `<button type="button" class="bp-name bp-try-name" data-show="${e.n}"${tip(e.row)}>${esc(e.words)}</button></div>`);
        }
      }
    }
  }
  return `<div class="bp-list" role="list">${rowsHtml.join("")}</div>`;
}

/** Draw the list into `host` and wire it: a name shows that row (onShow(n, {study?}): `study` when the name is a
 *  family's or study's own row), a tick box ticks through the shared
 *  state, a fold opens a family. `o`: {shown, onShow, open: Set (kept by the caller, so a redraw keeps it), groups
 *  (default: the part's, from the shared state)}. */
export function renderList(host, o = {}) {
  const open = o.open || (host.__bpOpen = host.__bpOpen || new Set());
  const draw = () => {
    host.innerHTML = listHtml({ groups: o.groups || S.groups, ticked: new Set(ticked()), shown: o.shown, open,
                                nameTitle: o.nameTitle });
    host.querySelectorAll(".bp-tick").forEach((el) => {
      const go = (e) => {
        e.preventDefault(); e.stopPropagation();
        const nums = el.dataset.ticks.split(",").filter(Boolean).map(Number);
        setTicks(nums, el.getAttribute("aria-checked") !== "true");
      };
      el.addEventListener("click", go);
      el.addEventListener("keydown", (e) => { if (e.key === " " || e.key === "Enter") go(e); });
    });
    host.querySelectorAll(".bp-name").forEach((b) => b.addEventListener("click", (e) => {
      e.stopPropagation();
      // (a family's or study's own row says so: the Pipeline shows the whole family for it, a mesh's row that mesh)
      if (o.onShow) o.onShow(Number(b.dataset.show), b.dataset.group ? { study: b.dataset.group } : {});
    }));
    host.querySelectorAll(".bp-fold").forEach((b) => b.addEventListener("click", (e) => {
      e.stopPropagation();
      const k = b.dataset.fold;
      if (open.has(k)) open.delete(k); else open.add(k);
      draw();
    }));
  };
  draw();
  return draw;
}

/* ---------------------------------------------------------------- the dropdown */

/** One dropdown in a window's header: a button naming the shown build ("Build 2 ▾", or `label` when the caller has
 *  its own words) that opens the list under it. `o`: {shown: () => n, onShow(n), label?: () => text, nameTitle?}. Redraws itself
 *  on every change of the rows or the ticks. Returns {redraw, close, destroy}. */
export function mountPicker(host, o = {}) {
  host.classList.add("bp");
  host.innerHTML = `<button type="button" class="bp-btn" aria-haspopup="true" aria-expanded="false"></button>`
    + `<div class="bp-pop" hidden></div>`;
  const btn = host.querySelector(".bp-btn"), pop = host.querySelector(".bp-pop"), open = new Set();
  const shown = () => (o.shown ? o.shown() : null);
  const label = () => (o.label ? o.label() : rowLabel(S.groups, shown())) || "Builds";
  const draw = () => {
    btn.textContent = `${label()} \u25BE`;
    btn.hidden = !S.groups.length && !o.label;
    if (!pop.hidden) { renderList(pop, { shown: shown(), open, onShow: pick, nameTitle: o.nameTitle }); place(); }
  };
  // while open, the list lives on the page's body, fixed under its button: a panel that scrolls, clips or has a glass
  // filter (the Viewer's facts panel) never cuts it; it is kept inside the window (opened leftward near the right edge)
  const close = () => { pop.hidden = true; btn.setAttribute("aria-expanded", "false"); if (pop.parentElement !== host) host.append(pop); };
  const place = () => {
    if (pop.hidden) return;
    const b = btn.getBoundingClientRect(), w = pop.offsetWidth;
    pop.style.top = `${Math.round(b.bottom + 6)}px`;
    pop.style.left = `${Math.round(Math.max(8, Math.min(b.left, window.innerWidth - 8 - w)))}px`;
  };
  window.addEventListener("resize", place);
  const onScroll = (e) => { if (!pop.hidden && !pop.contains(e.target)) place(); };
  document.addEventListener("scroll", onScroll, true);
  const pick = (n, how) => { close(); if (o.onShow) o.onShow(n, how || {}); draw(); };
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (!pop.hidden) { close(); return; }
    pop.hidden = false; btn.setAttribute("aria-expanded", "true");
    document.body.append(pop);
    draw();
    place();
  });
  const away = (e) => { if (!pop.hidden && !host.contains(e.target) && !pop.contains(e.target)) close(); };
  const key = (e) => { if (e.key === "Escape" && !pop.hidden) { close(); btn.focus(); } };
  document.addEventListener("click", away, true);
  document.addEventListener("keydown", key);
  const off = subscribe(() => { if (host.isConnected) draw(); else close(); });
  draw();
  return { redraw: draw, close, destroy: () => {
    off(); document.removeEventListener("click", away, true); document.removeEventListener("keydown", key);
    document.removeEventListener("scroll", onScroll, true); window.removeEventListener("resize", place); pop.remove();
  } };
}
