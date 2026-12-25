# Responsibility: Reading an uploaded geometry file costs a bounded amount whatever the file holds - DTDs refused in every XML part, placements and JSON bounded, scans linear.
from __future__ import annotations

import io
import json
import time
import zipfile
from types import SimpleNamespace

import pytest

from meshpipeline.cad.ingest import limits
from meshpipeline.cad.ingest.surface import SurfaceError
from meshpipeline.cad.ingest.xml_prolog import MAX_PROLOG_BYTES, dtd_refusal

_NS = "http://schemas.microsoft.com/3dmanufacturing/core/2015/02"
_TRI = ('<mesh><vertices><vertex x="0" y="0" z="0"/><vertex x="1" y="0" z="0"/>'
        '<vertex x="0" y="1" z="0"/></vertices><triangles><triangle v1="0" v2="1" v3="2"/>'
        '</triangles></mesh>')


def _write_3mf(path, model: str, extra: dict[str, str] | None = None) -> None:
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("3D/3dmodel.model", model)
        for name, data in (extra or {}).items():
            zf.writestr(name, data)


def _model(resources: str, build: str, prolog: str = '<?xml version="1.0"?>') -> str:
    return (f'{prolog}<model unit="millimeter" xmlns="{_NS}"><resources>{resources}</resources>'
            f'<build>{build}</build></model>')


# the parser's own DTD check

def test_a_dtd_behind_a_long_comment_is_still_seen():
    doc = b'<?xml version="1.0"?><!--' + b"x" * 20_000 + b'--><!DOCTYPE m [<!ENTITY a "b">]><m/>'
    assert "DTD" in dtd_refusal(doc)
    assert "DTD" in dtd_refusal(io.BytesIO(doc))


def test_a_plain_document_passes_and_reads_only_its_prolog():
    assert dtd_refusal(b'<?xml version="1.0"?><!-- hi --><model a="1"><x/></model>') == ""
    # the check stops at the first element: what follows, valid or not, is never looked at
    assert dtd_refusal(b"<model>" + b"<<<<" * 10) == ""


def test_a_prolog_past_the_limit_or_not_xml_is_refused():
    assert dtd_refusal(b"<!--" + b"x" * (MAX_PROLOG_BYTES + 10) + b"--><m/>")
    assert dtd_refusal(b"")
    assert dtd_refusal(b"\x00\x01 not xml")


# 3MF

def test_a_3mf_model_declaring_entities_past_its_first_bytes_is_refused(tmp_path):
    from meshpipeline.cad.ingest.readers import read_3mf

    prolog = '<?xml version="1.0"?><!--' + "x" * 10_000 + '--><!DOCTYPE model [<!ENTITY a "b">]>'
    p = tmp_path / "dtd.3mf"
    _write_3mf(p, _model(f'<object id="1" type="model">{_TRI}</object>', '<item objectid="1"/>',
                         prolog))
    with pytest.raises(SurfaceError, match="DTD"):
        read_3mf(p)


def test_a_3mf_relationship_part_declaring_entities_is_refused(tmp_path):
    from meshpipeline.cad.ingest.readers import read_3mf

    p = tmp_path / "rels.3mf"
    _write_3mf(p, _model(f'<object id="1" type="model">{_TRI}</object>', '<item objectid="1"/>'),
               {"_rels/.rels": '<!DOCTYPE r [<!ENTITY a "b">]><Relationships>&a;</Relationships>'})
    with pytest.raises(SurfaceError, match="DTD"):
        read_3mf(p)


def test_a_3mf_other_model_part_declaring_entities_is_refused(tmp_path):
    from meshpipeline.cad.ingest.readers import read_3mf

    prod = "http://schemas.microsoft.com/3dmanufacturing/production/2015/06"
    root = (f'<?xml version="1.0"?><model unit="millimeter" xmlns="{_NS}" xmlns:p="{prod}">'
            '<resources><object id="1" type="model"><components>'
            '<component objectid="1" p:path="/3D/other.model"/></components></object>'
            '</resources><build><item objectid="1"/></build></model>')
    other = _model(f'<object id="1" type="model">{_TRI}</object>', "",
                   '<?xml version="1.0"?><!DOCTYPE model [<!ENTITY a "b">]>')
    p = tmp_path / "parts.3mf"
    _write_3mf(p, root, {"3D/other.model": other})
    with pytest.raises(SurfaceError, match="DTD"):
        read_3mf(p)


def test_a_plain_3mf_still_reads(tmp_path):
    from meshpipeline.cad.ingest.readers import read_3mf

    p = tmp_path / "ok.3mf"
    _write_3mf(p, _model(f'<object id="1" type="model" name="tri">{_TRI}<junk/><junk/></object>',
                         '<item objectid="1"/>'),
               {"_rels/.rels": '<Relationships xmlns="http://schemas.openxmlformats.org/package/'
                               '2006/relationships"><Relationship Target="/3D/3dmodel.model" '
                               'Id="r0" Type="http://schemas.microsoft.com/3dmanufacturing/'
                               '2013/01/3dmodel"/></Relationships>'})
    out = read_3mf(p)
    assert len(out.triangles) == 1 and out.names == ["tri"]


