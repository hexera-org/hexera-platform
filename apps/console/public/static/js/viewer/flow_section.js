// Responsibility: THE INSIDE OF A FLOW MESH FOR SECTION (Areen, 22 Dec: a flow mesh looked hollow when cut). The faces
//             between its cells are stored in slabs for each axis (engines/flow_section.py): this fetches the slab the
//             plane is in and the ones next to it, and picks from it the faces that close the cells of the kept side.
// Owns:       what is fetched, when, and how much of it is held; the faces of a cut; the walls in the order planes reach them.
// Boundaries: no drawing (viewer/flow_cut.js) and no address (`ask` is the page's: api/endpoints.js).
// Collaborates with: viewer/flow_cut.js, engines/flow_section.py (the file's form is described there).

/** how much of the inside is held at once, in bytes as unpacked: past it the slabs furthest from the plane go */
const HOLD = 256e6;
/** how many slabs are on their way at once, beside the one the plane is in */
const AT_ONCE = 3;
/** a face's size, and its marks: the cell on its low side, or on its high side, is a boundary layer's */
const CORNERS = 0x3fff, LAYER_LOW = 0x4000, LAYER_HIGH = 0x8000;

/* -------------------------------------------------------------------------------- the file's numbers, put back */
function u16(b, at, n) {
  const o = new Uint16Array(n);
  for (let i = 0, j = at + n; i < n; i++, j++) o[i] = b[at + i] | (b[j] << 8);
  return o;
}
function u32(b, at, n) {
  const o = new Uint32Array(n), b1 = at + n, b2 = b1 + n, b3 = b2 + n;
  for (let i = 0; i < n; i++) o[i] = b[at + i] | (b[b1 + i] << 8) | (b[b2 + i] << 16) | (b[b3 + i] << 24);
  return o;
}

/** A slab's faces: their cells' two keys, whether each is a layer's (`layer`: 1 the low side's, 2 the high side's),
 *  `polys` ([n, i, j, k, ...] a face, each starting at `at`) and `points`. */
export function unpackSlab(buf, [, F, P, V], { origin, step }) {
  const b = new Uint8Array(buf), low = u16(b, 0, F), high = u16(b, 2 * F, F), size = u16(b, 4 * F, F), layer = new Uint8Array(F);
  const under = u32(b, 6 * F, V), steps = u32(b, 6 * F + 4 * V, 3 * P);
  const at = new Uint32Array(F), polys = new Uint32Array(F + V), points = new Float32Array(3 * P);
  for (let f = 0, k = 0, q = 0, next = 0; f < F; f++) {
    const n = size[f] & CORNERS;
    layer[f] = (size[f] & LAYER_LOW ? 1 : 0) | (size[f] & LAYER_HIGH ? 2 : 0);
    at[f] = q; polys[q++] = n;
    for (let c = n; c > 0; c--) { const u = under[k++]; polys[q++] = next - u; if (!u) next++; }
  }
  for (let k = 0, z = 0; k < 3; k++) {
    for (let i = 0, p = 0; i < P; i++, z++) { p += (steps[z] >>> 1) ^ -(steps[z] & 1); points[3 * i + k] = origin[k] + step * p; }
  }
  return { low, high, layer, at, polys, points, faces: F, figures: {}, bytes: 9 * F + 4 * (F + V) + 12 * P };
}

/** A slab's figure: a number for the cell on the low side of every face, then for those on the high side. */
export const unpackFigure = (buf, levels) => Float32Array.from(new Uint8Array(buf), (i) => levels[i]);

/** The faces that a plane at `q` (from the slab's first position) cuts free: cell records, their end, and which they are. */
export function facesAt({ low, high, at, polys, faces }, q, into) {
  const out = into && into.polys.length >= polys.length && into.face.length >= faces ? into
    : { polys: new Uint32Array(polys.length), face: new Uint32Array(faces), n: 0, end: 0 };
  let n = 0, end = 0;
  for (let f = 0; f < faces; f++) {
    if (low[f] > q || q >= high[f]) continue;
    for (let i = at[f], to = i + polys[i]; i <= to; i++) out.polys[end++] = polys[i];
    out.face[n++] = f;
  }
  out.n = n; out.end = end;
  return out;
}

/** The walls in the order a plane moving along one axis reaches them, so that a cut keeps the first so many of them.
 *  `walls`: [{polys, count, keys (one a face)}], their points one set after the other. `flip`: from the other end. */
