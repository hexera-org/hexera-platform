// Responsibility: THE PART AT EACH STAGE (v3 Pipeline, approved 21 Dec): a small picture per step of a build, drawn
//   from that step's own stored view of the real part (the CAD skin, the check's findings on it, the repaired surfaces,
//   the surface mesh, the volume mesh cut open, the quality colours), and the large stage stack for the chosen step.
// Owns: which view a node is pictured by, the one camera shared by every stage of a build (from the union of the
//   stages' part bounds, one direction for all), the far-field domain drawn as a thin outline around a flow part, and
//   ONE offscreen WebGL renderer that draws each picture to an image and lets its geometry go.
// Boundaries: reads the build graph's node views ({kind, url}, application/build_graph_detail.VIEW_KINDS) and the
//   payloads they name; it decodes them with the viewer's own readers (scene/vtk_load, section_volume, compare/payload)
//   and colours with its own maps (health_view's findings colours, the shape ramp the viewer and Compare share). It
//   draws no spine, no step text and no panel: the pipeline view places what it returns.
// Rules it keeps: no mesh picture while a build runs (only the CAD's own views), a node with no view has no entry, one
//   colour per part, the part framed (never the far-field box), never a fixed box or a hand-set angle.

import { b64f32, b64u32, b64u8, loadVtk } from "../../viewer/scene/vtk_load.js";
import { FIT_FILL, fitBounds, validBounds } from "../../viewer/scene/fit.js";
import { crinkle, polysOf, readSection } from "../../viewer/section_volume.js";
import { healthColours } from "../../viewer/health_view.js";
import { themeRgb } from "../../viewer/toolbar.js";
import { decodePatches, faceValues, measuresOf } from "../compare/payload.js";
import { flipFor, shapeRamp } from "../compare/shape_ramp.js";
import { headers } from "../../api/client.js";

/** The views a node may be pictured by, the first one it has wins (a fix round has its surface, section and quality
 *  colours: the quality colours say most about a round). */
export const VIEW_ORDER = ["quality_colours", "section", "surface_mesh", "repair_surfaces", "findings", "cad_skin",
  "cad_pictures"];
/** The views that show a mesh: never while the build runs, never for a step not done */
export const MESH_VIEWS = new Set(["surface_mesh", "section", "quality_colours"]);
/** millimetres per unit of a payload's `mesh_units` (the skin and a delivered mesh are in metres; every picture of a
 *  build is drawn in one frame) */
const MM = { m: 1000, mm: 1, cm: 10, in: 25.4, inch: 25.4 };
/** a patch of a flow case that bounds the fluid, not the part (viewer.js roleOf: the manifest's patch roles) */
const DOMAIN_RE = /inlet|outlet|far.?field|freestream|symmetry/i;
/** the lights every scene rides (viewer/scene/canvas.js LIGHT_RIG; compare/grid.js keeps the same copy) */
const LIGHT_RIG = [[-0.7, 0.9, 1.0, 0.62], [0.9, 0.25, 0.7, 0.28], [0.0, -0.4, -1.0, 0.14]];
/** the edge colours the two scenes draw with: the CAD's sharp edges (geometry_stage EDGE), a mesh's element edges
 *  (viewer.js _EDGE) */
const EDGE_CAD = [0.31, 0.31, 0.29], EDGE_MESH = [0.11, 0.09, 0.08];
/** the camera's lens: a narrow one, so a long part is not stretched at its near end */
const VIEW_ANGLE = 24;
/** the default picture, CSS pixels (the spine's thumbnail), and its drawing scale */
const W = 176, H = 86;

const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
const unit = (a) => { const l = Math.hypot(a[0], a[1], a[2]); return l > 1e-12 ? a.map((v) => v / l) : null; };
const centre = (b) => [(b[0] + b[1]) / 2, (b[2] + b[3]) / 2, (b[4] + b[5]) / 2];
const EMPTY = () => [Infinity, -Infinity, Infinity, -Infinity, Infinity, -Infinity];
function grow(b, pts) {
  for (let i = 0; i < pts.length; i += 3) {
    const x = pts[i], y = pts[i + 1], z = pts[i + 2];
    if (x < b[0]) b[0] = x; if (x > b[1]) b[1] = x; if (y < b[2]) b[2] = y;
    if (y > b[3]) b[3] = y; if (z < b[4]) b[4] = z; if (z > b[5]) b[5] = z;
  }
  return b;
}
function union(a, b) {
  if (!validBounds(b)) return a;
  return [Math.min(a[0], b[0]), Math.max(a[1], b[1]), Math.min(a[2], b[2]), Math.max(a[3], b[3]),
    Math.min(a[4], b[4]), Math.max(a[5], b[5])];
}
const span = (b) => Math.hypot(b[1] - b[0], b[3] - b[2], b[5] - b[4]);
const mm = (units) => MM[String(units || "m").toLowerCase()] || 1000;
function scaled(a, k) { if (k === 1) return a; const o = new Float32Array(a.length); for (let i = 0; i < a.length; i++) o[i] = a[i] * k; return o; }
const mix = (a, b, t) => a.map((v, i) => v + (b[i] - v) * t);
function count(cellArray) { let n = 0; for (let i = 0; i < cellArray.length; i += cellArray[i] + 1) n++; return n; }
const triSoup =(n) => { const p = new Uint32Array(n * 4); for (let t = 0; t < n; t++) p.set([3, 3 * t, 3 * t + 1, 3 * t + 2], 4 * t); return p; };

// ------------------------------------------------------------------------------------------------------- the views
/** The view a node is pictured by, or null: the first of VIEW_ORDER it carries; a mesh view only on a finished step of a
 *  finished build. */
export function viewOf(node, live) {
  const all = ((node && node.views) || []).filter((v) => v && v.url && v.kind);
  const vs = all.filter((v) => VIEW_ORDER.includes(v.kind) && !(MESH_VIEWS.has(v.kind) && (live || node.status !== "done")));
  vs.sort((a, b) => VIEW_ORDER.indexOf(a.kind) - VIEW_ORDER.indexOf(b.kind));
  if (vs[0]) return vs[0];
  // a kind this module does not know is drawn by stage_views_light.js; it may show a mesh, so it is offered on the
  // same terms as one: a finished step of a finished build
  return (!live && node.status === "done" && all.find((v) => !VIEW_ORDER.includes(v.kind))) || null;
}
const isLive = (g) => !!(g && (g.live || g.status === "building"));
/** EXPORT SHIPS THE DELIVERED MESH: on a finished build an export with no view of its own is pictured by the view of the
 *  node the graph marks `delivered` in the same build (the real delivered part, by reference, never a new picture);
 *  nothing when no such node carries a mesh view. */
