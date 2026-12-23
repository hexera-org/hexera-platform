# Responsibility: Judge whether a built polyMesh types each declared boundary as the solver needs it (wall /
# symmetry / empty) - the one boundary_types gate every OpenFOAM flow engine declares (bodyfit, snappy, cfMesh, Netgen).
# Boundaries: reads constant/polyMesh/boundary only; a boundary it could not read, or no declared role it could
# compare, is not judged (engines/gates.not_judged), never published as passed.
from __future__ import annotations

import re
from pathlib import Path

#: Declared roles whose OpenFOAM patch TYPE is semantically load-bearing: a 2D case with a
#: front/back patch of type `patch` (a failed empty-retype) or a symmetry patch of type `patch`
#: SOLVES WRONG, yet has the right name and nonzero faces - name/face reconciliation alone cannot
#: catch it. Case-keyed (which roles the user declared), never engine-keyed.
ROLE_REQUIRED_FOAM_TYPE: dict[str, str] = {"empty": "empty", "symmetry": "symmetryPlane",
                                           "wall": "wall"}

#: OpenFOAM boundary entries are `<name>` on its own line, then `{` on the next. `\s*` not `\s+`:
#: cfMesh writes patch names at column 0 where snappy indents them.
_ENTRY_BODY = re.compile(r"^\s*([A-Za-z_]\w*)\s*\n\s*\{([^}]*)\}", re.M)
_TYPE = re.compile(r"\btype\s+(\w+)\s*;")

NOT_READ = "the mesh's boundary file could not be read, so no boundary type was compared"
NOTHING_COMPARED = "no declared wall, symmetry or empty boundary on this mesh to compare its type against"


def boundary_foam_types(workspace) -> dict[str, str]:
    """{patch name: OpenFOAM type} from the case's constant/polyMesh/boundary; {} when absent or unreadable."""
    b = Path(workspace) / "constant" / "polyMesh" / "boundary"
    if not b.exists():
        return {}
    out: dict[str, str] = {}
    for m in _ENTRY_BODY.finditer(b.read_text(errors="replace")):
        name, body = m.group(1), m.group(2)
        if name == "FoamFile":
            continue
        t = _TYPE.search(body)
        if t:
            out[name] = t.group(1)
    return out


def roles_of(workspace, engine: str, names, intake_patches, *, internal: bool) -> dict[str, str]:
    """{patch: role} of a built mesh: the role the card gives a patch it names, and the mesher's own for the patches
    the card names none of (declared_boundary.boundary_of) - the role its plan wrote the patch with, else what the
    patch's OpenFOAM type says. An open patch is the far field round a part; inside one it is the opening its name says."""
    from meshpipeline.contracts.patch_names import ALL_ROLES
    from meshpipeline.engines.case_contract import CaseUnreadable, read_case_boundary
    from meshpipeline.engines.declared_boundary import boundary_of
    try:
        case = read_case_boundary(workspace, engine)
    except CaseUnreadable:
        case = None
    planned = {n: r for n, r in case.patches.items() if r in ALL_ROLES} if case and case.kind == "roles" else {}
    types = boundary_foam_types(workspace)
    if types:
        # a surface file lying in the case is no patch: one is what the mesh has, or what the card names (boundary_of)
        names = [n for n in names if n in types]
    of_type = {t: r for r, t in ROLE_REQUIRED_FOAM_TYPE.items()}

    def own(i: int, name: str) -> str:
        if name in planned:
            return planned[name]
        if internal:
            return next((r for r in ("inlet", "outlet") if r in name.lower()), "wall")
        if name in types:
            return of_type.get(types[name], "farfield")
        return "wall" if i == 0 else "farfield"
    return boundary_of(intake_patches, {n: own(i, n) for i, n in enumerate(names)})


def _compared(actual: dict[str, str], intake_patches: list) -> list[tuple[str, str, str]]:
    """(name, declared role, required type) for every declared patch whose role carries a required type and whose
    name the mesh has."""
    out = []
    for p in intake_patches or []:
        role = str(p.get("type", "")).strip()
        name = str(p.get("name", "")).strip()
        want = ROLE_REQUIRED_FOAM_TYPE.get(role)
        if want and name in actual:
            out.append((name, role, want))
    return out


def reconcile_boundary_types(workspace, intake_patches: list) -> str:
    """The refusal for a declared role the mesh types wrong, else "" (also when nothing could be compared:
    `gate_boundary_types` tells those apart)."""
    actual = boundary_foam_types(workspace)
    bad: list[str] = []
    mistyped: list[dict] = []
    for name, role, want in _compared(actual, intake_patches):
        if actual[name] != want:
            bad.append(f"{name}: declared role {role!r} requires OpenFOAM type {want!r}, "
                       f"actual boundary has {actual[name]!r}")
            mistyped.append({"name": name, "declared": role, "want": want, "got": actual[name]})
    if bad:
        from meshpipeline.contracts.failure_cause import FailureCause
        from meshpipeline.engines.gates import refuse
        return refuse("[BOUNDARY_TYPE_MISMATCH] the generated polyMesh boundary contradicts the "
                      "declared contract - " + "; ".join(bad) + ". The mesh would solve wrong; "
                      "re-run the mesh (the type retype/emission step failed).",
                      FailureCause.BOUNDARY_TYPE, mistyped=mistyped)
    return ""


def gate_boundary_types(ctx) -> tuple[bool, str]:
    """The boundary_types gate (wave 7 decision 2): a pass only when at least one declared wall / symmetry / empty
    boundary was read off the mesh and compared; nothing read or nothing compared is not judged."""
    from meshpipeline.engines.gates import not_judged
    actual = boundary_foam_types(ctx.workspace)
    if not actual:
        return True, not_judged(NOT_READ)
    if not _compared(actual, ctx.intake_patches or []):
        return True, not_judged(NOTHING_COMPARED)
    reason = reconcile_boundary_types(ctx.workspace, ctx.intake_patches or [])
    return (False, reason) if reason else (True, "")


__all__ = ["NOTHING_COMPARED", "NOT_READ", "ROLE_REQUIRED_FOAM_TYPE", "boundary_foam_types", "gate_boundary_types",
           "reconcile_boundary_types", "roles_of"]
