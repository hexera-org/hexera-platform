# Responsibility: Verify a child's output is drained to the end while the parent keeps only a bounded tail.
from __future__ import annotations

import subprocess
import sys

import pytest

from meshpipeline.sandbox.bounded_output import communicate_bounded


def _popen(code: str) -> subprocess.Popen:
    return subprocess.Popen([sys.executable, "-c", code], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)


def test_large_output_keeps_only_the_tail():
    code = ("import sys\n"
            "sys.stdout.write('x' * 5_000_000 + 'END')\n"
            "sys.stderr.write('e' * 3_000_000 + 'ERR')\n")
    out, err = communicate_bounded(_popen(code), timeout=60, cap=1024)
    assert len(out) == 1024 and out.endswith(b"END")
    assert len(err) == 1024 and err.endswith(b"ERR")


def test_small_output_and_stdin_round_trip():
    proc = _popen("import sys; d = sys.stdin.read(); print(d.upper()); sys.exit(3)")
    out, err = communicate_bounded(proc, timeout=60, input=b"hello")
    assert out.strip() == b"HELLO" and err == b"" and proc.returncode == 3


def test_timeout_calls_kill_and_raises():
    proc = _popen("import time\nwhile True: print('x' * 1000, flush=True)")
    killed = []

    def _kill():
        killed.append(True)
        proc.kill()

    with pytest.raises(subprocess.TimeoutExpired) as ei:
        communicate_bounded(proc, timeout=1.0, cap=4096, kill=_kill)
    assert killed and proc.returncode is not None
    assert ei.value.output is not None and len(ei.value.output) <= 4096