export function withDelivered(g) {
  if (!g || !Array.isArray(g.nodes) || isLive(g)) return g;
  const ex = g.nodes.find((n) => n && n.kind === "export");
  if (!ex || ex.status !== "done" || viewOf(ex, false)) return g;
  const src = g.nodes.find((n) => n && n !== ex && n.delivered && n.status === "done"
    && (ex.build == null || n.build === ex.build)
    && (n.views || []).some((v) => v && v.url && MESH_VIEWS.has(v.kind)));
  if (!src) return g;
  return { ...g, nodes: g.nodes.map((n) => (n === ex ? { ...n, views: src.views, views_of: src.id } : n)) };
}
const skinUrl = (g) => {
  for (const n of (g && g.nodes) || []) for (const v of n.views || []) if (v && v.kind === "cad_skin" && v.url) return v.url;
  return null;
};

/* THE PAYLOADS. Fetched once per url for a few calls (the spine's pictures and a stack opened on them read the same
   files); the surface and the quality colours of a build are one file. */
const CACHE = new Map(), KEEP = 8;
async function gunzipped(buf) {
  const u = new Uint8Array(buf, 0, 2);
  if (u[0] !== 0x1f || u[1] !== 0x8b) return buf;
  return new Response(new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"))).arrayBuffer();
}
function defaultFetch(url, as) {
  return fetch(url, { headers: headers() }).then((r) => {
    if (!r.ok) throw new Error(`${r.status} ${url}`);
    return as === "bin" ? r.arrayBuffer() : r.json();
  });
}
function load(url, as, opts) {
  const key = `${as}:${url}`;
  if (CACHE.has(key)) { const p = CACHE.get(key); CACHE.delete(key); CACHE.set(key, p); return p; }
  const get = opts.fetch || defaultFetch;
  const p = Promise.resolve(get(url, as)).then(async (d) => (as === "bin" ? readSection(await gunzipped(d)) : d));
  p.catch(() => CACHE.delete(key));
  CACHE.set(key, p);
  while (CACHE.size > KEEP) CACHE.delete(CACHE.keys().next().value);
  return p;
}

// -------------------------------------------------------------------------------------------- what a stage draws
/* A STAGE is what one picture shows, in millimetres: `layers` (surfaces, lines and points, each its own colour), the
   part's `bounds`, the far-field `domain` (a flow case's box) when the view has one, and the part's surface `area`
   centre (where its material gathers: the camera looks in from the other side). Built from the payloads, before any
   camera, so the one camera can be made from all of them. */
function colours() {
  const body = themeRgb("--stone", [0.686, 0.682, 0.635]);
  return { body, cut: mix(body, themeRgb("--text-bright", [0.93, 0.92, 0.89]), 0.45), outline: body, health: healthColours() };
}

function skinLayers(skin, C, { edges = true } = {}) {
  const k = mm(skin && skin.mesh_units), layers = [];
  ((skin && skin.patches) || []).forEach((p) => {
    try {
      let pts, polys, normals = null;
      if (p.polys_b64) {
        pts = scaled(b64f32(p.points_b64), k); polys = b64u32(p.polys_b64);
        if (p.normals_b64) normals = b64f32(p.normals_b64);
      } else if (p.positions_b64) { pts = scaled(b64f32(p.positions_b64), k); polys = triSoup(pts.length / 9); } else return;
      layers.push({ type: "surface", pts, polys, normals: normals && normals.length === pts.length ? normals : null,
        colour: C.body, part: true });
    } catch (e) { console.warn("stage pictures: a skin patch did not decode", e); }
  });
  if (edges && skin && skin.edges && skin.edges.lines_b64) {
    layers.push({ type: "lines", pts: scaled(b64f32(skin.edges.points_b64), k), lines: b64u32(skin.edges.lines_b64),
      colour: EDGE_CAD, width: 1, opacity: 0.9 });
  }
  return layers;
}

/** the findings' edges of one class (edge_health class_b64: one byte per polyline) as a polyline array */
function linesOfClass(lines, cls, want) {
  const out = [];
  for (let i = 0, c = 0; i < lines.length; c++) { const n = lines[i]; if (cls[c] === want) for (let j = 0; j <= n; j++) out.push(lines[i + j]); i += n + 1; }
  return new Uint32Array(out);
}
function findingsLayers(h, C) {
  const k = mm(h && h.units), layers = [], hc = C.health;
  if (h && h.edges && h.edges.lines_b64) {
    const pts = scaled(b64f32(h.edges.points_b64), k), lines = b64u32(h.edges.lines_b64);
    const cls = h.edges.class_b64 ? b64u8(h.edges.class_b64) : null;
    [[1, hc.open], [2, hc.branching]].forEach(([c, col]) => {
      const ls = cls ? linesOfClass(lines, cls, c) : (c === 1 ? lines : new Uint32Array(0));
      if (ls.length) layers.push({ type: "lines", pts, lines: ls, colour: col, width: 2.2, opacity: 1 });
    });
  }
  if (h && h.loose && h.loose.tris_b64) {
    const pts = scaled(b64f32(h.loose.points_b64), k), t = b64u32(h.loose.tris_b64), polys = new Uint32Array(t.length / 3 * 4);
    for (let i = 0; i < t.length / 3; i++) polys.set([3, t[3 * i], t[3 * i + 1], t[3 * i + 2]], 4 * i);
    layers.push({ type: "surface", pts, polys, colour: hc.loose, offset: true });
  }
  const spots = ((h && h.spots) || []).filter((s) => Array.isArray(s.at_m) && s.at_m.length === 3);
  if (spots.length) {
    layers.push({ type: "points", pts: new Float32Array(spots.flatMap((s) => s.at_m.map((v) => v * 1000))),
      colour: hc.spots, size: 3.5 });
  }
  return layers;
}

/** Which patches of a surface bound the fluid: by their role (type or name), else - a part with walls in a much larger
 *  box - every non-wall patch (viewer.js partBounds' rule). */
function domainOf(patches, raw) {
  const flagged = new Set((raw || []).filter((p) => p && p.encloses_domain).map((p) => String(p.name)));
  let dom = patches.filter((p) => DOMAIN_RE.test(p.type) || DOMAIN_RE.test(p.name) || flagged.has(p.name));
  if (!dom.length) {
    const walls = patches.filter((p) => /wall/i.test(p.type)), rest = patches.filter((p) => !/wall/i.test(p.type));
    const bw = walls.reduce((b, p) => grow(b, p.pts), EMPTY()), br = rest.reduce((b, p) => grow(b, p.pts), EMPTY());
    if (walls.length && rest.length && validBounds(bw) && validBounds(br) && span(br) >= 3 * span(bw)) dom = rest;
  }
  return new Set(dom);
}

/** The measure that colours the quality picture: the element shape when the build has it, else its first shape
 *  measure with a limit (a flow mesh's). */
function shapeMeasure(surf) {
  const ms = measuresOf(surf).filter((m) => m.family === "shape" && m.limit !== null);
  return ms.find((m) => m.key === "scaled_jacobian") || ms[0] || null;
}

function surfaceLayers(surf, C, { quality = false } = {}) {
  const k = mm(surf && surf.mesh_units);
  const patches = decodePatches(surf);
  patches.forEach((p) => { p.pts = scaled(p.pts, k); });
  const dom = domainOf(patches, surf && surf.patches);
  let rgb = null;
  if (quality) {
    const m = shapeMeasure(surf), vals = m && faceValues(surf, patches, m.key);
    if (vals) {
      const fm = flipFor(m), rp = shapeRamp(fm);
      rgb = new Uint8Array(vals.length * 3);
      const base = C.body.map((v) => Math.round(v * 255));
      for (let i = 0; i < vals.length; i++) {
        if (Number.isFinite(vals[i])) rp.color(fm.flip(vals[i]), rgb, 3 * i); else rgb.set(base, 3 * i);
      }
    }
  }
  const layers = [];
  let domain = EMPTY(), off = 0;
  patches.forEach((p) => {
    if (dom.has(p)) { domain = grow(domain, p.pts); off += p.nCells; return; }
    layers.push({ type: "surface", pts: p.pts, polys: p.polys, colour: C.body, edges: EDGE_MESH, part: true,
      rgb: rgb ? rgb.slice(off * 3, (off + p.nCells) * 3) : null });
    off += p.nCells;
  });
  return { layers, domain: validBounds(domain) ? domain : null, upAxis: surf && surf.up_axis };
}

/* THE VOLUME MESH, CUT OPEN: the whole elements on the far side of a plane through the part's middle, the plane's
   faces showing the elements across the part (section_volume.crinkle, as the viewer's Section cuts). The plane is
   square to the part's longest axis (its profile: an L-bracket's L, a pipe's ring), the half kept the one whose cut
   faces the camera (the camera looks a little along that axis, so the cut is seen three-quarter on). */
function sectionLayers(vol, k, cam, C) {
  if (vol.scaledBy !== k) {
    const by = k / (vol.scaledBy || 1);
    for (let i = 0; i < vol.pts.length; i++) vol.pts[i] *= by;
    for (let i = 0; i < vol.cen.length; i++) vol.cen[i] *= by;
    vol.scaledBy = k;
  }
  const b = grow(EMPTY(), vol.pts), ext = [b[1] - b[0], b[3] - b[2], b[5] - b[4]];
  const ax = [0, 1, 2].sort((x, y) => ext[y] - ext[x] || Math.abs(cam.dir[y]) - Math.abs(cam.dir[x]))[0];
  const at = (b[2 * ax] + b[2 * ax + 1]) / 2;
  const flip = cam.dir[ax] < 0;
  const out = crinkle(vol, ax, at, flip, null);
  return { cut: { axis: ax, at, kept: flip ? "above" : "below" }, layers: [
    { type: "surface", pts: vol.pts, polys: polysOf(out.skinTri, out.nSkin), colour: C.body, edges: EDGE_MESH, part: true },
    { type: "surface", pts: vol.pts, polys: polysOf(out.cutTri, out.nCut), colour: C.cut, edges: EDGE_MESH, part: true },
  ] };
}

/** where the part's surface gathers: the area-weighted centre of its triangles (a polygon by its first three corners) */
/** a surface layer's area (a polygon by its fan of triangles) */
function areaOf(l) {
  const p = l.pts, q = l.polys;
  let s = 0;
  for (let i = 0; i < q.length; i += q[i] + 1) {
    const a = 3 * q[i + 1];
    for (let t = 2; t < q[i]; t++) {
      const b = 3 * q[i + t], c = 3 * q[i + t + 1];
      const u = [p[b] - p[a], p[b + 1] - p[a + 1], p[b + 2] - p[a + 2]], v = [p[c] - p[a], p[c + 1] - p[a + 1], p[c + 2] - p[a + 2]];
      s += Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]) / 2;
    }
  }
  return s;
}

