# Responsibility: Off-screen BRep display rendering for CRS visual verification.
# Owns: `VIEW_SIZE`, `render_region`, `_render_kernel`.
from __future__ import annotations

import base64
import binascii
import logging

logger = logging.getLogger(__name__)

SIZE_PX = 512
_PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
VIEW_SIZE = (512, 512)
_VIEW_CHORD_SHARE = 0.01
_VIEW_ANGLE_RAD = 0.5
_VIEW_STANDOFF = 3.0
_VIEW_MIN_EXTENT_SHARE = 0.08


def view(pool, ws, site, *, timeout_s: float = 120.0) -> bytes | None:
    """The site's picture, also stored on `site.view_png`; None when the kernel could not draw one."""
    refs = [{"id": e, "type": {"F": "face", "E": "edge", "B": "solid"}[e[0]], "index": ws.indices[e]}
            for e in site.entities if e in ws.indices]
    result = pool.call("render_view", {
        "brep_path": ws.brep_path, "entities": refs, "xyz": [list(p) for p in site.xyz],
        "size": SIZE_PX, "budget_s": min(45.0, timeout_s)}, timeout_s=timeout_s)
    if not result.ok or result.value is None or not result.value.get("png_b64"):
        return None
    try:
        png = base64.b64decode(result.value["png_b64"], validate=True)
    except (binascii.Error, ValueError):
        return None
    if not png.startswith(_PNG_MAGIC):
        return None
    site.view_png = png
    return png


def render_region(shape, cameras: list[dict], *, size: tuple[int, int] = VIEW_SIZE,
                  budget_s: float) -> list[bytes]:
    """One PNG per camera, in order. NEVER RAISES: any failure at all gives `[]`."""
    if not cameras:
        return []
    from meshpipeline.cad.repair import localize

    try:
        drawn = localize._bounded(_render_kernel, shape, [dict(c) for c in cameras],
                                  (int(size[0]), int(size[1])), budget_s=float(budget_s))
    except Exception as exc:  # noqa: BLE001 - a view is optional; a failure here is silence
        logger.info("crs view: no render (%s: %s)", type(exc).__name__, exc)
        return []
    if not drawn:
        return []
    return [blob for blob in drawn if isinstance(blob, bytes) and blob]


def _render_kernel(shape, cameras: list[dict], size: tuple[int, int]) -> list[bytes]:
    """Tessellate once, then draw one PNG per camera. Runs in the bounded child only."""
    import io

    import numpy as np
    from OCP.BRep import BRep_Tool
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS
    from PIL import Image

    from meshpipeline.cad.occ_box import diagonal, incremental_mesh, loose_box
    from meshpipeline.cad.repair.localize import _indexed

    diag = float(diagonal(loose_box(shape)))
    incremental_mesh(shape, max(diag * _VIEW_CHORD_SHARE, 1e-9), _VIEW_ANGLE_RAD,
                     relative=False, parallel=False)
    found = _indexed(shape, TopAbs_FACE)
    blocks: list = []
    tris: list = []
    base = 0
    for i in range(1, found.Extent() + 1):
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(TopoDS.Face_s(found.FindKey(i)), loc)
        if tri is None or tri.NbTriangles() == 0:
            continue
        trsf = loc.Transformation()
        nodes = [tri.Node(k).Transformed(trsf) for k in range(1, tri.NbNodes() + 1)]
        blocks.append(np.array([(p.X(), p.Y(), p.Z()) for p in nodes], dtype=float))
        t = np.array([tri.Triangle(k).Get() for k in range(1, tri.NbTriangles() + 1)],
                     dtype=np.int64) - 1 + base
        tris.append(t)
        base += len(nodes)
    if not tris:
        return []
    xyz = np.vstack(blocks)
    faces = np.vstack(tris)

    import pyvista as pv

    cells = np.hstack([np.full((len(faces), 1), 3, dtype=np.int64), faces]).ravel()
    surface = pv.PolyData(xyz, cells)
    width, height = int(size[0]), int(size[1])
    out: list[bytes] = []
    for camera in cameras:
        centroid = [float(v) for v in camera.get("centroid_mm") or (0.0, 0.0, 0.0)]
        normal = [float(v) for v in camera.get("normal") or (0.0, 0.0, 1.0)]
        extent = float(camera.get("extent_mm") or 0.0)
        plotter = pv.Plotter(off_screen=True, window_size=[width, height])
        try:
            plotter.background_color = pv.Color("white")
            plotter.add_mesh(surface, color="#b0bec5", show_edges=True,
                             edge_color="#37474f", line_width=1)
            away = max(extent, diag * _VIEW_MIN_EXTENT_SHARE, 1e-6) * _VIEW_STANDOFF
            plotter.camera.position = tuple(c + n * away
                                            for c, n in zip(centroid, normal, strict=True))
            plotter.camera.focal_point = tuple(centroid)
            plotter.camera.up = _view_up(normal)
            plotter.reset_camera_clipping_range()
            image = plotter.screenshot(None, return_img=True)
        finally:
            plotter.close()
        if image is None:
            continue
        buffer = io.BytesIO()
        Image.fromarray(np.asarray(image)).save(buffer, format="PNG")
        out.append(buffer.getvalue())
    return out


def _view_up(normal: list[float]) -> tuple[float, float, float]:
    """A world axis that is not the view direction, so the camera is never degenerate."""
    axes = ((0.0, 0.0, 1.0), (0.0, 1.0, 0.0), (1.0, 0.0, 0.0))
    for axis in axes:
        if abs(sum(a * n for a, n in zip(axis, normal, strict=True))) < 0.9:
            return axis
    return axes[0]
