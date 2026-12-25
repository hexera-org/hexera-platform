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

import contextlib
import json
import logging
import os
import re
import shutil
import signal
import subprocess
import sys
import sysconfig
import tempfile
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from meshpipeline.contracts.mesh_execution import abandonment_reason
from meshpipeline.sandbox.picture_child import JAIL_FAILED, NOT_JUDGED, RAN_THROUGH, WHERE_S

logger = logging.getLogger(__name__)


class Refused(RuntimeError):
    """A script that stopped, or whose mesh was not taken: why in facts, the places (mm), and the surface it had made, to be drawn.
    `ours`: our own code failed on it, so it was not judged and is no try. `looked`: it was to look and print, not to mesh."""

    looked = False

    def __init__(self, why: str, at: list[list[float]] | None = None, surface: Any = None, ours: bool = False):
        super().__init__(why)
        self.at, self.surface, self.ours = at or [], surface, ours or NOT_JUDGED in why


class Looked(Refused):
    """A script that ran to its end and left no mesh: it looked, which is no failed fix. str() is that, and what it printed."""
    looked = True


#: the answer to a script's check(): the file it would leave -> "" when that would be taken, else why not (or Refused raised)
Check = Callable[[Path], str]

HERE = Path(__file__).resolve().parent
CHILD = HERE / "picture_child.py"
#: the files copied into a run's lib folder (the pictures' helper, a script's measures of the part and what else stands in its room,
#: the close-up renderer, and gmsh's own call that goes on after an error)
LIB_FILES = (HERE / "picture_lib" / "hexera_data.py", HERE / "picture_lib" / "hexera_part.py", HERE / "picture_lib" / "script_room.py", HERE / "picture_lib" / "part_sizes.py",
             HERE.parent / "render" / "mesh_closeup.py", HERE.parent / "engines" / "gmsh" / "after_an_error.py")
PNG = b"\x89PNG\r\n\x1a\n"
#: system folders the interpreter may read (never /etc, /proc, /home, /root, /srv, /opt or the app's folder)
SYSTEM_RO = ("/usr", "/lib", "/lib64", "/lib32")
#: THE APP ITSELF (the installed meshpipeline package, and its install record beside it): never readable by the code,
#: even where it is installed under a granted folder (the worker image: /usr/local/lib/python3.11/site-packages)
APP = HERE.parent


@dataclass(frozen=True)
class Limits:
    memory_bytes: int = 3 * 1024 ** 3
    #: None: no clock at all, the code is ended by silence alone (SILENT_S)
    cpu_s: int | None = 40
    wall_s: float | None = 60.0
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
    #: what gmsh itself warned of and refused, its last words
    mesher: str = ""
    #: a script that stopped, or was refused: what it had meshed by then, as arrays (None: nothing)
    left: dict[str, Any] | None = None
    #: it ran to its end and left no mesh (ok is False, and nothing failed)
    looked: bool = False

    def print_out(self, most: int = 8000) -> str:
        """What the script printed (the first and last of it past `most` characters) and what gmsh said, for the one who wrote it
        ("" when neither said anything)."""
        out = [f"it printed:\n{_ends(self.printed.strip(), most)}"] if self.printed.strip() else []
        return "\n".join([*out, *([f"gmsh said:\n{_ends(self.mesher.strip(), 1500)}"] if self.mesher.strip() else [])])

    def why(self) -> str:
        """Why there is no mesh of a script's: its own error, or, when it had run through, what failed after it."""
        return self.error if self.error.startswith(RAN_THROUGH) else f"the script stopped: {self.error}"

    def told(self) -> str:
        """Why, and all it said on the way."""
        return "\n".join(x for x in (self.why().strip(), self.print_out(PRINTED)) if x)

    def refused(self, surface: Any = None) -> Refused:
        """This run, which left no mesh, as the error to raise."""
        return looked(self) if self.looked else Refused(self.told(), surface=surface)


#: how much of what a script printed is told whole when it left no mesh, characters: a page of numbers for each of some hundred places
PRINTED = 40_000


