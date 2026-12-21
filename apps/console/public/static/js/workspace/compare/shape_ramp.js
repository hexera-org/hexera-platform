// Responsibility: THE ONE SHAPE RAMP (approved 21 Dec: amber up to the limit, red only past it). The Viewer's heatmap
// (viewer.js ramp()) and a Compare cell both build their colours from rampPoints here, so a build looks the same in the
// grid as alone and the stops change in this one place.
// Boundaries: pure functions, no DOM, no vtk. Values are in the ramp's own terms: the distance from a perfect element,
// so higher is always worse (flipFor turns a measure where lower is worse over).

/** The stops from a perfect element (0) to the limit (1): dim stone, the calm stone, warming to amber as it nears the
 *  limit and amber up to it (the stops the shape map always had; only the crimson AT the limit went). */
export const SHAPE_STOPS = [[0, [110, 109, 101]], [0.5, [175, 174, 162]], [0.8, [236, 180, 92]], [1.0, [236, 180, 92]]];
/** Past the limit: red from the first step past it, deepening to SHAPE_PAST at the far end. */
export const SHAPE_PAST_AT = [226, 44, 44];
export const SHAPE_PAST = [140, 14, 18];

/** The ramp's points [value, rgb] over [lo, hi] with the limit `lim`: the stops up to the limit, then (unless `open`:
 *  a limit past everything the mesh has, no red) a hard step to red at the limit, deepening to `hi`. */
export function rampPoints(lo, lim, hi, open) {
  const span = open ? (hi - lo) : (lim - lo);
  const pts = SHAPE_STOPS.map(([f, c]) => [lo + f * span, c]);
  return open ? pts : pts.concat([[lim, SHAPE_PAST_AT], [Math.max(hi, lim), SHAPE_PAST]]);
}

/** The colour of `v` on the points (a value AT the limit is the last stop below it: amber, not red). */
export function colourOn(pts, v, out, o) {
  if (!(v > pts[0][0])) { out[o] = pts[0][1][0]; out[o + 1] = pts[0][1][1]; out[o + 2] = pts[0][1][2]; return; }
  let i = 1; while (i < pts.length - 1 && v > pts[i][0]) i++;
  const [a, ca] = pts[i - 1], [b, cb] = pts[i], t = Math.min(1, Math.max(0, (v - a) / ((b - a) || 1)));
  out[o] = ca[0] + (cb[0] - ca[0]) * t; out[o + 1] = ca[1] + (cb[1] - ca[1]) * t; out[o + 2] = ca[2] + (cb[2] - ca[2]) * t;
}

/** A measure where lower is worse is held as its distance from a perfect element (best - v), as the viewer does. */
export function flipFor(m) {
  if (!m.low) return { flip: (v) => v, limit: m.limit, max: m.max, floor: m.floor || 0, scale_to: m.scale_to || 0 };
  const best = m.best ?? 1;
  return {
    flip: (v) => best - v,
    limit: best - m.limit,
    max: best - (m.min == null ? m.limit : m.min),
    floor: 0, scale_to: 0,
  };
}

/** The viewer's ramp for a (flipped) measure: { color(v, out, o), lo, hi, css, limitFrac, open }. `maxOverride`
 *  widens the top end so several builds share one range. */
export function shapeRamp(fm, maxOverride = null) {
  const lim = fm.limit || 1, lo = fm.floor || 0;
  const max = maxOverride != null ? Math.max(maxOverride, fm.max || 0) : (fm.max || 0);
  const open = fm.scale_to > 0 && lim > fm.scale_to;
  const hi = open ? fm.scale_to : Math.max(lim * 1.3, max);
  const pts = rampPoints(lo, lim, hi, open);
  const color = (v, out, o) => colourOn(pts, v, out, o);
  const pc = (v) => (100 * (v - lo) / ((hi - lo) || 1)).toFixed(1) + "%";
  /* the same ramp over [a, b] only - a key's own range: the colours at its two ends and every stop between, so the
     bar shows exactly the colours the faces in that range wear */
  const cssRange = (dir, a, b) => {
    const at = (v) => { const o = [0, 0, 0]; color(v, o, 0); return o.map(Math.round); };
    const p = (v) => (100 * (v - a) / ((b - a) || 1)).toFixed(1) + "%";
    const inside = pts.filter(([v]) => v > a && v < b);
    const list = [[a, at(a)], ...inside, [b, at(b)]];
    return `linear-gradient(${dir},${list.map(([v, c]) => `rgb(${c}) ${p(v)}`).join(",")})`;
  };
  return { color, lo, hi, open, limitFrac: (lim - lo) / ((hi - lo) || 1), cssRange,
           css: (dir = "to right") => `linear-gradient(${dir},${pts.map(([v, c]) => `rgb(${c}) ${pc(v)}`).join(",")})` };
}

/** THE KEY'S ENDS (Areen, dev, 18 Dec: a key reading -14.7 deg for an angle that cannot be negative). The ends are the
 *  field's own lowest and highest values, as the panel's spread draws them, widened only to take in the limit - never
 *  a padded scale. A 0-1 measure where 1 is ideal (scaled Jacobian) runs 0 to 1, as the spread does. All in the flipped
 *  terms the ramp uses: returns [lo, hi, limitIsTheEnd]. `rawRange` is the field's [min, max] in the measure's own terms. */
export function keyWindow(m, fm, rawRange) {
  const lim = fm.limit;
  const unit01 = !!m.low && (m.best ?? 1) === 1 && rawRange && rawRange[0] >= 0 && rawRange[1] <= 1;
  if (unit01) return [0, 1, false];
  if (!rawRange) return [Math.min(fm.floor || 0, lim), lim, true];
  const a = fm.flip(rawRange[0]), b = fm.flip(rawRange[1]);
  const lo = Math.min(a, b), hi = Math.max(a, b);
  return [Math.min(lo, lim), Math.max(hi, lim), lim > hi];
}
