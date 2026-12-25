# Responsibility: Verify the run_python seccomp filter denies every socket path (x32 and io_uring
# included) and that the jail no longer exposes /proc.
from __future__ import annotations

import os
import platform
import struct
import subprocess
import sys

import pytest

from meshpipeline.sandbox import sandbox_exec as se


def _decode(prog: bytes) -> list[tuple[int, int, int, int]]:
    return [struct.unpack("HBBI", prog[i:i + 8]) for i in range(0, len(prog), 8)]


def test_program_denies_x32_io_uring_and_socket_family():
    ins = _decode(se._net_block_program())
    jeq_ks = {k for code, _jt, _jf, k in ins if code == 0x15}
    for nr in (41, 42, 49, 50, 288, 425, 426, 427, 101, 310, 311, 321, 272, 308):
        assert nr in jeq_ks, f"syscall {nr} is not filtered"
    assert any(code == 0x35 and k == se._X32_SYSCALL_BIT for code, _jt, _jf, k in ins)
    assert ins[-1] == (0x06, 0, 0, se._RET_ALLOW)
    assert len(ins) < 4096


def test_proc_is_not_granted():
    assert "/proc" not in se._RO_PATHS


_RUNNABLE = (se._SECCOMP_READY and se._LANDLOCK_READY and sys.platform.startswith("linux")
             and platform.machine() == "x86_64")


@pytest.mark.skipif(not _RUNNABLE, reason="needs the real seccomp + Landlock jail on x86_64 Linux")
def test_jailed_child_cannot_reach_denied_calls_or_parent_environ(tmp_path):
    code = (
        "import ctypes, os\n"
        "libc = ctypes.CDLL(None, use_errno=True)\n"
        "libc.syscall.restype = ctypes.c_long\n"
        "def call(nr, *a):\n"
        "    r = libc.syscall(ctypes.c_long(nr), *[ctypes.c_long(x) for x in a])\n"
        "    return r, ctypes.get_errno()\n"
        "print('socket', *call(41, 2, 1, 0))\n"
        "print('x32socket', *call(0x40000000 | 41, 2, 1, 0))\n"
        "print('io_uring', *call(425, 1, 0))\n"
        "try:\n"
        "    open('/proc/%d/environ' % os.getppid(), 'rb').read(1); print('environ open')\n"
        "except OSError:\n"
        "    print('environ closed')\n"
    )
    ws_fd = os.open(str(tmp_path), os.O_PATH | os.O_CLOEXEC | os.O_DIRECTORY)
    try:
        r = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), capture_output=True,
                           text=True, timeout=60,
                           preexec_fn=se.jail_preexec(require_seccomp=True, workspace_fd=ws_fd))
    finally:
        os.close(ws_fd)
    assert r.returncode == 0, r.stderr[-400:]
    lines = dict(line.split(" ", 1) for line in r.stdout.strip().splitlines())
    for name in ("socket", "x32socket", "io_uring"):
        assert lines[name] == "-1 1", f"{name} was not denied with EPERM: {lines[name]}"
    assert lines["environ"] == "closed"
