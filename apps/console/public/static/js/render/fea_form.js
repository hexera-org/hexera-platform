// Responsibility: Build the FEA part panel beside the part, before the mesh - READ ONLY (Areen, 17 Dec: "This panel
// should just show that general information. It shouldn't have a proceed button or anything."), the same glass card
// as the result panel (chat flow, 20 Dec): the part's name and its FEA chip; Size with its unit in it; Parts only when
// there are more than one; the clean check as one line, its detail behind an expander; the thinnest wall; and the
// part's Features - fillets, holes, sharp inside corners, notches - each a row with its count and range that opens its
// places and lights them on the part (a kind with none found has no row). A shell (only when the user's words asked for
// one) and, for an assembly, its joins follow. No unit box, no mesh size, no footnotes, no "Your model": every decision
// is said in the chat, and the chat's plan bar holds the one Proceed. It also builds the body the part's confirmation
// sends - the part as measured, every answer left to the server's rule.
// Boundaries: markup and the body. No fluid, no openings, no flow axis and no stickers: an FEA part is meshed as
// itself. It fetches nothing and starts no run; the stage uses it, and confirming is the callback it was handed.
import { esc, realName } from "../core/format.js";
import { shown, unitOf } from "./geometry_form.js";

/* LENGTHS AS PEOPLE READ THEM: a part under about a metre in a file drawn in metres is shown in
   millimetres ("36.5 mm", not "0.0365 m"); the unit box still says the file's own unit. The served
   lengths are millimetres of the reading, so millimetres need no conversion. */
const MM_BELOW_MM = 1000;
function fmt3(v) { const a = Math.abs(v); return a >= 100 ? String(Math.round(v)) : a === 0 ? "0" : String(Number(v.toPrecision(3))); }
function inMm(p) {
  const longest = Math.max(0, ...(p.size_mm || []).map(Number).filter(Number.isFinite));
  return unitOf(p) === "m" && longest > 0 && longest < MM_BELOW_MM;
}
const lenUnit = (p) => (inMm(p) ? "mm" : unitOf(p));
const len = (v, p) => (v == null || isNaN(v) ? "?" : inMm(p) ? fmt3(Number(v)) : shown(v, p));
/** ONE UNIT ON THE STAGE: a served length (mm of the reading) said as the panel's own "Thinnest wall" row says it -
 *  the same unit and rounding ("1.18 mm", "0.0465 in", "36.5 mm" for a small part drawn in metres). `p` is read when
 *  called: a unit confirmed later is followed. */
export const lengthText = (v, p) => `${len(v, p || {})} ${lenUnit(p || {})}`;
/** The server's words with their lengths as tokens ("{mm:4.5} hole": application/plan_sizes.length), each said by
 *  `lengthText`. Pure. */
export const lengthsIn = (text, p) => String(text == null ? "" : text)
  .replace(/\{mm:([-+0-9.eE]+)\}/g, (_, v) => lengthText(Number(v), p));