function areaCentre(layers) {
  let sx = 0, sy = 0, sz = 0, sa = 0;
  layers.forEach((l) => {
    if (l.type !== "surface" || !l.part) return;
    const p = l.pts, q = l.polys;
    for (let i = 0; i < q.length; i += q[i] + 1) {
      const a = 3 * q[i + 1], b = 3 * q[i + 2], c = 3 * q[i + 3];
      const u = [p[b] - p[a], p[b + 1] - p[a + 1], p[b + 2] - p[a + 2]], v = [p[c] - p[a], p[c + 1] - p[a + 1], p[c + 2] - p[a + 2]];
      const ar = Math.hypot(u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]);
      sx += ar * (p[a] + p[b] + p[c]) / 3; sy += ar * (p[a + 1] + p[b + 1] + p[c + 1]) / 3; sz += ar * (p[a + 2] + p[b + 2] + p[c + 2]) / 3; sa += ar;
    }
  });
  return sa > 0 ? [sx / sa, sy / sa, sz / sa] : null;
}

// ------------------------------------------------------------------------------------------------------- the camera
/** The up of a build's part: the axis the check's up_axis names ("+z", "y", "-x"); with none, z - unless the part
 *  runs mostly along z (a mast, a pipe stood on end), when its shortest axis is up, so it lies across a wide picture. */
function upOf(axis, ext) {
  const m = /^([+-]?)([xyz])$/i.exec(String(axis || "").trim());
  let k = 2, s = 1;
  if (m) { k = "xyz".indexOf(m[2].toLowerCase()); s = m[1] === "-" ? -1 : 1; }
  else if (ext && ext[2] > 1.5 * Math.max(ext[0], ext[1])) k = ext[0] <= ext[1] ? 0 : 1;
  const up = [0, 0, 0]; up[k] = s; return { up, k };
}

/**
 * THE ONE CAMERA OF A BUILD, from the part itself: `bounds` the union of every stage's part (mm), `gather` where its
 * surface gathers, `upAxis` the check's up. Of the two level axes, the longer runs across the picture and the camera
 * looks along the shorter, a little along the longer (three-quarter on) and down from above - steeper the flatter the
 * part, so a shell is seen on its face and a block or a tube from the side. It stands on the side away from where the
 * part's material gathers (into an L, not at its back). Returns { dir (unit, from the part towards the camera), up,
 * angle }; the distance is fitted per picture shape.
 */
export function cameraFor(bounds, { gather = null, upAxis = null } = {}) {
  const c = centre(bounds), ext = [bounds[1] - bounds[0], bounds[3] - bounds[2], bounds[5] - bounds[4]];
  const { up, k: uk } = upOf(upAxis, ext);
  const [a, b] = [0, 1, 2].filter((k) => k !== uk);
  const long = ext[a] >= ext[b] ? a : b, deep = long === a ? b : a;
  const flat = 1 - Math.min(1, ext[uk] / Math.max(ext[deep], 1e-9));
  const w = [0, 0, 0]; w[deep] = 1; w[long] = 0.35; w[uk] = 0.45 + 0.5 * flat;
  const side = [0, 1, 2].map((k) => {
    const d = gather ? c[k] - gather[k] : 0;
    return Math.abs(d) > 0.02 * (ext[k] || 1) ? Math.sign(d) : 1;
  });
  const dir = w.map((v, k) => v * side[k]);
  dir[uk] = Math.abs(dir[uk]) * up[uk];                    // from above, whichever way the material gathers
  return { dir: unit(dir), up, angle: VIEW_ANGLE };
}

const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a, b) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];

