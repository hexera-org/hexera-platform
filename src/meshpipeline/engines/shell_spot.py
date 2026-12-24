# Responsibility: A SHELL MESH THAT STOPS AT ONE SPOT IS FIXED THERE BY OPUS (Areen, 22 Dec: "when it fails on the spot,
#   Opus goes in and fixes the spot"): the mesher stops at the face it cannot mesh, or the mid-surface at the walls it
#   cannot join; what was made is kept; Opus is told the place and says what to do there; the build goes on.
# Owns: what is said of a spot, the question to Opus in the words every stop has (contracts/fix_spot), the fixes (HOWS), the hole a left-out face leaves and its fill (triangles over its edge nodes, or Opus's own script).
#   At every stop every tool of the step is told, and those of the steps before it (ways, earlier): what cannot run, with the fact.
# Boundaries: it decides no fix. With no model in this process nothing here runs and the shell is made as before. A mesh
#   made outside the spot is never touched by a fill: only elements are added, on the nodes that stand.
# Collaborates with: engines/gmsh/shell_adapter.py (faces that stop gmsh), engines/shell_run.py (the mid-surface's walls),
#   engines/shell_ai_fix.py (the model call), sandbox/picture_jail.py (a script runs locked down).
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import numpy as np

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import fix_words as FW
from meshpipeline.contracts.fix_spot import Way
from meshpipeline.engines import size_claims as BND

logger = logging.getLogger(__name__)

FILE, FOLDER = "spot.json", "spot"
#: what Opus can do at a face that stops the mesher
HOWS = ("remesh", "redraw", "merge_edges", "fill", "script", "leave_out", "join")
MESHERS = {"meshadapt": 1, "delaunay": 5, "frontal": 6}
#: how far a mesh node may stand off the CAD it is taken to lie on, of the element edges at that node; how well a mesh
#: made at a spot covers its face, of the face's area
ON_CAD, AREA = 0.1, 0.1
#: a job in a process of its own is stopped when it has said nothing for this long (each face, edge or batch of points
#: it is done with is a word), never for the time it takes
QUIET_S = 120.0
#: how closely the pictures follow the shape: of the whole surface's size, and of the spot's own face
PICTURE_ALL, PICTURE_FACE = 1e-3, 5e-3
#: the longest hole edge filled with triangles over its own nodes alone (the work grows with its cube)
FILL_NODES = 160
#: a build in whose folder nothing changes is taken for stuck and stopped (engineer/routes/base.run_watched): while Opus is
#: being asked this file there is written again this often. Not how long an answer may take: that has no limit here (the
#: model route ends a call whose line is dead)
ASKING, HOLD_BEAT_S = "asking.txt", 10.0
#: a model that cannot be reached for the moment is asked again, after this long at first and at most
AGAIN_S, AGAIN_MOST_S = 5.0, 60.0
GAVE_UP = "Opus could not mesh this spot"

#: tests and labs put their own answerer here: (the spot, what was tried there, pictures) -> the answer
ANSWER: list[Callable[[dict, list[dict], list[bytes]], dict | None] | None] = [None]
#: the run's own spots: where they are written, every try so far, the names of their places, and the whole shell mesh
#: where Opus made it itself (engines/shell_whole)
#: ... what is still open between its walls (cad/shell_connect.gaps), with why where that could not be read, and whether the
#: file draws the sheet itself (no metal, so no walls to read)
STATE: dict[str, Any] = {"out": None, "tries": [], "waited_s": 0.0, "places": [], "mm": 1.0, "mesh": None, "gaps": [], "gaps_why": "",
                         "names": {}, "drawn": False}
#: the commands of the build this sheet belongs to (engineer/routes/sheet_fea), told at every stop
SET: list[dict[str, Any]] = []
#: the part's whole chat as text (engineer/talked), told at every stop: the user's words are not all on the card
CHAT: list[str] = [""]
#: whether this build has solid parts, or thick regions kept solid, beside the thin ones (engineer/routes/sheet_fea)
SOLIDS: list[bool] = [False]
#: whether Opus has a hand in this build before its first step: an earlier build of the run, its own script, or its way of
#: reading the walls (engineer/routes/sheet_fea). Such a mesh is never made again by code
TOUCHED: list[bool] = [False]
#: the cores a script may use (the machine's own, engineer/routes/sheet_fea)
CORES: list[int] = [1]
#: how far an element's middle may stand off its face, as a share of its own edge (a flat element on a curved face)
OFF_FACE = 0.1
#: how a tool of an earlier step is carried out from a face that stopped the mesher (engines/shell_run puts it here while
#: it holds the part): (Opus's fix, the stop as that step reads it) -> what the mesh is then made of, or why nothing came
BACK: list[Callable[[dict, dict], dict | str] | None] = [None]


#: set in a process that makes a mesh beside the run's own (shell_adapter._Beside): it asks nothing, it stops
BESIDE = [False]


class Aside(RuntimeError):
    """A mesh made beside the run's own stopped at a place: the run makes that mesh itself, and asks there."""


class GivenUp(ValueError):
    """Opus has nothing more to try at a spot: the shell mesh ends, with the place and why."""


class _Down(RuntimeError):
    """The model could not be asked; `lasting`: asking again would end the same way (a refused key, a refused request)."""

    def __init__(self, why: str, lasting: bool):
        super().__init__(why)
        self.lasting = lasting


class Rejoin(RuntimeError):
    """Opus went back to a step before the mesh: the walls are read or joined otherwise (`how`: extract_file's own words),
    or the mid-surface or its mesh is another already (`how`: its "record", and the "mesh" its script made)."""

    def __init__(self, how: dict[str, Any]):
        super().__init__("a step before the mesh is done otherwise: " + ", ".join(sorted(how)))
        self.how = how


def begin(out: Path | str | None) -> None:
    """One shell run's spots start empty (None: no run, and Opus is not asked)."""
    STATE.update(out=None if out is None else str(out), tries=[], waited_s=0.0, places=[], mm=1.0, mesh=None, gaps=[], gaps_why="",
                 names={}, drawn=False)
    BACK[0] = None


def on() -> bool:
    """Whether Opus can be asked from this process (else every step is as before this)."""
    if STATE["out"] is None:
        return False
    if ANSWER[0] is not None:
        return True
    from meshpipeline.engines import shell_ai_fix as SAF
    return SAF.ready()


# ------------------------------------------------------------------------------------------------- asking
SYSTEM = """You are the meshing engineer of a mid-surface shell mesh. The mesher stopped at ONE spot. Everything made so \
far is kept. You are given the stop (the step, the reason, the places, what was tried, every tool of this step and, in \
earlier_steps, of the steps before it) and pictures. Say to yourself why it fails there and answer with fix_spot; which tool \
is right is yours to judge. The mesh then goes on, and if it stops here again you are asked again. Never repeat a try that failed: change the kind of fix, not only its number."""

#: contracts/fix_spot's names for this step's own fixes
OWN = {"size": "remesh", "again": "remesh", "redraw": "redraw", "merge": "merge_edges", "close": "fill", "script": "script",
       "leave_out": "leave_out", "walls": "join", "one_by_one": "one_by_one"}


#: the steps of a shell in their order; a mesh that failed with no face to name ("mesh") comes where its faces do
STAGES = ("mid-surface", "gaps", "faces")


def step(spot: dict[str, Any]) -> str:
    return {"solid parts": "meshing the parts kept solid beside the thin ones",
            "mid-surface": "joining the walls into the mid-surface",
            "gaps": "walls of the mid-surface that should meet",
            "mesh": "meshing the mid-surface"}.get(spot["stage"], "meshing one face of the mid-surface")


def earlier(spot: dict[str, Any]) -> dict[str, tuple[Any, dict[str, Any]]]:
    """The steps before the one that stopped, whose tools serve there too: {name: (this code, the stop as it reads it)}."""
    if spot.get("later") or spot["stage"] == "solid parts":
        return {}
    was = {k: spot[k] for k in ("why", "faces", "cad_faces", "parts", "at_mm", "mm_per_unit") if k in spot}
    before = STAGES[:STAGES.index(spot["stage"] if spot["stage"] in STAGES else "faces")]
    out = [{**was, "stage": s, "later": True, **({"gaps": STATE["gaps"]} if s == "gaps" else {})} for s in before]
    return {step(s): (sys.modules[__name__], s) for s in out}


def ways(spot: dict[str, Any]) -> dict[str, Way]:
    """EVERY tool of the step that stopped, by contracts/fix_spot's names: those that can run there first, then those that
    cannot, with the plain fact. `later`: read from a stop of a later step, whose own end (give_up) it is not."""
    out = {"mid-surface": _walls_ways, "gaps": _gaps_ways, "mesh": _mesh_ways, "solid parts": _solid_ways}.get(spot["stage"], _face_ways)(spot)
    if not spot.get("later"):
        out = {**{k: w for k, w in _to_come(spot).items() if k not in out}, **out}
    out = dict(sorted(out.items(), key=lambda kw: bool(kw[1].cannot)))
    return out if spot.get("later") else {
        **out, "give_up": Way("nothing here can work: say in why what stops this part and where")}


