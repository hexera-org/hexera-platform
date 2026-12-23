# Responsibility: Verify each boundary patch's own surface file (engines/boundary_files.py): the patch's faces and points as foamToVTK lays them, which patches get one, that the readers find them, and that the mesh a finalize describes needs no volume file.
# Boundaries: a small mesh with a face of every kind; compared with OpenFOAM's own files on real meshes in the lab.
from __future__ import annotations

import numpy as np
import pytest
from tests.unit.engines import flow_mesh

from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines.boundary_files import write_boundary
from meshpipeline.engines.polymesh_surface import read_boundary_patches
from meshpipeline.engines.region_check import patch_areas_from_vtk
from meshpipeline.engines.surface_deliverable import _patch_files


def test_each_patch_with_faces_gets_its_own_file_in_foam_s_own_order(tmp_path):
    import pyvista as pv
    case = flow_mesh.write(tmp_path / "case")
    b = case / "constant" / "polyMesh" / "boundary"
    b.write_text(b.read_text().replace("type            symmetryPlane", "type            empty"))
    files = write_boundary(case)
    # (no faces: no file; the front and back of a two-dimensional case are no surface of the flow)
    assert [f.name for f in files] == ["inlet.vtp", "frame:016%16.vtp", "far.vtp"]
    assert files[0].parent == case / "VTK" / "case_0" / "boundary" and _patch_files(case) == sorted(files)
    m = CM.read_polymesh(b.parent)
    ends = np.append(m["start"], len(m["verts"]))
    patches = {p["name"]: p for p in read_boundary_patches(b.parent)}
    for f in files:
        p, got = patches[f.stem], pv.read(f)
        faces = [m["verts"][ends[i]:ends[i + 1]].tolist() for i in range(p["start_face"], p["start_face"] + p["n_faces"])]
        order = list(dict.fromkeys(v for face in faces for v in face))
        assert got.points.dtype == np.float32
        assert np.array_equal(got.points, m["points"][order].astype(np.float32))
        assert [list(c.point_ids) for c in got.cell] == [[order.index(v) for v in face] for face in faces]


def test_the_areas_are_read_off_them_and_a_new_mesh_replaces_them(tmp_path):
    case = flow_mesh.write(tmp_path / "case")
    write_boundary(case)
    stale = case / "VTK" / "case_0" / "boundary" / "gone.vtp"
    stale.write_text("another mesh's")
    write_boundary(case)
    assert not stale.exists()
    areas = patch_areas_from_vtk(case)
    # (the 5 x 5 sheet's one side: its ground plan of 0.7 x 5^1.1 by a height that grows along it)
    x = np.array([0.7 * i ** 1.1 for i in range(6)])
    high = np.array([1.5 + 0.05 * i for i in range(6)])
    want = float((np.diff(x) * (high[1:] + high[:-1]) / 2).sum()) * 0.0137 ** 2
    assert areas["sym"] == pytest.approx(want, rel=1e-5) and set(areas) == {"inlet", "sym", "frame:016%16", "far"}


def test_a_case_with_no_mesh_gets_none(tmp_path):
    assert write_boundary(tmp_path) == [] and not (tmp_path / "VTK").exists()