/** Up to `most` points of the part's surfaces (every stage's), evenly strided: what the framing measures. */
function sampleOf(stages, most = 24000) {
  const arrays = [];
  stages.forEach((st) => {
    if (st.vol) { arrays.push({ a: st.vol.pts, k: (st.volScale || 1) / (st.vol.scaledBy || 1) }); return; }
    (st.layers || []).forEach((l) => { if (l.part) arrays.push({ a: l.pts, k: 1 }); });
  });
  const total = arrays.reduce((n, x) => n + x.a.length / 3, 0);
  const step = Math.max(1, Math.ceil(total / most)), out = [];
  arrays.forEach(({ a, k }) => { for (let i = 0; i < a.length; i += 3 * step) out.push(a[i] * k, a[i + 1] * k, a[i + 2] * k); });
  return new Float32Array(out);
}

/* THE FRAME IS THE PART'S OWN OUTLINE. fitBounds puts the whole box on screen; a curved shell or a ring fills far less
   of its box than a block does, so the camera then moves square to its view and in or out until the part's own points
   (a sample of every stage's) fill the picture with the same margin - centred on what is drawn, not on the box. */
function refine(cam, pts, aspect, fill) {
  if (!pts || pts.length < 9) return;
  const tV = Math.tan((cam.getViewAngle() * Math.PI / 180) / 2) * fill, tH = tV * aspect;
  for (let it = 0; it < 5; it++) {
    const f = cam.getFocalPoint(), p = cam.getPosition(), v = unit(sub(p, f));
    let up = cam.getViewUp(); up = unit(sub(up, v.map((c) => c * dot(up, v))));
    const right = cross(up, v), dist = Math.hypot(...sub(p, f));
    let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity, near = -Infinity;
    for (let i = 0; i < pts.length; i += 3) {
      const d = [pts[i] - f[0], pts[i + 1] - f[1], pts[i + 2] - f[2]], z = dot(d, v), depth = Math.max(dist - z, 1e-9);
      const x = dot(d, right) / depth, y = dot(d, up) / depth;
      if (x < x0) x0 = x; if (x > x1) x1 = x; if (y < y0) y0 = y; if (y > y1) y1 = y; if (z > near) near = z;
    }
    const need = Math.max((x1 - x0) / (2 * tH), (y1 - y0) / (2 * tV), 1e-6);
    const cx = (x0 + x1) / 2 * dist, cy = (y0 + y1) / 2 * dist;
    const nf = [0, 1, 2].map((k) => f[k] + right[k] * cx + up[k] * cy);
    const nd = Math.max(dist * need, near + 1e-6 * dist + 1e-9);
    cam.setFocalPoint(...nf);
    cam.setPosition(nf[0] + v[0] * nd, nf[1] + v[1] * nd, nf[2] + v[2] * nd);
    if (Math.abs(need - 1) < 0.002 && Math.abs(cx) + Math.abs(cy) < 1e-4 * dist) break;
  }
}

function place(cam, spec, bounds, aspect, sample) {
  const c = centre(bounds), d = span(bounds) || 1;
  cam.setParallelProjection(!!spec.parallel);
  cam.setViewAngle(spec.angle);
  cam.setFocalPoint(...c);
  cam.setPosition(c[0] + spec.dir[0] * d, c[1] + spec.dir[1] * d, c[2] + spec.dir[2] * d);
  cam.setViewUp(...spec.up);
  fitBounds(cam, bounds, aspect, FIT_FILL);
  if (!spec.parallel) refine(cam, sample, aspect, FIT_FILL);
}

// ------------------------------------------------------------------------------------------------- the one renderer
/* ONE OFFSCREEN WEBGL RENDERER for every picture on the page: a render window on a hidden element, sized to each
   picture, drawn and read back to an image, its geometry let go after each picture. Pictures are drawn one at a time
   (a queue), so two callers never share a half-built scene. */
let GL = null, queue = Promise.resolve();
function renderer() {
  if (GL) return GL;
  const V = window.vtk;
  const host = document.createElement("div");
  host.setAttribute("aria-hidden", "true");
  host.style.cssText = "position:fixed;left:-30000px;top:0;width:16px;height:16px;overflow:hidden;pointer-events:none";
  document.body.appendChild(host);
  const rw = V.Rendering.Core.vtkRenderWindow.newInstance();
  const ren = V.Rendering.Core.vtkRenderer.newInstance();
  rw.addRenderer(ren);
  const view = rw.newAPISpecificView ? rw.newAPISpecificView() : V.Rendering.OpenGL.vtkRenderWindow.newInstance();
  rw.addView(view);
  view.setContainer(host);
  ren.setBackground(0, 0, 0, 0);
  if (ren.setAutomaticLightCreation) ren.setAutomaticLightCreation(false);
  LIGHT_RIG.forEach(([x, y, z, k]) => {
    const l = V.Rendering.Core.vtkLight.newInstance();
    if (l.setLightTypeToCameraLight) l.setLightTypeToCameraLight();
    l.setPosition(x, y, z); l.setFocalPoint(0, 0, 0); l.setIntensity(k); l.setColor(1, 1, 1);
    ren.addLight(l);
  });
  GL = { host, rw, ren, view, pictures: 0 };
  return GL;
}

/** Let the renderer go (the pipeline closed): its WebGL context and its element. */
export function releasePictures() {
  if (!GL) return;
  try { GL.view.delete(); GL.rw.delete(); } catch (e) { /* already gone */ }
  GL.host.remove(); GL = null;
}

function actorOf(V, l) {
  const pd = V.Common.DataModel.vtkPolyData.newInstance();
  pd.getPoints().setData(l.pts, 3);
  if (l.type === "lines") pd.getLines().setData(l.lines);
  else if (l.type === "points") {
    const n = l.pts.length / 3, v = new Uint32Array(n * 2);
    for (let i = 0; i < n; i++) { v[2 * i] = 1; v[2 * i + 1] = i; }
    pd.getVerts().setData(v);
  } else pd.getPolys().setData(l.polys);
  if (l.normals) pd.getPointData().setNormals(V.Common.Core.vtkDataArray.newInstance({ name: "Normals", values: l.normals, numberOfComponents: 3 }));
  const mapper = V.Rendering.Core.vtkMapper.newInstance();
  mapper.setInputData(pd);
  mapper.setScalarVisibility(false);
  if (l.rgb) {
    pd.getCellData().setScalars(V.Common.Core.vtkDataArray.newInstance({ name: "shape", values: l.rgb, numberOfComponents: 3 }));
    mapper.setScalarModeToUseCellData(); mapper.setColorModeToDirectScalars(); mapper.setScalarVisibility(true);
  }
  if (l.offset && mapper.setResolveCoincidentTopologyToPolygonOffset) {
    mapper.setResolveCoincidentTopologyToPolygonOffset();
    if (mapper.setRelativeCoincidentTopologyPolygonOffsetParameters) mapper.setRelativeCoincidentTopologyPolygonOffsetParameters(-2, -2);
  }
  const actor = V.Rendering.Core.vtkActor.newInstance();
  actor.setMapper(mapper);
  const pr = actor.getProperty();
  pr.setColor(...l.colour);
  if (l.type === "surface") {
    pr.setAmbient(0.22); pr.setDiffuse(0.8); pr.setSpecular(0.08); pr.setSpecularPower(20);
    pr.setInterpolationToPhong();
    if (l.edges) { pr.setEdgeVisibility(true); pr.setEdgeColor(...l.edges); pr.setLineWidth(l.width || 1); }
  } else {
    pr.setLighting(false); pr.setLineWidth(l.width || 1); pr.setOpacity(l.opacity ?? 1);
    if (l.size) pr.setPointSize(l.size);
  }
  return { actor, mapper, pd };
}

