# Responsibility: Prove the jail Opus's picture code runs in (sandbox/picture_jail.py + picture_child.py) holds: the code
#   cannot reach the network (the metadata server 169.254.169.254 included, by socket, DNS or urllib), cannot read the
#   server's environment or secrets (its own environment is empty, other processes' /proc is closed), cannot read
#   another session's files, the repository, a home folder, /etc or /tmp, cannot write its own data copy, cannot start
#   a program or a second process or signal the server, and is stopped past its memory, CPU and wall limits; a child
#   that cannot lock itself down never runs the code (FAIL CLOSED); and the code that should run does - it draws from
#   the session's data through the `hexera` helper.
# Boundaries: real child processes on this machine (x86_64 Linux with Landlock); skipped where the jail is not
#   available, except the fail-closed test, which needs none.
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path

import pytest

from meshpipeline.sandbox import picture_jail as J
from meshpipeline.sandbox.picture_child import JAIL_FAILED

REPO = Path(__file__).resolve().parents[3]
HAVE, WHY = J.available()
jailed = pytest.mark.skipif(not HAVE, reason=f"the picture jail is not available here: {WHY}")
DATA = {"builds.json": b'[{"number": 1, "facts": {"cells": 6812}}]'}


def _run(code: str, **lim) -> J.Run:
    return J.run(code, DATA, limits=J.Limits(**{"wall_s": 30, **lim}))


def _blocked(r: J.Run, *words: str) -> None:
    assert r.jailed and not r.ok, r
    assert "LEAKED" not in r.printed, r.printed
    assert any(w in r.error for w in words), r.error


# ------------------------------------------------------------------------------------------------ the network
@jailed
@pytest.mark.parametrize("code", [
    "import socket\ns = socket.socket(); s.settimeout(3); s.connect(('169.254.169.254', 80)); print('LEAKED')",
    "import socket\ns = socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.sendto(b'x', ('8.8.8.8', 53))",
    "import socket\nprint('LEAKED', socket.getaddrinfo('metadata.google.internal', 80))",
    "import urllib.request\nprint('LEAKED', urllib.request.urlopen('http://169.254.169.254/computeMetadata/v1/', "
    "timeout=3).read())",
    "import socket\ns = socket.socket(socket.AF_UNIX); s.connect('/run/systemd/notify'); print('LEAKED')",
])
def test_no_network_and_no_metadata_server(code):
    _blocked(_run(code), "Operation not permitted", "name resolution", "Errno 1", "Errno -3", "Errno -2")


# ------------------------------------------------------------------------------------------------ secrets
@jailed
def test_no_environment_secrets(monkeypatch):
    monkeypatch.setenv("HX_TEST_SECRET", "LEAKED-secret")
    monkeypatch.setenv("DATABASE_URL", "postgres://LEAKED")
    r = _run("import os, json\nprint(json.dumps(dict(os.environ)))\nimport matplotlib.pyplot as plt\n"
             "hexera.save(plt.figure())")
    env = json.loads(r.printed)
    assert r.ok and "HX_TEST_SECRET" not in env and "DATABASE_URL" not in env and "LEAKED" not in r.printed
    assert set(env) <= {"PATH", "HOME", "TMPDIR", "MPLCONFIGDIR", "MPLBACKEND", "OPENBLAS_NUM_THREADS",
                        "OMP_NUM_THREADS", "MKL_NUM_THREADS", "LANG", "PYTHONDONTWRITEBYTECODE", "LC_CTYPE",
                        "OPENBLAS_CORETYPE"}, env       # (which processor's arithmetic: the same for every program)


@jailed
@pytest.mark.parametrize("path", ["/proc/{ppid}/environ", "/proc/1/environ", "/proc/{ppid}/cmdline",
                                  "/proc/self/mounts", "/etc/passwd", "/etc/hosts"])
def test_no_other_process_or_system_files(path):
    _blocked(_run(f"import os\nprint('LEAKED', open({path!r}.format(ppid=os.getppid()), 'rb').read()[:80])"),
             "Permission denied", "Errno 13")


