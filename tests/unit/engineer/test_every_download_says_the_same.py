# Responsibility: EVERY DOWNLOAD OF ONE MESH SAYS THE SAME THING (live, 22 Dec 2026: two bolted plates in contact were one welded mesh in mesh.msh and right in the solver files): mesh.inp, .bdf, .cdb, .msh and .unv read back, and their nodes, elements, parts, what the parts share, the joints' sides, the faces and the named groups compared - contact, bonded and tied across a gap in one part, linear and quadratic, tetrahedra and hexahedra, one solid and four.
# Boundaries: the files as delivered (engines/fea_engineer.write_delivery); each is read by a small reader of its own here, never by the code that wrote it.
# Collaborates with: meshpipeline.engines.fea_assembly_msh, engines/fea_engineer_joints.py, engines/fea_assembly_deck.py, engines/fea_writers.py, tests/fea_readback.py.
from __future__ import annotations

import re
from dataclasses import dataclass, field

import numpy as np
import pytest
from tests.fea_readback import read_bdf, read_cdb

gmsh = pytest.importorskip("gmsh")

FORMATS = ("inp", "bdf", "cdb", "msh", "unv")
CONTROLS = [{"id": "C1", "op": "joints", "how": "bonded"}, {"id": "C2", "op": "joints", "how": "contact", "pairs": [["P1", "P2"]]},
            {"id": "C3", "op": "joints", "how": "tie", "gap_mm": 0.5, "pairs": [["P3", "P4"]]},
            {"id": "C4", "op": "group", "name": "load", "faces": []}, {"id": "C5", "op": "group", "name": "steel", "parts": ["P2", "P4"]},
            {"id": "C6", "op": "exports", "formats": ["unv"]}]


@dataclass
class Said:
    """What a file says: its nodes, each element's nodes, each part's elements, and named sets of nodes (faces, joints'
    sides, groups) - names in capitals, as Ansys writes them."""
    nodes: dict[int, tuple[float, ...]]
    elements: dict[int, frozenset[int]]
    parts: dict[int, set[int]]
    sets: dict[str, set[int]] = field(default_factory=dict)

    def of(self, part: int) -> set[int]:
        return set().union(*(self.elements[e] for e in self.parts[part]))


def _inp(path) -> Said:
    got, where, name = Said({}, {}, {}), "", ""
    for ln in path.read_text().splitlines():
        if ln.startswith("**"):
            continue
        if ln.startswith("*"):
            where = ln.split(",")[0]
            name = (re.search(r"(?:ELSET|NSET)=(\w+)", ln) or [None, ""])[1]
            if where == "*ELEMENT" and name.startswith("Part_"):
                got.parts[int(name[5:])] = set()
            if where == "*NSET":
                got.sets[name.upper()] = set()
            continue
        v = [x.strip() for x in ln.split(",") if x.strip()]
        if where == "*NODE":
            got.nodes[int(v[0])] = tuple(float(x) for x in v[1:4])
        elif where == "*ELEMENT":
            got.elements[int(v[0])] = frozenset(int(x) for x in v[1:])
            if name.startswith("Part_"):
                got.parts[int(name[5:])].add(int(v[0]))
        elif where == "*NSET" and all(x.isdigit() for x in v):
            got.sets[name.upper()] |= {int(x) for x in v}
        elif where == "*ELSET" and all(x.startswith("Part_") for x in v):
            got.sets[name.upper()] = {n for x in v for e in got.parts[int(x[5:])] for n in got.elements[e]}
    return got


def _bdf(path) -> Said:
    text, r = path.read_text(), read_bdf(path)
    got = Said(r.nodes, {e: frozenset(c) for e, c in r.elements.items()}, {})
    for e, p in re.findall(r"^CTETRA +(\d+) +(\d+)", text, re.M):
        got.parts.setdefault(int(p), set()).add(int(e))
    names = {int(k): n for k, n in re.findall(r"^\$ +(\d+) = (\w+)", text, re.M)}
    names |= {int(k): n for k, n in re.findall(r"(\d{6,}) \((?:slave, |master, )?(\w+)\)", text)}
    from meshpipeline.engines.gmsh.abaqus_deck import FACES, TET10_FACE_NODES
    if {len(c) for c in r.elements.values()} <= {4, 10}:
        for k, n in names.items():
            got.sets[n.upper()] = {r.elements[e][i] for e, lab in r.face_elements.get(f"Face_{k}", ())
                                   for i in (TET10_FACE_NODES if len(r.elements[e]) == 10 else FACES["tet"])[lab - 1]}
    for name, card, body in re.findall(r"^\$ group (\w+)[^\n]*\n(SET[13]) +\d+([^\n]*(?:\n\+[^\n]*)*)", text, re.M):
        ids = {int(v) for v in re.sub(r"\+|GRID", " ", body).split()}
        got.sets[name.upper()] = ids if card == "SET3" else {n for e in ids for n in r.elements[e]}
    return got


