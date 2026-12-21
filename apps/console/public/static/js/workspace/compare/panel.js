// Responsibility: The Compare panel (v3 e3_compare_selected): what an engineer needs about the ONE selected mesh, drawn
// from its details record (GET .../builds/{n}/details, application/build_details): the element type, count and nodes;
// per measure the worst value, the share past the limit and a tiny histogram; the sizes, time and mesher; the settings
// that differ from the other compared builds; Opus's own review notes; the files. Open in Viewer and Download below.
// Boundaries: pure drawing of the record it is handed. A section, row or word whose data is not in the record is left
// out - never a dash, a zero or a guess. It fetches nothing and opens nothing itself: the window hands it the record
// and the two actions.

import { fmtValue } from "../measures/ramp.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
const num = (v) => typeof v === "number" && Number.isFinite(v);
const int = (v) => Math.round(v).toLocaleString("en-US");

/* the element words: "quadratic tets", "hexahedra" (never bricks), else the record's own kind, else "elements" */
const KIND_WORDS = { tet: "tets", tets: "tets", tetra: "tets", tetrahedra: "tets", hex: "hexahedra", hexa: "hexahedra",
  hexahedra: "hexahedra", prism: "prisms", prisms: "prisms", pyramid: "pyramids", poly: "polyhedra", polyhedra: "polyhedra",
  tri: "triangles", quad: "quads" };
const ORDER_WORDS = { 1: "linear", 2: "quadratic", linear: "linear", quadratic: "quadratic", first: "linear", second: "quadratic" };

/** "1,213,560 quadratic tets · 1,781,902 nodes" from {kind, order, count, nodes}; only what is there. */
export function elementLine(el) {
  if (!el) return "";
  const kind = el.kind != null ? String(el.kind) : "";
  const kw = kind ? (KIND_WORDS[kind.toLowerCase()] || kind) : "";
  const ow = el.order != null ? (ORDER_WORDS[String(el.order).toLowerCase()] || "") : "";
  const bits = [];
  if (num(el.count)) bits.push(`${int(el.count)} ${[ow, kw || "elements"].filter(Boolean).join(" ")}`);
  else if (kw) bits.push([ow, kw].filter(Boolean).join(" "));
  if (num(el.nodes)) bits.push(`${int(el.nodes)} nodes`);
  return bits.join(" · ");
}

/** "1 h 12 min", "11 min 29 s", "48 s". */
export function fmtTime(s) {
  if (!num(s) || s < 0) return "";
  const t = Math.round(s), h = Math.floor(t / 3600), m = Math.floor((t % 3600) / 60), x = t % 60;
  if (h) return m ? `${h} h ${m} min` : `${h} h`;
  if (m) return x && m < 10 ? `${m} min ${x} s` : `${m} min`;
  return `${x} s`;
}

/** The share past the limit, as a person reads it: "none", "0.4%", "<0.1%", "12%". */
export function fmtShare(share, past) {
  if (!num(share)) return "";
  if (!(share > 0) && !(past > 0)) return "none";
  const p = share * 100;
  if (p < 0.1) return "<0.1%";
  return `${p < 10 ? p.toFixed(1).replace(/\.0$/, "") : Math.round(p)}%`;
}

function setting(v, unit) {
  if (num(v)) return fmtValue(v, unit || "");
  if (typeof v === "boolean") return v ? "on" : "off";
  if (v == null) return "";
  return unit ? `${v} ${unit}` : String(v);
}

/* the measure's tiny histogram: each bar's height by its count (a floor so an empty bin still reads as a bin);
   a bin with elements past the limit wears the warning tone, as in e3 */
function bars(bins) {
  if (!Array.isArray(bins) || !bins.length) return "";
  const most = Math.max(...bins.map((b) => b.count || 0), 1);
  return `<span class="ws-cmpp-hist" aria-hidden="true">${bins.map((b) =>
    `<i${b.past > 0 ? ' class="past"' : ""} style="height:${Math.max(8, Math.round(100 * (b.count || 0) / most))}%"></i>`).join("")}</span>`;
}

function measuresHtml(ms) {
  if (!Array.isArray(ms) || !ms.length) return "";
  const anyLimit = ms.some((m) => num(m.limit));
  const rows = ms.map((m) => {
    const worst = num(m.worst) ? fmtValue(m.worst, m.unit || "") : "";
    const share = num(m.limit) ? fmtShare(m.past_share, m.past) : (anyLimit ? "no limit" : "");
    return `<div class="ws-cmpp-m" data-key="${esc(m.key)}"><span class="n" title="${esc(m.label)}">${esc(m.label)}</span>${bars(m.bins)}`
      + `<span class="w">${esc(worst)}</span><span class="u${share && share !== "none" && share !== "no limit" ? " past" : ""}">${esc(share)}</span></div>`;
  }).join("");
  return `<section class="ws-cmpp-sec" data-sec="measures"><div class="ws-cmpp-cap"><span>Quality</span>`
    + `<span>worst${anyLimit ? " · past the limit" : ""}</span></div>${rows}</section>`;
}

