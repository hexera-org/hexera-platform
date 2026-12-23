# Responsibility: THE JAILED CHILD THAT RUNS OPUS'S PICTURE CODE (brief item 6, Areen's feedback point 5). Started by
#   sandbox/picture_jail.py as `python -I -B picture_child.py <spec.json>` with an empty environment; it locks ITSELF
#   down before one line of Opus's code runs, then runs that code and saves the pictures it made.
# Owns: the lock-down, in this order: resource limits (memory, CPU, file size, open files, no core), no new privileges,
#   a Landlock ruleset (read only: the interpreter's own files - never the installed app's - and this run's data copy;
#   list only: a granted folder the app sits in; read and write: this run's
#   work folder; no TCP at all where the kernel has Landlock's network rights; no signals or abstract sockets outside
#   the run where it has Landlock's scopes), and a seccomp filter (no socket, no io_uring, no exec, no fork - threads
#   only -, no ptrace or reading other processes' memory, no kill outside itself, no mount / namespaces / bpf / keys /
#   modules). It FAILS CLOSED: any step that cannot be applied ends the child with JAIL_FAILED before the code runs.
# Boundaries: stdlib only until the jail is on (it never imports meshpipeline: the repository is not readable from
#   here). x86_64 Linux only; anything else is JAIL_FAILED. Nothing here decides what is drawn.
# Collaborates with: sandbox/picture_jail.py (writes the spec, reads the result), sandbox/picture_lib/hexera_data.py
#   (the read-only data helper the code imports as `hexera`).
from __future__ import annotations

import ctypes
import ctypes.util
import faulthandler
import json
import linecache
import os
import platform
import resource
import struct
import sys
import threading
import time
import traceback

#: how often a script's place in its own lines is written down, s
WHERE_S = 5.0
#: the exit code when the jail could not be applied: the code never ran
JAIL_FAILED = 86

# ------------------------------------------------------------------------------------------------ seccomp (x86_64)
_AUDIT_ARCH_X86_64 = 0xC000003E
_X32_BIT = 0x40000000
_RET_ALLOW = 0x7FFF0000
_RET_KILL_PROCESS = 0x80000000
_EPERM, _ENOSYS = 1, 38
#: denied with EPERM. socket/connect: no network of any kind (the metadata server included); io_uring: its own way to
#: open sockets and files; exec/fork: no other program, no second process (threads stay: numpy's need them); the rest:
#: other processes, the kernel's keys, modules, mounts and namespaces
DENIED = {
    "socket": 41, "connect": 42, "accept": 43, "bind": 49, "listen": 50, "accept4": 288,
    "io_uring_setup": 425, "io_uring_enter": 426, "io_uring_register": 427,
    "execve": 59, "execveat": 322, "fork": 57, "vfork": 58,
    "ptrace": 101, "process_vm_readv": 310, "process_vm_writev": 311, "kcmp": 312,
    "kill": 62, "tkill": 200, "rt_sigqueueinfo": 129, "rt_tgsigqueueinfo": 297,
    "pidfd_open": 434, "pidfd_send_signal": 424, "pidfd_getfd": 438,
    "bpf": 321, "perf_event_open": 298, "userfaultfd": 323,
    "keyctl": 250, "add_key": 248, "request_key": 249,
    "mount": 165, "umount2": 166, "pivot_root": 155, "chroot": 161, "unshare": 272, "setns": 308,
    "open_tree": 428, "move_mount": 429, "fsopen": 430, "fsconfig": 431, "fsmount": 432, "fspick": 433,
    "init_module": 175, "finit_module": 313, "delete_module": 176, "kexec_load": 246, "kexec_file_load": 320,
    "open_by_handle_at": 304, "name_to_handle_at": 303, "quotactl": 179, "swapon": 167, "swapoff": 168,
    "reboot": 169, "settimeofday": 164, "clock_settime": 227, "acct": 163, "iopl": 172, "ioperm": 173,
    "personality": 135, "landlock_create_ruleset": 444,
}
_NR_CLONE, _NR_CLONE3, _NR_TGKILL = 56, 435, 234
_CLONE_THREAD = 0x00010000


def _filter(pid: int) -> bytes:
    """The BPF program. clone is allowed only for a thread (CLONE_THREAD); clone3 says ENOSYS so the C library falls
    back to clone; tgkill only to this process."""
    LD, JEQ, JSET, JGE, RET = 0x20, 0x15, 0x45, 0x35, 0x06
    prog: list[tuple[int, int, int, int]] = []          # (code, jt, jf, k); jumps filled as relative offsets

    def op(code, k, jt=0, jf=0):
        prog.append((code, jt, jf, k))

    op(LD, 4)                                            # A = arch
    op(JEQ, _AUDIT_ARCH_X86_64, 1, 0)
    op(RET, _RET_KILL_PROCESS)
    op(LD, 0)                                            # A = nr
    op(JGE, _X32_BIT, 0, 1)                              # the x32 numbers: never
    op(RET, _RET_KILL_PROCESS)
    for nr in sorted(set(DENIED.values())):
        op(JEQ, nr, 0, 1)
        op(RET, 0x00050000 | _EPERM)
    op(JEQ, _NR_CLONE3, 0, 1)
    op(RET, 0x00050000 | _ENOSYS)
    op(JEQ, _NR_CLONE, 0, 4)                             # not clone: on to tgkill
    op(LD, 16)                                           # A = args[0] (clone flags, low 32 bits)
    op(JSET, _CLONE_THREAD, 0, 1)
    op(RET, _RET_ALLOW)                                  # a thread
    op(RET, 0x00050000 | _EPERM)                         # a second process
    op(JEQ, _NR_TGKILL, 0, 4)                            # (A is still nr here)
    op(LD, 16)                                           # A = args[0] (the thread group)
    op(JEQ, pid, 0, 1)
    op(RET, _RET_ALLOW)
    op(RET, 0x00050000 | _EPERM)
    op(RET, _RET_ALLOW)
    return b"".join(struct.pack("HBBI", c, jt, jf, k) for c, jt, jf, k in prog)


