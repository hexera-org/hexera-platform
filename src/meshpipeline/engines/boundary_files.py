# Responsibility: Write each boundary patch of a flow mesh as a VTK surface file, read off the case's own polyMesh.
# Boundaries: numpy and vtk only, no OpenFOAM: it runs where the mesh is delivered. It measures nothing and never touches the mesh.
# Collaborates with: engines/*/finalize.py (write_boundary, before the surface, the areas and the CAD distance are read off these files), engines/cfmesh/native.as_built_fidelity, engines/surface_deliverable._patch_files (which finds them).
"""VTK/<case>_0/boundary/<patch>.vtp, laid out as OpenFOAM's foamToVTK lays them (its points in the order the faces first
name them, in single precision, its faces as they are): the same points and faces, compared on a 2.3 M-cell hex core and a
2.0 M-cell snappyHexMesh mesh (22 Dec). foamToVTK wrote the whole volume beside them, 15 s on that mesh and 36 s on a
9 M-cell one, for a reviewer that no longer looks at a mesh Opus built."""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

#: a two-dimensional case's front and back: no surface of the flow's
_NO_SURFACE = "empty"


def _surface(points: np.ndarray, corners: np.ndarray, starts: np.ndarray):
    """vtkPolyData of the faces starts[i]:starts[i+1] of `corners`, on their own points."""
    import pyvista as pv
    import vtk
    from vtk.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
    used, first, at = np.unique(corners, return_index=True, return_inverse=True)
    order = np.argsort(first, kind="stable")
    place = np.empty(len(used), np.int64)
    place[order] = np.arange(len(used))
    pts, cells, poly = vtk.vtkPoints(), vtk.vtkCellArray(), vtk.vtkPolyData()
    pts.SetData(numpy_to_vtk(points[used[order]].astype(np.float32), deep=True))
    cells.SetData(numpy_to_vtkIdTypeArray(starts.astype(np.int64), deep=True),
                  numpy_to_vtkIdTypeArray(place[at.ravel()], deep=True))
    poly.SetPoints(pts)
    poly.SetPolys(cells)
    return pv.wrap(poly)


def write_boundary(workspace) -> list[Path]:
    """The files of the case's boundary, one for each patch with faces; [] when there is no readable polyMesh."""
    import vtk

    from meshpipeline.engines.cfd_cell_measures import read_polymesh
    from meshpipeline.engines.polymesh_surface import read_boundary_patches
    ws = Path(workspace)
    pm = ws / "constant" / "polyMesh"
    if not (pm / "boundary").is_file() or (m := read_polymesh(pm)) is None:
        return []
    folder = ws / "VTK" / f"{ws.resolve().name}_0" / "boundary"
    if folder.is_dir():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    offs = np.append(m["start"], len(m["verts"]))
    out = []
    for p in read_boundary_patches(pm):
        a, n = int(p["start_face"]), int(p["n_faces"])
        if not n or p["type"] == _NO_SURFACE:
            continue
        at = offs[a:a + n + 1]
        w = vtk.vtkXMLPolyDataWriter()
        w.SetInputData(_surface(m["points"], m["verts"][at[0]:at[-1]], at - at[0]))
        w.SetFileName(str(folder / f"{p['name']}.vtp"))
        w.SetDataModeToAppended()
        w.EncodeAppendedDataOff()
        w.SetCompressorTypeToNone()
        if not w.Write():
            raise OSError(f"{p['name']}.vtp was not written")
        out.append(folder / f"{p['name']}.vtp")
    return out


__all__ = ["write_boundary"]
