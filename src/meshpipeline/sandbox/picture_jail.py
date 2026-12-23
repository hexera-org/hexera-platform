# Responsibility: RUN OPUS'S PICTURE CODE LOCKED DOWN (brief item 6, Areen's feedback point 5): one run = a fresh
#   temporary folder (data: this session's copied record, read only; lib: the helper; work: the only writable place,
#   pictures land in work/out), the jailed child (sandbox/picture_child.py) started with an EMPTY environment (no
#   credentials, no secrets: only the few variables matplotlib needs, pointing into the run), its wall clock, and its
#   pictures and printed lines read back. The folder is removed after the run.
# Owns: Limits, Run, run(), available() / self_test() (whether this machine builds the whole jail and it holds, probed
#   once), LIB_FILES, what the code may read (runtime_roots: the interpreter's folders, with the installed app carved
#   out of them) and only list (list_roots).
# Boundaries: it never decides what is drawn and never reads the session's data itself: the caller hands the files.
#   FAILS CLOSED: a child that could not lock itself down exits JAIL_FAILED and nothing it made is used.
# Collaborates with: engineer/ws_tools/pictures.py (its one caller), sandbox/picture_child.py, sandbox/picture_lib/,
#   render/mesh_closeup.py (copied into the run's lib so the code can draw close-ups).
from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from meshpipeline.sandbox.picture_child import JAIL_FAILED

HERE = Path(__file__).resolve().parent
CHILD = HERE / "picture_child.py"
#: the files copied into a run's lib folder (the helper, and the close-up renderer it uses)
LIB_FILES = (HERE / "picture_lib" / "hexera_data.py", HERE.parent / "render" / "mesh_closeup.py")
PNG = b"\x89PNG\r\n\x1a\n"
#: system folders the interpreter may read (never /etc, /proc, /home, /root, /srv, /opt or the app's folder)
SYSTEM_RO = ("/usr", "/lib", "/lib64", "/lib32")
#: THE APP ITSELF (the installed meshpipeline package, and its install record beside it): never readable by the code,
#: even where it is installed under a granted folder (the worker image: /usr/local/lib/python3.11/site-packages)
APP = HERE.parent


@dataclass(frozen=True)
class Limits:
    memory_bytes: int = 3 * 1024 ** 3
    cpu_s: int = 40
    wall_s: float = 60.0
    file_bytes: int = 64 * 1024 ** 2
    open_files: int = 256
    pictures: int = 3
    picture_bytes: int = 6 * 1024 ** 2
    printed_chars: int = 4000


@dataclass
class Run:
    ok: bool
    pictures: list[bytes] = field(default_factory=list)
    printed: str = ""
    error: str = ""
    seconds: float = 0.0
    jailed: bool = False


#: a mesh script's room: the machine's memory is the build's own (the worker's cgroup holds it), and it is stopped
#: only when it runs far past any build's volume stage
MESH_WALL_S = 3600.0


def _granted_whole() -> list[str]:
    """The folders the interpreter needs, outermost only: the system folders, and the interpreter's own (the venv, the
    base install, its stdlib and site-packages); never a folder that holds the repository or a home."""
    # the repository (its .env, its source) when run from a checkout: src/meshpipeline/sandbox -> the repo root
    repo = str(HERE.parents[2]) if HERE.parents[1].name == "src" else ""
    home = os.path.realpath(os.path.expanduser("~"))
    cands = [sys.prefix, sys.base_prefix, os.path.dirname(os.path.realpath(sys.executable))]
    for key in ("stdlib", "platstdlib", "purelib", "platlib"):
        cands.append(sysconfig.get_paths().get(key, ""))
    out: list[str] = []
    for c in sorted({os.path.realpath(c) for c in cands if c and os.path.isdir(c)}, key=len):
        if any(os.path.commonpath([c, s]) == s for s in SYSTEM_RO + tuple(out)):
            continue
        if (repo and os.path.commonpath([c, repo]) == c) or os.path.commonpath([c, home]) == c or c == "/":
            continue                                       # it holds the app or a home: never granted whole
        out.append(c)
    return [*SYSTEM_RO, *out]