export function inReach(walls, positions, flip) {
  const total = walls.reduce((s, w) => s + w.count, 0), length = walls.reduce((s, w) => s + w.polys.length, 0);
  const faces = new Uint32Array(positions + 2), room = new Uint32Array(positions + 2);
  const tris = new Uint32Array(positions + 2), lines = new Uint32Array(positions + 2);
  const keyOf = (k) => (flip ? positions - k : k);
  walls.forEach(({ polys, count, keys }) => {
    for (let c = 0, q = 0; c < count; c++) {
      const n = polys[q], k = keyOf(keys[c]) + 1; q += n + 1;
      faces[k]++; room[k] += n + 1; if (n > 2) { tris[k] += 3 * (n - 2); lines[k] += 2 * n; }
    }
  });
  for (let k = 1; k <= positions + 1; k++) { faces[k] += faces[k - 1]; room[k] += room[k - 1]; tris[k] += tris[k - 1]; lines[k] += lines[k - 1]; }
  const next = faces.slice(), to = room.slice();
  const out = new Uint32Array(length), wall = new Uint16Array(total), face = new Uint32Array(total);
  walls.forEach(({ polys, count, keys, first }, w) => {
    for (let c = 0, q = 0; c < count; c++) {
      const n = polys[q++], k = keyOf(keys[c]), i = next[k]++;
      let o = to[k]; to[k] += n + 1;
      wall[i] = w; face[i] = c; out[o++] = n;
      for (let j = 0; j < n; j++) out[o++] = polys[q++] + first;
    }
  });
  /** how much of it a plane at position `p` keeps: faces, and what the graphics card draws for them */
  const kept = (p) => { const k = (flip ? positions - 1 - p : p) + 1; return { faces: faces[k], tris: tris[k], lines: lines[k] }; };
  return { polys: out, wall, face, total, kept };
}

/* ------------------------------------------------------------------------------------------------- what is held */
/** The inside of one mesh. `ask(at, bytes)` gives a piece of the file, `ask()` its head (null: on its way still).
 *  `came(error)` is called when what was asked for is here, or cannot be had. */
export async function openInside(ask, came) {
  const got = await ask();
  if (!got) return null;
  const head = JSON.parse(new TextDecoder().decode(got)), last = head.positions - 1, figures = head.figures.map(([key]) => key);
  let at = head.at + head.skin;
  const axes = head.axes.map(({ lo, hi, slabs }) => ({ lo, hi, slabs, where: slabs.map((s) => {
    const here = [at]; for (let i = 4; i < s.length; i++) here.push(at += s[i]);
    return here;
  }) }));
  const keys = new Uint8Array(await ask(head.at, head.skin)), walls = new Map();
  const S = keys.length / 6;
  head.patches.reduce((from, [name, n]) => {
    walls.set(name, [0, 1, 2].map((k) => { const o = new Uint16Array(n), b = 2 * S * k + from;
      for (let i = 0; i < n; i++) o[i] = keys[b + i] | (keys[b + S + i] << 8);
      return o; }));
    return from + n;
  }, 0);

  const held = new Map(), going = new Map();
  let want = null, holds = 0;
  const id = (k, s) => `${k}.${s}`;
  const slabAt = (k, p) => { const r = axes[k].slabs; let a = 0, b = r.length - 1;
    while (a < b) { const m = (a + b + 1) >> 1; if (r[m][0] <= p) a = m; else b = m - 1; }
    return a; };
  const missing = (k, s, figure) => { const h = held.get(id(k, s)); return !h ? "faces" : figure && !h.figures[figure] ? figure : null; };

  async function fetchPiece(k, s, what) {
    const key = `${id(k, s)}.${what}`, i = what === "faces" ? 0 : 1 + figures.indexOf(what), row = axes[k].slabs[s];
    going.set(key, { k, s });
    let wrong = null;
    try {
      const buf = await ask(axes[k].where[s][i], row[4 + i]);
      if (what === "faces") { const slab = unpackSlab(buf, row, head); slab.first = row[0]; held.set(id(k, s), slab); holds += slab.bytes; }
      else { const h = held.get(id(k, s)); if (h) { h.figures[what] = unpackFigure(buf, head.figures[i - 1][1]); h.bytes += 4 * buf.byteLength; holds += 4 * buf.byteLength; } }
    } catch (e) { wrong = e; }
    going.delete(key);
    if (want && want.k === k && want.s === s) came(wrong);
    if (!wrong) more();
  }
  /* the slab of the plane first, then outward from it, further ahead the way the plane last moved */
  function more() {
    if (!want) return;
    const { k, s, figure, way } = want, n = axes[k].slabs.length;
    for (const [key, slab] of [...held].sort(([a], [b]) => far(b) - far(a))) {
      if (holds <= HOLD || far(key) === 0) break;
      held.delete(key); holds -= slab.bytes;
    }
    for (let d = 0; d < n; d++) for (const t of d ? [s + way * d, s - way * Math.ceil(d / 2)] : [s]) {
      if (d && (going.size >= AT_ONCE || holds > HOLD * 0.8)) return;
      if (t < 0 || t >= n) continue;
      const what = missing(k, t, figure);
      if (what && !going.has(`${id(k, t)}.${what}`)) fetchPiece(k, t, what);
    }
  }
  const far = (key) => { const [k, s] = key.split(".").map(Number); return k === want.k ? Math.abs(s - want.s) : Infinity; };

  return { head, figures, walls, last,
    range: (k) => [axes[k].lo, axes[k].hi],
    /** The slab a plane at position `p` of axis `k` is in, with that `figure` when it is here too; null while it is on
     *  its way. */
    at(k, p, figure) {
      const s = slabAt(k, p), way = want && want.k === k ? Math.sign(s - want.s) || want.way : 1;
      want = { k, s, way, figure: figures.includes(figure) ? figure : null };
      more();
      return held.get(id(k, s)) || null;
    },
    holds: () => ({ slabs: held.size, bytes: holds, going: going.size }) };
}