function factsHtml(d) {
  const rows = [];
  const sz = d.size || {};
  if (num(sz.min_mm) && num(sz.max_mm)) {
    rows.push(["size", "Sizes", `<b>${esc(fmtValue(sz.min_mm))} – ${esc(fmtValue(sz.max_mm, "mm"))}</b>`
      + (num(sz.median_mm) ? `<small>median ${esc(fmtValue(sz.median_mm))}</small>` : "")]);
  } else if (num(sz.median_mm)) rows.push(["size", "Size", `<b>median ${esc(fmtValue(sz.median_mm, "mm"))}</b>`]);
  const t = d.time && fmtTime(d.time.seconds);
  if (t) rows.push(["time", "Time", `<b>${esc(t)}</b>`]);
  const me = d.mesher || {};
  const engine = [me.engine, me.version].filter((x) => x != null && x !== "").join(" ");
  const mw = [engine, me.volume_mesher].filter((x) => x != null && x !== "").join(" · ");
  if (mw) rows.push(["mesher", "Mesher", `<b>${esc(mw)}</b>`]);
  if (!rows.length) return "";
  return `<section class="ws-cmpp-sec" data-sec="facts">${rows.map(([k, l, v]) =>
    `<div class="ws-cmpp-kv" data-k="${k}"><span>${l}</span><span>${v}</span></div>`).join("")}</section>`;
}

function differsHtml(list, name) {
  if (!Array.isArray(list) || !list.length) return "";
  const rows = list.map((r) => {
    const others = Object.entries(r.others || {});
    const vals = [...new Set(others.map(([, v]) => JSON.stringify(v)))];
    // one value in every other build: "0.4 in the others"; else each build's own
    const sub = vals.length === 1 && others.length > 1 ? `${setting(others[0][1], r.unit)} in the others`
      : others.map(([n, v]) => `${name(Number(n))} ${setting(v, r.unit)}`).join(" · ");
    return `<div class="ws-cmpp-df" data-key="${esc(r.key)}"><span>${esc(r.label)}</span><b>${esc(setting(r.value, r.unit))}</b>`
      + (sub ? `<small>${esc(sub)}</small>` : "") + "</div>";
  }).join("");
  return `<section class="ws-cmpp-sec" data-sec="differs"><div class="ws-cmpp-cap"><span>Differs from the others</span></div>${rows}</section>`;
}

/* OPUS: the review's own notes and open points as the job stored them (verdict.notes / concerns). The ledger's summary
   line is written by code, not by Opus, so it is not said here. Nothing stored: no section. */
function verdictHtml(v) {
  const lines = [...((v && v.notes) || []), ...((v && v.concerns) || [])].filter((s) => typeof s === "string" && s.trim());
  if (!lines.length) return "";
  return `<section class="ws-cmpp-sec" data-sec="verdict"><span class="ws-cmpp-who">Opus</span>${lines.map((s) =>
    `<p>${esc(s)}</p>`).join("")}</section>`;
}

function bytes(b) {
  if (!num(b)) return "";
  const u = ["B", "KB", "MB", "GB", "TB"];
  let i = 0, x = b;
  while (x >= 1000 && i < u.length - 1) { x /= 1000; i++; }
  return `${i ? x.toFixed(x >= 100 ? 0 : 1) : x} ${u[i]}`;
}

function filesHtml(files) {
  if (!Array.isArray(files) || !files.length) return "";
  return `<section class="ws-cmpp-sec" data-sec="files"><div class="ws-cmpp-cap"><span>Files</span></div>${files.map((f) =>
    `<a class="ws-cmpp-f" href="${esc(f.url)}" download data-kind="${esc(f.kind || "")}"><span title="${esc(f.label || f.kind || "")}">`
    + `${esc(f.label || f.kind || "file")}</span><span>${esc(bytes(f.bytes))}</span></a>`).join("")}</section>`;
}

/** The file the Download button fetches: the whole bundle when there is one, else the first mesh, else the first file. */
export function mainFile(files) {
  if (!Array.isArray(files) || !files.length) return null;
  return files.find((f) => f.kind === "bundle") || files.find((f) => f.kind === "mesh") || files[0];
}

const STATUS_TONE = { passed: "ok", notes: "warn", not_delivered: "bad", failed: "bad" };

/**
 * Draw the panel for one build into `host` (the window's aside).
 * view: { n, label, name(n) (another build's short name, as its tile says it), details (the record, or null while
 *         loading), error, canOpen }
 * on:   { open(), close() }
 */
export function renderPanel(host, view, on = {}) {
  const d = view.details || null;
  const v = (d && d.verdict) || {};
  const words = v.words || "";
  const tone = STATUS_TONE[(d && d.status) || v.status] || "";
  const sub = d ? elementLine(d.elements) : "";
  const file = d ? mainFile(d.files) : null;
  host.dataset.n = String(view.n);
  host.innerHTML = `
    <div class="ws-cmpp-h">
      <div class="ws-cmpp-t"><b>${esc(view.label)}</b>${words ? `<span class="ws-cmpp-st ${tone}">${esc(words)}</span>` : ""}
        <button type="button" class="ws-cmpp-x" aria-label="Close">×</button></div>
      ${sub ? `<div class="ws-cmpp-sub">${esc(sub)}</div>` : ""}
    </div>
    <div class="ws-cmpp-b">${view.error ? `<p class="ws-cmpp-note">Could not be read.</p>`
      : !d ? `<p class="ws-cmpp-note">Loading…</p>`
      : measuresHtml(d.measures) + factsHtml(d) + differsHtml(d.differs, view.name || ((x) => `#${x}`)) + verdictHtml(d.verdict) + filesHtml(d.files)}</div>
    <div class="ws-cmpp-foot">
      <button type="button" class="ws-cmp-open ws-cmpp-btn pri"${view.canOpen === false ? " disabled" : ""}
        aria-label="Open ${esc(view.label)} in Viewer">Open in Viewer</button>
      ${file ? `<a class="ws-cmpp-btn ws-cmpp-dl" href="${esc(file.url)}" download title="${esc(file.label || "")}">Download</a>` : ""}
      <span class="ws-cmpp-hint"><kbd>Enter</kbd> opens it</span>
    </div>`;
  host.querySelector(".ws-cmpp-x").onclick = () => on.close && on.close();
  host.querySelector(".ws-cmp-open").onclick = () => on.open && on.open();
}
