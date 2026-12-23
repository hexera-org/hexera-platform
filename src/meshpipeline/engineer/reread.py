# Responsibility: THE PART READ ANOTHER WAY (the tool read_cad_again, at any time on the FEA route): the mesher's own reading
#   settings (gmsh_prep.READING), a CAD's own triangles in place of its exact faces, and how a triangle file that does not
#   close is closed. READING IS A STEP LIKE ANY OTHER (Areen, 22 Dec): when it fails nothing else is read in its place, the
#   run stops there and Opus is told (unread), and this is how it goes on.
# Owns: which file the route opens for a reading (point), the part's state while nothing has read it (unread, and the step's
#   code for contracts/fix_spot: STAGE, step, ways, own), the facts of a file told without a kernel (file_facts), and THE
#   COMMANDS FOLLOW THEIR FACES: faces, edges and parts are numbered afresh, each command's place is moved to what stands there now.
# Boundaries: a reading that fails changes nothing: the part, its scene and the commands are as before, and why is said. No
#   reading is chosen here. The CAD file itself is never changed.
# Collaborates with: engineer/session.read_cad_again, engines/fea_engineer.drive_with (the run's first reading, and a reading
#   chosen before the run), cad/triangle_solid.py (closing), engineer/part_input.py (the CAD's triangles).
from __future__ import annotations

import json
import math
import shutil
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meshpipeline.contracts.fix_spot import Way

#: the same face, edge or part: its middle this close, as a share of the part's size, and its size this alike
PLACE, SIZE = 2e-3, 2e-2
_KINDS = (("faces", "area_mm2"), ("edges", "length_mm"), ("parts", "volume_mm3"))
#: a command's words and numbers, never places
_NOT_PLACES = ("id", "op", "sources", "note", "warnings", "code", "name")
#: the readings that change which file is opened, beside gmsh_prep.READING, as they are when nobody chose
EXACT, TRIANGLES = "exact", "triangles"
OWN: dict[str, Any] = {"surface": EXACT, "close": "none", "distance_mm": None, "leave_out_open": False}
#: the step's name in a stop (contracts/fix_spot)
STAGE = "reading"
#: how a CAD read as its own triangles is described: Opus's choice, never a failure
AS_TRIANGLES = ("The CAD kernel's own triangles of this file's faces are read, as chosen, in place of its exact faces. Sizes are "
                "measured on them; fillet radii and hole diameters are approximate.")
#: the file part_input.skin_of writes them to
SKIN_FILE = "part_skin.stl"
#: this file run as a program: the staged part's own box and diagonal, and the file it writes them to (fea_engineer.staged_box)
BOX, BOX_FILE = "box", "part_box.json"
NOT_READ = ("Nothing has read this file here yet, so none of its faces, edges or parts is known and nothing can be meshed. "
            "What stopped the reading: ")


