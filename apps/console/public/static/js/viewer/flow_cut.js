// Responsibility: DRAW THE CUT THROUGH A FLOW MESH: the kept side's cells whole, with the faces that close them in the
//             plane, and the walls they stand on. The walls keep their parts' colours, the fluid's cells have one of their
//             own and the boundary layers another, or all have those of the measure shown.
// Owns:       the two surfaces it is drawn with, and when each is made again: the cut at every place of the plane, the
//             walls only for another axis, side, choice of parts or colours (a plane that moves keeps more or fewer of them).
// Boundaries: what is fetched and which faces a cut has are viewer/flow_section.js's; the measure's colours are the viewer's.
// Collaborates with: viewer/viewer.js (Section), viewer/flow_section.js, viewer/edge_strength.js (through `surface`).
import { facesAt, inReach } from "./flow_section.js";

/** `surface()`: an empty surface of the viewer's {ac, pd, mapper, laid(points, polys, end)}; `entries`: the drawn patches. */
export function flowCut({ vtk, inside, entries, surface }) {
  const known = entries.filter((en) => (inside.walls.get(en.patch) || [[]])[0].length === en.nCells && en.nCells);
  const points = new Float32Array(known.reduce((s, en) => s + en.pts.length, 0));
  const first = new Map();
  known.reduce((at, en) => { points.set(en.pts, at); first.set(en, at / 3); return at + en.pts.length; }, 0);
  const cut = surface(), wall = surface();
  cut.ac.getProperty().setSpecular(0);                       // (a flat face seen square on would be one white highlight)
  wall.pd.getPoints().setData(points, 3);
  // the walls are given to the graphics card once, in the order the plane reaches them: a draw takes the first so many
  let drawn = { tris: 0, lines: 0 };
  const { OpenGL, ShadersCallbacks } = wall.mapper.getViewSpecificProperties();
  wall.mapper.setViewSpecificProperties({ OpenGL, ShadersCallbacks: [...ShadersCallbacks, { userData: null, callback: (_u, bo, _r, actor) => {
    const own = bo.getOpenGLMode(actor.getProperty().getRepresentation()), lines = own === 1;
    bo.getCABO().setElementCount(Math.max(lines ? 2 : 3, lines ? drawn.lines : drawn.tris));
  } }] });
  let order = null, made = "", ramp = null, slab = null, buf = null;

  const paint = (pd, rgb) => pd.getCellData().setScalars(vtk.Common.Core.vtkDataArray.newInstance({ name: "section", values: rgb, numberOfComponents: 3 }));
  const bytes = (c) => c.map((x) => x * 255);

  /** The patches it cannot keep whole cells of (their faces are not the stored mesh's): the viewer clips those. */
  const others = entries.filter((en) => !known.includes(en));

  /** Draw the plane at `f` (0 to 1) along axis `k`. `shown(patch)`: whether the part is; `heat`: the measure's colours
   *  {key, ramp, color(value, rgb, at), of(entry)} or null; `cells`, `layers`: the colours of a cut face. Null while its
   *  cells are on their way: what was drawn stays. */
  function draw({ k, f, flip, shown, heat, cells, layers, edges }) {
    const t0 = performance.now(), p = Math.round(f * inside.last), here = inside.at(k, p, heat && heat.key);
    if (!here) return null;
    // the cut
    const sizes = heat && heat.key === "size", figure = heat && (here.figures[heat.key] || null);
    buf = facesAt(here, p - here.first, buf);
    if (slab !== here) { cut.pd.getPoints().setData(here.points, 3); slab = here; }
    cut.pd.getPolys().setData(buf.polys.subarray(0, buf.end));
    cut.laid(here.points, buf.polys, buf.end);
    const rgb = new Uint8Array(Math.max(3, 3 * buf.n)), side = flip ? here.faces : 0;
    const of = [bytes(cells), bytes(layers)], mark = flip ? 2 : 1;
    for (let i = 0; i < buf.n; i++) {
      if (figure) heat.color(figure[side + buf.face[i]], rgb, 3 * i);
      else if (sizes) heat.color(heat.size(here.points, here.polys, here.at[buf.face[i]]), rgb, 3 * i);
      else { const c = of[here.layer[buf.face[i]] & mark ? 1 : 0]; rgb[3 * i] = c[0]; rgb[3 * i + 1] = c[1]; rgb[3 * i + 2] = c[2]; }
    }
    paint(cut.pd, rgb); cut.pd.modified();
    // the walls
    const on = known.filter((en) => shown(en.patch));
    const now = JSON.stringify([k, flip, on.map((en) => [en.patch, heat ? 0 : en.actor.getProperty().getColor()])]);
    if (now !== made || ramp !== (heat && heat.ramp)) {
      made = now; ramp = heat && heat.ramp;
      order = inReach(on.map((en) => ({ polys: en.polys, count: en.nCells, keys: inside.walls.get(en.patch)[k], first: first.get(en) })),
        inside.head.positions, flip);
      const values = on.map((en) => (heat ? heat.of(en) : null)), own = on.map((en) => bytes(en.actor.getProperty().getColor()));
      const all = new Uint8Array(Math.max(3, 3 * order.total));
      for (let i = 0; i < order.total; i++) {
        const w = order.wall[i], v = values[w];
        if (v) heat.skin(v[order.face[i]], all, 3 * i);
        else { const o = own[w]; all[3 * i] = o[0]; all[3 * i + 1] = o[1]; all[3 * i + 2] = o[2]; }
      }
      wall.pd.getPolys().setData(order.polys);
      wall.laid(points, order.polys, order.polys.length);
      paint(wall.pd, all); wall.pd.modified();
    }
    drawn = order.kept(p);
    wall.ac.setVisibility(drawn.faces > 0);
    [cut, wall].forEach((a) => a.ac.getProperty().setEdgeVisibility(a === cut || edges));
    return { cutFaces: buf.n, wallFaces: drawn.faces, coloured: !heat || !!figure || sizes || !inside.figures.includes(heat.key),
      ms: performance.now() - t0 };
  }
  /** What is drawn now, for a click on it: [surface, how many of its faces, whether they are inside the mesh]. */
  const seen = () => [[cut.pd, buf ? buf.n : 0, true], [wall.pd, drawn.faces || 0, false]];
  return { draw, others, seen, actors: [cut.ac, wall.ac] };
}