def looked(run: Run, left: str = "") -> Looked:
    """What comes back of a script that only looked. `left`: what it left as it was, when its room cannot say so itself."""
    return Looked(look_words(left or run.error.removeprefix(f"{RAN_THROUGH}, but "), run.print_out(PRINTED)))


def look_words(left: str, said: str) -> str:
    """A script that only looked, at a stop and on a finished mesh of any route alike: what it left as it was, and all it `said`."""
    return (f"your script ran to its end; {left}, so nothing of the part changed and it counts as a look, not as a fix\n"
            + (said or "it printed nothing"))


def _ends(text: str, most: int) -> str:
    """A long text by its first and its last lines, with how much is left out."""
    return text if len(text) <= most else (
        f"{text[:most // 3]}\n... ({len(text) - most:,} characters left out here) ...\n{text[-(most - most // 3):]}")


#: A MESHING SCRIPT HAS NO CLOCK (Areen, 22 Dec: only silence ends a job): it is stopped when for this long it printed nothing,
#: gmsh said nothing and it wrote no file - the builds' own rule (engineer/routes/base.STALL_S), sooner than theirs, since Opus
#: waits at the stop for it and can print as it goes. Its memory is the machine's own (the worker's cgroup holds it)
SILENT_S = 5 * 60.0
#: how often the box is looked at, and how often a script at work says so in the log its build is watched by
LOOK_S, SAY_S = 0.2, 10.0
#: how often a script at work is asked whether its run is given up (contracts/mesh_execution)
STOP_S = 2.0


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


def _mesh_limits(cores: int = 1) -> Limits:
    try:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        total = 16 * 1024 ** 3
    return Limits(memory_bytes=max(8 * 1024 ** 3, int(total)), cpu_s=None, wall_s=None, file_bytes=8 * 1024 ** 3)


def _part_file(part: Path | None) -> dict[str, bytes]:
    """The part's own file as a script gets it. An IGES goes in as the shape the product read of it (cad/iges_read), as a BREP: what
    the script measures and imports is then the part everything else measures."""
    if part is None:
        return {}
    from meshpipeline.cad import iges_read
    if not iges_read.is_iges(part):
        return {f"part{part.suffix}": part.read_bytes()}
    import io

    from OCP.BRepTools import BRepTools
    read = iges_read.iges_reader()
    read.ReadFile(str(part))
    read.TransferRoots()
    out = io.BytesIO()
    BRepTools.Write_s(read.OneShape(), out)
    return {"part.brep": out.getvalue()}


def run_surface(code: str, skin: bytes, spot: str, keep: Path, *, cores: int = 1, cad: str | Path = "", check: Check | None = None,
                wall: Path | None = None) -> Run:
    """Run Opus's script jailed on the triangles a mesher reads (engineer/surface_fix): `skin` an .npz of P, T, L and
    names, `spot` the stop as json, `cad` the part's own file, `wall` the wall the stopped build made (mm), to look at; the
    surface it leaves is copied to `keep` (P, T, L)."""
    part = Path(cad) if str(cad) and Path(cad).is_file() else None
    return run(code, {"skin.npz": skin, "spot.json": spot.encode(),
                      **({f"wall{wall.suffix}": wall.read_bytes()} if wall else {}),
                      **_part_file(part)}, limits=_mesh_limits(cores), mesh_to=Path(keep),
               cores=max(1, int(cores)), check=check)


def run_cells(code: str, data: Mapping[str, bytes], keep: Path, *, cad: str | Path = "", cores: int = 1) -> Run:
    """Run Opus's script jailed on the cells round a spot of a finished mesh (`data`: engines/spot_cells.given), `cad` the
    part's own file; the cells it takes out and puts in are copied to `keep`."""
    part = Path(cad) if str(cad) and Path(cad).is_file() else None
    return run(code, {**data, **_part_file(part)}, limits=_mesh_limits(cores),
               mesh_to=Path(keep), cores=max(1, int(cores)))


