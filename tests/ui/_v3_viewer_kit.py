# Responsibility: What the v3 Viewer's UI tests share: a real FEA payload (an L-bracket with two thin ribs, meshed in
#                 tetrahedra by gmsh and coloured by the worker's own engines/fea_view_quality.solid_fields), the
#                 build's quality route answered by render/quality_metrics (available / field) over that payload, and
#                 the page script that opens the shipped viewer as a workspace build (sid + build) with only the network
#                 stood in for.
# Boundaries: holds no test. Every number the page shows comes from the backend's own functions over the mesh.
from __future__ import annotations

import json
from functools import lru_cache

import numpy as np

SID = "s-v3view"
BUILD = 3


def _bracket_mesh(size_mm: float) -> tuple[np.ndarray, np.ndarray, list]:
    """Points (metres), tetrahedra (point indices) and the drawn surface [(name, triangles)] of a bracket: a base
    plate with two bolt holes, a back wall with a hole, and two thin ribs (2 mm) that the mesher has to squeeze."""
    import gmsh
    gmsh.initialize(interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("bracket")
        occ = gmsh.model.occ
        base = occ.addBox(0, 0, 0, 120, 70, 8)
        wall = occ.addBox(0, 62, 0, 120, 8, 60)
        rib1 = occ.addBox(34, 8, 8, 2, 54, 40)
        rib2 = occ.addBox(84, 8, 8, 2, 54, 40)
        holes = [occ.addCylinder(20, 30, -1, 0, 0, 10, 6), occ.addCylinder(100, 30, -1, 0, 0, 10, 6),
                 occ.addCylinder(60, 60, 38, 0, 12, 0, 9)]
        body, _ = occ.fuse([(3, base)], [(3, wall), (3, rib1), (3, rib2)])
        occ.cut(body, [(3, h) for h in holes])
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", size_mm)
        gmsh.option.setNumber("Mesh.MeshSizeMin", size_mm / 4)
        gmsh.model.mesh.generate(3)
        tags, coords, _ = gmsh.model.mesh.getNodes()
        order = np.argsort(tags)
        stags = tags[order]
        P = coords.reshape(-1, 3)[order] / 1000.0
        ix = lambda nodes: np.searchsorted(stags, nodes)          # noqa: E731
        T = []
        for et, _t, nodes in zip(*gmsh.model.mesh.getElements(3)):
            if et == 4:
                T.append(ix(nodes).reshape(-1, 4))
        T = np.concatenate(T)
        patches = []
        for _dim, tag in gmsh.model.getEntities(2):
            for et, _t, nodes in zip(*gmsh.model.mesh.getElements(2, tag)):
                if et == 2:
                    patches.append((f"face_{tag}", ix(nodes).reshape(-1, 3).tolist()))
        return P, T, patches
    finally:
        gmsh.finalize()


@lru_cache(maxsize=4)
def bracket_payload(size_mm: float = 6.0, ar_limit: float | None = None) -> str:
    """The bracket's /surface payload as JSON (cached: gmsh runs once per size). `ar_limit`: the user typed an aspect
    ratio limit ("aspect ratio under 3"): the requirement report's row is made the way engines/fea_requirements makes
    it, and the map's aspect ratio then reads that limit (fea_view_quality._solid_specs) - a measure where higher is
    worse with real elements past it on the surface."""
    import sys
    from pathlib import Path

    from meshpipeline.engines.fea_view_quality import solid_fields
    from meshpipeline.render.viewer_pack import stl_response
    P, T, patches = _bracket_mesh(size_mm)
    quality: dict = {}
    if ar_limit is not None:
        root = str(Path(__file__).resolve().parents[2])
        if root not in sys.path:
            sys.path.insert(0, root)
        from tests.unit.render.test_quality_spread import _report_row
        quality = {"requirements": {"rows": [_report_row(P, T, "r1", "aspect_ratio", "<=", ar_limit)]}}
    surf = stl_response({n: [[list(P[i]) for i in t] for t in tris] for n, tris in patches}, {}, "m")
    surf["quality_fields"] = solid_fields(P, T, patches, quality)
    surf["fea"] = {"elements": int(len(T)), "summary": f"{len(T)} tetrahedra (4-node)", "through_wall": {},
                   "hot_spots": []}
    surf.update(is_mesh=True, cell_count=int(len(T)), parts=[])
    return json.dumps(surf)


def quality_answers(surf: dict) -> dict:
    """The quality route's answers for this payload, as the API sends them: {"": the list, key: one field}."""
    from meshpipeline.render import quality_metrics as QM
    listed = QM.available(surf)
    out = {"": {"job_id": "v3-job", "build": BUILD, "metrics": listed}}
    for e in listed:
        out[e["key"]] = {"job_id": "v3-job", "build": BUILD, "field": QM.field(surf, e["key"])}
    return out


#: open the shipped viewer as a workspace build: the surface and the quality route stood in, nothing else
OPEN = """(async () => {
  const PAYLOAD = __PAYLOAD__, Q = __QUALITY__;
  if (!window.__realFetch) window.__realFetch = window.fetch.bind(window);
  const real = window.__realFetch;
  window.__qualityAsks = [];
  window.fetch = (u, o) => {
    const s = String(u);
    const json = (b, st = 200) => Promise.resolve(new Response(JSON.stringify(b), {status: st, headers: {'Content-Type': 'application/json'}}));
    if (/\\/simulation\\/[^/]+\\/surface/.test(s)) return json(PAYLOAD);
    const q = s.match(/\\/parts\\/[^/]+\\/builds\\/\\d+\\/quality(?:\\?metric=([^&]+))?/);
    if (q) { const k = q[1] ? decodeURIComponent(q[1]) : ''; window.__qualityAsks.push(k);
             return Q[k] ? json(Q[k]) : json({detail: 'no such measure'}, 404); }
    if (s.includes('/client-config')) return json({});
    return real(u, o);
  };
  const { openViewer } = await import('/static/js/viewer/viewer.js');
  await openViewer('__JOB__', document.getElementById('stage'), {metrics: {pass: true}, sid: '__SID__', build: __BUILD__});
  document.getElementById('viewer-__JOB__').scrollIntoView();
})()"""


def open_viewer(live, job: str, surf_json: str, quality: dict) -> None:
    live.evaluate(OPEN.replace("__PAYLOAD__", surf_json).replace("__QUALITY__", json.dumps(quality))
                  .replace("__JOB__", job).replace("__SID__", SID).replace("__BUILD__", str(BUILD)), timeout=90)
    live.wait_for(f"window._vdbg && window._vdbg['{job}:heat']", timeout=90, what="the viewer with its quality fields")
