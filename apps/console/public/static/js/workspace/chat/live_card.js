// Responsibility: THE ONE SLOT right above the chat box (Areen, 18 Dec), one thing at a time: a part that could not be
// read; and the part's one live card, with why its Proceed is closed beside it, as a STRUCTURED FORM (brief
// item 5, mockups v2 b_card_*, approved 21 Dec): goal, settings, limits, a family's variables, outputs - the real rows
// of contracts/workspace.CardForm, the editable ones editable. SAVE, THEN PROCEED (Areen, 21 Dec): an edit stays on the
// page and adds nothing to the chat (no message, no bubble); a quiet Save lights only while something differs from the
// saved card and writes the same card's next revision; Proceed waits while there are unsaved changes and builds the
// saved revision. A value that can't work is said on its own row, in the server's words (never a guess made here).
// Once approved, the same card is drawn in the conversation as the record of what was approved (drawRecord).
// Boundaries: it draws what the server sent (LiveCard, its form, GET /chat/card's part_reading) and makes up no number;
// the fixed words are the slot's own states, section names and the two repair options. Saves go through deps.save
// (shell/composer.saveCardEdits: the repair pick's route, then POST /chat/card/{sid}/save with the ops of
// application/card_form); the press through deps.press (composer.pressCard), with the card's id and revision. Wired
// by chat/index.js; it keeps nothing across a reload (the server's card does).

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const CHEV = `<svg class="lc-chev" viewBox="0 0 12 12" aria-hidden="true"><path d="M3.5 7.5 6 5l2.5 2.5"/></svg>`;
const TICK = `<svg class="lc-tick" viewBox="0 0 12 12" aria-hidden="true"><path d="M2.5 6.4 5 8.9l4.5-5.4"/></svg>`;
const X = `<svg viewBox="0 0 12 12" aria-hidden="true"><path d="M3.5 3.5l5 5m0-5-5 5"/></svg>`;

import { bodyLength, floorInto, flowOfCard, tellCardFlow } from "../../core/card_flow.js";
import { get as getState } from "../../core/state.js";
import { measuringWords } from "../../shell/reading_line.js";

/** Why Proceed is closed when the page knows it before the server says so (the server's `missing` says every other reason). */
const READ_FIRST = "The part is still being read. Proceed opens as soon as its size and faces are known.";
const WHILE_OPUS = "Opus is still answering. The card may change.";
/** The rows Proceed waits for that have no value yet (the server closes it for them too, and its `missing` names them). */
const openRows = (card) => ((card.form || {}).settings || []).filter((r) => r.asks && (r.value === null || r.value === ""));

/** The two ways a part can go into the mesher, the first the default. */
export const REPAIR = {
  direct: { label: "Mesh directly", line: "Uses your file as it is." },
  repair: { label: "Repair CAD first", line: "Fixes gaps and open edges first. Can take a while, and may change your part." },
};
/** A limit's operator as a person reads it (the form's FormOp). */
const OP_WORDS = { "<=": "≤", ">=": "≥", "<": "<", ">": ">", "==": "=", "~": "about" };

/** Everything else the plan holds (the form's `details`): the commands of every closed line, and every row there is. */
const itemsOf = (f) => (f.details || []).flatMap((d) => [...d.items, ...(d.others || [])]);
const settingsOf = (f) => [...(f.settings || []), ...itemsOf(f).flatMap((i) => i.rows)];
const rowsOf = (card) => ((card && card.rows) || []).filter((r) => Array.isArray(r) && r.length);
const isTable = (rows) => rows.some((r) => r.length > 2);

/* ------------------------------------------------------------------ values */
/** A typed number as the form reads it ("2,000,000" -> 2000000), or null when it is not one. */
export function numOf(v) {
  if (typeof v === "number") return Number.isFinite(v) ? v : null;
  const t = String(v ?? "").replace(/[,\s]/g, "");
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) ? n : null;
}
/** A saved number as the card shows it: grouped thousands, no trailing zeros. */
export function fmt(v) {
  if (typeof v === "number") return v.toLocaleString("en-US", { maximumFractionDigits: 6 });
  return String(v ?? "");
}
/** Whether what is on screen is the saved value: a number typed another way ("1.0", "1") is the same number. */
export function sameValue(now, saved) {
  if (typeof saved === "boolean" || typeof now === "boolean") return now === saved;
  if (typeof saved === "number") { const n = numOf(now); return n !== null && n === saved; }
  if (typeof now === "number" && typeof saved !== "number") return false;
  return String(now ?? "") === String(saved ?? "");
}
const choiceLabel = (row, v) => {
  const c = (row.allowed || []).find((x) => x.value === v);
  return c ? c.label : fmt(v);
};
/** A number only read here (a family's range): four significant figures, as the server's own rows say it. */
const shown = (v) => (typeof v === "number" && !Number.isInteger(v) ? Number(v.toPrecision(4)).toLocaleString("en-US", { maximumFractionDigits: 6 }) : fmt(v));
const rangeWords = (v, unit) => `${shown(v)}${unit ? ` ${unit}` : ""}`;
const valueWords = (v, unit) => (v === true ? "On" : v === false ? "Off" : `${fmt(v)}${unit ? ` ${unit}` : ""}`);

