# Responsibility: Read a flow mesh's boundary - its patches, its points and its boundary faces - and turn it into the surface the viewer draws.
# Boundaries: geometry extraction for viewing, measuring and review; it judges nothing. The polyMesh itself is read by engines/cfd_cell_measures (one read for every reader).
# Collaborates with: engines/*/polymesh_surface.py (each flow engine's own name for these), render/viewer_pack.py (packs what boundary_surface gives), engineer/routes/hexcore.py (sizes on the wall).
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np

#: a patch's name is an OpenFOAM word: anything but a space, a quote, a slash, a brace, a bracket's list or a semicolon
#: (a snappy region's "frame:016%16" was read as "16")
_BOUNDARY_BLOCK_RE = re.compile(r"([^\s\"'/;{}()]+)\"?\s*\{([^}]*)\}", re.DOTALL)


def read_boundary_patches(polymesh: Path) -> list[dict]:
    text = (polymesh / "boundary").read_text(errors="replace")
    text = re.sub(r"/\*.*?\*/|//[^\n]*", " ", text, flags=re.DOTALL)
    patches = []
    for name, body in _BOUNDARY_BLOCK_RE.findall(text):
        if name == "FoamFile":
            continue
        m_type = re.search(r"\btype\s+(\w+)\s*;", body)
        m_n = re.search(r"\bnFaces\s+(\d+)\s*;", body)
        m_s = re.search(r"\bstartFace\s+(\d+)\s*;", body)
        if not (m_type and m_n and m_s):
            continue
        patches.append({"name": name, "type": m_type.group(1),
                        "n_faces": int(m_n.group(1)), "start_face": int(m_s.group(1))})
    return patches


def _lists(polymesh: Path, name: str) -> dict:
    from meshpipeline.engines import cfd_cell_measures as CM
    m = CM.lists_of(polymesh, name)
    if m is None:
        raise ValueError(f"{polymesh}: its {name} cannot be read")
    return m


def read_points(polymesh: Path) -> np.ndarray:
    """Every point of the mesh (n, 3), in the 32-bit floats the viewer is sent."""
    return _lists(Path(polymesh), "points")["points"].astype(np.float32)


def boundary_faces(polymesh: Path, first_face: int, total_faces: int) -> tuple[np.ndarray, np.ndarray]:
    """(each face's corner count, every corner end to end) of faces first_face .. first_face + total_faces."""
    m = _lists(Path(polymesh), "faces")
    if first_face + total_faces > len(m["size"]):
        raise ValueError("boundary face range exceeds faces file count")
    size = np.asarray(m["size"][first_face:first_face + total_faces], dtype=np.int64)
    if not total_faces:
        return size, np.zeros(0, np.int64)
    at = int(m["start"][first_face])
    return size, np.asarray(m["verts"][at:at + int(size.sum())], dtype=np.int64)


def read_boundary_faces(polymesh: Path, first_face: int, total_faces: int) -> list[list[int]]:
    """boundary_faces as one list of corners for each face."""
    size, corners = boundary_faces(polymesh, first_face, total_faces)
    flat, end = corners.tolist(), np.cumsum(size)
    return [flat[a:b] for a, b in zip((end - size).tolist(), end.tolist(), strict=True)]


def by_corner_count(size: np.ndarray, corners: np.ndarray) -> list[tuple[np.ndarray, np.ndarray]]:
    """The faces of boundary_faces, one group for each corner count: (their places among the faces, their corners
    (n, k))."""
    first = np.cumsum(size) - size
    out = []
    for k in np.unique(size):
        at = np.flatnonzero(size == k)
        out.append((at, corners[first[at][:, None] + np.arange(int(k))]))
    return out


def fans(size: np.ndarray, corners: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(the triangles of every face fanned from its first corner, face after face; the face each one is of)."""
    n = np.maximum(size - 2, 0)
    face = np.repeat(np.arange(len(size)), n)
    k = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n)
    first = (np.cumsum(size) - size)[face]
    return np.stack([corners[first], corners[first + k + 1], corners[first + k + 2]], axis=1), face


def _face_areas(points: np.ndarray, size: np.ndarray, corners: np.ndarray) -> np.ndarray:
    areas = np.empty(len(size))
    for at, ids in by_corner_count(size, corners):
        v = points[ids]                                        # (k, n, 3)
        cr = np.cross(v[:, 1:-1] - v[:, :1], v[:, 2:] - v[:, :1])
        areas[at] = 0.5 * np.linalg.norm(cr.sum(axis=1), axis=1)
    return areas


def boundary_surface(polymesh: Path, skip_types: tuple = (), skip_names: tuple = ()) -> tuple[list[dict], dict | None]:
    """(each patch as the viewer draws it: its own points and its faces with their counts; the wall's cell sizes)."""
    polymesh = Path(polymesh)
    patches = [p for p in read_boundary_patches(polymesh)
               if p["type"] not in skip_types and p["name"] not in skip_names]
    if not patches:
        return [], None
    points = read_points(polymesh)
    out: list[dict[str, Any]] = []
    all_areas = []
    for p in patches:
        size, corners = boundary_faces(polymesh, p["start_face"], p["n_faces"])
        if len(size) and int(size.min()) < 3:
            corners, size = corners[np.repeat(size >= 3, size)], size[size >= 3]
        if not len(size):
            continue
        all_areas.append(_face_areas(points, size, corners))
        uniq, inv = np.unique(corners, return_inverse=True)
        # each face's count before its corners, the corners as their places among the patch's own points
        polys = np.empty(len(corners) + len(size), dtype=np.uint32)
        starts = np.cumsum(size + 1) - (size + 1)
        polys[starts] = size
        mask = np.ones(len(polys), dtype=bool)
        mask[starts] = False
        polys[mask] = inv
        out.append({
            "name": p["name"], "type": p["type"], "face_count": len(size),
            "points": points[uniq].tobytes(),
            "polys": polys.tobytes(),
        })

    stats = None
    if out and all_areas:
        areas = np.concatenate(all_areas)
        cell_sizes = np.sqrt(np.maximum(areas, 0.0))
        order = np.argsort(cell_sizes)
        cum = np.cumsum(areas[order])
        typ = float(cell_sizes[order][np.searchsorted(cum, cum[-1] * 0.5)]) \
            if cum[-1] > 0 else 0.0
        stats = {"p10": float(np.percentile(cell_sizes, 10)), "typ": typ}
    return out, stats


__all__ = ["boundary_faces", "boundary_surface", "by_corner_count", "fans", "read_boundary_faces", "read_boundary_patches",
           "read_points"]