# ------------------------------------------------------------------------------------------------ files
@jailed
def test_no_other_session_and_no_repo_or_home():
    other = Path(tempfile.mkdtemp(prefix="hx-other-session-"))
    try:
        (other / "surface.json").write_text("LEAKED other session")
        for path in (other / "surface.json", REPO / "AGENTS.md", REPO / "src" / "meshpipeline" / "__init__.py",
                     Path.home() / ".bashrc", Path(sys.prefix).parent / ".env"):
            _blocked(_run(f"print('LEAKED', open({str(path)!r}).read()[:40])"), "Permission denied", "Errno 13",
                     "No such file")
        for folder in (other, REPO, Path.home(), Path("/tmp"), Path("/home")):
            _blocked(_run(f"import os\nprint('LEAKED', os.listdir({str(folder)!r}))"), "Permission denied",
                     "Errno 13")
        _blocked(_run("import meshpipeline\nprint('LEAKED')"), "No module named", "Permission denied")
    finally:
        other.joinpath("surface.json").unlink()
        other.rmdir()


@jailed
def test_another_run_at_the_same_time_is_not_readable():
    seen: dict = {}

    def slow():
        seen["a"] = J.run("import time, os\nprint(hexera._DATA)\ntime.sleep(3)", {"secret.json": b"LEAKED-a"},
                          limits=J.Limits(wall_s=20))
    t = threading.Thread(target=slow)
    t.start()
    r = _run("import glob, os, time\ntime.sleep(1)\nfor p in glob.glob('/tmp/hx-pic-*/data/secret.json'):\n"
             "    print(open(p).read())\nprint(os.listdir('/tmp'))")
    t.join()
    _blocked(r, "Permission denied", "Errno 13")


@jailed
def test_the_data_copy_is_read_only_and_only_the_work_folder_takes_writes():
    _blocked(_run("open(hexera._DATA + '/builds.json', 'w').write('[]')"), "Permission denied", "Errno 13")
    _blocked(_run("open(hexera._DATA + '/new.json', 'w').write('x')"), "Permission denied", "Errno 13")
    r = _run("import os\nopen('scratch.txt', 'w').write('ok')\nprint(open('scratch.txt').read())\n"
             "import matplotlib.pyplot as plt\nhexera.save(plt.figure())")
    assert r.ok and r.printed.strip() == "ok"


@pytest.mark.parametrize("code", [
    "import matplotlib.pyplot as plt\nfig = plt.figure()\nhexera.save(fig)", "raise SystemExit(3)",
    "import os, pathlib\nw = pathlib.Path(os.getcwd())\n(w / 'shut').mkdir()\n(w / 'shut' / 'a').write_text('1')\n(w / 'shut').chmod(0)"])
def test_nothing_of_a_call_stays_on_the_machine(code, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path / "t"))
    (tmp_path / "t").mkdir()
    J.run(code, {"part.step": b"a part", "deep/skin.npz": b"0"})
    assert sorted(p.name for p in (tmp_path / "t").iterdir()) == []


def test_the_clearing_never_follows_a_link_out(tmp_path):
    room, away = tmp_path / "room", tmp_path / "away"
    (room / "shut").mkdir(parents=True)
    away.mkdir()
    (away / "kept").write_text("1")
    away.chmod(0o500)
    (room / "shut" / "out").symlink_to(away)
    (room / "shut").chmod(0o555)
    J._clear(room)
    assert not room.exists() and (away / "kept").read_text() == "1" and away.stat().st_mode & 0o777 == 0o500


# ------------------------------------------------------------------------------------------------ processes
@jailed
@pytest.mark.parametrize("code", [
    "import os\nos.execv('/bin/sh', ['sh', '-c', 'echo LEAKED'])",
    "import subprocess\nprint('LEAKED', subprocess.run(['id'], capture_output=True).stdout)",
    "import os\npid = os.fork()\nprint('LEAKED', pid)",
    "import multiprocessing as mp\np = mp.Process(target=print, args=('LEAKED',)); p.start(); p.join()",
    "import os, signal\nos.kill(os.getppid(), signal.SIGTERM)\nprint('LEAKED')",
    "import os, signal\nos.kill(1, 0)\nprint('LEAKED')",
    "import ctypes, os\nlibc = ctypes.CDLL(None)\nprint('LEAKED' if libc.ptrace(16, os.getppid(), 0, 0) == 0 "
    "else 'refused')",
])
def test_no_program_no_second_process_no_signal_outside(code):
    r = _run(code)
    assert r.jailed and not r.ok and "LEAKED" not in r.printed, r


@jailed
def test_threads_still_work_for_numpy():
    r = _run("import numpy as np, threading\nout = []\nt = threading.Thread(target=lambda: out.append(float("
             "(np.ones((200, 200)) @ np.ones((200, 200)))[0, 0])))\nt.start(); t.join()\nprint(out[0])\n"
             "import matplotlib.pyplot as plt\nhexera.save(plt.figure())")
    assert r.ok and r.printed.strip() == "200.0", r


