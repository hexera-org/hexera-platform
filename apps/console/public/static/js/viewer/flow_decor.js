/* THE ARROW AND THE FAR-FIELD BOX AS LINES IN A VIEW: one drawing for the part's view (viewer/geometry_stage.js) and for the view of a
 * finished mesh (viewer/viewer.js), from the same flow (core/card_flow.js) by the same rule (core/far_field.js). */
import { boxLines, farFieldBox, flowArrow } from "../core/far_field.js";

const LINE = [0.686, 0.682, 0.635];

/** `ren` the view's renderer, `colour` the arrow's [r, g, b], `mm` the millimetres in one unit of the view (a part's: metres). */
export function flowDecor(ren, colour, mm = 1000) {
  let actors = [], now = { arrow: null, far: null };
  function clear() { actors.forEach((a) => ren.removeActor(a)); actors = []; now = { arrow: null, far: null }; }
  function line({ pts, lines }, col, width) {
    const pd = vtk.Common.DataModel.vtkPolyData.newInstance();
    pd.getPoints().setData(Float32Array.from(pts), 3); pd.getLines().setData(Uint32Array.from(lines));
    const mp = vtk.Rendering.Core.vtkMapper.newInstance(); mp.setInputData(pd);
    const ac = vtk.Rendering.Core.vtkActor.newInstance(); ac.setMapper(mp); ac.setPickable(false);
    const pp = ac.getProperty(); pp.setColor(...col); pp.setLineWidth(width); pp.setLighting(false);
    ren.addActor(ac); actors.push(ac);
  }
  /** Draw `flow` round `bounds` (the part's), anew. `wide`: the box is what the view shows, so the arrow is sized to it.
   *  Answers {arrow, far}: what was drawn, null for what is not set yet; far as [x0, x1, y0, y1, z0, z1]. */
  function draw(bounds, flow, wide = false) {
    clear();
    if (!flow || !flow.axis) return now;
    const box = farFieldBox(bounds, flow, mm), k = "xyz".indexOf(flow.axis[1]);
    const room = !box || !wide ? 0 : flow.axis[0] === "-" ? box.hi[k] - bounds[2 * k + 1] : bounds[2 * k] - box.lo[k];
    now.arrow = flowArrow(bounds, flow.axis, room, flow.up);
    line(now.arrow, colour, 3);
    if (box) {
      const L = boxLines(box);
      line(L, LINE, 1.5);
      if (L.floor) line(L.floor, LINE, 1);
      now.far = [box.lo[0], box.hi[0], box.lo[1], box.hi[1], box.lo[2], box.hi[2]];
    }
    return now;
  }
  return { draw, clear, now: () => now };
}
