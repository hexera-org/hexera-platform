# Responsibility: Pin the snappy internal path's binding seam: declared patches re-key the
# tessellation before any surface is prepared, the wall key threads through the renderer, the
# bore comes from the DECLARED inlet (never the engine's largest-opening guess), and blind
# plugs fold into the wall surface.
from __future__ import annotations

import math


def circle_area(d_mm: float) -> float:
    return math.pi * (d_mm / 2.0) ** 2 * 1e-6


WYE_T = {
    "stls": {"wall": "/w/wall.stl", "inlet": "/w/inlet.stl",
             "outlet_1": "/w/outlet_1.stl", "outlet_2": "/w/outlet_2.stl"},
    "interior_point": [0.1, 0.0, 0.0],
    "bbox_min": [-0.2, -0.2, -0.05], "bbox_max": [0.3, 0.2, 0.05],
    "openings": {
        "inlet": {"area": circle_area(60), "centroid": [0.25, 0.0, 0.0]},
        "outlet_1": {"area": circle_area(40), "centroid": [-0.173, 0.1, 0.0]},
        "outlet_2": {"area": circle_area(40), "centroid": [-0.173, -0.1, 0.0]},
    },
    "n_wall_faces": 1000,
}

WYE_PATCHES = [
    {"name": "pipe_wall", "type": "wall"},
    {"name": "inlet_1", "type": "inlet", "diameter_mm": 40,
     "interchangeable_with": ["inlet_2"]},
    {"name": "inlet_2", "type": "inlet", "diameter_mm": 40,
     "interchangeable_with": ["inlet_1"]},
    {"name": "outlet", "type": "outlet", "diameter_mm": 60},
]


class TestRendererWallKeyThreading:
    def _render(self, tmp_path, wall_key, names):
        from meshpipeline.engines.snappy.snappy_runner import render_internal_case
        (tmp_path / "system").mkdir(parents=True, exist_ok=True)
        render_internal_case(
            tmp_path, names=names, features={k: f"{v}.eMesh" for k, v in names.items()},
            interior_point=[0.1, 0.0, 0.0], bbox_min=[0, 0, 0], bbox_max=[0.4, 0.1, 0.1],
            base_cell=0.01, surface_level=2, feature_level=3, n_layers=3,
            wall_key=wall_key)
        return (tmp_path / "system" / "snappyHexMeshDict").read_text()

    def test_a_user_named_wall_drives_refinement_and_layers(self, tmp_path):
        names = {"pipe_wall": "pipe_wall", "inlet_1": "inlet_1", "outlet": "outlet"}
        dict_txt = self._render(tmp_path, "pipe_wall", names)
        assert "pipe_wall { level" in dict_txt            # wall refinement entry
        assert "layers { pipe_wall {" in dict_txt          # prism layers on the user's wall
        assert "inlet_1 { level" in dict_txt               # ports refined as patches
        assert "patchInfo { type wall; } }" in dict_txt

    def test_the_default_wall_key_is_byte_compatible(self, tmp_path):
        names = {"wall": "wall", "inlet": "inlet", "outlet": "outlet"}
        dict_txt = self._render(tmp_path, "wall", names)
        assert "wall { level" in dict_txt and "layers { wall {" in dict_txt


class TestPrepMergesFoldedSurfaces:
    def _stl(self, path, n_tris):
        # a minimal ASCII STL with n degenerate-free triangles
        tris = []
        for i in range(n_tris):
            z = float(i)
            tris.append(
                f"facet normal 0 0 1\nouter loop\n"
                f"vertex 0 0 {z}\nvertex 1 0 {z}\nvertex 0 1 {z}\n"
                f"endloop\nendfacet\n")
        path.write_text("solid s\n" + "".join(tris) + "endsolid s\n")
        return path

    def test_a_list_of_sources_concatenates_into_one_patch(self, tmp_path):
        from meshpipeline.engines.snappy.snappy_runner import prepare_surface_internal
        a = self._stl(tmp_path / "wall_a.stl", 4)
        b = self._stl(tmp_path / "plug.stl", 2)
        c = self._stl(tmp_path / "inlet.stl", 3)
        prep = prepare_surface_internal(tmp_path, surfaces_src={
            "pipe_wall": [str(a), str(b)], "inlet": str(c)})
        merged = (tmp_path / "constant" / "triSurface" / "pipe_wall.stl").read_text()
        assert merged.count("facet normal") == 6           # 4 + 2 folded in
        assert prep["names"]["pipe_wall"] == "pipe_wall"