/** screen pixels an element needs for the eye to read it; below it the large picture gets a close-up */
const READABLE_PX = 7;
/** and below this its edges are only noise over the part: none are drawn */
const CROWDED_PX = 1.6;
/** the finest element's size on screen in a close-up */
const CLOSE_PX = 18;
/** the pictures that show the mesh itself (not a colour on it): a fine one is shown as the part and a close-up */
const PLAIN_MESH = (st) => st.layers.some((l) => l.edges) && !st.layers.some((l) => l.rgb);
/** Up to `most` of the points these layers really draw (a cut's points are the whole mesh's), and their bounds. */
function shownPoints(layers, most = 24000) {
  const used = layers.filter((l) => l.type === "surface" && l.part);
  const step = Math.max(1, Math.ceil(used.reduce((n, l) => n + l.polys.length, 0) / (4 * most))), out = [];
  for (const l of used) for (let i = 0, c = 0; i < l.polys.length; i += l.polys[i] + 1, c++) {
    if (c % step) continue;
    for (let k = 1; k <= l.polys[i]; k++) { const a = 3 * l.polys[i + k]; out.push(l.pts[a], l.pts[a + 1], l.pts[a + 2]); }
  }
  const pts = new Float32Array(out);
  return { pts, bounds: grow(EMPTY(), pts) };
}
/** Where a point stands in the picture the camera makes: [x, y] from its left and top, 0 to 1. */
function placeIn(cam, at, aspect) {
  const eye = cam.getPosition(), v = unit(sub(cam.getFocalPoint(), eye)), right = unit(cross(v, cam.getViewUp()));
  const up = cross(right, v), d = sub(at, eye), depth = dot(d, v), t = Math.tan((cam.getViewAngle() * Math.PI / 180) / 2);
  return [0.5 + dot(d, right) / (2 * depth * t * aspect), 0.5 - dot(d, up) / (2 * depth * t)];
}
/** THE CLOSE-UP'S SPOT: the finest elements in plain sight. The part is looked at along the build's camera direction
 *  through a coarse grid; in each square the front-most element is the visible one, and a square counts only when the
 *  squares around it are filled and at about its depth (a face, not a rim or a hole). -> {at, half} (mm) or null. */
function finestSpot(layers, spec, height) {
  const d = spec.dir, right = unit(cross(spec.up, d)), up = cross(d, right), N = 40;
  const els = [];
  for (const l of layers) {
    if (l.type !== "surface" || !l.part || !l.edges) continue;
    const p = l.pts, q = l.polys;
    for (let i = 0; i < q.length; i += q[i] + 1) {
      const a = 3 * q[i + 1], b = 3 * q[i + 2], c = 3 * q[i + 3];
      const at = [0, 1, 2].map((k) => (p[a + k] + p[b + k] + p[c + k]) / 3);
      els.push({ at, x: dot(at, right), y: dot(at, up), z: dot(at, d),
                 size: Math.max(Math.hypot(p[b] - p[a], p[b + 1] - p[a + 1], p[b + 2] - p[a + 2]),
                                Math.hypot(p[c] - p[a], p[c + 1] - p[a + 1], p[c + 2] - p[a + 2])) });
    }
  }
  if (!els.length) return null;
  let x0 = Infinity, x1 = -Infinity, y0 = Infinity, y1 = -Infinity;
  for (const e of els) { x0 = Math.min(x0, e.x); x1 = Math.max(x1, e.x); y0 = Math.min(y0, e.y); y1 = Math.max(y1, e.y); }
  const step = Math.max(x1 - x0, y1 - y0) / N || 1, front = new Map();
  const key = (i, j) => i * 1000 + j;
  for (const e of els) {
    const k = key(Math.floor((e.x - x0) / step), Math.floor((e.y - y0) / step)), f = front.get(k);
    if (!f || e.z > f.z) front.set(k, e);
  }
  let best = null, any = null;
  front.forEach((e, k) => {
    if (!any || e.z > any.z) any = e;
    const i = Math.floor(k / 1000), j = k % 1000;
    for (let a = -1; a <= 1; a++) for (let b = -1; b <= 1; b++) {
      const o = front.get(key(i + a, j + b));
      if (!o || Math.abs(o.z - e.z) > 3 * step) return;
    }
    if (!best || e.size < best.size) best = e;
  });
  const e = best || any;
  return { at: e.at, half: e.size * height / (2 * CLOSE_PX) };
}
function placeClose(cam, spec, { at, half }) {
  cam.setParallelProjection(true);
  cam.setParallelScale(half);
  cam.setFocalPoint(...at);
  cam.setPosition(at[0] + spec.dir[0] * half * 4, at[1] + spec.dir[1] * half * 4, at[2] + spec.dir[2] * half * 4);
  cam.setViewUp(...spec.up);
}

/** Draw `layers` through the camera into a PNG (data URL) of w x h CSS pixels at `scale`. */
function draw(layers, spec, frame, w, h, scale, close = null) {
  const job = queue.then(async () => {
    const V = window.vtk, g = renderer();
    const pw = Math.max(1, Math.round(w * scale)), ph = Math.max(1, Math.round(h * scale));
    g.view.setSize(pw, ph);
    const cam = g.ren.getActiveCamera();
    if (close) placeClose(cam, spec, close); else place(cam, spec, frame, pw / ph, spec.sample);
    // THE ELEMENT EDGES: full strength and a full pixel wide where an element has room on screen, thinner and fainter as
    // they crowd, and none where an element is about a pixel (they would paint over the part's shading, or the quality
    // colours): there the close-up shows the mesh. An element's room: the part's surface seen from one side (a quarter
    // of its area, as for any closed surface) over the elements on that side.
    const meshed = layers.filter((l) => l.edges);
    let fade = 1, room = null;
    if (meshed.length && !close) {
      const dist = Math.hypot(...sub(cam.getPosition(), cam.getFocalPoint()));
      const mmPerPx = 2 * Math.tan((cam.getViewAngle() * Math.PI / 180) / 2) * dist / ph;
      const cells = meshed.reduce((n, l) => n + count(l.polys), 0), area = meshed.reduce((n, l) => n + areaOf(l), 0);
      room = Math.sqrt((area / 4) / (mmPerPx * mmPerPx) / Math.max(1, cells / 2)) / scale;
      fade = Math.min(1, Math.max(0, (room - 1.5) / 6));
    }
    const made = layers.map((l) => actorOf(V, { ...l, width: (l.width || 1) * scale * (l.edges && room !== null ? Math.min(1, room / 5) : 1), size: l.size ? l.size * scale : 0,
      edges: !l.edges || (room !== null && room < CROWDED_PX) || (l.rgb && fade < 0.15) ? null
        : mix(l.colour, l.edges, l.rgb ? fade : 0.4 + 0.6 * fade) }));
    made.forEach((m) => g.ren.addActor(m.actor));
    g.ren.resetCameraClippingRange();
    const shot = g.view.captureNextImage("image/png");
    g.rw.render();
    const url = await shot;
    const camera = { position: cam.getPosition().slice(), focal: cam.getFocalPoint().slice(), up: cam.getViewUp().slice(),
      angle: cam.getViewAngle(), aspect: pw / ph };
    g.ren.removeAllViewProps();
    made.forEach((m) => { try { m.actor.delete(); m.mapper.delete(); m.pd.delete(); } catch (e) { /* gone */ } });
    g.pictures++;
    const spotAt = !close && spec.spot ? placeIn(cam, spec.spot.at, pw / ph) : null;
    return { url, camera, room, spotAt };
  });
  queue = job.catch(() => null);
  return job;
}

