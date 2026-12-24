# Responsibility: Pen test F-03 - a .3mf that zipfile cannot open (any exception) is refused at upload, never kept.
from __future__ import annotations

import io
import struct
import zipfile

import pytest

from meshpipeline.cad.ingest import upload_check
from meshpipeline.cad.ingest.sniff import sniff_format
from meshpipeline.cad.ingest.upload_check import check_upload


def _3mf_bytes() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", "<Types/>")
        zf.writestr("3D/3dmodel.model", "<model/>")
    return buf.getvalue()


def _with_future_zip_version(data: bytes) -> bytes:
    # "version needed to extract" in every central-directory record -> 7.5, which makes
    # zipfile raise NotImplementedError (the pen test's failopen.3mf)
    out = bytearray(data)
    at = out.find(b"PK\x01\x02")
    while at >= 0:
        out[at + 6:at + 8] = struct.pack("<H", 75)
        at = out.find(b"PK\x01\x02", at + 4)
    return bytes(out)


def test_the_crafted_archive_really_raises_not_implemented(tmp_path):
    p = tmp_path / "failopen.3mf"
    p.write_bytes(_with_future_zip_version(_3mf_bytes()))
    with pytest.raises(NotImplementedError):
        zipfile.ZipFile(p)


def test_a_future_zip_version_3mf_is_refused_not_raised(tmp_path):
    p = tmp_path / "failopen.3mf"
    p.write_bytes(_with_future_zip_version(_3mf_bytes()))
    assert sniff_format(p) is None          # never raises
    verdict = check_upload(p, ".3mf")
    assert not verdict.ok
    assert verdict.status == 422


def test_a_good_3mf_still_passes(tmp_path):
    p = tmp_path / "ok.3mf"
    p.write_bytes(_3mf_bytes())
    assert check_upload(p, ".3mf").ok


def test_the_3mf_refusal_catches_any_zipfile_exception(tmp_path, monkeypatch):
    p = tmp_path / "x.3mf"
    p.write_bytes(_3mf_bytes())

    def boom(*a, **k):
        raise NotImplementedError("zip file version 7.5")
    monkeypatch.setattr(upload_check.zipfile, "ZipFile", boom)
    said = upload_check._format_refusal(p, "3mf")
    assert said.startswith("This 3MF file cannot be read")


def test_checked_upload_refuses_an_archive_whose_check_raised(tmp_path, monkeypatch):
    from fastapi import HTTPException

    import meshpipeline.cad.ingest as ingest
    from meshpipeline.api.v1 import upload

    def boom(*a, **k):
        raise NotImplementedError("zip file version 7.5")
    monkeypatch.setattr(ingest, "check_upload", boom)
    p = tmp_path / "staged.3mf"
    p.write_bytes(_3mf_bytes())
    with pytest.raises(HTTPException) as err:
        upload.checked_upload(p, ".3mf")
    assert err.value.status_code == 422
    assert not p.exists()
