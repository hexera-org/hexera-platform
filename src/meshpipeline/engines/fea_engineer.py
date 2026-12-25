# Responsibility: The live FEA solid job on gmsh, meshed by the AI mesh engineer (engineer/session.py): the user's words and picks in, the engineer's plan line and report out, the best mesh delivered in the route's own files.
# Owns: the engineer's folder in the attempt workspace (and bringing it back for a change), writing the delivered mesh as the gmsh route's files (metres), and saying plainly why when no mesh could be made.
# Boundaries: no meshing decision of its own - the engineer decides, its route builds. There is no other FEA solid mesher behind it: a part it cannot mesh ends with the reason said. Only a shell the engineer reads in the user's words goes on, to the shell route, with the words unchanged.
# Collaborates with: engines/fea_driver.py (the chooser, and the shell route), engineer/session.py, engineer/routes/gmsh_fea.py, engineer/ports.py, contracts/narration.py, contracts/user_notes.py.
from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import os
import shutil
import time
from collections.abc import AsyncIterator, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from meshpipeline.contracts import attempt_start as START
from meshpipeline.contracts import build_stop as BS
from meshpipeline.contracts import mesh_progress
from meshpipeline.engineer import bodies as BODIES
from meshpipeline.engineer import cad_gap as CAD_GAP
from meshpipeline.engineer import finished_mesh as FM
from meshpipeline.engineer import goes_on as GO
from meshpipeline.engineer import kept_reading as KEPT
from meshpipeline.engineer import prompts as PR
from meshpipeline.engineer import ready_mesh as RM
from meshpipeline.engineer import record as REC
from meshpipeline.engineer.ready_mesh import SAID_ONLY

if TYPE_CHECKING:
    from meshpipeline.contracts.event_stream import ExecutionEventPublisher
    from meshpipeline.engineer.session import TurnOutcome

logger = logging.getLogger(__name__)

#: the engineer's folder in the attempt workspace: its thread (session.json), the part's scene, every build
ENGINEER_DIR = "engineer"
#: the engineer's lines in the live chat
OP_PLAN = "fea:engineer:plan"
OP_REPORT = "fea:engineer:report"
OP_STOPPED = "fea:engineer:stopped"
#: ... and that the run waits for the part's conversation, or has it (engineer/record.restored)
OP_RECORD = "fea:engineer:record"
#: ... and that Opus is out of reach, or answers again (engineer/reach)
OP_WAIT = "fea:engineer:wait"
#: a worker was lost: from what the run goes on
OP_LOST = "fea:engineer:lost"
#: a step that ended two workers, said with its name
OP_TWICE = "fea:engineer:twice"
#: the line saying how a triangle file was made to close (cad/triangle_solid)
OP_TRIANGLES = "fea:engineer:triangles"
#: ... and the step the reading of the part is at, looked for this often while this run reads it itself
OP_READING = "fea:engineer:reading"
READING_LOOK_S = 1.0
#: the engineer's thread restored for a change is looked for under the parent job's workspace on this machine
_ATTEMPT_GLOB = "generation_*/attempt_*"


# ------------------------------------------------------------------------------------------------ the user's turn
def _notes(state: Mapping | None) -> list[Mapping]:
    return [n for n in (state or {}).get("user_notes") or [] if isinstance(n, Mapping)]


#: what the card's Proceed is told as, with the rule of that step
PRESSED_TOLD = PR.PROCEED_TOLD
#: A PART NOTHING COULD BE READ OF, in the run or before it: said as a plain fact with the reader's own words - no guessed
#: cause or remedy (lead decision 4, wave 13)
UNREADABLE = "Hexera could not read this file's geometry, so no mesh was made."
READER_SAID = " What the reader said: {why}"
#: THE PART WAS READ BEFORE PROCEED AND COULD NOT BE READ FOR THE RUN: Opus's to tell and settle, never an end in fixed words
READ_BEFORE = ("[The part could NOT be read for this run. Its solid: {solid}. Its surface: {surface}. What the look tools show "
               "is the reading you planned on, from before this run. Every build reads the run's own copy again, and stops with "
               "the reason when it cannot.]")
#: THE CHANGE RUN OF MESSAGES SENT DURING THE RUN IT CHANGES (drive_with `followup`): told as the turn's first fact,
#: the run's own facts after it (never replaced by it)
FOLLOWUP_TOLD = "The change run for the messages sent during the last run: build them now."
#: COMMANDS ON A PLACE THE RUN'S OWN READING OF THE PART DOES NOT HAVE (_place_commands): their old numbers may be other faces
NOT_PLACED = ("[The part was read again for the run, and these places of the reading you planned on are not found in it, each as "
              "it was then: {places}. Their old numbers may be other faces now, so the commands that name them are NOT in "
              "force: {commands}. Nothing is built from these until you set them again on this reading (look_faces_edges, "
              "look_picture); what you leave out, tell the user.]")
#: THE BUILD TURN OF A RUN WITH NO CHAT RECORD: the kind's first words are told to Opus as the run's job (a fact of a
#: turn nobody typed), never as the user's words (wave 12 decision 1)
NO_CHAT_TOLD = "This run has no conversation on record; nobody typed anything for it. The run's job: {job}"


def build_turn_input(words: str, facts: str, *, chatted: bool, first_words: str,
                     back: str = "") -> tuple[str, str]:
    """(the user's words, what they did) for a build turn (engineer/session.turn `pressed`). THE CARD'S PROCEED IS A
    PRESS, NOT WORDS (lead decision 1, wave 8): with no words typed since the plan, on a part that was talked about,
    Opus is told the press as a fact of the turn - never kept as the user's words (the quote check's list) or as a
    user message in the record's chat. The run's `facts` (and `back`: a check's refusal handed back to Opus,
    pipeline/opus_run.handback_words) are code's text, so they are always told in the fact slot - never on the user's
    words (wave 12 decision 1). A run nobody talked to (no chat record) is told the kind's first words as its job, the
    same way. Pure."""
    if words:
        return words, (back + facts).strip()
    if back:
        return "", back + facts
    if chatted:
        return "", PRESSED_TOLD + facts
    return "", NO_CHAT_TOLD.format(job=first_words) + facts


def followup_told(facts: str, *, back: str = "") -> str:
    """What the change run of messages sent during the run it changes is told (drive_with `followup`): FOLLOWUP_TOLD,
    then the run's own facts and any handed-back refusal - kept after it, never replaced by it (lead decision 3, wave
    13). Pure."""
    rest = (back + facts).strip()
    return FOLLOWUP_TOLD + ("\n" + rest if rest else "")


def turn_input(state: Mapping | None, already_said: list[str]) -> tuple[str, list[dict[str, Any]]]:
    """(the words of this turn, the picks) from the run's notes: every note's words the engineer has not been given
    yet, in order, and the faces / marks they carry (marks in millimetres, the engineer's frame)."""
    from meshpipeline.contracts.user_notes import click_point, said

    given = set(already_said)
    words: list[str] = []
    picks: list[dict[str, Any]] = []
    for n in _notes(state):
        text = said(n).strip()
        if not text or text in given:
            continue
        given.add(text)
        words.append(text)
        for f in n.get("faces") or []:
            if isinstance(f, Mapping) and str(f.get("id") or ""):
                picks.append({"face": _face_id(f.get("id")), "label": str(f.get("label") or ""),
                              "said_with": text, **click_point(f)})
        m = n.get("mark")
        if isinstance(m, Mapping) and isinstance(m.get("center_m"), list | tuple):
            picks.append({"point": [float(v) * 1000.0 for v in m["center_m"]],
                          "radius_mm": float(m.get("radius_m") or 0.0) * 1000.0,
                          "ask": str(m.get("ask") or ""), "said_with": text})
    return "\n".join(words), picks


def _face_id(raw: Any) -> str:
    """The scene's face id (F<gmsh tag>) of a picked face (the console's Face_k / k)."""
    s = str(raw).strip()
    digits = "".join(ch for ch in s if ch.isdigit())
    return f"F{int(digits)}" if digits else s


# ------------------------------------------------------------------------------------------- the engineer's folder
def _parent_folder(parent_job: str) -> Path | None:
    """The engineer's folder of the job a change was asked on, from that job's workspace on this machine or from its
    review seed (which carries the attempt's small files). None when it cannot be had."""
    if not parent_job:
        return None
    try:
        if found := FM.on_this_machine(parent_job):
            return found
    except Exception:  # noqa: BLE001 - none found here: the seed below
        logger.info("fea engineer: no local workspace for %s", parent_job, exc_info=True)
    try:
        from dataclasses import replace

        import meshpipeline.settings.runtime as rtcfg
        from meshpipeline.artifact_keys import review_seed_key
        from meshpipeline.contracts.object_storage import get_object_store
        from meshpipeline.sandbox.safe_extract import default_limits, safe_extract_tar

        dest = Path(rtcfg.WORKSPACE_BASE) / ".engineer_seed" / str(parent_job)[:64]
        got = dest / "out" / "attempt" / ENGINEER_DIR
        if (got / "session.json").is_file():
            return got
        shutil.rmtree(dest, ignore_errors=True)
        dest.mkdir(parents=True, exist_ok=True)
        tgz = dest / "seed.tar.gz"
        get_object_store().download_file(object_key=review_seed_key(str(parent_job)), destination=tgz)
        # the seed's own limits (application/review_seed.restore): it is at most a few GB of small files
        limits = replace(default_limits(), max_archive_bytes=max(tgz.stat().st_size + 1, 1),
                         max_total_uncompressed_bytes=3 * 1024 ** 3, max_file_bytes=1024 ** 3)
        safe_extract_tar(path=tgz, dest=dest / "out", limits=limits)
        tgz.unlink(missing_ok=True)
        return got if (got / "session.json").is_file() else None
    except Exception as exc:  # noqa: BLE001 - no thread to carry on: the change starts a fresh one, said so
        logger.info("fea engineer: the thread of %s was not restored (%s)", parent_job, type(exc).__name__)
        return None


def carry_over(parent: Path, here: Path) -> bool:
    """Copy the parent's engineer folder into this run's, with every path in its thread pointed at the copy."""
    try:
        shutil.copytree(parent, here, dirs_exist_ok=True)
        path = here / "session.json"
        s = json.loads(path.read_text(encoding="utf-8"))
        for b in (s.get("builds") or {}).values():
            for k in ("mesh_path", "facts_path", "arrays_path"):
                v = str(b.get(k) or "").replace("\\", "/")
                at = v.rfind("/builds/")
                if at < 0:
                    continue
                # the thread was written on another worker (or restored from the seed): the part from builds/ on
                moved = here / v[at + 1:]
                b[k] = str(moved) if moved.exists() else ""   # a file the seed left out (too big): not measured again
        path.write_text(json.dumps(s, indent=1, default=str), encoding="utf-8")
        return True
    except Exception:  # noqa: BLE001 - a fresh thread then
        logger.warning("fea engineer: the parent thread could not be carried over", exc_info=True)
        return False


