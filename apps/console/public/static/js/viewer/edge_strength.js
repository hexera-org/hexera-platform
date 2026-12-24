// Responsibility: HOW STRONG A MESH'S LINES ARE DRAWN: at full strength while its cells are large enough on the screen to
//             be seen one by one, and lighter as they get smaller than a few pixels, so a dense mesh seen whole reads as
//             the part in its colour, not as a black shape. Every line is still drawn; zooming in brings it back.
// Owns:       how much line each cell of a surface carries (lay), and the drawing of it (strongWhereSeen).
// Boundaries: the lines' colour and whether they are shown stay the viewer's; no number of the mesh is read or changed.
// Collaborates with: viewer/viewer.js (every surface it draws, and the section's).

/** The part of a surface its lines may cover at full strength. Past it they are lightened by as much as they cover more,
 *  so the whole keeps one tone: triangles of about 7 pixels, squares of about 4. */
export const FULL_UP_TO = 0.5;
/** (a face seen from its side is not lightened without end) */
const LEAST_FACING = 0.12;
const WIDE = 2048;
/** Every line at full strength, to compare with. */
export const all = { full: false };

/** What a surface's lines need to know of its cells, 4 bytes a cell: the way it faces (3) and how much line there is on a
 *  unit of its area (1, on a log scale from `from` over `span`; 0: a cell without area). vtk draws the lines of the cells
 *  one after the other, two ends a line, so a line's end finds its cell by its own number: `each` ends share one entry -
 *  all of a cell's, or one line's when the cells have different numbers of sides (4 bytes a line then).
 *  `polys`: [n, i, j, k, ...] a cell, the first `end` numbers of it. */
export function lay(points, polys, end = polys.length) {
  let ends = 0, sides = 0;
  const endsOf = (k) => (k > 2 ? 2 * k : 0);
  for (let q = 0; q < end; q += polys[q] + 1) { ends += endsOf(polys[q]); sides = !sides || sides === polys[q] ? polys[q] : -1; }
  const each = sides > 2 ? 2 * sides : 2, n = Math.ceil(ends / each), high = Math.max(1, Math.ceil(n / WIDE));
  const out = new Uint8Array(4 * WIDE * high), much = new Float32Array(n);
  let from = Infinity, to = -Infinity;
  for (let q = 0, at = 0; q < end; at += endsOf(polys[q]), q += polys[q] + 1) {
    const k = polys[q], first = Math.ceil(at / each), last = at + endsOf(k);
    if (first * each >= last) continue;
    const a = 3 * polys[q + 1];
    let X = 0, Y = 0, Z = 0, L = 0;
    for (let c = 1; c <= k; c++) {
      const i = 3 * polys[q + c], j = 3 * polys[q + (c === k ? 1 : c + 1)];
      const ux = points[i] - points[a], uy = points[i + 1] - points[a + 1], uz = points[i + 2] - points[a + 2];
      const vx = points[j] - points[a], vy = points[j + 1] - points[a + 1], vz = points[j + 2] - points[a + 2];
      X += uy * vz - uz * vy; Y += uz * vx - ux * vz; Z += ux * vy - uy * vx;
      L += Math.hypot(vx - ux, vy - uy, vz - uz);
    }
    const A = Math.hypot(X, Y, Z);                           // twice its area, as L is twice its share of the lines
    if (!(A > 0 && L > 0)) continue;
    const m = Math.log2(L / A); from = Math.min(from, m); to = Math.max(to, m);
    for (let b = first; b * each < last; b++) {
      much[b] = m; out[4 * b + 3] = 1;
      out[4 * b] = 127.5 * (1 + X / A) + 0.5; out[4 * b + 1] = 127.5 * (1 + Y / A) + 0.5; out[4 * b + 2] = 127.5 * (1 + Z / A) + 0.5;
    }
  }
  const span = to > from ? to - from : 1;
  for (let b = 0; b < n; b++) if (out[4 * b + 3]) out[4 * b + 3] = 1.5 + 254 * (much[b] - from) / span;
  return { bytes: out, high, each, from: from - span / 254, span: span * 255 / 254 };
}

