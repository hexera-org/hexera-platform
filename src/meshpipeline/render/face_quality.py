# Responsibility: Measure per-face cell quality on a delivered OpenFOAM polyMesh and pack it for the viewer's heatmap.
# Boundaries: measurement and packing only. It judges nothing - the bars are passed in by the engine
# that owns them - and it degrades to "no fields" rather than guess when a mesh cannot be measured.
from __future__ import annotations

import base64
import logging
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from meshpipeline.contracts import quality_limits as _QL

logger = logging.getLogger(__name__)

#: WHICH MESHES ARE MEASURED FOR THE VIEWER is the memory's to say: what the mesh and the figures hold for each face
#: (measured on a delivered 7.4M-cell bundle, 22,967,336 faces, HEX-14: a 3.77 GB peak) against the share of this
#: process's memory they may take (the 16 GB worker: about 41 M faces). Past it the user keeps the mesh and the summary
#: figures; only the per-face colouring is absent, and the log says so.
FIELD_BYTES_PER_FACE = 165
FIELDS_MEMORY_SHARE = 0.4


def most_faces() -> int:
    """The most faces measured for the viewer in this process."""
    from meshpipeline.engines.cfd_cell_measures import _limit_bytes
    return int(FIELDS_MEMORY_SHARE * _limit_bytes() / FIELD_BYTES_PER_FACE)


#: How many worst spots ship per metric. Bad faces are rare on a mesh worth delivering (single
#: digits to a few hundred), so the list is small by nature; the cap only bounds a bad mesh.
MAX_HOTSPOTS_PER_METRIC = 60

#: checkMesh's own skewness bars (maxInternalSkewness / maxBoundarySkewness, the standard
#: meshQualityControls values the engine criteria cite). A boundary face is a half-cell measurement
#: and checkMesh allows it five times more before it counts. The numbers are OpenFOAM's, not ours; the
#: internal one is the narrated line's own (VER-new2, contracts/quality_limits).
INTERNAL_SKEW_LIMIT = _QL.SKEWNESS_LIMIT
BOUNDARY_SKEW_LIMIT = 20.0

#: checkMesh's aspect-ratio bar (primitiveMesh::aspectThreshold_): a cell past 1000 is reported as
#: high aspect ratio. Prism layers sit at 10 to 50 by design, so on a delivered mesh the bar is far
#: above everything the mesh has; the payload therefore also carries `floor` (a cube reads 1) and
#: `scale_to` (the mesh's own maximum), and the viewer spans its colours over that range, drawing
#: the bar as a tick only when it falls inside it.
ASPECT_RATIO_LIMIT = 1000.0

_ROOTVSMALL = 1.0e-18
#: the faces whose sums are added to the cells at a time
_CHUNK_FACES = 1_500_000
#: the faces measured at a time on one core, and what they hold meanwhile
_BLOCK_FACES, _BLOCK_BYTES = 1 << 16, 1000 << 16


def _each(fn, pieces, piece_bytes: float = _BLOCK_BYTES) -> None:
    """fn(piece) for every piece on this process's cores: each writes its own part of a result."""
    from meshpipeline.engines.cfd_cell_measures import _limit_bytes
    from meshpipeline.engines.in_order import in_order
    for _ in in_order(fn, pieces, piece_bytes=piece_bytes, room_bytes=FIELDS_MEMORY_SHARE * _limit_bytes()):
        pass


def _spans(a: int, b: int, step: int = _BLOCK_FACES) -> list[tuple[int, int]]:
    return [(i, min(b, i + step)) for i in range(a, b, step)]


class UnreadableMesh(ValueError):
    """The polyMesh on disk cannot be measured (absent, binary, or inconsistent)."""


# ---------------------------------------------------------------- the mesh ----

@dataclass
class _Patch:
    name: str
    start: int
    n: int
    #: A patch that names its faces one by one, in the order the viewer draws them, rather than
    #: as a run of consecutive face ids - how a volume mesh's boundary arrives (render/
    #: volume_quality). A face may appear more than once (a quad drawn as two triangles).
    face_ids: np.ndarray | None = None
    #: The cell each of `face_ids` reads, when that is not the face's owner: a multi-region mesh
    #: draws each region's whole surface, and on an interface the region is as often the
    #: neighbour as the owner - its surface must show ITS cell, not the one across the interface.
    cells: np.ndarray | None = None


