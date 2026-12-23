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
import json
import os
import platform
import resource
import struct
import sys
import traceback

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
    for what, value in ((resource.RLIMIT_AS, lim["memory_bytes"]), (resource.RLIMIT_CPU, lim["cpu_s"]),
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


def _skin_run(spec: dict, code: str) -> None:
    """A SCRIPT ON THE TRIANGLES A MESHER READS (engineer/surface_fix): NODES (mm), TRIANGLES, PATCH and SPOT in the
    room, and PART, the part's own file; what it leaves in the first three is the surface."""
    import numpy as np
    with np.load(os.path.join(spec["data_dir"], "skin.npz"), allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    with open(os.path.join(spec["data_dir"], "spot.json"), encoding="utf-8") as fh:
        spot = json.load(fh)
    room = {"__name__": "__main__", "np": np, "NODES": z["P"], "TRIANGLES": z["T"], "PATCH": z["L"],
            "PATCHES": [str(n) for n in z["names"]], **({"FACE": z["F"]} if "F" in z else {}), "PART_TO_MM": float(spot.pop("part_to_mm", 1.0)), "SPOT": spot,
            "PART": next((os.path.join(spec["data_dir"], f) for f in os.listdir(spec["data_dir"]) if f.startswith("part.")), None), "CORES": int(spec.get("cores") or 1)}
    exec(compile(code, "<opus>", "exec"), room)  # noqa: S102 - the jailed child exists to run it
    T = np.asarray(room["TRIANGLES"], dtype=np.int64).reshape(-1, 3)
    L = np.asarray(room["PATCH"], dtype=np.int64).ravel()
    if len(L) != len(T) and len(z["names"]) == 1:
        L = np.zeros(len(T), dtype=np.int64)
    np.savez(os.path.join(spec["out_dir"], "mesh.npz"), P=np.asarray(room["NODES"], dtype=float).reshape(-1, 3), T=T, L=L)


def _mesh_run(spec: dict, code: str) -> None:
    """A MESHING SCRIPT: gmsh open on the part (millimetres), the code run over it, and the volume mesh it leaves
    written as plain arrays (engineer/gmsh_script reads them): each entity's place and size, its nodes, its elements."""
    import gmsh
    import numpy as np
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setNumber("General.NumThreads", int(spec.get("cores") or 1))
    part = os.path.join(spec["data_dir"], "part.brep")
    gmsh.model.add("part")
    gmsh.option.setString("Geometry.OCCTargetUnit", "")
    if os.path.exists(os.path.join(spec["data_dir"], "triangles.npz")):
        return _triangle_run(spec, code, gmsh, np)
    gmsh.model.occ.importShapes(part)
    gmsh.model.occ.synchronize()
    if os.path.exists(os.path.join(spec["data_dir"], "surface.npz")):
        return _spot_run(spec, code, gmsh, np, part)
    if os.path.exists(os.path.join(spec["data_dir"], "open.json")):
        return _between_run(spec, code, gmsh, np)
    # (`own`, a part's surfaces, never a shell's; a file with no solid in it IS a mid-surface, whose faces are the walls)
    dim, own = int(spec.get("dim") or 3), set(gmsh.model.getEntities()) if gmsh.model.getEntities(3) else set()
    exec(compile(code, "<opus>", "exec"), {"__name__": "__main__", "gmsh": gmsh, "np": np, "PART": part,  # noqa: S102 - the jailed child exists to run it
                                           "CORES": int(spec.get("cores") or 1)})
    if dim == 2:
        # (a shell: the surfaces the script drew, never the part's own)
        new = [e for e in gmsh.model.getEntities(2) if e not in own]
        if not all(gmsh.model.mesh.getElements(*e)[0] for e in new):
            gmsh.model.setVisibility(gmsh.model.getEntities(), 0)
            gmsh.model.setVisibility(new, 1, recursive=True)
            for name in ("MeshOnlyVisible", "MeshOnlyEmpty"):
                gmsh.option.setNumber(f"Mesh.{name}", 1)
            gmsh.model.mesh.generate(2)
        ents = [e for e in gmsh.model.getEntities() if e[0] < 2 or e in new]
        if not any(gmsh.model.mesh.getElements(*e)[0] for e in new):
            raise RuntimeError("the script drew no surface of its own, or left none meshed")
    else:
        ents = _filled(gmsh)
    _written(spec, gmsh, np, ents)


def _filled(gmsh) -> list:
    """Every entity, with a volume mesh on it: gmsh's own when the script left none."""
    if not gmsh.model.mesh.getElements(3)[0]:
        if not gmsh.model.getEntities(3):
            raise RuntimeError("the script left no solid and no volume mesh")
        gmsh.model.mesh.generate(3)
    if not gmsh.model.mesh.getElements(3)[0]:
        raise RuntimeError("the script left no volume mesh")
    return gmsh.model.getEntities()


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
    exec(compile(code, "<opus>", "exec"), {"__name__": "__main__", "gmsh": gmsh, "np": np, "NODES": P, "TRIANGLES": T,  # noqa: S102 - the jailed child exists to run it
                                           "FACE": F, "CORES": int(spec.get("cores") or 1)})
    _written(spec, gmsh, np, _filled(gmsh))


def _written(spec: dict, gmsh, np, ents: list) -> None:
    """The mesh on these entities as plain arrays."""
    place, size, start, tags, xyz, blocks, conn, at = [], [], [0], [], [], [], [], 0
    for i, (d, t) in enumerate(ents):
        nt, nx, _p = gmsh.model.mesh.getNodes(d, t)
        try:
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
    np.savez(os.path.join(spec["out_dir"], "mesh.npz"), entities=np.array(ents, dtype=np.int64),
             place=np.array(place, dtype=float), size=np.array(size, dtype=float),
             node_start=np.array(start, dtype=np.int64), node_tags=np.concatenate(tags), xyz=np.concatenate(xyz),
             blocks=np.array(blocks, dtype=np.int64), conn=np.concatenate(conn))


def _spot_run(spec: dict, code: str, gmsh, np, part: str) -> None:
    """A SCRIPT FOR ONE SPOT (engineer/spot): the part with its surface mesh on it, the spot's FACES empty and, with the
    curves only they bound (CURVES, meshed as they were), alone visible; the mesh left on those is written, in the build's own numbers."""
    with np.load(os.path.join(spec["data_dir"], "surface.npz"), allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    ents, place = [tuple(map(int, e)) for e in z["entities"]], z["place"]
    here: dict = {}
    for d, t in gmsh.model.getEntities():
        if d < 3:
            at = gmsh.model.getValue(0, t, []) if d == 0 else gmsh.model.occ.getCenterOfMass(d, t)
            here.setdefault(d, []).append((t, np.array(at)))
    # (a part written and read again may number its entities anew: each is the nearest of its kind not taken)
    to: dict = {}
    for d, rows in here.items():
        tags, P = [t for t, _p in rows], np.array([p for _t, p in rows])
        for i, (dd, t) in enumerate(ents):
            if dd == d:
                k = int(np.linalg.norm(P - place[i], axis=1).argmin())
                to[(d, t)], P[k] = tags[k], np.inf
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
    exec(compile(code, "<opus>", "exec"), {"__name__": "__main__", "gmsh": gmsh, "np": np, "PART": part,  # noqa: S102 - the jailed child exists to run it
                                           "FACES": faces, "CURVES": curves, "CORES": int(spec.get("cores") or 1)})
    if not all(any(len(x) for x in mesh.getElements(2, t)[1]) for t in faces):
        mesh.generate(2)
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
        if e[0] == 2 and not any(b[0] == i for b in blocks):
            raise RuntimeError(f"the script left F{e[1]} (here {to[e]}) with no mesh")
    own, conn = np.concatenate(tags), np.concatenate(conn)
    other = np.setdiff1d(conn, own)
    np.savez(os.path.join(spec["out_dir"], "mesh.npz"), entities=np.array(spot, dtype=np.int64),
             node_start=np.array(start, dtype=np.int64), node_tags=own, xyz=np.concatenate(pts),
             blocks=np.array(blocks, dtype=np.int64), conn=conn, other_tags=other,
             other_xyz=np.array([mesh.getNode(int(n))[0] for n in other], dtype=float).reshape(-1, 3))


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
    exec(compile(code, "<opus>", "exec"), {"__name__": "__main__", "gmsh": gmsh, "np": np, "WALLS": walls, "OPEN": opened,  # noqa: S102 - the jailed child exists to run it
                                           "PART": metal if os.path.exists(metal) else None,
                                           "CORES": int(spec.get("cores") or 1)})
    occ = gmsh.model.occ
    occ.synchronize()
    drawn = [e for e in occ.getEntities(2) if e not in own]
    if not drawn:
        raise RuntimeError("the script drew no surface of its own (gmsh.model.occ)")
    occ.remove(occ.getEntities(3))
    occ.remove([e for e in occ.getEntities(2) if e not in drawn])
    occ.synchronize()
    gmsh.write(os.path.join(spec["out_dir"], "mesh.brep"))


def _own_words() -> str:
    """The error in hand as the script's writer needs it: from the script's own line on, none of the lines that ran it."""
    kind, exc, tb = sys.exc_info()
    first = tb
    while first is not None and first.tb_frame.f_code.co_filename != "<opus>":
        first = first.tb_next
    return "".join(traceback.format_exception(kind, exc, first or tb))[-3000:]


def main(argv: list[str]) -> int:
    with open(argv[1], encoding="utf-8") as fh:
        spec = json.load(fh)
    with open(spec["code_file"], encoding="utf-8") as fh:
        code = fh.read()
    result: dict = {"saved": [], "error": None}
    try:
        result["landlock_abi"] = jail(spec)
    except Exception as exc:  # noqa: BLE001 - FAIL CLOSED: the code never runs
        sys.stderr.write(f"jail failed: {exc}\n")
        return JAIL_FAILED
    os.chdir(spec["work_dir"])
    if spec.get("mesh"):
        try:
            (_skin_run if os.path.exists(os.path.join(spec["data_dir"], "skin.npz")) else _mesh_run)(spec, code)
        except BaseException:  # noqa: BLE001 - the script's own error goes back to Opus to fix
            result["error"] = _own_words()
        with open(os.path.join(spec["work_dir"], "result.json"), "w", encoding="utf-8") as fh:
            json.dump(result, fh)
        return 0
    sys.path[:0] = [spec["lib_dir"]]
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