function outlineOf(b) {
  const pts = new Float32Array(24);
  for (let k = 0; k < 8; k++) pts.set([b[k & 1 ? 1 : 0], b[k & 2 ? 3 : 2], b[k & 4 ? 5 : 4]], 3 * k);
  const E = [[0, 1], [2, 3], [4, 5], [6, 7], [0, 2], [1, 3], [4, 6], [5, 7], [0, 4], [1, 5], [2, 6], [3, 7]];
  return { pts, lines: new Uint32Array(E.flatMap(([a, c]) => [2, a, c])) };
}

// ------------------------------------------------------------------------------------------------- the light views
/* THE ONE DOOR FOR VIEW KINDS THIS MODULE DOES NOT KNOW (the light views the backend stores per step: a hex or flow
   volume's cut boundary, the layers' outer skin, the far-field outline, a round's own surface/volume/quality): they are
   drawn by js/workspace/pipeline/stage_views_light.js,
     export function lightView(kind, payload, ctx) -> null | {layers, domain?, upAxis?} | {image} (or a Promise of one)
   `payload` is the view's url loaded (JSON; ArrayBuffer for a url ending .bin); ctx = {url, node, graph, colours,
   load(url, "json"|"bin"), skinLayers(skin, colours), surfaceLayers(surf, colours, {quality}), mm(units)}. Layers are in
   millimetres, in this module's layer form (type "surface" | "lines" | "points", pts, polys/lines, part?, colour...).
   No such module, an unknown kind, null or a throw: no picture (the slot stays as it is today). */
let lightModule = null;
function lightViews() {
  if (!lightModule) lightModule = import("./stage_views_light.js").catch(() => null);
  return lightModule;
}
async function lightStage(graph, node, v, opts, C) {
  const mod = await lightViews();
  if (!mod || typeof mod.lightView !== "function") return null;
  const as = /\.bin(\?|$)/.test(v.url) ? "bin" : "json";
  const payload = await load(v.url, as, opts);
  const got = await mod.lightView(v.kind, payload, {
    url: v.url, node, graph, colours: C, load: (u, a) => load(u, a || "json", opts),
    skinLayers: (skin, c) => skinLayers(skin, c || C), surfaceLayers: (surf, c, o) => surfaceLayers(surf, c || C, o || {}), mm,
  });
  if (!got) return null;
  if (got.image) return { view: v.kind, image: got.image };
  if (!Array.isArray(got.layers) || !got.layers.length) return null;
  return { view: v.kind, layers: got.layers, ...(got.domain ? { domain: got.domain } : {}),
    ...(got.upAxis ? { upAxis: got.upAxis } : {}) };
}

// ------------------------------------------------------------------------------------------------------ the pictures
/** Load what one node is pictured by, as a stage (layers still to be cut for a section) or a picture the server drew. */
async function stageOf(graph, node, live, opts, C) {
  const v = viewOf(node, live);
  if (!v) return null;
  if (!VIEW_ORDER.includes(v.kind)) return lightStage(graph, node, v, opts, C);
  if (v.kind === "cad_pictures") {
    const d = await load(v.url, "json", opts);
    const ps = ((d && d.pictures) || []).filter((p) => p && p.url);
    const p = ps.find((x) => /iso/i.test(String(x.facing || x.name || ""))) || ps[0];
    return p ? { view: v.kind, image: p.url } : null;
  }
  if (v.kind === "section") {
    const vol = await load(v.url, "bin", opts);
    return { view: v.kind, vol, layers: [] };
  }
  if (v.kind === "surface_mesh" || v.kind === "quality_colours") {
    const s = surfaceLayers(await load(v.url, "json", opts), C, { quality: v.kind === "quality_colours" });
    return { view: v.kind, layers: s.layers, domain: s.domain, upAxis: s.upAxis, units: (await load(v.url, "json", opts)).mesh_units };
  }
  if (v.kind === "repair_surfaces") {
    const r = await load(v.url, "json", opts);
    const skin = (r && (r.repaired || r.original)) || null;
    return skin ? { view: v.kind, layers: skinLayers(skin, C) } : null;
  }
  if (v.kind === "findings") {
    const su = skinUrl(graph);
    if (!su) return null;                                  // findings with no part under them say nothing on their own
    const [skin, h] = await Promise.all([load(su, "json", opts), load(v.url, "json", opts)]);
    return { view: v.kind, layers: [...skinLayers(skin, C), ...findingsLayers(h, C)] };
  }
  return { view: v.kind, layers: skinLayers(await load(v.url, "json", opts), C) };
}

function partBounds(st) {
  let b = EMPTY();
  if (st.vol) return grow(b, st.vol.pts).map((x, i) => x * ((st.volScale || 1) / (st.vol.scaledBy || 1)));
  st.layers.forEach((l) => { if (l.part || l.type !== "surface") b = grow(b, l.pts); });
  return validBounds(b) ? b : null;
}

function pictureEl(nodeId, view, w, h) {
  const el = document.createElement("div");
  el.className = "sp-pic";
  el.dataset.node = nodeId; el.dataset.view = view;
  el.style.cssText = `position:relative;width:${w}px;height:${h}px;flex:none`;
  return el;
}
function imgEl(cls, src, extra = "") {
  const im = new Image();
  im.className = cls; im.alt = ""; im.draggable = false; im.decoding = "async";
  im.style.cssText = `position:absolute;inset:0;width:100%;height:100%;object-fit:contain;${extra}`;
  im.src = src;
  return im;
}

/* Every picture a call makes: `jobs` [{key, graph, node}] loaded into stages, one camera made from all of
   them, then each drawn. Returns the jobs with {el, bounds, camera} on those that have a picture. */