@dataclass
class _Mesh:
    points: np.ndarray        # (P,3) float64
    face_flat: np.ndarray     # vertex ids, concatenated
    face_off: np.ndarray      # (F+1,) offsets into face_flat
    owner: np.ndarray         # (F,)
    neighbour: np.ndarray     # (Fi,) - the first Fi faces are internal
    patches: list[_Patch]
    #: the same mesh as engines/cfd_cell_measures reads it, when it was read from a polyMesh
    read: dict | None = None

    @property
    def n_faces(self) -> int:
        return len(self.face_off) - 1

    @property
    def n_cells(self) -> int:
        n = int(self.owner.max()) + 1 if len(self.owner) else 0
        if len(self.neighbour):
            n = max(n, int(self.neighbour.max()) + 1)
        return n


def declared_count(path: Path) -> int | None:
    """The list count a polyMesh file declares, read from its head only - so a mesh past what may be measured is
    refused without loading it. None when the head cannot be read or carries no count (the reader then decides)."""
    from meshpipeline.engines import cfd_cell_measures as CM
    try:
        return CM._list_count(Path(path))
    except OSError:
        return None


def read_polymesh(polymesh_dir: Path) -> _Mesh:
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.engines.polymesh_surface import read_boundary_patches
    d = Path(polymesh_dir)
    for name in ("points", "faces", "owner", "neighbour", "boundary"):
        if not (d / name).exists():
            raise UnreadableMesh(f"{d}: no {name} file")
    m = CM.read_polymesh(d)
    if m is None:
        raise UnreadableMesh(f"{d}: its files are not one polyMesh")
    if len(m["verts"]) and int(m["verts"].max()) >= len(m["points"]):
        raise UnreadableMesh(f"{d}: a face names a point that does not exist")
    return _Mesh(m["points"], m["verts"], np.append(m["start"], len(m["verts"])), m["owner"], m["neighbour"],
                 [_Patch(p["name"], p["start_face"], p["n_faces"]) for p in read_boundary_patches(d)], read=m)


# --------------------------------------------------------------- metrics (OpenFOAM) ----
# The formulas are primitiveMesh / primitiveMeshTools (v2412): fan-decomposed face centres and
# areas, pyramid-decomposed cell centres, faceOrthogonality and faceSkewness. They are the ones
# the corpus scorer cross-validated against checkMesh; a "nicer" formula here would colour the
# mesh by a number the gate never measured.

def _face_geometry_block(points, face_flat, face_off):
    sizes = np.diff(face_off)
    pv = points[face_flat]
    fc_est = np.add.reduceat(pv, face_off[:-1]) / sizes[:, None]
    nxt = np.arange(1, len(face_flat) + 1)
    nxt[face_off[1:] - 1] = face_off[:-1]
    p2 = points[face_flat[nxt]]
    fce = np.repeat(fc_est, sizes, axis=0)
    n = np.cross(p2 - pv, fce - pv)
    c = pv + p2 + fce
    a = np.linalg.norm(n, axis=1)
    sumN = np.add.reduceat(n, face_off[:-1])
    sumA = np.add.reduceat(a, face_off[:-1])
    sumAc = np.add.reduceat(a[:, None] * c, face_off[:-1])
    fAreas = 0.5 * sumN
    with np.errstate(invalid="ignore", divide="ignore"):
        fCtrs = sumAc / (3.0 * sumA[:, None])
    bad = sumA < _ROOTVSMALL
    if bad.any():
        fCtrs[bad] = fc_est[bad]
    tri = sizes == 3
    if tri.any():
        s = face_off[:-1][tri]
        i0, i1, i2 = face_flat[s], face_flat[s + 1], face_flat[s + 2]
        fCtrs[tri] = (points[i0] + points[i1] + points[i2]) / 3.0
        fAreas[tri] = 0.5 * np.cross(points[i1] - points[i0], points[i2] - points[i0])
    return fCtrs, fAreas


def _face_geometry(points, face_flat, face_off):
    nf = len(face_off) - 1
    fCtrs, fAreas = np.empty((nf, 3)), np.empty((nf, 3))

    def of(b):
        f0, f1 = b
        e0, e1 = face_off[f0], face_off[f1]
        fCtrs[f0:f1], fAreas[f0:f1] = _face_geometry_block(points, face_flat[e0:e1], face_off[f0:f1 + 1] - e0)
    _each(of, _spans(0, nf))
    return fCtrs, fAreas


