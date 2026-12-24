// Responsibility: THE LIGHT STAGE VIEWS (v3 Pipeline, "no empty stage boxes"): the steps the stored mesh views do not
//   picture - a round's own surface and quality colours (every round, not only the delivered one), any volume mesh cut
//   open (hexahedra, prisms, polyhedra as well as tetrahedra), the walls with the layers each face got, and the part in
//   its far-field box - drawn from the small payloads render/stage_views.py stores per build.
// Owns: the payload's decoding (uint16 points across each surface's box, polygons by size, per-face values) and what
//   each kind draws: which half of a cut faces the build's camera, the layer-cover colours.
// Boundaries: called by stage_pictures.js (lightStage) for a kind it does not know:
//   lightView(kind, payload, ctx) -> null | {layers, domain?, upAxis?}, layers in millimetres in its layer form. It draws
//   nothing itself and fetches nothing (the payload comes loaded). Quality colours use the ramp the viewer and Compare
//   share (compare/shape_ramp.js); element edges are drawn only on a surface that was not merged down (`decimated`), so
//   no edge is shown that the mesh does not have.
// Rules it keeps: one colour per part, the part framed (a flow cut keeps only the cells next to the part: they frame
//   with it),
//   nothing invented (an unmeasured face keeps the part's colour).

import { b64u8 } from "../../viewer/scene/vtk_load.js";
import { flipFor, shapeRamp } from "../compare/shape_ramp.js";
import { cameraFor } from "./stage_pictures.js";

/** the kinds this module draws (application/build_graph_detail.LIGHT_KINDS), in the order a node prefers them */
export const LIGHT_KINDS = ["round_quality", "volume_cut", "layer_cover", "far_field_box", "round_surface", "stopped_at"];
/** a mesh's element edges (stage_pictures EDGE_MESH, viewer.js _EDGE) */
const EDGE_MESH = [0.11, 0.09, 0.08];
/** layer cover: a face with every layer asked keeps the part's colour, fewer go amber, none goes red (the ramp's own
 *  amber and red: red only where the layers are below what was asked) */
const AMBER = [236 / 255, 180 / 255, 92 / 255], RED = [226 / 255, 44 / 255, 44 / 255];

const u16 = (b) => { const u = b64u8(b); return new Uint16Array(u.buffer, u.byteOffset, u.byteLength >> 1); };
const u32 = (b) => { const u = b64u8(b); return new Uint32Array(u.buffer, u.byteOffset, u.byteLength >> 2); };
const f32 = (b) => { const u = b64u8(b); return new Float32Array(u.buffer, u.byteOffset, u.byteLength >> 2); };

/** a payload's points (uint16 across `box`) in mm */
function pointsOf(s) {
  const q = u16(s.points_b64), b = s.box, out = new Float32Array(q.length);
  const lo = [b[0], b[2], b[4]], ext = [b[1] - b[0], b[3] - b[2], b[5] - b[4]];
  for (let i = 0; i < q.length; i++) { const k = i % 3; out[i] = lo[k] + (q[i] / 65535) * ext[k]; }
  return out;
}

/** One surface of a payload: {pts (mm), polys (a VTK cell array), n, values?, decimated, role, side}. */
export function decodeSurface(s) {
  const pts = pointsOf(s), sizes = b64u8(s.sizes_b64), conn = s.index === "u4" ? u32(s.conn_b64) : u16(s.conn_b64);
  const polys = new Uint32Array(sizes.length + conn.length);
  for (let i = 0, c = 0, o = 0; i < sizes.length; i++) {
    const k = sizes[i]; polys[o++] = k;
    for (let j = 0; j < k; j++) polys[o++] = conn[c++];
  }
  return { pts, polys, n: sizes.length, values: s.values_b64 ? f32(s.values_b64) : null, decimated: !!s.decimated,
    role: s.role, side: s.side | 0 };
}

/** per-face colours (Uint8 RGB) of a measure on the shape ramp, the part's colour where a face was not measured */
function rampColours(values, m, body) {
  const fm = flipFor({ ...m, floor: m.floor || 0, scale_to: m.scale_to || 0 }), rp = shapeRamp(fm);
  const rgb = new Uint8Array(values.length * 3), base = body.map((v) => Math.round(v * 255));
  for (let i = 0; i < values.length; i++) {
    if (Number.isFinite(values[i])) rp.color(fm.flip(values[i]), rgb, 3 * i); else rgb.set(base, 3 * i);
  }
  return rgb;
}

/** per-face colours of the layers each face got against the count asked */
function coverColours(values, asked, body) {
  const rgb = new Uint8Array(values.length * 3);
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    let c = body;
    if (Number.isFinite(v) && asked > 0 && v < asked) {
      const t = Math.max(0, Math.min(1, v / asked));            // 0 layers: red; most of them: amber
      c = v <= 0 ? RED : RED.map((r, k) => r + (AMBER[k] - r) * Math.min(1, 0.35 + t));
    }
    rgb.set(c.map((x) => Math.round(x * 255)), 3 * i);
  }
  return rgb;
}