#: Opus's own mesh of the whole mid-surface, as it stands or as the file draws it
WHOLE = Way("it meshes the mid-surface itself: gmsh is open on it as it stands (mm), np is numpy. Mend or draw again what stops the "
            "mesher, set the sizes, and mesh it with generate(2). Each piece takes the thickness of the "
            "wall it lies on", needs=("code",))


def _told_as(ways: dict[str, Way], cannot: str) -> dict[str, Way]:
    return {k: Way(w.says, by=w.by, needs=w.needs, takes=w.takes, more=w.more, cannot=cannot) for k, w in ways.items()}


def _to_come(spot: dict[str, Any]) -> dict[str, Way]:
    """The tools of the steps after the one that stopped, each with what is not there yet for it."""
    at, out = spot["stage"], {}
    if at == "solid parts":
        return out
    if SOLIDS[0]:
        out.update(_told_as(_solid_own(), "it is done to the solid parts, and those are meshed once the thin ones are: a thin one stopped"))
    if at in ("mid-surface", "gaps"):
        none = "there is no mid-surface yet" if at == "mid-surface" else "no face of the mid-surface is meshed yet"
        out.update(_told_as(_face_ways(spot), f"{none}: it is done to a face of it that the mesher stops on"))
    return out


def _solid_own(spot: dict[str, Any] | None = None) -> dict[str, Way]:
    """What is done to the solid parts beside thin ones."""
    return {"size": Way("the solid parts at a size of their own; the thin ones are made already and stay", needs=("size_mm",)),
            "script": Way("the solid parts by it: gmsh is open on them alone (mm), empty, CORES the cores you have, np is numpy; "
                          "leave a linear volume mesh of every one (it is made quadratic and tied to the thin ones after)",
                          needs=("code",)),
            "one_by_one": Way("the solid parts' faces meshed one at a time, by the same mesher at the same sizes",
                              cannot="they are meshed one at a time already" if (spot or {}).get("faces_meshed_at_once") == 1 else ""),
            "as_sheet": Way("these parts made as thin sheet with the rest: no solid is left of them. The card has them solid, so say "
                            "why in why")}


def _solid_ways(spot: dict[str, Any]) -> dict[str, Way]:
    """The solid parts of a mix: the thin ones are meshed by then, so what is done to a sheet is told with that."""
    mine, sheet = _solid_own(spot), {**_walls_ways(spot), **_gaps_ways(spot), **_face_ways(spot)}
    return {**mine, **_told_as({k: w for k, w in sheet.items() if k not in mine},
                               "it is done to a sheet, and the thin parts are meshed already: the solid ones stopped")}


def _walls_ways(spot: dict[str, Any]) -> dict[str, Way]:
    drawn = "the file draws this surface itself: there is no metal to read its walls from" if STATE["drawn"] or spot.get("drawn") else ""
    return {"walls": Way(
                "the walls read or joined otherwise, for a face that should not exist (a false wall, a sliver of the join). It "
                "makes the mid-surface again, which can take minutes. more takes plates false (short plates read as thick "
                "metal), slivers false (the slivers the join drops are kept), and / or walls_out, pairs of CAD faces that are "
                "not a wall", needs=("more",), more=("plates", "slivers", "walls_out"), cannot=drawn),
            "script": WHOLE if drawn else Way(
                "it makes the mid-surface itself and meshes it: gmsh is open on the part (mm), np is numpy. Draw one surface for each "
                "wall, halfway through its metal, joined where walls meet (occ.fragment), and mesh them; the part's own faces and volumes are not "
                "taken, though generate(2) meshes them too unless they are hidden (setVisibility, Mesh.MeshOnlyVisible). Each wall's thickness is measured in the metal "
                "at your elements", needs=("code",))}


def _gaps_ways(spot: dict[str, Any]) -> dict[str, Way]:
    none = "" if spot.get("gaps") or not spot.get("later") else (
        f"where its walls end in the open could not be read ({STATE['gaps_why']}); walls makes the mid-surface again" if STATE["gaps_why"]
        else "no wall of this mid-surface ends in the open with metal past it, so there is no gap to close")
    return {"script": Way(
                "it draws what is missing between the walls, with gmsh.model.occ: gmsh is open on the mid-surface as it stands (mm), "
                "np is numpy, WALLS (a wall's name: its surfaces) and OPEN (a wall's name: its open edges, as curves) name it, PART "
                "is the part's own BREP file. Draw only the surfaces that are missing, each up to the edges it closes, no mesh; the "
                "walls stay as they are. They are sewn in and the mesh goes on. You are asked again for what is still open", needs=("code",), cannot=none),
            "leave_out": Way("the edge is where the metal ends, or closing it would add metal that is not there",
                             cannot=none or ("they are open now: the mesh was made with them so" if spot.get("later") else ""))}


def _mesh_ways(spot: dict[str, Any]) -> dict[str, Way]:
    """The mesher failed and named no face: the tools for one face are told with that."""
    return {**{k: Way(w.says, by=w.by, needs=w.needs, takes=w.takes, more=w.more,
                      cannot="the mesher did not say which face stopped it, and this is done to one face")
               for k, w in _face_ways(spot).items()},
            "script": WHOLE}


def _face_ways(spot: dict[str, Any]) -> dict[str, Way]:
    alone = bool(spot.get("only_face"))
    back = ". The rest is meshed: it is meshed again with this face back in it" if spot.get("rest_is_meshed") else ""
    return {"size": Way("this face at its own size" + back, needs=("size_mm",)),
            "again": Way("this face, by another of gmsh's 2D meshers" + back, by=tuple(sorted(MESHERS)),
                         needs=("by",), takes=("size_mm",)),
            "redraw": Way("the same shape redrawn as one smooth surface (a face whose surface closes on itself or has a seam)" + back),
            "merge": Way("the edges shorter than size_mm are taken as one with those beside them" + back, needs=("size_mm",)),
            "close": Way("triangles over its own edges, divided at size_mm: this face is the whole surface, nothing stands round "
                         "it", needs=("size_mm",)) if alone else
                     Way("the face is left out while the rest is meshed, then its hole is closed with triangles over the nodes "
                         "round it, no new nodes (slivers, and faces smaller than about two elements)"),
            "script": Way("this face, edges and all: gmsh is open on it (mm); FACES and CURVES are empty, np is numpy; "
                          "generate(2) meshes them", needs=("code",)) if alone else
                      Way("this face alone, left out and then meshed by it: gmsh is open on it (mm); the edges it shares carry "
                          "the neighbours' nodes, which stay; FACES and CURVES (edges only it has) are empty, np is numpy; "
                          "generate(2) meshes only those", needs=("code",)),
            "leave_out": Way(cannot="this face is the whole surface: without it there is no shell" if alone else "")}


def own(a: dict[str, Any], spot: dict[str, Any]) -> dict[str, Any]:
    """Opus's answer as this step's own fix; `stage`: the earlier step it goes back to, where it names one."""
    how, more = str(a["how"]), dict(a.get("more") or {})
    out = {"how": OWN.get(how, how), "why": a.get("why"), **{k: v for k, v in FW.of(a).items() if k != "why"}}
    if how in ("size", "again", "merge", "close"):
        out.update({k: v for k, v in (("size_mm", a.get("size_mm")), ("mesher", a.get("by"))) if v})
    if how == "script":
        out["code"] = a["code"]
    if how == "walls":
        out.update({k: more[k] for k in ("plates", "slivers", "walls_out") if more.get(k) is not None})
    there = FX.chosen(a, sys.modules[__name__], spot)[1]
    return {**out, "stage": there["stage"]} if there.get("later") else out


def go_back(a: dict[str, Any], spot: dict[str, Any]) -> str:
    """A tool of an earlier step (own's `stage`), chosen where a face stopped the mesher: Rejoin when the mesh is to be made
    again, else why nothing came of it, for the next question."""
    if a["how"] == "join":
        raise Rejoin({k: a[k] for k in ("plates", "slivers", "walls_out") if a.get(k) is not None})
    if BACK[0] is None:
        return "there is no part with this mesh to go back to"
    got = BACK[0](a, next(raw for _code, raw in earlier(spot).values() if raw["stage"] == a["stage"]))
    if isinstance(got, str):
        STATE["tries"][-1]["changed"] = False
        return got
    raise Rejoin(got)


