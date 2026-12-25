# Responsibility: Verify the case guard strips comments the way OpenFOAM tokenizes them, reads compressed
# dictionaries, scans mesh-file headers, and refuses shell/coded keywords.
from __future__ import annotations

import gzip
from pathlib import Path

import pytest

from meshpipeline.sandbox.foam_case_guard import scan_case_dicts


def _write(ws: Path, rel: str, data: str | bytes) -> None:
    p = ws / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data.encode() if isinstance(data, str) else data)


@pytest.mark.parametrize("text", [
    'a "//"; #calc "1";\n',                       # comment marker inside a string is not a comment
    'a "/*"; #calc "1"; b "*/";\n',
    'a "x\\"//"; #calc "1";\n',                   # escaped quote keeps the string open
    'code #{ int x; #};\n',                       # verbatim code block
    'functions { f { type coded; } }\n',
    'functions { f { type systemCall; executeCalls ( "x" ); } }\n',
    'allowSystemOperations 1;\n',
    'bc { type codedMixed; }\n',
])
def test_hidden_or_extended_constructs_refused(tmp_path, text):
    _write(tmp_path, "system/controlDict", text)
    assert scan_case_dicts(tmp_path) is not None, text


@pytest.mark.parametrize("text", ['a "x;\n', "a 1; /* never closed\n#calc \"1\";\n"])
def test_unterminated_string_or_comment_fails_closed(tmp_path, text):
    _write(tmp_path, "system/meshDict", text)
    reason = scan_case_dicts(tmp_path)
    assert reason is not None and "unterminated" in reason


def test_strings_with_slashes_and_real_comments_pass(tmp_path):
    _write(tmp_path, "system/meshDict",
           '/*--------------------------------*- C++ -*----------------------------------*\\\n'
           '\\*---------------------------------------------------------------------------*/\n'
           'surfaceFile "constant/triSurface/geom.stl"; // a path\n'
           'url "http://example/x"; /* note: #include in a comment */\n')
    assert scan_case_dicts(tmp_path) is None


def test_compressed_dictionary_is_scanned(tmp_path):
    _write(tmp_path, "system/controlDict.gz", gzip.compress(b'#calc "1";\n'))
    assert scan_case_dicts(tmp_path) is not None


def test_clean_compressed_dictionary_passes(tmp_path):
    _write(tmp_path, "system/controlDict.gz", gzip.compress(b"endTime 1;\n"))
    assert scan_case_dicts(tmp_path) is None


def test_compressed_dictionary_inflating_past_cap_refused(tmp_path):
    _write(tmp_path, "system/controlDict.gz", gzip.compress(b" " * (8 * 1024 * 1024 + 10)))
    reason = scan_case_dicts(tmp_path)
    assert reason is not None and "cap" in reason


def test_corrupt_gzip_refused(tmp_path):
    _write(tmp_path, "system/controlDict.gz", b"\x1f\x8bnot really gzip")
    assert scan_case_dicts(tmp_path) is not None


def test_compressed_geometry_stays_data(tmp_path):
    _write(tmp_path, "constant/triSurface/geom.stl.gz", gzip.compress(b"solid\x00#binary"))
    assert scan_case_dicts(tmp_path) is None


def test_polymesh_header_directive_refused(tmp_path):
    _write(tmp_path, "constant/polyMesh/boundary", 'FoamFile { version 2.0; }\n#calc "1";\n1 ( wall {} )\n')
    assert scan_case_dicts(tmp_path) is not None


def test_binary_polymesh_payload_after_header_is_ignored(tmp_path):
    _write(tmp_path, "constant/polyMesh/points",
           b'FoamFile { format binary; class vectorField; }\n3\n(\x00#calc"\x01\x02)\n')
    assert scan_case_dicts(tmp_path) is None


def test_feature_edge_obj_preview_is_geometry_not_a_dictionary(tmp_path):
    # surfaceFeatureExtract writes a Wavefront preview whose comment lines start with '#'
    _write(tmp_path, "constant/extendedFeatureEdgeMesh/body_edgeMesh.obj",
           "# Wavefront OBJ file written 2026-12-25\no body_edgeMesh\n\n# points : 2\nv 0 0 0\nv 1 0 0\nl 1 2\n")
    assert scan_case_dicts(tmp_path) is None


def test_feature_edge_emesh_header_directive_still_refused(tmp_path):
    _write(tmp_path, "constant/extendedFeatureEdgeMesh/body.eMesh",
           'FoamFile { version 2.0; }\n#include "/etc/x"\n')
    assert scan_case_dicts(tmp_path) is not None
