/* THE INSIDE OF AN FEA SOLID FOR SECTION (Areen, 15 Dec). The cut through a solid used to clip the surface triangles
   only, so it looked hollow. Now the tetrahedra come too (engines/fea_section.py packs them, read once the first time
   Section is turned on), and the cut keeps WHOLE elements on the kept side of the plane, as ANSA and Abaqus do: the faces
   where kept elements meet cut-away ones fill the plane with real element shapes, so the elements across a wall can be
   counted by eye, and "Colour by" colours them too.
   The work per plane position is one pass over the elements (their centres are found once): a 405,213-element part
   is a few milliseconds. Pure functions here; viewer.js draws what they return. */

import { arriving, readMesh } from "../api/mesh_wire.js";
import { b64f32, b64u32 } from "./scene/vtk_load.js";

/** a tetrahedron's faces, face f opposite corner f (engines/fea_section.FACES) */
export const FACES = [[1, 2, 3], [0, 3, 2], [0, 1, 3], [0, 2, 1]];

/** The section file (gunzipped by the browser) read as it comes in (`src`: api/mesh_wire.js's source): the elements,
 *  what lies across each of their faces and their centres, as soon as they are here. `more` is a promise of their
 *  figures (`values`), null when those are here too. `share(f)`: how much of the elements has come. */
export async function readSection(src, share) {
  const start = await src.take(8);
  if (String.fromCharCode(...start.subarray(0, 4)) === "HXSV") return firstForm(await src.rest(start));
  const b = await readMesh(src, share && ((f, here) => { if (!here) share(f); }), start);
  const P = b.n_points | 0, T = b.n_tets | 0, pts = b64f32(b.points), tets = b64u32(b.tets), values = {};
  const skin = new Int32Array(b.skin.buffer);
  const keep = () => Object.entries(b.values).forEach(([k, v]) => { if (v) values[k] = b64f32(v); });
  const rest = arriving(b);
  const more = rest && rest.then(keep);
  if (more) more.catch(() => {}); else keep();                 // (said by whoever waits for it)
  return { head: b, pts, tets, nbr: across(tets, T, P, skin), values, more, cen: centres(pts, tets, T),
    patches: b.patches || [], nTets: T, nPoints: P, nSkinMax: skin.length };
}

function centres(pts, tets, T) {
  const cen = new Float32Array(T * 3);
  for (let t = 0; t < T; t++) {
    const a = tets[4 * t] * 3, b = tets[4 * t + 1] * 3, c = tets[4 * t + 2] * 3, d = tets[4 * t + 3] * 3;
    for (let k = 0; k < 3; k++) cen[3 * t + k] = (pts[a + k] + pts[b + k] + pts[c + k] + pts[d + k]) / 4;
  }
  return cen;
}

/** The element across each face (4 per element), or for a face on the skin -2 - k: its drawn patch k (-1: none), from
 *  `skin`, those faces' patches in order. Each face waits in a short chain (kept in the answer's own place) until the
 *  other element that has it comes by. A chain is found near the face's lowest corner, so with the elements in the
 *  file's order the work stays in the processor's cache: 1.5 M elements in 0.3 s. */
export function across(tets, T, P, skin) {
  const nbr = new Int32Array(4 * T);
  let H = 1024;
  while (H < 8 * P) H *= 2;
  const mask = H - 1, head = new Int32Array(H).fill(-1);
  for (let t = 0, i = 0; t < T; t++) {
    const a = tets[i], b = tets[i + 1], c = tets[i + 2], d = tets[i + 3];
    for (let f = 0; f < 4; f++, i++) {
      const p = f === 0 ? d : a, q = f === 1 ? d : b, r = f === 2 ? d : c;       // the face's corners: all but corner f
      const sum = p + q + r, lo = Math.min(p, q, r), hi = Math.max(p, q, r);
      const slot = (lo * 8 + ((sum - 3 * lo + 4 * (hi - lo)) & 1023)) & mask;
      let j = head[slot], was = -1;
      while (j >= 0) {
        const o = j & ~3, g = j & 3, D = tets[o + 3];
        const x = g === 0 ? D : tets[o], y = g === 1 ? D : tets[o + 1], z = g === 2 ? D : tets[o + 2];
        if (x + y + z === sum && (x === lo || y === lo || z === lo) && (x === hi || y === hi || z === hi)) break;
        was = j; j = nbr[j];
      }
      if (j < 0) { nbr[i] = head[slot]; head[slot] = i; continue; }
      if (was < 0) head[slot] = nbr[j]; else nbr[was] = nbr[j];
      nbr[j] = t; nbr[i] = j >> 2;
    }
  }
  // the faces still waiting are the skin
  for (let s = 0; s < H; s++) for (let j = head[s]; j >= 0;) { const n = nbr[j]; nbr[j] = -1; j = n; }
  for (let i = 0, k = 0; i < nbr.length; i++) if (nbr[i] === -1) { const on = skin[k++]; nbr[i] = on >= 0 ? -2 - on : -1; }
  return nbr;
}