def _pictures(spot: dict[str, Any], brep: Path | None) -> tuple[list[bytes], str]:
    """(the spot's face on the part, and close up; why there is none), made in a process of its own: gmsh's quad mesher
    cannot be forked from one that drew."""
    if brep is None or not brep.exists():
        return [], "there is no surface to draw yet"
    with tempfile.TemporaryDirectory(prefix="shell_spot_") as d:
        spec = {"brep": str(brep), "centre": spot["at_mm"][0] if spot.get("at_mm") else None,
                "area": spot.get("area_mm2"), "mm": spot.get("mm_per_unit") or 1.0, "out": d}
        ok, why = _apart("picture", spec, Path(d))
        pics = [p.read_bytes() for p in sorted(Path(d).glob("*.png"))]
        return pics, "" if ok else (why or "the drawing stopped")


def _before(spot: dict[str, Any]) -> dict[str, dict[str, Way]]:
    return {n: code.ways(raw) for n, (code, raw) in FX.steps_before(sys.modules[__name__], spot).items()}


def _messages(spot: dict[str, Any], tried: list[dict[str, Any]], pics: list[bytes]) -> list[dict[str, Any]]:
    from meshpipeline.engines.shell_ai_fix import image
    text = "THE BUILD'S COMMANDS, as the card gives them\n" + json.dumps(SET, default=float) + "\n\n" if SET else ""
    text += "THE STOP\n" + json.dumps(FX.told(spot, step(spot), ways(spot), tried, _before(spot)), indent=1, sort_keys=True, default=float)
    if CHAT[0]:
        text += "\n\n" + CHAT[0]
    if pics:
        text += "\n\nPictures: the face in red on the part, then close up with its edges."
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": [{"type": "text", "text": text}, *[image(p) for p in pics]]}]


def _asked(spot: dict[str, Any], tried: list[dict[str, Any]], pics: list[bytes]) -> dict[str, Any] | None:
    if ANSWER[0] is not None:
        return ANSWER[0](spot, tried, pics)
    from meshpipeline.engines import shell_ai_fix as SAF
    hand = SAF.read(Path(str(STATE["out"])).parent) if STATE["out"] else {}
    r = asyncio.run(_call(SAF.asker(), _messages(spot, tried, pics), hand))
    marker = str(getattr(r, "failure_marker", "") or "")
    if marker and "empty_response" not in marker:
        # (a limit or a balance used up and a refused key pass too: only a request that is itself at fault is not asked again)
        from meshpipeline.engineer import reach
        raise _Down(marker, lasting=not reach.away(r) if getattr(r, "provider", None) is not None else "non_transient" in marker)
    return SAF.answer(r, FX.OP)[0]


async def _call(call, messages, hand):
    # (as long as it answers: a script takes as long to write as it takes)
    return await call(messages=messages, tools=[FX.TOOL], job_id=str(hand.get("job_id") or ""),
                      user_id=str(hand.get("owner") or ""))


@contextlib.contextmanager
def _held_open(folder: Path | None):
    """The build is seen to be waiting for as long as Opus is being asked, not stuck (ASKING)."""
    if folder is None:
        yield
        return
    done = threading.Event()

    def beat() -> None:
        t0 = time.monotonic()
        while True:
            with contextlib.suppress(OSError):      # (a full disk for a moment: written the next time)
                (folder / ASKING).write_text(f"Opus is being asked about this stop, for {time.monotonic() - t0:.0f} s now\n")
            if done.wait(HOLD_BEAT_S):
                return

    t = threading.Thread(target=beat, name="shell-spot-hold", daemon=True)
    t.start()
    try:
        yield
    finally:
        done.set()
        t.join()


def wrong(a: dict[str, Any] | None, spot: dict[str, Any]) -> str:
    """What is wrong with an answer, "" when it can be carried out here."""
    if a is None:
        return "how: one of " + ", ".join(n for n, w in ways(spot).items() if not w.cannot)
    _code, spot, bad = FX.chosen(a, sys.modules[__name__], spot)
    if bad:
        return bad
    if why := FX.wrong(a, ways(spot)):
        return why
    more = a.get("more") or {}
    if a["how"] == "script":
        from meshpipeline.sandbox import picture_jail as JAIL
        ok, no = JAIL.available()
        if not ok:
            return f"this machine cannot lock a script down, so none runs here ({no})"
    if a["how"] == "walls" and not (more.get("plates") is False or more.get("slivers") is False or more.get("walls_out")):
        return "walls: more needs plates false, slivers false, or walls_out"
    if a["how"] == "again" and a.get("by") == spot.get("stopped_by") and not a.get("size_mm"):
        return f"again: {a['by']} is the mesher that stopped on this face, so it would stop again: name another, or give a size"
    if a["how"] == "merge":
        short = (spot.get("edges") or {}).get("shortest_mm") or []
        if short and float(a["size_mm"]) <= float(short[0]):
            return (f"merge: no edge of this face is under {float(a['size_mm']):g} mm (its shortest is {float(short[0]):g} mm), "
                    "so nothing would be merged")
    return FX.lost(a, own(a, spot))


def ask(spot: dict[str, Any], brep: Path | None = None) -> dict[str, Any]:
    """Opus's fix at `spot` ({"stage", "why", "faces", "parts", "at_mm", ...}), written down with every try there.
    An answer that cannot be carried out, or that failed here before, is told back and Opus is asked again for as long as
    what it says is new. GivenUp when it says it has nothing more, or gives again an answer it was already told is no
    use, or cannot be asked at all."""
    if BESIDE[0]:
        raise Aside(str(spot.get("why") or "a place to settle"))
    t0 = time.monotonic()
    tried = [t for t in STATE["tries"] if t["spot"] == spot["key"]]
    if tried:
        tried[-1].setdefault("came_back", spot["why"])
    folder = Path(str(STATE["out"])) / FOLDER if STATE["out"] else None
    if folder is not None:
        folder.mkdir(parents=True, exist_ok=True)
        if brep is not None and brep.exists() and spot["stage"] == "faces" and not (folder / "surface.brep").exists():
            (folder / "surface.brep").write_bytes(brep.read_bytes())
    shown = {k: v for k, v in spot.items() if k != "key"}
    if STATE["names"]:
        shown["parts_in_the_model"] = STATE["names"]      # (the sheets alone are counted here, solid parts stand beside them)
    if STATE["gaps"] and spot["stage"] in ("faces", "mesh"):
        shown["gaps_left_open"] = STATE["gaps"]
    told = [{"fix": {k: v for k, v in t["asked"].items() if k != "code"}, "then": t.get("came_back")} for t in tried]
    # (an earlier step done another way since makes another mid-surface: what failed on the one before may work on it)
    back = [t["how"] == "join" or bool(t.get("stage")) for t in STATE["tries"]]
    last = max((i for i, t in enumerate(STATE["tries"]) if back[i] and t.get("changed", True)), default=-1)
    here = [t for i, t in enumerate(STATE["tries"]) if t in tried and (i > last or back[i]) and t.get("judged", True)]
    why, a = "", None
    refused: list[dict[str, Any] | None] = []
    words: dict[str, Any] = {}
    pause = AGAIN_S
    with _held_open(folder):
        pics, unseen = _pictures(spot, brep)
        if unseen:
            shown["pictures"] = f"{len(pics) or 'none'} of the two could be drawn: {unseen}"
        while True:
            try:
                a = _asked({**shown, **({"your_last_answer": why} if why else {})}, told, pics)
            except _Down as exc:
                logger.warning("shell spot: Opus could not be asked (%s)%s", exc, "" if exc.lasting else "; asked again")
                if not exc.lasting:
                    time.sleep(pause)
                    pause = min(2.0 * pause, AGAIN_MOST_S)
                    continue
                a, why = None, f"Opus could not be asked ({exc})"
                break
            except Exception as exc:  # noqa: BLE001 - no way to ask from here: the spot ends, said
                logger.warning("shell spot: Opus could not be asked (%s: %s)", type(exc).__name__, str(exc)[:200])
                a, why = None, f"Opus could not be asked ({type(exc).__name__})"
                break
            pause = AGAIN_S
            if a is not None and a.get("step") == step(spot):
                a = {k: v for k, v in a.items() if k != "step"}
            why = wrong(a, spot)
            if not why and a is not None and any(FX.same_try(a, t["asked"]) for t in here):
                why = "that was tried here already and failed"
            if not why and a is not None and a["how"] != "give_up" and (
                    why := FW.ask_once(words, FW.of(a), lambda text: BND.build_ids(text) + BND.place_ids(text))):
                continue            # (a fix that can be carried out: only its words to the user are asked for, and once)
            if not why or any(a is x or a and x and FX.same_try(a, x) for x in refused):
                break
            refused.append(a)
    STATE["waited_s"] += time.monotonic() - t0
    if why or a is None or a["how"] == "give_up":
        said = why or str((a or {}).get("why") or "")
        _write(folder, shown, told, {"how": "give_up", "why": said})
        raise GivenUp(f"{GAVE_UP}: {spot['why']} ({', '.join(spot['faces'] or spot['cad_faces']) or 'no face named'}"
                      f"{', near ' + str(tuple(spot['at_mm'][0])) + ' mm' if spot.get('at_mm') else ''}). {said}")
    fix = own(a, spot)
    STATE["tries"].append({"spot": spot["key"], "asked": FX.answer(a), **fix})
    _write(folder, shown, told, fix)
    logger.info("shell spot: %s at %s: %s", a["how"], ", ".join(spot["faces"] or spot["cad_faces"]), a.get("why"))
    return {k: v for k, v in fix.items() if k not in ("spot", "asked", "came_back")}