def _is_app(name: str, app_name: str) -> bool:
    return name == app_name or (name.startswith(app_name + "-") and name.endswith((".dist-info", ".egg-info")))


def carve(root: str, app: str) -> list[str]:
    """`root` holds the app at `app`: every entry along the way from root down to the app's folder, except the app and
    its install record - so all of root is readable but the app. (Landlock grants whole subtrees: the app is left out
    by granting its siblings, level by level.)"""
    rel = os.path.relpath(app, root).split(os.sep)
    real_app = os.path.realpath(app)

    def reaches_app(path: str) -> bool:
        # a rule is made on what a name RESOLVES to (the worker image's python3.11/dist-packages is a link to
        # site-packages): never on a name that leads to the app or to a folder holding it
        real = os.path.realpath(path)
        return os.path.commonpath([real, real_app]) in (real, real_app)
    out: list[str] = []
    here = root
    for depth, part in enumerate(rel):
        try:
            names = sorted(os.listdir(here))
        except OSError:
            break
        last = depth == len(rel) - 1
        out += [os.path.join(here, n) for n in names
                if n != part and not (last and _is_app(n, part)) and not reaches_app(os.path.join(here, n))]
        here = os.path.join(here, part)
    return out


def _app_under(root: str) -> str:
    app = os.path.realpath(APP)
    real = os.path.realpath(root)
    return app if os.path.commonpath([app, real]) == real else ""


def runtime_roots() -> list[str]:
    """What the code may READ beside its own run: the interpreter's folders (_granted_whole), read only - and where one
    of them holds the installed app (the worker image), everything in it but the app (carve)."""
    out: list[str] = []
    for root in _granted_whole():
        app = _app_under(root) if os.path.isdir(root) else ""
        out += carve(os.path.realpath(root), app) if app else [root]
    return out


def list_roots() -> list[str]:
    """Folders the code may only LIST (names, not contents): a granted folder that holds the app, so the importer can
    still read the folders on its way to numpy and matplotlib. The app's own files stay unreadable."""
    return [os.path.realpath(r) for r in _granted_whole() if os.path.isdir(r) and _app_under(r)]


def _env(work: Path) -> dict[str, str]:
    """The child's whole environment: nothing inherited."""
    return {"PATH": "/usr/bin:/bin", "HOME": str(work), "TMPDIR": str(work), "MPLCONFIGDIR": str(work / "mpl"),
            "MPLBACKEND": "Agg", "OPENBLAS_NUM_THREADS": "1", "OMP_NUM_THREADS": "1", "MKL_NUM_THREADS": "1",
            "LANG": "C.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"}


def _mesh_limits(cores: int) -> Limits:
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        total = 16 * 1024 ** 3
    return Limits(memory_bytes=max(8 * 1024 ** 3, int(total)), cpu_s=int(MESH_WALL_S * max(1, cores)),
                  wall_s=MESH_WALL_S, file_bytes=8 * 1024 ** 3)


def run_surface(code: str, skin: bytes, spot: str, keep: Path, *, cores: int = 1, cad: str | Path = "") -> Run:
    """Run Opus's script jailed on the triangles a mesher reads (engineer/surface_fix): `skin` an .npz of P, T, L and
    names, `spot` the stop as json, `cad` the part's own file; the surface it leaves is copied to `keep` (P, T, L)."""
    part = Path(cad) if str(cad) and Path(cad).is_file() else None
    return run(code, {"skin.npz": skin, "spot.json": spot.encode(),
                      **({f"part{part.suffix}": part.read_bytes()} if part else {})}, limits=_mesh_limits(cores), mesh_to=Path(keep),
               cores=max(1, int(cores)))


def run_mesh(code: str, part: bytes | None, keep: Path, *, cores: int = 1, surface: bytes | None = None, dim: int = 3,
             triangles: bytes | None = None) -> Run:
    """Run Opus's meshing script jailed on `part` (a BREP in mm); its mesh, as plain arrays, is copied to `keep`.
    `surface`: the script is for one spot of this surface mesh (engineer/spot), and only the spot's mesh comes back.
    `dim` 2: the script draws and meshes surfaces of its own (a mid-surface), and only those come back.
    `triangles`: a part with no CAD at all, as engineer/script_part writes it."""
    data = {"part.brep": part, "surface.npz": surface, "triangles.npz": triangles}
    return run(code, {k: v for k, v in data.items() if v}, limits=_mesh_limits(cores), mesh_to=Path(keep),
               cores=max(1, int(cores)), dim=dim)