def _cell_geometry(fCtrs, fAreas, owner, neighbour, n_cells):
    ni, nf = len(neighbour), len(owner)
    nfc = np.bincount(owner, minlength=n_cells) + np.bincount(neighbour, minlength=n_cells)
    cEst = np.zeros((n_cells, 3))

    def mean(k):
        cEst[:, k] = (np.bincount(owner, weights=fCtrs[:, k], minlength=n_cells)
                      + np.bincount(neighbour, weights=fCtrs[:ni, k], minlength=n_cells))
    _each(mean, range(3), 16 * n_cells + 8 * nf)
    cEst /= np.maximum(nfc, 1)[:, None]
    # The pyramid sums, a chunk of faces at a time: the per-face vectors (centre offsets, pyramid volumes, pyramid
    # centroids) exist only for the chunk, and the accumulators are per cell.
    cVols3 = np.zeros(n_cells)
    cCtrs = np.zeros((n_cells, 3))
    for f0, f1 in _spans(0, nf, _CHUNK_FACES):
        m = max(0, min(f1, ni) - f0)               # the chunk's internal faces, if any
        sides = [(owner[f0:f1], 1.0, np.empty((f1 - f0, 4)))]
        if m:
            sides.append((neighbour[f0:f0 + m], -1.0, np.empty((m, 4))))

        def pyramids(piece, f0=f0):
            cells, sign, out, a, b = piece
            fc, fa = fCtrs[f0 + a:f0 + b], fAreas[f0 + a:f0 + b]
            ce = cEst[cells[a:b]]
            pyr3 = sign * np.einsum("ij,ij->i", fa, fc - ce)
            out[a:b, 0] = pyr3
            out[a:b, 1:] = pyr3[:, None] * (0.75 * fc + 0.25 * ce)
        _each(pyramids, [(c, s, out, a, b) for c, s, out in sides for a, b in _spans(0, len(c))])

        def add(k, sides=sides):
            to = cVols3 if k == 0 else cCtrs[:, k - 1]
            for cells, _s, out in sides:
                to += np.bincount(cells, weights=out[:, k], minlength=n_cells)
        _each(add, range(4), 16 * n_cells)
    with np.errstate(invalid="ignore", divide="ignore"):
        cCtrs /= cVols3[:, None]
    tiny = np.abs(cVols3) <= _ROOTVSMALL
    if tiny.any():
        cCtrs[tiny] = cEst[tiny]
    return cCtrs, nfc, cVols3 / 3.0


def _aspect_ratio(fAreas, owner, neighbour, cVols, n_cells):
    """checkMesh's cell aspect ratio (primitiveMeshTools::cellClosedness, three solved directions):
    the larger of the ratio of the largest to the smallest component of the cell's summed |Sf|,
    and (1/6) * the sum of those components / V^(2/3). A unit cube reads 1; a 10:1:1 brick reads
    10. A cell metric, so the boundary face carries its owner cell's value as it is."""
    ni = len(neighbour)
    nf = len(owner)
    sumMag = np.zeros((n_cells, 3))

    def add(k):
        for f0, f1 in _spans(0, nf, _CHUNK_FACES):
            mag = np.abs(fAreas[f0:f1, k])
            m = min(f1, ni) - f0
            sumMag[:, k] += np.bincount(owner[f0:f1], weights=mag, minlength=n_cells)
            if m > 0:
                sumMag[:, k] += np.bincount(neighbour[f0:f0 + m], weights=mag[:m], minlength=n_cells)
    _each(add, range(3), 16 * n_cells + 8 * _CHUNK_FACES)
    ratio = sumMag.max(axis=1) / (sumMag.min(axis=1) + _ROOTVSMALL)
    v = np.maximum(np.abs(cVols), _ROOTVSMALL)
    return np.maximum(ratio, sumMag.sum(axis=1) / (6.0 * np.power(v, 2.0 / 3.0)))


def _non_orthogonality(cCtrs, fAreas, owner, neighbour):
    ni = len(neighbour)
    out = np.empty(ni)

    def of(b):
        f0, f1 = b
        d = cCtrs[neighbour[f0:f1]] - cCtrs[owner[f0:f1]]
        s = fAreas[f0:f1]
        den = np.linalg.norm(d, axis=1) * np.linalg.norm(s, axis=1) + _ROOTVSMALL
        out[f0:f1] = np.degrees(np.arccos(np.clip(np.einsum("ij,ij->i", d, s) / den, -1.0, 1.0)))
    _each(of, _spans(0, ni))
    return out