def run_mesh(code: str, part: bytes | None, keep: Path, *, cores: int = 1, surface: bytes | None = None, whole: bytes | None = None, dim: int = 3,
             triangles: bytes | None = None, spot: Mapping[str, Any] | None = None, check: Check | None = None) -> Run:
    """Run Opus's meshing script jailed on `part` (a BREP in mm); its mesh, as plain arrays, is copied to `keep`.
    `surface`: the script is for one spot of this surface mesh (engineer/spot), and only the spot's mesh comes back.
    `dim` 2: the script draws and meshes surfaces of its own (a mid-surface), and only those come back.
    `triangles`: a part with no CAD at all, as engineer/script_part writes it. `whole`: the surface mesh the stopped build kept and
    our own numbers of the part (engineer/gmsh_script.given). `spot`: the stop, every place of it."""
    data = {"part.brep": part, "surface.npz": surface, "triangles.npz": triangles, "whole.npz": whole,
            "stop.json": json.dumps(dict(spot), default=float).encode() if spot else None}
    return run(code, {k: v for k, v in data.items() if v}, limits=_mesh_limits(cores), mesh_to=Path(keep),
               cores=max(1, int(cores)), dim=dim, check=check)


def run_filled(code: str, filled: bytes, keep: Path, *, part: bytes | None = None, cores: int = 1) -> Run:
    """Run Opus's script jailed on a part's whole filled mesh (engineer/filled), the CAD (`part`, a BREP in mm) under it when there
    is one; the mesh it leaves comes back as plain arrays at `keep`, in the numbers of `filled`."""
    return run(code, {"filled.npz": filled, **({"part.brep": part} if part else {})}, limits=_mesh_limits(cores), mesh_to=Path(keep),
               cores=max(1, int(cores)))


def run_between(code: str, surface: bytes, told: Mapping[str, object], keep: Path, *, part: bytes | None = None,
                spot: Mapping[str, Any] | None = None) -> Run:
    """Run Opus's script jailed on a mid-surface whose walls do not all meet (a BREP in mm; `told`: the wall of each of its
    surfaces, and points on each wall's open edges); the surfaces it draws come back as a BREP at `keep`. `part`: the
    part itself, for the script to look at."""
    return run(code, {"part.brep": surface, "open.json": json.dumps(told).encode(), **({"metal.brep": part} if part else {}),
                      **({"stop.json": json.dumps(dict(spot), default=float).encode()} if spot else {})},
               limits=_mesh_limits(1), mesh_to=Path(keep))