# ---------------------------------------------------------------------------------------------- the tool ----
def again(session: Any, a: dict[str, Any]) -> dict[str, Any]:
    """read_cad_again: the part read the way asked, the facts afresh, the commands moved to the new numbers."""
    from meshpipeline.engineer import gmsh_prep as PREP
    from meshpipeline.engineer.scene import Scene
    from meshpipeline.engines.registry import builds_fea_solid

    if not builds_fea_solid(session.s["engine"]):
        return {"refused": "this is for the FEA solid route on gmsh"}
    before = dict(session.s.get("reading") or {})
    every = {**PREP.READING, **OWN}
    asked = {k: a[k] for k in every if a.get(k) is not None}
    reading = {**before, **asked}
    if reading.get("close") != "wrap":
        reading.pop("distance_mm", None)
    if reading.get("close") != "fill":
        reading.pop("leave_out_open", None)
    reading = {k: v for k, v in reading.items() if v != every[k]}
    route, facts = session._route(), session._ensure_scene().facts
    if bad := _wrong(asked, reading, route, facts):
        return {"refused": bad}
    # (a surface chosen closed that stands open again - the file was read afresh, as after a change of its unit - is closed anew)
    if reading == before and not (reading.get("close") and not (facts.get("loaded") or {}).get("closed")):
        return {"refused": (f"it was read this way, and that failed: {route.not_read}" if not_read(route) else
                            "the part is read this way already") + f". What can be changed: {', '.join(every)}"}
    here = Path(session.dir)
    old = _facts_known(here, route, facts)
    held = here / "scene_held"
    shutil.rmtree(held, ignore_errors=True)
    if (here / "scene").exists():
        shutil.move(str(here / "scene"), str(held))
    session.s["reading"] = reading
    undo: list[Callable[[], None]] = []
    try:
        done = point(session._route(), here, reading, undo)
        path = read(route, here)
    except Exception as exc:  # noqa: BLE001 - the part as it was, and why
        for back in reversed(undo):
            back()
        session.s["reading"] = before
        session._route()
        shutil.rmtree(here / "scene", ignore_errors=True)
        if held.exists():
            shutil.move(str(held), str(here / "scene"))
        return {"refused": f"read this way it failed: {_said(exc)}. The part is as it was before"}
    shutil.rmtree(held, ignore_errors=True)
    if not_read(route):
        now_read(route)
        if getattr(route, "read_from", None):
            session.s["scene_from"] = dict(route.read_from)
    session.scene = Scene(path)
    session.s["controls"], lost = moved(session.s["controls"], old, session.scene.facts)
    return {"read": {**PREP.reading_of(reading), **{k: v for k, v in reading.items() if k in OWN}},
            "part": session.scene.summary(),
            **({"done_to_the_file": done, "tell_the_user": "what was done to their file, with its numbers"} if done else {}),
            "commands_moved": "every command follows its faces to the new numbers" if not lost else
            "these places have no match in the new reading; set them again: " + ", ".join(lost)}


def _wrong(asked: dict[str, Any], reading: dict[str, Any], route: Any, facts: dict[str, Any]) -> str:
    """What is wrong with a reading asked of this file ("" when it can be tried): what it cannot use is refused, never
    dropped without a word."""
    cad = as_staged(route)[0]
    if not cad:
        return "the file itself is not here yet"
    kernel = [k for k in asked if k not in OWN]
    close = reading.get("close")
    if close not in (None, "fill", "wrap"):
        return "close: fill, wrap or none"
    if close == "wrap" and not (isinstance(reading.get("distance_mm"), int | float) and reading["distance_mm"] > 0):
        return "distance_mm: how far outside the triangles the wrap lies, above 0"
    lone = [k for k, way in (("distance_mm", "wrap"), ("leave_out_open", "fill")) if asked.get(k) and close != way]
    if lone:
        return f"{lone[0]} goes with close {'wrap' if lone[0] == 'distance_mm' else 'fill'}"
    if triangles_file(cad):
        if kernel or reading.get("surface"):
            return (f"this file is triangles and has no exact faces: {', '.join([*kernel, *(['surface'] if reading.get('surface') else [])])} "
                    "does nothing on it. close is what it takes")
        loaded = facts.get("loaded") or {}
        if close and loaded.get("closed") and not loaded.get("closed_as"):
            return "the surface closes already"
        return ""
    if close:
        return "close is for a file of triangles; this one is CAD"
    if reading.get("surface") not in (None, TRIANGLES):
        return f"surface: {EXACT} or {TRIANGLES}"
    if reading.get("surface") and kernel:
        return f"with surface {TRIANGLES} the exact faces are not read, so {', '.join(kernel)} does nothing: leave it out"
    return ""


def _said(exc: Exception) -> str:
    from meshpipeline.contracts.fix_spot import ends
    return ends(str(exc) or type(exc).__name__, 900)