def _skewness(points, face_flat, face_off, fCtrs, fAreas, cCtrs, owner, neighbour):
    nf = len(face_off) - 1
    ni = len(neighbour)
    out = np.empty(nf)

    # a block of faces at a time, the internal/boundary split handled inside the block
    def of(b):
        f0, f1 = b
        fc = fCtrs[f0:f1]
        fa = fAreas[f0:f1]
        Cpf = fc - cCtrs[owner[f0:f1]]
        d = np.empty((f1 - f0, 3))
        m = max(0, min(f1, ni) - f0)                  # internal faces in this block
        if m > 0:
            d[:m] = cCtrs[neighbour[f0:f0 + m]] - cCtrs[owner[f0:f0 + m]]
        if m < f1 - f0:                               # boundary faces: project onto the normal
            nrm = fa[m:]
            nhat = nrm / (np.linalg.norm(nrm, axis=1)[:, None] + _ROOTVSMALL)
            d[m:] = nhat * np.einsum("ij,ij->i", nhat, Cpf[m:])[:, None]
        sf_cpf = np.einsum("ij,ij->i", fa, Cpf)
        sf_d = np.einsum("ij,ij->i", fa, d)
        sv = Cpf - (sf_cpf / (sf_d + _ROOTVSMALL))[:, None] * d
        svmag = np.linalg.norm(sv, axis=1)
        svHat = sv / (svmag[:, None] + _ROOTVSMALL)
        e0, e1 = face_off[f0], face_off[f1]
        off = face_off[f0:f1 + 1] - e0
        sizes = np.diff(off)
        pv = points[face_flat[e0:e1]]
        proj = np.abs(np.einsum("ij,ij->i", np.repeat(svHat, sizes, axis=0),
                                pv - np.repeat(fc, sizes, axis=0)))
        fd = np.maximum.reduceat(proj, off[:-1])
        dmag = np.linalg.norm(d, axis=1)
        floor = np.empty(f1 - f0)
        floor[:m] = 0.2 * dmag[:m]
        floor[m:] = 0.4 * dmag[m:]
        out[f0:f1] = svmag / np.maximum(fd, floor + _ROOTVSMALL)
    _each(of, _spans(0, nf))
    return out


# ------------------------------------------------------------------- the payload ----

def _b64(arr: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(arr).tobytes()).decode("ascii")


def _patch_faces(mesh: _Mesh, patch: _Patch) -> tuple[np.ndarray, np.ndarray]:
    """The faces of a patch the viewer actually draws, in the order it draws them, and the cell
    each one reads: its owner, unless the patch names the cells itself.

    The surface reader drops faces with fewer than three vertices, so the polygon index in the
    viewer is the index among the patch's faces that survive that filter. Mirror it exactly -
    an off-by-one here would colour every face with its neighbour's number."""
    if patch.face_ids is not None:
        ids = np.asarray(patch.face_ids, dtype=np.int64)
    else:
        ids = np.arange(patch.start, patch.start + patch.n)
    cells = None if patch.cells is None else np.asarray(patch.cells, dtype=np.int64)
    if cells is not None and len(cells) != len(ids):
        raise UnreadableMesh(f"patch {patch.name!r}: {len(cells)} cells named for "
                             f"{len(ids)} faces")
    keep = (ids >= 0) & (ids < mesh.n_faces)
    at = ids[keep]
    keep[keep] = mesh.face_off[at + 1] - mesh.face_off[at] >= 3
    ids = ids[keep]
    return ids, (mesh.owner[ids] if cells is None else cells[keep])


def _patch_face_ids(mesh: _Mesh, patch: _Patch) -> np.ndarray:
    return _patch_faces(mesh, patch)[0]


