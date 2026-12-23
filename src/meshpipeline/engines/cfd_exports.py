# Responsibility: Write a finished flow mesh for the other solvers - the OpenFOAM case as one zip, an Ansys Fluent mesh and an EnSight case - once, where the delivered mesh is, so the user picks the file at download.
# Owns: which flow downloads exist (EXPORT_ARTIFACTS), their file names, the zone names and types a Fluent mesh gets, and the record of what was made (EXPORTS_FILE).
# Boundaries: runs on the worker while the delivery is planned (application/artifact_uploader._build_plan); it reads the delivered polyMesh and never changes it. A format that cannot be written is left out and said so - the mesh never fails over an export. How each format is laid out is engines/flow_files'.
# Collaborates with: engines/flow_files.py (the writers), engines/cfd_cell_measures.py (the mesh as read, once for every reader), application/artifact_uploader.cfd_export_plan (one download each), api/v1/simulation._artifact_label (their names).
"""THE FLOW MESH, FOR EVERY SOLVER WE CAN WRITE IT FOR.

Mesh once, export many - the FEA route's pattern (engines/fea_writers.py), for a flow mesh:

  * OpenFOAM case (.zip): the case's constant/ and system/ folders, the polyMesh as built.
  * Ansys Fluent mesh (.msh, ASCII, 11 significant digits), as OpenFOAM's foamMeshToFluent writes it. Fluent's
    mesh file is face-based like the polyMesh, so polyhedra, prism layers and every named boundary
    patch carry over as they are; a wall patch is a wall zone, a symmetry plane a symmetry zone, any
    other patch a pressure-outlet zone for the user to set. A patch name a Fluent reader cannot take
    is written with each odd character as _ (fluent_zone_name; the record lists them).
  * EnSight (.case), as OpenFOAM's foamToEnsight writes it: the cells and one part per boundary patch, in
    EnSight Gold C binary - whose coordinates are 32-bit floats (about 7 significant digits).
Everything (the bundle) carries the Fluent and EnSight files as well; the case itself is already in it.

The converted files are not yet tested in the real solver: neither has been
opened in its own program yet - only read back by independent readers - and the labels say so.

WRITTEN ONCE, FOR THE MESH DELIVERED (22 Dec). Every build used to run OpenFOAM's converters on the mesh machine before
anyone saw the mesh - three to a delivery, 38 to 90 s each - and the files of every mesh but the last were thrown away.
Ours (engines/flow_files.py) write the same bytes from the mesh as read, on every core, with no OpenFOAM, while the
delivery makes the view.
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

NOT_TESTED = "not yet tested in the real solver"
#: The downloads a flow mesh offers, in menu order: (logical key, file, label). The label's part
#: after " - " is the caveat the result screen shows as a small tag (apps/console/public/static/js/viewer/result_panel.fileLabel).
EXPORT_ARTIFACTS: tuple[tuple[str, str, str], ...] = (
    ("export_openfoam_case", "export_openfoam_case.zip", "OpenFOAM case (.zip)"),
    ("export_fluent", "export_fluent.zip", f"Ansys Fluent mesh (.msh) - {NOT_TESTED}"),
    ("export_ensight", "export_ensight.zip", "EnSight case (.case) - not yet tested in EnSight"),
)
OPENFOAM_ZIP, FLUENT_ZIP, ENSIGHT_ZIP = (f for _k, f, _l in EXPORT_ARTIFACTS)
FILES: tuple[str, ...] = tuple(f for _k, f, _l in EXPORT_ARTIFACTS)
#: The record of what was written, how big and how long it took, beside the mesh.
EXPORTS_FILE = "cfd_exports.json"
#: The downloads the user unticked (their files), beside the case: they are not made.
SKIP_FILE = "cfd_exports_skip.json"
#: the mesh's own name inside the Fluent and EnSight zips
_NAME = "mesh"
#: The engines whose finished mesh is an OpenFOAM polyMesh (VMTK's under openfoam_case/).
ENGINES = frozenset({"snappy", "cfmesh", "netgen", "vmtk", "snapgrid", "snappy_multiregion", "bodyfit"})
#: the memory the writers may hold at once, as a share of this process's
MEMORY_SHARE = 0.25


def case_root(workspace) -> Path | None:
    """The OpenFOAM case of a finished flow mesh: the workspace itself, or VMTK's openfoam_case/.
    None when there is none."""
    ws = Path(workspace)
    for root in (ws, ws / "openfoam_case"):
        if (root / "constant" / "polyMesh" / "owner").is_file() or (root / "constant" / "regionProperties").is_file():
            return root
    return None


def is_multi_region(root: Path) -> bool:
    return (Path(root) / "constant" / "regionProperties").is_file()


#: THE CONFIRMED BOUNDARIES as the builder kept them (agents/builder/workspace: the intake's patches, word for word)
#: and the plan's request with its flow-conditions sentence - both travel with every flow engine's payload
PORTS_FILE = "port_declaration.json"
REQUEST_FILE = "request.txt"
#: Fluent's boundary types and their face-section codes (Fluent's mesh file format: the code is the bc-type field of
#: each face section header, in hex; the type is the zone section's word)
FLUENT_CODES = {"interior": 2, "wall": 3, "pressure-inlet": 4, "pressure-outlet": 5, "symmetry": 7,
                "pressure-far-field": 9, "velocity-inlet": 10, "periodic": 12, "mass-flow-inlet": 20}
#: the units of the conditions' speed that are a mass flow (contracts/flow_conditions.MASS_FLOWS)
_MASS_FLOW = re.compile(r"\b(?:kg/s|kg/h|g/s)\b", re.I)


def fluent_types(workspace) -> tuple[dict[str, str], dict[str, str]]:
    """({patch name: Fluent type} for every boundary whose role the user confirmed, {patch name: why it is left as
    the converter wrote it}). From the confirmed role, never the name: an inlet with a speed (or a volume flow) is a
    velocity-inlet, one given as a mass flow a mass-flow-inlet; an outlet a pressure-outlet; a wall a wall; a
    symmetry plane a symmetry. An inlet whose flow the conditions do not state, and any other role (the far field),
    is left as foamMeshToFluent wrote it, and said.

    The flow is read from the kept intake's conditions line in request.txt (the kept 2D cfMesh route). On Opus's runs
    the build case carries no request.txt (engineer/routes/hexcore.commands_only, called by every Opus CFD route), so
    no typed words are read there and each inlet is said as having no flow on record with the mesh - Opus's speed is
    a look tool's argument (engineer/session._t_look_y_plus) and is not recorded for the export yet."""
    import json as _json

    from meshpipeline.contracts import flow_conditions as FC
    ws = Path(workspace)
    try:
        ports = _json.loads((ws / PORTS_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}, {}
    try:
        request = (ws / REQUEST_FILE).read_text(encoding="utf-8")
    except OSError:
        request = ""
    c = FC.read(request, [p for p in ports if isinstance(p, dict)]) if request else None
    no_flow = ("an inlet whose flow the conditions do not state: left as the converter wrote it" if request else
               "an inlet with no flow on record with this mesh: left as the converter wrote it")
    speed = str((c or {}).get("speed_words") or "")
    types: dict[str, str] = {}
    left: dict[str, str] = {}
    for p in ports if isinstance(ports, list) else []:
        if not isinstance(p, dict) or not p.get("name"):
            continue
        name, role = str(p["name"]), str(p.get("type") or "").lower()
        if role == "inlet":
            if c is None or c.get("velocity_ms") is None and not _MASS_FLOW.search(speed):
                left[name] = no_flow
            else:
                types[name] = "mass-flow-inlet" if _MASS_FLOW.search(speed) else "velocity-inlet"
        elif role == "outlet":
            types[name] = "pressure-outlet"
        elif role in ("wall", "ground"):
            types[name] = "wall"
        elif role == "symmetry":
            types[name] = "symmetry"
        elif role:
            left[name] = f"no Fluent type is confirmed for a {role}: left as the converter wrote it"
    return types, left


_ZONE_UNSAFE = re.compile(r"[^A-Za-z0-9_.:\-]")


def fluent_zone_name(name: str) -> str:
    """A patch name as a Fluent zone may carry it: letters, digits and _ . : - (any other character
    becomes _). foamMeshToFluent writes the patch name as it is, and a reader stops at the first
    character it does not take - a "%" in a snappy region name stopped fluent3DMeshToFoam (lab,
    2026-11-14)."""
    return _ZONE_UNSAFE.sub("_", str(name)) or "zone"


def fluent_zones(patches: list[dict], types: dict[str, str]) -> tuple[dict[str, tuple[str, str, int]], dict[str, str]]:
    """({patch name: (zone name, Fluent type, face code)} for every patch written otherwise than foamMeshToFluent does,
    {old name: new name} for each name changed). Every zone name is made safe (fluent_zone_name) and kept unique, and
    every boundary of a confirmed role (`types`, by patch name) gets its Fluent type in BOTH places the file states one -
    the zone section's word and the face section's code - so the two agree; a zone of no confirmed role keeps the
    converter's word, and its code is then made to match it (foamMeshToFluent writes "pressure-outlet" beside code 4,
    pressure-inlet)."""
    from meshpipeline.engines.flow_files import FLUENT_KIND, FLUENT_OTHER
    names = [str(p["name"]) for p in patches]
    # a name that is already safe never changes; an unsafe one takes the next free safe spelling
    taken = {n for n in names if fluent_zone_name(n) == n} | {"fluid-1", "interior-1"}
    zones: dict[str, tuple[str, str, int]] = {}
    renamed: dict[str, str] = {}
    for p, old in zip(patches, names, strict=True):
        word, code = FLUENT_KIND.get(str(p["type"]), FLUENT_OTHER)
        word = types.get(old) or word
        if types and word in FLUENT_CODES:
            code = FLUENT_CODES[word]
        base = new = fluent_zone_name(old)
        if new != old:
            n = 1
            while new in taken:
                n += 1
                new = f"{base}_{n}"
            taken.add(new)
            renamed[old] = new
        zones[old] = (new, word, code)
    return zones, renamed


def _tree(root: Path, top: str, prefix: str) -> list[tuple[Path, str]]:
    base = root / top
    if not base.is_dir():
        return []
    return [(p, f"{prefix}/{p.relative_to(root).as_posix()}")
            for p in sorted(base.rglob("*")) if p.is_file() and not p.name.endswith(".part")]


_MESH_FILES = ("points", "faces", "owner", "neighbour")


def mesh_fingerprint(workspace) -> str:
    """What identifies the delivered mesh here: when each polyMesh file was written and its size, and its boundary file's
    bytes (every region's, for a multi-region case). "" when there is no case. Cheap - no mesh file is read
    but the small boundary. (The time: points moved in place can leave every size as it was.)"""
    root = case_root(workspace)
    if root is None:
        return ""
    h = hashlib.sha256()
    for poly in sorted(p for p in root.glob("constant/**/polyMesh") if p.is_dir()):
        rel = poly.relative_to(root).as_posix()
        for name in _MESH_FILES:
            f = poly / name
            st = f.stat() if f.is_file() else None
            h.update(f"{rel}/{name}:{(st.st_size, st.st_mtime_ns) if st else -1};".encode())
        b = poly / "boundary"
        if b.is_file():
            h.update(b.read_bytes())
    return h.hexdigest()[:24]


def _record(workspace) -> dict:
    """The record of the files written from the very mesh in `workspace`; {} when there is none."""
    try:
        record = json.loads((Path(workspace) / EXPORTS_FILE).read_text())
    except (OSError, ValueError):
        return {}
    ok = isinstance(record, dict) and record.get("mesh") and record.get("mesh") == mesh_fingerprint(workspace)
    return record if ok else {}


def offered(workspace) -> list[tuple[str, str, str]]:
    """The downloads (logical key, file, label) that belong to the mesh in `workspace` NOW: the
    record must name this mesh (a later pass's files never ride with an earlier pass's mesh put back,
    engines/snappy/drivers._restore_sound_mesh) and each file must be the very one recorded, by its size."""
    ws = Path(workspace)
    files = _record(ws).get("files")
    out = []
    for key, name, label in EXPORT_ARTIFACTS:
        want = ((files if isinstance(files, dict) else {}).get(name) or {}).get("bytes")
        p = ws / name
        if isinstance(want, int) and want > 0 and p.is_file() and p.stat().st_size == want:
            out.append((key, name, label))
    return out


def clear(workspace) -> None:
    """Remove every export: another mesh's file never stands for this one."""
    ws = Path(workspace)
    for name in (*FILES, EXPORTS_FILE):
        (ws / name).unlink(missing_ok=True)
        (ws / (name + ".part")).unlink(missing_ok=True)


def ask(workspace, controls) -> list[str]:
    """Keep beside the case which downloads the plan leaves out (the `exports` command's leave_out); their labels."""
    keys = {k for c in controls or [] if c.get("op") == "exports" for k in c.get("leave_out") or []}
    rows = [(f, lab.split(" - ")[0]) for k, f, lab in EXPORT_ARTIFACTS if k in keys]
    p = Path(workspace) / SKIP_FILE
    if rows:
        p.write_text(json.dumps([f for f, _l in rows]))
    else:
        p.unlink(missing_ok=True)
    return [lab for _f, lab in rows]


def skipped(workspace) -> set[str]:
    """The download files this case leaves out; none when it says nothing."""
    try:
        got = json.loads((Path(workspace) / SKIP_FILE).read_text())
    except (OSError, ValueError):
        return set()
    return {str(f) for f in got if f in FILES} if isinstance(got, list) else set()


def need_bytes(workspace) -> int:
    """The memory writing the downloads of the mesh in `workspace` takes: that of measuring its cells
    (cfd_cell_measures.working_set: the mesh as read and what is worked out for each cell). 0 with no mesh to count."""
    from meshpipeline.engines.cfd_cell_measures import counts_of, working_set
    root = case_root(workspace)
    n = counts_of(root / "constant" / "polyMesh") if root is not None else None
    return working_set(points=n["points"], cells=n["cells"], faces=n["faces"]) if n else 0


def free_bytes() -> float:
    """The memory there is to take: what the machine or its container allows, less what is in use and cannot be given
    back (the files read and written lately are held in memory too, and make way)."""
    from meshpipeline.cad.fork_map import limits
    from meshpipeline.sandbox.liveness import memory_in_use
    got = memory_in_use()
    return float(got[1] - got[0]) if got is not None else float(limits()["free_mb"]) * 2**20


def write_exports(workspace) -> dict:
    """Write the flow downloads of the finished mesh in `workspace` (the module text). Returns the
    record also written to EXPORTS_FILE: {files: {file: {bytes, seconds}}, left_out: {file: why},
    mesh, seconds}. Never raises for a format: what cannot be written is left out."""
    from meshpipeline.engines import flow_files as FF
    from meshpipeline.engines.cfd_cell_measures import _limit_bytes, read_once, read_polymesh
    from meshpipeline.engines.polymesh_surface import read_boundary_patches
    ws, room = Path(workspace), MEMORY_SHARE * _limit_bytes()
    began = time.monotonic()
    clear(ws)
    record: dict = {"files": {}, "left_out": {}, "mesh": mesh_fingerprint(ws)}
    root = case_root(ws)
    if root is None:
        record["left_out"] = dict.fromkeys(FILES, "no OpenFOAM case beside the mesh")
        return _finish(ws, record, began)
    skip = skipped(ws)
    if skip:
        record["not_asked"] = sorted(skip)
    poly = root / "constant" / "polyMesh"

    def openfoam() -> dict:
        # THE OPENFOAM CASE: constant/ and system/ as built, under one folder
        entries = _tree(root, "constant", "openfoam_case") + _tree(root, "system", "openfoam_case")
        return {"bytes": FF.write_zip(ws / OPENFOAM_ZIP, ((name, FF.of_file(p)) for p, name in entries), room_bytes=room)}

    def mesh() -> dict:
        if is_multi_region(root):
            raise ValueError("a multi-region mesh is delivered as its OpenFOAM case only")
        need, free = need_bytes(ws), free_bytes()
        if need > free:
            raise ValueError(f"the mesh needs about {need / 2**30:.1f} GB of memory to be written, and "
                             f"{free / 2**30:.1f} GB is free")
        m = read_polymesh(poly)
        if m is None:
            raise ValueError("the polyMesh could not be read")
        return m

    def fluent() -> dict:
        m, patches = mesh(), read_boundary_patches(poly)
        types, left_as_is = fluent_types(ws)
        zones, renamed = fluent_zones(patches, types)
        got: dict = {"bytes": FF.write_zip(
            ws / FLUENT_ZIP, [(f"{_NAME}.msh", FF.fluent(m, patches, FF.true_kinds(m, room), zones=zones))], room_bytes=room)}
        written = {str(p["name"]): types[str(p["name"])] for p in patches if str(p["name"]) in types}
        for key, v in (("renamed_zones", renamed), ("zone_types", written), ("zone_types_left", left_as_is)):
            if v:
                got[key] = v
        return got

    def ensight() -> dict:
        m = mesh()
        return {"bytes": FF.write_zip(
            ws / ENSIGHT_ZIP, FF.ensight_entries(m, read_boundary_patches(poly), FF.true_kinds(m, room), name=_NAME),
            room_bytes=room)}

    with read_once():
        for name, write in ((OPENFOAM_ZIP, openfoam), (FLUENT_ZIP, fluent), (ENSIGHT_ZIP, ensight)):
            if name in skip:
                continue
            t = time.monotonic()
            try:
                record["files"][name] = {**write(), "seconds": round(time.monotonic() - t, 1)}
            except Exception as exc:  # noqa: BLE001 - an export is never a reason to lose the mesh
                said = str(exc) if isinstance(exc, ValueError) else f"{type(exc).__name__}: {exc}"
                logger.warning("cfd exports: %s was not written: %s", name, said, exc_info=not isinstance(exc, ValueError))
                (ws / name).unlink(missing_ok=True)
                record["left_out"][name] = said[:300]
    return _finish(ws, record, began)


def _finish(ws: Path, record: dict, t0: float) -> dict:
    record["seconds"] = round(time.monotonic() - t0, 1)
    try:
        (ws / EXPORTS_FILE).write_text(json.dumps(record, indent=1, sort_keys=True))
    except OSError:
        pass
    if record["files"]:
        logger.info("cfd exports: %s in %.1f s", ", ".join(sorted(record["files"])), record["seconds"])
    return record


def written(workspace) -> None:
    """The downloads of the mesh in `workspace`, written unless they are there already. Never raises: a delivery goes
    on without them."""
    try:
        if not _record(workspace):
            write_exports(workspace)
    except Exception:  # noqa: BLE001 - an export must never lose a finished mesh
        logger.warning("cfd exports: not written", exc_info=True)


@contextmanager
def beside(workspace) -> Iterator[Callable[[], None]]:
    """The downloads of the mesh in `workspace`, written while the block makes its view, both from one read of the mesh;
    what is yielded waits for them. Where there is not the memory for both, they are written when it is called."""
    from meshpipeline.engines.cfd_cell_measures import read_once
    with read_once(), ThreadPoolExecutor(1) as pool:
        if 2 * need_bytes(workspace) > free_bytes():
            yield lambda: written(workspace)
        else:
            yield pool.submit(written, workspace).result


__all__ = ["ENGINES", "ENSIGHT_ZIP", "EXPORTS_FILE", "EXPORT_ARTIFACTS", "FILES", "FLUENT_ZIP", "NOT_TESTED",
           "OPENFOAM_ZIP", "ask", "beside", "case_root", "clear", "fluent_types", "fluent_zone_name", "fluent_zones",
           "free_bytes", "is_multi_region", "mesh_fingerprint", "need_bytes", "offered", "skipped", "write_exports", "written"]