/* ------------------------------------------------------------------ the record's pieces (the conversation) */
/** The card's plan: label and value rows, or a table (its first row the head) when a row has more than two cells. */
export function planHtml(card) {
  const rows = rowsOf(card);
  if (!rows.length) return "";
  if (isTable(rows)) {
    const cells = (r, tag) => r.map((c) => `<${tag}>${esc(c)}</${tag}>`).join("");
    return `<div class="lc-tablewrap"><table class="lc-table"><thead><tr>${cells(rows[0], "th")}</tr></thead><tbody>`
      + rows.slice(1).map((r) => `<tr>${cells(r, "td")}</tr>`).join("") + "</tbody></table></div>";
  }
  return `<dl class="lc-rows">` + rows.map(([k, v]) => `<div class="lc-row"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("") + "</dl>";
}

/** The card's one line, closed: the server's own when it sends one, else what its rows say, in order (a table: its
 *  first column). */
export function shortLine(card) {
  if (card && typeof card.short === "string" && card.short.trim()) return card.short.trim();
  const rows = rowsOf(card);
  const said = isTable(rows) ? rows.slice(1).map((r) => r[0]) : rows.slice(0, 4).map((r) => r[1] ?? r[0]);
  return said.map((s) => String(s ?? "").trim()).filter(Boolean).join(" · ");
}

const headHtml = (card, open, mark = "") => {
  const short = shortLine(card);
  return `<button type="button" class="lc-head" aria-expanded="${open}">${mark || CHEV}`
    + `<span class="lc-title">${esc(card.title)}</span>`
    + (short ? `<span class="lc-short" title="${esc(short)}">${esc(short)}</span>` : "") + "</button>";
};

/* ------------------------------------------------------------------ the form */
/** The card's title line beside its name, from its form: how many meshes a family makes, what the mesh is for. */
export function subLine(card) {
  const f = card.form || {}, out = [];
  const n = (f.variables || []).map((v) => v.count).find((c) => Number.isInteger(c) && c > 1);
  if (n) out.push(`${n} meshes`);
  const a = f.goal && f.goal.analysis;
  if (a) out.push(`for ${String(a).toUpperCase()}`);
  return out.join(", ");
}

/** The user's edits on one card, against its saved values (form.saved). Pure: the slot draws from it, the tests read it.
 *  edits: row id -> the value on screen; removed: row ids taken off; added: limits added [{metric, raw}]; repair: the
 *  pick, when it differs from the card's. */
export function newEdits() { return { edits: new Map(), removed: new Set(), added: [], repair: null }; }

/** The row ids that differ from the saved card, in the form's order. */
export function changedIds(card, ed) {
  const f = (card && card.form) || {}, saved = f.saved || {}, out = [];
  if (ed.repair && card.repair && ed.repair !== card.repair.choice) out.push("repair");
  const look = (id) => {
    if (ed.removed.has(id)) out.push(id);
    else if (ed.edits.has(id) && !sameValue(ed.edits.get(id), saved[id])) out.push(id);
  };
  for (const r of f.settings || []) look(r.id);
  for (const i of itemsOf(f)) if (ed.removed.has(i.id)) out.push(i.id); else i.rows.forEach((r) => look(r.id));
  for (const l of f.limits || []) look(l.id);
  for (const a of ed.added) out.push(`limit:${a.metric}`);
  for (const o of f.outputs || []) look(o.id);
  return out;
}

/** THE SAVE, as application/card_form's ops (the page's diff against the saved card), each with the row it is about:
 *  {repair, ops, ids}. A number is sent as typed when it is not one, so the server says why on its row. */
export function saveOf(card, ed) {
  const f = (card && card.form) || {}, saved = f.saved || {}, ops = [], ids = [];
  const value = (raw, row) => (row && row.allowed ? raw : typeof raw === "string" ? (numOf(raw) ?? raw.trim()) : raw);
  const push = (op, id) => { ops.push(op); ids.push(id); };
  for (const r of f.settings || []) {
    const where = Array.isArray(r.where) ? { where: r.where } : {};
    if (ed.removed.has(r.id)) push({ op: "remove_local_size", where: r.where || [] }, r.id);
    else if (ed.edits.has(r.id) && !sameValue(ed.edits.get(r.id), saved[r.id]))
      push({ op: "set", key: r.key, ...where, value: value(ed.edits.get(r.id), r) }, r.id);
  }
  for (const i of itemsOf(f)) {
    if (ed.removed.has(i.id)) push({ op: "remove_detail", id: i.id }, i.id);
    else for (const r of i.rows) if (ed.edits.has(r.id) && !sameValue(ed.edits.get(r.id), saved[r.id]))
      push({ op: "set_detail", id: r.id, value: value(ed.edits.get(r.id), r) }, r.id);
  }
  for (const l of f.limits || []) {
    if (ed.removed.has(l.id)) push({ op: "remove_limit", metric: l.metric }, l.id);
    else if (ed.edits.has(l.id) && !sameValue(ed.edits.get(l.id), saved[l.id]))
      push({ op: "add_limit", metric: l.metric, value: value(ed.edits.get(l.id)) }, l.id);
  }
  for (const a of ed.added) push({ op: "add_limit", metric: a.metric, value: value(a.raw) }, `limit:${a.metric}`);
  for (const o of f.outputs || []) {
    if (ed.edits.has(o.id) && ed.edits.get(o.id) !== saved[o.id]) push({ op: "tick_output", format: o.format, ticked: !!ed.edits.get(o.id) }, o.id);
  }
  const repair = ed.repair && card.repair && ed.repair !== card.repair.choice ? ed.repair : null;
  return { repair, ops, ids };
}

/** The edits that still stand on the card's next revision: one whose row went is gone; one whose saved value changed
 *  meanwhile is the server's now when Opus was `asked` (the answer to a message, or this Save), and the user's still when
 *  nobody did (more of the part was measured): a row they touched is never changed under their hands. */
export function carryEdits(prev, next, ed, asked = true) {
  const was = (prev && prev.form && prev.form.saved) || {}, now = (next && next.form && next.form.saved) || {};
  const out = newEdits();
  const stands = (id) => id in now && (!asked || JSON.stringify(was[id]) === JSON.stringify(now[id]));
  for (const [id, v] of ed.edits) if (stands(id)) out.edits.set(id, v);
  for (const id of ed.removed) if (stands(id)) out.removed.add(id);
  const offered = new Set(((next && next.form && next.form.limit_choices) || []).map((c) => c.metric));
  out.added = ed.added.filter((a) => offered.has(a.metric));
  const pick = prev && prev.repair ? prev.repair.choice : null;
  if (ed.repair && next && next.repair && !next.repair.locked && next.repair.choice === pick && ed.repair !== pick) out.repair = ed.repair;
  return out;
}

/* ------------------------------------------------------------------ the slot */
/** The slot in its place above the chat box. host() -> the chat box's bar. deps: { press(card) -> a promise of "" when
 *  it started, else of the one plain line that says why not; save({repair, ops}) -> a promise of {ok, line, rows};
 *  part: {away(), show()} the plan's part, when a mesh has its place on screen }.
 *  Returns { show({card, part_reading}), turn(state), clear(), el(), card(), mode() }. */
export function createLiveCard(host, deps) {
  let card = null, reading = null, folded = false, line = "", sending = false, working = false, saving = false;
  let ed = newEdits(), bad = new Map(), el = null;
  let answered = false;                                    // (Opus was asked since the card was last drawn anew)
  let down = false, late = null;                           // (a press under way on the card, and what came during it)
  const more = new Set();                                  // (the closed lines opened, and the places picked under one)

  /* what the slot shows now: one thing at a time */
  function mode() {
    if (card && card.state === "waiting") return "card";
    // (with the basics read the part is known: only what could not be measured is said, and nothing with nothing to say)
    if (reading && reading.state === "failed" && (!reading.basics || measuringWords(reading))) return "failed";
    return "";
  }

  /* Proceed waits for the part's basics alone; what is measured after them is said beside it and holds nothing back */
  const isRead = () => !!(reading && reading.state === "running" && !reading.basics);
  function ofTheRest() {
    if (!reading || !reading.basics) return "";
    const still = measuringWords(reading, 2);              // (two lines beside the buttons, so the card keeps its height)
    return still ? `${still}. ${reading.state === "failed" ? "The mesh can still be built." : "Proceed does not wait for it."}` : "";
  }
  const many = () => card && (card.kind === "family" || card.kind === "study");

  function status() {
    const changed = changedIds(card, ed);
    const open = openRows(card);
    const go = card.can_approve && !open.length && !changed.length && !sending && !saving && !working && !isRead();
    const n = bad.size;
    const word = sending ? "Starting…" : saving ? "Saving…" : isRead() ? "Still reading your part…" : working ? "Updating…"
      : n ? (n === 1 ? "Fix one value" : `Fix ${n} values`) : changed.length ? "Changed" : go ? "Waits for Proceed" : card.missing_row || open.length ? "Waits for you" : "Proceed is closed";
    // (beside a closed Proceed stands why it is closed, whatever closes it)
    const foot = n ? (n === 1 ? "One value can't work. Nothing was saved." : `${n} values can't work. Nothing was saved.`)
      : changed.length ? `${changed.length} change${changed.length === 1 ? "" : "s"}, not saved. Proceed opens after Save.`
        : line || card.missing || (isRead() ? READ_FIRST : working ? WHILE_OPUS : "") || (open.length ? `Not set yet: ${[...new Set(open.map((r) => r.label))].join(", ")}.` : "") || card.note || ofTheRest() || `Only Proceed starts the ${many() ? "meshes" : "mesh"}.`;
    // (Save waits while Opus answers: that turn ends by putting its plan on the card - application/card_press)
    return { changed, go, word, foot, canSave: changed.length > 0 && !saving && !sending && !working };
  }

  /* -------- rows */
  const removeBtn = (id, what) => `<button type="button" class="lc-x" data-remove="${esc(id)}" aria-label="Remove ${esc(what)}">${X}</button>`;
  const why = (id) => (bad.has(id) ? `<p class="lc-why" role="alert">${esc(bad.get(id))}</p>` : "");

  function numberField(id, now, unit, label, editable, row = null) {
    if (!editable) return `<span class="lc-val">${esc(valueWords(now, unit))}</span>`;
    const shown = typeof now === "number" ? fmt(now) : String(now ?? "");
    const text = !!row && !row.range;                      // (a name or a formula, not a number)
    return `<span class="lc-num${text ? " lc-text" : ""}"><input type="text" inputmode="${text ? "text" : "decimal"}" autocomplete="off" spellcheck="false" data-edit="${esc(id)}"`
      + ` value="${esc(shown)}"${row && row.value === null ? ` placeholder="${row.asks ? "Not set yet" : "Automatic"}"` : ""} aria-label="${esc(label)}">${unit ? `<span class="lc-unit">${esc(unit)}</span>` : ""}</span>`;
  }

  function choiceField(id, row, now, label) {
    if (!row.editable) return `<span class="lc-val">${esc(choiceLabel(row, now))}</span>`;
    const opts = row.allowed.map((c, i) => `<option value="${i}"${c.value === now ? " selected" : ""}>${esc(c.label)}</option>`).join("");
    return `<span class="lc-sel"><select data-pick="${esc(id)}" aria-label="${esc(label)}">${opts}</select></span>`;
  }

  // (a stage is named on its first row only)
  function settingRow(r, i, all, off = r.removable ? r.id : "") {
    const saved = (card.form.saved || {})[r.id], now = ed.edits.has(r.id) ? ed.edits.get(r.id) : saved;
    const place = r.place && r.place !== "Whole part" ? r.place : "";
    const label = `${r.label}${place ? ` · ${place}` : ""}`;
    // (a value nobody set says so, until it is changed here)
    const beside = r.lengths_mm && r.unit !== "mm" ? `<span class="lc-mm" data-mm="${esc(r.id)}"></span>` : r.assumed && !r.asks ? `<span class="lc-assumed">${esc(r.assumed)}</span>` : "";
    const field = r.allowed ? choiceField(r.id, r, now, label) : numberField(r.id, now, r.unit, label, r.editable, r);
    return rowHtml(r.id, `<span class="lc-c1">${i && all[i - 1].stage === r.stage ? "" : esc(r.stage)}</span><span class="lc-c2">${esc(r.label)}</span>`
      + `<span class="lc-c3">${place ? `<span class="lc-place" title="${esc((r.where || []).join(", "))}">${esc(place)}</span>` : ""}`
      + `<span class="lc-was"></span>${field}${beside}</span>`
      + (off ? removeBtn(off, label) : "<span></span>"), r.allowed ? choiceLabel(r, saved)
      : valueWords(saved, String(r.unit || "").length > 3 ? "" : r.unit))       // (a long unit is beside the field already)
      + (r.why ? `<p class="lc-hint lc-because" data-because="${esc(r.id)}"><span>${r.check ? `<b>Please check.</b> ` : ""}${esc(r.why)}</span></p>` : "")
      + (r.floor_mm ? `<p class="lc-hint" data-floor hidden></p>` : "");
  }

  // the floor of a part that only touches the ground at points or along lines lies a little up in it, in the picture and in the mesh
  function floorWords() {
    const mm = floorInto(card, ed.edits);
    return mm ? `The floor lies ${shown(mm)} mm up into the part: it stands on a small flat patch there, where it only touched.` : "";
  }

  // rows there can be many of (the holes the run closes): one closed line of their name, each on its own row when it is opened
  function foldRows(name, rows) {
    const id = `fold:${name}`, open = more.has(id) || rows.some((r) => bad.has(r.id) || ed.edits.has(r.id));
    return `<button type="button" class="lc-r lc-more" data-more="${esc(id)}" aria-expanded="${open}"><span class="lc-c1"></span>`
      + `<span class="lc-c2">${esc(name)}</span><span class="lc-c3"><span class="lc-says-more">${open ? "" : rows.length}</span></span>${CHEV}</button>`
      + (open ? `<div class="lc-in">${rows.map((r, i) => settingRow({ ...r, stage: "" }, i, rows)).join("")}</div>` : "");
  }

  // everything else the plan holds: a closed line for each kind, its rows under it when it is opened (or changed)
  function moreRows(d) {
    const own = (i) => more.has(i.id) || i.rows.some((r) => ed.edits.has(r.id));
    const items = [...d.items.filter((i) => !ed.removed.has(i.id)), ...(d.others || []).filter(own)];
    const open = more.has(d.id) || items.some((i) => bad.has(i.id) || i.rows.some((r) => bad.has(r.id) || ed.edits.has(r.id)))
      || d.items.some((i) => ed.removed.has(i.id));
    const head = `<button type="button" class="lc-r lc-more" data-more="${esc(d.id)}" aria-expanded="${open}"><span class="lc-c1"></span>`
      + `<span class="lc-c2">${esc(d.label)}</span><span class="lc-c3"><span class="lc-says-more" title="${esc(d.says)}">${open ? "" : esc(d.says)}</span></span>${CHEV}</button>`;
    if (!open) return head;
    return head + `<div class="lc-in">` + items.map((i) => {
      const of = i.rows.length ? i.rows : [{ id: `${i.id}.`, label: i.place, value: "", editable: false }];
      return of.map((r, n) => settingRow({ ...r, stage: "", place: n || !i.rows.length ? "" : i.place, where: i.where }, 0, of, n ? "" : i.removable ? i.id : "")).join("");
    }).join("") + addOne(d, (d.others || []).filter((i) => !own(i))) + "</div>";
  }

  const addOne = (d, left) => (left.length ? `<span class="lc-add"><select data-add-one="${esc(d.id)}" aria-label="${esc(d.add)}"><option value="" selected>+ ${esc(d.add)}</option>`
    + left.map((i) => `<option value="${esc(i.id)}">${esc(i.place || i.rows[0].label)}</option>`).join("") + "</select></span>" : "");

  // a distance in body lengths, said in mm beside it, for the way the flow runs on the card now
  function mmWords(r) {
    const one = bodyLength(card, ed.edits, numOf), n = numOf(ed.edits.has(r.id) ? ed.edits.get(r.id) : (card.form.saved || {})[r.id]);
    const mm = one && n !== null && n > 0 ? `= ${shown(Number((n * one).toPrecision(4)))} mm` : "";
    return [mm, r.assumed && !r.asks && !ed.edits.has(r.id) ? r.assumed : ""].filter(Boolean).join(", ");
  }

  function limitRow(l, raw = null) {
    const saved = raw === null ? (card.form.saved || {})[l.id] : undefined;
    const now = raw !== null ? raw : ed.edits.has(l.id) ? ed.edits.get(l.id) : saved;
    return rowHtml(l.id || `limit:${l.metric}`, `<span class="lc-c1 lc-metric">${esc(l.label)}</span>`
      + `<span class="lc-op">${esc(OP_WORDS[l.op] || l.op)}</span>`
      + `<span class="lc-c3"><span class="lc-was"></span>${numberField(l.id || `limit:${l.metric}`, now, l.unit, l.label, !many())}</span>`
      + (raw !== null || l.removable !== false ? removeBtn(l.id || `limit:${l.metric}`, l.label) : "<span></span>"),
    saved === undefined ? "" : valueWords(saved, l.unit));
  }

  function rowHtml(id, inner, wasWords) {
    return `<div class="lc-r" data-row="${esc(id)}" data-was="${esc(wasWords)}">${inner}</div>${why(id)}`;
  }

  const section = (name, head, body, extra = "") => (body
    ? `<section class="lc-sec" data-sec="${name}"><h4 class="lc-sh">${esc(name)}</h4>${head}${body}${extra}</section>` : "");

  function formHtml() {
    const f = card.form || {};
    const goal = f.goal && String(f.goal.text || "").trim();
    let out = goal ? `<div class="lc-goal"><span class="lc-gl">Goal</span><span class="lc-gt">${esc(goal)}</span></div>` : "";
    // a family's or study's variables: shown; changed through Opus when the server takes no edit of them
    const vars = (f.variables || []).map((v) => `<div class="lc-r lc-rv" data-row="${esc(v.id)}">`
      + `<span class="lc-c1">${esc(v.label)}</span><span class="lc-val">${esc(rangeWords(v.from, v.unit))}</span>`
      + `<span class="lc-val">${esc(rangeWords(v.to, v.unit))}</span><span class="lc-val">${v.count == null ? "" : esc(fmt(v.count))}</span></div>`).join("");
    const askVars = (f.variables || []).some((v) => !v.editable)
      ? `<p class="lc-note">To change these, ask Opus in the chat.</p>` : "";
    out += section("Variables", `<div class="lc-r lc-rv lc-colh"><span>Variable</span><span>From</span><span>To</span><span>Count</span></div>`,
      vars, askVars);
    // the settings: the repair choice first when there is one to make, then the plan's own rows
    const rows = [];
    const rp = card.repair;
    if (rp && REPAIR[rp.choice || "direct"] && !(rp.locked && (rp.choice || "direct") === "direct")) {
      const now = ed.repair || rp.choice || "direct";
      const sug = rp.suggested === true ? "repair" : "";
      const field = rp.locked ? `<span class="lc-val">${esc(REPAIR[now].label)}</span>`
        : `<span class="lc-sel"><select data-repair aria-label="Before meshing">${Object.keys(REPAIR).map((k) =>
          `<option value="${k}"${k === now ? " selected" : ""}>${esc(REPAIR[k].label)}${k === sug ? " · suggested" : ""}</option>`).join("")}</select></span>`;
      // (its words only when there is something to say: why it is suggested or fixed, or what a repair does)
      const note = String(rp.why || "").trim() || (now === "repair" ? REPAIR.repair.line : "");
      rows.push(rowHtml("repair", `<span class="lc-c1">CAD</span><span class="lc-c2">Before meshing</span>`
        + `<span class="lc-c3"><span class="lc-was"></span>${field}</span><span></span>`,
      REPAIR[rp.choice || "direct"].label) + (note ? `<p class="lc-hint">${esc(note)}</p>` : ""));
    }
    rows.push(...(f.settings || []).filter((r) => !ed.removed.has(r.id)).map((r, i, all) => (r.fold
      ? (i && all[i - 1].fold === r.fold ? "" : foldRows(r.fold, all.filter((x) => x.fold === r.fold))) : settingRow(r, i, all))
      + (r.key === "mesher" && f.left_out ? `<p class="lc-hint lc-left">${esc(f.left_out)}</p>` : "")), ...(f.details || []).map(moreRows));
    if (many() && f.left_out) rows.push(`<p class="lc-hint lc-left">${esc(f.left_out)}</p>`);
    out += section("Settings", `<div class="lc-r lc-colh"><span>Stage</span><span>Setting</span><span>Value</span><span></span></div>`,
      rows.join(""));
    // the limits, and + Add limit with the ones the card offers
    const lims = (f.limits || []).filter((l) => !ed.removed.has(l.id)).map((l) => limitRow(l))
      .concat(ed.added.map((a) => {
        const c = (f.limit_choices || []).find((x) => x.metric === a.metric) || { metric: a.metric, label: a.metric, op: "<=" };
        return limitRow({ ...c, id: `limit:${a.metric}` }, a.raw);
      }));
    const offer = (f.limit_choices || []).filter((c) => !ed.added.some((a) => a.metric === c.metric));
    const add = offer.length ? `<span class="lc-add"><select data-add-limit aria-label="Add limit"><option value="" selected>+ Add limit</option>`
      + offer.map((c) => `<option value="${esc(c.metric)}">${esc(c.label)}</option>`).join("") + "</select></span>" : "";
    if (lims.length || add) {
      out += `<section class="lc-sec" data-sec="Limits"><h4 class="lc-sh">Limits</h4>`
        + (lims.length ? `<div class="lc-r lc-rl lc-colh"><span>Metric</span><span>Is</span><span>Value</span><span></span></div>` : "")
        + `<div class="lc-rls">${lims.join("")}</div>${add}</section>`;
    }
    // the files
    const files = (f.outputs || []).map((o) => {
      const on = ed.edits.has(o.id) ? !!ed.edits.get(o.id) : !!o.ticked;
      if (!o.editable) return `<span class="lc-file lc-fixed" data-row="${esc(o.id)}"><span>${esc(o.label)}</span><span class="lc-always">always</span></span>`;
      return `<label class="lc-file" data-row="${esc(o.id)}"><input type="checkbox" data-tick="${esc(o.id)}"`
        + `${on ? " checked" : ""}><span>${esc(o.label)}</span></label>`;
    }).join("");
    if (files) out += `<section class="lc-sec" data-sec="Outputs"><h4 class="lc-sh">Outputs</h4><div class="lc-files">${files}</div>`
      + (f.outputs || []).map((o) => why(o.id)).join("") + "</section>";
    // a card whose form holds no settings (a family, a study) or no form at all (a version, a change): its rows, as sent
    if (!(f.settings || []).length && rowsOf(card).length) out += `<section class="lc-sec" data-sec="Details"><h4 class="lc-sh">Details</h4>${planHtml(card)}</section>`;
    return out;
  }

  // (a plan after a run: the run's mesh is where the part was, and the openings are changed on the part)
  const partAway = () => card.kind === "plan" && !!card.form && !!deps.part && deps.part.away();

  function cardHtml() {
    const st = status(), sub = subLine(card);
    return `<div class="lc-top"><button type="button" class="lc-name" aria-expanded="${!folded}">`
      + `<span class="lc-title">${esc(card.title)}</span>${sub ? `<span class="lc-sub">· ${esc(sub)}</span>` : ""}</button>`
      + `<span class="lc-state" aria-live="polite">${esc(st.word)}</span>`
      + `<button type="button" class="lc-link lc-part"${partAway() ? "" : " hidden"}>Show the part</button>`
      + `<button type="button" class="lc-min" aria-label="${folded ? "Open the card" : "Minimize the card"}" title="${folded ? "Open" : "Minimize"}">${CHEV}</button></div>`
      // minimized: one slim bar, so the chat above it can be read; a click anywhere on it opens the card again
      + (folded ? "" : `<div class="lc-body">${formHtml()}</div>`
      + `<div class="lc-foot"><span class="lc-says" role="status">${esc(st.foot)}</span>`
      + `<button type="button" class="lc-save"${st.canSave ? "" : " disabled"}>Save</button>`
      // starting: the shared working look (press.css), its spinner before the word
      + `<button type="button" class="lc-go"${st.go ? "" : " disabled"}${sending ? ` aria-busy="true"` : ""}>`
      + `${sending ? `<span class="press-spin" aria-hidden="true"></span>` : ""}${esc(card.button || "Proceed")}</button></div>`);
  }

  /* what a keystroke changes: the marks, the state word, the line and the two buttons - the inputs stay as typed */
  function refresh() {
    if (!el || mode() !== "card") return;
    tellCardFlow(getState.sessionId(), flowOfCard(card, ed.edits, numOf));       // (the box round the part follows what is typed)
    const st = status(), changed = new Set(st.changed);
    el.dataset.state = sending ? "starting" : saving ? "saving" : working ? "updating" : st.go ? "ready" : "held";
    el.dataset.dirty = String(st.changed.length);
    for (const r of el.querySelectorAll("[data-row]")) {
      const id = r.dataset.row, on = changed.has(id) && !ed.added.some((a) => `limit:${a.metric}` === id);
      r.classList.toggle("lc-changed", changed.has(id));
      r.classList.toggle("lc-bad", bad.has(id));
      const was = r.querySelector(":scope .lc-was");
      if (was) was.textContent = on && r.dataset.was ? r.dataset.was : "";
    }
    // (why Opus set it is said of its value, not of the user's, and one reason for several rows once)
    const told = new Set();
    for (const b of el.querySelectorAll("[data-because]")) {
      b.hidden = changed.has(b.dataset.because) || told.has(b.textContent);
      if (!b.hidden) told.add(b.textContent);
    }
    // (the reference length nobody typed is the part's own along the way the flow runs here now)
    const ref = ((card.form || {}).settings || []).find((x) => x.key === "part.reference" && x.lengths_mm);
    if (ref && !ed.edits.has(ref.id)) {
      const field = el.querySelector(`[data-edit="${ref.id}"]`), one = bodyLength(card, ed.edits, numOf);
      if (field && one) field.value = fmt(one);
    }
    for (const f of el.querySelectorAll("[data-floor]")) { f.textContent = floorWords(); f.hidden = !f.textContent; }
    for (const m of el.querySelectorAll("[data-mm]"))
      m.textContent = mmWords(((card.form || {}).settings || []).find((x) => x.id === m.dataset.mm) || {});
    el.querySelector(".lc-state").textContent = st.word;
    el.querySelector(".lc-part").hidden = !partAway();
    if (folded) return;                                    // (the bar alone: no line, no buttons)
    const says = el.querySelector(".lc-says"), whole = st.foot === ofTheRest() ? measuringWords(reading) : "";
    says.textContent = st.foot;
    says.title = st.foot.startsWith(whole) ? "" : whole;
    el.querySelector(".lc-save").disabled = !st.canSave;
    el.querySelector(".lc-go").disabled = !st.go;
  }

  /* where the form stands under the user's eyes: its first row in sight, and how far it is from the top */
  function inSight() {
    const body = el && el.querySelector(".lc-body");
    if (!body || !body.scrollTop) return null;
    const top = body.getBoundingClientRect().top;
    const row = [...body.querySelectorAll("[data-row]")].find((r) => r.getBoundingClientRect().bottom > top);
    return { scroll: body.scrollTop, id: row ? row.dataset.row : "", at: row ? row.getBoundingClientRect().top - top : 0 };
  }
  function backInSight(was) {
    const body = was && el && el.querySelector(".lc-body");
    if (!body) return;
    body.scrollTop = was.scroll;
    const row = was.id && body.querySelector(`[data-row="${CSS.escape(was.id)}"]`);
    if (row) body.scrollTop += row.getBoundingClientRect().top - body.getBoundingClientRect().top - was.at;
  }

  function draw() {
    const m = mode();
    // (approved, it is what the mesh is built with: the arrow and the box stay)
    if (card && card.form && card.form.goal && m !== "card") tellCardFlow(getState.sessionId(), flowOfCard(card, null, numOf));
    if (!m) {
      if (el) { el.remove(); el = null; }
      return;
    }
    if (!el) {
      const h = host();
      if (!h) return;
      el = document.createElement("section");
      el.id = "live-card";
      el.className = "lc";
      el.setAttribute("aria-label", "What waits for you");
      h.prepend(el);
      el.addEventListener("click", onClick);
      el.addEventListener("pointerdown", onDown);
      el.addEventListener("input", onInput);
      el.addEventListener("change", onChange);
      el.addEventListener("keydown", onKey);
    }
    // the field in hand keeps its caret across a draw
    const held = el.contains(document.activeElement) ? document.activeElement : null;
    const key = held ? ["data-more", "data-edit", "data-pick", "data-tick", "data-repair", "data-add-limit", "data-add-one"].map((a) => held.hasAttribute(a)
      ? `[${a}${held.getAttribute(a) ? `="${CSS.escape(held.getAttribute(a))}"` : ""}]` : "").find(Boolean)
      || (held.classList[0] ? `.${held.classList[0]}` : "") : "";
    const caret = held && typeof held.selectionStart === "number" ? [held.selectionStart, held.selectionEnd] : null;
    const eyes = inSight();
    el.dataset.mode = m;
    el.classList.toggle("lc-one", m !== "card");
    el.classList.toggle("lc-folded", m === "card" && folded);
    if (m !== "card") { delete el.dataset.state; delete el.dataset.cardKind; delete el.dataset.dirty; }
    if (m === "failed") el.innerHTML = `<p class="lc-say lc-ask">${esc(ofTheRest() || String(reading.why || "").trim() || "Your part could not be read.")}</p>`;
    else {
      el.dataset.cardKind = card.kind || "";
      el.innerHTML = cardHtml();
      refresh();
      backInSight(eyes);
    }
    if (key) {
      const b = el.querySelector(key);
      if (b) {
        b.focus({ preventScroll: true });
        if (caret && typeof b.setSelectionRange === "function") try { b.setSelectionRange(caret[0], caret[1]); } catch { /* (not a text field) */ }
      }
    }
  }

  /* a press on the card ends on what it began on: what comes from the server meanwhile is drawn right after it */
  const onDown = () => { down = true; };
  function onUp() {
    if (!down) return;
    setTimeout(() => { down = false; const msg = late; late = null; if (msg) show(msg); }, 0);
  }
  for (const end of ["pointerup", "pointercancel"]) window.addEventListener(end, onUp, true);

  /* -------- edits: on the page only, until Save */
  // (told on: the mesh machine stays ready, and Opus leaves what the user is changing alone)
  const atWork = () => { if (deps.atWork) setTimeout(() => deps.atWork(inHand()), 0); };
  /** The rows changed here and not saved, with the value on screen: [{key, label, value, where}]. */
  function inHand() {
    if (!card || mode() !== "card") return [];
    const changed = new Set(changedIds(card, ed));
    return settingsOf(card.form || {}).filter((r) => changed.has(r.id) && ed.edits.has(r.id)).map((r) => {
      const v = ed.edits.get(r.id), n = r.allowed ? null : numOf(v);
      return { key: r.key, label: r.label, value: n === null ? v : n, ...((r.where || []).length ? { where: r.where } : {}) };
    });
  }
  function onInput(ev) {
    const t = ev.target;
    if (!card || !t || !t.dataset) return;
    if (t.hasAttribute("data-edit")) {
      atWork();
      const id = t.dataset.edit, a = ed.added.find((x) => `limit:${x.metric}` === id);
      if (a) a.raw = t.value; else ed.edits.set(id, t.value);
      // (what the server said of this row was about the value before)
      if (bad.delete(id)) { const w = el.querySelector(`[data-row="${CSS.escape(id)}"] + .lc-why`); if (w) w.remove(); }
      line = "";
      refresh();
    }
  }

  function onChange(ev) {
    const t = ev.target;
    onUp();                                                // (a list picked from may keep the press's end to itself)
    if (!card || !t || !t.dataset) return;
    atWork();
    const f = card.form || {};
    if (t.hasAttribute("data-pick")) {
      const row = settingsOf(f).find((r) => r.id === t.dataset.pick);
      if (row && row.allowed && row.allowed[Number(t.value)]) ed.edits.set(row.id, row.allowed[Number(t.value)].value);
      bad.delete(t.dataset.pick);
    } else if (t.hasAttribute("data-tick")) {
      ed.edits.set(t.dataset.tick, !!t.checked);
      bad.delete(t.dataset.tick);
    } else if (t.hasAttribute("data-repair")) {
      ed.repair = REPAIR[t.value] ? t.value : null;
    } else if (t.hasAttribute("data-add-one")) {
      if (!t.value) return;
      more.add(t.value);
      draw();
      const pick = el && el.querySelector(`[data-pick^="${CSS.escape(t.value)}."]`);
      if (pick) pick.focus();
      return;
    } else if (t.hasAttribute("data-add-limit")) {
      if (!t.value) return;
      ed.added.push({ metric: t.value, raw: "" });
      line = "";
      draw();
      const inp = el && el.querySelector(`[data-edit="${CSS.escape(`limit:${t.value}`)}"]`);
      if (inp) inp.focus();
      return;
    } else return;
    line = "";
    draw();
  }

  function onKey(ev) {
    // Enter in a value saves, as in any form
    if (ev.key === "Enter" && ev.target && ev.target.hasAttribute && ev.target.hasAttribute("data-edit")) {
      ev.preventDefault();
      save();
    }
  }

  function onClick(ev) {
    const b = ev.target && ev.target.closest && ev.target.closest("button");
    if (!card || mode() !== "card") return;
    if (b && b.classList.contains("lc-part")) { deps.part.show(); refresh(); return; }
    if (folded || (b && (b.classList.contains("lc-name") || b.classList.contains("lc-min")))) {
      folded = !folded;
      draw();
      const m = el && el.querySelector(".lc-min");
      if (m) m.focus({ preventScroll: true });
      return;
    }
    if (!b) return;
    if (b.dataset.more) {
      // (one with a change in it stays open: the change is in sight until it is saved)
      if (b.getAttribute("aria-expanded") === "true") more.delete(b.dataset.more); else more.add(b.dataset.more);
      draw();
      return;
    }
    if (b.dataset.remove) {
      atWork();
      const id = b.dataset.remove, i = ed.added.findIndex((a) => `limit:${a.metric}` === id);
      if (i >= 0) ed.added.splice(i, 1); else { ed.removed.add(id); ed.edits.delete(id); }
      bad.delete(id); line = "";
      draw();
      return;
    }
    if (b.classList.contains("lc-save")) { save(); return; }
    if (!b.classList.contains("lc-go") || b.disabled || sending) return;
    sending = true; line = "";
    draw();
    const was = card;
    Promise.resolve(deps.press(was)).catch(() => "").then((why) => {
      sending = false;
      line = card && card.id === was.id ? String(why || "") : "";
      draw();
    });
  }

  /* SAVE: the edits as the same card's next revision; nothing goes into the chat */
  function save() {
    if (!card || saving || sending || working) return;
    const s = saveOf(card, ed);
    if (!s.ops.length && !s.repair) return;
    saving = true; line = "";
    refresh();
    const was = card;
    Promise.resolve(deps.save({ repair: s.repair, ops: s.ops }))
      .catch(() => ({ ok: false, line: "That did not save. Save again.", rows: [] }))
      .then((got) => {
        saving = false;
        if (!card || card.id !== was.id) { draw(); return; }
        if (got && got.ok) { ed = newEdits(); bad = new Map(); line = ""; atWork(); }
        else {
          bad = new Map();
          for (const r of (got && got.rows) || []) {
            const id = r.id || s.ids[r.op] || "";
            if (id) bad.set(id, String(r.why || ""));
          }
          line = (got && got.line) || "";
        }
        draw();
        // the first row that can't work is in sight, its words under it
        const w = el && el.querySelector(".lc-why");
        if (w) w.scrollIntoView({ block: "nearest" });
      });
  }

  function show(msg) {
    const next = msg ? msg.card || null : null, was = mode();
    if (down && next && card && next.id === card.id) { late = msg; return; }
    if (msg && "part_reading" in msg) reading = msg.part_reading || null;
    // a push that comes late (an older revision of the same card) changes nothing
    const older = !!(next && card && next.id === card.id && Number(next.revision) < Number(card.revision));
    const same = !!(next && card && next.id === card.id);
    if (!same) { ed = newEdits(); bad = new Map(); line = ""; folded = false; more.clear(); }
    else if (Number(next.revision) > Number(card.revision)) {
      ed = carryEdits(card, next, ed, answered || saving);
      const ids = new Set(changedIds(next, ed));
      bad = new Map([...bad].filter(([id]) => ids.has(id)));
    }
    // (read again and again while the part is measured: the form is drawn anew only when it says something else)
    const still = older || (same && JSON.stringify(next) === JSON.stringify(card));
    if (!older) card = next;
    if (!working) answered = false;
    if (still && el && mode() === "card" && was === "card") refresh(); else draw();
  }

  return {
    /** What the server has now: {card} (null: no card) and, when it came with it, {part_reading}. */
    show,
    /** What the user has changed on the card and not saved. */
    inHand,
    /** Opus works on a message ("running"), or its turn is over ("idle"): the card comes back as it is then. */
    turn(state) {
      const on = state === "running";
      if (on === working) return;
      working = on;
      if (on) { line = ""; answered = true; }
      if (el && mode() === "card") refresh(); else draw();
    },
    clear() {
      card = null; reading = null; line = ""; folded = false; sending = false; saving = false; ed = newEdits(); bad = new Map();
      answered = false; late = null;
      draw();
    },
    /** What is on the screen beside the card changed: only the way back to the part depends on it. */
    look() { if (el && mode() === "card") el.querySelector(".lc-part").hidden = !partAway(); },
    el: () => el,
    card: () => card,
    mode,
  };
}

