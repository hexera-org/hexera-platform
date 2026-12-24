/* HOW A FLOW MEETS THE PART, DRAWN (Areen, 23 Dec, an F1 wing with y up: the box kept its height on z and the arrow was too small to
 * see): the box round the part by the rule the mesh's own box is laid by (engines/far_field.far_field_box, side_and_vertical,
 * engines/ground_plane.floor_of; tests/ui/test_flow_as_set.py holds the two against each other), and the arrow the fluid comes
 * along. Pure: numbers in, points and lines out; the part's view and the mesh's view draw them (viewer/flow_decor.js). */

/** Millimetres per one of each length unit a view's points may be in (a mesh's `mesh_units`; metres when it does not say). */
const MM_PER = { m: 1000, cm: 10, mm: 1, um: 1e-3, in: 25.4, inch: 25.4, ft: 304.8 };
export const mmPer = (unit) => MM_PER[String(unit || "m").toLowerCase()] || 1000;

const at = (axis) => ({ x: 0, y: 1, z: 2 })[String(axis || "")[1]] ?? -1;
const signOf = (axis) => (String(axis || "")[0] === "-" ? -1 : 1);

/** The box, {lo, hi, floor: [axis index, "lo" | "hi"] or null}, or null while a side, the direction or up is not set.
 *  `bounds` [x0, x1, y0, y1, z0, z1] of the part, `mm` how many millimetres one of their unit is (metres: 1000); `flow` a
 *  card's flow (core/card_flow.flowOfCard). */
export function farFieldBox(bounds, flow, mm = 1000) {
  const k = at(flow && flow.axis), u = at(flow && flow.up), f = flow && flow.far;
  if (k < 0 || u < 0 || !f) return null;
  const lo = [bounds[0], bounds[2], bounds[4]], hi = [bounds[1], bounds[3], bounds[5]];
  const size = hi.map((v, i) => v - lo[i]);
  const one = f.one_mm ? f.one_mm / mm : size[k] > 0 ? size[k] : Math.max(...size);
  const rest = [0, 1, 2].filter((i) => i !== k);
  const vert = u === k ? rest[1] : u, side = rest.find((i) => i !== vert);
  const [before, after] = signOf(flow.axis) > 0 ? [f.upstream, f.downstream] : [f.downstream, f.upstream];
  lo[k] -= before * one; hi[k] += after * one;
  lo[side] -= f.sides * one; hi[side] += f.sides * one;
  // (the room above is the room below, until the part stands on the ground: the box then ends under it)
  const low = signOf(flow.up) > 0, floor = flow.grounded === true && u !== k ? [vert, low ? "lo" : "hi"] : null;
  // (it lies a little up in a part that only touches it at points or along lines: engines/ground_contact)
  const into = floor ? (flow.floor_mm || 0) / mm : 0;
  if (floor && low) lo[vert] += into; else lo[vert] -= f.top * one;
  if (floor && !low) hi[vert] -= into; else hi[vert] += f.top * one;
  return { lo, hi, floor };
}

/** The box's twelve edges, and the floor's two diagonals: {pts, lines, floor}. */
export function boxLines({ lo, hi, floor }) {
  const P = [0, 1, 2, 3, 4, 5, 6, 7].map((i) => [i & 1 ? hi[0] : lo[0], i & 2 ? hi[1] : lo[1], i & 4 ? hi[2] : lo[2]]);
  const lines = [0, 1, 2, 3, 4, 5, 6, 7].flatMap((i) => [1, 2, 4].filter((b) => !(i & b)).flatMap((b) => [2, i, i | b]));
  if (!floor) return { pts: P.flat(), lines, floor: null };
  const Q = P.filter((_, i) => !!(i & (1 << floor[0])) === (floor[1] === "hi"));
  return { pts: P.flat(), lines, floor: { pts: Q.flat(), lines: [2, 0, 3, 2, 1, 2] } };
}

/* THE FLOW ARROW (the yacht, 11 Dec: drawn through the middle of the part, only its ends showed - four red lines out
   of the stern and one through the bow, read as marks). ONE ARROW, AHEAD OF THE PART: it ends a gap short of the face
   the flow meets first and points along the flow, clear of the part's box, sized from the box so it reads on a 32 m
   hull and a 40 mm bracket alike - a shaft and a flat two-line head. With the far field in sight it runs down the room
   ahead of the part instead (`room`, metres): sized from the part it was a mark nobody saw. `bounds` as above, `axis`
   "+x" .. "-z", `up` the way up when it is set. {pts: flat xyz, lines: vtk cells, dir}. */
export function flowArrow(bounds, axis, room = 0, up = "") {
  const k = Math.max(at(axis), 0), sign = signOf(axis);
  const dir = [0, 0, 0]; dir[k] = sign;
  const size = [bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4]];
  const diag = Math.hypot(size[0], size[1], size[2]) || 1;
  const near = 0.4 * Math.max(size[k], 0.3 * diag);                    // near enough to frame with it
  const len = Math.max(near, 0.7 * room), gap = 0.1 * len, h = (len > near ? 0.1 : 0.15) * len;
  const mid = [(bounds[0] + bounds[1]) / 2, (bounds[2] + bounds[3]) / 2, (bounds[4] + bounds[5]) / 2];
  const face = sign > 0 ? bounds[2 * k] : bounds[2 * k + 1];          // where the flow meets the part
  const tip = mid.slice(); tip[k] = face - sign * gap;
  const tail = mid.slice(); tail[k] = tip[k] - sign * len;
  const v = at(up), u = [0, 0, 0]; u[v >= 0 && v !== k ? v : k === 2 ? 0 : 2] = 1;      // the head lies in the upright plane
  const back = tip.map((c, i) => c - dir[i] * 2 * h);
  const pts = [...tail, ...tip, ...back.map((c, i) => c + u[i] * h), ...back.map((c, i) => c - u[i] * h)];
  return { pts, lines: [2, 0, 1, 2, 1, 2, 2, 1, 3], dir };
}
