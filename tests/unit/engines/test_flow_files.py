# Responsibility: Verify our own Fluent and EnSight writers (engines/flow_files.py): the same bytes as OpenFOAM's converters on a mesh with a cell of every kind, numbers written as C writes them, a cell put together some other way called what it is, and a zip any reader opens.
# Boundaries: the expected files' hashes were taken from foamMeshToFluent and foamToEnsight (the mesh image's OpenFOAM v2412, 22 Dec) on this very mesh; no OpenFOAM is run here.
from __future__ import annotations

import hashlib
import zipfile

import numpy as np
import pytest
from tests.unit.engines import flow_mesh

from meshpipeline.engines import cfd_cell_measures as CM
from meshpipeline.engines import cfd_exports as CE
from meshpipeline.engines import flow_files as FF
from meshpipeline.engines.polymesh_surface import read_boundary_patches

ROOM = 1 << 30
#: OpenFOAM v2412's own files of flow_mesh, its patch "frame:016%16" given the name a Fluent reader takes
FOAM_FLUENT = "6204aa8015baa714ecd99ccbfbf1bb1f30c9a5a02fc7dbd9ccb182171ab7e516"
FOAM_ENSIGHT = {"ensight/data/constant/geometry": "9ad712f96fc729d4f0d8122ab2c9d33eacc8ba2eb663f57ac9e4a5e38879626f",
                "ensight/mesh.case": "21f30802517798a3c1f674f03a1c3096649b37ac01497b0fa7114429989faede"}


@pytest.fixture
def mesh(tmp_path):
    pm = flow_mesh.write(tmp_path / "case") / "constant" / "polyMesh"
    return CM.read_polymesh(pm), read_boundary_patches(pm)


def _bytes(pieces) -> bytes:
    made = [p() for p in pieces]
    return b"".join(x if isinstance(x, bytes) else np.ascontiguousarray(x).tobytes() for x in made)


@pytest.mark.parametrize("block", [1 << 17, 25])
def test_the_files_are_the_ones_openfoam_writes_whatever_the_blocks(mesh, monkeypatch, block):
    monkeypatch.setattr(FF, "BLOCK", block)
    m, patches = mesh
    kind = FF.true_kinds(m, ROOM)
    assert sorted(np.bincount(kind, minlength=5).tolist()) == [1, 1, 1, 1, 26]
    zones, renamed = CE.fluent_zones(patches, {})
    assert renamed == {"frame:016%16": "frame:016_16"}
    assert hashlib.sha256(_bytes(FF.fluent(m, patches, kind, zones=zones))).hexdigest() == FOAM_FLUENT
    got = {name: hashlib.sha256(_bytes(p)).hexdigest() for name, p in FF.ensight_entries(m, patches, kind, name="mesh")}
    assert {k: got[k] for k in FOAM_ENSIGHT} == FOAM_ENSIGHT and len(got) == 3


def test_every_number_is_written_as_c_writes_it():
    rng = np.random.default_rng(7)
    hard = [0.0, -0.0, 1.0, -1.0, 9.99999999995e-3, 9.999999999949999e-3, 0.5, 2.5e-11, 1e-300, -4e120, 5e-324,
            1.00000000005, 1.000000000050001, 123456.789012345, 1e22, 1e23, 0.1, 0.3]
    x = np.concatenate([hard, rng.uniform(-1, 1, 4000), 10.0 ** rng.uniform(-12, 6, 4000)])
    x = x[[len(b"%.10e" % v) <= 17 for v in x]]           # (an exponent of three digits has no room in the file's lines)
    out = np.zeros((len(x), 17), np.uint8)
    FF._scientific(x, out)
    said = [bytes(r[r != 0]) for r in out]
    assert said == [b"%.10e" % v for v in x]


def test_a_cell_of_six_quads_that_is_no_hexahedron_is_written_as_a_polyhedron(tmp_path):
    # six four-cornered faces round two poles: the face count of a hexahedron, but no top over a base
    pm = tmp_path / "constant" / "polyMesh"
    pm.mkdir(parents=True)
    ring = np.arange(6) * np.pi / 3
    pts = [(0, 0, 1), (0, 0, -1)] + [(np.cos(a), np.sin(a), 0.2 * (-1) ** i) for i, a in enumerate(ring)]
    faces = [(0, 2 + i, 1, 2 + (i + 1) % 6) for i in range(6)]
    (pm / "points").write_text("\n8\n(\n" + "".join(f"({x} {y} {z})\n" for x, y, z in pts) + ")\n")
    (pm / "faces").write_text("\n6\n(\n" + "".join(f"4({' '.join(map(str, f))})\n" for f in faces) + ")\n")
    (pm / "owner").write_text("\n6\n(\n" + "0\n" * 6 + ")\n")
    (pm / "neighbour").write_text("\n0\n(\n)\n")
    m = CM.read_polymesh(pm)
    assert CM.kind_of_cells(m).tolist() == [0] and FF.true_kinds(m, ROOM).tolist() == [4]
    text = _bytes(FF.ensight(m, [], FF.true_kinds(m, ROOM)))
    assert b"nfaced" in text and b"hexa8" not in text


def test_a_zip_is_whole_the_same_twice_and_never_half_written(tmp_path):
    big = tmp_path / "a.bin"
    big.write_bytes(np.random.default_rng(1).integers(0, 4, 3 * FF._FILE_BLOCK // 2, np.uint8).tobytes())
    empty = tmp_path / "none.txt"
    empty.write_bytes(b"")

    def make(dest):
        return FF.write_zip(dest, [("in/a.bin", FF.of_file(big)), ("in/none.txt", FF.of_file(empty)),
                                   ("words", [lambda: b"one ", lambda: b"two"])], room_bytes=ROOM)
    n = make(tmp_path / "x.zip")
    make(tmp_path / "y.zip")
    assert (tmp_path / "x.zip").read_bytes() == (tmp_path / "y.zip").read_bytes() and (tmp_path / "x.zip").stat().st_size == n
    with zipfile.ZipFile(tmp_path / "x.zip") as zf:
        assert zf.testzip() is None and zf.namelist() == ["in/a.bin", "in/none.txt", "words"]
        assert zf.read("in/a.bin") == big.read_bytes() and zf.read("in/none.txt") == b"" and zf.read("words") == b"one two"

    def broken():
        raise OSError("the disk is full")
    with pytest.raises(OSError, match="full"):
        FF.write_zip(tmp_path / "z.zip", [("a", [lambda: b"x", broken])], room_bytes=ROOM)
    assert not list(tmp_path.glob("z.zip*"))