async function drawAll(jobs, opts) {
  await loadVtk();
  const C = colours();
  await Promise.all(jobs.map(async (j) => {
    try { j.stage = await stageOf(j.graph, j.node, isLive(j.graph), opts, C); } catch (e) {
      console.warn("stage pictures: the view of", j.node && j.node.id, "did not load", e);
      j.stage = null;
    }
  }));
  const drawn = jobs.filter((j) => j.stage && !j.stage.image);
  // a section is in its build's mesh units: the surface payload of the same build says them (a delivered mesh: metres)
  drawn.forEach((j) => {
    if (!j.stage.vol) return;
    const sib = jobs.find((o) => o.graph === j.graph && o.stage && o.stage.units);
    j.stage.volScale = mm(sib ? sib.stage.units : "m");
  });
  // THE ONE CAMERA: from the union of every stage's part (never the far-field box), its direction from the part
  let all = EMPTY(), gather = null, upAxis = null;
  drawn.forEach((j) => { j.bounds = partBounds(j.stage); all = union(all, j.bounds); });
  for (const j of drawn) { if ((gather = areaCentre(j.stage.layers))) break; }
  for (const j of drawn) { if (j.stage.upAxis) { upAxis = j.stage.upAxis; break; } }
  if (!validBounds(all)) return jobs;
  const spec = { ...(opts.camera || cameraFor(all, { gather, upAxis })), sample: sampleOf(drawn.map((j) => j.stage)) };
  // drawn at twice the screen's pixels (smooth edges once shown smaller), never more than ~4 million pixels a picture
  const w = opts.width || W, h = opts.height || H;
  const scale = opts.scale || Math.min(Math.min(2, Math.max(1, window.devicePixelRatio || 1)) * 2, Math.sqrt(4e6 / (w * h)));
  const C2 = C;
  for (const j of jobs) {
    if (!j.stage || j.draw === false) continue;
    const el = pictureEl(j.node.id, j.stage.view, w, h);
    if (j.stage.image) { el.appendChild(imgEl("sp-part", j.stage.image)); j.el = el; j.bounds = null; continue; }
    if (j.stage.vol) { const sl = sectionLayers(j.stage.vol, j.stage.volScale, spec, C2); j.stage.layers = sl.layers; j.cut = sl.cut; }
    const domain = j.stage.domain || (opts.domainBox && validBounds(opts.domainBox) ? opts.domainBox : null);
    if (domain) j.domain = domain.slice();
    if (domain && opts.domainInset) {
      /* THE FAR FIELD, AS AN OUTLINE BESIDE THE PART (the large stack only). The box is many part-lengths wide:
         framed with the part it is a few stray lines off the picture's edge, framed whole the part is a speck. So the
         picture stays the part's, and beside it the box is drawn whole and thin from the build's same direction, the
         part a solid speck where it really sits in it. */
      const o = outlineOf(domain), iw = opts.domainInset.width, ih = opts.domainInset.height;
      const speck = j.stage.layers.filter((l) => l.part).map((l) => ({ ...l, edges: null, rgb: null }));
      const d = await draw([{ type: "lines", pts: o.pts, lines: o.lines, colour: C2.outline, width: 1, opacity: 0.8 },
        ...speck], { ...spec, parallel: true, sample: null }, domain, iw, ih, scale);
      j.inset = d.url;
    }
    // (the large picture alone is framed on what it shows: a mesh cut in half is centred, not left where the whole was)
    let own = spec, frame = all;
    if (opts.frameShown) {
      const seen = shownPoints(j.stage.layers);
      if (validBounds(seen.bounds)) { own = { ...spec, sample: seen.pts }; frame = seen.bounds; }
    }
    const spot = opts.closeUp ? finestSpot(j.stage.layers, spec, opts.closeUp.height) : null;
    const got = await draw(j.stage.layers, { ...own, spot }, frame, w, h, scale);
    if (opts.split && got.room && got.room < READABLE_PX && PLAIN_MESH(j.stage)) {
      // a small picture of a fine mesh: the part on the left, its elements close up on the right
      const cw = Math.round(w * 0.44), near = finestSpot(j.stage.layers, spec, h);
      const part = await draw(j.stage.layers, own, frame, w - cw, h, scale), close = await draw(j.stage.layers, spec, all, cw, h, scale, near);
      el.appendChild(imgEl("sp-part", part.url, `right:auto;width:${w - cw}px`));
      el.appendChild(imgEl("sp-near", close.url, `left:auto;width:${cw}px`));
      el.style.overflow = "hidden";
    } else el.appendChild(imgEl("sp-part", got.url));
    j.el = el; j.camera = got.camera; j.room = got.room;
    if (spot) {
      j.closeUp = (await draw(j.stage.layers, spec, all, opts.closeUp.width, opts.closeUp.height, scale, spot)).url;
      j.spotAt = got.spotAt;
    }
    j.stage.layers = null;                                  // the geometry goes; the image stays
  }
  return jobs;
}

/**
 * THE PICTURES OF A BUILD: Map nodeId -> {el, bounds, view, camera[, domain]} - a picture per node that has a view.
 * `graph`: GET /parts/{sid}/builds/{n}/graph.
 * opts: width, height (CSS px of one picture), scale (drawing px per CSS px), split (a small picture
 * of a fine mesh is the part and a close-up side by side), only (node ids), fetch(url, "json"|"bin")
 * (the payloads; default: the API with the session's headers), closeUp {width, height} (a mesh too fine to read whole
 * also gets `closeUp`, a picture of its finest visible spot).
 */
export async function stagePictures(graph, opts = {}) {
  const out = new Map();
  graph = withDelivered(graph);
  if (!graph || !Array.isArray(graph.nodes)) return out;
  // every stage is loaded even when `only` some are drawn: the camera is the whole build's, whichever is shown
  const only = opts.only ? new Set(opts.only) : null;
  const nodes = graph.nodes.filter((n) => n && n.id);
  const jobs = nodes.map((node) => ({ key: node.id, graph, node, draw: !only || only.has(node.id) }));
  await drawAll(jobs, opts);
  jobs.forEach((j) => {
    if (!j.el) return;
    out.set(j.key, { el: j.el, bounds: j.bounds, view: j.stage.view, camera: j.camera || null,
      ...(j.domain ? { domain: j.domain } : {}), ...(j.cut ? { cut: j.cut } : {}), ...(j.inset ? { inset: j.inset } : {}),
      ...(j.room ? { room: j.room } : {}), ...(j.closeUp ? { closeUp: j.closeUp, spotAt: j.spotAt } : {}) });
  });
  return out;
}

/** the steps a flow build's far-field box belongs with in the large stack */
const FLOW_KINDS = new Set(["far_field", "volume", "layers"]);
/** a box's three sides in words: "2.2 x 1.1 x 1.1 m" (metres from a metre up, else millimetres) */
function boxWords(b) {
  const d = [b[1] - b[0], b[3] - b[2], b[5] - b[4]];
  const m = Math.max(...d) >= 1000;
  const f = (v) => (m ? String(Number((v / 1000).toFixed(v >= 10000 ? 0 : 1))) : String(Math.round(v)));
  return `${d.map(f).join(" \u00d7 ")} ${m ? "m" : "mm"}`;
}
function note(cls, text, pos) {
  const n = document.createElement("div");
  n.className = cls;
  n.textContent = text;
  n.style.cssText = `position:absolute;${pos};font-size:11px;color:var(--text-faint);pointer-events:none;white-space:nowrap`;
  return n;
}