def run_between(code: str, surface: bytes, told: Mapping[str, object], keep: Path, *, part: bytes | None = None) -> Run:
    """Run Opus's script jailed on a mid-surface whose walls do not all meet (a BREP in mm; `told`: the wall of each of its
    surfaces, and points on each wall's open edges); the surfaces it draws come back as a BREP at `keep`. `part`: the
    part itself, for the script to look at."""
    return run(code, {"part.brep": surface, "open.json": json.dumps(told).encode(), **({"metal.brep": part} if part else {})},
               limits=_mesh_limits(1), mesh_to=Path(keep))


def run(code: str, data: Mapping[str, bytes], *, limits: Limits = Limits(), mesh_to: Path | None = None,
        cores: int = 1, dim: int = 3) -> Run:
    """Run `code` jailed over `data` ({relative path: bytes}, copied into the read-only data folder). `mesh_to`: the
    code is a meshing script (picture_child._mesh_run) and its mesh goes there."""
    t0 = time.monotonic()
    root = Path(tempfile.mkdtemp(prefix="hx-pic-"))
    try:
        data_dir, lib_dir, work = root / "data", root / "lib", root / "work"
        out = work / "out"
        for d in (data_dir, lib_dir, out, work / "mpl"):
            d.mkdir(parents=True)
        for rel, body in data.items():
            p = (data_dir / rel).resolve()
            if not str(p).startswith(str(data_dir.resolve()) + os.sep):
                raise ValueError(f"not a data file name: {rel}")
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(body)
        for f in LIB_FILES:
            shutil.copy(f, lib_dir / f.name)
        (work / "code.py").write_text(code, encoding="utf-8")
        spec = {"code_file": str(work / "code.py"), "data_dir": str(data_dir), "lib_dir": str(lib_dir),
                "work_dir": str(work), "out_dir": str(out), "read_only": runtime_roots(),
                "list_only": list_roots(),
                **({"mesh": True, "cores": cores, "dim": dim} if mesh_to is not None else {}),
                "limits": {"memory_bytes": limits.memory_bytes, "cpu_s": limits.cpu_s,
                           "file_bytes": limits.file_bytes, "open_files": limits.open_files,
                           "pictures": limits.pictures}}
        (root / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        for d in (data_dir, lib_dir):                      # the copies: read only to the child's own uid too
            for p in sorted(d.rglob("*"), reverse=True):
                p.chmod(0o444 if p.is_file() else 0o555)
            d.chmod(0o555)
        proc = subprocess.Popen([sys.executable, "-I", "-B", str(CHILD), str(root / "spec.json")],
                                env={**_env(work), **({"OMP_NUM_THREADS": str(cores)} if mesh_to is not None else {})},
                                cwd=str(work), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, close_fds=True, start_new_session=True)
        try:
            so, se = proc.communicate(timeout=limits.wall_s)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.communicate()
            return Run(False, error=f"the code ran past {limits.wall_s:.0f} s and was stopped", jailed=True,
                       seconds=time.monotonic() - t0)
        printed = (so or b"").decode("utf-8", "replace")[-limits.printed_chars:]
        if proc.returncode == JAIL_FAILED:
            return Run(False, printed="", error="the picture jail could not be applied on this machine: nothing ran",
                       seconds=time.monotonic() - t0)
        res_file = work / "result.json"
        result = json.loads(res_file.read_text(encoding="utf-8")) if res_file.is_file() else {}
        if proc.returncode != 0 or not result:
            why = _signal_words(proc.returncode) or (se or b"").decode("utf-8", "replace")[-1500:]
            return Run(False, printed=printed, error=f"the code stopped: {why}".strip(), jailed=True,
                       seconds=time.monotonic() - t0)
        if mesh_to is not None:
            made = next((p for p in (out / "mesh.npz", out / "mesh.brep") if p.is_file()), None)
            if not result.get("error") and made is not None:
                shutil.move(str(made), str(mesh_to))
                return Run(True, [], printed, "", time.monotonic() - t0, True)
            return Run(False, [], printed, str(result.get("error") or "it made no mesh"), time.monotonic() - t0, True)
        pics = []
        for name in result.get("saved") or []:
            p = out / Path(str(name)).name
            if p.is_file() and p.stat().st_size <= limits.picture_bytes:
                body = p.read_bytes()
                if body.startswith(PNG):
                    pics.append(body)
        return Run(not result.get("error") and bool(pics), pics[: limits.pictures], printed,
                   str(result.get("error") or ("" if pics else "the code saved no picture (hexera.save(fig))")),
                   time.monotonic() - t0, True)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _signal_words(rc: int | None) -> str:
    if rc is None or rc >= 0:
        return ""
    sig = -rc
    if sig == signal.SIGXCPU:
        return "it used more CPU time than allowed"
    if sig == signal.SIGKILL:
        return "it was killed (memory or time)"
    if sig == signal.SIGSYS:
        return "it made a system call the jail forbids"
    return f"it was ended by signal {sig}"


#: what the child's environment may hold (_env, and the locale Python sets for itself); anything else came from outside
ALLOWED_ENV = frozenset(_env(Path("/")).keys()) | {"LC_CTYPE"}
#: THE SELF-TEST (startup, and the probe behind available()): the jail must be ON, not merely start. Each check says
#: "closed" when the jail stopped it; any "open" (or a missing answer) keeps pictures off.
SELF_TEST = """
import json, os, socket
seen = {}
try:
    socket.socket(socket.AF_INET, socket.SOCK_STREAM).close(); seen['network'] = 'open'
except OSError:
    seen['network'] = 'closed'
for name, path in (('system files', '/etc/hostname'), ('other processes', '/proc/1/environ')):
    try:
        open(path, 'rb').read(1); seen[name] = 'open'
    except OSError:
        seen[name] = 'closed'
try:
    os.fork(); seen['second process'] = 'open'
except OSError:
    seen['second process'] = 'closed'
seen['environment'] = sorted(os.environ)
import matplotlib.pyplot as plt
hexera.save(plt.figure(figsize=(1, 1)))
print(json.dumps(seen))
"""
#: the checks SELF_TEST must find closed
CLOSED = ("network", "system files", "other processes", "second process")


def self_test() -> tuple[bool, str]:
    """Run SELF_TEST jailed: (True, "") when the whole jail applies here and holds, else (False, why in words).
    Never raises."""
    try:
        got = run(SELF_TEST, {}, limits=Limits(wall_s=60))
    except Exception as exc:  # noqa: BLE001 - no jail: no pictures
        return False, f"the jail could not be started: {type(exc).__name__}: {exc}"
    if not got.jailed:
        return False, got.error or "the child could not lock itself down"
    if not got.ok:
        return False, f"the self-test did not finish: {got.error or 'no picture'}"
    try:
        seen = json.loads(got.printed.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return False, "the self-test said nothing readable"
    open_ = [k for k in CLOSED if seen.get(k) != "closed"]
    if open_:
        return False, "the jail did not hold: " + ", ".join(f"{k} {seen.get(k, 'not checked')}" for k in open_)
    extra = sorted(set(seen.get("environment") or ()) - ALLOWED_ENV)
    if extra:
        return False, "the child's environment held " + ", ".join(extra)
    return True, ""


_PROBE: tuple[bool, str] | None = None


def available() -> tuple[bool, str]:
    """(True, "") when this machine applies the whole jail (Landlock + seccomp + limits) and it holds (self_test),
    probed once; else (False, why)."""
    global _PROBE
    if _PROBE is None:
        _PROBE = self_test()
    return _PROBE


__all__ = ["ALLOWED_ENV", "APP", "CHILD", "CLOSED", "LIB_FILES", "Limits", "Run", "SELF_TEST", "available", "carve",
           "list_roots", "run", "runtime_roots", "self_test"]
