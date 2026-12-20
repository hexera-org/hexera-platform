"""AIVOL-1: the volume mesh reader (engines/volume_ai_mesh) the CFD local tools build on, on a small synthetic mesh."""
from __future__ import annotations

import numpy as np

from meshpipeline.engines import volume_ai_mesh as VM

KUHN = np.array([[0, 1, 2, 6], [0, 2, 3, 6], [0, 3, 7, 6], [0, 7, 4, 6], [0, 4, 5, 6], [0, 5, 1, 6]])


def _plate(n_through: int, size: float | None = None) -> VM.VolumeMesh:
    """A 16 x 8 x 4 mm plate of tetrahedra, `n_through` element layers through its 4 mm, each CAD side its own
    face tag."""
    h = size or 4.0 / n_through
    xs, ys, zs = np.arange(0, 16 + 1e-9, h), np.arange(0, 8 + 1e-9, h), np.linspace(0, 4, n_through + 1)
    X = np.stack(np.meshgrid(xs, ys, zs, indexing="ij"), axis=-1).reshape(-1, 3)
    nx, ny, nz = len(xs), len(ys), len(zs)
    i, j, k = (a.ravel() for a in np.meshgrid(np.arange(nx - 1), np.arange(ny - 1), np.arange(nz - 1), indexing="ij"))

    def n(a, b, c):
        return (a * ny + b) * nz + c
    H = np.stack([n(i, j, k), n(i + 1, j, k), n(i + 1, j + 1, k), n(i, j + 1, k), n(i, j, k + 1),
                  n(i + 1, j, k + 1), n(i + 1, j + 1, k + 1), n(i, j + 1, k + 1)], axis=1)
    T = H[:, KUHN].reshape(-1, 4)
    m, _p, _f = VM.tets_to_faces(X, T)
    F = m["verts"].reshape(-1, 3)[len(m["neighbour"]):]
    P = X[F]
    nrm = np.cross(P[:, 1] - P[:, 0], P[:, 2] - P[:, 0])
    ax = np.argmax(np.abs(nrm), axis=1)
    tag = ax * 2 + (nrm[np.arange(len(nrm)), ax] > 0)
    v = VM.from_tets(X, T, tri_keys={int(t): F[tag == t] for t in np.unique(tag)}, source="plate")
    v.order = 2
    return v


def test_tets_become_closed_cells_with_outward_boundary():
    v = _plate(2)
    C, S = v.face_geometry
    vol, cc = v.cell_geometry
    acc = np.zeros((v.n_cells, 3))
    np.add.at(acc, v.m["owner"], S)
    np.add.at(acc, v.m["neighbour"], -S[: v.n_internal])
    assert np.abs(acc).max() < 1e-9
    assert np.isclose(vol.sum(), 16 * 8 * 4)
    b = np.arange(v.n_internal, v.n_faces)
    assert (np.einsum("ij,ij->i", S[b], C[b] - cc[v.m["owner"][b]]) > 0).all()
    assert len({p["name"] for p in v.patches}) == 6
