# Every program of ours calculates alike on every processor (meshpipeline/__init__): numpy's and scipy's own copies of OpenBLAS, here,
# in a child program and in the locked room of Opus's scripts.
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import meshpipeline

ASK = """
import ctypes
import %s
import numpy, scipy.linalg
seen = {}
for line in open("/proc/self/maps"):
    path = line.split()[-1]
    if "openblas" in path and path not in seen:
        lib = ctypes.CDLL(path)
        for name in ("openblas_get_corename", "openblas_get_corename64_", "scipy_openblas_get_corename"):
            if hasattr(lib, name):
                ask = getattr(lib, name)
                ask.restype = ctypes.c_char_p
                seen[path] = ask().decode()
                break
print(*seen.values())
"""


def _cpu(tmp_path: Path, flags: str) -> str:
    (tmp_path / "cpuinfo").write_text(f"processor : 0\nflags\t\t: fpu {flags} sse2\n")
    return str(tmp_path / "cpuinfo")


@pytest.mark.parametrize("flags, set_before, got", [("avx2 fma", None, "Haswell"), ("avx", None, None), ("avx2 fma", "Zen", "Zen")])
def test_one_code_where_the_processor_has_its_instructions(tmp_path, monkeypatch, flags, set_before, got):
    monkeypatch.delenv("OPENBLAS_CORETYPE", raising=False)
    if set_before:
        monkeypatch.setenv("OPENBLAS_CORETYPE", set_before)
    meshpipeline._one_arithmetic(_cpu(tmp_path, flags))
    assert os.environ.get("OPENBLAS_CORETYPE") == got
    monkeypatch.delenv("OPENBLAS_CORETYPE", raising=False)
    meshpipeline._one_arithmetic(str(tmp_path / "none"))                 # (not to be read: its own choice stays)
    assert "OPENBLAS_CORETYPE" not in os.environ


@pytest.mark.skipif(not Path("/proc/self/maps").exists() or " avx2 " not in Path("/proc/cpuinfo").read_text(), reason="another processor")
def test_numpys_and_scipys_own_copies_take_it_in_a_child_program():
    from meshpipeline.sandbox.safe_exec import scrubbed_subprocess_env
    env = {k: v for k, v in scrubbed_subprocess_env().items() if k != "OPENBLAS_CORETYPE"}
    out = subprocess.run([sys.executable, "-c", ASK % "meshpipeline"], env=env, capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and out.stdout.split() and set(out.stdout.split()) == {"Haswell"}, out.stdout + out.stderr


def test_opus_scripts_get_it_too(tmp_path, monkeypatch):
    from meshpipeline.sandbox import picture_jail
    monkeypatch.setenv("OPENBLAS_CORETYPE", "Haswell")
    assert picture_jail._env(tmp_path)["OPENBLAS_CORETYPE"] == "Haswell"
    monkeypatch.delenv("OPENBLAS_CORETYPE")
    assert "OPENBLAS_CORETYPE" not in picture_jail._env(tmp_path)