const SHADERS = [
  ["Vertex", "//VTK::PositionVC::Dec", `uniform highp sampler2D edgeLay; uniform vec3 edgeAt; uniform float edgePx; uniform vec3 edgeLook;
varying float edgeCover;`],
  ["Vertex", "//VTK::PositionVC::Impl", `edgeCover = 0.0;
  if (edgePx > 0.0) {
    int b = gl_VertexID / int(edgeAt.x); vec4 cell = texelFetch(edgeLay, ivec2(b % ${WIDE}, b / ${WIDE}), 0), at = MCPCMatrix * vertexMC;
    if (cell.a > 0.0) edgeCover = exp2(edgeAt.y + edgeAt.z * cell.a) * at.w / edgePx
      / max(abs(dot(normalize(cell.rgb * 2.0 - 1.0), edgeLook)), ${LEAST_FACING});
  }`],
  ["Fragment", "//VTK::PositionVC::Dec", "varying float edgeCover;"],
  // (a line between two cells is drawn once by each: half of the way each time)
  ["Fragment", "//VTK::Color::Impl", `if (edgeCover > ${FULL_UP_TO}) opacity *= 1.0 - sqrt(1.0 - ${FULL_UP_TO} / edgeCover);`],
].map(([shaderType, originalValue, more]) => ({ shaderType, originalValue, replaceFirst: true,
  replacementValue: `${originalValue}\n${more}\n`, replaceAll: false }));

/** Draw this surface's lines so. `view`: vtk's window on the canvas. Returns what to call with its cells, and again when
 *  they change. */
export function strongWhereSeen(mapper, view) {
  let laid = null, table = null;
  // at every draw, also one without lines: a picture vtk is drawing into (a click's) must never be the one bound here
  const bind = (gl, unit) => {
    gl.activeTexture(gl.TEXTURE0 + unit);
    gl.bindTexture(gl.TEXTURE_2D, table);
    if (!laid || !laid.bytes) return;
    if (!table) {
      gl.bindTexture(gl.TEXTURE_2D, table = gl.createTexture());
      for (const [k, v] of [["MIN_FILTER", "NEAREST"], ["MAG_FILTER", "NEAREST"], ["WRAP_S", "CLAMP_TO_EDGE"], ["WRAP_T", "CLAMP_TO_EDGE"]])
        gl.texParameteri(gl.TEXTURE_2D, gl[`TEXTURE_${k}`], gl[v]);
    }
    gl.pixelStorei(gl.UNPACK_FLIP_Y_WEBGL, false); gl.pixelStorei(gl.UNPACK_PREMULTIPLY_ALPHA_WEBGL, false); gl.pixelStorei(gl.UNPACK_ALIGNMENT, 4);
    gl.texImage2D(gl.TEXTURE_2D, 0, gl.RGBA8, WIDE, laid.high, 0, gl.RGBA, gl.UNSIGNED_BYTE, laid.bytes);
    laid.bytes = null;                                       // (the graphics card has it now)
  };
  mapper.setViewSpecificProperties({ OpenGL: { ShaderReplacements: SHADERS }, ShadersCallbacks: [{ userData: null,
    callback: (_u, bo, ren, actor) => {
      const pr = bo.getProgram(); if (!pr.isUniformUsed("edgePx")) return;
      const gl = view.get3DContext(), unit = gl.getParameter(gl.MAX_VERTEX_TEXTURE_IMAGE_UNITS) - 1;   // (vtk takes them from the first on)
      const lines = laid && !all.full && bo.getOpenGLMode(actor.getProperty().getRepresentation()) === gl.LINES;
      const cam = ren.getActiveCamera(), h = view.getSize()[1] / 2;
      // how many pixels a unit of length has, one unit away (seen in parallel: at any distance)
      const px = cam.getParallelProjection() ? h / cam.getParallelScale() : h / Math.tan(cam.getViewAngle() * Math.PI / 360);
      pr.setUniformf("edgePx", lines ? px : 0);
      if (pr.isUniformUsed("edgeLay")) pr.setUniformi("edgeLay", unit);
      const was = gl.getParameter(gl.ACTIVE_TEXTURE);
      bind(gl, unit);
      gl.activeTexture(was);                                 // (vtk binds the next of its own where it left off)
      if (!lines) return;
      if (pr.isUniformUsed("edgeAt")) pr.setUniform3f("edgeAt", laid.each, laid.from, laid.span);
      if (pr.isUniformUsed("edgeLook")) pr.setUniform3fArray("edgeLook", cam.getDirectionOfProjection());
    } }] });
  return (points, polys, end) => { laid = lay(points, polys, end); };
}