def _facts_known(here: Path, route: Any, facts: dict[str, Any]) -> dict[str, Any]:
    """The facts the commands' places are written in: this scene's, or - while nothing has read the part - the ones it was
    talked about with."""
    if not not_read(route):
        return facts
    try:
        return json.loads((here / "scene_before" / "scene.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return facts


# --------------------------------------------------------------------------------- the file a reading opens ----
def triangles_file(cad: str | Path) -> bool:
    from meshpipeline.engineer.gmsh_facts import SURFACE_SUFFIXES
    return Path(cad).suffix.lower() in SURFACE_SUFFIXES


def as_staged(route: Any) -> tuple[str, float, dict[str, Any]]:
    """(the file, its millimetres per unit, how it is described) as the route was given it, whatever it opens now."""
    if "as_staged" not in route.__dict__:
        route.as_staged = (str(route.cad), float(route.k), dict(route.part or {}))
    return route.as_staged


def _set(route: Any, what: tuple[str, float, dict[str, Any]]) -> None:
    route._cad, route.k, route.part = what[0], what[1], dict(what[2]) or None


def point(route: Any, here: Path, reading: dict[str, Any], undo: list[Callable[[], None]]) -> str:
    """The route opens the file this reading asks for; what was done to it, in the sentences the user is told. `undo` gets
    what puts everything back. Raises with why when the file cannot be made."""
    cad, k, part = first = as_staged(route)
    now = (str(route.cad), float(route.k), dict(route.part or {}))
    undo.append(lambda: _set(route, now))
    if triangles_file(cad):
        from meshpipeline.engines.fea_engineer import triangle_part
        rec = _closed(Path(cad), k, here, reading, undo)
        if rec is None:
            _set(route, first)
            return ""
        part = {n: v for n, v in part.items() if n not in ("closed_here", "closed_as", "sealed_cavities")}
        _set(route, (str(rec.pop("file")), k, {**part, **triangle_part(rec), **({"read_as": part["read_as"], "reading": part.get("reading", "")}
                                                                                if part.get("read_as") else {})}))
        return " ".join(rec.get("words") or [])
    _set(route, first)
    if reading.get("surface") != TRIANGLES:
        return ""
    from meshpipeline.engineer import part_input as PI
    skin = _own_triangles(cad, here / "part_in")
    _set(route, (skin, k, {**part, **{n: v for n, v in PI.PartInput(skin, PI.SKIN, k).job().items() if v},
                           "reading": AS_TRIANGLES}))
    return ""


def _own_triangles(cad: str, folder: Path) -> str:
    """The CAD's own triangles, drawn by its kernel in a process of its own as every reading is: a file it dies or hangs on
    never takes the run with it."""
    from meshpipeline.engineer.routes import base as BASE

    folder.mkdir(parents=True, exist_ok=True)
    out, log = folder / SKIN_FILE, folder / "part_skin.log"
    for old in (out, log):
        old.unlink(missing_ok=True)
    code, _s, tail = BASE.run_child("meshpipeline.engineer.reread", [TRIANGLES, cad, str(folder)], log=log)
    if code != 0 or not out.exists():
        how = ("the CAD kernel showed no sign of life and was stopped" if code == BASE.STALLED else
               f"the CAD kernel {BASE.exit_words(code)}" if code else "the CAD kernel wrote none")
        raise RuntimeError(f"its own triangles could not be made: {how}. {tail}".rstrip(". "))
    return str(out)


def _closed(cad: Path, k: float, here: Path, reading: dict[str, Any], undo: list[Callable[[], None]]) -> dict[str, Any] | None:
    """The triangle file closed as chosen, its record with the `file` to open; None when nothing was chosen in a talk."""
    from meshpipeline.cad import triangle_solid as TS

    choice = {n: reading[n] for n in ("close", "distance_mm", "leave_out_open") if reading.get(n)}
    ws = cad.parent
    if cad.name == TS.SURFACE_FILE and (ws / TS.RECORD_FILE).exists():
        # (the run: its other readers open the same staged surface, so that one is closed, the upload kept beside it)
        kept = here / "part_in" / "as_it_was"
        shutil.rmtree(kept, ignore_errors=True)
        kept.mkdir(parents=True)
        names = (TS.RECORD_FILE, TS.SURFACE_FILE, TS.SOLID_FILE, TS.UPLOADED_STL)
        for n in names:
            if (ws / n).exists():
                shutil.copyfile(ws / n, kept / n)

        def back() -> None:
            for n in names:
                (ws / n).unlink(missing_ok=True)
                if (kept / n).exists():
                    shutil.copyfile(kept / n, ws / n)
        undo.append(back)
        rec = TS.close(ws, choice)
        from meshpipeline.engines.fea_engineer import triangle_words
        triangle_words(ws, rec)
        return {**rec, "file": str(cad)}
    if not choice:
        return None
    out = here / "part_in" / "closed.stl"
    return {**TS.closed_copy(cad, out, choice, to_mm=k), "file": str(out)}


def read(route: Any, here: Path) -> Path:
    """The scene of what the route opens now, in the part's real millimetres (`part_diag_m`: its size the run measured)."""
    from meshpipeline.engines.fea_engineer import mm_factor

    path = Path(route.scene(here))
    size = float(getattr(route, "part_diag_m", 0.0) or 0.0)
    if size > 0:
        k = mm_factor(float(json.loads(path.read_text(encoding="utf-8")).get("diag_mm") or 0.0), size)
        if abs(k - 1.0) > 1e-9:
            route.k *= k
            shutil.rmtree(here / "scene", ignore_errors=True)
            path = Path(route.scene(here))
    return path


# ------------------------------------------------------------------------- the part while nothing has read it ----
def not_read(route: Any) -> bool:
    return bool(getattr(route, "not_read", ""))


def unread(route: Any, here: Path, why: str, box_mm: list[float] | None = None) -> dict[str, Any]:
    """THE READING FAILED, AND THAT IS A STOP: the run goes on to Opus with a scene that says so and nothing else (its box as
    the talk had it, when it did), and a build stops at once with the reason. Returns the stop as Opus is told it."""
    from meshpipeline.contracts import fix_spot as FX
    from meshpipeline.engineer import part_input as PI
    from meshpipeline.engineer.routes.base import BuildResult

    why = FX.ends(why, 1600)
    file = file_facts(as_staged(route)[0])
    box = {"bbox_min_m": [v / 1000.0 for v in box_mm[:3]], "bbox_max_m": [v / 1000.0 for v in box_mm[3:]]} if box_mm else None
    path = PI.facts_scene(here, box, why, file=file)
    scene = json.loads(path.read_text(encoding="utf-8"))
    scene["loaded"]["reading"] = NOT_READ + why
    path.write_text(json.dumps(scene, indent=1, default=str), encoding="utf-8")

    def build(run_dir: Path, build_id: str, controls: list[dict[str, Any]], **_kw: Any) -> Any:
        return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine=route.name, applied=[], notes=[],
                           error=f"the part is not read: {why}")

    def unforeseen(run_dir: Path, build_id: str, reason: str) -> None:
        FX.unforeseen(run_dir / "builds" / build_id, reason, stage=STAGE, file=file)
    me = sys.modules[__name__]
    route.not_read, route.build, route.unforeseen, route.fixer_of = why, build, unforeseen, lambda _stop: me
    return {"step": step({}), "reason": why, "file": file, "kept": [], **FX._ways_told(ways({}))}


def now_read(route: Any) -> None:
    for name in ("not_read", "build", "unforeseen", "fixer_of"):
        route.__dict__.pop(name, None)


def step(_raw: Any) -> str:
    return "reading the part"


def ways(_raw: Any) -> dict[str, Way]:
    """What can be done from this stop by fix_spot; every other reading is the tool read_cad_again, open here as anywhere."""
    return {"script": Way(cannot="a script is given the part as it was read, and nothing has read this one yet; "
                                 "read_cad_again reads it another way"), "repair": Way()}


def own(a: dict[str, Any], _raw: Any) -> dict[str, Any]:
    raise ValueError(f"{a.get('how')} is not made into a command here")


#: what a staged file's own text says it holds, counted without a CAD kernel (the one that failed may die on it again): the
#: lines of a BREP that open a shape, the entities of a STEP with every space taken out
_BREP = {"solids": (b"So",), "shells": (b"Sh",), "faces": (b"Fa",)}
_STEP = {"solids": (b"=MANIFOLD_SOLID_BREP(", b"=BREP_WITH_VOIDS(", b"=FACETED_BREP("), "closed_shells": (b"=CLOSED_SHELL(",),
         "open_shells": (b"=OPEN_SHELL(",), "faces": (b"=ADVANCED_FACE(", b"=FACE_SURFACE(")}


def file_facts(path: str | Path) -> dict[str, Any]:
    """What a file nobody could read says of itself: its type, its size, and what its own text counts. Never raises."""
    p = Path(path)
    out: dict[str, Any] = {"type": p.suffix.lstrip(".").lower()}
    try:
        data = p.read_bytes()
    except OSError as exc:
        return {**out, "not_opened": str(exc)}
    out["bytes"] = len(data)
    if p.suffix.lower() == ".stl":
        solid = data[:5].lower() == b"solid" and b"facet" in data[:2000]
        out["triangles"] = data.count(b"endfacet") if solid else max(0, len(data) - 84) // 50
        return out
    if p.suffix.lower() == ".brep":
        lines = [ln.strip() for ln in data.splitlines()]
        out.update({name: sum(lines.count(w) for w in what) for name, what in _BREP.items()})
    elif p.suffix.lower() in (".step", ".stp"):
        text = b"".join(data.split())
        out.update({name: sum(text.count(w) for w in what) for name, what in _STEP.items()})
    return out


# ---------------------------------------------------------------------------- the commands follow their faces ----
def _middle(row: dict[str, Any]) -> Any:
    return row.get("centre_mm") or row.get("middle_mm")


def ids(old: dict[str, Any], new: dict[str, Any]) -> dict[str, str]:
    """{the old id: the new id} for every face, edge and part that stands in both readings."""
    diag = float(old.get("diag_mm") or 1.0)
    out: dict[str, str] = {}
    for kind, size in _KINDS:
        rows = [(_middle(r), r) for r in new.get(kind) or [] if _middle(r)]
        for o in old.get(kind) or []:
            at = _middle(o)
            if not at:
                continue
            near = [(math.dist(at, m), n["id"]) for m, n in rows
                    if abs(float(n.get(size) or 0) - float(o.get(size) or 0)) <= SIZE * float(o.get(size) or 0) + 1e-9]
            if near and min(near)[0] <= PLACE * diag:
                out[str(o["id"])] = str(min(near)[1])
    return out


def _is_id(v: Any) -> bool:
    return isinstance(v, str) and v[:1] in "FEP" and v[1:].isdigit()


def moved(controls: list[dict[str, Any]], old: dict[str, Any],
          new: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """(the commands on the new numbers, the places that have no match)."""
    to, lost = ids(old, new), []

    def walk(v: Any) -> Any:
        if _is_id(v):
            if v not in to and v not in lost:
                lost.append(v)
            return to.get(v)
        if isinstance(v, list):
            return [w for w in (walk(x) for x in v) if w is not None]
        if isinstance(v, dict):
            return {k: (x if k in _NOT_PLACES else walk(x)) for k, x in v.items()}
        return v

    out = []
    for c in controls:
        got = walk(c)
        # (a command none of whose places is left would act on the whole part, or on nothing: left out)
        if any(c.get(k) and not got.get(k) for k in ("where", "faces", "parts")):
            continue
        out.append(got)
    return out, lost


if __name__ == "__main__":
    if sys.argv[1] == BOX:
        from meshpipeline.engines.fea_driver import _metre_box_here
        Path(sys.argv[3]).write_text(json.dumps(_metre_box_here(Path(sys.argv[2]))), encoding="utf-8")
    else:
        from meshpipeline.engineer import part_input
        part_input.skin_of(part_input.PartInput(sys.argv[2]), Path(sys.argv[3]))