def _seccomp(libc) -> None:
    prog = _filter(os.getpid())
    buf = ctypes.create_string_buffer(prog, len(prog))

    class Fprog(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.c_void_p)]

    fprog = Fprog(len(prog) // 8, ctypes.cast(buf, ctypes.c_void_p))
    # PR_SET_SECCOMP (22), SECCOMP_MODE_FILTER (2)
    if libc.prctl(22, 2, ctypes.addressof(fprog), 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "seccomp filter refused")


# ------------------------------------------------------------------------------------------------ Landlock
_LL_CREATE, _LL_ADD, _LL_RESTRICT = 444, 445, 446
_LL_PATH_BENEATH = 1
_FS_EXECUTE, _FS_WRITE_FILE, _FS_READ_FILE, _FS_READ_DIR = 1 << 0, 1 << 1, 1 << 2, 1 << 3
_FS_TRUNCATE = 1 << 14
_NET_BIND_TCP, _NET_CONNECT_TCP = 1 << 0, 1 << 1
_SCOPE_ABSTRACT_UNIX, _SCOPE_SIGNAL = 1 << 0, 1 << 1


def _fs_rights(abi: int) -> int:
    """Every filesystem right this kernel's Landlock knows: all of them are handled, so none is left open."""
    return (1 << (13 if abi == 1 else 14 if abi == 2 else 15 if abi in (3, 4) else 16)) - 1


def _landlock(libc, ro: list[str], ro_must: list[str], rw: list[str], files_rw: list[str],
              ls: list[str] = ()) -> int:
    """Restrict this process to read `ro` and `ro_must`, read and write `rw` (and the device files `files_rw`), and only
    list the folders `ls` (names, never contents: where the app sits inside a granted folder); returns the ABI. A path
    of `ro` or `ls` that is not there is passed over; one of `ro_must` or `rw` fails the jail."""
    sc = libc.syscall
    abi = sc(_LL_CREATE, None, ctypes.c_size_t(0), ctypes.c_uint32(1))
    if abi < 1:
        raise OSError("Landlock is not available")
    fs = _fs_rights(abi)
    net = (_NET_BIND_TCP | _NET_CONNECT_TCP) if abi >= 4 else 0
    scoped = (_SCOPE_ABSTRACT_UNIX | _SCOPE_SIGNAL) if abi >= 6 else 0
    attr = struct.pack("QQQ", fs, net, scoped)[: 8 if abi < 4 else 16 if abi < 6 else 24]
    abuf = ctypes.create_string_buffer(attr, len(attr))
    rs = sc(_LL_CREATE, abuf, ctypes.c_size_t(len(attr)), ctypes.c_uint32(0))
    if rs < 0:
        raise OSError("landlock_create_ruleset failed")
    ro_rights = _FS_READ_FILE | _FS_READ_DIR | _FS_EXECUTE
    file_rights = _FS_READ_FILE | _FS_WRITE_FILE | (_FS_TRUNCATE if abi >= 3 else 0)
    for paths, rights, need in ((ro, ro_rights, False), (ro_must, ro_rights, True), (rw, fs, True),
                                (files_rw, file_rights, False), (list(ls), _FS_READ_DIR, False)):
        for p in paths:
            try:
                fd = os.open(p, getattr(os, "O_PATH", os.O_RDONLY) | os.O_CLOEXEC)
            except OSError:
                if need:
                    raise
                continue
            is_dir = os.path.isdir(p)
            if rights == _FS_READ_DIR and not is_dir:
                os.close(fd)
                continue
            rule = struct.pack("=Qi", rights if is_dir else rights & file_rights | (rights & _FS_EXECUTE), fd)
            rbuf = ctypes.create_string_buffer(rule, len(rule))
            got = sc(_LL_ADD, rs, _LL_PATH_BENEATH, rbuf, 0)
            os.close(fd)
            if got != 0 and need:
                raise OSError(f"landlock_add_rule failed for {p}")
    if sc(_LL_RESTRICT, rs, 0) != 0:
        raise OSError("landlock_restrict_self failed")
    os.close(rs)
    return int(abi)


def _limits(lim: dict) -> None:
    # (no cpu_s: a meshing script has no clock, only its silence ends it: picture_jail.SILENT_S)
    for what, value in ((resource.RLIMIT_AS, lim["memory_bytes"]), *([(resource.RLIMIT_CPU, lim["cpu_s"])] if lim.get("cpu_s") else []),
                        (resource.RLIMIT_FSIZE, lim["file_bytes"]), (resource.RLIMIT_NOFILE, lim["open_files"]),
                        (resource.RLIMIT_CORE, 0)):
        resource.setrlimit(what, (int(value), int(value)))


def jail(spec: dict) -> int:
    """Lock this process down (see the module). Raises when any step cannot be applied."""
    if platform.system() != "Linux" or platform.machine() not in ("x86_64", "AMD64"):
        raise OSError("the picture jail runs on x86_64 Linux only")
    libc = ctypes.CDLL(ctypes.util.find_library("c") or "libc.so.6", use_errno=True)
    libc.prctl.restype = ctypes.c_int
    libc.prctl.argtypes = [ctypes.c_int] + [ctypes.c_ulong] * 4
    libc.syscall.restype = ctypes.c_long
    libc.prctl(1, 9, 0, 0, 0)                             # PR_SET_PDEATHSIG, SIGKILL: it never outlives the build it is for
    _limits(spec["limits"])
    if libc.prctl(38, 1, 0, 0, 0) != 0:                  # PR_SET_NO_NEW_PRIVS
        raise OSError("no_new_privs refused")
    libc.prctl(4, 0, 0, 0, 0)                             # PR_SET_DUMPABLE 0: nothing may read this one either
    abi = _landlock(libc, list(spec["read_only"]), [spec["data_dir"], spec["lib_dir"]], [spec["work_dir"]],
                    ["/dev/null", "/dev/urandom", "/dev/zero"], list(spec.get("list_only") or ()))
    _seccomp(libc)
    return abi


def _save_open_figures(out_dir: str, saved: list[str], most: int) -> None:
    import matplotlib.pyplot as plt
    for num in plt.get_fignums():
        if len(saved) >= most:
            break
        path = os.path.join(out_dir, f"picture_{len(saved) + 1}.png")
        plt.figure(num).savefig(path, facecolor=plt.figure(num).get_facecolor())
        saved.append(os.path.basename(path))
    plt.close("all")


def _made_wall(at: str):
    """The wall the stopped build made: (nodes in mm, triangles), or (None, None) where it made none."""
    import numpy as np
    msh, stl = os.path.join(at, "wall.msh"), os.path.join(at, "wall.stl")
    if os.path.exists(msh):
        import gmsh
        gmsh.initialize()
        try:
            gmsh.option.setNumber("General.Terminal", 0)
            gmsh.merge(msh)
            tags, xyz, _ = gmsh.model.mesh.getNodes()
            en = gmsh.model.mesh.getElementsByType(2)[1].astype(np.int64)
        finally:
            gmsh.finalize()
        used, T = np.unique(en, return_inverse=True)
        row = np.zeros(int(tags.max()) + 1, dtype=np.int64)
        row[tags.astype(np.int64)] = np.arange(len(tags))
        return xyz.reshape(-1, 3)[row[used]], T.reshape(-1, 3)
    if os.path.exists(stl):
        with open(stl, "rb") as fh:
            raw = fh.read()
        n = int(np.frombuffer(raw[80:84], dtype="<u4")[0])
        rec = np.frombuffer(raw[84:84 + 50 * n], dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
        P, T = np.unique(rec["v"].reshape(-1, 3), axis=0, return_inverse=True)
        return P.astype(float), T.reshape(-1, 3)
    return None, None


def _skin_run(spec: dict, code: str) -> None:
    """A SCRIPT ON THE TRIANGLES A MESHER READS (engineer/surface_fix): NODES (mm), TRIANGLES, PATCH and SPOT in the
    room, and PART, the part's own file; what it leaves in the first three is the surface."""
    import numpy as np
    with np.load(os.path.join(spec["data_dir"], "skin.npz"), allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    with open(os.path.join(spec["data_dir"], "spot.json"), encoding="utf-8") as fh:
        spot = json.load(fh)
    given = [z[k].copy() for k in "PTL"]
    wall = _made_wall(spec["data_dir"])
    room = {"__name__": "__main__", "np": np, "NODES": z["P"], "TRIANGLES": z["T"], "PATCH": z["L"],
            "PATCHES": [str(n) for n in z["names"]], **({"FACE": z["F"]} if "F" in z else {}), "PART_TO_MM": float(spot.pop("part_to_mm", 1.0)), "SPOT": spot,
            "WALL_NODES": wall[0], "WALL_TRIANGLES": wall[1],
            "PART": next((os.path.join(spec["data_dir"], f) for f in os.listdir(spec["data_dir"]) if f.startswith("part.")), None), "CORES": int(spec.get("cores") or 1)}

    def finish(to: str) -> None:
        T = np.asarray(room["TRIANGLES"], dtype=np.int64).reshape(-1, 3)
        L = np.asarray(room["PATCH"], dtype=np.int64).ravel()
        if len(L) != len(T) and len(z["names"]) == 1:
            L = np.zeros(len(T), dtype=np.int64)
        P = np.asarray(room["NODES"], dtype=float).reshape(-1, 3)
        # (`same`: it is what it was given, so the script only looked)
        np.savez(to, P=P, T=T, L=L, same=[all(np.array_equal(a, b) for a, b in ((P, given[0]), (T, given[1]), (L, given[2])))])
    _go(spec, code, room, finish)


def _go(spec: dict, code: str, room: dict, finish, half=None) -> None:
    """The script run in its room, and what it leaves written by `finish` (`half`: what stands when it stops on the way). check() in
    the room asks the product's own check of that very same file."""
    import script_room as SR
    room["check"] = SR.Asked(spec["work_dir"], finish, Left)
    try:
        _ran(code, room)
        finish(os.path.join(spec["out_dir"], "mesh.npz"))
    except BaseException:
        try:
            (half or finish)(os.path.join(spec["out_dir"], "left.npz"))
        except Exception:  # noqa: BLE001 - it had made nothing yet
            pass
        raise


def _room(spec: dict, gmsh, np, tags=None) -> dict:
    """What every room of gmsh's holds (`tags`: the part's own names, script_room.Tags)."""
    import script_room as SR
    bodies = SR.Bodies(gmsh, tags)
    return {"__name__": "__main__", "gmsh": gmsh, "np": np, "CORES": int(spec.get("cores") or 1), "SPOT": SR.stop(spec["data_dir"]),
            "bodies": bodies, "join": bodies.join, "fill": SR.fill(gmsh)}


def _mesh_run(spec: dict, code: str) -> None:
    """A MESHING SCRIPT: gmsh open on the part (millimetres), the code run over it, and the volume mesh it leaves
    written as plain arrays (engineer/gmsh_script reads them): each entity's place and size, its nodes, its elements."""
    import gmsh
    import numpy as np
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 1)         # (into the box's own log: its signs of life, and its warnings)
    gmsh.option.setNumber("General.NumThreads", int(spec.get("cores") or 1))
    part = os.path.join(spec["data_dir"], "part.brep")
    gmsh.model.add("part")
    gmsh.option.setString("Geometry.OCCTargetUnit", "")
    if os.path.exists(os.path.join(spec["data_dir"], "triangles.npz")):
        return _triangle_run(spec, code, gmsh, np)
    if os.path.exists(os.path.join(spec["data_dir"], "filled.npz")):
        return _filled_run(spec, code, gmsh, np, part)
    gmsh.model.occ.importShapes(part)
    gmsh.model.occ.synchronize()
    if os.path.exists(os.path.join(spec["data_dir"], "surface.npz")):
        return _spot_run(spec, code, gmsh, np, part)
    if os.path.exists(os.path.join(spec["data_dir"], "open.json")):
        return _between_run(spec, code, gmsh, np)
    # (`own`, a part's surfaces, never a shell's; a file with no solid in it IS a mid-surface, whose faces are the walls)
    dim, own = int(spec.get("dim") or 3), _Own(gmsh, np)
    own_names = _numbered(spec, gmsh, np)
    room = {**_room(spec, gmsh, np, own_names.get("TAG")), "PART": part, **own_names}

    def shell(to: str) -> None:
        # (a shell: the surfaces the script drew, never the part's own; a flat section: the ones it was given)
        new = [e for e in gmsh.model.getEntities(2) if e not in own]
        if not new:
            raise Looked(f"no surface stands that is not the part's own ({len(gmsh.model.getEntities(2))} are there, each with the number, "
                         "the middle and the area of a face of the part as it was given)")
        empty = [t for d, t in new if not _meshed(gmsh, d, t)]
        if len(empty) == len(new):
            raise Looked("it left " + ("none of the surfaces it drew" if own.was else "no surface") + f" meshed{NO_MESH}")
        if empty:
            raise Left(f"it left surface {', '.join(map(str, empty))} with no mesh{NO_MESH}")
        _written(to, gmsh, np, [e for e in gmsh.model.getEntities() if e[0] < 2 or e in new])
    _go(spec, code, room, shell if dim == 2 else lambda to: _solid(to, room, gmsh, np), lambda to: _written(to, gmsh, np, gmsh.model.getEntities()))


def _numbered(spec: dict, gmsh, np) -> dict:
    """The part by the numbers it was told by, whatever this copy of it gave them (TAG, FACES_OF), and the surface mesh the stopped
    build kept (NODES, TRIANGLES, FACE), when it kept one."""
    f = os.path.join(spec["data_dir"], "whole.npz")
    if not os.path.exists(f):
        return {}
    import script_room as SR
    with np.load(f, allow_pickle=False) as got:
        z = {k: got[k] for k in got.files}
    out = {"TAG": SR.Tags(gmsh, z["entities"], z["place"]), "TETS": {},
           "FACES_OF": SR.Named({f"P{v}": [f"F{f}" for w, f in z["round"].tolist() if w == v] for v in np.unique(z["round"][:, 0]).tolist()})}
    if "sizes" in z:
        import part_sizes
        sizes = part_sizes.Sizes(gmsh, json.loads(str(z["sizes"])), os.path.join(spec["data_dir"], "part.brep"), z["entities"], z["place"], SR.Tags)
        out.update(size=sizes.size, use_sizes=sizes.use)
    return {**out, "NODES": z["P"], "TRIANGLES": z["T"], "FACE": z["F"]} if len(z["T"]) else out


class _Own:
    """The part's own entities as they were given: a surface is one of them by its number, its middle and its area. (A script that
    takes the part's faces away frees their numbers, and the kernel gives them to what is drawn next: real Opus, 22 Dec.)"""

    def __init__(self, gmsh, np):
        self.gmsh, self.np = gmsh, np
        solid = bool(gmsh.model.getEntities(3))
        self.was = {e: self._is(e) for e in gmsh.model.getEntities() if e[0] == 2} if solid else {}
        self.rest = {e for e in gmsh.model.getEntities() if e[0] != 2} if solid else set()
        box = gmsh.model.getBoundingBox(-1, -1) if solid else (0.0,) * 6
        self.off = 1e-6 * max(b - a for a, b in zip(box[:3], box[3:], strict=True)) if solid else 0.0

    def _is(self, e):
        try:
            return self.np.array(self.gmsh.model.occ.getCenterOfMass(*e)), float(self.gmsh.model.occ.getMass(*e))
        except Exception:  # noqa: BLE001 - made of elements alone: no face of the kernel's
            return None

    def __contains__(self, e) -> bool:
        if e not in self.was:
            return e in self.rest
        a, b = self.was[e], self._is(e)
        if a is None or b is None:
            return a is b
        return bool(self.np.linalg.norm(a[0] - b[0]) <= self.off and abs(a[1] - b[1]) <= 1e-6 * max(a[1], b[1]))


class Left(RuntimeError):
    """What a script that ran through did not leave, or left wrong: a fact about its mesh, no fault in our code."""


#: said wherever a script left no mesh: the same on every route
NO_MESH = " (nothing is meshed for a script: its mesh is what its own gmsh.model.mesh.generate, or its own elements, made)"


class Looked(Left):
    """A script that ran through and left no mesh at all: it looked, and what it printed is its answer."""


def _meshed(gmsh, dim: int = -1, tag: int = -1) -> bool:
    """Whether elements stand there. (Counted: gmsh gives the kinds as an array, which with two kinds in it, triangles beside
    quads or tetrahedra beside pyramids, is neither true nor false.)"""
    return len(gmsh.model.mesh.getElements(dim, tag)[0]) > 0


def _solid(to: str, room: dict, gmsh, np) -> None:
    """What a script for solids leaves: its own TETS on NODES, or the volume mesh in gmsh. Nothing is meshed for it: one that
    leaves none looked (22 Dec: a script that only measured had the whole part meshed after it, and that failure was told as its own)."""
    if room.get("TETS"):
        return _by_arrays(to, room, np)
    if not _meshed(gmsh, 3):
        raise Looked("it left " + ("" if gmsh.model.getEntities(3) else "no solid and ") + f"no volume mesh{NO_MESH}")
    _written(to, gmsh, np, gmsh.model.getEntities())


def _by_arrays(to: str, room: dict, np) -> None:
    """TETS ({part: rows of four of NODES}) with TRIANGLES and FACE, in the shape of _written, by our own numbers."""
    know = {d: {int(str(x)[1:]) for x in names} for d, names in (("P", room["FACES_OF"]), ("F", [f for on in room["FACES_OF"].values() for f in on]))}

    def numbers(names, d: str, where: str):
        # (by name or by number: 'F426' and 426 are the face the stop calls F426)
        said = np.asarray(list(names))
        each, back = np.unique(said, return_inverse=True)
        out = []
        for x in each.tolist():
            digits = str(x).removeprefix(d).removesuffix(".0")
            out.append(int(digits) if digits.isdigit() else -1)
        if strange := [x for x, n in zip(each.tolist(), out, strict=True) if n not in know[d]]:
            one = f"{d}{min(know[d])}" if know[d] else f"{d}1"
            raise Left(f"{where} names {', '.join(map(str, strange[:8]))}{' and more' if len(strange) > 8 else ''}, which the part does not "
                       f"have: each is a name of the stop's, '{one}' or {one[1:]} (TAG['{one}'] is what this copy in gmsh calls it, another number)")
        return np.asarray(out, dtype=np.int64)[np.asarray(back).ravel()]
    P = np.asarray(room["NODES"], dtype=float).reshape(-1, 3)
    T, F = np.asarray(room["TRIANGLES"], dtype=np.int64), np.asarray(room["FACE"])
    if len(F.ravel()) != len(T.reshape(-1, 3)):
        raise Left(f"FACE has {len(F.ravel())} numbers and TRIANGLES {len(T.reshape(-1, 3))} rows: one face number for each")
    T, F = T.reshape(-1, 3), numbers(F.ravel(), "F", "FACE")
    tets = {int(p): np.asarray(t, dtype=np.int64).reshape(-1, 4)
            for p, t in zip(numbers(room["TETS"], "P", "TETS"), room["TETS"].values(), strict=True)}
    ents = [(2, f) for f in np.unique(F).tolist()] + [(3, p) for p in tets]
    rows = [T[F == f] for f in np.unique(F).tolist()] + list(tets.values())
    for (_d, t), x in zip(ents, rows, strict=True):
        if len(x) and (x.min() < 0 or x.max() >= len(P)):
            raise Left(f"{'P' if _d == 3 else 'F'}{t} names node {int(x.max() if x.max() >= len(P) else x.min())}, and NODES has {len(P)} rows")
    free, start, tags = np.ones(len(P), bool), [0], []
    for x in rows:                              # (each node on the first thing that has it: a face before a part)
        mine = np.unique(x)
        mine = mine[free[mine]]
        free[mine] = False
        tags.append(mine)
        start.append(start[-1] + len(mine))
    at = np.cumsum([0, *(x.size for x in rows)])
    on = np.concatenate(tags)
    np.savez(to, named=np.array([1]), entities=np.array(ents, dtype=np.int64), place=np.zeros((len(ents), 3)), size=np.full(len(ents), -1.0),
             box=np.zeros((len(ents), 6)), sides=np.zeros((0, 2), dtype=np.int64),
             node_start=np.array(start, dtype=np.int64), node_tags=on + 1, xyz=P[on].ravel(),
             blocks=np.array([(i, 2 if ents[i][0] == 2 else 4, at[i], at[i + 1]) for i in range(len(ents))], dtype=np.int64),
             conn=np.concatenate([x.ravel() for x in rows]) + 1)


def _triangle_run(spec: dict, code: str, gmsh, np) -> None:
    """A MESHING SCRIPT ON A PART THAT IS TRIANGLES AND NO CAD (engineer/script_part): gmsh open on them, a discrete surface
    for each face by its own number, a volume for each solid they close."""
    with np.load(os.path.join(spec["data_dir"], "triangles.npz"), allow_pickle=False) as f:
        P, T, F, solids = (f[k] for k in ("P", "T", "F", "solids"))
    done, model = np.zeros(len(P), dtype=bool), gmsh.model
    for s in np.unique(F).tolist():
        model.addDiscreteEntity(2, s)
        mine = np.unique(T[F == s])
        new = mine[~done[mine]]
        done[new] = True
        model.mesh.addNodes(2, s, (new + 1).tolist(), P[new].ravel().tolist())
    for s in np.unique(F).tolist():
        model.mesh.addElementsByType(s, 2, [], (T[F == s] + 1).ravel().tolist())
    model.mesh.createTopology(False, True)
    for v in np.unique(solids[:, 0]).tolist():
        on, loops = {s: set(np.unique(T[F == s]).tolist()) for s in solids[solids[:, 0] == v][:, 1].tolist()}, []
        while on:                               # (faces that hang together are one shell, the outer one first)
            s, nodes = on.popitem()
            group = [s]
            while more := [k for k, n in on.items() if n & nodes]:
                for k in more:
                    nodes |= on.pop(k)
                    group.append(k)
            loops.append((-float(np.linalg.norm(np.ptp(P[sorted(nodes)], axis=0))), sorted(group)))
        model.geo.addVolume([model.geo.addSurfaceLoop(g) for _size, g in sorted(loops)], v)
    model.geo.synchronize()
    room = {**_room(spec, gmsh, np), "NODES": P, "TRIANGLES": T, "FACE": F, "TETS": {},
            "FACES_OF": {f"P{v}": [f"F{f}" for w, f in solids.tolist() if w == v] for v in np.unique(solids[:, 0]).tolist()}}
    _go(spec, code, room, lambda to: _solid(to, room, gmsh, np), lambda to: _written(to, gmsh, np, model.getEntities()))


def _filled_run(spec: dict, code: str, gmsh, np, part: str) -> None:
    """A SCRIPT ON THE FILLED MESH (engineer/filled): the part with its whole linear mesh on it, every node and element on
    its own entity under its own number; the mesh the script leaves on those entities is written, in the build's own numbers. A
    part with no CAD is its mesh alone, one discrete entity for each face, edge and volume."""
    with np.load(os.path.join(spec["data_dir"], "filled.npz"), allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    model, mesh, xyz = gmsh.model, gmsh.model.mesh, z["xyz"].reshape(-1, 3)
    ents, to = [tuple(map(int, e)) for e in z["entities"]], {}
    if os.path.exists(part):
        model.occ.importShapes(part)
        model.occ.synchronize()
        # (written and read again it may number its entities anew: each is the nearest of its kind not taken; a volume by
        # the faces round it)
        for d in range(3):
            tags = [t for _d, t in model.getEntities(d)]
            P = np.array([model.getValue(0, t, []) if d == 0 else model.occ.getCenterOfMass(d, t) for t in tags]).reshape(-1, 3)
            for i, e in enumerate(ents):
                if e[0] == d:
                    k = int(np.linalg.norm(P - z["place"][i], axis=1).argmin())
                    to[e], P[k] = tags[k], np.inf
        skin = {v: {abs(t) for _d, t in model.getBoundary([(3, v)], False, False)} for _d, v in model.getEntities(3)}
        for v in [t for d, t in ents if d == 3]:
            here = {to[(2, int(f))] for f in z["skins"][z["skins"][:, 0] == v, 1]}
            to[(3, v)] = min(skin, key=lambda k: len(skin[k] ^ here))
            skin.pop(to[(3, v)])
    else:
        for d, t in ents:
            model.addDiscreteEntity(d, t)
            to[(d, t)] = t
    for i, e in enumerate(ents):
        a, b = int(z["node_start"][i]), int(z["node_start"][i + 1])
        if b > a:
            # (a point's own place on its curve or face: not on a discrete one, which has none)
            uv = z["uv"][int(z["uv_start"][i]):int(z["uv_start"][i + 1])] if os.path.exists(part) else []
            mesh.addNodes(e[0], to[e], z["node_tags"][a:b], xyz[a:b].ravel(), uv)
    for i, kind, a, b, x, y in z["blocks"]:
        mesh.addElementsByType(to[ents[int(i)]], int(kind), z["els"][int(x):int(y)], z["conn"][int(a):int(b)])
    of = np.zeros(int(z["node_tags"].max()) + 1, dtype=np.int64)
    of[z["node_tags"]] = np.arange(len(z["node_tags"]))
    skin = [z["conn"][int(a):int(b)].reshape(-1, 3) for _i, kind, a, b, _x, _y in z["blocks"] if kind == 2]
    drawn = not os.path.exists(part) and bool(skin)         # (inside() and wall() then measure on the mesh's own surface)
    _ran(code, {"__name__": "__main__", "gmsh": gmsh, "np": np, "PART": part if os.path.exists(part) else None,
                "_SKIN": xyz[of[np.concatenate(skin)]] if drawn else None, "PLACES": z["places"].reshape(-1, 3),
                "CORES": int(spec.get("cores") or 1)})
    if not mesh.getElements(3)[0]:
        raise RuntimeError("the script left no volume mesh")
    start, ustart, tags, pts, uvs, blocks, els, conn, at, n = [0], [0], [], [], [], [], [], [], 0, 0
    for i, e in enumerate(ents):
        on = 0 < e[0] < 3
        nt, nx, nu = mesh.getNodes(e[0], to[e], False, on)
        tags.append(np.asarray(nt, dtype=np.int64))
        pts.append(np.asarray(nx, dtype=float))
        nu = np.asarray(nu if on else [], dtype=float)
        if on and os.path.exists(part) and len(nu) != e[0] * len(nt):      # (gmsh gives none for nodes it was given without)
            nu = np.asarray(model.getParametrization(e[0], to[e], nx), dtype=float)
        uvs.append(nu)
        start.append(start[-1] + len(nt))
        ustart.append(ustart[-1] + len(uvs[-1]))
        for kind, el, nodes in zip(*mesh.getElements(e[0], to[e]), strict=True):
            blocks.append((i, int(kind), at, at + len(nodes), n, n + len(el)))
            els.append(np.asarray(el, dtype=np.int64))
            conn.append(np.asarray(nodes, dtype=np.int64))
            at, n = at + len(nodes), n + len(el)
    left = {"node_start": np.array(start, dtype=np.int64), "node_tags": np.concatenate(tags), "xyz": np.concatenate(pts),
            "blocks": np.array(blocks, dtype=np.int64), "els": np.concatenate(els), "conn": np.concatenate(conn)}
    if all(np.array_equal(v, z[k]) for k, v in left.items()):
        raise Looked("it left the whole filled mesh as it was")
    np.savez(os.path.join(spec["out_dir"], "mesh.npz"), entities=z["entities"], place=z["place"], uv=np.concatenate(uvs),
             uv_start=np.array(ustart, dtype=np.int64), **left)


def _written(to: str, gmsh, np, ents: list) -> None:
    """The mesh on these entities as plain arrays, each volume's box, and what stands beside each face, edge and point one dimension up."""
    place, size, start, tags, xyz, blocks, conn, at = [], [], [0], [], [], [], [], 0
    box, sides = np.zeros((len(ents), 6)), []
    for i, (d, t) in enumerate(ents):
        try:
            if d == 3:
                box[i] = gmsh.model.getBoundingBox(d, t)
            else:
                sides += [(i, int(v)) for v in gmsh.model.getAdjacencies(d, t)[0]]
        except Exception:  # noqa: BLE001, S112 - a volume with no boundary of its own (made of elements alone)
            continue
    kernel = set(gmsh.model.occ.getEntities())
    for i, (d, t) in enumerate(ents):
        nt, nx, _p = gmsh.model.mesh.getNodes(d, t)
        try:
            if d and (d, t) not in kernel:
                raise ValueError("triangles")       # (the kernel would say "Error: Unknown entity" for each, which reads as the script's)
            place.append(gmsh.model.getValue(0, t, []) if d == 0 else gmsh.model.occ.getCenterOfMass(d, t))
            size.append(0.0 if d == 0 else gmsh.model.occ.getMass(d, t))
        except Exception:  # noqa: BLE001 - not of the CAD kernel (triangles): where its nodes are, and no size
            place.append(np.asarray(nx).reshape(-1, 3).mean(axis=0) if len(nt) else np.zeros(3))
            size.append(-1.0)
        tags.append(np.asarray(nt, dtype=np.int64))
        xyz.append(np.asarray(nx, dtype=float))
        start.append(start[-1] + len(nt))
        for kind, _el, nodes in zip(*gmsh.model.mesh.getElements(d, t), strict=True):
            blocks.append((i, int(kind), at, at + len(nodes)))
            conn.append(np.asarray(nodes, dtype=np.int64))
            at += len(nodes)
    np.savez(to, entities=np.array(ents, dtype=np.int64), box=box, sides=np.array(sides, dtype=np.int64).reshape(-1, 2),
             place=np.array(place, dtype=float), size=np.array(size, dtype=float),
             node_start=np.array(start, dtype=np.int64), node_tags=np.concatenate(tags), xyz=np.concatenate(xyz),
             blocks=np.array(blocks, dtype=np.int64), conn=np.concatenate(conn))


def _spot_run(spec: dict, code: str, gmsh, np, part: str) -> None:
    """A SCRIPT FOR ONE SPOT (engineer/spot): the part with its surface mesh on it, the spot's FACES empty and, with the
    curves only they bound (CURVES, meshed as they were), alone visible; the mesh left on those is written, in the build's own numbers."""
    with np.load(os.path.join(spec["data_dir"], "surface.npz"), allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    ents = [tuple(map(int, e)) for e in z["entities"]]
    # (a part written and read again may number its entities anew: each is known by where it stands and what stands beside it, which
    # tells two that lie on each other apart)
    import script_room as SR
    known = SR.Tags(gmsh, z["entities"], z["near"] if "near" in z else np.hstack([z["place"], z["place"]]))
    known.known()
    to = {("VEF".index(k[0]), int(k[1:])): t for k, t in known.items()}
    spot = [tuple(map(int, e)) for e in z["spot"]]
    mesh, xyz = gmsh.model.mesh, z["xyz"].reshape(-1, 3)
    for i, e in enumerate(ents):
        a, b = int(z["node_start"][i]), int(z["node_start"][i + 1])
        if (e not in spot or e[0] == 1) and b > a:
            mesh.addNodes(e[0], to[e], z["node_tags"][a:b], xyz[a:b].ravel(),
                          z["uv"][int(z["uv_start"][i]):int(z["uv_start"][i + 1])] if e[0] == 1 else [])
    for i, kind, a, b in z["blocks"]:
        if ents[int(i)] not in spot or ents[int(i)][0] == 1:
            mesh.addElementsByType(to[ents[int(i)]], int(kind), [], z["conn"][int(a):int(b)])
    faces, curves = [to[e] for e in spot if e[0] == 2], [to[e] for e in spot if e[0] == 1]
    gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
    gmsh.model.setVisibility([(2, t) for t in faces] + [(1, t) for t in curves], 1)
    for name in ("MeshOnlyVisible", "MeshOnlyEmpty"):
        gmsh.option.setNumber(f"Mesh.{name}", 1)
    gmsh.option.setNumber("Mesh.Renumber", 0)
    def write(out: str, whole: bool) -> None:
        start, tags, pts, blocks, conn, at = [0], [], [], [], [], 0
        for i, e in enumerate(spot):
            nt, nx, _p = mesh.getNodes(e[0], to[e])
            tags.append(np.asarray(nt, dtype=np.int64))
            pts.append(np.asarray(nx, dtype=float))
            start.append(start[-1] + len(nt))
            for kind, _el, nodes in zip(*mesh.getElements(e[0], to[e]), strict=True):
                blocks.append((i, int(kind), at, at + len(nodes)))
                conn.append(np.asarray(nodes, dtype=np.int64))
                at += len(nodes)
            if whole and e[0] == 2 and not any(b[0] == i for b in blocks):
                raise Left(f"it left F{e[1]} (here {to[e]}) with no mesh{NO_MESH}")
        own, conn = np.concatenate(tags), np.concatenate(conn)
        other = np.setdiff1d(conn, own)
        np.savez(out, entities=np.array(spot, dtype=np.int64),
                 node_start=np.array(start, dtype=np.int64), node_tags=own, xyz=np.concatenate(pts),
                 blocks=np.array(blocks, dtype=np.int64), conn=conn, other_tags=other,
                 other_xyz=np.array([mesh.getNode(int(n))[0] for n in other], dtype=float).reshape(-1, 3))

    def finish(out: str) -> None:
        if not any(len(x) for t in faces for x in mesh.getElements(2, t)[1]):
            raise Looked(f"it left every one of its FACES empty{NO_MESH}")
        write(out, True)
    # what stood on the faces it is given empty: a script for one place in a face puts the rest of it back
    was: dict = {}
    for i, e in enumerate(ents):
        if e in spot and e[0] == 2:
            a, b = int(z["node_start"][i]), int(z["node_start"][i + 1])
            was[to[e]] = {"nodes": z["node_tags"][a:b], "xyz": xyz[a:b],
                          "elements": [(int(kind), z["conn"][int(p):int(q)]) for n, kind, p, q in z["blocks"] if int(n) == i]}
    room = {**_room(spec, gmsh, np), "PART": part, "FACES": faces, "CURVES": curves, "WAS": was,
            "TAG": SR.Named({f"{'PEF'[d]}{t}": k for (d, t), k in to.items() if d})}
    _go(spec, code, room, finish, lambda out: write(out, False))


def _between_run(spec: dict, code: str, gmsh, np) -> None:
    """A SCRIPT FOR WALLS THAT DO NOT MEET (engines/shell_whole.between): gmsh open on the mid-surface, its walls (WALLS)
    and their open edges (OPEN) by name; the surfaces the code draws, never the walls, are written as a BREP."""
    with open(os.path.join(spec["data_dir"], "open.json"), encoding="utf-8") as fh:
        told = json.load(fh)
    own = set(gmsh.model.getEntities())
    faces = sorted(t for d, t in own if d == 2)         # (numbered in the file's order, which is the names')
    if len(faces) != len(told["walls"]):
        raise RuntimeError(f"the mid-surface opened with {len(faces)} surfaces where it has {len(told['walls'])}")
    walls: dict = {}
    for t, name in zip(faces, told["walls"], strict=True):
        walls.setdefault(name, []).append(t)
    round_ = {t: [c for _d, c in gmsh.model.getBoundary([(2, t)], combined=False, oriented=False)] for t in faces}
    held = [c for cs in round_.values() for c in cs]
    opened: dict = {}
    for name, points in told["open"].items():
        free = sorted({c for t in walls[name] for c in round_[t] if held.count(c) == 1})
        for p in points if free else []:
            c = min(free, key=lambda c, p=p: float(np.linalg.norm(np.array(gmsh.model.getClosestPoint(1, c, p)[0]) - p)))
            if c not in opened.setdefault(name, []):
                opened[name].append(c)
    metal = os.path.join(spec["data_dir"], "metal.brep")
    _ran(code, {**_room(spec, gmsh, np), "WALLS": walls, "OPEN": opened,
                                           "PART": metal if os.path.exists(metal) else None})
    occ = gmsh.model.occ
    occ.synchronize()
    drawn = [e for e in occ.getEntities(2) if e not in own]
    if not drawn:
        raise Looked("it drew no surface of its own (gmsh.model.occ)")
    occ.remove(occ.getEntities(3))
    occ.remove([e for e in occ.getEntities(2) if e not in drawn])
    occ.synchronize()
    gmsh.write(os.path.join(spec["out_dir"], "mesh.brep"))


#: a cell by its nodes in gmsh's order -> its faces, seen from outside
_FACES = {4: ((0, 2, 1), (0, 1, 3), (1, 2, 3), (0, 3, 2)),
          5: ((0, 3, 2, 1), (0, 1, 4), (1, 2, 4), (2, 3, 4), (3, 0, 4)),
          6: ((0, 2, 1), (3, 4, 5), (0, 1, 4, 3), (1, 2, 5, 4), (2, 0, 3, 5)),
          8: ((0, 3, 2, 1), (4, 5, 6, 7), (0, 1, 5, 4), (1, 2, 6, 5), (2, 3, 7, 6), (3, 0, 4, 7))}


def _cells_run(spec: dict, code: str) -> None:
    """A SCRIPT ON THE CELLS OF A FINISHED MESH (engines/spot_cells): NODES (mm) and CELLS (each the list of its faces) round
    the spot, SPOT, FIXED and WALL in the room, with around() and fill(); it moves or adds NODES, names the cells it takes out
    in GONE and the ones it puts in in NEW, by their nodes or by their faces."""
    import gmsh
    import numpy as np
    import script_room
    with np.load(os.path.join(spec["data_dir"], "cells.npz"), allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    with open(os.path.join(spec["data_dir"], "spot.json"), encoding="utf-8") as fh:
        spot = json.load(fh)
    P, own, nei, n = z["P"], z["owner"].tolist(), z["neighbour"].tolist(), int(z["n"])
    faces = np.split(z["verts"], np.cumsum(z["size"])[:-1]) if len(z["size"]) else []
    names = dict(zip(z["labels"].tolist(), z["names"].tolist(), strict=True))
    cells: list = [[] for _ in range(n)]
    of: list = [[] for _ in range(n)]
    for k, f in enumerate(faces):
        cells[own[k]].append(f)
        of[own[k]].append(k)
        if nei[k] >= 0:
            cells[nei[k]].append(f[::-1])
            of[nei[k]].append(k)

    def around(which) -> list:
        """The faces round these cells, each the row of its nodes seen from outside them."""
        inside = {int(c) for c in which}
        out = []
        for c in sorted(inside):
            for k, f in zip(of[c], cells[c], strict=True):
                if (nei[k] if own[k] == c else own[k]) not in inside:
                    out.append(f)
        return out

    def fill(round_, size_mm=None, nodes=None):
        """(new nodes to put after NODES, tetrahedra by their nodes) that fill a closed set of faces, by gmsh: a face of more than
        three nodes is cut into triangles on its own nodes. size_mm: the longest inside; left out, as the faces are."""
        X = np.asarray(room["NODES"] if nodes is None else nodes, dtype=float).reshape(-1, 3)
        T = []
        for f in round_:
            f = [int(v) for v in f]
            if len(f) == 4 and np.linalg.norm(X[f[1]] - X[f[3]]) < np.linalg.norm(X[f[0]] - X[f[2]]):
                f = f[1:] + f[:1]
            T += [(f[0], f[i], f[i + 1]) for i in range(1, len(f) - 1)]
        T = np.array(T, dtype=np.int64)
        used = np.unique(T)
        was = gmsh.model.getCurrent()
        gmsh.model.add("fill")
        try:
            gmsh.model.addDiscreteEntity(2, 1)
            gmsh.model.mesh.addNodes(2, 1, (used + 1).tolist(), X[used].ravel().tolist())
            gmsh.model.mesh.addElementsByType(1, 2, [], (T + 1).ravel().tolist())
            gmsh.model.geo.addVolume([gmsh.model.geo.addSurfaceLoop([1])], 1)
            gmsh.model.geo.synchronize()
            if size_mm:
                gmsh.option.setNumber("Mesh.MeshSizeMax", float(size_mm))
            gmsh.model.mesh.generate(3)
            tags, xyz, _p = gmsh.model.mesh.getNodes(3, 1)
            tets = np.asarray(gmsh.model.mesh.getElementsByType(4)[1], dtype=np.int64).reshape(-1, 4) - 1
        finally:
            gmsh.option.setNumber("Mesh.MeshSizeMax", 1e22)
            gmsh.model.remove()
            if was:
                gmsh.model.setCurrent(was)
        if not len(tets):
            raise RuntimeError(f"fill: gmsh made no cell in there and told no error; {script_room.not_met(T)}")
        new = np.asarray(tags, dtype=np.int64) - 1
        to = np.arange(int(max(tets.max(), used.max())) + 1)
        to[new] = len(X) + np.arange(len(new))
        return np.asarray(xyz, dtype=float).reshape(-1, 3), to[tets]
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("General.NumThreads", int(spec.get("cores") or 1))
    gmsh.option.setNumber("Mesh.Renumber", 0)            # (fill reads the nodes it gave by their numbers)
    spot["cells"] = z["spot"].tolist()
    room = {"__name__": "__main__", "np": np, "gmsh": gmsh, "NODES": P.copy(), "CELLS": cells, "SPOT": spot,
            "FIXED": z["fixed"], "WALL": [(names[int(b)], own[k], faces[k]) for k, b in enumerate(z["label"].tolist()) if b >= 0],
            "GONE": [], "NEW": [], "around": around, "fill": fill, "PART_TO_MM": float(spot.pop("part_to_mm", 1.0)),
            "PART": next((os.path.join(spec["data_dir"], f) for f in os.listdir(spec["data_dir"]) if f.startswith("part.")), None),
            "CORES": int(spec.get("cores") or 1)}
    _ran(code, room)
    V: list[int] = []
    size: list[int] = []
    cell: list[int] = []
    new = room["NEW"]
    for i, c in enumerate(new if new is not None else ()):
        c = [int(v) for v in c] if np.ndim(c[0]) == 0 else c
        if isinstance(c[0], int):
            if len(c) not in _FACES:
                raise Left(f"NEW[{i}] has {len(c)} nodes: 4, 5, 6 or 8 in gmsh's order, or give the cell as the list of its faces")
            c = [[c[k] for k in f] for f in _FACES[len(c)]]
        for f in c:
            V.extend(int(v) for v in f)
            size.append(len(f))
            cell.append(i)
    gone = np.unique(np.asarray(list(room["GONE"]), dtype=np.int64)) if len(room["GONE"]) else np.zeros(0, dtype=np.int64)
    if len(gone) and (gone[0] < 0 or gone[-1] >= n):
        raise Left(f"GONE names cell {int(gone[-1] if gone[-1] >= n else gone[0])}: CELLS has {n}")
    np.savez(os.path.join(spec["out_dir"], "mesh.npz"), P=np.asarray(room["NODES"], dtype=float).reshape(-1, 3), gone=gone,
             V=np.array(V, dtype=np.int64), size=np.array(size, dtype=np.int64), cell=np.array(cell, dtype=np.int64))


def _elements_run(spec: dict, code: str) -> None:
    """A SCRIPT ON THE ELEMENTS OF A FINISHED SHEET (engines/gmsh/element_script): NODES (mm) and ELEMENTS (their nodes) in the
    room, SPOT, the middle of the wall open in gmsh, with around(), fill() and on_part(); it adds or moves NODES, names the
    elements it takes out in GONE and the ones it puts in in NEW."""
    import gmsh
    import numpy as np
    with np.load(os.path.join(spec["data_dir"], "elements.npz"), allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    with open(os.path.join(spec["data_dir"], "spot.json"), encoding="utf-8") as fh:
        spot = json.load(fh)
    els = [c.tolist() for c in np.split(z["conn"], np.cumsum(z["size"])[:-1])]
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("General.NumThreads", int(spec.get("cores") or 1))
    part = next((os.path.join(spec["data_dir"], f) for f in os.listdir(spec["data_dir"]) if f.startswith("part.")), None)
    if part:
        gmsh.merge(part)
    home = gmsh.model.getCurrent()
    faces = [(t, np.asarray(gmsh.model.getBoundingBox(2, t))) for _d, t in gmsh.model.getEntities(2)]

    def on_part(points):
        """The nearest point of the part to each of these."""
        P = np.asarray(points, dtype=float).reshape(-1, 3)
        best, out, was = np.full(len(P), np.inf), P.copy(), gmsh.model.getCurrent()
        gmsh.model.setCurrent(home)
        for t, b in faces if len(P) else ():
            q = np.asarray(gmsh.model.getClosestPoint(2, t, P.ravel().tolist())[0], dtype=float).reshape(-1, 3)
            d = np.linalg.norm(q - P, axis=1) + np.linalg.norm(np.maximum(0.0, np.maximum(b[:3] - q, q - b[3:])), axis=1)
            out[d < best], best = q[d < best], np.minimum(best, d)
        gmsh.model.setCurrent(was)
        return out

    def around(which) -> list:
        """The closed rows of nodes round these elements."""
        sides = [(a, b) for c in {int(e) for e in which} for a, b in zip(els[c], els[c][1:] + els[c][:1], strict=True)]
        held = set(sides)
        after: dict = {}
        for a, b in sides:
            if (b, a) not in held:
                after.setdefault(a, []).append(b)
        out = []
        while after:
            row = [next(iter(after))]
            while row and row[-1] in after:
                to = after[row[-1]].pop()
                if not after[row[-1]]:
                    del after[row[-1]]
                if to in row:                   # (closed; where two rows share a node each is a row of its own)
                    k = row.index(to)
                    out.append(row[k:])
                    row = row[:k + 1] if k else []
                else:
                    row.append(to)
            if len(row) > 1:
                raise RuntimeError(f"around: the edge of these elements does not close at node {row[-1]}")
        return out

    def _plane(P):
        """(the middle of a row of points, two directions along the plane it lies in, the direction across it)."""
        mid = P.mean(axis=0)
        n = np.cross(P - mid, np.roll(P, -1, axis=0) - mid).sum(axis=0)
        n = n / max(float(np.linalg.norm(n)), 1e-300)
        u = np.cross(n, np.eye(3)[int(np.argmin(np.abs(n)))])
        u = u / np.linalg.norm(u)
        return mid, np.array([u, np.cross(n, u)]), n

    def _holds(A, B) -> bool:
        """Whether the row B lies inside the row A, seen across A's plane and no further off it than either is wide there."""
        mid, axes, n = _plane(A)
        U, b = (A - mid) @ axes.T, (B - mid) @ axes.T
        V = np.roll(U, -1, axis=0)
        cut = (U[None, :, 1] > b[:, None, 1]) != (V[None, :, 1] > b[:, None, 1])
        rise = np.where(V[:, 1] == U[:, 1], 1.0, V[:, 1] - U[:, 1])
        right = b[:, None, 0] < U[None, :, 0] + (b[:, None, 1] - U[None, :, 1]) * (V - U)[None, :, 0] / rise[None]
        off = float(np.abs((B - mid) @ n).min())
        room = float(np.abs((A - mid) @ n).max()) + float(np.ptp(B, axis=0).max())
        return bool(((cut & right).sum(axis=1) % 2 == 1).mean() > 0.5 and off <= room)

    def fill(rows, size_mm=None, quads=True):
        """(new nodes to put after NODES, elements by their nodes) that fill what lies inside closed rows of nodes (a row inside
        another is a hole of it), laid on the part. size_mm: the longest inside; left out, as the rows are."""
        X = np.asarray(room["NODES"], dtype=float).reshape(-1, 3)
        rows = [[int(v) for v in r] for r in (rows if np.ndim(rows[0]) else [rows])]

        def wide(r):
            P = X[r] - X[r].mean(axis=0)
            return float(np.linalg.norm(np.cross(P, np.roll(P, -1, axis=0)).sum(axis=0)))
        pieces: list = []
        for r in sorted(rows, key=wide, reverse=True):
            of = next((p for p in pieces if _holds(X[p[0]], X[r])), None)
            if of is None:
                pieces.append([r])
            else:
                of.append(r)
        more, new = np.zeros((0, 3)), []
        for p in pieces:
            xyz, got = _fill_one(X, p, size_mm, quads, len(X) + len(more))
            more, new = np.vstack([more, xyz]), new + got
        return more, new

    def _fill_one(X, rows, size_mm, quads, first):
        """One piece of fill(): its outside row and the holes in it; its new nodes are numbered from `first`."""
        mid, axes, n = _plane(X[rows[0]])
        used = list(dict.fromkeys(v for r in rows for v in r))
        to = {v: i + 1 for i, v in enumerate(used)}
        flat, high = (X[used] - mid) @ axes.T, (X[used] - mid) @ n
        size = np.zeros(len(used))
        for r in rows:
            long = np.linalg.norm(X[r] - X[r[1:] + r[:1]], axis=1)
            size[[to[v] - 1 for v in r]] = 0.5 * (long + np.roll(long, 1))
        geo, was = gmsh.model.geo, gmsh.model.getCurrent()
        gmsh.model.add("fill")
        before = {k: gmsh.option.getNumber(k) for k in ("Mesh.Algorithm", "Mesh.MeshSizeMax", "Mesh.Smoothing")}
        try:
            for i, p in enumerate(flat):
                geo.addPoint(*p.tolist(), 0.0, float(size[i]), i + 1)
            loops = [geo.addCurveLoop([geo.addLine(to[a], to[b]) for a, b in zip(r, r[1:] + r[:1], strict=True)]) for r in rows]
            s = geo.addPlaneSurface(loops)
            geo.synchronize()
            for _d, c in gmsh.model.getEntities(1):
                gmsh.model.mesh.setTransfiniteCurve(c, 2)
            if quads:
                gmsh.model.mesh.setRecombine(2, s)
            gmsh.option.setNumber("Mesh.Algorithm", 8 if quads else 6)
            gmsh.option.setNumber("Mesh.Smoothing", 10)
            if size_mm:
                gmsh.option.setNumber("Mesh.MeshSizeMax", float(size_mm))
            gmsh.model.mesh.generate(2)
            row = {int(gmsh.model.mesh.getNodes(0, i)[0][0]): v for v, i in to.items()}
            tags, xyz, _p = gmsh.model.mesh.getNodes(2, s)
            row.update({int(t): first + i for i, t in enumerate(tags)})
            new = []
            for kind, _t, nodes in zip(*gmsh.model.mesh.getElements(2, s), strict=True):
                new += [[row[int(v)] for v in e] for e in np.asarray(nodes).reshape(-1, 3 if kind == 2 else 4)]
        finally:
            gmsh.model.remove()
            gmsh.model.setCurrent(was)
            for k, v in before.items():
                gmsh.option.setNumber(k, v)
        if not new:
            raise RuntimeError("fill: gmsh made no element between these rows and told no error")
        at = np.asarray(xyz, dtype=float).reshape(-1, 3)[:, :2]
        w = 1.0 / np.maximum(((at[:, None] - flat[None]) ** 2).sum(axis=2), 1e-300)
        return on_part(mid + at @ axes + ((w @ high) / w.sum(axis=1))[:, None] * n), new
    spot["elements"] = z["spot"].tolist()
    room = {"__name__": "__main__", "np": np, "gmsh": gmsh, "NODES": z["P"].copy(), "ELEMENTS": els, "SPOT": spot, "GONE": [], "NEW": [],
            "around": around, "fill": fill, "on_part": on_part, "PART": part, "CORES": int(spec.get("cores") or 1)}
    exec(compile(code, "<opus>", "exec"), room)  # noqa: S102 - the jailed child exists to run it
    new = [[int(v) for v in c] for c in (room["NEW"] if room["NEW"] is not None else ())]
    np.savez(os.path.join(spec["out_dir"], "mesh.npz"), P=np.asarray(room["NODES"], dtype=float).reshape(-1, 3),
             gone=np.asarray(list(room["GONE"]), dtype=np.int64), V=np.array([v for c in new for v in c], dtype=np.int64),
             size=np.array([len(c) for c in new], dtype=np.int64))


#: how the text of an error begins that is no line of the script's: it had come to its end; and of one that is ours
RAN_THROUGH = "your script ran through"
NOT_JUDGED = "our check failed, your result was not judged: "
OURS = f"{RAN_THROUGH}; {NOT_JUDGED}"


def _ran(code: str, room: dict) -> None:
    """The script itself; what fails after this is no line of it, and is told so (_own_words)."""
    import hexera_part
    import script_room as SR
    if room.get("gmsh") is not None:
        SR.true_edges(room["gmsh"])
    room.update(hexera_part.of_room(room))
    exec(compile(code, "<opus>", "exec"), room)  # noqa: S102 - the jailed child exists to run it
    linecache.cache["<opus> ran"] = (0, None, [], "")


def _after() -> str:
    """The error in hand when the script had run through: what it left, gmsh on what it left, or our own code."""
    kind, exc, _tb = sys.exc_info()
    if isinstance(exc, Left):
        return f"{RAN_THROUGH}, but {exc}"
    if kind is Exception:                                 # (gmsh's own errors are of no other kind)
        return f"{RAN_THROUGH}; gmsh then failed on what it left: {exc}"
    return OURS + "".join(traceback.format_exception_only(kind, exc)).strip()[-2500:]


def _own_words() -> str:
    """The error in hand as the script's writer needs it: from the script's own line on, none of the lines that ran it."""
    kind, exc, tb = sys.exc_info()
    if "<opus> ran" in linecache.cache:
        return _after()
    first = tb
    while first is not None and first.tb_frame.f_code.co_filename != "<opus>":
        first = first.tb_next
    return "".join(traceback.format_exception(kind, exc, first or tb))[-3000:]


def watched(where, every_s: float = WHERE_S, held_s: float = 3 * WHERE_S) -> None:
    """The lines this thread is on, written to the open file `where` every `every_s`. A thread of python looks: it can only look
    while the script's own thread stands still. Python's timed dump looks without waiting for that, and a script it met in the
    middle of a call was ended by signal 11 now and then; so the dump is left for the one time no thread can look and the lines
    cannot move: when one long call has held all of python for `held_s`."""
    who = threading.get_ident()

    def look() -> None:
        while True:
            faulthandler.dump_traceback_later(held_s, repeat=True, file=where)
            time.sleep(every_s)
            frame, said = sys._current_frames().get(who), [f"Timeout ({every_s:g} s)"]
            while frame is not None:
                said.append(f'  File "{frame.f_code.co_filename}", line {frame.f_lineno or 0} in {frame.f_code.co_name}')
                frame = frame.f_back
            where.write("\n".join(said) + "\n")
            where.flush()
    threading.Thread(target=look, daemon=True, name="where").start()


def main(argv: list[str]) -> int:
    with open(argv[1], encoding="utf-8") as fh:
        spec = json.load(fh)
    with open(spec["code_file"], encoding="utf-8") as fh:
        code = fh.read()
    linecache.cache["<opus>"] = (len(code), None, code.splitlines(True), "<opus>")        # (an error shows the script's own line)
    result: dict = {"saved": [], "error": None}
    # (where a script is, written every WHERE_S: watched(); opened before the box closes, as the box may not write there)
    where = open(spec["where_file"], "w", encoding="utf-8") if spec.get("where_file") else None  # noqa: SIM115 - held to the end
    try:
        result["landlock_abi"] = jail(spec)
    except Exception as exc:  # noqa: BLE001 - FAIL CLOSED: the code never runs
        sys.stderr.write(f"jail failed: {exc}\n")
        return JAIL_FAILED
    os.chdir(spec["work_dir"])
    sys.path[:0] = [spec["lib_dir"]]
    if spec.get("mesh") or "gmsh" in code:                  # (every room: a script and our own helpers use one and the same gmsh)
        import after_an_error
        import gmsh
        import script_room
        after_an_error.for_scripts(gmsh)
    if spec.get("mesh"):
        # (the script's own lines go where stdout was opened to; gmsh's, written by its C code to 1, beside the errors)
        sys.stdout = os.fdopen(os.dup(1), "w", encoding="utf-8", buffering=1)
        os.dup2(2, 1)
        script_room.leave_marks(spec["work_dir"])
        if where is not None:
            watched(where)
        try:
            by = {"skin.npz": _skin_run, "cells.npz": _cells_run, "elements.npz": _elements_run}
            next((do for name, do in by.items() if os.path.exists(os.path.join(spec["data_dir"], name))), _mesh_run)(spec, code)
        except BaseException as exc:  # noqa: BLE001 - the script's own error goes back to Opus to fix
            result["error"], result["looked"] = _own_words(), isinstance(exc, Looked)
        with open(os.path.join(spec["work_dir"], "result.json"), "w", encoding="utf-8") as fh:
            json.dump(result, fh)
        return 0
    import matplotlib
    matplotlib.use("Agg")
    import hexera_data
    hexera_data._setup(spec["data_dir"], spec["out_dir"], result["saved"], int(spec["limits"]["pictures"]))
    try:
        exec(compile(code, "<opus>", "exec"), {"__name__": "__main__", "hexera": hexera_data, "hx": hexera_data})  # noqa: S102 - the jailed child exists to run it
        _save_open_figures(spec["out_dir"], result["saved"], int(spec["limits"]["pictures"]))
    except BaseException:  # noqa: BLE001 - the code's own error goes back to Opus to fix
        result["error"] = _own_words()
    with open(os.path.join(spec["work_dir"], "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