def _cdb(path) -> Said:
    text, r = path.read_text(), read_cdb(path)
    got = Said(r.nodes, {}, {})
    for m in re.finditer(r"^CMBLOCK,(\w+),(NODE|ELEM), *(\d+)[^\n]*\n[^\n]*\n((?:[ \d]+\n)+)", text, re.M):
        ids = {int(ln[k:k + 10]) for ln in m[4].splitlines() for k in range(0, len(ln.rstrip()), 10)}
        assert len(ids) == int(m[3])
        if m[2] == "NODE":
            got.sets[m[1]] = ids
        elif re.fullmatch(r"PART_\d+", m[1]):
            got.parts[int(m[1][5:])] = ids
            got.elements |= {e: frozenset(r.elements[e]) for e in ids}
        else:
            got.sets[m[1]] = {n for e in ids for n in r.elements[e]}
    return got


def _gmsh(path) -> Said:
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.open(str(path))
        tags, xyz, _p = gmsh.model.mesh.getNodes()
        got = Said(dict(zip(tags.tolist(), map(tuple, xyz.reshape(-1, 3).tolist()), strict=True)), {}, {})
        for d, g in gmsh.model.getPhysicalGroups():
            name, on = gmsh.model.getPhysicalName(d, g), set()
            for ent in gmsh.model.getEntitiesForPhysicalGroup(d, g):
                for et, els, nn in zip(*gmsh.model.mesh.getElements(d, ent), strict=True):
                    rows = nn.reshape(len(els), -1).tolist()
                    on |= {int(n) for row in rows for n in row}
                    if d == 3:
                        got.elements |= {int(e): frozenset(int(n) for n in row) for e, row in zip(els.tolist(), rows, strict=True)}
                        if re.fullmatch(r"Part_\d+", name):
                            got.parts.setdefault(int(name[5:]), set()).update(int(e) for e in els)
                    assert int(et) in (2, 9, 4, 11, 3, 5, 16, 17)
            if not re.fullmatch(r"Part_\d+|solid|free", name):
                got.sets[name.upper()] = on
    finally:
        gmsh.finalize()
    return got


