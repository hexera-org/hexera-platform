// Responsibility: The shared colour bar under the Compare grid for a shape measure (v3 e3): one long thin bar that reads
// the way the Viewer's does (a 0-1 measure where 1 is ideal runs 0 at the left to 1 at the right), round ticks, the
// limit marked, and each compared build's worst value marked above it (the selected one bright).
// Boundaries: draws into the host it is given from the numbers it is handed. The colours are the ramp's own
// (shape_ramp.js over viewer/shape_stops.js): this module never names a colour. Nothing it is not handed is drawn.

import { fmtValue } from "../measures/ramp.js";
import { keyWindow } from "./shape_ramp.js";

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));

/** Round ticks over [a, b]: a step of 1, 2, 2.5 or 5 x 10^k giving about four gaps; the values inside, ends included. */
export function niceTicks(a, b, gaps = 4) {
  const span = b - a;
  if (!(span > 0)) return [a];
  const raw = span / gaps, p = 10 ** Math.floor(Math.log10(raw)), r = raw / p;
  const step = (r < 1.5 ? 1 : r < 2.25 ? 2 : r < 3.5 ? 2.5 : r < 7.5 ? 5 : 10) * p;
  const out = [];
  for (let v = Math.ceil(a / step - 1e-9) * step; v <= b + step * 1e-9; v += step) out.push(Number(v.toPrecision(12)));
  return out;
}

/**
 * Draw the bar.
 * m: the measure ({label, unit, low, best, limit}); fm: flipFor(m); rp: shapeRamp(fm, sharedMax); rawRange: the union of
 * the builds' [min, max] in the measure's own terms; marks: [{n, worst}] (worst in the measure's own terms, or null);
 * total: how many builds are compared (while some are still read, the range is over the ones that are);
 * selected: the selected build's number or null; name(n): a build's short name, as its tile says it.
 */
export function drawShapeBar(host, { m, fm, rp, rawRange, marks = [], total = marks.length, selected = null, name = (n) => `#${n}` }) {
  const [lo, hi] = keyWindow(m, fm, rawRange);
  const best = m.best ?? 1;
  // the window in the measure's own numbers, left to right; a lower-is-worse measure is mirrored so it reads low to high
  const dl = m.low ? best - hi : lo, dr = m.low ? best - lo : hi;
  const bg = m.low ? rp.cssRange("to left", lo, hi) : rp.cssRange("to right", lo, hi);
  const span = (dr - dl) || 1;
  const at = (v) => Math.min(100, Math.max(0, (100 * (v - dl)) / span));
  const lim = Number.isFinite(m.limit) && m.limit >= dl && m.limit <= dr ? m.limit : null;
  const limAt = lim !== null ? at(lim) : null;
  const ideal = m.best != null && Math.abs(m.best - dr) < 1e-9 ? "right" : m.best != null && Math.abs(m.best - dl) < 1e-9 ? "left" : null;
  // the round ticks, without the ones the limit's words would sit on
  // the two ends are always said (the field's own lowest and highest); a round tick too close to an end gives way
  let ticks = niceTicks(dl, dr).filter((v) => at(v) < 0.5 || at(v) > 99.5 || (at(v) > 7 && at(v) < 93));
  if (!ticks.some((v) => at(v) < 0.5)) ticks = [dl, ...ticks];
  if (!ticks.some((v) => at(v) > 99.5)) ticks = [...ticks, dr];
  ticks = ticks.filter((v) => limAt === null || Math.abs(at(v) - limAt) > 7 || (at(v) < 0.5 && limAt > 3) || (at(v) > 99.5 && limAt < 97));
  const word = (v) => fmtValue(v, m.unit || "");
  const tick = (v) => {
    const p = at(v), end = p > 99.5 ? " end" : p < 0.5 ? " start" : "";
    const idealHere = (ideal === "right" && p > 99.5) || (ideal === "left" && p < 0.5);
    return `<span class="ws-cmpk-t${end}" style="left:${p.toFixed(2)}%" data-v="${v}">${esc(word(v))}${idealHere ? " ideal" : ""}</span>`;
  };
  // each build's worst value, marked above the bar
  const shown = marks.filter((k) => Number.isFinite(k.worst) && k.worst >= dl - 1e-9 && k.worst <= dr + 1e-9)
    .map((k) => ({ ...k, p: at(k.worst), name: name(k.n) })).sort((a, b) => a.p - b.p);
  // every build named when the names fit in one row (e3); else only the selected one, the rest as plain marks
  const px = (host.getBoundingClientRect && host.getBoundingClientRect().width) || 800;
  const pct = (chars) => (100 * (chars * 6.2 + 8)) / px;   // a name's width (10 px mono) and a gap, as a share of the bar
  const fits = shown.every((k, i) => i === 0 || k.p - shown[i - 1].p >= pct((k.name.length + shown[i - 1].name.length) / 2));
  const idealWords = m.best != null && ideal ? ` · ${esc(word(m.best))} is ideal` : "";
  host.innerHTML = `
    <div class="ws-cmpk" role="img" aria-label="${esc(`Colour key: ${m.label}, ${word(dl)} to ${word(dr)}`)}" data-lo="${dl}" data-hi="${dr}">
      <div class="ws-cmpk-h"><b>${esc(m.label)}</b>${m.unit ? ` <span class="u">${esc(m.unit)}</span>` : ""}${idealWords}
        · <span class="sh">Shared range</span>${total < 2 ? "" : marks.length < total ? `, ${marks.length} of ${total} builds` : `, all ${total} builds`}</div>
      <div class="ws-cmpk-bar" style="background:${bg}">
        ${shown.map((k) => `<span class="ws-cmpk-b${k.n === selected ? " on" : ""}${fits ? "" : " bare"}${k.p > 96 ? " end" : k.p < 4 ? " start" : ""}" data-n="${k.n}"`
          + ` title="${esc(`${k.name}: worst ${word(k.worst)}`)}" style="left:${k.p.toFixed(2)}%">${esc(k.name)}</span>`).join("")}
        ${limAt !== null ? `<i class="ws-cmpk-lim" style="left:${limAt.toFixed(2)}%"></i>` : ""}
      </div>
      <div class="ws-cmpk-ticks">${ticks.map(tick).join("")}${limAt !== null
        ? `<span class="ws-cmpk-t lim${limAt < 5 ? " start" : limAt > 95 ? " end" : ""}" style="left:${limAt.toFixed(2)}%">limit ${esc(word(lim))}</span>` : ""}</div>
    </div>`;
  return { lo: dl, hi: dr };
}

/** Mark the selected build on a drawn bar (no redraw). */
export function markSelected(host, n) {
  host.querySelectorAll(".ws-cmpk-b").forEach((b) => b.classList.toggle("on", n != null && Number(b.dataset.n) === n));
}