/** Text for an attribute in double quotes (esc() leaves quotes alone: a reason or a JSON map has them). */
const attr = (s) => esc(s).replace(/"/g, "&quot;");
/** A number as the stage says it: three figures at most. */
const n3 = (v) => String(Number(Number(v).toPrecision(3)));
const plural = (n, one, many) => `${n} ${n === 1 ? one : many || one + "s"}`;

/* ======================================================================================
 * FOLDS: a header that opens its body on a click, closed at first. Every fold is an element with
 * `data-fold="<key>"`, its toggle a `.fea-fold-btn` and its body a direct `.fea-fold-body` child. The key
 * keeps a fold open when the stage draws its part again (a later poll says more).
 * ====================================================================================== */
const CHEV = `<span class="fea-chev" aria-hidden="true"></span>`;

/** A section that is always shown: its header and its body, no toggle. The main facts live in these; only the
 *  extra detail inside them folds. */
function secHtml(head, body, { aside = "", cls = "" } = {}) {
  return `<section class="fea-sec fea-sec-shown ${cls}">
      <div class="fea-sec-head"><div class="fea-sec-title">${head}</div>${aside}</div>
      <div class="fea-sec-body">${body}</div></section>`;
}

/** A small fold inside a section: a muted line that opens its rows (extra detail). */
function subFoldHtml(key, head, body, cls = "") {
  return `<div class="fea-subfold ${cls}" data-fold="${attr(key)}">
      <button type="button" class="fea-fold-btn fea-sub-h" aria-expanded="false">${CHEV}${head}</button>
      <div class="fea-fold-body" hidden>${body}</div></div>`;
}

const bodyOf = (w) => w && w.querySelector(":scope > .fea-fold-body");
const btnOf = (w) => [...w.querySelectorAll(".fea-fold-btn")].find((b) => b.closest("[data-fold]") === w);

/** Open or close one fold. */
export function setFold(w, open) {
  const body = bodyOf(w);
  if (!body) return;
  body.hidden = !open;
  w.classList.toggle("open", !!open);
  const b = btnOf(w);
  if (b) b.setAttribute("aria-expanded", open ? "true" : "false");
  // the stage lights an open Features row's places on the part (geometry_stage.js)
  w.dispatchEvent(new CustomEvent("fea-fold", { bubbles: true, detail: { key: w.dataset.fold, open: !!open } }));
}

/** Open every fold an element sits in (a mark on the part was clicked: its line is shown). */
function reveal(el) {
  for (let w = el.parentElement && el.parentElement.closest("[data-fold]"); w;
    w = w.parentElement && w.parentElement.closest("[data-fold]")) setFold(w, true);
}

/** The folds open now, by key; and open them again after a redraw. */
const openFolds = (root) => new Set([...root.querySelectorAll("[data-fold].open")].map((w) => w.dataset.fold));
function reopen(root, keys) {
  root.querySelectorAll("[data-fold]").forEach((w) => { if (keys.has(w.dataset.fold)) setFold(w, true); });
}

/* ======================================================================================
 * KEY FACTS: size, parts, the clean check, the thinnest wall.
 * ====================================================================================== */

/** The size, its unit in it: "164 × 59 × 92 mm". */
function sizeText(p) {
  const s = (p.size_mm || []).map((v) => len(v, p));
  return s.length === 3 ? `${s.join(" × ")} ${lenUnit(p)}` : "not measured";
}

/** How many parts the file holds: its solids, or - a file of loose surfaces (an IGES of trimmed faces) - the pieces
 *  its faces sew into (cad/fea_measure.sewn_bodies). */
const partCount = (f) => Number(f.bodies) || Number(f.bodies_sewn) || 0;
function bodiesText(f) {
  const n = partCount(f);
  return !f.bodies && f.bodies_sewn > 0 ? `${n} (sewn from surfaces)` : `${n}`;
}

/** What the clean check found, in one line ("✓ Clean", "⚠ 238 gaps in the CAD"); its detail - the check's own words
 *  and what reading the file says (RHINO-2: a Rhino model's objects carried as triangles or left out, and why) -
 *  opens under it on a click. */
const notesOf = (f) => (f.file_notes || []).filter((t) => t && String(t).trim());
const cleanSig = (f) => `${f.clean}/${f.clean_short || ""}/${(f.clean_details || []).length}/${f.clean_summary || ""}/${notesOf(f).join("|")}`;
function cleanHtml(f) {
  const warned = (f.warnings || []).length > 0;
  const cls = f.clean === false || warned ? "bad" : f.clean === true ? "ok" : "unk";
  const mark = cls === "ok" ? "✓" : cls === "bad" ? "⚠" : "?";
  const short = f.clean_short
    || (cls === "ok" ? "Clean" : f.clean === false || warned ? "Not clean: meshing goes ahead" : "Not checked");
  const details = [...(f.clean_details || (cls === "ok" ? [] : [f.clean_summary])), ...notesOf(f)]
    .filter((d) => d && String(d).trim() && String(d).trim() !== short);
  const line = `<span class="ic">${mark}</span><span class="fea-clean-short">${esc(short)}</span>`;
  if (!details.length) return `<span class="fea-clean ${cls}" data-sig="${attr(cleanSig(f))}">${line}</span>`;
  return `<span class="fea-clean ${cls}" data-sig="${attr(cleanSig(f))}" data-fold="clean">
      <button type="button" class="fea-fold-btn fea-clean-btn" aria-expanded="false" aria-label="${attr(`${short} - more`)}">${line}${CHEV}</button>
      <span class="fea-clean-more fea-fold-body" hidden>${details.map((d) => `<span class="fea-line">${esc(d)}</span>`).join("")}</span></span>`;
}

/** The parts row, only for more than one part. */
const partsRowHtml = (f) => (partCount(f) > 1
  ? `<div class="rc-row fea-parts-row"><div class="rc-k">Parts</div><div class="rc-v fea-bodies">${esc(bodiesText(f))}</div></div>` : "");

/* ======================================================================================
 * THE ASSEMBLY: its parts and joins, the one answer in the fold's header.
 * ====================================================================================== */

/** An assembly's interfaces as marks on the part, in the hot spots' shape: one per place two parts
 *  touch (or pass into each other), tagged I1, I2, ... */
export function interfaceMarks(a) {
  return ((a && a.interfaces) || []).filter((i) => i.at_mm && i.at_mm.length === 3).map((i) => ({
    id: String(i.id || "").replace("Interface_", "I"), type: "interface_" + (i.kind || "touching"),
    shape: i.kind === "overlap" ? "parts overlap" : i.kind === "gap" ? "parts across a small gap" : "parts touch",
    at_mm: i.at_mm }));
}

/** What an assembly view shows, in one string: a later view that says more is drawn again. */
const assemblySig = (a) => `${(a.parts || []).length}/${(a.interfaces || []).length}/${(a.notes || []).length}/${a.measured === false ? 0 : 1}/${(a.pairs || []).length}`;

/** A length in millimetres as the stage says it: "0.19 mm". */
const mmWords = (v) => (v == null || isNaN(v) ? "a small gap" : `${Number(Number(v).toPrecision(2))} mm`);

/** PLAN-fea-19: what was measured of one pair, in words: "touch over 120 mm²", "sit 0.2 mm apart over
 *  45 mm²", "pass into each other (12% of the smaller part, about 0.4 mm deep)". */
export function pairMeasured(r) {
  const area = r.area_mm2 == null ? "" : ` over ${n3(r.area_mm2)} mm²`;
  if (r.kind === "gap") return `sit ${mmWords(r.gap_mm)} apart${area}`;
  if (r.kind === "overlap") {
    const bits = [];
    if (r.overlap_share != null) bits.push(`${n3(100 * r.overlap_share)}% of the smaller part`);
    if (r.depth_mm != null) bits.push(`about ${n3(r.depth_mm)} mm deep`);
    return `pass into each other${bits.length ? ` (${bits.join(", ")})` : ""}`;
  }
  return `touch${area}`;
}

/** The same in a word or two, for the pair's one line: "touch", "0.2 mm gap", "overlap 18%". */
function pairKind(r) {
  if (r.kind === "gap") return `${mmWords(r.gap_mm)} gap`;
  if (r.kind === "overlap") return `overlap${r.overlap_share != null ? ` ${Math.round(100 * r.overlap_share)}%` : ""}`;
  return "touch";
}

/** The type a pair takes under the assembly's answers (the server's `defaults`, by "bonded|on" = Bonded with small
 *  gaps joined, ...), else the server's own `type`. "" when the server states neither: no join is shown that the
 *  server did not say (never a made-up Bonded). */
export function pairDefault(r, conn, gapOn) {
  const k = `${conn === "contact" ? "contact" : "bonded"}|${gapOn === false ? "off" : "on"}`;
  return ((r.defaults || {})[k]) || r.type || "";
}

/** A pair's type in the panel's own word ("Bonded"), from the server's list of types. */
const typeWord = (key, types) => ((types || []).find((t) => t.key === key) || {}).label || String(key || "");

/** One pair's row: its tag, its two parts, what was measured in a word, how it is joined; behind the row (a click
 *  opens it) what was measured in full, the reason, which part keeps an overlap and the reach. Read only: a pair the
 *  user wants joined another way is said in the chat. */
function pairRowHtml(r, tag, label, types, k0) {
  const [a, b] = r.parts || ["?", "?"];
  const name = (id) => label[id] || id;
  const type = pairDefault(r, k0.split("|")[0], k0.split("|")[1] !== "off");
  const keep = r.keep ? `<span class="fea-pair-keep">${esc(name(r.keep))} keeps its full shape where they overlap.</span>` : "";
  const reach = type === "bonded" && r.reach_mm != null ? `<span class="fea-pair-reach">Joined across up to ${esc(n3(r.reach_mm))} mm.</span>` : "";
  return `<li class="fea-spot-row fea-itf-row fea-pair ${attr(r.kind || "touching")}" data-spot="${attr(tag)}" data-key="${attr(r.key)}" data-fold="pair:${attr(r.key)}">
      <div class="fea-pair-line"><span class="fea-spot-id">${esc(tag)}</span>
        <span class="fea-pair-name" title="${attr(`${name(a)} and ${name(b)}`)}">${esc(name(a))} – ${esc(name(b))}</span>
        <span class="fea-pair-kind">${esc(pairKind(r))}</span>
        <span class="fea-pair-type">${esc(typeWord(type, types))}</span>
        <button type="button" class="fea-fold-btn fea-pair-btn" aria-expanded="false" aria-label="${attr(`More about ${tag}`)}">${CHEV}</button></div>
      <div class="fea-pair-more fea-fold-body" hidden>
        <span class="fea-pair-what">${esc(name(a))} and ${esc(name(b))} ${esc(pairMeasured(r))}</span>
        <span class="fea-pair-why">${esc(((r.why || {})[k0]) || "")}</span>
        ${keep}${r.keep_why ? `<span class="fea-pair-why fea-keep-why">${esc(r.keep_why)}</span>` : ""}
        ${reach}</div></li>`;
}

/** AN ASSEMBLY MEASURED AFTER THE PANEL WAS DRAWN (the stage opened while the check was still
 *  measuring): its parts and interfaces are drawn in place, the folds that were open kept open. True
 *  when they changed. */
export function followAssembly(root, a) {
  if (!a) return false;
  const box = root.querySelector(".fea-assembly");
  if (box && box.dataset.sig === assemblySig(a)) return false;
  const folds = openFolds(root);
  const html = assemblyHtml(a);
  if (box) box.outerHTML = html;
  else {
    const before = root.querySelector(".fea-blocked") || root.querySelector(".fea-end");
    if (!before) return false;
    before.insertAdjacentHTML("beforebegin", html);
  }
  reopen(root, folds);
  return true;
}

/** An assembly's fold: its parts, its joins and its one answer (bonded the default) in the header. `a` is the
 *  server's `fea.assembly`; nothing for a single part. */
export function assemblyHtml(a) {
  if (!a) return "";
  const label = {};
  (a.parts || []).forEach((p) => { if (p.name) label[p.id] = p.name; });
  const nParts = (a.parts || []).length;
  const parts = (a.parts || []).map((p) => `<li class="fea-part-row" data-part="${attr(p.id)}" title="${attr(p.id)}">${esc(p.name || p.id)}</li>`).join("");
  const types = a.pair_types || [{ key: "bonded", label: "Bonded" }, { key: "contact", label: "Contact" }, { key: "off", label: "Off" }];
  const k0 = `${a.default === "contact" ? "contact" : "bonded"}|${a.gap_default === false ? "off" : "on"}`;
  // PLAN-fea-18: THE SMALL GAPS are listed ONCE - as their own pairs, under the one switch that joins them
  const gaps = a.gap_joins || [];
  const gapIds = new Set(gaps.map((g) => g.id));
  const pairs = a.pairs || [];
  const row = (r) => pairRowHtml(r, String(r.id || "").replace("Interface_", "I"), label, types, k0);
  const joinRows = pairs.filter((r) => !gapIds.has(r.id)).map(row).join("");
  const gapRows = pairs.filter((r) => gapIds.has(r.id)).map(row).join("");
  // no pairs served (an older view): the interfaces themselves, one line each
  const itfRows = pairs.length ? "" : (a.interfaces || []).filter((i) => !gapIds.has(i.id)).map((i) => {
    const tag = String(i.id || "").replace("Interface_", "I");
    const ps = (i.parts || []).map((id) => label[id] || id);
    return `<li class="fea-spot-row fea-itf-row ${attr(i.kind || "touching")}" data-spot="${attr(tag)}"><span class="fea-spot-id">${esc(tag)}</span><span class="fea-pair-name">${esc(ps.join(" – "))}</span><span class="fea-pair-kind">${esc(pairKind(i))}</span></li>`;
  }).join("");
  const gapList = gapRows || gaps.map((g) => `<li class="fea-spot-row fea-itf-row gap" data-spot="${attr(String(g.id || "").replace("Interface_", "I"))}"><span class="fea-spot-id">${esc(String(g.id || "").replace("Interface_", "I"))}</span><span>${esc(g.words)}</span></li>`).join("");
  const nJoins = pairs.length || (a.interfaces || []).length;
  const joins = joinRows || itfRows;
  const joinsHtml = joins ? `<div class="fea-sub-h">Joins <span class="fea-spot-n">${nJoins - gaps.length}</span></div>
      <ul class="fea-spots fea-itfs" aria-label="Where the parts touch">${joins}</ul>` : "";
  // the small gaps as the rule leaves them: joined (welds and threads the CAD leaves out) unless the rule says not
  const gapHtml = gaps.length ? `<div class="fea-gaps">
      <div class="fea-gap-opt fea-sub-h" title="${attr(a.gap_question || "")}">${a.gap_default === false ? "Small gaps, left open" : "Small gaps, joined"} <span class="fea-spot-n">${gaps.length}</span> <span class="fea-muted">welds and threads the CAD leaves out</span></div>
      <ul class="fea-spots fea-itfs fea-gap-rows" aria-label="Small gaps">${gapList}</ul></div>` : "";
  // NOT MEASURED YET is not "nothing touches" (the stage can open before the measurement lands)
  const none = joins || gaps.length ? ""
    : `<div class="fea-line fea-muted">${a.measured === false ? "Where the parts touch is still being measured…" : "No two parts touch."}</div>`;
  const free = (a.free_parts || []).length
    ? `<div class="fea-line fea-muted">${esc(a.free_parts.map((id) => label[id] || id).join(", "))}: touches no other part.</div>` : "";
  // the measurement's own notes, under one fold: the small-gap note is the gap list again, so it is left out
  const notes = [...(a.join_notes || []).filter((n) => !(gaps.length && /across a small gap/.test(n))),
    ...(a.overlap_note ? [a.overlap_note] : [])];
  const notesHtml = notes.length ? `<div class="fea-notes" data-fold="asm-notes">
      <button type="button" class="fea-fold-btn fea-sub-h fea-notes-btn" aria-expanded="false">${CHEV}Notes <span class="fea-spot-n">${notes.length}</span></button>
      <div class="fea-fold-body" hidden>${notes.map((n) => `<div class="fea-line fea-muted">${esc(n)}</div>`).join("")}</div></div>` : "";
  // HOW THE PARTS ARE JOINED, by the rule: one line under the header, never a pick (a change is said in the chat, and
  // the server takes it from there)
  const dflt = a.default || "bonded";
  const picked = (a.options || []).find((o) => o.key === dflt);
  // ONE COUNT (Areen, live 21 Dec: "9 parts · 0 joins" over "Parts 0"): before the assembly is measured the server
  // lists no parts yet but says the file's bodies in its summary ("9 parts") - that count is the header's, and the
  // parts list (none to open yet) and the joins (not measured, so not 0) wait for the measurement
  const count = nParts || parseInt(a.summary, 10) || 0;
  const measuring = a.measured === false && !nJoins;
  const head = `<span class="fea-sec-t">Parts &amp; joins</span><span class="fea-sec-sum">${esc(plural(count, "part"))} · ${measuring ? "joins being measured" : esc(plural(nJoins, "join"))}</span>`;
  const body = `${picked ? `<div class="fea-line fea-muted fea-conn-said">${esc(`${picked.label}: ${picked.words}.`)}</div>` : ""}
      ${joinsHtml}${gapHtml}${none}${free}
      ${nParts ? subFoldHtml("asm-parts", `Parts <span class="fea-spot-n">${nParts}</span>`, `<ul class="fea-parts" aria-label="The parts of the assembly">${parts}</ul>`, "fea-parts-fold") : ""}
      ${notesHtml}`;
  return `<div class="fea-assembly" data-sig="${attr(assemblySig(a))}">${secHtml(head, body, { cls: "fea-sec-asm" })}</div>`;
}

/* ======================================================================================
 * THE FEATURES: what the measurement found that the mesh refines - shown only.
 * ====================================================================================== */

/** One place in a few words, its size in the panel's unit: "90° corner", "hole · r 7.5 mm". */
function spotWords(h, p) {
  if (h.type === "sharp_corner") return `${Math.round(h.angle_deg)}° corner`;
  const name = { hole: "hole", fillet: "fillet", notch: "notch", groove: "groove", slot: "slot", "flanged hole": "flanged hole" }[h.shape] || "spot";
  return `${name} · r ${len(h.radius_mm, p)} ${lenUnit(p)}`;
}

/** A range of numbers in words: "2 mm" when they are all the same, else "1.2 – 15 mm". */
const rangeText = (vals, say, unit) => {
  const lo = Math.min(...vals), hi = Math.max(...vals);
  return `${lo === hi ? say(lo) : `${say(lo)} – ${say(hi)}`}${unit}`;
};

/** One kind's range in one line: "14° – 149°" / "r 1.2 – 15 mm" / "2 round, 3 slots · r 2 mm"; "" with no sizes. */
export function featureRange(type, rows, p) {
  if (type === "sharp_corner") {
    const a = rows.map((h) => Math.round(Number(h.angle_deg))).filter((v) => !isNaN(v));
    return a.length ? rangeText(a, (v) => `${v}°`, "") : "";
  }
  const r = rows.map((h) => Number(h.radius_mm)).filter((v) => !isNaN(v));
  // A HOLE IS ANY LOOP THROUGH THE WALL: holes of more than one shape say how many of each ("2 round, 3 slots")
  const kinds = type === "hole" ? holeKinds(rows) : "";
  const size = r.length ? `r ${rangeText(r, (v) => len(v, p), ` ${lenUnit(p)}`)}` : "";
  return [kinds, size].filter(Boolean).join(" · ");
}

const HOLE_KINDS = [["hole", "round", "round"], ["slot", "slot", "slots"], ["flanged hole", "flanged", "flanged"]];
/** "2 round, 3 slots" - only when the holes are not all round. */
function holeKinds(rows) {
  const n = (s) => rows.filter((h) => (h.shape || "hole") === s).length;
  if (n("hole") === rows.length) return "";
  return HOLE_KINDS.map(([s, one, many]) => [n(s), one, many]).filter(([k]) => k)
    .map(([k, one, many]) => `${k} ${k === 1 ? one : many}`).join(", ");
}

const measureState = (m, p) => `${!m ? "none" : m.measured ? "measured" : "unmeasured"}/${lenUnit(p || {})}`;
/** The kinds the panel lists, in the order an engineer reads them; anything else the measurement names is "Other". */
const FEATURE_WORDS = { fillet: "Fillets", hole: "Holes", sharp_corner: "Sharp inside corners", notch: "Notches" };
const FEATURE_ORDER = [...Object.keys(FEATURE_WORDS), "other"];
/** The row a place is listed under. */
export const featureOf = (h) => (FEATURE_WORDS[h && h.type] ? h.type : "other");

/** The places in rows by kind: [[kind, [place, ...]], ...] - only kinds with places, in FEATURE_ORDER. */
function featureGroups(spots) {
  const groups = new Map();
  spots.forEach((h) => {
    const k = featureOf(h);
    if (!groups.has(k)) groups.set(k, []);
    groups.get(k).push(h);
  });
  return FEATURE_ORDER.filter((k) => groups.has(k)).map((k) => [k, groups.get(k)]);
}

/** What the measurement found (cad/fea_measure): the thinnest wall (a key fact) and the Features, one row per kind
 *  with its count and range, each opening its places. `m` is the server's `fea.measure`; nothing at all before the
 *  part was measured. */
export function measureHtml(m, p) {
  return `<div class="fea-measure" data-state="${measureState(m, p)}">${measureBody(m, p)}</div>`;
}

/** WORD-tmp8 (A4): a CAD face as the user reads it - "Face_25" -> "on face 25", "Part_2_Face_7" -> "on part 2, face 7";
 *  any other name as it is, with "on" before it. Never the engine's underscored id. */
export function faceWords(id) {
  const s = String(id || "").trim();
  const m = s.match(/^(?:Part_(\d+)_)?Face_(\d+)$/i);
  if (m) return `on ${m[1] ? `part ${m[1]}, ` : ""}face ${m[2]}`;
  return s ? `on ${s.replace(/_/g, " ")}` : "";
}

function measureBody(m, p) {
  if (!m) return "";
  if (!m.measured) {
    return `<div class="rc-row"><div class="rc-k">Features</div><div class="rc-v fea-unmeasured">Not measured: ${esc(m.reason || "")}</div></div>`;
  }
  // no wall measured: no row (a "not measured" line beside a shell card that names its walls reads as a contradiction)
  const wallRow = m.thickness_min_mm == null ? ""
    : `<div class="rc-row"><div class="rc-k">Thinnest wall</div><div class="rc-v fea-wall">${esc(lengthText(m.thickness_min_mm, p))}${m.thickness_face ? ` <span class="fea-where">${esc(faceWords(m.thickness_face))}</span>` : ""}</div></div>`;
  const groups = featureGroups(m.hot_spots || []);
  if (!groups.length) return wallRow;
  const counts = m.counts || {};
  // each kind one row - its count (the measurement's own, which counts places it did not send) and range; a click
  // opens its places, each lighting its mark on the part
  const rows = groups.map(([type, list]) => {
    const n = Math.max(list.length, type === "other" ? 0 : Number(counts[type]) || 0);
    const lines = list.map((h) =>
      `<li class="fea-spot-row" data-spot="${attr(h.id)}"><span class="fea-spot-id">${esc(h.id)}</span><span>${esc(spotWords(h, p))}</span></li>`).join("");
    const unlisted = n > list.length ? `<li class="fea-line fea-muted fea-spot-unsent">${n - list.length} more not listed</li>` : "";
    return `<li class="fea-spot-group" data-type="${attr(type)}" data-fold="spots:${attr(type)}">
      <button type="button" class="fea-fold-btn fea-grp-btn" aria-expanded="false">${CHEV}<span class="fea-grp-t">${esc(FEATURE_WORDS[type] || "Other")}</span><span class="fea-spot-n">${n}</span><span class="fea-spot-sum">${esc(featureRange(type, list, p))}</span></button>
      <ul class="fea-spot-rows fea-fold-body" hidden>${lines}${unlisted}</ul></li>`;
  }).join("");
  return `${wallRow}${secHtml(`<span class="fea-sec-t">Features</span>`,
    `<ul class="fea-spots" aria-label="Features of the part">${rows}</ul>`, { cls: "fea-sec-spots" })}`;
}

/** Wire the place rows (and every other tagged row): `light(id)` (if given) runs when a line is clicked, and
 *  `light(id, "hover")` while it is pointed at (`light(null, "hover")` when the pointer leaves): pointing shows
 *  the line's mark on the part, a click chooses it. */
export function bindMeasure(root, light) {
  if (!light) return;
  root.querySelectorAll(".fea-spot-row").forEach((r) => {
    if (r.dataset.lit === "1") return;
    r.dataset.lit = "1";
    r.addEventListener("mouseenter", () => light(r.dataset.spot, "hover"));
    r.addEventListener("mouseleave", () => light(null, "hover"));
    r.addEventListener("click", () => light(r.dataset.spot));
  });
}

/** Light one tagged line, opening every fold it sits in first (a mark on the part was clicked). */
export function lightSpotRow(root, id) {
  root.querySelectorAll(".fea-spot-row").forEach((r) => {
    const on = r.dataset.spot === id;
    if (on && r.closest("[hidden]")) { reveal(r); if (r.scrollIntoView) r.scrollIntoView({ block: "nearest" }); }
    r.classList.toggle("sel", on);
  });
}

/** A measurement that lands after the panel was drawn (the stage opened while the check was still naming), or a
 *  unit settled in the chat: the wall and the features are drawn in place, and the size row in the unit now in
 *  force. True when they changed. */
export function followMeasure(root, m, p, light) {
  const size = root.querySelector(".fea-size");
  if (size && size.textContent !== sizeText(p)) size.textContent = sizeText(p);
  const box = root.querySelector(".fea-measure");
  if (!box || box.dataset.state === measureState(m, p)) return false;
  const folds = openFolds(root);
  box.dataset.state = measureState(m, p);
  box.innerHTML = measureBody(m, p);
  reopen(box, folds);
  bindMeasure(box, light);
  return true;
}

/** THE FULL READING LANDED AFTER THE PANEL WAS DRAWN (the stage opened on the quick preview of a
 *  big file): its parts and its clean check are said in place. True when they changed. */
export function followClean(root, f) {
  if (!f) return false;
  let moved = false;
  const parts = root.querySelector(".fea-parts-row"), want = partsRowHtml(f);
  if (parts && !want) { parts.remove(); moved = true; }
  else if (want && (!parts || parts.outerHTML !== want)) {
    if (parts) parts.outerHTML = want;
    else root.querySelector(".fea-size-row").insertAdjacentHTML("afterend", want);
    moved = true;
  }
  const clean = root.querySelector(".fea-clean");
  if (clean && clean.dataset.sig !== cleanSig(f)) { clean.outerHTML = cleanHtml(f); moved = true; }
  // A STOP THE FULL READING FOUND (a surface, not a closed solid): said with the way on - the part does not go on
  // (feaHolds); SURF-18: a file still being read as a surface waits, and the line says why
  const said = blockedText(f), end = root.querySelector(".fea-end");
  let box = root.querySelector(".fea-blocked");
  if (said && !box && end) {
    end.insertAdjacentHTML("beforebegin", `<div class="fea-blocked" role="alert"></div>`);
    box = root.querySelector(".fea-blocked");
  }
  if (box && !said) { box.remove(); moved = true; }
  else if (box && box.textContent !== said) { box.textContent = said; box.classList.toggle("fea-waiting", !f.single_part_only); moved = true; }
  return moved;
}

/* THE READING STATUS: while the part is still being read and measured, one small line on the panel says what is
   being done now - the check's own words (its progress `current`), never a line in the chat. Gone once it is done. */
/** The words while the check is at work on the part, "" once it is not. `progress` is the check's `progress` view. */
export const readingText = (progress) => (progress && progress.live && String(progress.current || "").trim()) || "";
const statusHtml = (words) => `<div class="fea-reading" role="status"${words ? "" : " hidden"}><span class="gc-spin" aria-hidden="true"></span><span class="fea-reading-t">${esc(words)}</span></div>`;
/** Say the reading status as it stands. True when it changed. */
export function followReading(root, progress) {
  const box = root && root.querySelector(".fea-reading");
  const words = readingText(progress);
  if (!box || (box.hidden === !words && box.querySelector(".fea-reading-t").textContent === words)) return false;
  box.querySelector(".fea-reading-t").textContent = words;
  box.hidden = !words;
  return true;
}

/** What the panel says when the part cannot go on yet: a stop with its way on, or a surface still being read. */
function blockedText(f) {
  if (f.single_part_only) return `${f.single_part_only} ${f.way_out || "Upload a single part to go on."}`.trim();
  return String(f.waiting || "");
}

/** Whether the FEA part waits before it goes on by itself: a stop the check found, or a file still being read. */
export const feaHolds = (f) => !!((f && f.single_part_only) || (f && f.waiting));

/* ======================================================================================
 * SHSTAGE-2..4: A SHELL, ONLY WHEN THE USER ASKED FOR ONE IN WORDS.
 *
 * A shell is the part's mid-surface meshed with plate elements. The stage never offers or suggests one:
 * the server sends a `shell` view only when the user's words asked for a shell, and the panel then shows
 * one fold - its header says how much of the part is a shell, or that it is still being made, or that no
 * shell can be made (the part is meshed solid); inside, what is not in the shell, where plates do not meet
 * (red on the part) and the legend of the mid-surface's colours, the wall in mm. No view: nothing at all.
 * ====================================================================================== */

/** The mid-surface's colours: a muted sequential ramp (cividis-like), thin walls dark blue to thick
 *  walls sand. Stops are [r, g, b] in 0..1. */
export const SHELL_RAMP = [[0.15, 0.24, 0.42], [0.30, 0.36, 0.45], [0.48, 0.48, 0.47], [0.68, 0.62, 0.45], [0.86, 0.79, 0.47]];

/** The colour of a wall `t` between `lo` and `hi` (mm), on SHELL_RAMP. A part of one wall takes the ramp's
 *  light end: the ramp's middle is the part's own grey, and its mid-surface could not be told from it. */
export function wallColour(t, lo, hi) {
  const span = Number(hi) - Number(lo);
  const u = !(span > 1e-9) ? 1 : Math.min(1, Math.max(0, (Number(t) - Number(lo)) / span));
  const x = u * (SHELL_RAMP.length - 1), i = Math.min(SHELL_RAMP.length - 2, Math.floor(x)), f = x - i;
  return SHELL_RAMP[i].map((a, k) => a + (SHELL_RAMP[i + 1][k] - a) * f);
}

const rgb = (c) => `rgb(${c.map((v) => Math.round(v * 255)).join(",")})`;
const mmText = (v) => (v == null || isNaN(v) ? "?" : `${Number(Number(v).toPrecision(3))} mm`);

/** The legend: the ramp from the thinnest wall to the thickest, in mm. */
export function shellLegendHtml(s) {
  const [lo, hi] = (s && s.legend_mm) || [];
  if (lo == null || hi == null) return "";
  const stops = SHELL_RAMP.map((c, i) => `${rgb(c)} ${Math.round(100 * i / (SHELL_RAMP.length - 1))}%`).join(", ");
  const one = Math.abs(hi - lo) <= 1e-6;
  return `<div class="fea-shell-legend" aria-label="Wall thickness on the mid-surface" title="The coloured surface on the part is the mid-surface the shell is meshed on">
      <span class="fea-shell-legend-k">Wall</span>
      <span class="fea-shell-ramp" style="background:linear-gradient(90deg, ${one ? `${rgb(wallColour(lo, lo, hi))}, ${rgb(wallColour(lo, lo, hi))}` : stops})"></span>
      <span class="fea-shell-legend-v">${one ? esc(mmText(lo)) : `${esc(mmText(lo))} – ${esc(mmText(hi))}`}</span>
    </div>`;
}

/** The marks on the part for what the shell leaves out (S1, S2 ...) and where plates do not meet (O1, O2 ...),
 *  in the hot spots' shape. */
export function shellMarks(s) {
  return ((s && s.not_shelled) || []).filter((r) => r.id && r.at_mm && r.at_mm.length === 3).map((r) => ({
    id: r.id, type: r.kind === "open" ? "shell_open" : "shell_solid",
    shape: r.kind === "open" ? "plates do not meet" : (r.kept ? "kept as solid" : "not in the mesh"), at_mm: r.at_mm }));
}

/** One string for what a shell view shows: a later view that says more is drawn again. */
const meshAsSig = (s) => `${s.state}/${s.mesh_as || ""}/${(s.not_shelled || []).length}/${s.reason || ""}/${s.overlay ? 1 : 0}/${(s.elements || {}).value || ""}`;

/** SHSTAGE-8: A SHELL'S ELEMENTS, said on the shell line - "Elements Quads" - as the server starts them (the notes or
 *  settings when either named an element kind, else Quads). Information only (Areen, 17 Dec): another kind is asked
 *  for in the chat. `e` is the shell view's `elements`; nothing without it (a solid, or a shell that cannot be made). */
export function elementsHtml(e) {
  const opts = (e && e.options) || [];
  if (!opts.length) return "";
  const v = e.value || opts[0].key;
  const o = opts.find((x) => x.key === v) || opts[0];
  const from = e.from && e.from !== "default" && e.from_words ? ` (${e.from_words})` : "";
  return `<div class="fea-el" title="${attr(`${o.words || o.label}${from}`)}"><span class="fea-el-k">Elements</span><span class="fea-el-v">${esc(o.label)}</span></div>`;
}

/** Whether the choice draws the mid-surface: a shell (or a shell + solid confirmed before it left the stage). */
export const showsShell = (eff) => eff === "shell" || eff === "mixed";

/** What the part is meshed as, by the server's view: "shell", "solid" (a shell asked for that cannot be made),
 *  or "" with no view (a plain solid). */
export function effectiveMeshAs(s) {
  return (s && s.mesh_as) || "";
}

/** The shell fold's header line: how much of the part is a shell. */
function shellSummary(s) {
  if (!showsShell(effectiveMeshAs(s))) return "not possible · meshed solid";
  if (s.state === "measuring") return `<span class="gc-spin" aria-hidden="true"></span> ${s.surface ? "reading the surface…" : "making the mid-surface…"}`;
  const bodies = s.bodies || [];
  const solid = (s.not_shelled || []).filter((r) => r.kind === "solid" && r.id).length;
  const open = Number(s.open_edges) > 0 ? (s.not_shelled || []).filter((r) => r.kind === "open" && r.id).length || Number(s.open_edges) : 0;
  const bits = [];
  if (bodies.length > 1) {
    const sh = bodies.filter((b) => b.verdict !== "solid").length;
    bits.push(`${sh} of ${bodies.length} parts as shell`, `${bodies.length - sh} not in the mesh`);
  } else {
    const kept = (s.not_shelled || []).some((r) => r.kind === "solid" && r.id && r.kept);
    bits.push(solid ? `${plural(solid, "region")} ${kept ? "kept as solid" : "left out"}` : "whole part");
  }
  if (open) bits.push(`${open} open`);
  return esc(bits.join(" · "));
}

function meshAsBody(s) {
  const shell = showsShell(effectiveMeshAs(s));
  const measuring = shell && s.state === "measuring"
    ? `<div class="fea-line fea-muted fea-meshas-measuring"><span class="gc-spin" aria-hidden="true"></span> ${esc(s.measuring_words || "")}</div>` : "";
  const reason = s.reason ? `<div class="fea-line fea-muted fea-meshas-why">${esc(s.reason)}</div>` : "";
  const rows = shell ? (s.not_shelled || []).map((r) => r.id
    ? `<li class="fea-spot-row fea-shell-row ${attr(r.kind)}" data-spot="${attr(r.id)}" title="${attr(r.words)}"><span class="fea-spot-id">${esc(r.id)}</span><span>${esc(r.short || r.words)}</span></li>`
    : `<li class="fea-shell-head ${attr(r.kind)}" title="${attr(r.words)}">${esc(r.short || r.words)}</li>`).join("") : "";
  const nRows = shell ? (s.not_shelled || []).filter((r) => r.id).length : 0;
  const list = rows ? subFoldHtml("shell-not", `Not in the shell${nRows ? ` <span class="fea-spot-n">${nRows}</span>` : ""}`,
    `<ul class="fea-spots fea-shell-rows" aria-label="Not in the shell">${rows}</ul>`, "fea-shell-list") : "";
  const legend = shell && s.overlay ? `<div class="fea-shell-show">${shellLegendHtml(s)}</div>` : "";
  const said = shell && s.said_words ? ` <span class="fea-muted fea-meshas-said" title="${attr(s.said_words)}">· as you asked</span>` : "";
  const head = `<span class="fea-sec-t">Shell</span><span class="fea-sec-sum">${shellSummary(s)}</span>`;
  return secHtml(head,`<div class="fea-line fea-meshas-v"><b>${esc(s.label || "")}</b>${said}</div>
    ${measuring}${reason}${legend}${list}`, { cls: "fea-sec-shell", aside: shell ? elementsHtml(s.elements) : "" });
}

/** The shell fold for the panel; nothing without a `shell` view (a solid, as before shell existed). */
export function meshAsHtml(s) {
  if (!s) return "";
  return `<div class="fea-meshas" data-sig="${attr(meshAsSig(s))}">${meshAsBody(s)}</div>`;
}

/** The purpose tag beside the title: "FEA", "FEA · shell", "FEA · solid" (a shell asked for that cannot be made). */
function purposeTag(s) {
  const eff = effectiveMeshAs(s);
  return showsShell(eff) ? "FEA · shell" : s ? "FEA · solid" : "FEA";
}

/** THE SHELL CHECK LANDS AFTER THE PANEL WAS DRAWN (it takes minutes): the shell fold is drawn again in place (or
 *  added, for a shell asked for after the stage opened). True when it changed. */
export function followMeshAs(root, s, changed) {
  if (!root || !s) return false;
  let box = root.querySelector(".fea-meshas");
  const folds = openFolds(root);
  if (!box) {
    const at = root.querySelector(".fea-assembly") || root.querySelector(".fea-blocked")
      || root.querySelector(".fea-end");
    if (!at) return false;
    at.insertAdjacentHTML("beforebegin", meshAsHtml(s));
    box = root.querySelector(".fea-meshas");
  } else if (box.dataset.sig === meshAsSig(s)) return false;
  else {
    box.dataset.sig = meshAsSig(s);
    box.innerHTML = meshAsBody(s);
    reopen(box, folds);
  }
  const tag = root.querySelector(".fea-tag");
  if (tag) tag.textContent = purposeTag(s);
  if (changed) changed(effectiveMeshAs(s));
  return true;
}

/* ======================================================================================
 * THE PANEL
 * ====================================================================================== */

/** The panel's title: the part's own name; for an assembly the file's (a part's name would read as the whole). A
    name the CAD writer gave when nobody named the part ("UNIDENTIFIED_PRODUCT", live run 4) is never the title: the
    file's name is, without its extension. */
function titleOf(f, p) {
  const file = realName(String(f.file_name || "").replace(/\.[A-Za-z0-9]{1,5}$/, ""));
  if (f.title) return realName(f.title) || file || "Your part";
  if (f.assembly || f.bodies > 1) return file || "Your part";
  return realName(p.part) || file || "Your part";
}


/** The panel's body for one check: `f` is the server's `fea` view, `p` the proposal (size, unit), `progress` the
 *  check's progress view (the reading status). Read only: facts, and a stop or a wait said in words. Nothing on it to
 *  press but the expanders. */
export function feaPanelHtml(f, p, progress = null) {
  const said = blockedText(f);
  const title = titleOf(f, p);
  return `<div class="v-row v-titlerow fea-head"><b class="v-title fea-title" title="${attr(title)}">${esc(title)}</b>
      <span class="fea-tag" title="Every face is kept as a named group, so you set the supports, loads and materials in your own solver.">${esc(purposeTag(f.shell))}</span></div>
    ${statusHtml(readingText(progress))}
    <div class="gc-form fea-form">
      <div class="fea-facts">
        <div class="rc-row fea-size-row"><div class="rc-k">Size</div><div class="rc-v fea-size">${esc(sizeText(p))}</div></div>
        ${partsRowHtml(f)}
        <div class="rc-row fea-clean-row"><div class="rc-k">Check</div><div class="rc-v">${cleanHtml(f)}</div></div>
        ${measureHtml(f.measure, p)}
      </div>
      ${meshAsHtml(f.shell)}
      ${assemblyHtml(f.assembly)}
      ${said ? `<div class="fea-blocked${f.single_part_only ? "" : " fea-waiting"}" role="alert">${esc(said)}</div>` : ""}
      <div class="fea-end" hidden></div>
    </div>`;
}

/** THE PART BEFORE ITS PURPOSE IS SAID (RENDER FIRST, upload on): the same glass panel with only what is known - the
 *  part's name, its size once measured, and the reading status. No chip (the purpose is the user's to say), no rows
 *  that are still to come. The scene reads its `.gc-form`. */
export function partPanelHtml(p, progress = null) {
  const title = realName(p.part) || "Your part";
  const size = (p.size_mm || []).length === 3
    ? `<div class="rc-row fea-size-row"><div class="rc-k">Size</div><div class="rc-v fea-size">${esc(sizeText(p))}</div></div>` : "";
  return `<div class="v-row v-titlerow fea-head"><b class="v-title fea-title" title="${attr(title)}">${esc(title)}</b></div>
    ${statusHtml(readingText(progress))}
    <div class="gc-form fea-form"><div class="fea-facts">${size}</div></div>`;
}

/** The part view's panel as the check now stands: its name, size and reading status, followed in place (the scene
 *  holds the panel's form). True when it changed. */
export function followPartPanel(root, p, progress) {
  if (!root) return false;
  let moved = followReading(root, progress);
  const title = root.querySelector(".fea-title"), name = realName(p.part) || "Your part";
  if (title && title.textContent !== name) { title.textContent = name; title.title = name; moved = true; }
  const facts = root.querySelector(".fea-facts");
  const size = (p.size_mm || []).length === 3 ? sizeText(p) : "";
  const row = facts && facts.querySelector(".fea-size");
  if (facts && (row ? row.textContent : "") !== size) {
    facts.innerHTML = size ? `<div class="rc-row fea-size-row"><div class="rc-k">Size</div><div class="rc-v fea-size">${esc(size)}</div></div>` : "";
    moved = true;
  }
  return moved;
}

/** The body the part's confirmation sends: the part as measured - its name, size, the unit it was read in and the
 *  scale - and which way is up. Every answer the panel once held (joins, gaps, the mesh size, a shell's elements, the
 *  repair choice) is left out: the server takes its own rule for each, and the user's words in the chat change it. */
export function readFeaForm(root, p) {
  const body = { part: p.part || "", size_mm: p.size_mm || null, unit: unitOf(p),
                 scale_to_m: p.scale_to_m == null ? null : Number(p.scale_to_m) };
  // which way is up: what the check proposed (the stage's Up select turns the view only, it is no answer sent)
  if (p.up_axis) body.up_axis = p.up_axis;
  return body;
}

/** Wire the panel: the folds open on a click. Returns `{goOn}`: sends the
 *  part's confirmation (the measured part, `readFeaForm`) - called by the stage when the part goes on by itself, never
 *  by a button - and runs `done()` once the server holds it; it throws when the server refused it. */
export function bindFeaPanel(root, f, p, { confirm, done }) {
  const form = root.querySelector(".fea-form") || root;
  // THE FOLDS, one listener for the form, so a fold drawn again later opens too: a fold's button, or a pair's line
  form.addEventListener("click", (e) => {
    const t = e.target;
    if (!t || !t.closest) return;
    let btn = t.closest(".fea-fold-btn");
    if (!btn) {
      const line = t.closest(".fea-pair-line");
      if (line) btn = line.querySelector(".fea-fold-btn");
    }
    if (!btn || !form.contains(btn)) return;
    const w = btn.closest("[data-fold]");
    if (w) setFold(w, !w.classList.contains("open"));
  });
  let sent = false;
  return {
    goOn: async () => {
      if (sent) return;
      await confirm(readFeaForm(form, p), "");
      sent = true;
      if (done) done();
    },
    sent: () => sent,
  };
}
