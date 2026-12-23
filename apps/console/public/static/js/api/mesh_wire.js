// Responsibility: Read a mesh as it travels (render/mesh_wire.py on the server) while it comes in: the payload with the
// arrays its first picture needs as soon as those are here, and the rest set into the same payload as they follow.
// Owns: the form's reading and putting each arrangement of numbers back to the bytes the server stored.
// Boundaries: pure over a stream of bytes: no DOM, no vtk, no request. An array arrives as a Uint8Array where the JSON
// form of the payload has base64 text; viewer/scene/vtk_load.js's b64f32 / b64u32 / b64u8 read either.

export const MESH_TYPE = "application/x-hexera-mesh";

/* what is still on its way, by payload */
const COMING = new WeakMap();
/** A promise of everything `body` still waits for (it fails as the load does), or null when all of it is here. */
export const arriving = (body) => (body && typeof body === "object" && COMING.get(body)) || null;

/** A stream (or an ArrayBuffer) read by the byte count. `wrong(e)`: what a read that fails throws. */
export function source(from, wrong = (e) => e) {
  const r = (from instanceof ArrayBuffer ? new Response(from).body : from).getReader();
  let buf = new Uint8Array(0), at = 0;
  async function more() {
    let got;
    try { got = await r.read(); } catch (e) { throw wrong(e); }
    const { done, value } = got;
    if (done) return false;
    buf = value; at = 0;
    return true;
  }
  return {
    /** the next `n` bytes, in an array of their own */
    async take(n, seen) {
      let out;
      try { out = new Uint8Array(n); } catch (e) { throw wrong(e); }
      for (let k = 0; k < n;) {
        if (at === buf.length) { if (!(await more())) throw wrong(new TypeError("the mesh ended early")); continue; }
        const m = Math.min(buf.length - at, n - k);
        out.set(buf.subarray(at, at + m), k);
        at += m; k += m;
        if (seen) seen(m);
      }
      return out;
    },
    /** everything left, after `start` */
    async rest(start) {
      const got = [start];
      do { if (at < buf.length) got.push(buf.subarray(at)); } while (await more());
      return new Response(new Blob(got)).arrayBuffer();
    },
  };
}

/* ------------------------------------------------------------------------------- the arrangements, put back */
function whole(b, from, n) {                       // each number's four bytes, apart -> together
  const o = new Uint32Array(n), b1 = from + n, b2 = b1 + n, b3 = b2 + n;
  for (let i = 0; i < n; i++) o[i] = b[from + i] | (b[b1 + i] << 8) | (b[b2 + i] << 16) | (b[b3 + i] << 24);
  return o;
}
const bytes = (a) => new Uint8Array(a.buffer);
const PUT_BACK = {
  raw: (b) => b,
  planes: (b) => bytes(whole(b, 0, b.length >> 2)),
  xyz(b) {                                         // steps from the point before, x then y then z
    const u = whole(b, 0, b.length >> 2), n = u.length / 3, o = new Uint32Array(u.length);
    for (let k = 0; k < 3; k++) {
      let p = 0;
      for (let i = 0, z = k * n, at = k; i < n; i++, z++, at += 3) { p = (p + ((u[z] >>> 1) ^ -(u[z] & 1))) | 0; o[at] = p; }
    }
    return bytes(o);
  },
  polys(b) {                                       // sizes, then how far each corner is under the next point not met yet
    const F = new DataView(b.buffer, b.byteOffset).getUint32(0, true);
    const size = whole(b, 4, F), under = whole(b, 4 + 4 * F, (b.length - 4) / 4 - F), o = new Uint32Array(F + under.length);
    let at = 0, k = 0, next = 0;
    for (let f = 0; f < F; f++) {
      const n = size[f];
      o[at++] = n;
      for (let j = 0; j < n; j++) { const v = (next - under[k++]) | 0; o[at++] = v; if (v >= next) next = v + 1; }
    }
    return bytes(o);
  },
  tets(b) {                                        // first corners from the element before, the others from corner to corner
    const u = whole(b, 0, b.length >> 2), n = u.length / 4, o = new Uint32Array(u.length);
    let a = 0;
    for (let i = 0, at = 0; i < n; i++) {
      let v = a = (a + ((u[i] >>> 1) ^ -(u[i] & 1))) | 0;
      o[at++] = v;
      for (let k = 1; k < 4; k++) { const z = u[k * n + i]; v = (v + ((z >>> 1) ^ -(z & 1))) | 0; o[at++] = v; }
    }
    return bytes(o);
  },
};

function put(body, at, value) {
  let o = body;
  for (let i = 0; i < at.length - 1; i++) o = o[at[i]];
  o[at[at.length - 1]] = value;
}

/** THE PAYLOAD, once what its first picture needs is here; `arriving(payload)` is the rest. `src`: source(stream);
 *  `share(f, here)`: told how much has come (0 to 1), of the first picture and then (`here`) of the rest; `start`: its
 *  first bytes when the caller has read them. */
export async function readMesh(src, share, start) {
  const s = start || await src.take(8);
  if (String.fromCharCode(...s.subarray(0, 4)) !== "HXMW") throw new Error("not a mesh");
  const head = JSON.parse(new TextDecoder().decode(await src.take(new DataView(s.buffer).getUint32(4, true))));
  const body = head.body, parts = head.parts || [], cut = Math.min(head.first == null ? parts.length : head.first, parts.length);
  async function take(list, here) {
    const all = list.reduce((n, p) => n + p.bytes, 0);
    let got = 0;
    for (const p of list) {
      const b = await src.take(p.bytes, (n) => { got += n; if (share) share(got / all, here); });
      put(body, p.at, PUT_BACK[p.code](b));
    }
  }
  await take(parts.slice(0, cut), false);
  if (cut < parts.length) {
    const rest = take(parts.slice(cut), true).then(() => { COMING.delete(body); });
    rest.catch(() => {});                          // (said by whoever waits for it)
    COMING.set(body, rest);
  }
  return body;
}