def _unv(path) -> Said:
    """The I-DEAS file as text: 2411 nodes, 2412 elements, 2467 groups (by element, or by node)."""
    blocks, lines = {}, path.read_text().splitlines()
    marks = [i for i, ln in enumerate(lines) if ln.strip() == "-1"]
    for a, b in zip(marks[::2], marks[1::2], strict=True):
        blocks.setdefault(int(lines[a + 1]), []).append(lines[a + 2:b])
    got = Said({}, {}, {})
    for body in blocks[2411]:
        for h, xyz in zip(body[::2], body[1::2], strict=True):
            got.nodes[int(h.split()[0])] = tuple(float(v.replace("D", "E")) for v in xyz.split())
    every: dict[int, frozenset[int]] = {}
    for body in blocks[2412]:
        at = 0
        while at < len(body):
            e, kind, *_x, n = map(int, body[at].split())
            row = (n + 7) // 8
            assert e not in every, "an element is in the file once"
            every[e] = frozenset(int(v) for ln in body[at + 1:at + 1 + row] for v in ln.split())
            if kind >= 100:
                got.elements[e] = every[e]
            at += 1 + row
    for body in blocks.get(2467, []) + blocks.get(2477, []):
        at = 0
        while at < len(body):
            n, name = int(body[at].split()[-1]), body[at + 1].strip()
            v = [int(x) for ln in body[at + 2:at + 2 + (n + 1) // 2] for x in ln.split()]
            items = [(v[k], v[k + 1]) for k in range(0, len(v), 4)]
            els, nodes = {i for t, i in items if t == 8}, {i for t, i in items if t == 7}
            if re.fullmatch(r"Part_\d+", name):
                got.parts[int(name[5:])] = {e for e in els if e in got.elements} or got.parts.get(int(name[5:]), set())
            elif name not in ("solid", "free"):
                got.sets.setdefault(name.upper(), set()).update(nodes, *(every[e] for e in els))
            at += 2 + (n + 1) // 2
    return got


READ = {"inp": _inp, "bdf": _bdf, "cdb": _cdb, "msh": _gmsh, "unv": _unv}


def _deliver(ws, build, controls, order):
    from meshpipeline.engines.fea_engineer import write_delivery
    gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("part")
        # (the group "load" is the faces standing at these x: one end, and the two parts' faces in contact)
        build(gmsh.model.occ)
        at = [f"F{t}" for x in (0, 10) for _d, t in gmsh.model.getEntitiesInBoundingBox(x - .1, -1, -1, x + .1, 11, 11, 2)]
        controls = [{**c, "faces": at} if c.get("faces") == [] else c for c in controls]
        gmsh.model.mesh.generate(3)
        gmsh.model.mesh.setOrder(order)
        gmsh.option.setNumber("Mesh.SaveAll", 1)
        gmsh.write(str(ws / "built_mm.msh"))
    finally:
        gmsh.finalize()
    fig = write_delivery(ws, ws / "built_mm.msh", controls=controls, report="")
    return fig, {k: READ[k](ws / f"mesh.{k}") for k in FORMATS}


def _four(occ):
    """Four 10 mm boxes in a row: the first two and the next two touch, the last is 0.2 mm off."""
    boxes = [(3, occ.addBox(x, 0, 0, 10, 10, 10)) for x in (0, 10, 20, 30.2)]
    occ.fragment(boxes[:1], boxes[1:])
    occ.synchronize()
    gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)


@pytest.mark.parametrize("order", (1, 2))
def test_an_assembly_in_contact_bonded_and_tied_is_the_same_in_every_file(tmp_path, order):
    fig, got = _deliver(tmp_path, _four, CONTROLS, order)
    asm, inp = fig["fea"]["assembly"], got["inp"]
    assert asm["written"] == "assembly" and {j["kind"] for j in asm["joints"]} == {"bonded", "contact", "tie"}
    side = {(j["kind"], k): j[k].upper() for j in asm["joints"] for k in ("slave", "master")}
    for name, f in got.items():
        # the same nodes in the same places, the same elements on them, each part its own
        assert f.nodes.keys() == inp.nodes.keys() and len(f.nodes) == fig["nodes"], name
        assert np.allclose([f.nodes[n] for n in inp.nodes], list(inp.nodes.values()), rtol=0, atol=2e-9), name
        assert f.elements == inp.elements and len(f.elements) == fig["cells"], name
        assert f.parts == inp.parts and sorted(f.parts) == [1, 2, 3, 4], name
        # what the parts share: nothing in contact, nothing across the gap; bonded, their nodes
        assert not f.of(1) & f.of(2) and not f.of(3) & f.of(4) and len(f.of(2) & f.of(3)) > 8, name
        assert f.sets["LOAD"] == inp.sets["LOAD"] and f.sets["STEEL"] == inp.sets["STEEL"], name
        assert f.sets["LOAD"] & f.of(2) and len({f.nodes[n][0] for n in f.sets["LOAD"]}) == 2, name
    # both sides of each joint, in each file's own names for them
    short = {k: v.upper() for k, v in fig["fea"]["exports"]["unv"]["joint_sides"].items()}
    assert sorted(short.values()) == sorted(side.values()) and all(len(k) <= 8 for k in short)
    for name in side.values():
        assert got["msh"].sets[name] == got["bdf"].sets[name] == inp.sets[name], name
        assert got["unv"].sets[next(k for k, v in short.items() if v == name).upper()] == inp.sets[name], name
    a, b = (inp.sets[side["contact", k]] for k in ("slave", "master"))
    assert not a & b and sorted(np.round([inp.nodes[n] for n in a], 9).tolist()) == sorted(np.round([inp.nodes[n] for n in b], 9).tolist())
    # every face of every part
    faces = {n for n in inp.sets if re.fullmatch(r"PART_\d+_FACE_\d+", n)}
    assert len(faces) == 24 and all(got[f].sets[n] == inp.sets[n] for f in ("bdf", "cdb", "msh") for n in faces)


def test_parts_in_contact_along_a_line_alone_do_not_share_its_nodes(tmp_path):
    """Two parts touching along one edge and opening to 0.3 mm (a roller on its race): no face is shared, but the edge is."""
    def leaning(occ):
        base = occ.addBox(0, 0, 0, 10, 10, 10)
        points = [occ.addPoint(x, 0, z) for x, z in ((0, 10), (10, 10.3), (10, 20), (0, 20))]
        flat = occ.addPlaneSurface([occ.addCurveLoop([occ.addLine(a, b) for a, b in zip(points, points[1:] + points[:1], strict=True)])])
        top = [t for d, t in occ.extrude([(2, flat)], 0, 10, 0) if d == 3]
        occ.fragment([(3, base)], [(3, top[0])])
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 3.0)
    controls = [{"id": "C1", "op": "joints", "how": "contact", "gap_mm": 0.5}, CONTROLS[-1]]
    fig, got = _deliver(tmp_path, leaning, controls, 1)
    assert [j["kind"] for j in fig["fea"]["assembly"]["joints"]] == ["contact"]
    for name, f in got.items():
        assert len(f.nodes) == fig["nodes"] and not f.of(1) & f.of(2), name
    line = [{n for n in got["inp"].of(p) if got["inp"].nodes[n][0] == 0 and abs(got["inp"].nodes[n][2] - 0.01) < 1e-9} for p in (1, 2)]
    assert len(line[0]) == len(line[1]) > 2