def run(code: str, data: Mapping[str, bytes], *, limits: Limits = Limits(), mesh_to: Path | None = None,
        cores: int = 1, dim: int = 3, given: bool = False, check: Check | None = None, silent_s: float = SILENT_S) -> Run:
    """Run `code` jailed over `data` ({relative path: bytes}, copied into the read-only data folder). `mesh_to`: the
    code is a meshing script (picture_child._mesh_run) and its mesh goes there; `check`: what its check() is answered by, on the
    mesh as it would leave it now ("" when that would be taken)."""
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
                "work_dir": str(work), "out_dir": str(out), "where_file": str(root / "where.log"), "read_only": runtime_roots(),
                "list_only": list_roots(),
                **({"mesh": True, "cores": cores, "dim": dim, "given": given} if mesh_to is not None else {}),
                "limits": {"memory_bytes": limits.memory_bytes, **({"cpu_s": limits.cpu_s} if limits.cpu_s else {}),
                           "file_bytes": limits.file_bytes, "open_files": limits.open_files,
                           "pictures": limits.pictures}}
        (root / "spec.json").write_text(json.dumps(spec), encoding="utf-8")
        for d in (data_dir, lib_dir):                      # the copies: read only to the child's own uid too
            for p in sorted(d.rglob("*"), reverse=True):
                p.chmod(0o444 if p.is_file() else 0o555)
            d.chmod(0o555)
        argv = [sys.executable, "-I", "-B", str(CHILD), str(root / "spec.json")]
        # (code with no clock is watched for silence, whatever it is to leave)
        watched = mesh_to is not None or limits.wall_s is None
        if not watched:
            proc = subprocess.Popen(argv, env=_env(work), cwd=str(work), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE, close_fds=True, start_new_session=True)
        else:
            # (its logs stand beside the folder the code may write, so no name in it can stand for another file)
            with open(root / "printed.txt", "wb") as said, open(root / "mesher.log", "wb") as log:
                proc = subprocess.Popen(argv, env={**_env(work), "OMP_NUM_THREADS": str(cores)}, cwd=str(work),
                                        stdin=subprocess.PIPE, stdout=said, stderr=log, close_fds=True, start_new_session=True)
        stood = ""
        if watched:
            stood = _watched(proc, root, work, check, silent_s)
            so, se = _bytes(root / "printed.txt"), _bytes(root / "mesher.log")
        else:
            try:
                so, se = proc.communicate(timeout=limits.wall_s)
            except subprocess.TimeoutExpired:
                os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                return Run(False, error=f"the code ran past {limits.wall_s:.0f} s and was stopped", jailed=True,
                           seconds=time.monotonic() - t0)
        printed = (so or b"").decode("utf-8", "replace")[-limits.printed_chars if mesh_to is None else 0:]
        mesher = _warnings(root / "mesher.log") if mesh_to is not None else ""
        if proc.returncode == JAIL_FAILED:
            return Run(False, printed="", error="the picture jail could not be applied on this machine: nothing ran",
                       seconds=time.monotonic() - t0)
        res_file = work / "result.json"
        result = json.loads(res_file.read_text(encoding="utf-8")) if res_file.is_file() else {}
        if result.get("error"):
            result["error"] = _with_its_memory(str(result["error"]), limits)
        if proc.returncode != 0 or not result:
            why = _signal_words(proc.returncode) or (se or b"").decode("utf-8", "replace")[-1500:]
            return Run(False, printed=printed, error=stood or f"the code stopped: {_with_its_memory(why, limits)}".strip(), jailed=True,
                       seconds=time.monotonic() - t0, mesher=mesher)
        if mesh_to is not None:
            made = next((p for p in (out / "mesh.npz", out / "mesh.brep") if _is_own(p)), None)
            if not result.get("error") and made is not None:
                shutil.move(str(made), str(mesh_to))
                return Run(True, [], printed, "", time.monotonic() - t0, True, mesher)
            return Run(False, [], printed, str(result.get("error") or "it made no mesh"), time.monotonic() - t0, True, mesher,
                       _left(out / "left.npz"), bool(result.get("looked")))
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
        _clear(root)


def _clear(root: Path) -> None:
    """Take this call's folder away, whatever its end was. The copies stand in folders nobody may write (`run`), and nothing
    can be taken out of such a folder: they are opened first."""
    for d, inside, _ in os.walk(root):                 # (top down: a folder is opened before it is read)
        for x in inside:
            f = os.path.join(d, x)
            if not os.path.islink(f):                  # (a link the code left leads out of here: never followed)
                with contextlib.suppress(OSError):     # (what can't be opened is told below, never the call's answer lost)
                    os.chmod(f, 0o700)
    shutil.rmtree(root, ignore_errors=True)
    if root.exists():
        logger.warning("picture jail: a call's folder could not be cleared")


def _is_own(f: Path) -> bool:
    """A file the code itself wrote: never a link to another one, which this process could read and the code could not."""
    return f.is_file() and not f.is_symlink()


def _where(root: Path, over_s: float) -> str:
    """The line a script was on when it was last looked at, how long, and the lines it went round between in the last `over_s`,
    from the looks at it (picture_child.watched; "": not known)."""
    looks = _bytes(root / "where.log").decode("utf-8", "replace").split("Timeout (")[1:]
    lines, took = [], []
    for look in looks:
        at, clock = re.search(r'File "<opus>", line (\d+)', look), re.match(r"(\d+):(\d+):([\d.]+)", look)
        lines.append(int(at.group(1)) if at else 0)
        # (python's own look, in one long call: it comes after 0:00:15 without another)
        took.append(sum(float(x) * k for x, k in zip(clock.groups(), (3600, 60, 1), strict=True)) if clock else WHERE_S)
    if not lines or not lines[-1]:
        return ""
    n = next((i for i, x in enumerate(reversed(lines)) if x != lines[-1]), len(lines))
    on = sum(took[len(took) - n:])
    last = next((i + 1 for i in range(len(took)) if sum(took[len(took) - i - 1:]) >= over_s), len(took))
    try:
        text = (root / "work" / "code.py").read_text(encoding="utf-8").splitlines()[lines[-1] - 1].strip()
    except (OSError, IndexError):
        text = ""
    late = [x for x in lines[-last:] if x]
    said = f"line {lines[-1]}" + (f" ({text[:160]})" if text else "")
    if len(set(late)) > 1:
        return (f"{said}, going round between lines {min(late)} and {max(late)}: {len(late)} looks at it, one every {WHERE_S:g} s, "
                f"found it there")
    return said + (f", on it for {on / 60:.2g} minutes" if on >= 60 else "")