/* a file stored before 22 Dec: every array as it is, the neighbours among them */
function firstForm(buf) {
  const dv = new DataView(buf);
  const hl = dv.getUint32(4, true);
  const head = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 8, hl)));
  let at = 8 + hl;
  const P = head.n_points | 0, T = head.n_tets | 0;
  const take = (Ctor, n) => { const a = new Ctor(buf, at, n); at += n * Ctor.BYTES_PER_ELEMENT; return a; };
  const pts = take(Float32Array, P * 3), tets = take(Uint32Array, T * 4), nbr = take(Int32Array, T * 4);
  const values = {};
  (head.metrics || []).forEach((k) => { values[k] = take(Float32Array, T); });
  let skin = 0;
  for (let i = 0; i < nbr.length; i++) if (nbr[i] < 0) skin++;
  return { head, pts, tets, nbr, values, more: null, cen: centres(pts, tets, T), patches: head.patches || [],
    nTets: T, nPoints: P, nSkinMax: skin };
}

/** THE CUT at `at` along axis k (0, 1, 2): every element whose centre is on the kept side (at or below `at`; above it
 *  with `flip`) is kept whole. Returns the faces to draw, three point indices each, with the element behind each face:
 *  `skin` (on the part's surface, with its patch: -1 for none) and `cut` (shared with a cut-away element - the plane's
 *  own face). `skinShown(patch)`: false leaves a hidden part's faces out. Reuses `into`'s buffers when given. */
export function crinkle(vol, k, at, flip, skinShown, into) {
  const { tets, nbr, cen, nTets: T } = vol;
  // the skin can be no bigger than the part's whole surface; the plane's faces grow as they come (a few per element
  // across the cut), so a two-million-element part never holds four faces an element in memory
  const out = into || {
    skinTri: new Uint32Array(vol.nSkinMax * 3), skinTet: new Uint32Array(vol.nSkinMax),
    skinPatch: new Int32Array(vol.nSkinMax), cutTri: new Uint32Array(3 * 4096), cutTet: new Uint32Array(4096),
  };
  const kept = (t) => (flip ? cen[3 * t + k] > at : cen[3 * t + k] <= at);
  let ns = 0, nc = 0;
  for (let t = 0; t < T; t++) {
    if (!kept(t)) continue;
    for (let f = 0; f < 4; f++) {
      const o = nbr[4 * t + f];
      if (o >= 0) {
        if (kept(o)) continue;                 // between two kept elements: inside, not drawn
        if (nc === out.cutTet.length) {        // more of the plane than held: twice the room
          const tri = new Uint32Array(out.cutTri.length * 2); tri.set(out.cutTri); out.cutTri = tri;
          const tt = new Uint32Array(out.cutTet.length * 2); tt.set(out.cutTet); out.cutTet = tt;
        }
        const F = FACES[f];
        out.cutTri[3 * nc] = tets[4 * t + F[0]]; out.cutTri[3 * nc + 1] = tets[4 * t + F[1]];
        out.cutTri[3 * nc + 2] = tets[4 * t + F[2]]; out.cutTet[nc++] = t;
      } else {
        const patch = o <= -2 ? -2 - o : -1;
        if (skinShown && !skinShown(patch)) continue;
        const F = FACES[f];
        out.skinTri[3 * ns] = tets[4 * t + F[0]]; out.skinTri[3 * ns + 1] = tets[4 * t + F[1]];
        out.skinTri[3 * ns + 2] = tets[4 * t + F[2]]; out.skinTet[ns] = t; out.skinPatch[ns++] = patch;
      }
    }
  }
  out.nSkin = ns; out.nCut = nc;
  return out;
}

/** vtk's cell array for n triangles of `tri` ([3, a, b, c] each), into `buf` when it is big enough */
export function polysOf(tri, n, buf) {
  const a = buf && buf.length >= n * 4 ? buf : new Uint32Array(Math.max(4, n * 4));
  for (let i = 0; i < n; i++) {
    a[4 * i] = 3; a[4 * i + 1] = tri[3 * i]; a[4 * i + 2] = tri[3 * i + 1]; a[4 * i + 3] = tri[3 * i + 2];
  }
  return a;
}