def test_components_of_empty_meshes_placed_over_and_over_are_not_walked(tmp_path):
    from meshpipeline.cad.ingest.readers import read_3mf

    objs = [f'<object id="1" type="model">{_TRI}</object>',
            '<object id="2" type="model"><mesh><vertices/><triangles/></mesh></object>']
    for i in range(3, 12):          # object i places object i-1 ten times: 10^9 empty placements
        objs.append(f'<object id="{i}" type="model"><components>'
                    + f'<component objectid="{i - 1}"/>' * 10 + "</components></object>")
    p = tmp_path / "empty_fanout.3mf"
    _write_3mf(p, _model("".join(objs), '<item objectid="1"/><item objectid="11"/>'))
    t0 = time.time()
    out = read_3mf(p)
    assert len(out.triangles) == 1
    assert time.time() - t0 < 5


def test_too_many_placements_are_refused(monkeypatch):
    import numpy as np

    from meshpipeline.cad.ingest import readers

    tri = (np.zeros((3, 3)), np.array([[0, 1, 2]]))
    models = {"m": {"objects": {"1": {"name": "", "mesh": tri, "components": []},
                                "2": {"name": "", "mesh": None,
                                      "components": [{"objectid": "1", "transform": np.eye(4),
                                                      "path": ""}] * 50}}}}
    with pytest.raises(SurfaceError, match="components"):
        readers._instance_3mf(models.get, "m", "m", "2", np.eye(4), depth=0, visits=[10])


# COLLADA

def test_a_collada_file_is_checked_by_the_parser_too(tmp_path):
    from meshpipeline.cad.ingest.collada import file_refusal

    ok = tmp_path / "ok.dae"
    ok.write_bytes(b'<?xml version="1.0"?><COLLADA xmlns="http://www.collada.org/2005/11/'
                   b'COLLADASchema" version="1.4.1"><asset/></COLLADA>')
    assert file_refusal(ok) == ""
    bad = tmp_path / "bad.dae"
    bad.write_bytes(b'<?xml version="1.0"?><!DOCTYPE COLLADA [<!ENTITY a "b">]><COLLADA/>')
    assert file_refusal(bad)


# glTF

def _glb(doc: bytes) -> bytes:
    return b"glTF" + (2).to_bytes(4, "little") + (20 + len(doc)).to_bytes(4, "little") + \
        len(doc).to_bytes(4, "little") + b"JSON" + doc


def test_gltf_json_nested_past_the_parser_is_refused_not_raised():
    doc = b"[" * 200_000 + b"]" * 200_000
    assert "not valid" in limits.gltf_refusal(doc)
    assert "not valid" in limits.gltf_refusal(_glb(doc))


def test_gltf_json_of_too_many_values_is_refused_before_parsing():
    doc = b'{"meshes":[' + b"[]," * (limits.MAX_GLTF_JSON_VALUES + 1) + b"[]]}"
    assert "values" in limits.gltf_refusal(doc)


def test_a_glb_json_chunk_past_the_limit_is_refused(monkeypatch):
    monkeypatch.setattr(limits, "MAX_GLTF_JSON_BYTES", 16)
    doc = json.dumps({"meshes": [{"name": "x" * 40}]}).encode()
    assert "larger" in limits.gltf_refusal(_glb(doc))


def test_an_ordinary_gltf_json_still_passes():
    doc = json.dumps({"meshes": [{"primitives": []}], "buffers": [{"uri": "data:,"}]}).encode()
    assert limits.gltf_refusal(doc) == ""
    assert limits.gltf_refusal(_glb(doc)) == ""


# Rhino blocks

def test_nested_rhino_blocks_are_refused_past_the_placement_limit():
    from meshpipeline.cad.ingest import rhino_cad

    class InstanceReference:
        def __init__(self, idef):
            self.ParentIdefId = idef
            self.Xform = 1

    def obj(oid, geom, in_def):
        return SimpleNamespace(Geometry=geom, Attributes=SimpleNamespace(
            Id=oid, IsInstanceDefinitionObject=in_def))

    objects, idefs = [], []
    for level in range(9):          # each block places the next ten times
        members = [f"o{level}-{k}" for k in range(10)]
        objects += [obj(m, InstanceReference(f"d{level + 1}"), True) for m in members]
        idefs.append(SimpleNamespace(Id=f"d{level}", GetObjectIds=lambda m=members: m))
    objects += [obj(f"top{k}", InstanceReference("d0"), False) for k in range(10)]
    model = SimpleNamespace(Objects=objects, InstanceDefinitions=idefs)
    fake = SimpleNamespace(InstanceReference=InstanceReference)
    t0 = time.time()
    with pytest.raises(rhino_cad.RhinoCadError, match="blocks"):
        list(rhino_cad._placed_objects(model, fake))
    assert time.time() - t0 < 10