def test_one_solid_is_the_same_in_every_file(tmp_path):
    def plate(occ):
        occ.cut([(3, occ.addBox(0, 0, 0, 20, 20, 6))], [(3, occ.addCylinder(10, 10, 0, 0, 0, 6, 3))])
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
    fig, got = _deliver(tmp_path, plate, [{"id": "C1", "op": "group", "name": "held", "faces": ["F1", "F7"]}, CONTROLS[-1]], 2)
    inp = got["inp"]
    for name in ("bdf", "cdb", "msh", "unv"):
        f = got[name]
        assert len(f.nodes) == len(inp.nodes) == fig["nodes"], name
        if name != "cdb":                               # (one solid has no element component there)
            assert len(f.elements) == len(inp.elements) == fig["cells"], name
    at = {n: tuple(np.round(p, 8)) for n, p in inp.nodes.items()}
    for f in (got["msh"], got["unv"]):
        assert {tuple(np.round(f.nodes[n], 8)) for n in f.sets["HELD"]} == {at[n] for n in inp.sets["HELD"]}
    assert {n for n in got["msh"].sets if n.startswith("FACE_")} == {n for n in inp.sets if n.startswith("FACE_")}


def test_two_parts_of_hexahedra_stay_one_mesh_in_every_file(tmp_path):
    def bars(occ):
        base = occ.addRectangle(0, 0, 0, 10, 10)
        first = occ.extrude([(2, base)], 0, 0, 8, numElements=[3], recombine=True)
        occ.extrude([first[0]], 0, 0, 6, numElements=[2], recombine=True)
        occ.synchronize()
        gmsh.option.setNumber("Mesh.MeshSizeMax", 4.0)
        gmsh.option.setNumber("Mesh.RecombineAll", 1)
        gmsh.option.setNumber("Mesh.Algorithm", 8)
    fig, got = _deliver(tmp_path, bars, [CONTROLS[1], CONTROLS[-1]], 1)
    assert fig["fea"]["assembly"]["written"] == "one mesh"
    assert {len(f.nodes) for f in got.values()} == {fig["nodes"]}
    assert len(got["msh"].elements) == len(got["inp"].elements) == len(got["unv"].elements) == fig["cells"]
    assert len(got["msh"].sets["VOLUME_1"]) + len(got["msh"].sets["VOLUME_2"]) > fig["nodes"]        # (they share theirs)


def test_the_view_and_a_faces_size_take_each_face_once(tmp_path):
    from meshpipeline.engines import mark_measure as MM
    from meshpipeline.engines.gmsh.viewer_surface import read_msh
    seen = {}
    for how in ("bonded", "contact"):
        ws = tmp_path / how
        ws.mkdir()
        _deliver(ws, _four, [{"id": "C1", "op": "joints", "how": how}, CONTROLS[-1]], 2)
        view, whole = read_msh(ws, by_face=True), read_msh(ws)
        seen[how] = ({n: len(p) for n, p in view["patches"]}, [(n, len(p)) for n, p in whole["patches"]],
                     {k: len(v) for k, v in MM.surface(ws)["faces"].items()})
    assert seen["bonded"] == seen["contact"] and [n for n, _k in seen["contact"][1]] == ["free"]
    assert seen["contact"][0] == seen["contact"][2] and all(re.fullmatch(r"Face_\d+", n) for n in seen["contact"][0])


def test_a_msh_that_cannot_be_written_leaves_the_one_mesh_file_and_says_so(tmp_path, monkeypatch):
    from meshpipeline.engines import fea_assembly_msh as AM

    def broken(*_a, **_k):
        raise RuntimeError("no gmsh today")
    monkeypatch.setattr(AM, "write", broken)
    fig, got = _deliver(tmp_path, _four, CONTROLS, 1)
    asm = fig["fea"]["assembly"]
    assert asm["written"] == "assembly" and any("no gmsh today" in n and "one-mesh" in n for n in asm["notes"])
    assert len(got["msh"].nodes) == len(got["unv"].nodes) < len(got["inp"].nodes) == fig["nodes"]
    assert got["msh"].sets["LOAD"] and "VOLUME_4" in got["msh"].sets