def _sha256(path: str | Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _record_field(folder: Path, key: str):
    try:
        return json.loads((folder / "session.json").read_text(encoding="utf-8")).get(key)
    except Exception:  # noqa: BLE001 - no record yet
        return None


def _place_commands(folder: Path, old: Mapping, ids: dict[str, Any]) -> str:
    """The record's commands on the part's new numbers (it was read again from the staged solid; `ids`: record.match_ids),
    and those on a place that is not found taken out of force until Opus sets them again: said here for the turn's facts
    ("" when every command has its place)."""
    path = folder / "session.json"
    if not path.exists():
        return ""               # (nothing is set on the numbers before: a worker was lost between the reading and its first record)
    s = json.loads(path.read_text(encoding="utf-8"))
    commands = s.get("controls") or []
    if BODIES.as_drawn(old):
        # (bodies named before the join: the whole record on their parts, and Opus told; one that is not found here is named no more)
        now = REC.bodies_joined(s, {str(r["id"]): ids.get(str(r["id"]), []) for r in old.get("parts") or []})
        s["bodies_now"] = {b: parts for b, parts in now.items() if parts}
    s["controls"], waits, lost = REC.placed(commands, dict(old), ids)
    s.setdefault("renamed", []).append({a: b for a, b in ids.items() if a != b})
    if waits:
        s["not_placed"] = [*(s.get("not_placed") or []), *waits]
    path.write_text(json.dumps(s, indent=1, default=str), encoding="utf-8")
    if not waits:
        return ""
    from meshpipeline.engineer.controls import users
    keep = ("id", "kind", "area_mm2", "length_mm", "volume_mm3", "centre_mm", "middle_mm")
    return (NOT_PLACED.format(
        places="; ".join(json.dumps({k: r[k] for k in keep if r.get(k) is not None}, default=str) for r in lost),
        commands="; ".join(json.dumps({k: v for k, v in c.items() if k not in ("sources", "warnings")}, default=str)
                           + (" (the user's own)" if users(c) else "") for c in waits)))


# ------------------------------------------------------------------------------------------------------- units
def staged_box(step: Path, work: Path | None = None) -> tuple[list[float], float]:
    """The staged part's box and diagonal in its own unit (metres for FEA): a CAD solid's as gmsh reads it
    (engines/fea_driver._metre_box), a triangle surface's from its corners. `work`: read only by
    a program of its own that writes there, so a CAD the kernel dies on never takes the run with it."""
    from meshpipeline.engines import fea_driver as FD
    if Path(step).suffix.lower() != ".stl":
        return FD._metre_box(step) if work is None else FD.box_apart(step, work)
    from meshpipeline.cad.triangle_solid import read_triangles
    pts = read_triangles(Path(step)).reshape(-1, 3)
    box = [*map(float, pts.min(axis=0)), *map(float, pts.max(axis=0))]
    return box, math.dist(box[:3], box[3:])


def _box_apart(step: Path, mm: float, work: Path) -> tuple[list[float] | None, str]:
    """The box, in mm, of a part whose reading failed (`mm`: how many one unit of the file is), or None and why it was not read either."""
    try:
        return [mm * v for v in staged_box(step, work)[0]], ""
    except Exception as exc:  # noqa: BLE001 - Opus is told both reasons
        logger.warning("fea engineer: nor was the part's box", exc_info=True)
        return None, f"; nor was its size: {exc}"


def triangle_part(rec: Mapping) -> dict[str, Any]:
    """What the scene says of a part read from a triangle file (engineer/part_input.READINGS[SURFACE]) and what was
    done to close it, for Opus to read and say."""
    from meshpipeline.engineer.part_input import READINGS, SURFACE
    out: dict[str, Any] = {"read_as": SURFACE, "reading": READINGS[SURFACE],
                           "triangles": int(rec.get("triangles") or 0), "bodies": int(rec.get("bodies") or 0)}
    if rec.get("cavities"):
        out["sealed_cavities"] = int(rec["cavities"])
    words = [str(w) for w in rec.get("words") or [] if w]
    if words:
        out["closed_here"] = " ".join(words)
    if rec.get("choice"):
        out["closed_as"] = dict(rec["choice"])
    return out


def triangle_words(ws: Path, rec: Mapping) -> str:
    """What was done to a triangle file (corners joined, or closed the way Opus chose), said once in the chat and kept here
    as a remark on the result; "" for a file nothing was done to. drive_with says it."""
    words = " ".join(str(w) for w in rec.get("words") or [] if w)
    if not words:
        return ""
    try:
        from meshpipeline.contracts.user_notes import record_remark
        record_remark(ws, words, by="triangle_solid", whole=True)
    except Exception:  # noqa: BLE001
        logger.info("fea engineer: the triangle file's line was not kept as a remark", exc_info=True)
    return words


def _closed_as_chosen(ws: Path, chosen: Mapping, rec: dict) -> dict:
    """The staged triangle file closed the way Opus chose before this run; when that does not close it, the record as it was
    with what was tried and why, which Opus is told (EngineerJob.closing_failed)."""
    from meshpipeline.cad import triangle_solid as TS
    choice = {k: chosen[k] for k in ("close", "distance_mm", "leave_out_open") if chosen.get(k)}
    try:
        return TS.close(ws, choice)
    except Exception as exc:  # noqa: BLE001 - told, and Opus decides again
        logger.warning("fea engineer: the triangle file was not closed as chosen (%s)", exc)
        rec = {**rec, "not_closed_as": {"choice": choice, "why": str(exc)[:600]}}
        (Path(ws) / TS.RECORD_FILE).write_text(json.dumps(rec, indent=1))
        return rec


def said_why(exc: BaseException) -> str:
    """What a reader said, in one line for a person: its last line, with no folder of ours in it."""
    lines = [ln.split() for ln in str(exc).splitlines() if ln.strip()]
    line = " ".join(w.replace("\\", "/").rsplit("/", 1)[-1] if w.count("/") + w.count("\\") > 1 else w for w in (lines or [[]])[-1])
    return (line or type(exc).__name__).rstrip(". ")[:300]


def surface_route(here: Path, step: Path, make_route, mm: float) -> Any:
    """THE NEXT BEST READING OF A STAGED SOLID, a CFD run's (17 Dec; on FEA it is Opus's to choose, engineer/reread): gmsh could
    not read its exact faces, so its own triangle surface (engineer/part_input.skin_of: the product's CAD reader) is read instead, in the run's
    millimetres (`mm`: how many one unit of the staged file is), and the scene says so in a line. Raises when that cannot be read
    either."""
    from meshpipeline.engineer import part_input as PI

    skin = PI.skin_of(PI.PartInput(str(step)), here / "part_in")
    route = make_route(Path(skin.path), mm)
    route.part = PI.PartInput(skin.path, PI.SKIN, mm).job()
    shutil.rmtree(here / "scene", ignore_errors=True)
    route.scene(here)
    return route


# ----------------------------------------------------------------------------------------------------- delivery
def final_check(rec: Mapping, facts: Mapping) -> list[dict]:
    """The product's final code check on a built mesh, run inside the engineer's loop (#1130, 16 Dec), on the build's
    shape figure (gmsh_facts, `fea`: the corner scaled Jacobian). An invalid element - the figure not above 0, or an
    inverted element - fails a mesh, as at the delivery gate (gmsh_runner.quality_shortfalls). Elements past the shape
    limit (under FEA_SCALED_JACOBIAN_LIMIT) are a catch too: the engineer tries a fix for them first, then delivers
    with them counted and said - never a refusal of the mesh. [] when it passes."""
    from meshpipeline.contracts.quality_limits import FEA_SCALED_JACOBIAN_LIMIT

    q = dict(facts.get("quality") or {})
    misses = []
    try:
        worst = None if q.get("min") is None else float(q["min"])
    except (TypeError, ValueError):
        worst = None
    if worst is not None and worst <= 0.0:
        misses.append({"what": "invalid elements (scaled Jacobian not above 0)", "measured": worst, "floor": 0.0,
                       "op": ">"})
    elif worst is not None and worst < FEA_SCALED_JACOBIAN_LIMIT:
        misses.append({"what": f"elements past the shape limit (scaled Jacobian {FEA_SCALED_JACOBIAN_LIMIT:g})",
                       "measured": worst, "floor": FEA_SCALED_JACOBIAN_LIMIT, "op": ">=", SAID_ONLY: True})
    if int(q.get("inverted") or 0):
        misses.append({"what": "inverted elements", "measured": int(q["inverted"]), "floor": 0, "op": "=="})
    # A MESH THAT IS NOT THE PART'S SHAPE (engineer/cad_gap.faults): off the CAD, or short of a piece of it, by more than
    # its elements' size explains - with its own place, so it is fixed there
    from meshpipeline.engineer.cad_gap import fault_miss
    # (they come first: a mesh of another shape is worse news than a poor element)
    return [fault_miss(f) for f in facts.get("shape_faults") or []] + misses


def panel_numbers(build: Mapping) -> dict:
    """The right panel's numbers for the delivered mesh, read from the record (the same numbers the chat quotes):
    count, kind and order, the worst element's scaled Jacobian (its corner shape, #1130) and how many are past the
    shape limit, the size range, the growth."""
    n = dict(build.get("numbers") or {})
    size = dict(n.get("size_mm") or {})
    q = dict(n.get("quality") or {})
    worst = (n.get("worst_elements") or [None])[0] or {}
    return {"build": build.get("build_id"), "elements": n.get("elements") or build.get("elements"), "nodes": n.get("nodes"),
            "kinds": n.get("kinds"), "order": n.get("order"),
            "worst_shape": q.get("min"), "under_floor": n.get("under_floor"), "floor": n.get("floor"),
            "worst_where": {k: worst.get(k) for k in ("at_mm", "touches", "part") if worst.get(k)},
            # the parts' own names in the CAD, where it gives them: the list of how they are joined calls them so
            "part_names": dict(((n.get("joints") or {}).get("part_names")) or {}),
            # the parts whose meshes go through each other (engineer/parts_through; None: not measured)
            "parts_through": (n.get("joints") or {}).get("through", []),
            "size_min_mm": size.get("min"), "size_median_mm": size.get("median"), "size_max_mm": size.get("max"),
            "growth_max": (n.get("growth") or {}).get("max"),
            # how far the boundary sits from the CAD, mm (engineer/cad_gap): largest, 95th percentile, where
            "gap_to_cad": {k: v for k, v in (n.get("gap_to_cad") or {}).items()
                           if k in ("max_mm", "p95_mm", "max_at_mm", "max_face", "over_bar_pct", "bar", "against")},
            # the engineer's own reading of the volume against the CAD's: the CAD check holds its own to it
            "volume": {k: v for k, v in (n.get("volume") or {}).items()
                       if k in ("mesh_mm3", "cad_mm3", "off_pct", "size_explains_pct", "beyond_size_pct",
                                "beyond_bar_pct")},
            **({"shape_faults": n["shape_faults"]} if n.get("shape_faults") else {})}


#: the folder a thin-sheet build works in (engineer/routes/sheet_fea.WORK)
SHEET_WORK = "sheet"


def _write_sheet(ws: Path, work: Path, *, controls: list[dict], report: str, floor_check: Mapping | None,
                 panel: Mapping | None) -> dict:
    """A thin-sheet (or mixed) build delivered: the shell engine's own files and records as the run's
    (engines/shell_delivery), under the same marks as a solid of Opus's: its commands, its report, its floor."""
    from meshpipeline.engines import shell_delivery as SD
    from meshpipeline.engines import shell_run as SR

    for f in sorted(work.iterdir()):
        if f.is_file():
            shutil.copyfile(f, ws / f.name)
    rec = SR.read(ws)
    if not SD.deliver(ws, rec, target=rec.get("target")):
        raise RuntimeError("the sheet's files are not all there")
    figures = json.loads((ws / "quality.json").read_text(encoding="utf-8"))
    figures["fea"] = {**(figures.get("fea") or {}), "made_by": "engineer", "exports": rec.get("exports") or {},
                      "floor": dict(floor_check or {})}
    figures["engineer"] = {"controls": controls, "report": report, "panel": dict(panel or {})}
    (ws / "quality.json").write_text(json.dumps(figures, indent=1, default=float), encoding="utf-8")
    (ws / "gmsh_spec.json").write_text(json.dumps({
        "made_by": "Opus", "element_order": 1, "shell": True, "controls": controls,
        "what": "the commands Opus built this mesh with; not an engines/gmsh/driver spec"}, indent=1, default=str),
        encoding="utf-8")
    return figures


def _write_plane(ws: Path, work: Path, *, controls: list[dict], report: str, floor_check: Mapping | None,
                 panel: Mapping | None) -> dict:
    """A 2D model delivered (engineer/routes/plane_fea): its mesh.msh and Abaqus deck, in metres, with the figures the
    gates and the result read."""
    from meshpipeline.contracts.quality_limits import FEA_SCALED_JACOBIAN_LIMIT
    from meshpipeline.engineer.routes import plane_fea as PL

    for name in (PL.MSH, PL.DECK):
        shutil.copyfile(work / name, ws / name)
    rec, facts = _read_json(work / PL.RECORD), _read_json(work.parent / "mesh_facts.json")
    q = facts.get("quality") or {}
    bad, low = int(q.get("inverted") or 0), int(q.get("under_limit") or 0)
    n = int(facts.get("elements") or 0)
    figures = {
        "cells": n, "nodes": int(facts.get("nodes") or 0), "element_order": int(rec.get("order") or 1),
        "min_sicn": q.get("min"), "sicn_low_fraction": round(low / n, 6) if n else 1.0,
        "fatal": [f"{bad} inverted element(s) (Jacobian not above zero)"] if bad else [], "quality_bar": "fea",
        "shape_limit": FEA_SCALED_JACOBIAN_LIMIT, "sicn_floor": FEA_SCALED_JACOBIAN_LIMIT, "elements_under_floor": low,
        "bounds": rec.get("bounds_m"), "groups": {"free": "free", **{g["name"]: "free" for g in rec.get("groups") or []}},
        "default_group": "free", "default_group_used": True, "deck": {"path": PL.DECK},
        "fea_min_scaled_jacobian": q.get("min"), "fea_inverted": bad,
        "fea": {"made_by": "engineer", "quality": {"fea_min_scaled_jacobian": q.get("min"), "fea_inverted": bad},
                "exports": {}, "floor": dict(floor_check or {}), "plane": rec},
        "engineer": {"controls": controls, "report": report, "panel": dict(panel or {})}}
    (ws / "quality.json").write_text(json.dumps(figures, indent=1, default=float), encoding="utf-8")
    (ws / "gmsh_spec.json").write_text(json.dumps({
        "made_by": "Opus", "element_order": figures["element_order"], "dimensionality": "2D", "controls": controls,
        "what": "the commands Opus built this mesh with; not an engines/gmsh/driver spec"}, indent=1, default=str),
        encoding="utf-8")
    return figures


def write_delivery(ws: Path, mesh_mm: Path, *, controls: list[dict], report: str, floor_check: Mapping | None = None,
                   panel: Mapping | None = None, named: list[Mapping] | None = None, solver_files: bool = True) -> dict:
    """The delivered engineer mesh (millimetres) as the gmsh route's files in the workspace, in metres: mesh.msh on
    the CAD's face tags, the decks (mesh.inp, .bdf, .cdb), quality.json with the figures the gates and the result read,
    and gmsh_spec.json. `named`: the faces the user named with a role (named_roles) - each group of that name carries
    its role in quality.json's groups, every other group is "free". `solver_files` False: the mesh is only checked
    (pipeline/delivery_checks), so the files no check reads (.bdf, .cdb, .unv) are not written. Returns quality.json's
    figures."""
    import gmsh
    import numpy as np

    from meshpipeline.cad.part_name import in_a_deck
    from meshpipeline.contracts.mesh_units import COMPLETED_MESH_UNIT
    from meshpipeline.contracts.quality_limits import FEA_SCALED_JACOBIAN_LIMIT
    from meshpipeline.engineer.routes.plane_fea import WORK as PLANE_WORK
    from meshpipeline.engines import fea_grading as FG
    from meshpipeline.engines import fea_quality, fea_writers
    from meshpipeline.engines.gmsh import driver as D
    from meshpipeline.engines.gmsh import fea_region_tools as RT
    from meshpipeline.engines.gmsh.abaqus_deck import KINDS, non_tet
    if mesh_mm.parent.name == PLANE_WORK:
        return _write_plane(ws, mesh_mm.parent, controls=controls, report=report, floor_check=floor_check, panel=panel)
    if mesh_mm.parent.name == SHEET_WORK:
        return _write_sheet(ws, mesh_mm.parent, controls=controls, report=report, floor_check=floor_check, panel=panel)

    mesh_progress.report({"key": "writing", "label": "writing"})
    source = in_a_deck(str(_read_json(mesh_mm.parent / "job.json").get("file") or ""))
    started = not gmsh.isInitialized()
    if started:
        gmsh.initialize(["-noenv"], interruptible=False)
    try:
        gmsh.option.setNumber("General.Terminal", 0)
        gmsh.model.add("engineer_delivery")
        gmsh.merge(str(mesh_mm))
        gmsh.model.mesh.affineTransform([1e-3, 0, 0, 0, 0, 1e-3, 0, 0, 0, 0, 1e-3, 0])
        gmsh.option.setNumber("Mesh.SaveAll", 1)
        gmsh.write(str(ws / "mesh.msh"))
        gmsh.model.remove()
    finally:
        if started and gmsh.isInitialized():
            gmsh.finalize()
    mesh, cad = RT.load_run(ws)
    # hexahedra, prisms or pyramids beside (or instead of) tetrahedra: the engineer's hex route (abaqus_deck.KINDS)
    mixed = non_tet(mesh)
    groups, part_sets = named_groups(controls, mesh)
    try:
        RT.write_msh(mesh, cad, None, keep_model=True)
        for name, g in groups.items():
            if g.get("faces"):
                # a named face group is a physical group: the deck writes it as a *SURFACE and *NSET alias
                gmsh.model.addPhysicalGroup(2, [int(f[5:]) for f in g["faces"]], name=name)
        try:
            deck = D._write_deck(gmsh, ws, discrete=False, source=source, by_tag=True)
        except Exception as exc:  # noqa: BLE001 - a mixed mesh's deck that cannot be written is said; the other files go
            if not mixed:
                raise
            (ws / "mesh.inp").unlink(missing_ok=True)
            deck = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        # (an assembly's gmsh files are written with its solver files, from the same parted mesh: _assembly_files)
        parted = not mixed and len(np.unique(np.asarray(mesh.element_volume))) > 1
        unv = {} if parted or not solver_files else _unv(gmsh, ws, controls, groups)
        if not parted:
            _msh(gmsh, ws, mesh, groups)
        if mixed:
            # gmsh's minSICN over every element kind (an extra figure in quality.json; the shape limit reads the
            # scaled Jacobian below)
            _types, tag_blocks, _n = gmsh.model.mesh.getElements(3)
            tags = np.concatenate([np.asarray(t, dtype=np.int64) for t in tag_blocks]) if len(tag_blocks) \
                else np.zeros(0, dtype=np.int64)
        else:
            etype = 11 if np.asarray(mesh.elements).shape[1] == 10 else 4
            tags, _n = gmsh.model.mesh.getElementsByType(etype)
        q = np.asarray(gmsh.model.mesh.getElementQualities(list(tags), "minSICN"), float) if len(tags) \
            else np.zeros(0)
        bounds = D._final_node_bounds(gmsh)
    finally:
        if gmsh.isInitialized() and gmsh.model.list():
            gmsh.model.remove()
        if cad is not None:
            cad.close()
        elif gmsh.isInitialized():
            gmsh.finalize()
    if mixed:
        order = 2 if any(KINDS[n].quadratic for n in np.unique(mesh.element_nodes).tolist()) else 1
    else:
        order = 2 if np.asarray(mesh.elements).shape[1] == 10 else 1
    # THE SHAPE LIMIT (#1130, 16 Dec): the corner scaled Jacobian, one limit for 4- and 10-node tets
    floor = FEA_SCALED_JACOBIAN_LIMIT
    if part_sets and (ws / "mesh.inp").is_file():
        # a named group of parts: an element set of the parts' element sets (Abaqus and CalculiX take a set by name)
        with open(ws / "mesh.inp", "a", encoding="ascii", newline="\n") as fh:
            for name, sets in part_sets.items():
                fh.write(f"*ELSET, ELSET={name}\n" + ", ".join(sets) + "\n")
    exports = fea_writers.write_all(ws, mesh, cad_names=deck.get("cad_face_names") or {},
                                    units=str(COMPLETED_MESH_UNIT.value), source=source, groups=groups) if solver_files else {}
    if unv:
        exports["unv"] = unv
    assembly = None
    if len(np.unique(np.asarray(mesh.element_volume))) > 1:
        # AN ASSEMBLY: every part its own set and property, every face Part_k_Face_j, the joints as set_joints says
        # (fea_assembly_deck); the one-mesh files above stand when that cannot be written, and say why
        assembly, deck, exports = _assembly_files(ws, mesh, controls, groups, deck, exports, source=source,
                                                  mixed=mixed, units=str(COMPLETED_MESH_UNIT.value), others=solver_files)
        _joined_said(assembly, (panel or {}).get("part_names") or {}, (panel or {}).get("parts_through", ()))
    mesh_progress.report({"key": "measured", "label": "measured"})
    try:
        shape = fea_quality.measure(mesh)
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: gmsh minSICN stands in for the count, said
        logger.warning("engineer: the solver shape measures were not taken (%s)", type(exc).__name__)
        shape = {"error": f"the solver shape measures could not be taken ({type(exc).__name__}: {exc}); the "
                          f"counts read gmsh minSICN instead"[:300]}
    # fea.md R1: the size jumps are judged against the growth this build set, not the rules plan's
    growth = build_growth(controls)
    if mixed:
        jump, _edges = _mixed_sizes(mesh, FG, growth)
    else:
        ix = RT._Ix(mesh)
        jump = FG.size_jumps(ix.X, ix.C, limit=growth)
    # elements past the shape limit: the corner scaled Jacobian under it (fea_quality.measure's count)
    over = (shape.get("over_limit") or {}).get("fea_min_scaled_jacobian")
    n_el, low = int(len(mesh.elements)), int(over) if over is not None else int((q < floor).sum())
    fatal = [f"{shape['fea_inverted']} inverted element(s) (Jacobian not above zero)"] if shape.get("fea_inverted") \
        else []
    if not fatal and shape.get("error") and len(q) and float(q.min()) <= 0.0:
        fatal = [f"{int((q <= 0.0).sum())} inverted element(s) (gmsh minSICN not above zero)"]
    figures = {
        # (a contact's or a tie's two sides have their own nodes in every file: counted as the files hold them)
        "cells": n_el, "nodes": int((assembly or {}).get("nodes") or len(mesh.node_ids)), "element_order": order,
        "min_sicn": round(float(q.min()), 4) if len(q) else 0.0,
        "sicn_low_fraction": round(low / n_el, 6) if n_el else 1.0,
        # the shape limit and the elements past it (`sicn_floor`: the same value, for old readers)
        "fatal": fatal, "quality_bar": "fea", "shape_limit": floor, "sicn_floor": floor, "elements_under_floor": low,
        "bounds": bounds, "groups": {"free": "free", **_group_roles(groups, named)}, "default_group": "free",
        "default_group_used": True,
        "deck": deck, **({"fea_size_jump": jump} if jump else {}),
        **{k: shape.get(k) for k in ("fea_min_scaled_jacobian", "fea_max_jacobian_ratio", "fea_max_aspect_ratio",
                                     "fea_min_dihedral_deg", "fea_max_dihedral_deg", "fea_inverted") if k in shape},
        # only an invalid element fails an engineer mesh (gmsh_runner.quality_shortfalls, #1130). The engineer ran
        # its final check inside its loop; `floor` says what it found - elements past the shape limit it tried to
        # fix and could not, told to the user in the report ("one bad spot never ends a run")
        "fea": {"made_by": "engineer", "quality": shape, "exports": exports, "floor": dict(floor_check or {}),
                # the parts, how each pair is joined, every joint as written and the open-joint check
                **({"assembly": assembly} if assembly is not None else {})},
        "engineer": {"controls": controls, "report": report, "panel": dict(panel or {})},
        **({"gap_to_cad": dict((panel or {}).get("gap_to_cad") or {})} if (panel or {}).get("gap_to_cad") else {}),
    }
    (ws / "quality.json").write_text(json.dumps(figures, indent=1, default=float))
    # THE BUNDLE'S gmsh_spec.json IS OPUS'S OWN RECORD (clean-out fea R2, 20 Dec): the commands it built this mesh
    # with, as it set them - not a made-up driver spec (one size and "optimize") that would not remake this mesh
    (ws / "gmsh_spec.json").write_text(json.dumps({
        "made_by": "Opus", "element_order": order, "controls": controls,
        "what": "the commands Opus built this mesh with on Hexera's gmsh route; not an engines/gmsh/driver spec"},
        indent=1, default=str))
    return figures


def _joined_said(assembly: dict, names: Mapping[str, str], through: Sequence[Mapping] | None = ()) -> None:
    """THE USER'S LIST OF HOW THE PARTS ARE JOINED in the files they get (22 Dec 2026: a bolted joint came out glued and
    nobody said so), onto the assembly's record: its rows with the parts' names, and a plain sentence for each. A mesh it
    could not be measured on, and parts that meet nowhere, are told as that. `through`: the parts whose meshes go through each
    other (engineer/parts_through), first in the list; None: it was not measured."""
    from meshpipeline.engines import fea_joined as FJ

    rows = FJ.with_names(assembly.get(FJ.ROWS) or [], names)
    lines = FJ.said(rows) or ["No part touches another one or is joined to it in this mesh: each is on its own."
                              if FJ.ROWS in assembly else "How the parts are joined in this mesh could not be measured."]
    for name in assembly.get("one_mesh_files") or [] if any(r["joined"] in (FJ.TIED, FJ.CONTACT) for r in rows) else []:
        lines.insert(0, f"In {name} the parts share their nodes wherever they touch, as one glued piece: its ties and contacts "
                        "could not be written.")
    if assembly.get("written") != "assembly" and any(r.get("not_as_asked") for r in rows):
        lines.append("The contacts and ties could not be written, so every file holds the parts as one mesh."
                     if assembly.get("error") else "Contacts and ties are written for tetrahedra only, and this mesh holds "
                     "other elements, so every file holds the parts as one mesh.")
    lines[:0] = ["Whether parts go through each other in this mesh could not be measured."] if through is None \
        else FJ.through_said(through, names)
    assembly.update({FJ.ROWS: rows, "joined_said": lines, **({"through": list(through)} if through else {})})


def joined_said(ws: str | Path) -> list[str]:
    """How the parts are joined in the delivered mesh, a plain sentence each, read from the delivery's own files; [] for a
    single part or a run that is not the engineer's."""
    asm = (_read_json(Path(ws) / "quality.json").get("fea") or {}).get("assembly") or {}
    return [str(x) for x in asm.get("joined_said") or []]


#: over the list of how the parts are joined, under Opus's message
JOINED_TITLE = "How the parts are joined in this mesh:"


def keep_report(ws: str | Path, report: str) -> None:
    """What the run's closing message is made of (application/pipeline_run._engineer_said): Opus's report on the delivered mesh
    and, under it, the list of how its parts are joined, whatever the report says of them."""
    from meshpipeline.contracts.user_notes import JOINED, drop_remark, record_remark
    record_remark(ws, report, by="mesh_engineer", whole=True, lines=True, of_mesh=True)
    lines = joined_said(ws)
    if lines:
        record_remark(ws, "\n".join([JOINED_TITLE, *(f"- {x}" for x in lines)]), by=JOINED, whole=True, lines=True, of_mesh=True)
    else:
        drop_remark(ws, by=JOINED)


#: millimetres per unit of the delivered mesh, by its unit
_MM_PER = {"m": 1000.0, "mm": 1.0}
#: what the files are when an assembly's own files cannot be written
_ONE_MESH = ("mesh.inp, .bdf, .cdb and .msh are the one-mesh files: the parts share their nodes where they touch, each "
             "part an element set (Volume_k), no contact or tie")


def _assembly_files(ws: Path, mesh, controls: list[dict], groups: dict, deck: dict, exports: dict, *, source: str,
                    mixed: bool, units: str, others: bool = True) -> tuple[dict, dict, dict]:
    """An assembly's mesh.inp, .bdf, .cdb and .msh (and the .unv asked for) from one prepared mesh
    (engines/fea_engineer_joints.write), written aside and moved over the one-mesh files only once written. Returns (quality.json's fea.assembly, the deck's
    record, the exports). LOCAL FIX, NEVER FATAL: a writer that fails leaves the one-mesh file it would have
    replaced, and the reason is said."""
    import tempfile

    from meshpipeline.engines import fea_engineer_joints as J

    mm = _MM_PER.get(units, 1000.0)
    if mixed:
        return ({"written": "one mesh", "words": "the parts hold hexahedra, prisms or pyramids and the assembly files "
                                                 "(per-part sets, contact, ties) take tetrahedra only, so " + _ONE_MESH,
                 **_as_one(mesh, controls, mm)}, deck, exports)
    tmp = Path(tempfile.mkdtemp(prefix=".assembly_", dir=ws))
    try:
        got = J.write(tmp, mesh, controls, groups=groups, units=units, source=source,
                      mm_per_unit=mm, unv=others and _unv_asked(controls), others=others)
        out = dict(exports)
        said, whole = [], []
        for solver, name in (("nastran", "mesh.bdf"), ("ansys", "mesh.cdb")) if others else ():
            rec = got["exports"].get(solver) or {}
            if "error" in rec or not (tmp / name).is_file():
                # this solver's assembly file failed: its one-mesh file stays, said
                out[solver] = {**dict(exports.get(solver) or {}), "assembly_error": rec.get("error") or "not written"}
                said.append(f"the assembly's {name} could not be written ({rec.get('error') or 'not written'}); "
                            f"{name} is the one-mesh file")
                whole.append(name)
                continue
            os.replace(tmp / name, ws / name)
            out[solver] = rec
        os.replace(tmp / "mesh.inp", ws / "mesh.inp")
        msh = got["msh"]
        if "error" in msh:
            said.append(f"the assembly's mesh.msh could not be written ({msh['error']}); mesh.msh is the one-mesh file: "
                        "the parts share their nodes where they touch")
            whole.append("mesh.msh")
            out.update(_glued(ws, mesh, controls, groups))
        else:
            os.replace(tmp / "mesh.msh", ws / "mesh.msh")
            if "sides" in msh:
                os.replace(tmp / "mesh.unv", ws / "mesh.unv")
                out["unv"] = {"file": "mesh.unv", "units": units, **_unv_names(groups),
                              **({"joint_sides": msh["sides"]} if msh["sides"] else {})}
        asm = {**got["assembly"], "written": "assembly", **({"notes": got["assembly"]["notes"] + said, "one_mesh_files": whole} if said else {})}
        return asm, got["deck"], out
    except Exception as exc:  # noqa: BLE001 - the one-mesh files written above stand; the reason is said
        logger.warning("engineer: the assembly files were not written (%s)", type(exc).__name__)
        return ({"written": "one mesh", "error": f"{type(exc).__name__}: {exc}"[:300],
                 "words": f"the assembly files could not be written ({type(exc).__name__}: {str(exc)[:160]}), so "
                          + _ONE_MESH, **_as_one(mesh, controls, mm)}, deck, {**exports, **_glued(ws, mesh, controls, groups)})
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _as_one(mesh, controls: list[dict], mm: float) -> dict:
    """How the parts are joined in files that hold them as one mesh (fea_engineer_joints.one_mesh). Never fatal."""
    from meshpipeline.engines import fea_engineer_joints as J
    try:
        return J.one_mesh(mesh, controls, mm_per_unit=mm)
    except Exception as exc:  # noqa: BLE001 - said in the record; the files stand
        logger.warning("engineer: how the parts are joined was not measured (%s)", type(exc).__name__)
        return {"notes": [f"how the parts are joined in the mesh was not measured ({type(exc).__name__}: {str(exc)[:160]})"]}


def _glued(ws: Path, mesh, controls: list[dict], groups: dict[str, dict]) -> dict:
    """mesh.msh (and the .unv asked for) of the one mesh an assembly is built as, for one whose own gmsh files could not be
    written. Returns the exports' rows. Never raises: without them the solver files stand."""
    import gmsh

    from meshpipeline.engines.gmsh import fea_region_tools as RT
    started = not gmsh.isInitialized()
    try:
        RT.write_msh(mesh, None, None, keep_model=True)
        for name, g in groups.items():
            if g.get("faces"):
                gmsh.model.addPhysicalGroup(2, [int(f[5:]) for f in g["faces"]], name=name)
        unv = _unv(gmsh, ws, controls, groups)
        _msh(gmsh, ws, mesh, groups)
        gmsh.model.remove()
        return {"unv": unv} if unv else {}
    except Exception as exc:  # noqa: BLE001 - said in the record; the solver files stand
        logger.warning("engineer: the one mesh's gmsh files were not written (%s)", type(exc).__name__)
        return {"msh": {"error": f"{type(exc).__name__}: {exc}"[:300]}}
    finally:
        if started and gmsh.isInitialized():
            gmsh.finalize()


def _unv_asked(controls: list[dict]) -> bool:
    return "unv" in {str(f).lower() for c in controls if c.get("op") == "exports" for f in c.get("formats") or []}


def _unv(gmsh, ws: Path, controls: list[dict], groups: dict[str, dict] | None = None) -> dict:
    """mesh.unv (I-DEAS universal: Salome, Code_Aster, FEMAP, NX read it) from the model as delivered, its named
    groups as groups - faces and parts both (a part group is added as a volume group here, after the decks are
    written, so they are unchanged) - when an exports command asks for it; {} otherwise. A file gmsh cannot write is
    said, never fatal."""
    if not _unv_asked(controls):
        return {}
    try:
        for name, g in (groups or {}).items():
            if g.get("volumes"):
                gmsh.model.addPhysicalGroup(3, [int(v) for v in g["volumes"]], name=name)
        gmsh.option.setNumber("Mesh.SaveGroupsOfNodes", 1)
        gmsh.option.setNumber("Mesh.SaveAll", 0)
        gmsh.write(str(ws / "mesh.unv"))
        return {"file": "mesh.unv", "units": "m", **_unv_names(groups or {})}
    except Exception as exc:  # noqa: BLE001 - the other files stand
        (ws / "mesh.unv").unlink(missing_ok=True)
        return {"error": f"{type(exc).__name__}: {exc}"[:300]}


def _msh(gmsh, ws: Path, mesh, groups: dict[str, dict]) -> None:
    """mesh.msh from the model as delivered, by the names the deck gives (22 Dec 2026: every download says the same thing):
    its faces (Face_k), its solids when there are several (Volume_k) and the named groups, faces and parts both. Written
    after the deck and the .unv, whose own names these are not."""
    import numpy as np

    have = {gmsh.model.getPhysicalName(d, t) for d, t in gmsh.model.getPhysicalGroups()}
    vols = sorted({int(v) for v in np.asarray(mesh.element_volume).tolist()})
    named = [*((3, f"Volume_{k}", [v]) for k, v in enumerate(vols, start=1) if len(vols) > 1),
             *((3, name, [int(v) for v in g["volumes"]]) for name, g in groups.items() if g.get("volumes")),
             *((2, f"Face_{int(t)}", [int(t)]) for t, rows in sorted((mesh.faces or {}).items()) if len(rows))]
    for dim, name, tags in named:
        if name not in have:
            gmsh.model.addPhysicalGroup(dim, tags, name=name)
    gmsh.option.setNumber("Mesh.SaveAll", 0)
    gmsh.write(str(ws / "mesh.msh"))


#: code_aster reads a .unv group name to its first 8 characters ("fixed_end" is "fixed_en" there, with an alarm);
#: Salome, FEMAP and NX read the whole name. Seen 18 Dec running the delivered mesh.unv in code_aster 17.4.
ASTER_NAME_CHARS = 8


def _unv_names(groups: dict[str, dict]) -> dict:
    """The .unv record's words on group names code_aster cuts: {} when every name fits, else
    {"code_aster_names": {name: cut}, "note": words} - and the names that would read as one there."""
    cut = {n: n[:ASTER_NAME_CHARS] for n in groups if len(n) > ASTER_NAME_CHARS}
    if not cut:
        return {}
    seen: dict[str, list[str]] = {}
    for n in groups:
        seen.setdefault(n[:ASTER_NAME_CHARS], []).append(n)
    clash = [v for v in seen.values() if len(v) > 1]
    note = ("code_aster reads group names in mesh.unv to 8 characters: "
            + ", ".join(f"{n} is {c}" for n, c in cut.items()) + " there (Salome, FEMAP and NX read the whole name)")
    if clash:
        note += "; " + "; ".join(" and ".join(v) + f" read as one group ({v[0][:ASTER_NAME_CHARS]})" for v in clash) \
            + " - give them names that differ in the first 8 characters for code_aster"
    return {"code_aster_names": cut, "note": note}


def _group_roles(groups: Mapping[str, Any], named: list[Mapping] | None) -> dict[str, str]:
    """{group: role} of the delivered face groups: the role the user gave that name, else "free" (a group of Opus's own)."""
    roles = {deck_name(n.get("name")): str(n.get("role") or "free") for n in named or [] if isinstance(n, Mapping)}
    return {name: roles.get(name, "free") for name, g in groups.items() if g.get("faces")}


def deck_name(raw: Any) -> str:
    """A group's name as the solver files carry it (letters, digits, _; starting with a letter)."""
    name = "".join(ch if (ch.isascii() and (ch.isalnum() or ch == "_")) else "_" for ch in str(raw or "").strip())[:60]
    name = name or "group"
    return name if name[0].isalpha() else "G_" + name


# ------------------------------------------------------------------------------- the faces the user named with a role
#: THE FACES THE USER NAMED WITH A ROLE (19 Dec, Areen: every mesh goes through Opus): a support, load or contact the
#: user named in the chat before the plan (the intake's patches: their own name and its role, no faces) is Opus's to
#: place - it reads their words, picks and the part, and keeps each as a named group in the solver files (set_group).
#: The roles in the user's words
ROLE_WORDS = {"fixed": "a support (held fixed)", "load": "a load", "contact": "a contact face", "free": "a free face"}


def named_roles(state: Mapping | None) -> list[dict[str, str]]:
    """The faces the user named with a role, [{"name", "role"}] in the order said, each name once (the run's state or
    the session's intake_patches)."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for p in (state or {}).get("intake_patches") or []:
        if not isinstance(p, Mapping):
            continue
        name = str(p.get("name") or "").strip()
        if name and name not in seen:
            seen.add(name)
            out.append({"name": name, "role": str(p.get("type") or p.get("role") or "").strip()})
    return out


def named_said(named: list[Mapping]) -> str:
    """The line that tells Opus the user's named faces ("" for none): it places them and keeps each as a group."""
    if not named:
        return ""
    rows = []
    for n in named:
        role = str(n.get("role") or "")
        row = f'"{n["name"]}" - {ROLE_WORDS.get(role, role or "named")}'
        if deck_name(n["name"]) != n["name"]:
            row += f" (in the files as {deck_name(n['name'])})"
        rows.append(row)
    return ("\n[The user named these places with a role (their own names): " + "; ".join(rows) + ". Keep each as a "
            "named group in the solver files with set_group under exactly that name, on the faces they mean: their "
            "words and picks say which - look at the part to find them, and ask in your reply only when you cannot "
            "tell. Loads and supports are applied by the user in their own solver: never make up a value for one.]")


#: the places a group can sit on (faces, parts; on the shell route also CAD edges and hole rims)
GROUP_PLACES = ("faces", "parts", "edges", "holes")


def with_named_check(check: Any, named: list[Mapping]) -> Any:
    """The build's final check with the named groups' rows added (named_misses on its commands and what it made): the
    check itself when nothing was named. One wrapper for every run that names faces - a single run, a study or family
    worker (application/study_workers)."""
    if not named:
        return check

    def checked(rec: Mapping, facts: Mapping) -> list[dict]:
        return [*(check(rec, facts) if check is not None else []),
                *named_misses(named, list(rec.get("controls") or []), list(rec.get("applied") or []))]
    return checked


def named_misses(named: list[Mapping], controls: list[Mapping], applied: list[Mapping] | None = None) -> list[dict]:
    """The final check's rows for a build that lacks a group the user named: one per name with no set_group on a place
    (faces, parts, edges, holes) under it - and, when the build says which groups it made (its applied rows), none of
    them made. [] when every one is there."""
    have = {deck_name(c.get("name")) for c in controls or []
            if isinstance(c, Mapping) and c.get("op") == "group" and any(c.get(k) for k in GROUP_PLACES)}
    rows = [r for r in applied or [] if isinstance(r, Mapping) and r.get("op") == "group" and r.get("name")]
    if rows:
        have &= {deck_name(r.get("name")) for r in rows if r.get("done")}
    return [{"what": f'the group the user named "{n["name"]}" is not in the solver files (set_group)',
             "measured": 0, "floor": 1, "op": ">=", SAID_ONLY: True}
            for n in named if deck_name(n["name"]) not in have]


def named_groups(controls: list[dict], mesh) -> tuple[dict[str, dict], dict[str, list[str]]]:
    """The engineer's group commands (set_group) as the writers take them: ({name: {"faces": [Face_k...]} or
    {"volumes": [tag...]}}, {name: the deck's element sets of its parts}). A later group of the same name wins; a
    name is made a deck name (letters, digits, _)."""
    import numpy as np

    vols = sorted({int(v) for v in np.asarray(mesh.element_volume).tolist()})
    groups: dict[str, dict] = {}
    part_sets: dict[str, list[str]] = {}
    for c in controls:
        if c.get("op") != "group":
            continue
        name = deck_name(c.get("name"))
        if c.get("faces"):
            groups[name] = {"faces": [f"Face_{int(str(f)[1:])}" for f in c["faces"]]}
            part_sets.pop(name, None)
        elif c.get("parts"):
            tags = [int(str(p)[1:]) for p in c["parts"] if int(str(p)[1:]) in vols]
            if tags:
                groups[name] = {"volumes": tags}
                part_sets[name] = (["solid"] if len(vols) == 1
                                   else [f"Volume_{vols.index(t) + 1}" for t in tags])
    return groups, part_sets


def build_growth(controls: list[dict]) -> float:
    """The growth per element layer the engineer's build set (its last `growth` op), else the sizes' default
    (engineer/gmsh_sizes.DEFAULT_GROWTH) - as engineer/gmsh_sizes reads it."""
    from meshpipeline.engineer.gmsh_sizes import DEFAULT_GROWTH

    rates = [c.get("rate") for c in controls if c.get("op") == "growth"]
    try:
        return float(rates[-1]) if rates else DEFAULT_GROWTH
    except (TypeError, ValueError):
        return DEFAULT_GROWTH


def _mixed_sizes(mesh, FG, growth: float | None = None) -> tuple[dict, Any]:
    """(the size-jump figures over the tetrahedra, the corner edge lengths of every element) of a mesh holding
    hexahedra, prisms or pyramids (the region tools' rows are for tetrahedra only)."""
    import numpy as np

    from meshpipeline.engines.gmsh.abaqus_deck import EDGES, KINDS

    ids = np.asarray(mesh.node_ids, np.int64)
    row = np.full(int(ids.max()) + 1, -1, np.int64)
    row[ids] = np.arange(len(ids))
    X = np.asarray(mesh.xyz, float)
    el = np.asarray(mesh.elements, np.int64)
    en = np.asarray(mesh.element_nodes, np.int64)
    lengths = [np.zeros(0)]
    tets = [np.zeros((0, 4), np.int64)]
    for n, kind in KINDS.items():
        c = row[el[en == n][:, :kind.corners]]
        if not len(c):
            continue
        lengths.extend(np.linalg.norm(X[c[:, a]] - X[c[:, b]], axis=1) for a, b in EDGES[kind.family])
        if kind.family == "tet":
            tets.append(c)
    t = np.concatenate(tets)
    return (FG.size_jumps(X, t, limit=growth) if len(t) else {}), np.concatenate(lengths)


#: what the engineer's build makes, by the element kind it set (op "elements"), for the run box's engine row
_MAKES = {"hexahedra": "Hex mesh (hexahedra where the part is made of blocks)",
          "hexahedra_by_splitting": "Hex mesh (all hexahedra)"}
OP_ENGINE = "engineer:engine"


def engine_chosen(session: Any) -> tuple[str, str]:
    """The engine the engineer settled on and why, for the run box's "Choosing the engine": what it makes, and the
    engineer's own reason when it gave one (set_engine's `meaning`, through the words guard), else what the engine is
    good at. Read when its first build starts - before that there is none, and nothing is said."""
    from meshpipeline.contracts import narration as N
    from meshpipeline.contracts.display_names import MESH_ENGINE_WHY
    from meshpipeline.engineer import mesh_as as MA

    try:
        parts = [str(p["id"]) for p in session._ensure_scene().facts.get("parts") or []]
    except Exception:  # noqa: BLE001 - no part read: the commands' own words
        parts = []
    kinds = [str(c.get("kind") or "") for c in session.s.get("controls") or [] if c.get("op") == "elements"]
    controls = session.s.get("controls") or []
    if plane := MA.plane(controls, parts):
        name = "Flat 2D mesh, " + MA.KINDS[plane].split(", ")[-1]
    elif MA.thin(controls, parts):
        name = "Thin-sheet mesh" if MA.word(controls, parts or ["P0"]) == MA.SHEET else "Thin-sheet and solid mesh"
    else:
        name = _MAKES.get(kinds[-1] if kinds else "", "Tetrahedral mesh")
    why = N.plain(N.model_note(str(session.t.get("engine_meaning") or ""))) or MESH_ENGINE_WHY["gmsh"]
    return name, why.rstrip(".")


def _read_json(path: Path) -> dict:
    try:
        got = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def is_engineer_workspace(ws: str | Path) -> bool:
    """A run the engineer delivered (its quality.json says so)."""
    try:
        q = json.loads((Path(ws) / "quality.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return False
    return (q.get("fea") or {}).get("made_by") == "engineer"


def _delivery_floor(ws: str | Path) -> dict:
    """The delivered engineer mesh's floor record (engines/fea_engineer.drive_with: `floor`), read from the delivery's
    own files - FEA's quality.json or CFD's mesh_quality.json; {} on a run that is not the engineer's."""
    from meshpipeline.engines.cfd_engineer import MARK_KEY
    if str(ws or "") in ("", "."):
        return {}
    for name, key in (("quality.json", "fea"), ("mesh_quality.json", MARK_KEY)):
        path = Path(ws) / name
        if not path.is_file():
            continue
        try:
            q = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 - a file that cannot be read says nothing of a review
            logger.info("engineer: %s was not read for its review mark", path, exc_info=True)
            continue
        mark = (q.get(key) or {}) if isinstance(q, dict) else {}
        if mark.get("made_by") != "engineer":
            continue
        floor = mark.get("floor")
        return dict(floor) if isinstance(floor, dict) else {}
    return {}


def unreviewed_said(ws: str | Path) -> str:
    """The plain line of a delivered engineer mesh that went out NOT reviewed (any mesh Opus did not look at and decide
    on with the checker's verdict: engineer/session.reviewed / _unreviewed), read from the delivery's own files - FEA's
    quality.json or CFD's mesh_quality.json; "" for a reviewed mesh or a run that is not the engineer's."""
    floor = _delivery_floor(ws)
    if floor.get("reviewed") is False:
        return str((floor.get("unreviewed") or {}).get("said") or "This mesh was not reviewed.")
    return ""


def unmet_said(ws: str | Path) -> dict:
    """What Opus's own checker found not met on the mesh it delivered anyway (engineer/session.unmet_of: {"asks":
    {"total", "missed"}, "lines": [plain sentence]}), read from the delivery's own files; {} when nothing is open or
    the run is not the engineer's (wave 7 end_to_end R1)."""
    unmet = _delivery_floor(ws).get("unmet")
    return dict(unmet) if isinstance(unmet, dict) and unmet.get("lines") else {}


def engineer_results(ws: str | Path) -> dict | None:
    """The result block of a mesh the engineer delivered (the viewer's `fea`): the panel's numbers from the record
    (count, kind and order, worst element and how many under the floor, size range, growth), the check's rows and
    the solver files. None when this is not the engineer's run."""
    try:
        q = json.loads((Path(ws) / "quality.json").read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    fea = q.get("fea") or {}
    if fea.get("made_by") != "engineer":
        return None
    from meshpipeline.contracts import element_names as EN
    from meshpipeline.contracts.decision_record import limit_met
    from meshpipeline.contracts.mesh_units import COMPLETED_MESH_UNIT, export_units_words
    from meshpipeline.engines.verdict_limits import words

    panel = dict((q.get("engineer") or {}).get("panel") or {})
    cells = int(panel.get("elements") or q.get("cells") or 0)
    order = int(panel.get("order") or q.get("element_order") or 1)
    kinds = list(EN.counted(q))
    noun = "tets" if kinds == ["tetrahedra"] else kinds[0] if len(kinds) == 1 else "elements"
    element_words = f"{'quadratic' if order > 1 else 'linear'} {noun}"
    from meshpipeline.contracts.quality_limits import FEA_SCALED_JACOBIAN_LIMIT

    # THE SHAPE LIMIT (#1130, 16 Dec): the corner scaled Jacobian, the same figure the chat's quality line, the build's
    # facts and the checklist read. Only an inverted element gates; elements past the limit are counted and said
    floor = FEA_SCALED_JACOBIAN_LIMIT
    worst = panel.get("worst_shape") if panel.get("worst_shape") is not None else q.get("fea_min_scaled_jacobian")
    rows = []
    for r in ({"key": "fea_inverted", "label": "Inverted elements", "op": "==", "limit": 0,
               "measured": q.get("fea_inverted")},
              {"key": "fea_min_scaled_jacobian", "label": "Worst scaled Jacobian (its corner shape, 1 is perfect)",
               "op": ">=", "limit": FEA_SCALED_JACOBIAN_LIMIT, "measured": q.get("fea_min_scaled_jacobian")}):
        ok = limit_met(r.get("measured"), str(r["op"]), r.get("limit")) if r.get("limit") is not None else None
        rows.append({**r, "ok": ok, "gating": r["key"] == "fea_inverted", "words": words(r)})
    met = (fea.get("floor") or {}).get("met", True)
    not_reviewed = unreviewed_said(ws)
    # an ask or a line Opus's own checker found not met is never a "pass" on the panel (wave 7 end_to_end R1)
    unmet = [str(x) for x in (unmet_said(ws).get("lines") or [])]
    from meshpipeline.engines import shell_delivery as SD
    if SD.is_shell(q):
        # A THIN SHEET OR A MIX: the sheet's own block (its limits, thickness and files), under Opus's delivery marks
        block = SD.results(ws, q, _read_json(Path(ws) / "fea_plan.json"))
        check = dict(block.get("check") or {})
        said = [w for w in ("" if met else (fea.get("floor") or {}).get("note") or "", not_reviewed, *unmet) if w]
        if said:
            check["outcome"] = "fail" if check.get("outcome") == "fail" else "note"
            check["words"] = " ".join([*said, str(check.get("words") or "")]).strip()
        return {**block, "made_by": "engineer", "check": check, "reviewed": not not_reviewed}
    return {
        "title": "FEA mesh", "made_by": "engineer", "elements": cells, "element_words": element_words,
        "summary": f"{cells:,} {element_words}, a solid mesh.",
        "typical_size_mm": panel.get("size_median_mm"),
        "panel": {"elements": cells, "nodes": panel.get("nodes"), "element_words": element_words, "worst_shape": worst,
                  "floor": floor,
                  "under_floor": panel.get("under_floor"), "worst_where": panel.get("worst_where") or {},
                  "size_min_mm": panel.get("size_min_mm"), "size_median_mm": panel.get("size_median_mm"),
                  "size_max_mm": panel.get("size_max_mm"), "growth_max": panel.get("growth_max")},
        "check": {"outcome": "pass" if met and not q.get("fatal") and not not_reviewed and not unmet else "note",
                  "rows": rows,
                  "words": " ".join(w for w in ("" if met else (fea.get("floor") or {}).get("note") or "",
                                                not_reviewed, *unmet) if w)},
        "reviewed": not not_reviewed,
        # an assembly: how its parts are joined in this mesh - the user's list, and every pair for the Mesh report
        **({"joined": {"lines": joined_said(ws), "pairs": (fea.get("assembly") or {}).get("joined") or []}}
           if joined_said(ws) else {}),
        "exports": fea.get("exports") or {},
        "units": {"mesh": COMPLETED_MESH_UNIT.value, "words": export_units_words()},
    }


# ---------------------------------------------------------------------------------------------------------- run
async def _say(publish: Any, text: str, op_id: str, quoted: list[str]) -> None:
    from meshpipeline.contracts import narration as N
    try:
        await N.asay(publish, text, op_id=op_id, quoted=quoted)
    except Exception:  # noqa: BLE001 - a line not shown never costs the run
        logger.info("fea engineer: a chat line was not published", exc_info=True)


class EngineerJob:
    """What one kind of job gives the engineer's run (engines/fea_engineer.drive_with): its purpose, the staged part
    it reads, the route that builds it, the final code check, the first words when nothing was said, how the chosen
    mesh is delivered, and the plain sentences when the part cannot reach the mesher. A run that built no mesh is said
    as facts (engineer/session.no_mesh_words), never a cause guessed per kind. FEA's below; CFD's in
    engines/cfd_engineer."""

    purpose = "fea"
    route_name = "gmsh"
    first_words = "Mesh this part for FEA."
    failure_marker = "fea_build_failed"
    picks_engine = True     # the engine is chosen as it designs (FEA); a CFD run's is settled before it starts
    #: the faces the user named with a role (named_roles; drive_with sets them for the run)
    named: list[dict[str, str]] = []
    #: whether the files other solvers read are written beside the mesh's own (other_files)
    solver_files = True
    no_part = ("The part's solid did not reach the mesher, so no mesh was made. Please upload the file again.")
    #: a plain fact, with no guessed cause or remedy (lead decision 4, wave 13)
    unreadable = UNREADABLE
    #: AN OPEN TRIANGLE FILE IS A FACT, AND OPUS'S TO SETTLE (Areen, 22 Dec: code never works round a failure by itself):
    #: it is read as its surface as it is, where it is open is a turn fact, and nothing is filled or wrapped unless Opus
    #: chose it (engineer/reread), in the talk or here
    triangles_open = ("[THE PART IS A TRIANGLE FILE THAT DOES NOT CLOSE, so it bounds no solid as it stands. Measured on it: "
                      "{facts}.{tried} Nothing was filled, wrapped or left out. What is done about it is yours to decide: "
                      "read_cad_again closes it (close fill, or close wrap at your distance_mm), a build stops there with "
                      "fix_spot and your own script open, ask_user asks. What you do to their file they are told, with its "
                      "numbers.]")
    #: ... and how one chosen before this run came out here, when it did not close it
    closing_failed = " Closing it as chosen before this run ({choice}) did not work here: {why}."
    #: A PART NOTHING COULD READ IS A STOP LIKE ANY OTHER (the pipeline, 22 Dec): Opus is asked, the run never ends first
    part_unread = ("[THE RUN STOPPED AT ITS FIRST STEP, reading the part: nothing is built yet, and nothing was read in its "
                   "place. failed_at: {stop}. read_cad_again reads the file another way ({settings}); a build made before one "
                   "of them works stops here again with this reason.]")

    def stage(self, ws: Path) -> dict | None:
        """FEA FROM A TRIANGLE FILE (cad/triangle_solid, 18 Dec): with no CAD solid staged, the staged triangle surface
        is checked for closing and, when it closes, built into its solid. Its record, or None for a CAD part (nothing
        done)."""
        if self.purpose != "fea":
            return None
        from meshpipeline.cad import triangle_solid as TS
        return TS.stage(ws)

    def _triangle_record(self, ws: Path) -> dict[str, Any]:
        """The staged triangle file's record while it does not close, {} otherwise (it closes, it is no triangle file, or the
        job is not FEA)."""
        if self.purpose != "fea":
            return {}
        from meshpipeline.cad import triangle_solid as TS
        try:
            rec = json.loads((Path(ws) / TS.RECORD_FILE).read_text())
        except (OSError, ValueError):
            return {}
        return dict(rec) if isinstance(rec, Mapping) and not rec.get("closed") and (Path(ws) / TS.SURFACE_FILE).exists() else {}

    def open_triangles(self, ws: Path) -> str:
        """Why the staged triangle file does not close into a solid, in one line ("" when it does, or there is none)."""
        rec = self._triangle_record(ws)
        why = str(rec.get("error") or rec.get("solid_note") or "its surface has open edges") if rec else ""
        return why.split(": ", 1)[-1] if why.startswith(("ValueError", "RuntimeError")) else why

    async def find(self, ws: Path, state: Any, *, publish: Any, job_id: str, source_path: str = "") -> str:
        """What the job must find before the engineer reads the part (CFD inside a part: the fluid): "" when found
        or nothing to find, else the plain words the run stops with (a fact about the part the user settles)."""
        return ""

    def turn_facts(self, ws: Path) -> str:
        """A line of what this run found (find), put after the run's first words for the engineer; "" for none. FEA:
        a triangle file that does not close, and where."""
        rec = self._triangle_record(ws)
        if not rec:
            return ""
        no = dict(rec.get("not_closed_as") or {})
        return self.triangles_open.format(facts=json.dumps(rec.get("open") or {"why": self.open_triangles(ws)}), tried=self.closing_failed.format(
            choice=json.dumps(no.get("choice")), why=no.get("why")) if no else "")

    def staged(self, ws: Path) -> Path | None:
        """The staged part: a CAD solid, or - for a closed triangle file - the triangle surface itself, which the
        engineer reads as the chat read it (its faces split at the surface's folds, the same F numbers the talk used);
        the faceted solid built from it serves the run's other readers."""
        from meshpipeline.cad import triangle_solid as TS
        from meshpipeline.engines import fea_driver as FD
        if TS.reads_triangles(ws) or self.open_triangles(ws):
            # (an open one too: Opus reads its surface and is told it does not close - end_to_end R2)
            return Path(ws) / TS.SURFACE_FILE
        return FD.staged_solid(ws)

    def prepare(self, ws: Path) -> dict[str, Any]:
        """MESH-1 on the staged solid before the engineer reads it (17 Dec: a
        SolidWorks IGES is loose faces - the engineer's run read them with no solid and could fill nothing): the
        scene's facts say what it found (engineer/part_input.faces_to_solid). A triangle file has no loose faces."""
        from meshpipeline.cad import triangle_solid as TS
        from meshpipeline.engineer.part_input import faces_to_solid
        if TS.reads_triangles(ws) or self.open_triangles(ws):
            return {}
        return faces_to_solid(ws)

    def to_metres(self, ws: Path) -> float:
        """The staged file's unit in metres (the FEA solid is staged in metres)."""
        return 1.0

    def route(self, cad: Path, k: float, *, ws: Path, state: Any, job_id: str) -> Any:
        from meshpipeline.engineer.routes.gmsh_fea import GmshFea
        route = GmshFea(cad, k)
        route.no_solid = self.open_triangles(ws)
        return route

    def final_check(self, rec: Mapping, facts: Mapping) -> list[dict]:
        return final_check(rec, facts)

    def deliver(self, ws: Path, mesh_path: Path, *, build: Mapping, report: str, floor: Mapping,
                delivered: str) -> None:
        write_delivery(ws, mesh_path, controls=list(build.get("controls") or []), report=report, floor_check=floor,
                       panel={**panel_numbers(build), "build": delivered}, named=self.named,
                       solver_files=self.solver_files)

    def other_files(self, mesh_path: Path, build: Mapping[str, Any]) -> list[str]:
        """The files for other solvers a delivery writes beside the mesh's own and can go out without (`solver_files`), as the user reads
        them; [] when it writes none."""
        from meshpipeline.engineer.routes.plane_fea import WORK as PLANE_WORK
        if self.purpose != "fea" or Path(mesh_path).parent.name in (PLANE_WORK, SHEET_WORK):
            return []
        return ["Nastran (.bdf)", "Ansys (.cdb)", *(["I-DEAS (.unv)"] if _unv_asked(list(build.get("controls") or [])) else [])]


#: WHAT THE USER DOES NEXT after a run that delivered nothing, said as it really happens (clean-out end_to_end R5-R7,
#: 20 Dec): typed words go to Opus, Opus puts its plan on the part's card, and only the card's Proceed builds - never
#: "say build it" / "say deliver it", which nothing acts on
NEXT_STEP = "Opus reads your next message here and puts its plan on the part's card; the card's Proceed builds it."
FAULT_BEFORE_BUILD = ("Opus stopped because of a fault on our side before any mesh was built, so nothing was "
                      "delivered. " + NEXT_STEP)
QUIET_BEFORE_BUILD = "{why} No mesh was built before that, so nothing was delivered. " + NEXT_STEP
WRITE_FAILED = ("The mesh was built but writing its files failed on our side, so nothing was delivered. "
                + NEXT_STEP)


async def drive(workspace, state, *, job_id: str, publish, run, source_path: str = ""):
    """An FEA run, the engineer meshing: solid, thin sheet or a mix (engineer/mesh_as). When no
    mesh can be made the run ends with the reason said in plain words and what would fix it."""
    return await drive_with(workspace, state, job_id=job_id, publish=publish, run=run, source_path=source_path,
                            kind=EngineerJob())


def asked_words(session) -> str:
    """What a run says when Opus asked the user instead of building: its question (session._t_ask_user refuses an
    empty one), the readings it offered, whether the last mesh is kept, and what an answer leads to (NEXT_STEP: never
    "I will build it" - an answer reaches Opus, and only the card's Proceed builds)."""
    t = getattr(session, "t", None) or {}
    q = str(t.get("question") or "").strip()
    readings = [str(r).strip() for r in t.get("readings") or [] if str(r).strip()]
    lines = [*([q] if q else []), *(f"- {r}" for r in readings)]
    from meshpipeline.engineer import handover as HO
    kept = (session.s.get("builds") or {}).get(str(HO.had(session.s) or ""))
    lines.append(("Your last mesh is unchanged. " if kept else "") + NEXT_STEP)
    return "\n".join(lines)


def salvage_turn(session, *, quiet: str = "") -> TurnOutcome | None:
    """THE BEST VALID BUILD OF A TURN THAT FAILED (NODE-2): when the engineer's turn raised after a build came out
    valid, that build is delivered as the turn's outcome, with the fault said - never "nothing was delivered" over a
    mesh on disk. `quiet`: the turn did not raise, nothing moved in it any more, and this says so. None when the turn
    built nothing valid."""
    from meshpipeline.engineer.session import WENT_QUIET, TurnOutcome
    if hasattr(session, "_only_valid"):
        session._only_valid()
    best = (getattr(session, "t", None) or {}).get("best")
    b = (session.s.get("builds") or {}).get(str(best)) if best else None
    if not b or not b.get("ok") or not b.get("mesh_path") or not Path(str(b["mesh_path"])).exists():
        return None
    out = TurnOutcome()
    session._mark_delivered(out)
    # A SALVAGED MESH IS NEVER RECORDED AS REVIEWED (clean-out R1, 20 Dec): unless Opus had looked at it and decided to
    # deliver it with the checker's verdict (session.reviewed), the files, the check and the words say it was not
    # (no build id: the user never sees those - clean-out end_to_end R4)
    said = (quiet or "Opus stopped partway because of a fault on our side.") + " The best mesh it had built is " \
        "delivered as it stands. Ask Opus for a change and it carries on from it."
    try:
        if not session.t.get("stopped_by"):
            session.t["stopped_by"] = WENT_QUIET if quiet else "a fault"
        unreviewed = session._unreviewed(best)
    except Exception:  # noqa: BLE001 - not known: said as not reviewed (the stricter answer)
        logger.warning("fea engineer: the salvaged mesh's review was not read", exc_info=True)
        unreviewed = {"build": best, "said": "This mesh was not reviewed."}
    if unreviewed:
        session.t["unreviewed"] = unreviewed
        said += " " + unreviewed["said"]
        try:
            if session.s.get("turns"):
                session.s["turns"][-1]["unreviewed"] = unreviewed
        except Exception:  # noqa: BLE001
            logger.info("fea engineer: the salvaged turn's record was not marked", exc_info=True)
    try:
        session.save()  # the turn saved before this delivery was marked
    except Exception:  # noqa: BLE001 - the delivery stands; the record catches up on the next turn
        logger.warning("fea engineer: the salvaged delivery was not saved to the record", exc_info=True)
    out.messages = [said]
    return out


def _build_box(publish: ExecutionEventPublisher, here: Path, kind: Any, session: Any) -> Any:
    """THE RUN BOX FOLLOWS THE REAL BUILD (Areen's run e20d1a11, 20 Dec: Opus planned in 6 s, gmsh built for 57 min,
    and the box sat on "Designing the mesh" the whole time, then marked "Creating the mesh" skipped over 844,947
    elements). Each engineer build, on every route (FEA and CFD alike, engineer/session._t_build): the machine and the
    mesher starting are said as it starts - which opens "Creating the mesh" (console core/run_rows.startsBuild) - what
    the mesher reports while it runs goes to that row (contracts/mesh_progress.relayed: the FEA build's own log,
    engines/mesher_log; a CFD case's remote beacon), and what it built is said as it ends, ticking the step.
    A line that cannot be said never stops the build."""
    import contextlib

    from meshpipeline.contracts import narration as N
    unit = "cells" if str(kind.purpose).startswith("cfd") else "elements"
    seq = [0]

    # (each line is awaited where it is made, and the mesher's two lines are read off the publisher the way every
    # driver reads them - getattr(publish, "ameshing" / "ameshed"), engines/snapgrid/driver, engines/shell_progress -
    # so a publisher without the method, an older double, is skipped: wave 9 decision 10. A line not said is a line
    # not said, never fatal)
    @contextlib.asynccontextmanager
    async def building(bid: str):
        seq[0] += 1
        n = seq[0]
        engine = engine_chosen(session)[0] if kind.picks_engine else str(session.s.get("engine") or kind.route_name)
        try:
            await N.astep(publish, "machine", N.MESHER_STARTS, op_id=f"engineer:machine:{bid}")
        except Exception:  # noqa: BLE001 - a line not said is a line not said
            logger.info("engineer: the run box's first line of the build was not said", exc_info=True)
        try:
            meshing = getattr(publish, "ameshing", None)
            if meshing is not None:
                await meshing(engine, 0, None, op_id=f"engineer:meshing:{bid}")
        except Exception:  # noqa: BLE001 - a line not said is a line not said
            logger.info("engineer: the run box's meshing line was not said", exc_info=True)
        seen: dict[str, Any] = {}
        # THE BUILD'S OWN STEPS AND TIMES, kept with it (UI brief item 4, the pipeline canvas): what the mesher reported,
        # each with its wall-clock start and end, and the build's own start and end on the same clock
        timeline = mesh_progress.Timeline()
        started = time.time()
        with mesh_progress.relayed(publish, here / "builds" / bid, n, unit=unit, timeline=timeline):
            try:
                yield seen
            finally:
                # (the mesher's last steps go out before the mesh is said built)
                await asyncio.to_thread(mesh_progress.settle)
        res = seen.get("result")
        if res is not None:
            try:
                res.started_at, res.ended_at = round(started, 3), round(time.time(), 3)
                res.steps = timeline.close()
            except Exception:  # noqa: BLE001 - a result that takes no times keeps none
                logger.info("engineer: the build's times were not kept", exc_info=True)
        cells = int(getattr(res, "elements", 0) or 0) if res is not None and getattr(res, "ok", False) else None
        try:
            meshed = getattr(publish, "ameshed", None)
            if meshed is not None:
                await meshed(cells, op_id=f"engineer:meshed:{bid}", unit=unit)
        except Exception:  # noqa: BLE001 - a line not said is a line not said
            logger.info("engineer: the run box's meshed line was not said", exc_info=True)
    return building


class _Reading:
    """THE PAGE SAYS THAT THE PART IS BEING READ, AND THE STEP THAT IS AT, as it did before Proceed - whoever reads it, this run or
    the upload's own reading that it waits for."""

    def __init__(self, publish: Any, job_id: Any) -> None:
        self.publish, self.job_id, self.n, self.said = publish, job_id, 0, ""

    async def at(self, step: str) -> None:
        from meshpipeline.contracts import narration as N
        kind, words = N.stage_words("reading")
        line = f"{words} · {step}" if step else words
        if line == self.said:
            return
        self.n, self.said = self.n + 1, line
        try:
            await N.astep(self.publish, kind, line, op_id=f"{OP_READING}:{self.n}")
        except Exception:  # noqa: BLE001 - a line not shown never costs the run
            logger.info("fea engineer: the reading's step was not shown - job_id=%s", self.job_id, exc_info=True)

    @contextlib.asynccontextmanager
    async def of(self, here: Path) -> AsyncIterator[None]:
        """While this run reads the part itself: each step its reading writes down (engineer/gmsh_facts.say_step)."""
        from meshpipeline.engineer.gmsh_facts import STEP

        async def look() -> None:
            said = ""
            while True:
                await asyncio.sleep(READING_LOOK_S)
                with contextlib.suppress(OSError):
                    if (now := (here / "scene" / STEP).read_text(encoding="utf-8")) != said:
                        said = now
                        await self.at(now)
        await self.at("")
        looks = asyncio.create_task(look())
        try:
            yield
        finally:
            looks.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await looks


def _ref_of(state: Mapping | None) -> Mapping:
    """The record of the upload this run was approved with."""
    return ((state or {}).get("geometry") or {}).get("ref") or {}


def _source_sha(state: Mapping) -> str:
    return str(_ref_of(state).get("sha256") or "")


def _as_uploaded(triangles: Mapping | None, step: Path) -> bool:
    """Whether staging left the part's own shape as it was uploaded: a triangle file may have been joined, closed or made a solid."""
    return not triangles or step.suffix.lower() == ".stl" and not (triangles.get("words") or triangles.get("choice"))


async def _behind_the_card(here: Path, state: Mapping, source: str, step: Path, *, doing: Any, fea: bool,
                           solid: Mapping) -> KEPT.Behind | None:
    """The reading behind the card (engineer/kept_reading), when it is one of the part this run staged: with the same solids made
    of its loose faces (its file and its unit are asked there). A CFD run's mesher works on the staged file itself, so there the two must be the
    same bytes. None: the run reads the part itself."""
    sha = _source_sha(state)
    if not fea and await asyncio.to_thread(KEPT.file_sha256, step) != sha:
        return None
    bound = (state.get("geometry") or {}).get("interpretation") or {}
    found = await KEPT.behind_the_card(here, session_id=str(state.get("session_id") or ""), sha=sha, source=source,
                                       scale=bound.get("scale_to_metres"), doing=doing)
    if found is None:
        return None
    loaded = found.scene.get("loaded") or {}
    if any(loaded.get(k) != v for k, v in solid.items()):
        logger.info("engineer: the reading behind the card is not of the part as it was staged - it is read here (%s)", dict(solid))
        return None
    return found


def _placed(found: KEPT.Behind, here: Path, more: Mapping) -> dict | None:
    """The reading behind the card put in the record's place (`more`: what this run's staging says of the part). The reading the
    record's commands were set on, to match its numbers with these; None when they are the same numbers, or there was none."""
    scene, had = here / "scene", _read_json(here / "scene" / "scene.json")
    same = bool(had) and not (had.get("loaded") or {}).get("waiting") and KEPT.same_numbers(had, found.scene)
    talked = {k: v for k, v in (had.get("loaded") or {}).items() if k in ("check_box_mm", "check", "unit")}
    (found.folder / "scene.json").write_text(json.dumps(
        {**found.scene, "loaded": {**talked, **more, **(found.scene.get("loaded") or {})}}, indent=1, default=str), encoding="utf-8")
    shutil.rmtree(here / "scene_before", ignore_errors=True)
    if scene.exists():
        shutil.move(str(scene), str(here / "scene_before"))
    if job := _read_json(found.folder / "job.json"):
        # (it names the CAD where the upload's worker had it: the fine surface of the part is made from the one brought here)
        (found.folder / "job.json").write_text(json.dumps({**job, "cad": str(found.cad)}, indent=1, default=str), encoding="utf-8")
    shutil.move(str(found.folder), str(scene))
    if same and not (scene / CAD_GAP.FINE_FILE).exists() and (here / "scene_before" / CAD_GAP.FINE_FILE).exists():
        # (the fine surface the talk had made of it, in mm)
        shutil.copyfile(here / "scene_before" / CAD_GAP.FINE_FILE, scene / CAD_GAP.FINE_FILE)
    return had if had and not same else None


def _read_of(here: Path, sha: str, mm: float) -> bool:
    """Whether the record's scene was read from this very file in its unit (`mm`: millimetres one unit of it is); not: the part is
    read again. A reading whose file nobody wrote down is another copy's (22 Dec: three runs took the talk's reading of
    the upload, in millimetres, for the staged file's, in metres, and meshed a part of 80 mm as one of 0.08 mm)."""
    if (_record_field(here, "scene_from") or {}).get("sha256") != sha:
        return False
    try:
        loaded = json.loads((here / "scene" / "scene.json").read_text()).get("loaded") or {}
        # (a scene of the part's basics alone is no reading of it: the build needs what they lack)
        return math.isclose(float(loaded.get("unit_to_mm") or 1.0), mm, rel_tol=1e-9) and not loaded.get("waiting")
    except (OSError, ValueError, TypeError):
        return False


async def drive_with(workspace, state, *, job_id: str, publish, run, source_path: str = "", kind: EngineerJob):
    """One engineer run of any kind of job (`kind`): the talk's record restored, the part read, the turn, the
    mesh delivered - or the run ends with the reason said in plain words."""
    from meshpipeline.contracts.job_silence import JobSilent, unless_silent
    from meshpipeline.engineer.ports import router_checker, router_engineer
    from meshpipeline.engineer.session import EngineerSession
    from meshpipeline.engines.mark_measure import change_job_of

    async def _tell(words: str, op_id: str) -> None:
        await _say(START.speaker(publish), words, op_id, [])

    async def _stop(words: str, why: str, marker: str = "", *, shown: bool = False):
        # (`shown`: the words are already in the chat - Opus's own ending, flushed live - and are not said twice)
        logger.warning("%s engineer: no mesh (%s) - job_id=%s", kind.purpose, why, job_id)
        await START.open_now()
        if not shown:
            await _say(publish, words, OP_STOPPED, [])
        try:
            from meshpipeline.contracts.user_notes import record_remark
            record_remark(workspace, words, by="mesh_engineer", whole=True, lines=True)
        except Exception:  # noqa: BLE001
            logger.info("fea engineer: the reason was not kept as a remark", exc_info=True)
        await run.fence("deliver builder outcome")
        outcome = run.outcome(produced_deliverable=False, exhausted=True, failure_marker=marker or kind.failure_marker)
        return False, (outcome.terminal_value or marker or kind.failure_marker), outcome

    ws = Path(workspace)
    here = ws / ENGINEER_DIR
    if job_id and here.exists() and (left := await asyncio.to_thread(GO.end_left_programs, here)):
        logger.warning("%s engineer: %d program(s) a lost worker had left running were ended - job_id=%s", kind.purpose, left, job_id)
    # A WORKER OF THIS RUN WAS LOST IN ITS TURN, OR AFTER IT (engineer/goes_on): the turn goes on, and nothing that was done before
    # it is done again - the part is staged and read, the fluid found and Opus's own changes to it made
    lost = await asyncio.to_thread(GO.left_in, here, str(job_id or ""))
    was: dict[str, Any] = dict((lost or {}).get(GO.OPENED) or {})
    # FEA FROM A TRIANGLE FILE (18 Dec): an STL, OBJ, GLB or mesh 3DM that closes is made a solid here; one that does not is
    # read as its surface, and where it is open is Opus's turn fact (kind.turn_facts)
    triangles = was.get("triangles") if lost else await asyncio.to_thread(kind.stage, ws)
    # (CFD inside a part: the fluid is found once, before the part is read; a part with none stops here, said)
    if not lost and (missing := await kind.find(ws, state, publish=START.speaker(publish), job_id=str(job_id or ""), source_path=source_path)):
        return await _stop(missing, "what the job needs was not found in the part")
    solid = was.get("solid") or {} if lost else await asyncio.to_thread(kind.prepare, ws) if kind.staged(ws) is not None else {}
    step = kind.staged(ws)
    if step is None:
        return await _stop(kind.no_part, "no staged part")
    read_triangles = triangles is not None and step.suffix.lower() == ".stl"

    chosen: dict[str, Any] = {}         # (how Opus has the part read, chosen in the talk or in the run before)

    def make_route(cad: Path, k: float) -> Any:
        route = kind.route(cad, k, ws=ws, state=state, job_id=str(job_id or ""))
        route.file = str(_ref_of(state).get("original_filename") or "")
        if chosen and hasattr(route, "reading"):
            route.reading = dict(chosen)
        if solid and hasattr(route, "part"):
            route.part = {**(route.part or {}), **solid}
        if read_triangles and triangles and hasattr(route, "part"):
            route.part = {**(route.part or {}), **triangle_part(triangles)}
        return route
    parent = change_job_of(state)
    sid = str((state or {}).get("session_id") or "")
    if sid and not (here / "session.json").exists():
        # THE CONVERSATION'S RECORD: the talk before Proceed and every run and change before this one. Not to be read just
        # now is not "there is none": the run waits for it, said, and never builds without it (the_pipeline step 4)
        said_so = [0]

        async def record_line(words: str) -> None:
            said_so[0] += 1
            await _tell(words, f"{OP_RECORD}:{said_so[0]}")
        try:
            await REC.restored(sid, here, tell=record_line)
        except REC.RecordUnread:
            return await _stop(REC.DAMAGED, "the conversation on record does not open")
        try:
            await asyncio.to_thread(REC.meshes_of_before, here)
        except Exception:  # noqa: BLE001 - its settings and numbers are there: it can be built again
            logger.warning("%s engineer: the last attempt's meshes were not brought over", kind.purpose, exc_info=True)
    if parent and not (here / "session.json").exists():
        got = await asyncio.to_thread(_parent_folder, parent)
        if got is not None:
            await asyncio.to_thread(carry_over, got, here)
    asks_opus = kind.purpose == "fea"       # (a reading that fails is a stop Opus answers; a CFD run reads the surface instead)
    if asks_opus:
        chosen.update(_record_field(here, "reading") or {})
    if triangles and chosen.get("close") and not triangles.get("closed") and not lost:
        # HOW IT IS CLOSED WAS CHOSEN BEFORE THIS RUN: done now, never asked twice; one that does not work here is told
        triangles = await asyncio.to_thread(_closed_as_chosen, ws, chosen, triangles)
    if triangles and (said := triangle_words(ws, triangles)):
        await _tell(said, OP_TRIANGLES)
    # THE STAGING SAYS THE UNIT (FEA stages in metres; the hex core keeps the file's unit and records it): the part is read once, in
    # millimetres, and its size is the reading's own. (23 Dec: a box measured apart, 31 s, a reading in metres taken for
    # millimetres, 46 s, and then the reading: 2,000 faces.)
    mm = 1000.0 * kind.to_metres(ws)
    s = state or {}
    user = str(s.get("user_id") or "")
    carried = (here / "scene" / "scene.json").exists()
    sha = await asyncio.to_thread(_sha256, step)
    read_again: dict | None = None
    renamed: dict[str, Any] = {}        # (a body named before its join -> all of its parts: engineer/bodies)
    stop: dict[str, Any] = {}

    cad: Path = step                    # the file a build opens: the staged one, or the one the reading behind the card was made of

    def opened(k: float = mm) -> Any:
        route = make_route(cad, k)
        if chosen.get("surface"):
            from meshpipeline.engineer import reread as RR
            RR.point(route, here, chosen, [])
        return route
    no_place: dict[str, str] = {}       # the old numbers with no match, as a Save that names one is told of them
    not_placed = unread = ""
    old: dict | None = None             # the reading the record's commands were set on, when the run reads the part again
    reads = _Reading(START.speaker(publish), job_id)
    try:
        if lost:
            cad = Path(was["cad"])
            route = GO.open_again(make_route(cad, was["unit_to_mm"]), was)
        elif carried and _read_of(here, sha, mm):
            # the record already has this solid's scene (and its millimetres): its ids stay the same
            route = await asyncio.to_thread(opened)
        elif not chosen and _as_uploaded(triangles, step) and (kept := await _behind_the_card(
                here, s, source_path, step, doing=reads.at, fea=asks_opus, solid=solid)):
            # THE PART IS READ ONCE, FOR THE CARD: the run builds on that very reading, in its own numbers
            old = _placed(kept, here, {**solid, **(triangle_part(triangles) if triangles else {})})
            read_again = {"file": "upload", "sha256": await asyncio.to_thread(_sha256, source_path)}
            if asks_opus:                  # (a CFD mesher works on the staged file, which is the upload byte for byte)
                cad = kept.cad
            route = await asyncio.to_thread(opened, kept.unit_to_mm)
        else:
            # read here: a new part, or the record's scene was read from another copy of it (the upload, before
            # Proceed) - then every id the record's commands use is matched to the same face or edge of this one
            if carried:
                old = json.loads((here / "scene" / "scene.json").read_text())
                shutil.rmtree(here / "scene_before", ignore_errors=True)
                shutil.move(str(here / "scene"), str(here / "scene_before"))
            async with reads.of(here):
                route = await asyncio.to_thread(opened)
                await asyncio.to_thread(route.scene, here)
            read_again = {"file": "staged", "sha256": sha}
    except Exception as exc:  # noqa: BLE001 - FEA: a stop Opus is asked at; CFD: the staged solid's own surface, said
        logger.warning("%s engineer: the staged part was not read (%s) - job_id=%s", kind.purpose, str(exc)[-300:], job_id)
        if asks_opus:
            from meshpipeline.engineer import reread as RR
            chosen.pop("surface", None)      # (the route is given the file itself; what was chosen stays in the record)
            route = make_route(step, mm)
            route.read_from = {"file": "staged", "sha256": sha}
            talked = old if old and (old.get("loaded") or {}).get("size_known") is not False else {}
            box, nor = talked.get("box_mm"), ""
            if not box:
                box, nor = await asyncio.to_thread(_box_apart, step, mm, here / "part_in")
            stop = await asyncio.to_thread(RR.unread, route, here, f"{exc}{nor}", box)
            read_again = {"file": "not read", "sha256": "none"}
        else:
            try:
                route = await asyncio.to_thread(surface_route, here, step, make_route, mm)
                read_again = {"file": "staged", "sha256": sha}
            except Exception as again:  # noqa: BLE001
                logger.warning("%s engineer: nor was its surface (%s) - job_id=%s", kind.purpose, str(again)[-300:], job_id)
                before = here / "scene_before"
                if old is None or not (before / "scene.json").exists():
                    # (truly nothing: not in the run, not before it)
                    return await _stop(kind.unreadable + READER_SAID.format(why=said_why(exc) + "."),
                                       f"the part was not read: {exc}; nor its surface: {again}")
                # READ BEFORE PROCEED, NOT NOW: Opus has the part as it planned on it, and both reasons, and decides
                shutil.rmtree(here / "scene", ignore_errors=True)
                shutil.move(str(before), str(here / "scene"))
                loaded = _read_json(here / "scene" / "scene.json").get("loaded") or {}
                route = make_route(step, float(loaded.get("unit_to_mm") or 1.0))
                unread = READ_BEFORE.format(solid=said_why(exc), surface=said_why(again))

    if old is not None and read_again and not stop:
        ids = REC.match_ids(old, json.loads((here / "scene" / "scene.json").read_text()))
        renamed = {a: b for a, b in ids.items() if a != b}
        no_place = {str(r["id"]): f"{r['id']} of the reading before" for k in ("parts", "faces", "edges")
                    for r in old.get(k) or [] if str(r["id"]) not in ids}
        not_placed = _place_commands(here, old, ids)
    await START.open_now()

    # THE FACES THE USER NAMED WITH A ROLE (19 Dec): Opus is told them and places them; a build that lacks one of their
    # groups is caught by the final check, so Opus adds it before it delivers
    named = named_roles(state) if str(kind.purpose).startswith("fea") else []
    kind.named = named
    # (the delivery's own checks in the check Opus reads with every build: pipeline/delivery_checks)
    from meshpipeline.pipeline import delivery_checks as DC
    checks = DC.DeliveryChecks(with_named_check(kind.final_check, named), job=lambda _engine: kind,
                               state=lambda: DC.openings_of(state or {}, ws), lay=DC.beside_the_run(ws, (ENGINEER_DIR,)),
                               root=here)
    session = EngineerSession(here, purpose=kind.purpose, routes={kind.route_name: route},
                              engineer=router_engineer(job_id, user), checker=router_checker(job_id, user),
                              final_check=checks, session_id=sid)
    # (the job this run's builds belong to: the workspace's after_build hook reads it)
    session.job_id = str(job_id or "")
    if not lost:
        # (what the staging said of the part; how it is opened is added with every record: engineer/session.save)
        session.s[GO.OPENED] = {"triangles": triangles, "solid": solid}
    read = _read_json(here / "scene" / "scene.json")
    if (box_mm := read.get("box_mm")) and (read.get("loaded") or {}).get("size_known") is not False:
        # (every finished mesh is held to the part's own size, right after its build: session._size_row)
        session.part_mm = [b - a for a, b in zip(box_mm[:3], box_mm[3:6], strict=True)]
        session.part_inside = str((state or {}).get("flow_topology") or "") == "internal" or kind.purpose == "internal_cfd"
    # THE FINISHED MESH THIS RUN CHANGES, with its files (step 10: a change of one place changes only that place)
    away = "" if lost else FM.other_faces(session) if renamed else await asyncio.to_thread(FM.bring, session, job=str(parent or ""))
    if not kind.picks_engine and session.s.get("engine") != kind.route_name:
        # A CFD RUN'S ENGINE IS SETTLED BEFORE IT STARTS (engines/cfd_engineer: the hex core, or the engine the user
        # asked for): the record builds on that route
        session.s["engine"], session.s["engine_as_asked"] = kind.route_name, kind.route_name != "bodyfit"
    if read_again:
        session.s["scene_from"] = read_again
    if triangles and triangles.get("not_closed_as"):
        # (what did not close it is no longer how the part is read)
        session.s["reading"] = {k: v for k, v in chosen.items() if k not in ("close", "distance_mm", "leave_out_open")}
    words, picks = turn_input(state, list(session.s.get("said") or []))
    # A CHECK AFTER THE BUILD REFUSED OPUS'S LAST MESH (pipeline/graph.node_engineer_refused): Opus reads what it
    # measured and decides - fix and deliver, deliver its best and say why, or ask the user
    from meshpipeline.pipeline.opus_run import handback_words
    back = handback_words(state)
    facts = ""
    if named and session.s.get("named_told") != named:
        facts += named_said(named)
        session.s["named_told"] = named
    if stop:
        from meshpipeline.engineer import gmsh_prep as PREP
        from meshpipeline.engineer import reread as RR
        facts += "\n" + kind.part_unread.format(stop=json.dumps(stop, default=str), settings=", ".join([*PREP.READING, *RR.OWN]))
    elif found := kind.turn_facts(ws):
        facts += "\n" + found
    if unread:
        facts += "\n" + unread
    facts += loose_told((state or {}).get("loose_surface")) + unrepaired_told((state or {}).get("repair_attempt"))
    if moved := [f"{a} -> {b}" for a, b in renamed.items() if not BODIES.is_body(a)]:        # (bodies: session._bodies_now)
        facts += ("\n[The part was read again for the run; these face / edge numbers changed and your commands "
                  "were renamed to match: " + ", ".join(moved) + "]")
    if not_placed:
        facts += "\n" + not_placed
    if away:
        facts += FM.missing_said(str(session.s.get("delivered")), away)
    if sid and not lost:
        # PROCEED BUILDS THE SAVED CARD (Areen, 21 Dec): a Save no talk turn has taken into the record yet is taken now,
        # before the first build, and told in this turn's facts (application/card_form)
        from meshpipeline.application import card_form as CF
        taken = await asyncio.to_thread(lambda: CF.take(session, sid, renamed={**renamed, **no_place}, for_next_turn=False))
        if taken:
            facts += "\n[" + " ".join(taken) + "]"
        await asyncio.to_thread(session.plan_ahead)
    words, pressed = build_turn_input(words, facts, chatted=bool(session.s.get("chat")), first_words=kind.first_words,
                                      back=back)
    quoted = [w for w in words.splitlines() if w]
    first = [not (lost and session.s[GO.KEY]["said"]["messages"])]
    # (a line is said once by its name: those of a worker that goes on are counted on from the ones before)
    nth = f"{len(session.s[GO.KEY]['lost_in']) + 1}." if lost else ""

    async def on_say(text: str) -> None:
        await _say(publish, text, OP_PLAN if first[0] else OP_REPORT, quoted)
        first[0] = False

    session.on_say = on_say
    # THE RUN BOX SAYS WHAT THE ENGINEER IS DOING (live run 2, 15 Dec: a propeller showed "Still designing the mesh ·
    # N min" for 26 of its 29 minutes): each tool it runs, in the chat's status words - building, measuring, looking,
    # rebuilding and why
    steps = [0]

    async def on_tool(words: str) -> None:
        from meshpipeline.contracts import narration as N
        line = str(words or "").strip().rstrip("…. ")
        if line:
            steps[0] += 1
            await N.astep(publish, "plan", line, op_id=f"fea:engineer:step:{nth}{steps[0]}")

    session.on_tool = on_tool

    async def on_twice(words: str) -> None:
        await _tell(words, f"{OP_TWICE}:{nth}")
    session.on_twice = on_twice
    if publish is not None and job_id:
        session.on_build = _build_box(publish, here, kind, session)
        lines = [0]

        async def on_ready(words: str) -> None:
            # A MESH IS READY WHILE THE RUN GOES ON (22 Dec): said on "Creating the mesh" and kept there to its end. Opus's
            # own reason stays out when it names something the page never shows
            from meshpipeline.contracts import narration as N
            lines[0] += 1
            for line in (words, words.split(":", 1)[0]):
                if await N.astep(publish, "ready", line, op_id=f"engineer:ready:{nth}{lines[0]}"):
                    return
        session.on_ready = on_ready
        waits = [0]

        async def on_wait(words: str, waiting: bool) -> None:
            # OPUS IS OUT OF REACH, or answers again (engineer/reach): in view in the run box while it lasts, no part of the
            # run's report
            from meshpipeline.contracts import narration as N
            waits[0] += 1
            await N.astep(publish, "wait" if waiting else "goes_on", words, op_id=f"{OP_WAIT}:{nth}{waits[0]}")
        session.on_wait = on_wait
    if job_id:
        # THE USER MAY TAKE A READY MESH while this run improves it (the chat's Opus writes the mark: ws_tools/take_ready)
        session.take = BS.Reader(lambda: RM.taken(str(job_id)), forget=lambda: RM.take_back(str(job_id)))
    # MESSAGES SENT WHILE THIS RUN GOES ("like any LLM chat: nothing is thrown away"): before the first build, one that
    # fits the plan the user approved goes into this mesh (session._take_inbox); any other goes on the part's card when
    # the job ends, and only its Proceed builds it (application/engineer_followup). THIS RUN IS THAT CHANGE RUN only when the messages were claimed
    # by the run it changes: they are then this turn's input, and the turn starts from that run's mesh - or, when it
    # delivered none, from the last mesh delivered before it, or from scratch, and says which. Any other message no
    # build took up (a run picked up by a new worker, a stopped run's, one whose change run could not start) goes into
    # this mesh before its first build, as one sent now would.
    seen: set[str] = {str(n.get("id")) for n in session.s.get("midrun") or []} if lost else set()

    def inbox() -> list[dict]:
        # (one the talk is still reading has no `about` yet: read again at the next step)
        notes = [n for n in REC.read_midrun(sid, here, skip=seen | set(session.s.get("midrun_merged") or []))
                 if n.get("about")]
        seen.update(str(n.get("id")) for n in notes)
        return notes
    session.inbox = inbox if sid else None
    if sid and job_id:
        # (just before the first build: said, then the messages read once more - each claimed for this mesh)
        session.on_lock = lambda: REC.mark_building(sid, str(job_id))
        session.claim_this = lambda nid: REC.decide_midrun(sid, nid, "this", str(job_id)) == "this"
    said_engine: list[tuple[str, str]] = []

    async def say_engine() -> None:
        # THE ENGINE AND WHY, once there is one: the run box's engine row says nothing before this (dev, 18 Dec)
        from meshpipeline.pipeline.engine_select import say_chosen
        now = engine_chosen(session)
        # (no publisher: a run nobody watches, as for every other line of it)
        if job_id and publish is not None and now not in said_engine:
            said_engine.append(now)
            await say_chosen(str(job_id), *now, op_id=f"{OP_ENGINE}:{nth}{len(said_engine)}")
    if kind.picks_engine:
        mark, loop = session.on_lock, asyncio.get_running_loop()

        def on_first_build() -> None:
            # (session calls this from a thread, just before the first build)
            if mark is not None:
                mark()
            asyncio.run_coroutine_threadsafe(say_engine(), loop).result(timeout=30)
        session.on_lock = on_first_build
        if session.s.get("chat"):
            # the plan the user pressed Proceed on has its engine already: the choice is over before the design starts
            # (said again at the first build only when the engineer changed it)
            await say_engine()
    # (whether the mesh the last run chose is the user's: this run starts from what they have - engineer/handover)
    if lost:
        await _tell(GO.line(session), f"{OP_LOST}:{nth}")
    else:
        await session.settle_handover()
    pending = [n for n in session.s.get("midrun") or [] if not n.get("taken") and not lost]
    followup: list[dict] = []
    parent = change_job_of(state)
    if pending and parent and sid:
        claims = {str(n.get("id")): await asyncio.to_thread(REC.claimer, sid, str(n.get("id"))) for n in pending}
        followup = [n for n in pending if str((claims.get(str(n.get("id"))) or {}).get("by") or "") == parent]
        if followup:
            delivered = any((claims.get(str(n.get("id"))) or {}).get("delivered") for n in followup)
            session.followup_from = ("delivered" if delivered else
                                     "earlier" if session.s.get("delivered") else "scratch")
            picks = picks + [p for n in followup for p in n.get("picks") or [] if isinstance(p, dict)]
            # (their messages are the turn's input, `notes`; the start itself is told, never kept as words of theirs -
            # and the run's facts stay told after it: lead decision 3, wave 13)
            words, pressed = "", followup_told(facts, back=back)

    async def worked(turn: Any) -> tuple[Any, Any]:
        """(the turn's outcome, None), or (None, how the run ends) when it failed with no valid mesh."""
        try:
            return await unless_silent(turn), None
        except GO.EndedTwice as twice:
            # THE SAME STEP ENDED TWO WORKERS, and it is the one Opus is asked in: the best mesh goes out with that said
            logger.warning("%s engineer: %s - job_id=%s", kind.purpose, twice, job_id)
            out = await asyncio.to_thread(salvage_turn, session, quiet=twice.said)
            if out is None:
                return None, await _stop(QUIET_BEFORE_BUILD.format(why=twice.said), str(twice))
        except JobSilent as quiet:
            # ONLY SILENCE ENDS A RUN (contracts/job_silence): nothing moves in this turn any more. The best mesh it has made
            # goes out, with why the run ended said
            logger.warning("%s engineer: %s - job_id=%s", kind.purpose, quiet.said, job_id)
            out = await asyncio.to_thread(salvage_turn, session, quiet=quiet.said)
            if out is None:
                return None, await _stop(QUIET_BEFORE_BUILD.format(why=quiet.said), "nothing moved in the turn any more")
        except Exception as exc:  # noqa: BLE001
            logger.warning("%s engineer: the turn failed", kind.purpose, exc_info=True)
            # NODE-2 (no dead end): a valid build this turn already made is delivered, with what happened said; only a
            # turn that built nothing stops, and then its plan and commands are kept for the next message to build from
            out = salvage_turn(session)
            if out is None:
                return None, await _stop(FAULT_BEFORE_BUILD, f"the engineer stopped: {type(exc).__name__}")
        return out, None

    async def unwritten(out: Any) -> Exception | None:
        """The chosen mesh written into the run's files, twice when the first try fails (a full disk or a lost mount can
        clear). None when it is, else why not. No mesh chosen: nothing to write."""
        if not out.mesh_path or not Path(out.mesh_path).exists():
            return None
        rec = session.s["builds"].get(str(out.delivered)) or {}
        if session.twice == GO.WRITING and rec.get(GO.ONLY_THE_MESH) != job_id and (missing := kind.other_files(Path(out.mesh_path), rec)):
            # THE FINISHED MESH GOES OUT, without the files that take the most to write
            # (this run only: the next one that hands this mesh over writes them)
            rec[GO.ONLY_THE_MESH], session.twice = job_id, ""
            said = GO.ONLY_THE_MESH_SAID.format(files=", ".join(missing[:-1]) + " and " + missing[-1])
            session.save()
            out.messages.append(said)
            await _tell(said, f"{OP_LOST}:files:{nth}")
        kind.solver_files = rec.get(GO.ONLY_THE_MESH) != job_id
        if not GO.may(session, GO.WRITING if kind.solver_files else GO.WRITING_MESH):
            step, session.twice = session.twice, ""
            return RuntimeError(GO.TWICE.format(step=step))
        why: Exception | None = None
        for attempt in (1, 2):
            try:
                # (its files, its measures: said as they are made, so the page moves while a large mesh is written)
                with mesh_progress.relayed(publish, mesh_progress.after_mesh(ws, "files"), attempt):
                    build, report = given(out)
                    await unless_silent(asyncio.to_thread(
                        kind.deliver, ws, Path(out.mesh_path), build=build, report=report,
                        floor=delivery_floor(session, str(out.delivered), report), delivered=str(out.delivered)))
                    await asyncio.to_thread(mesh_progress.settle)
                return None
            except Exception as exc:  # noqa: BLE001
                logger.warning("fea engineer: the delivered mesh could not be written (try %d)", attempt, exc_info=True)
                why = exc
        return why

    def given(out: Any) -> tuple[dict, str]:
        report = "\n".join(out.messages[1:]) if len(out.messages) > 1 else (out.messages[0] if out.messages else "")
        return session.s["builds"].get(str(out.delivered), {}), report

    out, ended = await worked(session.go_on() if lost else
                              session.turn(words, picks=picks, notes=followup or None, pressed=pressed))
    if ended is not None:
        return ended
    met: set[type] = set()
    while why := await unwritten(out):
        # THE RUN DOES NOT END ON FILES THAT CAN'T BE WRITTEN: Opus is asked (session.files_failed), until the same kind of
        # fault comes again
        if type(why) in met or not hasattr(session, "files_failed"):
            return await _stop(WRITE_FAILED, f"the mesh could not be written: {type(why).__name__}")
        met.add(type(why))
        out, ended = await worked(session.files_failed(str(out.delivered), f"{type(why).__name__}: {why}"))
        if ended is not None:
            return ended
    keep_for_ledger(workspace, session, out, flow=kind.purpose == "cfd")
    # THE RUN'S TRACE, complete (the last build's review, the delivery): the pipeline canvas's record of this run
    from meshpipeline.engineer.build_trace import keep as keep_trace
    await asyncio.to_thread(keep_trace, session, done=True)
    if not out.mesh_path or not Path(out.mesh_path).exists():
        if out.asked:
            # OPUS ASKED BEFORE IT BUILT (a mark it could not place, words it could not read): its question is what
            # the run says - never "the CAD has a defect" over a part nobody tried to mesh - and the last mesh stays
            from meshpipeline.agents.builder.invoke import STOP_ASKED_USER
            return await _stop(asked_words(session), "the engineer asked the user", STOP_ASKED_USER)
        if session.t.get("ending_by") in ("engineer", "code") and out.messages:
            # THE ENDING IS IN THE CHAT ALREADY - Opus's own (session._fallback_end -> _ending_words), or, when Opus's
            # could not go out, the code's facts (session.no_mesh_words): it is the run's reason, never a guessed cause
            # in code words said over it (clean-out end_to_end R14; re-audit 4 end_to_end R1)
            return await _stop(str(out.messages[-1]), "the engineer delivered no mesh", shown=True)
        from meshpipeline.engineer.session import no_mesh_words
        return await _stop(no_mesh_words(session.s, session.t), "the engineer delivered no mesh")
    build, report = given(out)
    from meshpipeline.contracts.user_notes import record_remark
    record_remark(ws, report, by="mesh_engineer", whole=True, lines=True, of_mesh=True)
    if parent:
        try:
            tell_change(ws, state, session.t, build)
        except Exception:  # noqa: BLE001 - the delivered mesh stands; the change's rows are a courtesy
            logger.warning("fea engineer: the change's rows were not written", exc_info=True)
    FM.mark(session, str(out.delivered), str(job_id or ""))
    if sid:
        # the record goes back under the conversation: the chat after the run, and the next run, read it
        await asyncio.to_thread(REC.save, here, sid)
    await run.fence("deliver builder outcome")
    outcome = run.outcome(produced_deliverable=True, exhausted=False, failure_marker="")
    return outcome.produced_deliverable, (outcome.terminal_value or kind.failure_marker), outcome


def loose_told(fact: Any) -> str:
    """What the part check measured of faces that belong to no solid, for Opus before it plans and reports: a solid mesh has none of
    them, and the user has to hear it (application/loose_surface; a yacht, 11 Dec: 98.8% of its surface). "" for any other part."""
    if not isinstance(fact, Mapping) or not fact.get("loose_faces"):
        return ""
    return (f"\n[Measured on the part: {int(fact['loose_faces']):,} of its {int(fact.get('faces') or 0):,} faces "
            f"({100.0 * float(fact.get('area_share') or 0.0):.1f}% of its surface area) belong to none of its "
            f"{int(fact.get('solids') or 0):,} solids. A mesh of the solids does not have those surfaces.]")


def unrepaired_told(repair: Any) -> str:
    """A CAD repair that ended two workers of this run (pipeline/ended_twice), for Opus: the part it meshes is as it was given. "" for
    every other repair."""
    from meshpipeline.contracts import ended_twice as ET
    if not isinstance(repair, Mapping) or not (repair.get("detail") or {}).get(ET.KEY):
        return ""
    return f"\n[{repair.get('reason')} Nothing of the part was repaired: it is as the user gave it.]"


def delivery_floor(session: Any, delivered: str, report: str) -> dict:
    """The delivery's own record of how the delivered mesh stands (`floor`, written with the mesh by every engineer
    route's deliver: FEA's quality.json, CFD's mesh_quality.json): the product's final check, whether Opus reviewed it,
    and what Opus's own checker found not met on it."""
    build = session.s["builds"].get(str(delivered), {})
    misses = list(build.get("final_check") or [])
    # A MESH OPUS DID NOT REVIEW (engineer/session.reviewed: looked at and decided on, with the checker's own verdict)
    # is never written down as reviewed: the files, the result's check and the run's verdict say it went out
    # unreviewed, which mesher it ended on, and why
    unreviewed = dict(session.t.get("unreviewed") or {})
    floor = {"checked_in_loop": not unreviewed, "reviewed": not unreviewed,
             **({"unreviewed": unreviewed} if unreviewed else {}), "met": not misses, "misses": misses,
             # a floor the engineer could not reach is let out only with its tries spent and the note said
             "note": report if misses else "",
             # why it may go out under the floor ("" = it may not): a fix tried, a cap or the stop rule hit
             "spent": session.floor_spent() if misses else "",
             "tries": len(session.t.get("builds") or []), "review_sendbacks": session.t.get("sendbacks", 0)}
    # WHAT OPUS'S OWN CHECKER FOUND NOT MET on this mesh, delivered anyway (wave 7 end_to_end R1): written with the
    # delivery, so the run's status reads concerns (final_result.review_outcome_of), never "passed" (unmet_said)
    unmet = session.unmet_of(str(delivered)) if hasattr(session, "unmet_of") else {}
    if unmet:
        floor["unmet"] = unmet
    return floor


def keep_for_ledger(workspace, session: Any, out: Any, *, flow: bool = False) -> None:
    """WHAT THE BUILD LEDGER READS AT THE JOB'S END (workspace A1, contracts/workspace.ENGINEER_FILE): the
    delivered build's settings, its measured numbers and its mesh's summary, and every try of this turn - which one was
    kept, and why one was not when the record says. Best effort: a file not written is a ledger row with the run's own
    record only."""
    from meshpipeline.contracts.workspace import ENGINEER_FILE
    try:
        builds = session.s.get("builds") or {}
        delivered = str(getattr(out, "delivered", "") or "")
        b = builds.get(delivered) or {}
        summary: dict = {}
        if delivered:
            try:
                _bid, mesh = session._mesh(delivered)
                summary = dict(mesh.summary()) if mesh is not None else {}
            except Exception:  # noqa: BLE001 - the numbers kept in the record still stand
                summary = {}
        tries = []
        for tid in session.t.get("builds") or []:
            t = builds.get(tid) or {}
            why = ""
            if t.get("not_kept"):
                why = ("worse than " + str(t["not_kept"].get("kept") or "") + " on "
                       + "; ".join(str(x) for x in t["not_kept"].get("worse_on") or []))
            elif not t.get("ok"):
                why = str(t.get("error") or "did not build")[:200]
            tries.append({"id": str(tid), "ok": bool(t.get("ok")), "elements": t.get("elements"), "why": why})
        rec = {"engine": str(b.get("engine") or session.s.get("engine") or ""), "flow": bool(flow),
               "delivered": delivered, "controls": list(b.get("controls") or []),
               "numbers": {k: v for k, v in (b.get("numbers") or {}).items() if k != "worst_elements"},
               "summary": {k: summary[k] for k in ("elements", "nodes", "quality", "size_everywhere_mm", "layers",
                                                   "cfd", "through_wall") if k in summary},
               "seconds": b.get("seconds"), "tries": tries,
               # the speed table's sample of the delivered build (engineer/mesher_speed): mesher, threads, mesh seconds
               **({"speed": {**dict(b["speed"]), "build_seconds": b.get("seconds")}}
                  if isinstance(b.get("speed"), dict) and b["speed"] else {}),
               "reviewed": not session.t.get("unreviewed")}
        (Path(workspace) / ENGINEER_FILE).write_text(json.dumps(rec, default=str), encoding="utf-8")
    except Exception:  # noqa: BLE001 - the ledger never costs a run its mesh
        logger.info("engineer: the build's ledger file was not written", exc_info=True)


#: the unit each measure's number is in, for the change's rows (engineer/acceptance.MEASURES)
_UNITS = {"element_size": "mm", "size_at": "mm", "size_ratio": "x", "element_count": "elements",
          "layer_count": "layers"}
#: where a change's reading keeps its words' rows (application/change_spec.FILE - named here, since engines/ never
#: imports application/); application/mark_results reads them
WORDS_FILE = "change_spec.json"


def _num(v: Any) -> str:
    return f"{v:.3g}" if isinstance(v, int | float) else str(v)


def _change_rows(state: Mapping | None, turn: Mapping, build: Mapping) -> tuple[list[dict], list[dict]]:
    """(the rows of the change's words, the rows of its marks): one per line of the checklist about what the user
    asked, done when the checker passed it on the delivered mesh, with its number before and after. A line is a
    mark's when it measures the face or edge that mark picked, or holds what was said at it. "You asked for" only
    over the user's own words and what they set on the card (engineer/asked_by): a number Opus chose is said as its."""
    from meshpipeline.contracts.user_notes import mark_of
    from meshpipeline.engineer import acceptance as ACC
    from meshpipeline.engineer import asked_by as AB
    from meshpipeline.engines.mark_measure import change_job_of

    job = str(change_job_of(state) or "")
    notes = [n for n in _notes(state) if str(n.get("change_of") or "") == job]
    words = "; ".join(" ".join(str(n.get("text") or "").split()) for n in notes if str(n.get("text") or "").strip())
    marks = [(int(m.get("ordinal") or 0), " ".join(str(n.get("text") or "").split()))
             for n in notes if (m := mark_of(n))]
    picked: dict[int, set[str]] = {}
    for p in turn.get("picks") or []:
        k = next((o for o, text in marks if text and text == " ".join(str(p.get("said_with") or "").split())), None)
        if k is not None:
            picked.setdefault(k, set()).update(str(p[x]) for x in ("face", "edge") if p.get(x))
    verdicts = build.get("verdicts") or {}
    measured, before = build.get("measured") or {}, build.get("before") or {}
    said_why = ((build.get("review") or {}).get("notes") or {}) if isinstance(build.get("review"), Mapping) else {}
    by_words: list[dict] = []
    by_mark: list[dict] = []
    for ln in turn.get("lines") or []:
        # (a record from before the lines had a source: a line locked as asked is read against the words of this change)
        source = str(ln.get("source") or (AB.source_of(ln, said=[words], plan=build.get("controls") or [])))
        if source not in (*AB.ASKED, AB.PLAN):
            continue
        lid, m = str(ln.get("id")), ln.get("measure") or {}
        ok = verdicts.get(lid)
        if ok is None:
            ok = ACC.within(ln, measured.get(lid))
        after, was = measured.get(lid), before.get(lid)
        unit = _UNITS.get(str(m.get("what") or ""), "")
        what = str(ln.get("says") or "").strip().rstrip(".")
        said = (f"You asked for {what}: " if source in AB.ASKED else f"{what[:1].upper()}{what[1:]}, as planned for this: ") + (
            f"{_num(was)} -> {_num(after)} {unit}".strip() if was is not None and after is not None else
            f"measured {_num(after)} {unit}".strip() if after is not None else "not measured") + "."
        # a line nothing measured (no verdict, no number) is neither done nor missed: "unconfirmed" (mark_results)
        status = "done" if ok else "unconfirmed" if ok is None else "not_done"
        why = ("" if ok else "Nothing measured it on the delivered mesh." if ok is None else
               str(said_why.get(lid) or "The delivered mesh does not meet it."))
        places = {str(x) for key in ("where", "to") for x in m.get(key) or [] if isinstance(x, str)}
        mine = [k for k, ids in picked.items() if ids & places]
        if not mine and len(marks) == 1 and any(isinstance(x, Mapping) for key in ("where", "to") for x in m.get(key) or []):
            mine = [marks[0][0]]                 # (a spot on the part, measured as a region round it)
        if not mine:
            mine = [k for k, text in marks if AB.source_of({x: v for x, v in ln.items() if x != "kind"}, said=[text], plan=()) == AB.WORDS]
        if mine:
            by_mark += [{"ordinal": k, "status": status, "said": said, "why": why,
                         "measured": [{"what": str(m.get("what") or ""), "before": was, "after": after,
                                       "unit": unit}] if after is not None else []} for k in mine]
        elif source in AB.ASKED:                 # (a number of Opus's own away from every mark is told with the delivery, not here)
            by_words.append({"quote": words, "status": status, "said": said, "why": why,
                             "rule": "VER-any4"})
    return by_words, by_mark


def tell_change(ws: Path, state: Mapping | None, turn: Mapping, build: Mapping) -> None:
    """A change's rows for the result (application/mark_results): its words' rows where the change's reading keeps
    them (WORDS_FILE), its marks' rows where a mark's rework keeps them (engines/mark_rework.RESULTS)."""
    from meshpipeline.engines.mark_measure import change_job_of
    from meshpipeline.engines.mark_rework import RESULTS as MARKS_FILE

    by_words, by_mark = _change_rows(state, turn, build)
    if by_words:
        (ws / WORDS_FILE).write_text(json.dumps({"rule": "VER-any4", "of_job": str(change_job_of(state) or ""),
                                                 "rows": by_words}, indent=1, default=str))
    if by_mark:
        (ws / MARKS_FILE).write_text(json.dumps(by_mark, indent=1, default=str))


__all__ = ["ENGINEER_DIR", "ROLE_WORDS", "WORDS_FILE", "carry_over", "deck_name", "drive", "engineer_results",
           "final_check", "followup_told", "is_engineer_workspace", "joined_said", "named_misses", "named_roles", "named_said", "with_named_check",
           "panel_numbers", "tell_change", "turn_input", "unreviewed_said", "write_delivery", "build_growth"]