/**
 * THE STAGE STACK for the chosen step, drawn into `host` (the panel that pops out when a step is clicked): every
 * stage of the build small and dim in a row behind, the chosen one brighter among them, and the chosen stage forward
 * and large (the volume mesh cut open for Volume), all through the build's one camera direction.
 * Returns {dispose(), ready} - `ready` resolves once it is drawn ({entries, big} or null when the step has no picture).
 * opts: as stagePictures (width/height are taken from the host).
 */
export function stageStack(graph, nodeId, host, opts = {}) {
  let gone = false;
  graph = withDelivered(graph);
  const wrap = document.createElement("div");
  wrap.className = "sp-stack";
  wrap.dataset.node = nodeId;
  wrap.style.cssText = "position:relative;width:100%;height:100%;overflow:visible";
  host.appendChild(wrap);
  const ready = (async () => {
    await new Promise((r) => requestAnimationFrame(r));
    const W0 = host.clientWidth || 560, H0 = host.clientHeight || 400;
    // the row has a slot per stage that has a picture; nodes without one are not counted (the row stays centred)
    const shown = (graph.nodes || []).filter((n) => viewOf(n, isLive(graph))).length || 1;
    const rowH = Math.round(H0 * 0.3), bigH = Math.round(H0 * 0.72);
    const slotW = Math.min(Math.floor(W0 * 0.96 / shown), Math.round(rowH * 2.05));
    const back = await stagePictures(graph, { ...opts, width: slotW, height: rowH });
    if (gone) return null;
    const row = document.createElement("div");
    row.className = "sp-back";
    row.style.cssText = "position:absolute;left:0;right:0;top:0;display:flex;justify-content:center;gap:0;pointer-events:none";
    back.forEach((e, id) => {
      e.el.style.opacity = id === nodeId ? ".95" : ".5";
      e.el.style.filter = id === nodeId ? "" : "brightness(.62)";
      row.appendChild(e.el);
    });
    wrap.appendChild(row);
    // THE STAGE FORWARD: the chosen step's own picture; a step with none of its own (a flow build's far field, its
    // hex volume and layers keep no picture) shows the part as the nearest step before it left it, and says so
    const ids = (graph.nodes || []).map((n) => n.id);
    const at = ids.indexOf(nodeId);
    const shownId = back.has(nodeId) ? nodeId : ids.slice(0, Math.max(0, at)).reverse().find((id) => back.has(id)) || null;
    const chosen = (graph.nodes || [])[at] || {};
    // a flow build's far field, drawn whole beside the part for the steps it is about
    const ffNode = (graph.nodes || []).find((n) => n.kind === "far_field");
    const boxMm = ffNode && ffNode.detail && Array.isArray(ffNode.detail.box_mm) && ffNode.detail.box_mm.length === 6
      ? ffNode.detail.box_mm : null;
    const domainBox = boxMm ? [boxMm[0], boxMm[3], boxMm[1], boxMm[4], boxMm[2], boxMm[5]] : null;
    const wantsBox = FLOW_KINDS.has(chosen.kind);
    const iw = Math.round(Math.min(W0 * 0.24, 220)), ih = Math.round(iw * 0.62);
    // the inset keeps a column of its own at the right, so it never lies over the part
    const column = Math.max(120, W0 - iw - 16), closeW = Math.round(Math.min(W0 * 0.56, bigH * 1.5));
    const drawBig = (width, more = {}) => stagePictures(graph, { ...opts, only: [shownId], width, height: bigH, domainBox, frameShown: true,
      ...(wantsBox ? { domainInset: { width: iw, height: ih } } : {}), ...more });
    let big = shownId ? await drawBig(wantsBox && domainBox ? column : W0) : new Map();
    // a mesh whose elements are too small to read even this large shares the room with a close-up of them
    const first = big.get(shownId);
    if (!gone && first && first.room && first.room < READABLE_PX) big = await drawBig(W0 - closeW - 12, { closeUp: { width: closeW, height: bigH } });
    if (gone) return null;
    const e = big.get(shownId);
    if (e) {
      e.el.classList.add("sp-big");
      e.el.style.position = "absolute";
      e.el.style.left = "0"; e.el.style.top = `${H0 - bigH}px`;
      e.el.style.filter = "drop-shadow(0 22px 26px rgba(0,0,0,.75))";
      wrap.appendChild(e.el);
      if (shownId !== nodeId) {
        const from = (graph.nodes || []).find((n) => n.id === shownId) || {};
        wrap.appendChild(note("sp-from", `The part as after ${from.label || shownId}`,
          `left:0;top:${H0 - bigH}px`));
      }
      if (e.closeUp) {
        const f = document.createElement("figure");
        f.className = "sp-pic sp-close";
        f.style.cssText = `position:absolute;right:0;top:${H0 - bigH}px;margin:0;width:${closeW}px;height:${bigH}px;overflow:hidden;border-radius:8px;pointer-events:none`;
        f.appendChild(imgEl("sp-close-img", e.closeUp));
        const cap = document.createElement("figcaption");
        cap.textContent = "Close-up";
        cap.style.cssText = "position:absolute;left:10px;top:8px;padding:2px 7px;border-radius:5px;font-size:11px;line-height:1.5;color:var(--text);background:var(--background)";
        f.appendChild(cap);
        wrap.appendChild(f);
        if (e.spotAt) {
          const at = document.createElement("i");            // where on the part the close-up is
          at.className = "sp-spot";
          at.style.cssText = `position:absolute;left:${(e.spotAt[0] * 100).toFixed(2)}%;top:${(e.spotAt[1] * 100).toFixed(2)}%;width:16px;height:16px;margin:-8px 0 0 -8px;border:1.5px solid var(--text-bright);border-radius:4px;box-shadow:0 0 0 1px rgba(0,0,0,.6)`;
          e.el.appendChild(at);
        }
      }
      if (e.inset && e.domain) {
        const box = document.createElement("figure");
        box.className = "sp-domain";
        box.style.cssText = `position:absolute;right:0;bottom:0;margin:0;width:${iw}px;pointer-events:none`;
        box.appendChild(imgEl("sp-domain-img", e.inset, `position:static;display:block;width:${iw}px;height:${ih}px`));
        const cap = document.createElement("figcaption");
        cap.textContent = `Far field \u00b7 ${boxWords(e.domain)}`;
        cap.style.cssText = "font-size:11px;line-height:1.4;color:var(--text-faint);text-align:right;white-space:nowrap";
        box.appendChild(cap);
        wrap.appendChild(box);
      }
    }
    return { entries: back, big: e ? { ...e, shown: shownId } : null };
  })();
  ready.catch((err) => console.warn("stage stack: not drawn", err));
  return {
    ready,
    dispose() { gone = true; wrap.remove(); },
  };
}