const says = (card) => JSON.stringify([card.kind, card.ref == null ? null : String(card.ref), card.title, rowsOf(card)]);
/** The record of this approval already in the conversation, null when there is none: the press's answer and the server's
 *  push both bring it. (The same plan approved again after the user said something else is another approval.) */
export function recordOf(card, except = null) {
  const list = document.getElementById("cc"), key = says(card);
  for (let el = list && list.lastElementChild; el; el = el.previousElementSibling) {
    if (el === except) continue;
    if (el.classList.contains("user") && !el.classList.contains("lc-said")) return null;
    if (el.dataset.cardState === "approved" && el.dataset.cardSays === key) return el;
  }
  return null;
}

/** THE SAME CARD IN THE CONVERSATION: the record of what was approved, closed, "Approved" at its right; or a card Opus
 *  shows with nothing to approve (a finished family's table), open. Its only button is the link to what it names.
 *  A card that waited or was replaced in the chat (before there was one slot) says nothing any more.
 *  deps.link(card, el) -> {text, open()} or null, asked each time it is drawn (el.lcDraw() draws it again). */
export function drawRecord(el, card, deps = {}) {
  const approved = card.state === "approved";
  if (card.state === "waiting" || card.state === "replaced" || (card.buttons || []).includes("proceed")) {
    el.classList.add("lc-gone");
    return;
  }
  if (approved && recordOf(card, el)) { el.classList.add("lc-gone"); return; }
  el.classList.remove("lc-gone");
  const link = () => (deps.link ? deps.link(card, el) : null);
  el.classList.add("lc-record");
  if (approved) { el.dataset.cardState = "approved"; el.dataset.cardSays = says(card); }
  const choice = approved && card.repair && REPAIR[card.repair.choice] ? REPAIR[card.repair.choice].label : "";
  const paint = (open) => {
    const at = link();
    el.classList.toggle("lc-open", open);
    el.innerHTML = `<div class="lc-bar">${headHtml(card, open, approved ? TICK : "")}`
      + (approved ? `<span class="lc-state">${choice ? `${esc(choice)} · ` : ""}Approved</span>` : "")
      + (at ? `<button type="button" class="lc-link">${esc(at.text)}</button>` : "") + "</div>"
      + (open ? `<div class="lc-plan">${planHtml(card)}</div>` : "");
  };
  paint(!approved);
  el.lcDraw = () => paint(el.classList.contains("lc-open"));
  el.onclick = (ev) => {
    const b = ev.target && ev.target.closest && ev.target.closest("button");
    if (!b) return;
    ev.stopPropagation();
    if (b.classList.contains("lc-link")) { const at = link(); if (at) at.open(); }
    else paint(!el.classList.contains("lc-open"));
  };
}