def _hotspots(metric: str, values: np.ndarray, limits: np.ndarray, fCtrs, owner, nfc,
              patch_of_face: np.ndarray, patch_names: list[str]) -> list[dict]:
    over = np.nonzero(values > limits)[0]
    if not len(over):
        return []
    excess = values[over] / limits[over]
    order = over[np.argsort(-excess)][:MAX_HOTSPOTS_PER_METRIC]
    out = []
    for f in order:
        f = int(f)
        pid = int(patch_of_face[f])
        out.append({"metric": metric, "value": float(values[f]),
                    "x": float(fCtrs[f, 0]), "y": float(fCtrs[f, 1]), "z": float(fCtrs[f, 2]),
                    "patch": patch_names[pid] if pid >= 0 else None,
                    "cell_faces": int(nfc[owner[f]])})
    return out


def attach_quality_fields(resp: dict, polymesh_dir, *, non_ortho_limit: float,
                          skew_limit: float = INTERNAL_SKEW_LIMIT,
                          aspect_limit: float = ASPECT_RATIO_LIMIT) -> None:
    """Add `quality_fields` to a viewer response, or leave it untouched.

    The colouring is an addition to a mesh the user already has. Nothing that goes wrong while
    measuring it may cost them the mesh, so every failure is logged and swallowed here, and the
    viewer simply has no heatmap for that job."""
    extras: dict = {}
    try:
        names = [p.get("name") for p in (resp.get("patches") or []) if isinstance(p, dict)]
        fields = quality_fields(polymesh_dir, non_ortho_limit=non_ortho_limit,
                                skew_limit=skew_limit, aspect_limit=aspect_limit, patch_names=names,
                                asks=_typed_asks_of(polymesh_dir), extras=extras, unit_mm=_unit_mm(resp))
        if fields:
            resp["quality_fields"] = fields
    except Exception:  # noqa: BLE001 - a heatmap is never worth a delivery
        logger.exception("viewer quality fields unavailable - the mesh ships without a heatmap")
    if resp.get("quality_fields") and extras:
        # the workspace's size-type measures (render/surface_extras): new keys only, never a reason to lose the heatmap
        from meshpipeline.render import surface_extras
        surface_extras.cfd(resp, polymesh_dir, extras)
    extras.clear()


def _unit_mm(resp: dict) -> float:
    """Millimetres per one of the response's length unit (metres when it does not say)."""
    from meshpipeline.render.surface_extras import mm_per
    return mm_per(resp.get("mesh_units"))


def _typed_asks_of(polymesh_dir) -> list:
    """RESULT-4: the limits the user typed on a cell measure, past somewhere, from the delivered case's manifest (the
    requirement report the run wrote); [] when there is none. Never raises."""
    try:
        import json as _json

        from meshpipeline.render.quality_spread import typed_asks
        man = Path(polymesh_dir).parent.parent / "mesh_manifest.json"
        q = (_json.loads(man.read_text()).get("quality") or {}) if man.exists() else {}
        return [a for a in typed_asks(q) if a["measure"] in _ASK_CELL]
    except Exception:  # noqa: BLE001
        logger.warning("typed limits not read", exc_info=True)
        return []


#: RESULT-4: a typed limit on a flow mesh's cells -> the heatmap measure that colours the same figure (each cell's
#: worst face, engines/cfd_cell_measures' definitions: non-orthogonality on its faces between two cells, skewness on
#: every face of it, aspect ratio its own)
_ASK_CELL = {"non_orthogonality": "non_ortho", "skewness": "skewness", "aspect_ratio": "aspect_ratio"}


def quality_fields(polymesh_dir, *, non_ortho_limit: float,
                   skew_limit: float = INTERNAL_SKEW_LIMIT,
                   aspect_limit: float = ASPECT_RATIO_LIMIT, patch_names=None, asks=None,
                   extras: dict | None = None, unit_mm: float = 1000.0) -> dict | None:
    """Per-face quality fields for the viewer, or None when the mesh cannot or should not be measured.

    A boundary face carries the WORST value of the cell behind it, over that cell's internal
    faces (`basis: owner_cell_max`): the viewer paints the boundary surface, and the question a
    user asks of a red face is "what is wrong with the cell there", not "what is this face's own
    angle" (a boundary face has no non-orthogonality of its own - the metric lives on the faces
    between two cells, and those are the faces the limit applies to).

    `non_ortho_limit` and `skew_limit` are the engine's bars; they are reported back verbatim so
    the viewer's red line is the same line the quality gate drew. Aspect ratio is the third field:
    checkMesh's own number per cell, against checkMesh's bar (`aspect_limit`).

    `extras`, a dict, gets what this pass read and worked out (the mesh, its face centres and cell volumes) for the
    workspace's measures (render/surface_extras) - so they never read the mesh again. The fields are the same either way.
    """
    declared, most = declared_count(Path(polymesh_dir) / "faces"), most_faces()
    if declared is not None and declared > most:
        logger.info("viewer quality fields skipped: %d faces, this machine measures %d (not loaded)", declared, most)
        return None
    try:
        mesh = read_polymesh(Path(polymesh_dir))
    except UnreadableMesh as exc:
        logger.info("viewer quality fields skipped: %s", exc)
        return None
    return quality_fields_of(mesh, non_ortho_limit=non_ortho_limit, skew_limit=skew_limit,
                             aspect_limit=aspect_limit, patch_names=patch_names, asks=asks, extras=extras,
                             unit_mm=unit_mm)