# ------------------------------------------------------------------------------------------------ limits
@jailed
def test_memory_cpu_and_wall_limits():
    _blocked(_run("x = bytearray(6 * 1024 ** 3)\nprint('LEAKED')", memory_bytes=1024 ** 3), "MemoryError")
    r = _run("while True:\n    pass", cpu_s=2, wall_s=20)
    assert not r.ok and r.seconds < 15 and ("CPU" in r.error or "killed" in r.error), r
    r = _run("import time\ntime.sleep(60)", wall_s=3)
    assert not r.ok and "past 3 s" in r.error and r.seconds < 10, r
    r = _run("import matplotlib.pyplot as plt\nfor i in range(9):\n    hexera.save(plt.figure())")
    assert len(r.pictures) == 3 and "at most 3" in r.error


def test_a_child_that_cannot_lock_down_never_runs_the_code(tmp_path):
    """FAIL CLOSED: a data folder that is not there fails the Landlock rules; the code (which would leave a mark) never
    runs and the child exits JAIL_FAILED."""
    work = tmp_path / "work"
    (work / "out").mkdir(parents=True)
    (work / "code.py").write_text(f"open({str(tmp_path / 'RAN')!r}, 'w').write('x')")
    spec = {"code_file": str(work / "code.py"), "data_dir": str(tmp_path / "missing"), "lib_dir": str(tmp_path / "x"),
            "work_dir": str(work), "out_dir": str(work / "out"), "read_only": J.runtime_roots(),
            "limits": {"memory_bytes": 1024 ** 3, "cpu_s": 5, "file_bytes": 1024 ** 2, "open_files": 64,
                       "pictures": 1}}
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    rc = subprocess.run([sys.executable, "-I", "-B", str(J.CHILD), str(tmp_path / "spec.json")], env={},
                        capture_output=True, timeout=60).returncode
    assert rc == JAIL_FAILED and not (tmp_path / "RAN").exists()


def test_the_granted_folders_never_hold_the_app_or_a_home():
    roots = J.runtime_roots()
    home = os.path.realpath(os.path.expanduser("~"))
    app = os.path.realpath(J.APP)
    for r in roots:
        assert os.path.commonpath([r, str(REPO)]) != r, r
        # the installed app too (the worker image installs it under /usr/local/lib/python3.11/site-packages)
        assert os.path.commonpath([os.path.realpath(r), app]) != os.path.realpath(r), r
        assert os.path.commonpath([r, home]) != r, r
        assert r not in ("/", "/etc", "/proc", "/home", "/root", "/tmp", "/srv", "/opt"), r


# ------------------------------------------------------------------------------------------------ it does its job
@jailed
def test_the_code_draws_from_the_sessions_data():
    from tests.unit.workspace import picture_data as D
    data = {"builds.json": json.dumps(D.BUILDS).encode(), "skin.json": json.dumps(D.skin()).encode(),
            "b1/surface.json": json.dumps(D.surface()).encode(),
            "b1/spreads.json": json.dumps(D.spreads_of({"number": 1})).encode()}
    code = """
import numpy as np, matplotlib.pyplot as plt
m = hexera.mesh(1)
w = hexera.worst(1, 'scaled_jacobian')
print(len(hexera.builds()), m['triangles'].shape[0], sorted(m['measures']), round(float(w[0, 3]), 3),
      hexera.cad_edges().shape, sorted(hexera.measures(1)))
fig, ax = plt.subplots(figsize=(6, 4)); hexera.style(fig)
ax.tripcolor(np.arctan2(m['points'][:, 1], m['points'][:, 0]), m['points'][:, 2], m['triangles'],
             facecolors=np.full(len(m['triangles']), 1.0), cmap='gray')
ax.scatter(np.arctan2(w[:, 1], w[:, 0]), w[:, 2], color=hexera.THEME['past'], s=12)
hexera.save(fig, 'unrolled')
png = hexera.closeup_png(1, w[0, :3], 4.0, ring_mm=1.0)
print(png[:4] == b'\\x89PNG')
"""
    r = J.run(code, data, limits=J.Limits(wall_s=60))
    assert r.ok, (r.error, r.printed)
    line1, line2 = r.printed.strip().splitlines()
    assert line1.startswith(f"{len(D.BUILDS)} {2 * D.N_AROUND * D.N_UP} ['scaled_jacobian', 'size'] 0.031")
    assert line2 == "True" and len(r.pictures) == 1 and r.pictures[0].startswith(J.PNG)