def _write(folder: Path | None, shown: dict, told: list[dict], a: dict) -> None:
    if folder is None:
        return
    p = folder / FILE
    try:
        rows = json.loads(p.read_text())
    except (OSError, ValueError):
        rows = []
    rows.append({**shown, "tries_before": len(told), "fix": a})
    p.write_text(json.dumps(rows, indent=1, sort_keys=True, default=float))


def walls_spot(at: dict[str, Any]) -> dict[str, Any]:
    """The spot of a mid-surface that stopped (cad/midsurface's record["stopped_at"])."""
    return {**at, "key": "walls:" + json.dumps([at.get("parts"), at.get("walls")])}


def solid_spot(parts: list[str], why: str, at_once: int = 0) -> dict[str, Any]:
    """The spot of a mix whose solid parts could not be meshed: the thin ones' mesh is made and kept."""
    return {"stage": "solid parts", "why": why, "faces": [], "cad_faces": [], "walls": [], "parts": list(parts), "at_mm": [],
            "kept": ["the thin parts' mesh"], "key": "solid:" + ",".join(parts), **({"faces_meshed_at_once": at_once} if at_once else {})}


def gaps_spot(gaps: list[dict], mm_per_unit: float, joins: list[str] | None = None) -> dict[str, Any]:
    """The spot of a mid-surface whose walls do not all meet (cad/shell_connect.gaps): one for the whole surface, so each
    answer is told with what the ones before it closed. `joins`: what the joins of its walls said of themselves."""
    n = sum(int(g["edges"]) for g in gaps)
    return {"stage": "gaps", "why": f"{n} edge(s) end in the open with metal past them: walls that should meet do not",
            "gaps": gaps, "faces": sorted({g["wall"] for g in gaps}), "cad_faces": [], "walls": [],
            "parts": sorted({g["body"] for g in gaps}), "at_mm": [p for g in gaps for p in g["at_mm"]],
            "places": [{"at_mm": p, "faces": [g["wall"]], "parts": [g["body"]]} for g in gaps for p in g["at_mm"]],
            "mm_per_unit": float(mm_per_unit), "key": "gaps",
            **({"joins": joins} if joins else {})}


def came_back(why: str) -> None:
    """What the last answer led to, for the next question at its spot and the run's record."""
    if STATE["tries"]:
        STATE["tries"][-1]["came_back"] = why


def unchanged() -> None:
    """The last answer reads the walls as they were just read: nothing was made again for it."""
    if STATE["tries"]:
        STATE["tries"][-1].update(came_back="the walls were just read that way: nothing changed", changed=False)


def joined(how: dict[str, Any], a: dict[str, Any]) -> dict[str, Any]:
    """extract_file's words after Opus's answer `a`, on top of what it asked for before (`how`)."""
    new = {**how, **{k: False for k in ("plates", "slivers") if a.get(k) is False}}
    if a.get("walls_out"):
        new["walls_out"] = [*how.get("walls_out", []), *(list(map(str, w)) for w in a["walls_out"])]
    return new


def place_for(name: str) -> Path:
    """A folder of its own for one spot's files, in the run's."""
    base = Path(str(STATE["out"])) / FOLDER
    base.mkdir(parents=True, exist_ok=True)
    return Path(tempfile.mkdtemp(prefix=f"{name}_", dir=base))


def measured(mesh) -> None:
    """What every fix at a face really came to, on its row: the finished shell's elements on that very face beside the rest
    of the shell, mm (without the surface it stopped on: those in a circle of the face's own area)."""
    from meshpipeline.engines.shell_mesh import conn_of
    conn = conn_of(mesh)
    if not conn:
        return
    mid = np.array([mesh.xyz[e].mean(axis=0) for e in conn])
    edge = np.array([np.linalg.norm(mesh.xyz[e] - mesh.xyz[[*e[1:], e[0]]], axis=1).mean() for e in conn])
    brep, mm = Path(str(STATE["out"])) / FOLDER / "surface.brep", float(STATE["mm"])
    for name, _wall, (at, area) in STATE["places"]:
        on = (on_face(brep, np.asarray(at, dtype=float) / mm, area / mm ** 2, mid, OFF_FACE * edge, mm)
              if STATE["out"] and brep.exists() else np.linalg.norm(mid - at, axis=1) <= np.sqrt(area / np.pi))
        got = {"elements_there": int(on.sum()), **({"edge_mm_there": [float(f"{v:.4g}") for v in np.quantile(edge[on], (0.0, 0.5, 1.0))]}
                                                   if on.any() else {}),
               **({"edge_mm_elsewhere": float(f"{np.median(edge[~on]):.4g}")} if (~on).any() else {})}
        for t in STATE["tries"]:
            if t["spot"] == name:
                t["measured"] = got


def fixes() -> list[dict[str, Any]]:
    """Every fix made in this run, in order, for the run's record."""
    return [{k: v for k, v in t.items() if k not in ("spot", "code", "asked", "fault")} for t in STATE["tries"]]


# ------------------------------------------------------------------------------------------------- a face that stops gmsh
def reading(record: dict) -> dict[str, Any]:
    """What the reading of the walls did that a mesh can stop on, and that the walls way undoes."""
    from meshpipeline.cad import midsurface as ms
    short = sorted(ms._plate_bodies(record))
    dropped = ms.sliver_notes(record)
    return {**({"short_plates_read_as_walls_in": short} if short else {}), **({"slivers_dropped": dropped} if dropped else {})}


def face_spot(record: dict, *, centre, area: float, mid: str, why: str, mm: float) -> dict[str, Any]:
    """The spot of one mid-surface face: its wall, its CAD faces, where it stands, how big it is."""
    m = next((x for x in record.get("mids") or [] if x.get("id") == mid), {})
    at = [float(f"{float(v) * mm:.7g}") for v in centre]
    said = next((r.get("join_said") for r in record.get("sewn") or [] if r.get("body") == m.get("body")), None)
    STATE["mm"] = float(mm)
    return {"stage": "faces", "why": why, "faces": [mid] if mid else [], "cad_faces": list(m.get("faces") or []),
            "parts": [str(m["body"])] if m.get("body") else [], "at_mm": [at], "mm_per_unit": float(mm),
            "area_mm2": float(f"{float(area) * mm * mm:.7g}"), "wall_mm": m.get("thickness_mm"), "kind": m.get("kind"),
            "whole_wall_area_mm2": m.get("area_mm2"), "neighbours_kept": True, **({"joins": said} if said else {}), **reading(record),
            "key": _place(mid, at, float(area) * mm * mm)}


def _place(mid: str, at: list[float], area: float) -> str:
    """The name of a face's spot in this run: the one it had before where it is the same face, as the mesher tells one
    face from another (by its own size, so on a part of any size)."""
    from meshpipeline.engines.gmsh.shell_adapter import _same_face
    now = (np.asarray(at, dtype=float), float(area))
    for name, wall, was in STATE["places"]:
        if wall == mid and _same_face(now, was, loose=True):
            return name
    name = f"{mid}@{len(STATE['places']) + 1}"
    STATE["places"].append((name, mid, now))
    return name


# ------------------------------------------------------------------------------------------------- the hole, filled
def _off(near: np.ndarray, xyz: np.ndarray) -> np.ndarray:
    """How far points stand off a face's own edges: `near`, points along them with how far apart they are."""
    from scipy.spatial import cKDTree
    d, i = cKDTree(near[:, :3]).query(xyz)
    return np.maximum(0.0, d - (near[i, 3] if near.shape[1] > 3 else 0.0))


def _reach(ids: np.ndarray, pairs: np.ndarray, length: np.ndarray) -> np.ndarray:
    """At each of the nodes `ids`, the longest of the edges `pairs` that meet there."""
    order = np.argsort(ids)
    out = np.zeros(len(ids))
    for c in range(pairs.shape[1]):
        np.maximum.at(out, order[np.searchsorted(ids, pairs[:, c], sorter=order)], length)
    return out