function surfaceLayer(s, colour, { part = true, rgb = null } = {}) {
  return { type: "surface", pts: s.pts, polys: s.polys, colour, part, rgb, edges: s.decimated ? null : EDGE_MESH };
}

function boundsOf(list) {
  const b = [Infinity, -Infinity, Infinity, -Infinity, Infinity, -Infinity];
  list.forEach((s) => { for (let i = 0; i < s.pts.length; i += 3) for (let k = 0; k < 3; k++) {
    const x = s.pts[i + k]; if (x < b[2 * k]) b[2 * k] = x; if (x > b[2 * k + 1]) b[2 * k + 1] = x; } });
  return b;
}

/** where a surface's area gathers (stage_pictures' areaCentre, so the cut is turned the way the build's camera is) */
function gatherOf(list) {
  let sx = 0, sy = 0, sz = 0, sa = 0;
  list.forEach(({ pts: p, polys: q }) => {
    for (let i = 0; i < q.length; i += q[i] + 1) {
      const a = 3 * q[i + 1];
      for (let t = 2; t < q[i]; t++) {
        const b = 3 * q[i + t], c = 3 * q[i + t + 1];
        const u = [p[b] - p[a], p[b + 1] - p[a + 1], p[b + 2] - p[a + 2]], v = [p[c] - p[a], p[c + 1] - p[a + 1], p[c + 2] - p[a + 2]];
        const ar = Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]);
        sx += ar * (p[a] + p[b] + p[c]) / 3; sy += ar * (p[a + 1] + p[b + 1] + p[c + 1]) / 3; sz += ar * (p[a + 2] + p[b + 2] + p[c + 2]) / 3; sa += ar;
      }
    }
  });
  return sa > 0 ? [sx / sa, sy / sa, sz / sa] : null;
}

/** THE HALF OF A CUT THAT FACES THE CAMERA: the build's camera is made from the part itself (stage_pictures
 *  cameraFor), so the same rule here turns the same way - the half kept is the one whose cut faces it. */
export function keptSide(parts, axis, look = null) {
  if (look) return look.dir[axis] >= 0 ? -1 : 1;
  const b = boundsOf(parts);
  if (!(b[1] >= b[0])) return -1;
  const dir = cameraFor(b, { gather: gatherOf(parts) }).dir;
  return dir[axis] >= 0 ? -1 : 1;
}

/**
 * Draw one light view. `kind` a LIGHT_KINDS kind, `payload` its stored file (render/stage_views), `ctx` the
 * stage pictures' context ({colours, ...}). Returns {layers[, domain]} in mm, or null when the payload has nothing.
 */
export function lightView(kind, payload, ctx = {}) {
  if (!payload || !Array.isArray(payload.surfaces) || !LIGHT_KINDS.includes(kind)) return null;
  const C = (ctx && ctx.colours) || {};
  const body = C.body || [0.686, 0.682, 0.635], cutColour = C.cut || [0.80, 0.79, 0.76];
  const surfs = payload.surfaces.filter(Boolean).map(decodeSurface);
  if (!surfs.length) return null;
  const m = payload.measure || null;
  if (kind === "volume_cut") {
    const axis = (payload.cut && payload.cut.axis) | 0;
    const parts = surfs.filter((s) => s.role === "part");
    const keep = keptSide(parts.length ? parts : surfs, axis, ctx && ctx.look);
    const layers = [];
    surfs.forEach((s) => {
      if (s.role === "cut") layers.push(surfaceLayer(s, cutColour));
      else if (s.side === keep || s.side === 0) layers.push(surfaceLayer(s, body));
    });
    return layers.length ? { layers } : null;
  }
  if (kind === "far_field_box") {
    const layers = surfs.filter((s) => s.role === "part").map((s) => surfaceLayer(s, body));
    const d = payload.domain_mm;
    return layers.length ? { layers, ...(Array.isArray(d) && d.length === 6 ? { domain: d.slice() } : {}) } : null;
  }
  if (kind === "stopped_at") {
    // the place a build stopped at is red, on what the build left, from the side Opus was shown it
    const red = RED.map((v) => Math.round(v * 255)), own = body.map((v) => Math.round(v * 255));
    const layers = surfs.map((s) => {
      const rgb = s.values ? new Uint8Array(s.values.length * 3) : null;
      if (rgb) for (let i = 0; i < s.values.length; i++) rgb.set(s.values[i] > 0.5 ? red : own, 3 * i);
      return surfaceLayer(s, body, { rgb });
    });
    return { layers, look: payload.look || null };
  }
  if (kind === "layer_cover") {
    const asked = (m && m.asked) || 0;
    const layers = surfs.map((s) => surfaceLayer(s, body, { rgb: s.values && asked ? coverColours(s.values, asked, body) : null }));
    return { layers };
  }
  // a round's surface, bare or coloured by the quality of the cell behind each face
  const colour = kind === "round_quality" && m && Number.isFinite(m.limit);
  return { layers: surfs.map((s) => surfaceLayer(s, body, { rgb: colour && s.values ? rampColours(s.values, m, body) : null })) };
}

export default lightView;