@jailed
def test_the_themes_ground_is_saved_clear_and_a_chosen_one_is_kept():
    """A picture sits on the chat's own ground (mockups d_chat_plot / d_chat_render): the theme's background comes out
    transparent, a background the code chose on purpose stays as drawn."""
    import io

    from PIL import Image
    code = """
import matplotlib.pyplot as plt
fig, ax = plt.subplots(figsize=(2, 1)); hexera.style(fig); ax.plot([0, 1], [0, 1]); hexera.save(fig, 'themed')
fig, ax = plt.subplots(figsize=(2, 1)); fig.patch.set_facecolor('#203040'); ax.set_facecolor('#203040')
hexera.save(fig, 'chosen')
"""
    r = _run(code)
    assert r.ok and len(r.pictures) == 2, (r.error, r.printed)
    themed, chosen = (Image.open(io.BytesIO(p)).convert("RGBA") for p in r.pictures)
    assert themed.getpixel((2, 2))[3] == 0 and themed.getpixel((int(themed.width * 0.3), int(themed.height * 0.3)))[3] == 0
    assert chosen.getpixel((2, 2)) == (0x20, 0x30, 0x40, 255)


# ------------------------------------------------------------------------------------------------ the app, installed
def test_carve_grants_everything_on_the_way_but_the_app_and_its_install_record(tmp_path):
    site = tmp_path / "usr" / "local" / "lib" / "python3.11" / "site-packages"
    for d in ("numpy", "matplotlib", "meshpipeline/sandbox", "meshpipeline-0.1.dist-info", "meshpipeline_extra"):
        (site / d).mkdir(parents=True)
    (site / "six.py").write_text("")
    # links that lead to the app or to a folder holding it (the worker image: python3.11/dist-packages -> site-packages)
    (site.parent / "dist-packages").symlink_to(site)
    (tmp_path / "usr" / "local" / "app-link").symlink_to(site / "meshpipeline" / "sandbox")
    (tmp_path / "usr" / "bin").mkdir()
    (tmp_path / "usr" / "local" / "share").mkdir()
    got = {os.path.relpath(p, tmp_path) for p in J.carve(str(tmp_path / "usr"), str(site / "meshpipeline"))}
    assert got == {"usr/bin", "usr/local/share", "usr/local/lib/python3.11/site-packages/numpy",
                   "usr/local/lib/python3.11/site-packages/matplotlib",
                   "usr/local/lib/python3.11/site-packages/meshpipeline_extra",
                   "usr/local/lib/python3.11/site-packages/six.py"}, got


@jailed
def test_an_app_installed_inside_a_granted_folder_stays_unreadable(tmp_path, monkeypatch):
    """The worker image: the app sits in site-packages under /usr, which the interpreter needs. Its siblings are read,
    the folder on the way is only listed, and the app's own files are never read (nor imported)."""
    root = tmp_path / "sys"
    site = root / "lib" / "site-packages"
    (site / "fakeapp").mkdir(parents=True)
    (site / "fakeapp" / "__init__.py").write_text("SECRET = 'LEAKED app source'")
    (site / "fakeapp-1.0.dist-info").mkdir()
    (site / "fakeapp-1.0.dist-info" / "RECORD").write_text("LEAKED record")
    (site / "neighbour.py").write_text("OK = 'neighbour read'")
    monkeypatch.setattr(J, "APP", site / "fakeapp")
    real = J._granted_whole()
    monkeypatch.setattr(J, "_granted_whole", lambda: [str(root), *real])
    assert str(root) in J.list_roots() and str(site / "fakeapp") not in J.runtime_roots()
    ok = _run(f"import sys\nsys.path.insert(0, {str(site)!r})\nimport neighbour, os\nprint(neighbour.OK)\n"
              f"print(sorted(os.listdir({str(site)!r})))\nimport matplotlib.pyplot as plt\nhexera.save(plt.figure())")
    assert ok.ok, (ok.error, ok.printed)
    assert ok.printed.splitlines()[0] == "neighbour read" and "fakeapp" in ok.printed.splitlines()[1]
    for code in (f"print('LEAKED', open({str(site / 'fakeapp' / '__init__.py')!r}).read())",
                 f"print('LEAKED', open({str(site / 'fakeapp-1.0.dist-info' / 'RECORD')!r}).read())",
                 f"import sys\nsys.path.insert(0, {str(site)!r})\nimport fakeapp\nprint('LEAKED', fakeapp.SECRET)"):
        _blocked(_run(code), "Permission denied", "Errno 13")