def rim_of(mesh, near: np.ndarray) -> list[list[int]]:
    """The open edges of the shell that lie on a face's own edges (`near`: _off), walked into runs of nodes: a closed run
    starts and ends at one node. On them: both nodes within ON_CAD of the open edges that meet there, the middle within
    the edge's own sag."""
    from meshpipeline.engines.shell_mesh import conn_of, edges_of
    free = np.array([k for k, els in edges_of(conn_of(mesh)).items() if len(els) == 1 and k[0] != k[1]],
                    dtype=np.int64).reshape(-1, 2)
    if not len(free):
        return []
    length = np.linalg.norm(mesh.xyz[free[:, 0]] - mesh.xyz[free[:, 1]], axis=1)
    ids = np.unique(free)
    on = np.zeros(len(mesh.xyz), dtype=bool)
    on[ids] = _off(near, mesh.xyz[ids]) <= ON_CAD * _reach(ids, free, length)
    mids = _off(near, mesh.xyz[free].mean(axis=1))
    return runs_of({tuple(map(int, e)) for e in free[on[free].all(axis=1) & (mids <= (ON_CAD + 0.3) * length)]})


def runs_of(left: set[tuple[int, int]]) -> list[list[int]]:
    """Edges (pairs of nodes, the lower first) walked into runs of nodes; `left` is emptied."""
    at: dict[int, list[int]] = {}
    for a, b in sorted(left):
        at.setdefault(a, []).append(b)
        at.setdefault(b, []).append(a)
    runs = []
    for start in [*sorted(n for n, v in at.items() if len(v) != 2), *sorted(at)]:
        while any((min(start, n), max(start, n)) in left for n in at[start]):
            run = [start]
            while True:
                nxt = next((n for n in at[run[-1]] if (min(run[-1], n), max(run[-1], n)) in left), None)
                if nxt is None:
                    break
                left.discard((min(run[-1], nxt), max(run[-1], nxt)))
                run.append(nxt)
                if len(at[nxt]) != 2 or nxt == start:
                    break
            runs.append(run)
    return runs


def _segments(runs: list[list[int]]) -> list[tuple[int, int]]:
    return [(a, b) for r in runs for a, b in zip(r, r[1:], strict=False)]


def _loops(xyz: np.ndarray, runs: list[list[int]]) -> list[list[int]]:
    """The runs as closed node lists: a closed one as it is; the open ones (the face reaches the part's own open edge)
    joined end to nearest end."""
    out = [r[:-1] for r in runs if len(r) > 3 and r[0] == r[-1]]
    rest = [list(r) for r in runs if r[0] != r[-1]]
    while rest:
        loop = rest.pop(0)
        while rest:
            gap = [(float(np.linalg.norm(xyz[loop[-1]] - xyz[r[e]])), k, e) for k, r in enumerate(rest) for e in (0, -1)]
            d, k, e = min(gap)
            if d >= float(np.linalg.norm(xyz[loop[-1]] - xyz[loop[0]])):
                break
            r = rest.pop(k)
            r = r if e == 0 else r[::-1]
            loop += r[1:] if r[0] == loop[-1] else r
        out.append(loop[:-1] if loop[0] == loop[-1] else loop)
    return [lp for lp in out if len(lp) > 2]


def fan(xyz: np.ndarray, loop: list[int]) -> list[tuple[int, int, int]]:
    """The triangles over a closed run of nodes, no node added, of the least total area (then the shortest inner
    edges): right for flat, bent and sliver holes alike."""
    P, n = xyz[loop], len(loop)
    area = np.linalg.norm(np.cross(P[None, :, None] - P[:, None, None], P[None, None, :] - P[:, None, None]), axis=-1)
    reach = np.linalg.norm(P[:, None] - P[None], axis=-1)
    tiny = 1e-6 * float(reach.max() or 1.0)
    cost, cut = np.zeros((n, n)), np.zeros((n, n), dtype=int)
    for gap in range(2, n):
        for i in range(n - gap):
            k = i + gap
            j = np.arange(i + 1, k)
            c = cost[i, j] + cost[j, k] + 0.5 * area[i, j, k] + tiny * (reach[i, j] + reach[j, k])
            b = int(c.argmin())
            cost[i, k], cut[i, k] = c[b], j[b]
    out, todo = [], [(0, n - 1)]
    while todo:
        i, k = todo.pop()
        if k - i < 2:
            continue
        j = int(cut[i, k])
        out.append((loop[i], loop[j], loop[k]))
        todo += [(i, j), (j, k)]
    return out