def _more_step(out: dict, step: np.ndarray, owners: dict) -> None:
    """THE GROWTH BETWEEN NEIGHBOURS AS A COLOUR-BY MEASURE (UI brief item 2): each drawn face carries the step of the
    cell behind it - the array the plot view's count was just made from, so nothing more is measured - packed beside
    the heatmap (render/quality_metrics.put_more). Never raises: it is never worth the heatmap."""
    try:
        from meshpipeline.render.quality_metrics import put_more
        fin = step[np.isfinite(step)]
        if not len(fin):
            return
        meta = {"label": "growth between neighbours", "unit": "", "family": "shape", "noun": "cell", "low": False,
                "floor": 1.0, "min": float(fin.min()), "max": float(fin.max()), "n": int(len(fin)),
                "measured_on": "whole"}
        put_more(out, "size_step", meta, {name: step[own].astype(np.float32) for name, own in owners.items()})
    except Exception:  # noqa: BLE001
        logger.warning("growth between neighbours not packed for the view", exc_info=True)


def _measured(mesh: _Mesh) -> tuple[np.ndarray, ...]:
    """(face centres, face areas, cell centres, faces of each cell, cell volumes, each inner face's non-orthogonality,
    each face's skewness, each cell's aspect ratio, each cell's non-orthogonality, each cell's skewness)."""
    ni, nc = len(mesh.neighbour), mesh.n_cells
    fCtrs, fAreas = _face_geometry(mesh.points, mesh.face_flat, mesh.face_off)
    cCtrs, nfc, cVols = _cell_geometry(fCtrs, fAreas, mesh.owner, mesh.neighbour, nc)
    no = _non_orthogonality(cCtrs, fAreas, mesh.owner, mesh.neighbour)   # (Fi,)
    sk = _skewness(mesh.points, mesh.face_flat, mesh.face_off, fCtrs, fAreas, cCtrs,
                   mesh.owner, mesh.neighbour)                             # (F,)
    no = np.nan_to_num(no, nan=0.0, posinf=0.0, neginf=0.0)
    sk = np.nan_to_num(sk, nan=0.0, posinf=0.0, neginf=0.0)
    ar = np.nan_to_num(_aspect_ratio(fAreas, mesh.owner, mesh.neighbour, cVols, nc),
                       nan=1.0, posinf=1.0, neginf=1.0)                    # (C,)

    # The worst value each cell touches, over its INTERNAL faces - both sides of every one. Both
    # metrics are judged against one bar in the viewer, and only internal faces share a bar: a
    # boundary face's own skewness is a half-cell measurement checkMesh allows up to 20, so
    # folding it in would paint a face red against the internal limit of 4 while the summary
    # said nothing was over. Boundary faces past THEIR bar still surface as hotspots.
    cell_no = np.zeros(nc)
    np.maximum.at(cell_no, mesh.owner[:ni], no)
    np.maximum.at(cell_no, mesh.neighbour, no)
    cell_sk = np.zeros(nc)
    np.maximum.at(cell_sk, mesh.owner[:ni], sk[:ni])
    np.maximum.at(cell_sk, mesh.neighbour, sk[:ni])
    return fCtrs, fAreas, cCtrs, nfc, cVols, no, sk, ar, cell_no, cell_sk