def _bytes(f: Path) -> bytes:
    try:
        return f.read_bytes()
    except OSError:
        return b""


def _warnings(log: Path) -> str:
    """gmsh's own warnings and errors out of all it wrote, each once."""
    rows = [ln.strip() for ln in _bytes(log).decode("utf-8", "replace").splitlines() if ln.startswith(("Warning", "Error"))]
    return "\n".join(dict.fromkeys(rows))


def _left(f: Path) -> dict[str, Any] | None:
    """What a script that stopped had meshed by then."""
    import numpy as np
    if not _is_own(f):
        return None
    try:
        with np.load(f, allow_pickle=False) as z:
            return {k: z[k] for k in z.files}
    except (OSError, ValueError):
        return None


def _watched(proc: subprocess.Popen, root: Path, work: Path, check: Check | None, silent_s: float) -> str:
    """The script until it ends, however long that takes while it moves; its questions (check()) answered as they come. "" or why
    it was stopped."""
    def moves() -> tuple:
        out = []
        for p in (root / "printed.txt", root / "mesher.log", *work.rglob("*")):
            try:
                st = p.lstat()
                out.append((str(p), st.st_size, st.st_mtime_ns))
            except OSError:
                continue
        return tuple(out)
    last, moved, told, asked, t0 = moves(), time.monotonic(), time.monotonic(), 0, time.monotonic()
    look, asked_stop = 0.02, time.monotonic()
    while proc.poll() is None:
        try:
            proc.wait(look)
            break
        except subprocess.TimeoutExpired:
            look = min(LOOK_S, look * 1.5)
        q = work / f"ask_{asked + 1}.npz"
        if _is_own(q):
            asked += 1
            try:
                why = check(q) if check is not None else "nothing here can check it before it is left"
            except Refused as exc:
                why = str(exc)
            except Exception as exc:  # noqa: BLE001 - a fault of ours, told as ours
                why = f"{NOT_JUDGED}{type(exc).__name__}: {exc}"
            q.unlink(missing_ok=True)
            try:
                proc.stdin.write(json.dumps({"why": why}).encode() + b"\n")          # type: ignore[union-attr]
                proc.stdin.flush()                                                    # type: ignore[union-attr]
            except OSError:
                continue
            moved = time.monotonic()
        if time.monotonic() - asked_stop > STOP_S:
            asked_stop = time.monotonic()
            if gone := abandonment_reason():
                os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
                return str(gone)
        now = moves()
        if now != last:
            last, moved = now, time.monotonic()
            if moved - told > SAY_S:            # (the build this runs in is watched by its log)
                told = moved
                print(f"your script is at work: {moved - t0:.0f} s", flush=True)
        elif time.monotonic() - moved > silent_s:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            at = _where(root, silent_s)
            return (f"it said nothing for {silent_s / 60:.3g} minutes, so it was ended" + (f" at {at}" if at else "") + ": nothing "
                    "printed, no word of gmsh and no file in all that time. A script that prints as it goes runs as long as it needs")
    return ""


def _with_its_memory(error: str, limits: Limits) -> str:
    """An error by memory with how much the code could take."""
    ran_out = "MemoryError" in error or "bad_alloc" in error
    return f"{error} (out of memory: it may hold up to {limits.memory_bytes / 2 ** 30:.0f} GiB here)" if ran_out else error


def _signal_words(rc: int | None) -> str:
    if rc is None or rc >= 0:
        return ""
    sig = -rc
    if sig == signal.SIGXCPU:
        return "it used more CPU time than allowed"
    if sig == signal.SIGKILL:
        return "it was killed from outside, as a program is when its machine has no memory left"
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