def _wound(mesh, tris: np.ndarray, quads: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The new elements turned one way, each piece of them as the shell round it: an edge two elements share runs both ways."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components

    from meshpipeline.engines.gmsh import shell_region_tools as RT
    new = [*quads.tolist(), *tris.tolist()]
    new = [c[::-1] if f else c for c, f in zip(new, RT._flip_set(new), strict=True)]
    have = {(int(a), int(b)) for els in (mesh.quads, mesh.trias) for e in els for a, b in zip(e, np.roll(e, -1), strict=True)}
    pairs = np.array([es for es in RT._edge_elems(new).values() if len(es) == 2], dtype=np.int64).reshape(-1, 2)
    piece = connected_components(coo_matrix((np.ones(len(pairs)), pairs.T), shape=(len(new), len(new))), directed=False)[1]
    votes = np.zeros(int(piece.max()) + 1 if len(new) else 0)
    for k, c in enumerate(new):
        votes[piece[k]] += sum(((a, b) in have) - ((b, a) in have) for a, b in zip(c, c[1:] + c[:1], strict=True))
    new = [c[::-1] if votes[piece[k]] > 0 else c for k, c in enumerate(new)]
    return (np.array(new[len(quads):], np.int64).reshape(-1, 3), np.array(new[:len(quads)], np.int64).reshape(-1, 4))


def _own_edges(near: np.ndarray, border: np.ndarray) -> str:
    """"" when the edges of the CAD face (points along them) are the border (k, 2, 3) of what was made there, else where not."""
    from meshpipeline.engines.gmsh.element_script import off_lines
    far, k = off_lines(near[:, :3], border)
    bare = far > 2.0 * ON_CAD * np.linalg.norm(border[:, 1] - border[:, 0], axis=1)[k]
    if not bare.any():
        return ""
    p = near[int(np.argmax(np.where(bare, far, 0.0))), :3]
    return (f"the face has an edge near ({', '.join(f'{x:.4g}' for x in p)}) mm that the new elements do not end on: they run over it, "
            f"up to {float(far[bare].max()):.3g} mm away")


def add(mesh, tris: np.ndarray, quads: np.ndarray, xyz: np.ndarray, record: dict, mid: str) -> None:
    """New elements of the wall `mid` on the shell, `xyz` its new nodes; every element that stood stays as it was."""
    m = next((x for x in record.get("mids") or [] if x.get("id") == mid), {})
    wall, body = float(m.get("thickness_mean_mm") or m.get("thickness_mm") or np.median(mesh.wall)), str(m.get("body") or "")
    nq, nt, q, t, old = len(mesh.quads), len(mesh.trias), len(quads), len(tris), len(mesh.xyz)
    mesh.xyz = np.vstack([mesh.xyz, xyz.reshape(-1, 3)])
    mesh.quads = np.vstack([mesh.quads.reshape(-1, 4), quads.reshape(-1, 4)]).astype(np.int64)
    mesh.trias = np.vstack([mesh.trias.reshape(-1, 3), tris.reshape(-1, 3)]).astype(np.int64)

    def grown(v, fill):
        v = np.asarray(v)
        return np.concatenate([v[:nq], np.full(q, fill, dtype=v.dtype), v[nq:], np.full(t, fill, dtype=v.dtype)])
    mesh.wall = grown(mesh.wall, wall)
    for name in ("varies", "zoffs"):
        if getattr(mesh, name) is not None:
            setattr(mesh, name, grown(getattr(mesh, name), 0))
    mesh.mid = [*mesh.mid[:nq], *[mid] * q, *mesh.mid[nq:], *[mid] * t]
    mesh.part = [*mesh.part[:nq], *[body] * q, *mesh.part[nq:], *[body] * t]
    new = np.concatenate([np.arange(nq, nq + q), np.arange(nq + q + nt, nq + q + nt + t)])
    for name, idx in list(mesh.groups.items()):
        idx = np.asarray(idx, dtype=np.int64)
        mesh.groups[name] = np.where(idx < nq, idx, idx + q)
    for name in (mid, body):
        if name in mesh.groups:
            mesh.groups[name] = np.sort(np.concatenate([mesh.groups[name], new]))
    if mesh.node_wall is not None:
        mesh.node_wall = np.concatenate([mesh.node_wall, np.full(len(mesh.xyz) - old, wall)])


def close(mesh, face: Path, record: dict, spot: dict[str, Any], a: dict[str, Any]) -> str:
    """_close, or that our own check of it broke: the answer was then not judged, and may be given again; once it broke the same way on
    the same answer a second time, that answer counts as tried (else the same question would be asked for ever)."""
    try:
        return _close(mesh, face, record, spot, a)
    except Exception as exc:  # noqa: BLE001 - a fault of ours never ends the mesh nor counts as the answer's
        logger.warning("shell spot: the check of a fix broke", exc_info=True)
        if STATE["tries"]:
            now, fault = STATE["tries"][-1], f"{type(exc).__name__}: {exc}"
            again = any(t["spot"] == now["spot"] and t.get("fault") == fault and FX.same_try(t["asked"], now["asked"])
                        for t in STATE["tries"][:-1])
            now["fault"] = fault
            if again:
                return f"our own check of it broke again in the same way ({fault}), so this answer cannot be used here"
            now["judged"] = False
        return f"our own check of it broke ({type(exc).__name__}: {exc}), so your answer was not judged and may be given again"


def _close(mesh, face: Path, record: dict, spot: dict[str, Any], a: dict[str, Any]) -> str:
    """The hole a face left out makes in the shell, closed as Opus said: "" when it is, else why it is not (the mesh is
    then as it stood)."""
    mid = spot["faces"][0] if spot["faces"] else ""
    with tempfile.TemporaryDirectory(prefix="shell_spot_") as d:
        spec = {"brep": str(face), "mm": spot["mm_per_unit"], "out": d}
        ok, words = _apart("edges", spec, Path(d))
        if not ok:
            return f"the face's edges could not be read ({words})"
        near = np.load(Path(d) / "edges.npy")
        size = float(np.linalg.norm(np.ptp(near[:, :3], axis=0)))
        runs = rim_of(mesh, near)
        if not runs:
            return ("" if spot["area_mm2"] <= (ON_CAD * _edge_near(mesh, near)) ** 2
                    else "no hole of the shell lies on this face's edges")
        edges = set(_segments(runs))
        if a["how"] == "fill":
            loops = _loops(mesh.xyz, runs)
            if any(len(lp) > FILL_NODES for lp in loops) or len(loops) > 1 and spot["area_mm2"] > 0.01 * size * size:
                return (f"its hole has {len(loops)} edge(s) and up to {max(map(len, loops))} nodes round it: too much for "
                        "triangles over the nodes that stand")
            tris = np.array([t for lp in loops for t in fan(mesh.xyz, lp)], dtype=np.int64)
            quads, xyz = np.zeros((0, 4), dtype=np.int64), np.zeros((0, 3))
        else:
            got = _scripted(mesh, runs, face, spot, str(a["code"]), Path(d))
            if isinstance(got, str):
                return got
            tris, quads, xyz = got
        pts = np.vstack([mesh.xyz, xyz])
        made = sum(0.5 * float(np.linalg.norm(np.cross(pts[e[:, 1]] - pts[e[:, 0]], pts[e[:, 2]] - pts[e[:, 0]]),
                                              axis=1).sum()) for e in (tris, quads[:, [0, 1, 2]], quads[:, [0, 2, 3]]) if len(e))
        # (what lies between the hole's straight edges and the face's own curved ones is not the fill's to cover)
        room = AREA * spot["area_mm2"] + (_between(mesh, near, edges) if a["how"] == "fill" else 0.0)
        if abs(made - spot["area_mm2"]) > room:
            return f"the new mesh covers {made:.4g} mm2 where the face is {spot['area_mm2']:.4g} mm2"
        both = _wound(mesh, tris, quads)
        used: dict[tuple[int, int], int] = {}
        for e in (*both[0], *both[1]):
            for p, q in zip(e, np.roll(e, -1), strict=True):
                k = (min(int(p), int(q)), max(int(p), int(q)))
                used[k] = used.get(k, 0) + 1
        open_ = [k for k in {(min(k), max(k)) for k in edges} if used.get(k) != 1]
        if open_:
            return f"{len(open_)} edge(s) round the hole were not met by the new elements"
        rim = {(min(k), max(k)) for k in edges} | {k for k, n in used.items() if n == 1}
        if a["how"] == "script" and (why := _own_edges(near, pts[np.array(sorted(rim), dtype=np.int64)])):
            return why
        add(mesh, both[0], both[1], xyz, record, mid)
        mesh.notes.append(f"{mid}: one face ({spot['area_mm2']:.3g} mm2 near {tuple(spot['at_mm'][0])} mm) stopped the mesher; "
                          f"{a.get('why') or 'its hole was closed on the nodes round it'}")
        return ""


def _edge_near(mesh, near: np.ndarray) -> float:
    """The middle length of the element edges at the mesh node nearest a face's edges."""
    from meshpipeline.engines.shell_mesh import conn_of
    k = int(_off(near, mesh.xyz).argmin())
    d = [float(np.linalg.norm(mesh.xyz[a] - mesh.xyz[b])) for e in conn_of(mesh) if k in e
         for a, b in zip(e, [*e[1:], e[0]], strict=True) if a != b]
    return float(np.median(d)) if d else 0.0


def _between(mesh, near: np.ndarray, edges: set[tuple[int, int]]) -> float:
    """The area that can lie between a hole's own edges and the face's, from how far the one stands off the other."""
    e = np.array(sorted(edges), dtype=np.int64)
    p, q = mesh.xyz[e[:, 0]], mesh.xyz[e[:, 1]]
    length = np.linalg.norm(p - q, axis=1)
    off = np.max([_off(near, x) for x in (p, 0.5 * (p + q), q)], axis=0)
    return float((length * (off + 0.5 * ON_CAD * length)).sum())


def _scripted(mesh, runs: list[list[int]], face: Path, spot: dict[str, Any], code: str, d: Path):
    """Opus's own mesh of the face, joined to the nodes round its hole: (triangles, quads, new nodes), or why not."""
    from meshpipeline.sandbox import picture_jail as JAIL
    ids = np.array(sorted({n for r in runs for n in r}), dtype=np.int64)
    np.savez(d / "rim.npz", ids=ids, xyz=mesh.xyz[ids],
             seg=np.array(_segments(runs), dtype=np.int64))
    ok, words = _apart("rim", {"brep": str(face), "mm": spot["mm_per_unit"], "out": str(d)}, d)
    if not ok:
        return words
    run = JAIL.run_mesh(code, (d / "face.brep").read_bytes(), d / "mesh.npz", surface=(d / "surface.npz").read_bytes(),
                        cores=CORES[0])
    if not run.ok:
        return run.why()
    with np.load(d / "mesh.npz", allow_pickle=False) as f:
        z = {k: f[k] for k in f.files}
    if not np.isfinite(z["xyz"]).all():
        return "the script's mesh holds points that are not numbers"
    base = len(mesh.xyz)
    new = {int(t): base + i for i, t in enumerate(z["node_tags"])}
    # (the rim's nodes go in as their own number + 1; a corner only the face's own free edges have is a node of its own)
    rim, nxt = {int(n) + 1 for n in ids}, base + len(new)
    corners = [i for i, t in enumerate(z["other_tags"]) if int(t) not in rim]
    new.update({int(t): int(t) - 1 for t in z["other_tags"] if int(t) in rim})
    new.update({int(z["other_tags"][i]): nxt + k for k, i in enumerate(corners)})
    tris, quads = [], []
    for i, kind, p, q in z["blocks"]:
        if int(z["entities"][int(i)][0]) != 2:
            continue
        c = np.array([new[int(n)] for n in z["conn"][int(p):int(q)]], dtype=np.int64)
        if int(kind) not in (2, 3):
            return "a shell takes 3-node triangles and 4-node quads only"
        (tris if int(kind) == 2 else quads).append(c.reshape(-1, 3 if int(kind) == 2 else 4))
    xyz = np.vstack([z["xyz"].reshape(-1, 3), z["other_xyz"].reshape(-1, 3)[corners]])
    if len(xyz):
        pts = np.vstack([mesh.xyz, xyz])
        pairs = np.vstack([np.stack([e, np.roll(e, -1, axis=1)], axis=2).reshape(-1, 2) for e in (*tris, *quads)])
        ids = np.arange(len(pts))
        reach = _reach(ids, pairs, np.linalg.norm(pts[pairs[:, 0]] - pts[pairs[:, 1]], axis=1))[base:]
        np.save(d / "made.npy", np.column_stack([xyz, reach]))
        ok, words = _apart("off", {"brep": str(d / "face.brep"), "mm": 1.0, "out": str(d)}, d)
        if not ok:
            return words
    return (np.vstack(tris) if tris else np.zeros((0, 3), np.int64),
            np.vstack(quads) if quads else np.zeros((0, 4), np.int64), xyz)


# ------------------------------------------------------------------------------------------------- the process apart
def _apart(job: str, spec: dict[str, Any], d: Path) -> tuple[bool, str]:
    """One job of this module's own process (it opens the CAD with gmsh, which the mesher's process must not), for as
    long as it moves (_moved)."""
    p = d / f"{job}.json"
    p.write_text(json.dumps(spec))
    from meshpipeline.cad.midsurface import child_environment
    beat, said = d / f"{job}.beat", d / f"{job}.err"
    beat.touch()
    with open(said, "w", encoding="utf-8") as err:
        r = subprocess.Popen([sys.executable, "-m", "meshpipeline.engines.shell_spot", job, str(p), str(beat)],  # noqa: S603 - our own module
                             stdout=subprocess.DEVNULL, stderr=err, env=child_environment())
        try:
            while True:
                try:
                    r.wait(min(1.0, QUIET_S / 4.0))
                    break
                except subprocess.TimeoutExpired:
                    if time.time() - beat.stat().st_mtime > QUIET_S:
                        logger.warning("shell spot: %s stood still for %.0f s", job, QUIET_S)
                        return False, f"it stood still for {QUIET_S:.0f} s"
        finally:
            if r.poll() is None:
                r.kill()
                r.wait()
    words = said.read_text(encoding="utf-8", errors="replace").strip().splitlines()
    if r.returncode:
        logger.warning("shell spot: %s failed (%s)", job, words[-1] if words else r.returncode)
    return r.returncode == 0, (words[-1].split(": ", 1)[-1] if words else "")


def _moved() -> None:
    """A word from a job's own process that it is done with one more piece of its work."""
    if len(sys.argv) > 3:
        Path(sys.argv[3]).touch()


def place(face) -> tuple[np.ndarray, float]:
    """Where a face stands and its area, as shell_adapter keys a face."""
    from OCP.BRepGProp import BRepGProp
    from OCP.GProp import GProp_GProps
    g = GProp_GProps()
    BRepGProp.SurfaceProperties_s(face, g)
    c = g.CentreOfMass()
    return np.array([c.X(), c.Y(), c.Z()]), float(g.Mass())


def edges_of(brep: Path, centre, area: float, mm: float) -> dict[str, Any]:
    """What a face's own edges say of its trouble: how many, the shortest and the middle one, mm; and where it is the
    whole surface, that nothing stands round it to fill it from."""
    from meshpipeline.cad import midsurface as ms
    faces = ms._faces(_read(brep))
    face = _nearest(faces, centre, area)
    if face is None:
        return {}
    long = sorted(float(ms._length(e)) * mm for e in _edges_in(face))
    said: dict[str, Any] = {"edges": {"count": len(long), "shortest_mm": [float(f"{v:.3g}") for v in long[:8]],
                                      "middle_mm": float(f"{long[len(long) // 2]:.3g}") if long else None}}
    if len(faces) == 1:
        said["only_face"] = True
    return said


def _edges_in(face) -> list:
    from OCP.TopAbs import TopAbs_EDGE
    from OCP.TopExp import TopExp
    from OCP.TopoDS import TopoDS
    from OCP.TopTools import TopTools_IndexedMapOfShape
    got = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(face, TopAbs_EDGE, got)
    return [TopoDS.Edge_s(got.FindKey(i)) for i in range(1, got.Extent() + 1)]


def _nearest(faces: list, centre, area: float):
    def off(f) -> float:
        at, a = place(f)
        return float(np.linalg.norm(at - np.asarray(centre, dtype=float))) + abs(a - float(area)) ** 0.5
    return min(faces, key=off, default=None)


def on_face(brep: Path, centre, area: float, points, tol, mm: float = 1.0) -> np.ndarray:
    """Which of `points` (mm) lie on the face of `brep` that stands at `centre` with this `area` (its own units), each
    within its own `tol` (mm): the elements of one face of a finished shell, by their middles. A circle of the face's area
    takes in its neighbours where the face is narrow."""
    from OCP.Bnd import Bnd_Box
    from OCP.BRepBndLib import BRepBndLib
    from OCP.BRepBuilderAPI import BRepBuilderAPI_MakeVertex
    from OCP.BRepExtrema import BRepExtrema_DistShapeShape
    from OCP.gp import gp_Pnt

    from meshpipeline.cad import midsurface as ms
    at = np.asarray(points, dtype=float).reshape(-1, 3) / mm
    near = np.broadcast_to(np.asarray(tol, dtype=float), (len(at),)) / mm
    on = np.zeros(len(at), dtype=bool)
    face = _nearest(ms._faces(_read(brep)), centre, area)
    if face is None or not len(at):
        return on
    box = Bnd_Box()
    BRepBndLib.Add_s(face, box)
    lim = np.asarray(box.Get(), dtype=float)
    inside = ((at >= lim[:3] - near[:, None]) & (at <= lim[3:] + near[:, None])).all(axis=1)
    for i in np.flatnonzero(inside):
        off = BRepExtrema_DistShapeShape(BRepBuilderAPI_MakeVertex(gp_Pnt(*map(float, at[i]))).Vertex(), face)
        on[i] = off.IsDone() and off.Value() <= near[i]
    return on


def one_face(brep: Path, centre, area: float, out: Path) -> bool:
    """The face of `brep` that stands at `centre` with this `area` (its own units), written alone."""
    from OCP.BRepTools import BRepTools

    from meshpipeline.cad import midsurface as ms
    face = _nearest(ms._faces(_read(brep)), centre, area)
    return face is not None and bool(BRepTools.Write_s(face, str(out)))


def _read(brep):
    from OCP.BRep import BRep_Builder
    from OCP.BRepTools import BRepTools
    from OCP.TopoDS import TopoDS_Shape
    shape = TopoDS_Shape()
    if not BRepTools.Read_s(shape, str(brep), BRep_Builder()):
        raise ValueError("the surface could not be read")
    return shape


def _open_face(spec: dict[str, Any]):
    import gmsh
    gmsh.initialize(["-noenv"], interruptible=False)
    gmsh.option.setNumber("General.Terminal", 0)
    gmsh.option.setString("Geometry.OCCTargetUnit", "")
    gmsh.model.add("face")
    got = gmsh.model.occ.importShapes(spec["brep"])
    if float(spec["mm"]) != 1.0:
        gmsh.model.occ.dilate(got, 0, 0, 0, *[float(spec["mm"])] * 3)
    gmsh.model.occ.synchronize()
    return gmsh


def _job_edges(spec: dict[str, Any]) -> None:
    gmsh, pts = _open_face(spec), []
    for _d, c in gmsh.model.getEntities(1):
        lo, hi = gmsh.model.getParametrizationBounds(1, c)
        p = np.array(gmsh.model.getValue(1, c, np.linspace(lo[0], hi[0], 4000).tolist())).reshape(-1, 3)
        step = np.linalg.norm(np.diff(p, axis=0), axis=1)
        pts.append(np.column_stack([p, 0.5 * np.maximum(np.append(step, 0.0), np.insert(step, 0, 0.0))]))
        _moved()
    np.save(Path(spec["out"]) / "edges.npy", np.vstack(pts))


def _job_off(spec: dict[str, Any]) -> None:
    gmsh, made = _open_face(spec), np.load(Path(spec["out"]) / "made.npy")
    xyz, reach, off = made[:, :3], made[:, 3], []
    faces = [t for _d, t in gmsh.model.getEntities(2)]
    for part in np.array_split(xyz, len(xyz) // 500 + 1):
        d = [np.linalg.norm(np.array(gmsh.model.getClosestPoint(2, t, part.ravel().tolist())[0]).reshape(-1, 3) - part, axis=1)
             for t in faces]
        off.append(np.min(d, axis=0))
        _moved()
    far = np.concatenate(off)
    k = int((far - ON_CAD * reach).argmax())
    if far[k] > ON_CAD * reach[k]:
        raise SystemExit(f"error: the script's mesh leaves the face by {far[k]:.3g} mm at {tuple(np.round(xyz[k], 4))}, "
                         f"where its elements are {reach[k]:.3g} mm")


def _job_rim(spec: dict[str, Any]) -> None:
    """The nodes round the hole put on the face's own edges, as the jailed script finds them (picture_child._spot_run's
    arrays); an edge no kept node lies on is the face's alone, and is the script's to mesh."""
    gmsh, out = _open_face(spec), Path(spec["out"])
    with np.load(out / "rim.npz") as f:
        ids, xyz, seg = f["ids"], f["xyz"], f["seg"]
    at = {int(n): i for i, n in enumerate(ids)}
    ends_ = np.array([[at[int(p)], at[int(q)]] for p, q in seg], dtype=np.int64).reshape(-1, 2)
    tol = ON_CAD * _reach(np.arange(len(ids)), ends_, np.linalg.norm(xyz[ends_[:, 0]] - xyz[ends_[:, 1]], axis=1))
    ents = [(d, t) for d, t in gmsh.model.getEntities() if d < 3]
    nodes: dict[tuple[int, int], tuple[list, list, list]] = {e: ([], [], []) for e in ents}
    lines: dict[tuple[int, int], list[int]] = {e: [] for e in ents}
    corner: dict[int, int] = {}
    nxt = int(ids.max()) + 2 if len(ids) else 1
    for _d, p in gmsh.model.getEntities(0):
        q = np.array(gmsh.model.getValue(0, p, []))
        far = np.linalg.norm(xyz - q, axis=1)
        k = int(far.argmin()) if len(far) else -1
        if k >= 0 and far[k] <= tol[k] and int(ids[k]) + 1 not in corner.values():
            corner[p] = int(ids[k]) + 1
            nodes[(0, p)] = ([int(ids[k]) + 1], xyz[k].tolist(), [])
        else:
            corner[p] = nxt
            nodes[(0, p)] = ([nxt], q.tolist(), [])
            nxt += 1
    taken, free, held = set(corner.values()), [], 0
    for _d, c in gmsh.model.getEntities(1):
        _moved()
        if not len(ids):
            free.append((1, c))         # (a surface of its own: nothing stands round it)
            continue
        try:
            near = np.array(gmsh.model.getClosestPoint(1, c, xyz.ravel().tolist())[0])
        except Exception:  # noqa: BLE001 - an edge with no line of its own (the tip of a cone, a point as an edge)
            free.append((1, c))
            continue
        off = np.linalg.norm(near.reshape(-1, 3) - xyz, axis=1)
        t = np.array(gmsh.model.getParametrization(1, c, near.tolist()))   # (the closest point's own is not set, 4.15)
        on = [int(i) for i in np.argsort(t) if off[i] <= tol[i] and int(ids[i]) + 1 not in taken]
        ends = [corner[abs(int(p))] for _z, p in gmsh.model.getBoundary([(1, c)], oriented=False)]
        rim = {(int(p) + 1, int(q) + 1) for p, q in seg} | {(int(q) + 1, int(p) + 1) for p, q in seg}
        ring = [int(ids[i]) + 1 for i in on]
        chain = [ends[0], *ring, ends[-1]] if ends else ring
        if len(ends) == 2 and len(chain) > 2 and (chain[0], chain[1]) not in rim and (chain[-1], chain[1]) in rim:
            chain = [ends[1], *ring, ends[0]]
        pairs = [p for p in zip(chain, chain[1:], strict=False) if p[0] != p[1]]
        if not pairs or not any(p in rim for p in pairs):
            free.append((1, c))
            continue
        if not all(p in rim for p in pairs):
            raise SystemExit("error: the mesh beside the hole skips a corner of this face, so no mesh of the face's own "
                             "shape meets it; fill needs only the nodes that stand")
        taken.update(ring)
        held += len(pairs)
        nodes[(1, c)] = (ring, xyz[on].ravel().tolist(), t[on].tolist())
        lines[(1, c)] = [n for p in pairs for n in p]
    if held != len(seg):
        raise SystemExit(f"error: {len(seg) - held} edge(s) round the hole lie on no edge of the face")
    z: dict[str, list] = {"place": [], "node_tags": [], "xyz": [], "uv": [], "conn": [], "blocks": []}
    ns, us = [0], [0]
    for i, (d, t) in enumerate(ents):
        z["place"].append(gmsh.model.getValue(0, t, []) if d == 0 else gmsh.model.occ.getCenterOfMass(d, t))
        n, x, u = nodes[(d, t)]
        z["node_tags"] += n
        z["xyz"] += list(x)
        z["uv"] += list(u)
        ns.append(len(z["node_tags"]))
        us.append(len(z["uv"]))
        el, kind = (n, 15) if d == 0 else (lines[(d, t)], 1)
        if el:
            z["blocks"].append((i, kind, len(z["conn"]), len(z["conn"]) + len(el)))
            z["conn"] += el
    gmsh.write(str(out / "face.brep"))
    np.savez(out / "surface.npz", entities=np.array(ents, dtype=np.int64), place=np.array(z["place"], dtype=float),
             node_start=np.array(ns, dtype=np.int64), node_tags=np.array(z["node_tags"], dtype=np.int64),
             xyz=np.array(z["xyz"], dtype=float), uv=np.array(z["uv"], dtype=float), uv_start=np.array(us, dtype=np.int64),
             blocks=np.array(z["blocks"], dtype=np.int64).reshape(-1, 4), conn=np.array(z["conn"], dtype=np.int64),
             spot=np.array([*free, *[e for e in ents if e[0] == 2]], dtype=np.int64))


def _job_ring(spec: dict[str, Any]) -> None:
    """A lone face's own edges divided at `size` mm: their nodes and segments."""
    gmsh = _open_face(spec)
    for name in ("MeshSizeMin", "MeshSizeMax"):
        gmsh.option.setNumber(f"Mesh.{name}", float(spec["size"]))
    gmsh.model.mesh.generate(1)
    tags, xyz, _p = gmsh.model.mesh.getNodes()
    at = {int(t): i for i, t in enumerate(tags)}
    seg = [at[int(n)] for _d, c in gmsh.model.getEntities(1) if len(gmsh.model.getAdjacencies(1, c)[0])
           for kind, _el, nodes in zip(*gmsh.model.mesh.getElements(1, c), strict=True) if kind == 1 for n in nodes]
    np.savez(Path(spec["out"]) / "ring.npz", xyz=np.array(xyz).reshape(-1, 3), seg=np.array(seg, dtype=np.int64).reshape(-1, 2))


def _job_picture(spec: dict[str, Any]) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from mpl_toolkits.mplot3d.art3d import Poly3DCollection
    from OCP.BRep import BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.TopLoc import TopLoc_Location

    from meshpipeline.cad import midsurface as ms
    shape, mm = _read(spec["brep"]), float(spec["mm"])
    faces = ms._faces(shape)
    spot = (_nearest(faces, np.asarray(spec["centre"], dtype=float) / mm, float(spec["area"]) / mm ** 2)
            if spec.get("area") and spec.get("centre") else None)

    def size(s) -> float:
        lo, hi = ms._box(s)
        return float(np.linalg.norm(hi - lo))
    fine = PICTURE_ALL * size(shape)
    # (the spot's own face as finely as its own size asks; what is drawn already is not drawn again more coarsely)
    for f, h in [*([(spot, min(fine, PICTURE_FACE * size(spot)))] if spot is not None else []), *((f, fine) for f in faces)]:
        BRepMesh_IncrementalMesh(f, h, False, 0.3, False)
        _moved()
    soups, hit = [], -1
    for f in faces:
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(f, loc)
        if tri is None:
            continue
        T = loc.Transformation()
        P = np.array([[p.X(), p.Y(), p.Z()] for p in (tri.Node(i).Transformed(T) for i in range(1, tri.NbNodes() + 1))]) * mm
        E = np.array([tri.Triangle(i).Get() for i in range(1, tri.NbTriangles() + 1)], dtype=int).reshape(-1, 3) - 1
        if spot is not None and f.IsSame(spot):
            hit = len(soups)
        soups.append((P, E))
    at = np.array(spec["centre"] or np.vstack([s[0] for s in soups]).mean(axis=0), dtype=float)
    every = np.vstack([s[0] for s in soups])
    face = soups[hit][0] if hit >= 0 else every
    p = face[soups[hit][1]] if hit >= 0 else every[None, :3]
    n = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0]).sum(axis=0)
    n = n / (np.linalg.norm(n) or 1.0) + np.array([0.15, 0.1, 0.12])
    views = [(every.mean(axis=0), 0.55 * float(np.linalg.norm(np.ptp(every, axis=0)))),
             (at, 0.75 * float(np.linalg.norm(np.ptp(face, axis=0))))]
    for k, (mid, r) in enumerate(views):
        fig = plt.figure(figsize=(8, 8), dpi=100)
        ax = fig.add_subplot(projection="3d", proj_type="ortho", computed_zorder=False)
        # (all the other faces in one go: a part of thousands of faces is drawn as fast as one of ten)
        for mine in (False, True):
            tri = [P[E] for i, (P, E) in enumerate(soups) if len(E) and (i == hit) == mine]
            if tri:
                ax.add_collection3d(Poly3DCollection(
                    np.vstack(tri), facecolor="#d5302a" if mine else "#c9cdd2", linewidth=0.25,
                    edgecolor="#5a2020" if mine else "#8d949c", alpha=1.0 if mine else 0.55, zorder=2 if mine else 1))
        ax.view_init(elev=float(np.degrees(np.arcsin(np.clip(n[2] / np.linalg.norm(n), -1, 1)))),
                     azim=float(np.degrees(np.arctan2(n[1], n[0]))))
        ax.set_xlim(mid[0] - r, mid[0] + r)
        ax.set_ylim(mid[1] - r, mid[1] + r)
        ax.set_zlim(mid[2] - r, mid[2] + r)
        ax.set_box_aspect((1, 1, 1))
        ax.set_title("the whole surface" if k == 0 else f"close up ({2 * r:.3g} mm across)")
        fig.savefig(Path(spec["out"]) / f"{k}.png")
        _moved()
        plt.close(fig)


if __name__ == "__main__":
    with open(sys.argv[2], encoding="utf-8") as fh:
        {"edges": _job_edges, "rim": _job_rim, "off": _job_off, "ring": _job_ring, "picture": _job_picture}[sys.argv[1]](json.load(fh))