def cells_of(m: dict) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """(every cell's centre, {measure: its figure for every cell}) of a mesh as engines/cfd_cell_measures reads it: the
    figures the walls are coloured by, for the cells inside (engines/flow_section). A mesh past most_faces has no
    colours, its cells' centres alone."""
    from meshpipeline.engines import cfd_cell_measures as CM
    from meshpipeline.render.plot_spreads import step_between
    nf = len(m["size"])
    if nf > most_faces():
        return CM.volumes_and_centres(m)[1], {}
    mesh = _Mesh(m["points"], m["verts"], np.append(m["start"], len(m["verts"])), m["owner"], m["neighbour"], [], read=m)
    _c, _a, centres, _n, volumes, _no, _sk, aspect, non_ortho, skewness = _measured(mesh)
    step = step_between(np.cbrt(np.abs(volumes)), m["owner"][:len(m["neighbour"])], m["neighbour"])
    return centres, {"non_ortho": non_ortho, "skewness": skewness, "aspect_ratio": aspect, "size_step": step}


def quality_fields_of(mesh: _Mesh, *, non_ortho_limit: float,
                      skew_limit: float = INTERNAL_SKEW_LIMIT,
                      aspect_limit: float = ASPECT_RATIO_LIMIT, patch_names=None, asks=None,
                      extras: dict | None = None, unit_mm: float = 1000.0) -> dict | None:
    """The per-face quality fields of a mesh already in memory - read from a polyMesh above, or
    built from a volume mesh's cells by render/volume_quality. One measurement for every engine,
    so a gmsh or VMTK delivery is coloured by exactly the numbers an OpenFOAM one is."""
    if mesh.n_faces == 0 or mesh.n_cells == 0:
        return None
    if mesh.n_faces > (most := most_faces()):
        logger.info("viewer quality fields skipped: %d faces, this machine measures %d", mesh.n_faces, most)
        return None

    import time as _time
    _t0 = _time.monotonic()
    ni = len(mesh.neighbour)
    nc = mesh.n_cells
    fCtrs, _fAreas, cCtrs, nfc, cVols, no, sk, ar, cell_no, cell_sk = _measured(mesh)

    wanted = set(patch_names) if patch_names else None
    patches = [p for p in mesh.patches if wanted is None or p.name in wanted]
    names = [p.name for p in mesh.patches]
    patch_of_face = np.full(mesh.n_faces, -1, dtype=np.int64)
    for i, p in enumerate(mesh.patches):
        patch_of_face[_patch_face_ids(mesh, p)] = i

    per_patch: dict[str, dict] = {}
    for p in patches:
        ids, own = _patch_faces(mesh, p)
        if not len(ids):
            continue
        per_patch[p.name] = {
            "non_ortho_b64": _b64(cell_no[own].astype(np.float32)),
            "skewness_b64": _b64(cell_sk[own].astype(np.float32)),
            "aspect_ratio_b64": _b64(ar[own].astype(np.float32)),
            "cell_faces_b64": _b64(np.clip(nfc[own], 0, 255).astype(np.uint8)),
            "count": int(len(ids)),
        }
    if not per_patch:
        return None

    # skew is judged against checkMesh's two bars: the engine's limit inside, 20 on the boundary
    sk_limits = np.full(mesh.n_faces, float(skew_limit))
    sk_limits[ni:] = BOUNDARY_SKEW_LIMIT
    no_limits = np.full(ni, float(non_ortho_limit))
    # aspect ratio is a cell number; every face reads its owner cell's, judged against one bar
    ar_faces = ar[mesh.owner]
    ar_limits = np.full(mesh.n_faces, float(aspect_limit))
    hot = (_hotspots("non_ortho", no, no_limits, fCtrs, mesh.owner, nfc, patch_of_face, names)
           + _hotspots("skewness", sk, sk_limits, fCtrs, mesh.owner, nfc, patch_of_face, names)
           + _hotspots("aspect_ratio", ar_faces, ar_limits, fCtrs, mesh.owner, nfc, patch_of_face,
                       names))
    logger.info("viewer quality fields: %d faces (%d internal), %d boundary faces coloured, "
                "%d hotspot(s), %.1fs", mesh.n_faces, ni,
                sum(p["count"] for p in per_patch.values()), len(hot), _time.monotonic() - _t0)

    metrics = {
        "non_ortho": {"label": "non-orthogonality", "unit": "°",
                      "limit": float(non_ortho_limit),
                      "max": float(no.max()) if ni else 0.0,
                      "n_over": int(np.count_nonzero(no > non_ortho_limit)),
                      "n_faces": int(ni)},
        "skewness": {"label": "skewness", "unit": "",
                     "limit": float(skew_limit), "boundary_limit": BOUNDARY_SKEW_LIMIT,
                     "max": float(sk.max()),
                     "n_over": int(np.count_nonzero(sk > sk_limits)),
                     "n_faces": int(mesh.n_faces)},
        "aspect_ratio": {"label": "aspect ratio", "unit": "",
                         "limit": float(aspect_limit),
                         "floor": 1.0, "scale_to": float(max(ar.max(), 2.0)),
                         "max": float(ar.max()),
                         "n_over": int(np.count_nonzero(ar_faces > ar_limits)),
                         "n_faces": int(mesh.n_faces)},
    }
    # RESULT-4: each measure's spread and its worst places, from the arrays above - counted on what the measure
    # lives on (a face's angle on the faces between two cells, the skewness on every face against its own bar, the
    # aspect ratio on the cells), so the count past the limit is the true total the result reads
    from meshpipeline.render.quality_spread import spread
    _t1 = _time.monotonic()
    for key, got in (
            ("non_ortho", spread(no, non_ortho_limit, centres=fCtrs[:ni], noun="face")),
            ("skewness", spread(sk, skew_limit, past=sk > sk_limits, centres=fCtrs, noun="face")),
            ("aspect_ratio", spread(ar, aspect_limit, centres=cCtrs, noun="cell"))):
        if got:
            metrics[key]["spread"] = got
    logger.info("viewer quality spreads: %.2fs (%s)", _time.monotonic() - _t1, "RESULT-4")

    out = {
        "basis": "owner_cell_max",
        "metrics": metrics,
        "patches": per_patch,
        "hotspots": hot,
    }
    # THE PLOT VIEW'S SPREADS (render/plot_spreads), from the same arrays: what each measure lives on, the cells' sizes
    # (plot_spreads.cell_sizes, in the mesh's unit: `unit_mm` makes it mm) and each cell's step to its neighbours (by volume: a
    # layer's thin cell beside a thick one is a step, whatever their spacing along the wall)
    from meshpipeline.render import plot_spreads as PS
    seen = PS.on_surface(nc, *(_patch_faces(mesh, p)[1] for p in patches))
    PS.add(out, "non_ortho", no, noun="face", limit=non_ortho_limit)
    PS.add(out, "skewness", sk, noun="face", limit=skew_limit, past=sk > sk_limits)
    PS.add(out, "aspect_ratio", ar, noun="cell", limit=aspect_limit, seen=seen)
    size = PS.cell_sizes(mesh, cVols)
    PS.add(out, "size", size, noun="cell", scale=unit_mm, seen=seen)
    if ni:
        step = PS.step_between(np.cbrt(np.abs(cVols)), mesh.owner[:ni], mesh.neighbour)
        PS.add(out, "size_step", step, noun="cell", seen=seen)
        _more_step(out, step, {p.name: _patch_faces(mesh, p)[1] for p in patches if p.name in per_patch})
    # RESULT-4: each limit the user typed on the cells, counted and placed cell by cell as the report counts it
    if asks:
        from meshpipeline.render.quality_spread import ask_spread
        cell_sk_all = cell_sk.copy()
        np.maximum.at(cell_sk_all, mesh.owner[ni:], sk[ni:])            # a cell's worst face: its boundary faces too
        by = {"non_orthogonality": cell_no, "skewness": cell_sk_all, "aspect_ratio": ar}
        typed = {}
        for a in asks:
            got = ask_spread(by[a["measure"]], a, centres=cCtrs, noun="cell", metric=_ASK_CELL[a["measure"]])
            if got:
                typed[a["id"]] = got
        if typed:
            out["asks"] = typed
    # RESULT-7: the same arrays counted against checkMesh's own thresholds, for "Check against"
    try:
        from meshpipeline.render.solver_checks import cfd
        got = cfd(non_ortho=no, skewness=sk, aspect_ratio=ar, face_centres=fCtrs, cell_centres=cCtrs)
        if got:
            out["solver_checks"] = got
    except Exception:  # noqa: BLE001 - the choice is a convenience; the heatmap stands without it
        logger.exception("solver checks unavailable - the result offers only its own limits")
    if extras is not None:
        extras.update(mesh=mesh, face_centres=fCtrs, cell_volumes=cVols, cell_sizes=size)
    return out
