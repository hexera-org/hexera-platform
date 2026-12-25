# Responsibility: The FEA solid route on gmsh for the engineer: scene facts of the CAD, and a build that carries the engineer's commands out as gmsh's own controls, then measures the mesh.
# Owns: the child program (`python -m meshpipeline.engineer.routes.gmsh_fea scene|build <job.json>`) and its parent runner.
# Boundaries: no decision of what to mesh; a command it cannot carry out comes back as not done, with gmsh's words.
# Collaborates with: engineer/gmsh_facts.py, engineer/gmsh_sizes.py, engineer/routes/base.py, engineer/session.py.
from __future__ import annotations

import contextlib
import functools
import json
import logging
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meshpipeline.engineer import cad_gap as GAP
from meshpipeline.engineer import curve_spot as CURVE
from meshpipeline.engineer import filled as FILLED
from meshpipeline.engineer import gmsh_script as GS
from meshpipeline.engineer import mesh_back as BACK
from meshpipeline.engineer import parts_through as THROUGH
from meshpipeline.engineer import split_spot as SPLIT
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.gmsh_prep import surfaces
from meshpipeline.engineer.routes import stands as ST
from meshpipeline.engineer.routes.base import STALL_S, STALLED, BuildResult, ended, exit_words, run_child, write_json
from meshpipeline.engines.gmsh import as_one
from meshpipeline.engines.gmsh.driver import SICN_FLOOR
from meshpipeline.engines.gmsh.fea_tiny import TINY_SHARE
from meshpipeline.engines.gmsh.flat_face import made_itself, own_way
from meshpipeline.engines.mesher_log import AT_ONCE_SAID, split_race
from meshpipeline.engines.region_size import field_for

logger = logging.getLogger(__name__)

MODULE = "meshpipeline.engineer.routes.gmsh_fea"
#: ONE BUILD TO A COUNT TARGET (Areen, 20 Dec: "aim for about 150k" took up to 3 whole 3D meshes, 14 min each on a dirty
#: part): every size is scaled together by the factor whose SURFACE mesh lands the target (_aim: up to SURFACE_AIMS
#: surface meshes, seconds each, inside the build); the volume is meshed once. When the real count lands outside COUNT_BAND x
#: the target, the mesher corrects its own size ONCE (COUNT_BUILDS; ruling of 22 Dec), and both counts and the change are said.
#: A build going on from a stop, or meshed by Opus's own script, never does it.
SURFACE_AIMS = 4
COUNT_BUILDS = 2
COUNT_BAND = (0.67, 1.65)
#: tetrahedra per surface triangle and per V (T / A)^1.5 (dev box lab fit, 21 Dec: 61 builds of 11 parts)
SURFACE_TETS, VOLUME_TETS = 1.37, 0.85


class GmshFea:
    """FEA solid meshes on gmsh: tetrahedra (linear or quadratic), hexahedra where the shape is made of blocks."""

    name = "gmsh"
    purpose = "fea"
    #: the module that says and fixes the spots a build stops at (engineer/session.fix_spot)
    fixer: Any = SPOT

    def fixer_of(self, stop: dict[str, Any]) -> Any:
        """The code of the step that stopped: a flat section's, a thin sheet's, the split's, the curving's, or the solid parts'."""
        from meshpipeline.engineer import plane_spot, sheet_spot
        return next((m for m in (plane_spot, sheet_spot, SPLIT, CURVE) if stop.get("stage") == m.STAGE), self.fixer)

    def in_place(self, run_dir: Path, bid: str) -> dict[str, Any] | None:
        """What can be changed in the finished mesh of a build (engineer/finished_spot): the region tools and the script join
        tetrahedra; a mesh with other elements is changed from the last kept step before it, the whole part's script among
        its ways."""
        from meshpipeline.contracts import fix_spot as FX
        from meshpipeline.engineer import mesh_as as MA
        controls, parts = _read_json(run_dir / "builds" / bid / "job.json").get("controls") or [], self._part_ids(run_dir)
        if MA.plane(controls, parts):
            from meshpipeline.engineer import plane_spot
            raw = plane_spot.finished(run_dir / "builds" / bid)
            return {"instead": (plane_spot, raw)} if raw else None
        if MA.thin(controls, parts):
            from meshpipeline.engineer.routes import sheet_fea
            return sheet_fea.in_place(run_dir / "builds" / bid)
        kinds = _read_json(run_dir / "builds" / bid / "mesh_facts.json").get("kinds") or {}
        if other := {k: int(n) for k, n in kinds.items() if k != "tetrahedra" and n}:
            return {"instead": (self.fixer, {"kind": FX.UNFORESEEN, "why": "in the finished mesh a spot is changed in place among "
                    "tetrahedra only, and this one holds " + ", ".join(f"{n:,} {k}" for k, n in other.items())})}
        return {"kind": "solid"}

    def unforeseen(self, run_dir: Path, build_id: str, why: str) -> None:
        """A build that failed and named no stop: it still reaches Opus as one (contracts/fix_spot)."""
        from meshpipeline.contracts import fix_spot as FX
        from meshpipeline.engineer import mesh_as as MA
        from meshpipeline.engineer import plane_spot, sheet_spot
        controls, parts = _read_json(run_dir / "builds" / build_id / "job.json").get("controls") or [], self._part_ids(run_dir)
        stage = plane_spot.STAGE if MA.plane(controls, parts) else sheet_spot.STAGE if MA.thin(controls, parts) else ""
        FX.unforeseen(run_dir / "builds" / build_id, why, **({"stage": stage} if stage else {}),
                      **({"drawn": True} if stage == sheet_spot.STAGE and not parts else {}),
                      **({"solids": True} if stage == sheet_spot.STAGE and any(
                          v["as"] in (MA.SOLID, MA.MIX) for v in MA.of(controls, parts).values()) else {}),
                      **({"mesh_kept": True} if stage == plane_spot.STAGE and plane_spot.whole(run_dir / "builds" / build_id) else {}))

    #: how the part was read (engineer/part_input.PartInput.job: the reading, the check's box to compare with), told
    #: to the scene child; None = the file as it is
    part: dict[str, Any] | None = None
    #: gives the file to open, asked for once and only when something opens the part (engineer/part_input._again)
    open_part: Callable[[], str] | None = None
    #: why no solid can be built from this part ("" when one can): an FEA triangle file that does not close
    #: (engines/fea_engineer.EngineerJob.open_triangles, end_to_end R2) - Opus reads the surface and is told, and every
    #: build says this reason, nothing meshed
    no_solid: str = ""

    def __init__(self, cad_path: str | Path, unit_to_mm: float = 1.0, threads: int = 2):
        self._cad = str(cad_path)
        self.k = float(unit_to_mm)
        self.threads = int(threads)
        #: how the CAD is read when Opus changed it after a failed build (gmsh_prep.READING); {}: the build's own way
        self.reading: dict[str, Any] = {}
        #: the file as the user named it (its maker sets it, from the upload's record): what the solver files say they were made of
        self.file = ""

    @property
    def cad(self) -> str:
        """The file a child imports."""
        if self.open_part is not None:
            get, self.open_part = self.open_part, None
            self._cad = str(get())
        return self._cad

    @staticmethod
    def floor_lines() -> list[dict[str, Any]]:
        """The product's quality lines for an FEA solid, as checklist lines. THE SHAPE LIMIT (#1130, 16 Dec): the
        corner scaled Jacobian at least FEA_SCALED_JACOBIAN_LIMIT, the figure the build's facts (gmsh_facts, `fea`),
        the worst-element list and the panel read. It is a line to work toward and to report: elements under it are
        "past the limit", never a refusal. Only an invalid (inverted) element fails a mesh
        (engines/gmsh/gmsh_runner.quality_shortfalls)."""
        from meshpipeline.engineer.gmsh_facts import SHAPE_FLOOR
        return [{"id": "floor", "says": f"every element's scaled Jacobian at least {SHAPE_FLOOR:g} (its corner shape, "
                                        "1 is ideal)",
                 "measure": {"what": "min_quality"}, "at_least": SHAPE_FLOOR},
                {"id": "valid", "says": "no inverted elements", "measure": {"what": "inverted"}, "at_most": 0},
                {"id": "shape", "says": "the mesh has the CAD's shape: nothing missing, and no place off it by more than "
                                        "its elements' size explains",
                 "measure": {"what": "shape_faults"}, "at_most": 0}]

    def defaults(self, scene) -> dict[str, Any]:
        """What gmsh does with anything left unset, told to the engineer before it decides."""
        from meshpipeline.engineer import gmsh_sizes as GS
        # (the sizer's own numbers, sized on this part: re-audit end_to_end R8; the volume mesher the build really
        # uses when none is set, R11 - it said "hxt" while the build ran Delaunay)
        return {"element_order": {"value": DEFAULT_ORDER, "words": "quadratic (10-node tetrahedra) unless set "
                                  "linear"},
                **GS.defaults_said(_diag(scene)),
                "volume_mesher": _default_said(default_mesher(getattr(scene, "facts", None))),
                "shape_pass": "none unless set (set_optimise: netgen, relocate, untangle, gmsh, mmg); the build "
                              "says the worst linear shape before any pass",
                # (numbers the build applies on its own, told: clean-out fea R1, 20 Dec)
                "curved_elements": {"words": "the middle nodes of quadratic elements go onto the part's faces; the elements that "
                                    "would fold there keep straight edges, and the build says how many, where and how far off the CAD "
                                    f"when one is further off than {GAP.GAP_SHARE:g} of its size or than the user's tolerance (set_elements folded: stop ends the build there instead). set_optimise straight_midsides keeps every one straight"},
                "count_target": {"builds": 1, "most_builds": COUNT_BUILDS,
                                 "words": "a count target scales every size together by the factor a quick surface "
                                          "mesh of the part, inside the build, says lands the count, so ONE volume "
                                          "build lands near it; when the real count is far off, the size is corrected "
                                          "once and it is built a second time, and the count's row says both counts"},
                "thin_sheet": {"words": "with set_mesh_as: every wall keeps the CAD's thickness, the sheet is quads with a "
                                        "triangle where one fits better, first order, and its size follows the wall, "
                                        "the curves and the holes unless a size is set"},
                "rework_growth": {"words": "a rework regrades its area to the kept elements at the growth set with "
                                           "set_growth (the same default rate otherwise)"}}

    def scene(self, run_dir: Path) -> Path:
        job = {"cad": self.cad, "unit_to_mm": self.k, "out": str(run_dir / "scene"),
               **({"reading": dict(self.reading)} if self.reading else {}),
               **({"part": dict(self.part)} if self.part else {})}
        write_json(run_dir / "scene" / "job.json", job)
        code, _s, tail = run_child(MODULE, ["scene", str(run_dir / "scene" / "job.json")],
                                   log=run_dir / "scene" / "scene.log", watch=run_dir / "scene")
        out = run_dir / "scene" / "scene.json"
        if code != 0 or not out.exists():
            how = ("its reader showed no sign of life and was stopped" if code == STALLED else
                   f"its reader ended ({exit_words(code)})" if code else "its reader wrote no part")
            raise RuntimeError(f"the part could not be read: {how}. {tail}".rstrip(". "))
        return out

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        from meshpipeline.engineer import mesh_as as MA
        parts = self._part_ids(run_dir)
        if MA.plane(controls, parts):
            from meshpipeline.engineer.routes import plane_fea, sheet_fea
            if Path(self.cad).suffix.lower() not in sheet_fea.CAD:
                return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine=self.name, applied=[], notes=[],
                                   error="a 2D model stands on a flat CAD face, and this file is triangles")
            return plane_fea.build(self, run_dir, build_id, controls, stall_s=stall_s)
        if MA.thin(controls, parts):
            # THIN SHEET IS A SETTING OF THIS ROUTE (Areen, 22 Dec): the parts set so are meshed on the middle of their
            # walls, with the solid ones in the same model (sheet_fea) - the same commands, facts and review
            from meshpipeline.engineer.routes import sheet_fea
            if Path(self.cad).suffix.lower() not in sheet_fea.CAD:
                return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine=self.name, applied=[], notes=[],
                                   error="a thin sheet is read from CAD faces, and this file is triangles")
            return sheet_fea.build(self, run_dir, build_id, controls, stall_s=stall_s)
        # (no solid is a stop like any other: engineer/spot.solid says where it is open)
        if GS.of(controls) is not None:
            # (the script is the way this part is meshed: nothing of ours is tried in its place)
            return self._build_once(run_dir, build_id, controls, stall_s=stall_s)
        return self._to_the_spot(run_dir, build_id, controls, stall_s)

    def _to_the_spot(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], stall_s: float) -> BuildResult:
        """The build made once; where it fails it stops and says where (engineer/spot). No other mesher, size or order of
        parts is tried in Opus's place, and no second build starts by itself."""
        from meshpipeline.engineer import surface_watch as SW
        out, scene = run_dir / "builds" / build_id, _read_json(run_dir / "scene" / "scene.json")
        watch = SW.SurfaceWatch(out / "build.log", threads=1 if SPOT.one_by_one(controls) else self.threads)
        r = self._build_once(run_dir, build_id, controls, stall_s=stall_s, watch=watch)
        if not r.ok and SPOT.read(out) is None and CURVE.base_of(run_dir, controls) is not None:
            # (it ended in a fix of the curving: the filled mesh stands in the build before, and nothing under it is looked at)
            in_fix = CURVE.died(str(r.error))
            SPOT.say(out, in_fix, scene)
            r.error = f"stopped at one spot: {in_fix}"
        if not r.ok and SPOT.read(out) is None and (in_step := FILLED.died(out, str(r.error), quiet=bool(watch.fired))):
            # (the fill was made and kept, and the mesher died in the step after it: nothing before it is looked at)
            SPOT.say(out, in_step, scene)
            r.error = f"stopped at one spot: {in_step}"
            return r
        # (a rework that could not run says why itself: its base stands, and no spot stopped)
        if r.ok or SPOT.read(out) is not None or any(c.get("op") == "rework" for c in controls):
            return r
        # a mesher that died or hung: what its log ends on (all of it read, the last lines too)
        watch.poll()
        why = watch.stopped()
        stop = SPOT.from_log(out, f"{why}; {str(r.error)}" if why else str(r.error), threads=watch.threads,
                             quiet=[] if why else [t for t, _a in watch.fired])
        if (last := SPOT.base_of(run_dir, controls)) is not None and not (out / SPOT.SURFACE).exists():
            # (the mesher died in the fix itself: the good surface is the build's before, and goes on from there)
            stop = SPOT.Stopped(f"this fix did not work ({stop}); the surface is as it was in {last.name}",
                                stop.faces, stop.parts, stop.at, kind="fix")
        more = {} if (out / SPOT.SURFACE).exists() else {
            "faces_meshed_at_once": watch.threads, **({"just_before": SPLIT_SAID} if split_race(out / "build.log") else {}),
            **({"edges_kept": True} if (out / SPOT.EDGES).exists() else {})}
        SPOT.say(out, stop, scene, **more)
        if len(stop.faces) != 1:
            # (it left only suspects, or none: the place is looked for)
            from meshpipeline.engineer import find_spot
            stop = find_spot.complete(stop, out, cores=machine_cpus(), stall_s=min(stall_s, watch.quiet_s))
            SPOT.say(out, stop, scene, **more)
        r.error = f"stopped at one spot: {stop}"
        return r

    @staticmethod
    def _part_ids(run_dir: Path) -> list[str]:
        try:
            scene = json.loads((run_dir / "scene" / "scene.json").read_text(encoding="utf-8"))
            return [str(p["id"]) for p in scene.get("parts") or []]
        except (OSError, ValueError):
            return []

    def _build_once(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
                    stall_s: float = STALL_S, watch: Any = None) -> BuildResult:
        """One build in a child. `watch`: the surface watch (engineer/surface_watch) that stops it when a surface keeps
        the mesher quiet."""
        out = run_dir / "builds" / build_id
        job = {"cad": self.cad, "unit_to_mm": self.k, "out": str(out), "controls": controls, "file": self.file,
               **({"reading": dict(self.reading)} if self.reading else {}),
               **({"one_thread": True} if SPOT.one_by_one(controls) else {}),
               **({"spot_edges": str(edges)} if (edges := SPOT.edges_from(run_dir, controls)) else {}),
               **({"resurface": new} if (new := SPOT.resurfaced(run_dir, controls)) else {}),
               **({"spot_base": str(base)} if (base := SPOT.base_of(run_dir, controls)) else {}),
               **({"curve_base": str(base)} if (base := CURVE.base_of(run_dir, controls)) else {}),
               **({"fill_base": str(fill)} if (fill := FILLED.base_of(run_dir, controls, SPLIT.OP)) else {}),
               "scene": str(run_dir / "scene" / "scene.json"), "threads": self.threads,
               # (the vCPUs HXT runs on: this machine's)
               "machine_cpus": machine_cpus()}
        write_json(out / "job.json", job)
        # THE MESHER'S OWN PROGRESS, read from its log as it runs (engines/mesher_log): its stage and count to the run
        # box, its pace kept, and a stall measured against that pace told to the user and to Opus
        from meshpipeline.engines.mesher_log import GmshLogReader
        from meshpipeline.engines.signs_of_life import note_silence
        reader: Any = GmshLogReader(out / "build.log")
        child_stall = stall_s
        if watch is not None:
            from meshpipeline.engineer.surface_watch import WatchedReader
            reader, child_stall = WatchedReader(reader, watch, stall_s), min(stall_s, watch.quiet_s)
        # (watch=None: the log is the progress the surface watch reads; the reader's progress.json, rewritten on every
        # poll in the build folder, made a watched folder look busy for good)
        code, seconds, _tail = run_child(MODULE, ["build", str(out / "job.json")], stall_s=child_stall,
                                        log=out / "build.log", watch=None, reader=reader)
        if watch is not None:
            note_silence(out, "solid", *watch.longest)
        stage = str(reader.pace.stage or "")
        stalled = reader.stalls[-1] if reader.stalls else None
        res_path = out / "result.json"
        if res_path.exists():
            res = json.loads(res_path.read_text(encoding="utf-8"))
            r = BuildResult.from_dict({**res, "build_id": build_id, "seconds": round(seconds, 1)})
            if code != 0 and r.ok:
                r.ok, r.error = False, ended("gmsh", code, out / "build.log", step=stage)
            if stalled:
                r.notes = [*(r.notes or []), _stall_note(stalled)]
            why, gone = BACK.missing(out, res) if r.ok else ("", [])
            if why:
                r.ok, r.mesh_path, r.error = False, "", f"stopped at one spot: {why}"
                SPOT.say(out, SPOT.Stopped(why, [], gone, [], kind="volume", count=len(gone)),
                         _read_json(run_dir / "scene" / "scene.json"))
            return r
        why = ended("gmsh", code, out / "build.log", step=stage)
        if stalled and code != STALLED:
            why = f"{why}. {_stall_note(stalled)}"
        return BuildResult(build_id=build_id, ok=False, seconds=round(seconds, 1), engine=self.name,
                           error=why)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _stall_note(fact: dict[str, Any]) -> str:
    """A stall this build had, as Opus reads it with the build (engines/mesher_log.opus_fact's numbers)."""
    from meshpipeline.engines.mesher_log import STOP_MULTIPLE
    return (f"the mesher went quiet for {fact['quiet_s']:g} s in its {fact.get('stage') or 'first'} stage, "
            f"{fact['times']:g}x the slowest stretch this build had had ({fact['slowest_s']:g} s; it is stopped only "
            f"past {STOP_MULTIPLE:g}x)")


# ---------------------------------------------------------------------------------------------------- child side
class _Giving:
    """What a reading knows of the part, written for whoever waits for it: its basics as soon as they are there, then all of it.
    `loaded`: how the part was read, as far as that is known."""

    def __init__(self, job: dict[str, Any], gmsh: Any) -> None:
        self.out = Path(job["out"])
        self.part = dict(job.get("part") or {})
        # (what read the part, with its own version: the pipeline canvas's CAD in, engineer/build_trace)
        self.reader = {"reader": tool_of(gmsh, settings=False), **{k: v for k, v in self.part.items() if k != "check_box_mm"}}
        self.loaded: dict[str, Any] = {}

    def write(self, folder: Path, facts: dict[str, Any], arrays: dict[str, Any], **more: Any) -> None:
        import numpy as np

        from meshpipeline.engineer.part_input import agreement
        got = None
        if self.part.get("check_box_mm"):
            # THE SIZES AGREE WITH THE CHECK'S (17 Dec): the part's box as read here against the box the geometry
            # check measured; a difference is said in the facts Opus reads
            got = agreement(facts.get("box_mm"), self.part["check_box_mm"])
        folder.mkdir(parents=True, exist_ok=True)
        np.savez_compressed(folder / "scene.npz", **arrays)
        write_json(folder / "scene.json", {**facts, "loaded": {**self.loaded, **({"check": got} if got is not None else {}), **more}})

    def basics(self, facts: dict[str, Any], arrays: dict[str, Any], waiting: tuple[str, ...]) -> None:
        """The basics, whole or not at all: whoever waits for them looks for the folder."""
        from meshpipeline.engineer.gmsh_facts import BASICS
        making = self.out / f".{BASICS}"
        self.write(making, facts, arrays, waiting=list(waiting))
        shutil.rmtree(self.out / BASICS, ignore_errors=True)
        making.rename(self.out / BASICS)


def _scene(job: dict[str, Any]) -> None:
    import gmsh

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer import part_input as PI
    from meshpipeline.engineer import reading_steps as STEPS

    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 1)
    try:
        give = _Giving(job, gmsh)
        out = give.out
        STEPS.start(out)

        def without_faces(facts: dict[str, Any], arrays: dict[str, Any], read: dict[str, Any], waiting: tuple[str, ...]) -> None:
            give.loaded.update({**read, **give.reader, "reading": PI.FACES_COMING})
            give.basics(facts, arrays, waiting)

        def basics(facts: dict[str, Any], arrays: dict[str, Any]) -> None:
            give.basics(facts, arrays, GF.MEASURED_LATER)
            GF.say_step(out, "measuring " + " and ".join([", ".join(GF.MEASURED_LATER[:-1]), GF.MEASURED_LATER[-1]]))
        # (`before`: what the talk's reading found, where a run reads its own copy: engines/fea_engineer. Its plan is made, so
        # nobody waits there for the bodies before their join)
        before = out.parent / "scene_before" / "scene.json"
        unit_to_mm = float(job.get("unit_to_mm") or 1.0)
        read = GF.load(gmsh, job["cad"], unit_to_mm, job.get("reading"), keep=out, early=without_faces,
                       beside=None if before.exists() else lambda: _bodies_beside(give, gmsh, unit_to_mm), before=before)
        if read.get("geometry_note"):
            give.reader["reading"] = PI.ONE_FACE.format(why=read["geometry_note"])
        give.loaded = {**read, **give.reader}
        GF.say_step(out, "taking the sizes of its faces")
        give.write(out, *GF.scene_facts(gmsh, surface=bool(give.loaded.get("surface")), basics=basics,
                                        known=GF.read_before(out.parent / GF.READ_BEFORE, float(give.loaded.get("unit_to_mm") or 0.0))))
    finally:
        gmsh.finalize()


def _bodies_beside(give: _Giving, gmsh: Any, unit_to_mm: float) -> contextlib.AbstractContextManager[None]:
    """WHILE AN ASSEMBLY IS JOINED where its bodies touch: the bodies as the file draws them, measured beside it (fork_map.beside)
    and given when the join has taken FIRST_CARD_S. The join is a second on most assemblies and minutes on some (106 s on 70 bodies
    that overlap), and what a first card stands on, the names, sizes and volumes, is known before it."""
    from meshpipeline.cad.fork_map import beside
    from meshpipeline.engineer import bodies as BODIES
    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer import reading_steps as STEPS
    began = time.monotonic()

    def bodies() -> None:
        facts, arrays, whole = GF.bodies_drawn(gmsh)
        STEPS.step("")
        time.sleep(max(0.0, began + GF.FIRST_CARD_S - time.monotonic()))
        give.loaded = {"unit_to_mm": unit_to_mm, **give.reader, "as_drawn": whole}
        give.basics(facts, arrays, (BODIES.JOINED_LATER, *GF.MEASURED_LATER))
    return beside(bodies, "bodies before their join")


#: C (16 Dec): an FEA mesh is quadratic unless the engineer asks for linear (the product's own default)
DEFAULT_ORDER = 2
#: the element kinds this route makes (op "elements"); the first is what it makes when none is set
ELEMENT_KINDS = ("tetrahedra", "hexahedra", "hexahedra_by_splitting")
#: MESH-9's own limit in words, built from engines/gmsh/fea_tiny.TINY_SHARE (never a copy of its number)
TINY_SHARE_WORDS = f"{TINY_SHARE * 100:g}% of the element size"
#: the volume meshers by the engineer's name -> gmsh's Mesh.Algorithm3D
VOLUME_MESHERS = {"delaunay": 1, "frontal": 4, "hxt": 10}
#: THE FALLBACK when the engineer sets none and the measured speed table cannot say (gmsh's own default). With the table,
#: the default follows it (default_mesher): HXT measured about 5x faster than Delaunay at equal or better quality on
#: every benchmarked part (devtools/mesher_speed_bench, 21 Dec), so it fills the volume wherever its quality held on
#: that kind of part (engineer/mesher_speed.hxt_keeps_quality) - Areen, 20 Dec: "use whatever is fastest", no setting
DEFAULT_VOLUME_MESHER = "delaunay"
#: the default beside a structured face or part, whose quadrilaterals the tetrahedra meet through pyramids: gmsh's HXT
#: takes triangles only (its own words: "The HXT 3D meshing algorithm only supports triangles")
TAKES_QUADS = "delaunay"


def default_mesher(scene_facts: Any = None) -> str:
    """The volume mesher a build uses when the engineer sets none, for this part (its scene facts): HXT where the
    measured table keeps its quality on this kind of part, else DEFAULT_VOLUME_MESHER. Never raises."""
    try:
        from meshpipeline.engineer import mesher_speed as MS
        ok, _why = MS.hxt_keeps_quality(MS.seed(), MS.part_class(scene_facts if isinstance(scene_facts, dict) else {}))
        return "hxt" if ok else DEFAULT_VOLUME_MESHER
    except Exception:  # noqa: BLE001 - no table: gmsh's own default
        return DEFAULT_VOLUME_MESHER


def _diag(scene: Any) -> float | None:
    """The part's diagonal (mm) from the scene the session holds (engineer/scene.Scene), None when it has none."""
    try:
        return float(scene.diag) if scene is not None else None
    except Exception:      # noqa: BLE001 - a scene with no diagonal: the sizer's own fallback is said
        return None
#: hexahedra made by splitting every tetrahedron (and every surface triangle) come out at this share of the size
#: asked (0.39-0.42 on the block and the bracket), so the whole mesh is asked this much coarser (then 0.99-1.06x on
#: the block; the bracket's holes pull it finer, as its row says)
SPLIT_EDGE_PER_FIELD = 0.39


def _elements(gmsh, controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> int:
    order = DEFAULT_ORDER
    for c in controls:
        if c.get("op") != "elements":
            continue
        kind = str(c.get("kind") or ELEMENT_KINDS[0])
        order = int(c.get("order") or order)
        note = ""
        done = True
        if kind == "tetrahedra":
            note = "tetrahedra"
        elif kind == "hexahedra":
            gmsh.model.mesh.setTransfiniteAutomatic(recombine=True)
            own_way(gmsh, [t for _d, t in gmsh.model.getEntities(2)])
            gmsh.option.setNumber("Mesh.Recombine3DAll", 0)
            note = "hexahedra on every block-shaped volume (structured); tetrahedra where the shape is not a block"
        elif kind == "hexahedra_by_splitting":
            gmsh.option.setNumber("Mesh.SubdivisionAlgorithm", 2)
            note = "all hexahedra, each tetrahedron split in four (shapes are poorer than a swept or block mesh)"
        else:
            done = False
            note = f"gmsh's FEA route makes tetrahedra or hexahedra, not {kind}"
        applied.append({"id": c.get("id"), "op": "elements", "done": done,
                        "note": f"{note}, order {order}" if done else note})
    return order


#: a linear mesh with an element under this shape (minSICN) is said with the shape pass that can lift it - run only
#: when the engineer asks (it moves sizes away from the ones asked): the product's own FEA floor, read from
#: engines/gmsh/driver.SICN_FLOOR (never a copy of its number)
SLIVER_FLOOR = SICN_FLOOR


def _curved_words(before: float | None, after: float, where: str) -> str:
    """The worst shape of a quadratic mesh under the floor, before its middle nodes went onto the CAD and after: the two numbers
    say which of the two steps it comes from."""
    return ("worst element shape " + (f"{before:.3g} with straight edges, before the curving, and " if before is not None else "")
            + f"{after:.3g} with the middle nodes on the part's faces, under the {SLIVER_FLOOR:g} floor,{where}")


def _worst_tet4(gmsh) -> float | None:
    tags, _n = gmsh.model.mesh.getElementsByType(4)
    if not len(tags):
        return None
    return float(gmsh.model.mesh.getElementQualities(tags, "minSICN").min())


#: the engineer's shape passes (op "optimise"), by the name it gives them -> gmsh's own optimiser and what it does
OPTIMISERS = {
    "netgen": ("Netgen", "Netgen's optimiser: moves nodes and swaps edges to lift the worst shapes"),
    "relocate": ("Relocate3D", "gmsh's node relocation: moves inside nodes to better shapes"),
    "untangle": ("UntangleMeshGeometry", "gmsh's untangler: frees folded elements"),
    "gmsh": ("", "gmsh's own tetrahedron optimiser"),
}


def _worst_linear(gmsh) -> float | None:
    vals = []
    for etype in (4, 5, 6, 7):
        tags, _n = gmsh.model.mesh.getElementsByType(etype)
        if len(tags):
            vals.append(float(gmsh.model.mesh.getElementQualities(tags, "minSICN").min()))
    return min(vals) if vals else None


def _default_said(name: str) -> dict[str, Any]:
    """The volume mesher used when none is set, as defaults() tells it."""
    if name == "hxt":
        return {"value": "hxt", "words": "gmsh's HXT fills the volume on every vCPU unless set_volume_mesher picks "
                                         "delaunay or frontal (measured about 5x faster than Delaunay at equal or "
                                         "better quality on this kind of part). Beside a structured face or part "
                                         "it is Delaunay: HXT takes no quadrilaterals"}
    return {"value": name, "words": "gmsh's Delaunay fills the volume unless set_volume_mesher picks hxt or frontal"}


def _volume_mesher(gmsh, controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> str:
    """The volume mesher the engineer chose (the last one set), set on gmsh. "" = none set (default_mesher's stands)."""
    c = next((c for c in reversed(controls) if c.get("op") == "volume_mesher"), None)
    if c is None:
        return ""
    name = str(c.get("algorithm") or "")
    if name not in VOLUME_MESHERS:
        applied.append({"id": c.get("id"), "op": "volume_mesher", "done": False,
                        "note": f"{name or 'that'} is not a volume mesher here (" + ", ".join(VOLUME_MESHERS)
                                + "); the default volume mesher filled the volume"})
        return ""
    gmsh.option.setNumber("Mesh.Algorithm3D", VOLUME_MESHERS[name])
    applied.append({"id": c.get("id"), "op": "volume_mesher", "done": True,
                    "note": {"delaunay": "gmsh's Delaunay filled the volume", "frontal": "gmsh's Frontal mesher "
                             "filled the volume", "hxt": "gmsh's HXT (parallel Delaunay) filled the volume"}
                    .get(name, name)})
    return name


def machine_cpus() -> int:
    """The vCPUs this machine gives the build: the job's CPU quota (engines/determinism.job_cpus), never the host's."""
    from meshpipeline.engines.determinism import job_cpus
    return job_cpus()


def _machine_threads(gmsh, mesher: str, job: dict[str, Any]) -> None:
    """HXT RUNS ON THE MACHINE'S vCPUs, up to its measured best (engines/mesher_cores; Areen, 20 Dec: "use the machine"): its fill is parallel, so with HXT gmsh
    is given the machine's vCPUs (the job's `machine_cpus`, else this machine's quota). Delaunay fills on one thread;
    it keeps the route's own thread count."""
    if (mesher or DEFAULT_VOLUME_MESHER) != "hxt":
        return
    n = int(job.get("machine_cpus") or 0) or machine_cpus()
    from meshpipeline.engines.mesher_cores import cores
    gmsh.option.setNumber("General.NumThreads", cores("hxt", n))


def _optimise(gmsh, controls: list[dict[str, Any]], result: dict[str, Any]) -> None:
    """The shape passes the engineer asked for on the linear mesh, in order, each one said with the worst shape
    before and after it (a pass that makes the worst shape worse is still said, never hidden)."""
    for c in controls:
        if c.get("op") == "optimise" and str(c.get("method") or "") in ("mmg", "mend"):
            _own_pass(gmsh, c, result)
            continue
        if c.get("op") != "optimise" or str(c.get("method") or "") not in OPTIMISERS:
            continue
        name, words = OPTIMISERS[str(c["method"])]
        passes = max(1, min(int(c.get("passes") or 1), 5))
        before = _worst_linear(gmsh)
        try:
            gmsh.model.mesh.optimize(name, niter=passes)
        except Exception as exc:      # noqa: BLE001 - the mesh as it was, said
            result["applied"].append({"id": c.get("id"), "op": "optimise", "done": False,
                                      "note": f"{words} did not run: {exc}"})
            continue
        after = _worst_linear(gmsh)
        result["applied"].append({"id": c.get("id"), "op": "optimise", "done": True,
                                  "note": f"{words}, {passes} pass(es): worst shape {before:.3g} -> {after:.3g}"
                                  if before is not None and after is not None else words})


def _short_plan(h: float, growth: float, estimate: Any, volume_mm3: float) -> dict[str, Any]:
    """MESH-24's plan on this route. MEASURED OR NOTHING (wave 9 decision 6): the element budget is a share of the
    plan's MEASURED count (`estimate`; none since the estimate was removed on 21 Dec, so no budget) and the density its fields are costed
    at is that count over the part's volume at the size `h` they are read against - never fea_short's fixed floor or
    default density. No measured count: no budget at all."""
    plan: dict[str, Any] = {"base_size_m": h, "zones": [], "growth": growth}
    try:
        n = float((estimate or {}).get("elements") or 0.0)
    except (TypeError, ValueError, AttributeError):
        n = 0.0
    if n > 0 and volume_mm3 > 0 and h > 0:
        plan["estimate"] = {"elements": n}
        plan["per_h3"] = n * h ** 3 / volume_mm3
    return plan


def _budget_words(short: dict[str, Any]) -> str:
    """What the budget was, said as the code applied it."""
    from meshpipeline.engines.gmsh.fea_short import BUDGET_SHARE
    if short.get("budget") is None:
        return "no element budget (no measured count for this plan)"
    return (f"an element budget of {int(short['budget']):,} ({BUDGET_SHARE * 100:g}% of the measured count)"
            + (f", {short['left']} left as drawn by it" if short.get("left") else ""))


def _small_features(gmsh, controls: list[dict[str, Any]], sizer: Any, field: int | None,
                    applied: list[dict[str, Any]], *, estimate: Any = None,
                    volume_mm3: float = 0.0) -> dict[str, Any]:
    """The tiny-feature clean-up the engineer set (the last one): MESH-9's merges (a face far narrower than the
    elements meshed with a neighbour, a chain of tiny edges meshed through) and MESH-24's short edges sized at their
    own length, both read at the smallest part size. Returns the merges (for the surface stage and the naming).
    `estimate`: the plan's measured count (the session's count probe), budgeting MESH-24 (_short_plan)."""
    c = next((c for c in reversed(controls) if c.get("op") == "small_features"), None)
    from meshpipeline.engineer.surface_cross import GROWTH_ATTRIBUTE
    gmsh.model.setAttribute(GROWTH_ATTRIBUTE, [repr(float(sizer.growth))])      # (a spot's finer size grows at it too)
    if c is None:
        return {}
    from meshpipeline.engineer import gmsh_sizes as SIZES_NOW
    from meshpipeline.engines.gmsh import fea_short as SHORT
    from meshpipeline.engines.gmsh import fea_tiny as TINY

    h = min((float(b) for b, _ in sizer.base.values()), default=sizer._owner_base())
    # a short edge's size grows away at the growth Opus set (set_growth), else the sizer's own default growth - the
    # same rate every other size on this mesh grows at
    growth = float(sizer.growth)
    merges: dict[str, Any] = {}
    said = []
    changed = 0
    try:
        if c.get("merge", True):
            asked = float(c["width_mm"]) if c.get("width_mm") else None
            merges = TINY.plan_merges(gmsh, TINY.cfd_plan(h), width=asked, explain=True)
            TINY.apply(gmsh, merges)
            changed += len(merges.get("faces") or {}) + len(merges.get("chains") or [])
            said.append(f"{len(merges.get('faces') or {})} tiny face(s) meshed with a neighbour, "
                        f"{len(merges.get('chains') or [])} chain(s) of tiny edges meshed through")
            if asked is not None:
                said.append(_merge_words(asked, merges))
            elif not merges.get("faces"):
                said.append(_none_merged(merges))
        if c.get("size", True):
            skip = {int(x) for ch in merges.get("chains") or [] for x in ch}
            short = SHORT.plan_short(gmsh, _short_plan(h, growth, estimate, volume_mm3), skip=skip,
                                     skip_faces={int(s) for s in merges.get("faces") or {}}, measured=True)
            ids, _bounds = SHORT.fields(gmsh, short, h, growth)
            for i in ids:
                # beyond its reach a short edge's field says nothing (the part sizes stand there)
                gmsh.model.mesh.field.setNumber(i, "StopAtDistMax", 1)
            if ids:
                both = gmsh.model.mesh.field.add("Min")
                gmsh.model.mesh.field.setNumbers(both, "FieldsList", ([field] if field is not None else []) + ids)
                SIZES_NOW.background(gmsh, both)
            rows = short.get("edges") or []
            changed += len(rows)
            said.append(f"{sum(1 for r in rows if int(r['dim']) == 1)} short edge(s) and "
                        f"{sum(1 for r in rows if int(r['dim']) == 2)} narrow face(s) given elements of their own "
                        f"size ({_budget_words(short)})")
    except Exception as exc:      # noqa: BLE001 - the faces as drawn, said
        applied.append({"id": c.get("id"), "op": "small_features", "done": False,
                        "note": f"the small-feature clean-up did not run ({str(exc)[:200]}); every face as drawn"})
        return {}
    # NOTHING CHANGED IS NOT "DONE" (clean-out E1, 18 Dec: "0 tiny face(s) meshed" was done: True on the live job)
    applied.append({"id": c.get("id"), "op": "small_features", "done": changed > 0,
                    "note": ("" if changed else "not applied: nothing on this part was small enough to change; ")
                            + f"small features read against {h:.3g} mm elements: " + "; ".join(said)})
    return merges


def _structured(gmsh, controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Structured faces / parts (op "structured"): gmsh's transfinite + recombine on those it can take (a face with 3
    or 4 corners, a part with 5 or 6 sides). Returns what was asked, for the check after the mesh is made."""
    asked = []
    for c in controls:
        if c.get("op") != "structured":
            continue
        tags = [(2, int(str(f)[1:])) for f in c.get("faces") or [] if str(f)[1:].isdigit()]
        tags += [(3, int(str(p)[1:])) for p in c.get("parts") or [] if str(p)[1:].isdigit()]
        # only what can take it is set: gmsh would otherwise make every 4-cornered face of a part that cannot
        # quadrilaterals (faces nobody asked for, met by pyramids)
        off = [dt for dt in tags if not _can_be_structured(gmsh, *dt)]
        tags = [dt for dt in tags if dt not in off]
        if off:
            applied.append({"id": c.get("id"), "op": "structured", "done": False,
                            "note": "not structured (a face needs 3-4 corners and no holes, a part 5-6 such faces; "
                                    "split it, or keep it tetrahedra): "
                                    + ", ".join(f"{'F' if d == 2 else 'P'}{t}" for d, t in off)})
        if not tags:
            continue
        try:
            gmsh.model.mesh.setTransfiniteAutomatic(tags, recombine=True)
            own_way(gmsh, [abs(int(t)) for _d, t in [x for x in tags if x[0] == 2]
                           + gmsh.model.getBoundary([x for x in tags if x[0] == 3], combined=False)])
        except Exception as exc:      # noqa: BLE001 - the mesh unstructured there, said
            applied.append({"id": c.get("id"), "op": "structured", "done": False,
                            "note": f"gmsh could not set them structured: {str(exc)[:200]}"})
            continue
        asked.append({"c": c, "tags": tags})
    return asked


def _can_be_structured(gmsh, dim: int, tag: int) -> bool:
    """Whether gmsh's transfinite meshing can take this face (one loop of 3-4 curves) or part (5-6 such faces)."""
    def face_ok(s: int) -> bool:
        try:
            loops = gmsh.model.occ.getCurveLoops(s)[0]
        except Exception:      # noqa: BLE001 - an older gmsh: judged by its curves alone
            loops = [0]
        curves = gmsh.model.getBoundary([(2, s)], combined=False, oriented=False)
        return len(loops) == 1 and 3 <= len(curves) <= 4
    try:
        if dim == 2:
            return face_ok(tag)
        faces = [abs(t) for _d, t in gmsh.model.getBoundary([(3, tag)], combined=False, oriented=False)]
        return 5 <= len(faces) <= 6 and all(face_ok(s) for s in faces)
    except Exception:      # noqa: BLE001 - not known: not set
        return False


def _structured_built(gmsh, asked: list[dict[str, Any]], applied: list[dict[str, Any]]) -> None:
    """Which of the asked faces / parts came out structured (quadrilaterals / hexahedra on them)."""
    for a in asked:
        took, left = [], []
        for d, t in a["tags"]:
            types = [int(x) for x in gmsh.model.mesh.getElements(d, t)[0]]
            want = (3, 10, 16) if d == 2 else (5, 12, 17)
            (took if any(x in want for x in types) else left).append(f"{'F' if d == 2 else 'P'}{t}")
        note = ("structured: " + ", ".join(took)) if took else "none came out structured"
        if left:
            note += "; gmsh left these unstructured: " + ", ".join(left)
        if any(d == 2 for d, _t in a["tags"]) and took:
            note += ". A quadrilateral face meets the tetrahedra through pyramids"
        applied.append({"id": a["c"].get("id"), "op": "structured", "done": bool(took), "note": note})


def _own_pass(gmsh, c: dict[str, Any], result: dict[str, Any]) -> None:
    """The product's own shape passes on the straight tetrahedra: MMG3D (remeshes inside each part round the worst
    elements, the surface kept) or the local mend (moves and reconnects nodes only round the elements past the
    limits). Said with the worst shape before and after; a pass that cannot run leaves the mesh as it was."""
    method = str(c.get("method"))
    vols = [int(t) for _d, t in gmsh.model.getEntities(3)]
    before = _worst_linear(gmsh)
    try:
        if method == "mmg":
            from meshpipeline.engines import fea_mmg as MMG

            rec = MMG.improve(gmsh, vols)
            if not rec.get("ran"):
                result["applied"].append({"id": c.get("id"), "op": "optimise", "done": False,
                                          "note": f"MMG3D did not run: {rec.get('why')}"})
                return
            words = f"MMG3D remeshed inside {rec.get('kept', 0)} of {len(vols)} part(s) (kept where it was better)"
        else:
            from meshpipeline.engineer.gmsh_facts import SHAPE_FLOOR
            from meshpipeline.engines import fea_mend as MEND

            # THE MEND AIMS AT THE FLOOR THE ENGINEER WORKS TO (17 Dec, a 255-face IGES: 25 elements under the corner
            # scaled Jacobian 0.1 stayed, because the mend aimed only at the aspect and dihedral limits): the corner
            # scaled Jacobian floor is one of its targets too
            # (this model is in millimetres: the mend tells its places from metres times `scale`)
            recs = MEND.mend_shapes_model(gmsh, vols, scale=1000.0, targets=[
                {"id": "floor", "figure": "scaled_jacobian", "op": ">=", "target": float(SHAPE_FLOOR)}])
            fixed = sum(int(r.get("mended") or 0) + int(r.get("moved_inside") or 0) + int(r.get("moved_on_cad") or 0)
                        for r in recs)
            words = ("; ".join(w for w in (f"the local mend changed {fixed:,} node(s) or element(s) round the worst shapes",
                                           MEND.holes_words(recs)) if w)
                     if recs else "the local mend found no element past the shape limits")
    except Exception as exc:      # noqa: BLE001 - the mesh as it was, said
        result["applied"].append({"id": c.get("id"), "op": "optimise", "done": False,
                                  "note": f"{method} did not run: {str(exc)[:200]}"})
        return
    after = _worst_linear(gmsh)
    result["applied"].append({"id": c.get("id"), "op": "optimise", "done": True,
                              "note": f"{words}: worst shape {before:.3g} -> {after:.3g}"
                              if before is not None and after is not None else words})


def _compounds(gmsh, controls: list[dict[str, Any]], result: dict[str, Any]) -> None:
    """Faces meshed as one (op "mesh_faces_as_one"): the mesher lays one surface mesh over them, so a sliver face
    between them no longer forces tiny elements along its edges. The CAD is unchanged."""
    for c in controls:
        if c.get("op") != "mesh_faces_as_one":
            continue
        tags = [int(str(f)[1:]) for f in c.get("faces") or [] if str(f).startswith("F") and str(f)[1:].isdigit()]
        apart = _apart(gmsh, tags)
        if apart:
            # NOT APPLIED UNLESS THEY TOUCH (clean-out E4, 18 Dec): faces with no edge in common cannot carry one
            # surface mesh; gmsh took them without a word and the row said "meshed as one"
            result["applied"].append({"id": c.get("id"), "op": "mesh_faces_as_one", "done": False,
                                      "note": "not applied: " + apart + "; each face was meshed on its own"})
            continue
        try:
            tags = as_one.join(gmsh, tags)
            own_way(gmsh, tags)
            result["applied"].append({"id": c.get("id"), "op": "mesh_faces_as_one", "done": True,
                                      "note": "faces " + ", ".join(f"F{t}" for t in tags) + " meshed as one"})
        except Exception as exc:      # noqa: BLE001
            result["applied"].append({"id": c.get("id"), "op": "mesh_faces_as_one", "done": False,
                                      "note": f"gmsh could not mesh them as one: {exc}"})


def _apart(gmsh, tags: list[int]) -> str:
    """Why these faces cannot be meshed as one, or "": fewer than two, a face not in the part, or faces that do not
    all join through edges they share."""
    have = {t for _d, t in gmsh.model.getEntities(2)}
    missing = [t for t in tags if t not in have]
    if missing:
        return "the part has no face " + ", ".join(f"F{t}" for t in missing)
    if len(set(tags)) < 2:
        return "it takes two or more faces"
    edges = {t: {abs(e) for _d, e in gmsh.model.getBoundary([(2, t)], oriented=False)} for t in set(tags)}
    seen, todo = set(), [tags[0]]
    while todo:
        t = todo.pop()
        if t in seen:
            continue
        seen.add(t)
        todo += [u for u in edges if u not in seen and edges[u] & edges[t]]
    alone = sorted(set(tags) - seen)
    if alone:
        return ", ".join(f"F{t}" for t in alone) + " share no edge with " + ", ".join(f"F{t}" for t in sorted(seen))
    return ""


def _plain(controls: list[dict[str, Any]]) -> str:
    """The commands that make a mesh from the CAD (every rework left out, ids left out), to compare two builds."""
    return json.dumps([{k: v for k, v in c.items() if k != "id"} for c in controls if c.get("op") != "rework"],
                      sort_keys=True)


#: what a build leaves of its mesh
_MESH_FILES = ("mesh.msh", "mesh_facts.npz", "elements.npz", "mesh_facts.json")


class _Late:
    """The part's CAD, read when a local fix first asks for it: one that finds nothing to change never does."""

    def __init__(self, read: Callable[[], Any]):
        self._read, self._cad = read, None

    def __getattr__(self, name: str) -> Any:
        if self._cad is None:
            self._cad = self._read()
        return getattr(self._cad, name)

    def close(self) -> None:
        if self._cad is not None:
            self._cad.close()


def _as_binary(gmsh, src: Path, dst: Path) -> None:
    gmsh.model.add("as_binary")
    try:
        gmsh.merge(str(src))
        gmsh.option.setNumber("Mesh.SaveAll", 1)
        gmsh.option.setNumber("Mesh.Binary", 1)
        gmsh.write(str(dst))
    finally:
        gmsh.model.remove()


def _opened(gmsh, path: Path, elements: int) -> Callable[[], str]:
    """gmsh opening a mesh file on a thread of its own; called, it waits and says why gmsh could not, or ""."""
    from concurrent.futures import ThreadPoolExecutor

    def read() -> str:
        gmsh.model.add("written")
        try:
            gmsh.merge(str(path))
            got = sum(len(t) for t in gmsh.model.mesh.getElements(3)[1])
            return "" if got == elements else f"it reads {got:,} of its {elements:,} elements"
        except Exception as exc:  # noqa: BLE001 - whatever gmsh says of the file is the answer
            return str(exc)[:200]
        finally:
            gmsh.model.remove()

    pool = ThreadPoolExecutor(1)
    job = pool.submit(read)
    pool.shutdown(wait=False)
    return job.result


def _same_rework(a: dict[str, Any], b: dict[str, Any]) -> bool:
    def asked(c: dict[str, Any]) -> dict[str, Any]:
        args = {k: v for k, v in (c.get("args") or {}).items() if k != "most_elements"}
        return {"base": str(c.get("base")), "tool": c.get("tool"), "where": c.get("where") or {}, "args": args}
    return asked(a) == asked(b)


def _rework(gmsh, job: dict[str, Any], out: Path, controls: list[dict[str, Any]], scene: dict[str, Any],
            result: dict[str, Any]) -> None:
    """Mark and send back: the reworks on their base build's mesh (the last rework's base), each one area changed
    with the product's region tools and every element outside it kept as it was. The mesh was made here, or the base
    cannot be reworked and the build fails with the reason (clean-out E5, 18 Dec: it quietly became a full remesh) -
    Opus chooses then: a full rebuild without the rework, or a rework on another build.
    AT THE COST OF ITS AREA (22 Dec: 29 nodes moved on 4.3 million elements took 673 s, and a rework that found
    nothing to change 346 s): each area is worked on a cut of the mesh round it (gmsh/local_window), only what changed
    is measured, the mesh file is the base's with those rows changed, and a build that changed nothing is its base."""
    import numpy as np

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engines.fea_engineer import build_growth
    from meshpipeline.engines.gmsh import fea_region_tools as RT
    from meshpipeline.engines.gmsh import file_triangles as FT
    from meshpipeline.engines.gmsh import local_window as LW
    from meshpipeline.engines.gmsh.msh_file import MshFile

    reworks = [c for c in controls if c.get("op") == "rework"]
    base = str(reworks[-1].get("base") or "")
    bdir = out.parent / base
    took: dict[str, float] = result.setdefault("rework_seconds", {})
    clock = [time.monotonic()]

    def step(name: str) -> None:
        now = time.monotonic()
        took[name] = round(took.get(name, 0.0) + now - clock[0], 2)
        print(f"rework: {name} {now - clock[0]:.1f} s", flush=True)
        clock[0] = now

    def row(c: dict[str, Any], done: bool, note: str) -> None:
        result["applied"].append({"id": c.get("id"), "op": "rework", "done": done, "note": note})

    def refuse(why: str) -> None:
        result["applied"] = [a for a in result["applied"] if a.get("op") != "rework"]
        for c in reworks:
            row(c, False, why)
        result["error"] = f"the rework could not run: {why}. Nothing was built, and its base stands as it was"
    try:
        base_job = json.loads((bdir / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return refuse(f"there is no build {base} to rework")
    from meshpipeline.engineer import controls as CTL
    if other := CTL.changed_since(base_job.get("controls"), controls):
        return refuse(f"{base} was meshed with other commands ({other}), and a rework keeps the mesh as it was")
    k = float(job.get("unit_to_mm") or 1.0)
    try:
        try:
            msh = MshFile.read(bdir / "mesh.msh")
        except ValueError:             # (a mesh kept as text: gmsh writes it as its binary file, once)
            _as_binary(gmsh, bdir / "mesh.msh", out / "base.msh")
            msh = MshFile.read(out / "base.msh")
            (out / "base.msh").unlink()
    except Exception as exc:      # noqa: BLE001 - not a mesh file: said, nothing built
        return refuse(f"the mesh of {base} could not be read ({str(exc)[:160]})")
    if {b.kind for b in msh.elements if b.dim == 3} not in ({4}, {11}):
        return refuse(f"{base} holds hexahedra, prisms or pyramids and the region tools rework tetrahedra only "
                      "(a size on those faces refines them in a full rebuild)")
    for name in _MESH_FILES:            # (one left here may be shared with another build: never written into)
        (out / name).unlink(missing_ok=True)
    whole = was = LW.Whole.of(msh, GF.each_of(bdir, msh))
    step("read the mesh")
    # read as the build read it: the faces the mesh names are the bonded, prepared part's (the tools work in metres)
    # (a triangle file has no CAD faces: its own triangles stand in for them)
    cad = _Late(lambda: FT.of_scene(Path(job["scene"]))
                or RT.Cad(job["cad"], load=lambda: GF.load(gmsh, job["cad"], k, job.get("reading"),
                                                              kept=Path(job["scene"]).parent, scene=job["scene"])))
    # the rework regrades at the growth Opus set (set_growth), else the sizer's default - the rate every other size
    # on this mesh grows at (clean-out fea R1, 20 Dec: it was the region tools' own 1.3 whatever Opus set)
    rate = build_growth(controls)
    in_base = [c for c in base_job.get("controls") or [] if c.get("op") == "rework"]
    changed, opened = False, None
    try:
        for c in reworks:
            if str(c.get("base")) != base:
                if any(_same_rework(c, b) for b in in_base):
                    row(c, True, f"made on {c.get('base')} and kept in {base}, which this build works on")
                else:
                    row(c, False, f"reworks {c.get('base')}, not {base} (one base per build)")
                continue
            tool = str(c.get("tool"))
            try:
                rows, where = whole.area(c.get("where") or {})
                args = {**(c.get("args") or {}), "growth": rate}
                if tool == "script":
                    args["with"] = {"cad": job["cad"], "to_mm": k, "cores": int(job.get("threads") or 1)}
                whole, got = LW.rework(whole, cad, tool, rows, args, GF.tet_measures)
                changed = changed or got.ok
                step(f"{tool} on the area")
            except Exception as exc:  # noqa: BLE001 - an area the tools cannot rework stays as it was; never fatal
                row(c, False, f"{tool} could not rework that area ({type(exc).__name__}: {str(exc)[:160]}); it is as "
                              f"it was in {base}")
                continue
            row(c, bool(got.ok), f"{tool} on {where} ({len(rows):,} elements of {base}): " + (got.note or got.status)
                + ("" if got.ok else "; that area is as it was in " + base))
        if not changed:
            _as_base(bdir, out, base, base_job, result, controls)
            step("handed back the base")
            return
        gap = LW.unnamed(whole) or LW.closed(whole, was)
        step("checked it is closed")
        if gap:
            return refuse(f"the mesh would not be whole after it ({gap})")
        whole.msh.write(out / "mesh.msh")
        step("wrote the mesh")
        # gmsh itself opens what was written, while the rest is measured (every reader after this one does)
        opened = _opened(gmsh, out / "mesh.msh", len(whole.tags))
        facts, arrays = GF.mesh_facts(whole.msh, each=whole.each)
        facts["order"] = 2 if whole.conn.shape[1] == 10 else 1
        CURVE.still_there(bdir, whole.mid, facts, arrays)
        # (the base's own finer places, and the areas made finer here)
        from meshpipeline.engineer import asked_places as AP
        was_facts = json.loads((bdir / "mesh_facts.json").read_text(encoding="utf-8"))
        if was_facts.get("lost_tips"):          # (a local repair moves no element past the faces it has)
            facts["lost_tips"] = was_facts["lost_tips"]
        facts["finer"] = [*(was_facts.get("finer") or []),
                          *AP.finer([{**c, "op": "size", "size_mm": (c.get("args") or {}).get("size_mm"), "where": _area_refs(c)}
                                     for c in reworks if (c.get("args") or {}).get("size_mm")], scene, rate - 1.0)]
        walls = GF.through_wall(scene, facts.get("faces") or {})
        if walls:
            facts["through_wall"] = walls
        step("measured it")
        kept = _joints_kept(bdir, whole.changed_faces)
        _joints(whole.msh, controls, facts, result, kept=kept)
        step("checked the joints")
        crossed = THROUGH.rework(whole.msh, job, facts, result, was_facts, bool(whole.changed_faces))
        step("checked no part goes through another")
        if crossed:
            opened()
            (out / "mesh.msh").unlink()
            return refuse(f"{crossed}, which they did not, or not as deep, in {base}; the mesh of {base} is still there, as it was")
        bad = opened()
        step("gmsh opened the file")
        if bad:
            (out / "mesh.msh").unlink()
            return refuse(f"gmsh cannot open the mesh it leaves ({bad})")
    finally:
        if opened:
            opened()             # (gmsh is read by one at a time)
        cad.close()
    _rows_again(bdir, controls, facts, arrays, result)
    result["applied"].append({"id": None, "op": "rework", "done": True,
                              "note": f"every other command is as in {base}: its mesh outside the reworked areas is "
                                      "unchanged"})
    result["elements"] = int(facts["elements"])
    np.savez_compressed(out / "mesh_facts.npz", **arrays)
    GF.keep_each(out, whole.tags, whole.each)
    write_json(out / "mesh_facts.json", facts)
    step("wrote the measures")
    result.update(ok=True, mesh_path=str(out / "mesh.msh"), facts_path=str(out / "mesh_facts.json"),
                  arrays_path=str(out / "mesh_facts.npz"), reworked=base)


def _area_refs(c: dict[str, Any]) -> list[Any]:
    """A rework's area as the places a size is asked at."""
    where = c.get("where") or {}
    return list(where.get("faces") or []) or list(where.get("places") or []) \
        or [w for w in ({k: where[k] for k in ("box", "point", "radius_mm") if k in where},) if w]


def _joints_kept(bdir: Path, changed: set[int]) -> dict[str, Any] | None:
    """The base build's joints when no face that meets another part was touched (they are the same then), else None."""
    try:
        got = json.loads((bdir / "mesh_facts.json").read_text(encoding="utf-8")).get("joints") or {}
    except (OSError, ValueError):
        return None
    if got.get("error") or got.get("pairs_total") or "pairs" not in got:
        return None
    meet = {f for r in got["pairs"] for f in (*(r.get("touch_faces") or []),
                                              *(x for v in (r.get("gap_faces") or {}).values() for x in v))}
    return None if meet & {f"F{t}" for t in changed} else got


def _rows_again(bdir: Path, controls: list[dict[str, Any]], facts: dict[str, Any], arrays: dict[str, Any], result: dict[str, Any]) -> None:
    """The base's commands on the mesh as it is now (stands.rows_of), measured again as a build's own are."""
    from meshpipeline.engineer.mesh_facts import MeshFacts
    from meshpipeline.engineer.size_rows import solid_rows
    stood, notes = ST.rows_of(bdir, controls)
    mine = {str(r.get("id")) for r in result["applied"]}           # (its reworks and its joints have theirs)
    result["applied"] += [r for r in stood if str(r["id"]) not in mine and r.get("op") != "rework"]
    result["notes"] += notes
    ST.before_measuring(result)
    if scale := ST.result_of(bdir).get("size_factor"):
        result["size_factor"] = scale
    solid_rows(controls, result["applied"], MeshFacts(facts, arrays), scale=float(scale or 1.0))
    _limits(controls, facts, result["applied"])
    _rest_rowed(controls, result["applied"])


def _as_base(bdir: Path, out: Path, base: str, base_job: dict[str, Any], result: dict[str, Any], controls: list[dict[str, Any]]) -> None:
    """No rework changed anything: this build is its base, the same files (linked, not written again)."""
    for name in _MESH_FILES:
        src, dst = bdir / name, out / name
        if not src.exists():
            continue
        try:
            if name.endswith(".json"):          # (the session adds to it)
                raise OSError
            dst.hardlink_to(src)
        except OSError:
            shutil.copyfile(src, dst)
    facts = json.loads((out / "mesh_facts.json").read_text(encoding="utf-8"))
    was = ST.result_of(bdir)
    result.update({k: was[k] for k in (ST.AS_MADE, "size_factor") if k in was})
    stood, notes = ST.rows_of(bdir, controls, measured=True)
    mine = {str(r.get("id")) for r in result["applied"]}
    result["applied"] += [r for r in stood if str(r["id"]) not in mine and r.get("op") not in ("rework", "quality_limits")]
    result["notes"] += notes
    _limits(controls, facts, result["applied"])                    # (limits may be set since: they change no element)
    _rest_rowed(controls, result["applied"])
    result["applied"].append({"id": None, "op": "rework", "done": True,
                              "note": f"no rework changed anything, so this build is {base}, the same mesh: nothing was "
                                      "built or measured again"})
    result.update(ok=True, elements=int(facts["elements"]), mesh_path=str(out / "mesh.msh"),
                  facts_path=str(out / "mesh_facts.json"), arrays_path=str(out / "mesh_facts.npz"), reworked=base,
                  same_as=base)


def _none_merged(merges: dict[str, Any]) -> str:
    """Why MESH-9 merged no face at its own limit: the narrowest face against that limit, or the faces kept and why."""
    kept, nar = merges.get("kept") or [], merges.get("narrowest")
    if kept:
        return "no face merged: " + ", ".join(f"F{r['face']} ({r['width_m']:.3g} mm, {r['why']})" for r in kept[:12])
    if nar:
        return (f"no face merged: the narrowest face, F{nar['face']}, is {nar['width_m']:.3g} mm wide, and a face merges "
                f"only under {TINY_SHARE_WORDS} ({float(merges.get('limit_m') or 0.0):.3g} mm here, less where the "
                "elements are finer)")
    return "no face merged: the part has no face to measure"


def _merge_words(asked: float, merges: dict[str, Any]) -> str:
    """What the engineer's own width did (MESH-9 with width_mm): each face narrower merged into which, each kept as
    drawn and why, or that no face is that narrow."""
    rows, kept = merges.get("rows") or [], merges.get("kept") or []
    if not rows and not kept:
        return (f"no face is narrower than {asked:.3g} mm, so none was merged (a face that only narrows to a point at "
                "one end is not narrow)")
    out = []
    if rows:
        out.append(f"faces narrower than {asked:.3g} mm merged: " + ", ".join(
            f"F{r['face']} ({r['width_m']:.3g} mm) into F{r['into']}" for r in rows[:12]))
    if kept:
        out.append("kept as drawn: " + ", ".join(f"F{r['face']} ({r['width_m']:.3g} mm, {r['why']})" for r in kept[:12]))
    return "; ".join(out)


#: why a size can miss by more than 5% with these meshers (measured 19 Dec, gfea_modes sweep): hexahedra made by
#: splitting tetrahedra came out 0.80-1.06 times the size; frontal Delaunay does not settle on thick parts (1.09-1.15)
SPLIT_WHY = "hexahedra made by splitting tetrahedra land only within about 20% of the size asked"
FRONTAL_WHY = "the frontal volume mesher lands only within about 15% of the size asked on thick parts"


def _off_why(gmsh) -> str:
    """The mesher's own spread around the size asked, said on a size row that misses it."""
    if int(gmsh.option.getNumber("Mesh.SubdivisionAlgorithm")) == 2:
        return SPLIT_WHY
    return FRONTAL_WHY if int(gmsh.option.getNumber("Mesh.Algorithm3D")) == 4 else ""


def _landing(gmsh) -> tuple[float, float]:
    """(whole-mesh factor, volume factor) that make the sizes asked land (TET_EDGE_PER_FIELD, SPLIT_EDGE_PER_FIELD);
    a structured (transfinite) volume takes its counts from its edges and is not changed by either. A part read from
    triangles has its faces at the volume's factor too: its facets are flat, and coarser faces on them gave up to three
    times as many poor elements (22 Dec: a bus 1,241 under 0.1 against 502)."""
    from meshpipeline.engineer.gmsh_prep import from_triangles
    if int(gmsh.option.getNumber("Mesh.SubdivisionAlgorithm")) == 2:
        return 1.0 / SPLIT_EDGE_PER_FIELD, 1.0
    volume = field_for(1.0, int(gmsh.option.getNumber("Mesh.Algorithm3D")))
    return (volume, 1.0) if from_triangles(gmsh) else (1.0, volume)


def _uncross(gmsh, notes: list[str] | None, settle: Any = None, at: Any = None, row: dict[str, Any] | None = None) -> None:
    """OPUS'S FIX "finer": the surface mesh freed of the places where it crosses itself (engineer/surface_cross), before the
    volume. The faces that cross are all that changes, never the whole surface; a part whose triangles are all there is of it
    is left as it is. `at`: that fix, for the faces or the place it names (engineer/spot.others), and what came of it goes on
    its `row`."""
    from meshpipeline.engineer import gmsh_sizes as SIZES_NOW
    from meshpipeline.engineer import surface_cross as CROSS
    from meshpipeline.engineer.gmsh_prep import can_mesh_again

    if not can_mesh_again(gmsh):
        return

    def remesh(what: list[tuple[int, int]] | None) -> None:
        t0 = time.monotonic()
        # (a surface whose tiny edges were settled by moving nodes is made again whole)
        what = what if settle is None else None
        CROSS.again(gmsh, what)
        if settle is not None:
            settle()
        print(f"surface_cross: {len([1 for d, _t in what if d == 2]) if what else 'all'} face(s) "
              f"meshed again in {time.monotonic() - t0:.1f} s")
        _tips(gmsh)

    made = _tips(gmsh)
    undo = SPOT.holder(gmsh)
    try:
        # (two parts that only touch along a line cross at any size: no finer size is tried on them, engineer/spot)
        now = CROSS.find(gmsh)
        pairs = now["pairs"]
        if not pairs:
            return              # (nothing crosses inside what is filled together)
        leave = frozenset(k for k, on in SPOT.touching(gmsh, pairs).items() if on) | SPOT.others(now, at)
        finer = len(leave) < len(pairs)
        got = CROSS.mend(gmsh, remesh, SIZES_NOW.background_now(), finer=finer, undo=undo,
                         leave=leave if finer else frozenset())
    except Exception as exc:    # (it is told, with the surface as it was, never left to guess)
        print(f"surface_cross failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        undo()
        raise SPOT.Stopped(f"this fix did not work ({type(exc).__name__}: {exc}); the surface is as it was before it",
                           [], [], [], kind="fix") from exc
    if got:
        print(f"surface_cross: {got['first']} crossing(s) -> {got['left']} in {got['rounds']} round(s), "
              f"{got['between']} of them between two bodies")
        if row is not None:
            row.update(done=got["left"] < got["first"], note=f"{row['note']}. {SPOT.finer_words(got)}")
        if notes is not None:
            notes.append(got["words"])
    if notes is not None and made:
        notes.append(f"{made} sharp tip{'s' if made != 1 else ''} the surface mesher left out or made flat (thinner there "
                     "than any one size) meshed again in rings on the CAD, up to the point")


def _mm(at: Any) -> str:
    return f"({', '.join(f'{float(v):.4g}' for v in at)}) mm"


def _worst_at(gmsh, kinds: tuple[int, ...]) -> str:
    """Where the worst element of these kinds is (minSICN): " at (x, y, z) mm in P1", "" when there is none."""
    worst, tag = float("inf"), 0
    for kind in kinds:
        tags, _n = gmsh.model.mesh.getElementsByType(kind)
        if len(tags):
            q = gmsh.model.mesh.getElementQualities(tags, "minSICN")
            if float(q.min()) < worst:
                worst, tag = float(q.min()), int(tags[int(q.argmin())])
    if not tag:
        return ""
    _kind, nodes, _dim, part = gmsh.model.mesh.getElement(tag)
    at = [gmsh.model.mesh.getNode(int(n))[0] for n in nodes]
    return f" at {_mm([sum(float(p[k]) for p in at) / len(at) for k in range(3)])} in P{part}"


def _tips(gmsh) -> int:
    """The sharp tips the surface mesh lost, made again (engineer/surface_tips); how many. Never fatal."""
    from meshpipeline.engineer.surface_tips import make_tips

    try:
        return make_tips(gmsh)
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the tip is left as the mesher made it
        print(f"surface_tips failed: {exc}", file=sys.stderr)
        return 0


def _bare(gmsh, notes: list[str] | None) -> None:
    """The surface triangles no element stands behind, taken out of the filled mesh and told (22 Dec, a bracket whose crossing
    was cut out: 32 of them stood in the finished mesh, and writing its files failed on the first)."""
    from meshpipeline.engineer.surface_cross import drop_bare
    n, area, faces = drop_bare(gmsh)
    if n:
        on = ", ".join(f"F{f}" for f in faces)
        print(f"surface left with nothing under it: {n} triangle(s), {area:.4g} mm2, on {on}: taken out")
        if notes is not None:
            notes.append(f"{n} surface triangles ({area:.4g} mm2) on {on} had no element under them and were taken "
                         "out: something there is thinner than the elements, and is not in the mesh")


def _volume(gmsh, volume_factor: float, notes: list[str] | None = None, settle: Any = None,
            folder: Any = None, mend: Any = None, as_is: bool = False, row: dict[str, Any] | None = None) -> None:
    """The volume, meshed volume_factor times the size field (the faces already meshed at it). `folder`: the build's,
    where the finished surface is kept for its step's picture and for the build that goes on from it. A surface that
    crosses itself stops the build (engineer/spot), and is meshed finer only when `mend`, Opus's own fix "finer", asks for it; `as_is`, its "fill_with": filled
    as it stands (a mesher gets through some crossings, a flat sliver's above all)."""
    from meshpipeline.engineer import surface_tips as TIPS
    from meshpipeline.engineer.gmsh_prep import generate_volumes, keep_surface, one_mesh, surface_once

    def fill() -> None:
        generate_volumes(gmsh)
        SPOT.filled(gmsh, folder)       # (before anything is taken out: a part left empty stops with its surface whole)
        _bare(gmsh, notes)

    surface_once(gmsh)
    _held(gmsh, notes, as_is)
    one_mesh(gmsh)
    if mend:
        _uncross(gmsh, notes, settle, mend, row)
    TIPS.measure(gmsh)
    if folder is not None:
        keep_surface(gmsh, folder)
        SPOT.keep(gmsh, folder)
    crosses = None
    try:
        SPOT.check(gmsh)
    except SPOT.Stopped as stop:
        if not as_is:
            raise
        crosses = stop
        if notes is not None:           # (this very surface is what Opus asked to have filled)
            notes.append(f"{stop}. It was filled as it stands, as asked")

    # (parts the load left as drawn are meshed on their own, after the conformal rest: gmsh_prep.generate_volumes)
    f0 = float(gmsh.option.getNumber("Mesh.MeshSizeFactor"))
    if abs(volume_factor - 1.0) >= 1e-9:
        gmsh.option.setNumber("Mesh.MeshSizeFactor", f0 * volume_factor)
    try:
        fill()
    except SPOT.Stopped:
        raise
    except Exception as exc:
        exc.crosses = crosses  # type: ignore[attr-defined]        # (measured before the filler ran: SPOT.failed)
        raise
    finally:
        gmsh.option.setNumber("Mesh.MeshSizeFactor", f0)


#: what gmsh's log says it did last, before it ended while it meshed several faces at once (mesher_log.split_race)
SPLIT_SAID = ("gmsh had split edges whose meshes met or crossed on a face, and was meshing the faces again; the log ends "
              "there. Edges are shared by the faces it meshes at the same time")


def _edges(gmsh, folder: Any) -> None:
    """The part's edges meshed before its faces and kept beside the build (engineer/spot.EDGES), so that a mesher that dies
    on a face does not take them with it: gmsh meshes the edges first either way, and keeps them for the faces."""
    from meshpipeline.engineer.gmsh_prep import from_triangles
    if folder is None or from_triangles(gmsh):          # (those faces hold a mesh from the start)
        return
    as_one.curves(gmsh)
    SPOT.keep(gmsh, folder, SPOT.EDGES)


def _scripted(gmsh, script: dict[str, Any], job: dict[str, Any], result: dict[str, Any]) -> None:
    """The mesh by Opus's own script (engineer/gmsh_script), in place of _generate."""
    base = Path(job["out"]).parent / str(script["base"]) if script.get("base") else None
    said = GS.mesh(gmsh, str(script.get("code") or ""), cores=int(job.get("machine_cpus") or 1), base=base,
                   stop=SPOT.read(base) if base is not None else None)
    result["applied"].append({"id": script.get("id"), "op": GS.OP, "done": True, "note": said})
    from meshpipeline.engineer import surface_tips as TIPS
    from meshpipeline.engineer.gmsh_prep import keep_surface
    TIPS.measure(gmsh)
    keep_surface(gmsh, Path(job["out"]))
    _bare(gmsh, result["notes"])


def _spot_resurfaced(gmsh, job: dict[str, Any], fixes: list[dict[str, Any]], result: dict[str, Any]) -> None:
    """The volume in a surface Opus had made from the part's triangles (_prepared), with its other fixes on it."""
    last, fill = fixes[-1], ("fill_apart", "fill_with")
    if last.get("how") not in (*fill, "resurface"):
        raise SPOT.Stopped(f"{last.get('how')} works on gmsh's own faces, and this surface was made from the part's triangles",
                           sorted(SPOT.named(last)), [], [], kind="fix")
    sized = "its size is in the surface made anew" if job["resurface"].get("surface") != "as_drawn" else \
        "its size is not in this surface: the CAD kernel's triangles are used as it made them"
    said = [SPOT.fix(gmsh, c, cores=1) if c.get("how") in (*fill, "resurface") else sized if c.get("size_mm")
            else "replaced by the surface made anew" for c in fixes]
    result["applied"] += [{"id": c.get("id"), "op": SPOT.OP, "done": True, "note": s}
                          for c, s in zip(fixes, said, strict=True)]
    if any(c.get("how") == "fill_with" for c in fixes):
        _machine_threads(gmsh, next(SPOT.filler_of(c) for c in reversed(fixes) if c.get("how") == "fill_with"), job)
        result["tool"] = tool_of(gmsh)
    _volume(gmsh, _landing(gmsh)[1], result["notes"], None, Path(job["out"]),
            as_is=last.get("how") == "fill_with")


def _spot_fixed(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], merges: dict[str, Any], result: dict[str, Any]) -> None:
    """The mesh with Opus's fixes at the spots a build stopped at (engineer/spot): from the stopped build's own surface
    and the last fix alone, or - when anything else changed since - a fresh surface with every fix on it."""
    from meshpipeline.engineer import surface_cross as CROSS
    from meshpipeline.engineer.gmsh_prep import make_surface
    from meshpipeline.sandbox.picture_jail import Looked
    out, fixes, cores = Path(job["out"]), SPOT.of(controls), int(job.get("machine_cpus") or 1)
    if job.get("resurface"):
        return _spot_resurfaced(gmsh, job, fixes, result)
    base = Path(job["spot_base"]) if job.get("spot_base") else None
    # (faces meshed again beside merged tiny ones need the merge made again: the whole surface then)
    keeps = fixes[-1].get("how") in ("fill_apart", "fill_with") or not _tiny(merges)
    kept = base is not None and keeps and SPOT.restore(gmsh, base)

    idle: set[int] = set()

    def fix(c: dict[str, Any]) -> str:
        try:
            return SPOT.fix(gmsh, c, cores=cores, stop=SPOT.read(out.parent / str(c["base"])) if c.get("base") else None)
        except SPOT.NothingThere as exc:
            if c is fixes[-1]:
                raise
            idle.add(id(c))     # (an earlier one, on a surface made afresh: what it was for did not come again)
            return str(exc)
    edges = not kept and bool(job.get("spot_edges")) and not _tiny(merges) \
        and SPOT.restore(gmsh, Path(job["spot_edges"]), SPOT.EDGES)
    stands = False              # (the surface made afresh, before a fix is put on it)
    try:
        if kept or edges:
            if edges:
                SPOT.keep(gmsh, out, SPOT.EDGES)
            if any(c.get("how") == "cut_out" for c in fixes[:-1]):
                CROSS.cut_out_stays(gmsh)
            said = [fix(c) if c is fixes[-1] or c.get("how") in ("fill_apart", "fill_with")
                    else "kept from the build before" for c in fixes]
        else:
            def surface() -> None:
                if not _tiny(merges):
                    _edges(gmsh, out)
                make_surface(gmsh)
                if _tiny(merges):
                    _settle(gmsh, merges)
                nonlocal stands
                stands = True
            said = SPOT.afresh(gmsh, fixes, surface)
            said = [s or fix(c) for s, c in zip(said, fixes, strict=True)]
    except SPOT.Stopped:
        raise               # (the fix worked, and the next face stopped: that is the new spot)
    except Looked as exc:   # (no fix that did not work: the stop stands as it was, with what the script read of it)
        raise SPOT.Stopped(str(exc), sorted(SPOT.named(fixes[-1])), [], [], kind="fix") from exc
    except Exception as exc:
        if kept or stands:      # (the surface was there and the fix itself failed: the stop it was for still stands)
            c = fixes[-1]
            raise SPOT.Stopped(f"this fix did not work ({exc}); the surface is as it was before it",
                               sorted(SPOT.named(c)), [int(p[1:]) for p in c.get("parts") or []], [], kind="fix") from exc
        raise
    result["applied"] += [{"id": c.get("id"), "op": SPOT.OP, "done": id(c) not in idle, "note": s}
                          for c, s in zip(fixes, said, strict=True)]
    result["notes"].append("the surface of the build that stopped was kept, and only the spot changed" if kept else
                           "the edges of the build that stopped were kept, and its faces meshed one at a time" if edges else
                           "the surface was made afresh, with the fixes at the spots on it")
    if any(c.get("how") == "fill_with" for c in fixes):
        _machine_threads(gmsh, next(SPOT.filler_of(c) for c in reversed(fixes) if c.get("how") == "fill_with"), job)
        result["tool"] = tool_of(gmsh)
    mend = next((c for c in reversed(fixes[-1:] if kept else fixes) if c.get("how") == "finer"), None)
    _volume(gmsh, _landing(gmsh)[1], result["notes"], (lambda: _settle(gmsh, merges)) if _tiny(merges) else None, out,
            mend, fixes[-1].get("how") == "fill_with",
            next((r for r in reversed(result["applied"]) if mend and r.get("op") == SPOT.OP and r.get("id") == mend.get("id")), None))


def _generate(gmsh, merges: dict[str, Any], volume_factor: float = 1.0, notes: list[str] | None = None,
              folder: Any = None, tets: Any = None, split: dict[str, Any] | None = None,
              filled_by: Callable[[], bool] | None = None) -> None:
    """The mesh (_generate_tets, or what `tets()` makes); hexahedra by splitting are split after it, every one valid
    (engineer/split_spot, which stops the build at the places where one is not, with the fill kept). `notes`: the build's
    notes, for what the split did. `split`: Opus's fixes on that step (split_spot.run). `filled_by`: puts back the fill a
    stopped build kept and says whether it did: then nothing before the split is made again."""
    tets = tets or (lambda: _generate_tets(gmsh, merges, volume_factor, notes, folder))
    if int(gmsh.option.getNumber("Mesh.SubdivisionAlgorithm")) != 2:
        tets()
        return
    again = filled_by is not None and filled_by()
    if not again:
        gmsh.option.setNumber("Mesh.SubdivisionAlgorithm", 0)
        try:
            tets()
        finally:
            gmsh.option.setNumber("Mesh.SubdivisionAlgorithm", 2)
    said = SPLIT.run(gmsh, SLIVER_FLOOR, folder=folder, again=again, **(split or {}))
    if said and notes is not None:
        notes.append(said)


def _fill_again(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], result: dict[str, Any]) -> bool:
    """The filled mesh of the build that stopped at the split put back (engineer/filled), its earlier fixes in it; False when
    this build goes on from none."""
    if not job.get("fill_base") or not FILLED.restore(gmsh, Path(job["fill_base"])):
        return False
    from meshpipeline.engineer.gmsh_prep import keep_surface
    keep_surface(gmsh, Path(job["out"]))
    result["applied"] += FILLED.rows(Path(job["fill_base"]), [*SPOT.of(controls), *(
        c for c in FILLED.of(controls, SPLIT.OP)[:-1] if c.get("how") == "script")])
    result["notes"].append("the filled mesh of the build that stopped was kept, and only the split into hexahedra was done again")
    return True


def _generate_tets(gmsh, merges: dict[str, Any], volume_factor: float = 1.0, notes: list[str] | None = None,
                   folder: Any = None) -> None:
    """The mesh: with tiny faces merged, the surfaces first and their nodes put back on the CAD (MESH-9);
    then the volume."""
    tiny = _tiny(merges)
    if tiny:
        surfaces(gmsh)
        _settle(gmsh, merges)
    else:
        _edges(gmsh, folder)
    _volume(gmsh, volume_factor, notes, (lambda: _settle(gmsh, merges)) if tiny else None, folder)


def _tiny(merges: Any) -> bool:
    return bool(merges and (merges.get("faces") or merges.get("chains")))


def _settle(gmsh, merges: dict[str, Any]) -> None:
    from meshpipeline.engines.gmsh import fea_tiny as TINY

    TINY.settle_nodes(gmsh, merges)


def _joints(gmsh, controls: list[dict[str, Any]], facts: dict[str, Any], result: dict[str, Any],
            kept: dict[str, Any] | None = None) -> None:
    """An assembly's joints on the built mesh (engines/fea_engineer_joints.facts): every pair of parts that meets, how
    it is joined, the joints as the solver files will write them and the open-joint check, in the facts; each
    set_joints command's row says what it did, and with none the default (bonded where the parts touch) is said.
    `kept`: the joints as already read, when nothing at them changed.
    Never fatal: joints that cannot be read are said, and the mesh stands."""
    cmds = [c for c in controls if c.get("op") == "joints"]
    vols = [int(t) for _d, t in gmsh.model.getEntities(3)]
    if len(vols) < 2:
        for c in cmds:
            result["applied"].append({"id": c.get("id"), "op": "joints", "done": False,
                                      "note": "this part is one solid: there is nothing to join"})
        return
    from meshpipeline.engines import fea_engineer_joints as J
    from meshpipeline.engines.gmsh.abaqus_deck import from_gmsh, non_tet

    done = False
    try:
        mesh = None if kept else from_gmsh(gmsh, vols, by_tag=True)
        if mesh is None:
            block, done = kept, True
        elif non_tet(mesh):
            block = {"parts": len(vols), "words": "the parts hold hexahedra, prisms or pyramids: the solver files are "
                                                  "one mesh (the parts share their nodes where they touch, each part "
                                                  "an element set); contact and ties are written for tetrahedra only",
                     **J.one_mesh(mesh, controls, mm_per_unit=1.0)}
        else:
            block = J.facts(mesh, controls, mm_per_unit=1.0)
            done = True
    except Exception as exc:      # noqa: BLE001 - the mesh stands; the joints unread are said
        block = {"parts": len(vols), "error": f"{type(exc).__name__}: {str(exc)[:200]}",
                 "words": f"the joints could not be read on this mesh ({type(exc).__name__}: {str(exc)[:160]}); the "
                          "solver files share nodes where the parts touch"}
    facts["joints"] = block
    if block.get("own_nodes") and facts.get("nodes"):
        facts["nodes"] = int(facts["nodes"]) + int(block["own_nodes"])      # (as every file holds them)
    opened = list(block.get("open") or [])
    for c in cmds:
        mine = [str(r.get("words")) for r in block.get("pairs") or [] if r.get("by") == c.get("id")]
        if mine:
            note = "; ".join(mine[:6]) + (f"; and {len(mine) - 6} more pairs (look_record lists them)"
                                          if len(mine) > 6 else "")
        elif done:
            note = ("none of the pairs it names touch or face each other within the gap, or a later joints command "
                    "covers them, so it joined nothing")
        else:
            note = str(block.get("words"))
        if opened:
            note += "; " + "; ".join(opened)
        result["applied"].append({"id": c.get("id"), "op": "joints", "done": done and bool(mine), "note": note})
    if not cmds:
        result["notes"].append(f"{len(vols)} parts: {block.get('words')}" + ("; " + "; ".join(opened) if opened
                                                                              else ""))


#: THE QUALITY LIMITS THIS ROUTE MEASURES on the built mesh (set_quality_limits): (key, its words, whether the limit is
#: an upper one). The card offers these limits on an FEA solid (application/card_form).
MEASURED_LIMITS = (("min_quality", "worst element shape (scaled Jacobian)", False),
                   ("max_aspect_ratio", "largest aspect ratio", True),
                   ("max_growth", "largest size ratio of two neighbours", True))


def _limits(controls: list[dict[str, Any]], facts: dict[str, Any], applied: list[dict[str, Any]], *, solid: bool = True) -> None:
    """set_quality_limits on an FEA solid mesh (or a 2D model: `solid` False) (clean-out E2, 18 Dec: it got no row): each limit measured on the
    built mesh and said met or not; a CFD face measure is said to be one. Done = every measured limit met."""
    c = next((c for c in reversed(controls) if c.get("op") == "quality_limits"), None)
    if c is None:
        return
    shape, q, g = facts.get("shape") or {}, facts.get("quality") or {}, facts.get("growth") or {}
    words, measured, met = [], {}, []
    got_of = {"min_quality": q.get("min"), "max_aspect_ratio": shape.get("max_aspect"), "max_growth": g.get("max")}
    for key, what, most in MEASURED_LIMITS:
        got = got_of[key]
        if c.get(key) is None:
            continue
        want = float(c[key])
        if got is None:
            words.append(f"{what}: could not be measured on this mesh")
            met.append(False)
            continue
        ok = float(got) <= want if most else float(got) >= want
        measured[key] = got
        met.append(ok)
        words.append(f"{what} {got:g}, asked {'at most' if most else 'at least'} {want:g}: "
                     + ("met" if ok else "not met"))
    for key, what in (("max_non_ortho", "non-orthogonality"), ("max_skewness", "skewness")):
        if c.get(key) is not None:
            words.append(f"{what} is a flow-mesh (CFD) face measure, not measured on an FEA solid; min_quality is "
                         "the shape limit here")
    if c.get("min_quality") is not None and measured.get("min_quality") is not None \
            and float(measured["min_quality"]) < float(c["min_quality"]):
        words.append("the route meshes to its own floor and takes no shape target")
    applied.append({"id": c.get("id"), "op": "quality_limits", "done": bool(met) and all(met),
                    "measured": measured, "note": "; ".join(words)})


def _rest_rowed(controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> None:
    """EVERY COMMAND GETS A ROW (clean-out E2, 18 Dec: set_domain and set_ground were set and never heard of): one
    the FEA route has no setting for is said, never dropped."""
    rowed = {r.get("id") for r in applied}
    for c in controls:
        if c.get("id") in rowed or c.get("op") == "engine":
            continue
        op = str(c.get("op"))
        note = ("an FEA solid mesh has no far-field box or ground; they are for external CFD"
                if op in ("domain", "ground") else
                f"the FEA route has no setting for {op.replace('_', ' ')}; nothing changed for it")
        applied.append({"id": c.get("id"), "op": op, "done": False, "note": note})


def _prepared(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], scene: dict[str, Any],
              into: dict[str, Any]) -> tuple[Any, ...]:
    """The part read and every command set up as gmsh's own controls, nothing meshed yet (the build and the count
    probe start from the same setup): (loaded, sizer, field, order, mesher, merges, structured)."""
    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer.gmsh_prep import said_at_the_stop
    from meshpipeline.engineer.gmsh_sizes import Sizer, set_background

    loaded = said_at_the_stop(GF.load(gmsh, job["cad"], float(job.get("unit_to_mm") or 1.0), job.get("reading"),
                                      kept=Path(job["scene"]).parent, scene=scene), controls, job.get("reading"))
    into["notes"] += load_notes(loaded)
    new = job.get("resurface")
    sizer = Sizer(gmsh, scene)
    # (the sizes Opus gave a spot before the whole surface was made anew are sizes of that surface too)
    sized = [*controls, *(SPOT.sizes(controls) if new else [])]
    field = sizer.run(sized)
    into["applied"] += sizer.applied
    into["automatic_refinement"] = getattr(sizer, "auto_rows", [])
    set_background(gmsh, field)
    if loaded.get("surface"):
        # A PART READ FROM TRIANGLES (17 Dec): gmsh cannot tell inside from outside a volume of triangles
        # before it is meshed, so "this size inside the part" reaches none of its faces (they meshed
        # unbounded, and a long face never finished): the largest size asked caps every size instead
        asked = [float(c["size_mm"]) for c in controls if isinstance(c.get("size_mm"), int | float)]
        gmsh.option.setNumber("Mesh.MeshSizeMax", max([float(sizer._owner_base()), *asked]))
    gmsh.option.setNumber("Mesh.Algorithm", 6)
    unset = default_mesher(scene)
    gmsh.option.setNumber("Mesh.Algorithm3D", VOLUME_MESHERS[unset])
    gmsh.option.setNumber("Mesh.Optimize", 1)
    # quadratic hexahedra, prisms and pyramids as the solvers take them (20, 15 and 13 nodes, no face or
    # centre nodes); a quadratic tetrahedron has 10 nodes either way
    gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
    order = _elements(gmsh, controls, into["applied"])
    chosen = _volume_mesher(gmsh, controls, into["applied"])
    if job.get("one_thread"):
        # (Opus's fix "one_by_one", and engineer/find_spot)
        gmsh.option.setNumber("Mesh.MaxNumThreads2D", 1)
    _compounds(gmsh, controls, into)
    if not loaded.get("surface") and sizer.by_name_on_curves():
        from meshpipeline.engines.gmsh import circle_minimum as CM
        CM.give_way(gmsh, sizer.by_name_on_curves())
    # (no element estimate - Areen, 21 Dec: MESH-24 sizes every short edge and narrow face, no budget)
    merges = _small_features(gmsh, controls, sizer, field, into["applied"], estimate=None, volume_mm3=0.0)
    structured = _structured(gmsh, controls, into["applied"])
    hexahedra = any(c.get("op") == "elements" and c.get("kind") == "hexahedra" for c in controls)
    mesher = chosen or (TAKES_QUADS if structured or hexahedra else unset)
    gmsh.option.setNumber("Mesh.Algorithm3D", VOLUME_MESHERS[mesher])
    _machine_threads(gmsh, mesher, job)
    print(AT_ONCE_SAID.format(1 if job.get("one_thread") else int(gmsh.option.getNumber("General.NumThreads"))), flush=True)
    if new and not loaded.get("surface"):
        _from_kernel(gmsh, sizer, field, sized, into, new, Path(job["out"]))
        loaded["surface"] = True                      # (read again, not cleared, by a second try: _build)
        return loaded, sizer, None, order, mesher, {}, []
    if new:
        _remeshed(gmsh, job, sizer, field, sized, into)
        return loaded, sizer, None, order, mesher, {}, []
    return loaded, sizer, field, order, mesher, merges, structured


#: said when the surface gmsh made of the triangles does not hold their volume
OFF_TRIANGLES = "the surface made from the triangles does not hold their volume"
#: ... to this share: sizes too coarse for a narrow round part cut its corners off
TRIANGLES_SHARE = 0.02


def _held(gmsh, notes: list[str] | None, loose: bool) -> None:
    """The surface mesh of a part read from triangles held against the triangles (gmsh_facts.HOLDS). Off by more than
    TRIANGLES_SHARE stops the build; `loose` (Opus asked for the volume filled as it stands): it is meshed as it is and
    said."""
    import numpy as np

    from meshpipeline.cad import triangle_solid as TS
    from meshpipeline.cad.ingest.surface import _consistent_flips
    from meshpipeline.engineer import surface_cross as CROSS
    from meshpipeline.engineer.gmsh_facts import HOLDS

    kept = gmsh.model.getAttribute(HOLDS)
    if not kept or not float(kept[0]):
        return
    X, T, _own = CROSS.surface(gmsh)
    if not len(T):
        return
    # (each piece wound one way first: gmsh does not wind the faces it makes of triangles alike)
    turned = np.asarray(_consistent_flips(T)).astype(bool)
    T[turned] = T[turned][:, [0, 2, 1]]
    _comp, vol, depth = TS.pieces(X, T)
    off = float(np.where(np.asarray(depth) % 2 == 0, 1.0, -1.0) @ np.abs(vol)) / abs(float(kept[0])) - 1.0
    if abs(off) <= TRIANGLES_SHARE:
        return
    if not loose:
        raise RuntimeError(f"{OFF_TRIANGLES} ({100 * off:+.1f}%)")
    if notes is not None:
        notes.append(f"this mesh holds {100 * off:+.1f}% against the volume your triangles hold")


#: said when no surface a volume can be filled in was found
NO_REMESH = "the triangles could not be made into a surface a volume can be filled in"


def _drawn(job: dict[str, Any]) -> Any:
    from meshpipeline.engineer.gmsh_facts import drop_back_to_back, surface_triangles

    return drop_back_to_back(surface_triangles(Path(job["cad"])) * float(job.get("unit_to_mm") or 1.0))[0]


def _asked_at(gmsh, sizer: Any, field: int | None, controls: list[dict[str, Any]], size: float) -> dict[str, Any]:
    """The sizes asked, as a surface made without gmsh's own faces reads them (engineer/gmsh_sizes.Sizer.on_faces)."""
    return {"sizes": sizer.on_faces(field, size), "points_per_circle": float(sizer.ppc)}


def _grown_from(gmsh, controls: list[dict[str, Any]], size: float) -> None:
    """The volume grows from the surface made anew, and is as fine inside as the sizes asked in space."""
    from meshpipeline.engineer.gmsh_sizes import regions_again, set_background

    set_background(gmsh, regions_again(gmsh, controls, size))
    gmsh.option.setNumber("Mesh.MeshSizeExtendFromBoundary", 1)


def _remeshed(gmsh, job: dict[str, Any], sizer: Any, field: int | None, controls: list[dict[str, Any]],
              into: dict[str, Any]) -> None:
    """OPUS'S "resurface" on a part read from triangles: the faces remeshed straight from them (engineer/surface_remesh), at the
    sizes asked; the volume then grows from them."""
    from meshpipeline.engineer import surface_remesh as REMESH

    size, new = float(gmsh.option.getNumber("Mesh.MeshSizeMax")), job["resurface"]
    try:
        got = REMESH.replace(gmsh, size, folder=Path(job["out"]), places=new.get("places"),
                             raw=new.get("surface") == "as_drawn", drawn=_drawn(job),
                             wrap=new.get("surface") == "wrapped",
                             off=new.get("distance_mm"), fold=new.get("fold_deg"), only=True,
                             kept_in=Path(new["folder"]) if new.get("folder") else None,
                             **_asked_at(gmsh, sizer, field, controls, size))
    except ValueError as exc:
        raise _no_surface(NO_REMESH, exc) from exc
    _grown_from(gmsh, controls, size)
    into["notes"].append("asked by the engineer: " + got["words"])


def _no_surface(what: str, exc: Exception) -> Exception:
    """No surface came of the triangles Opus asked for: its fix did not work, is taken off again, and the next one goes on from
    the surface before it (engineer/spot)."""
    return SPOT.Stopped(f"this fix did not work ({what}: {exc}); the surface is as it was before it", [], [], [], kind="fix")


def _from_kernel(gmsh, sizer: Any, field: int | None, controls: list[dict[str, Any]], into: dict[str, Any],
                 new: dict[str, Any], folder: Path) -> None:
    """OPUS'S "resurface" on a CAD part: its faces replaced by the CAD kernel's triangles, meshed again (engineer/kernel_surface)."""
    from meshpipeline.engineer import kernel_surface as KERNEL
    from meshpipeline.engineer.gmsh_prep import mark_each

    size = min(float(sizer._owner_base()), float(gmsh.option.getNumber("Mesh.MeshSizeMax")))
    asked = [float(c["size_mm"]) for c in controls if isinstance(c.get("size_mm"), int | float)]
    try:
        got = KERNEL.replace(gmsh, size, finest=min([size, *asked]), way=str(new.get("surface") or ""),
                             off=new.get("distance_mm"), fold=new.get("fold_deg"), folder=folder,
                             kept_in=Path(new["folder"]) if new.get("folder") else None, places=new.get("places"),
                             **_asked_at(gmsh, sizer, field, controls, size))
    except ValueError as exc:
        raise _no_surface("no sound surface came of the CAD kernel's triangles", exc) from exc
    mark_each(gmsh)                               # (the model is a new one; each part is filled on its own)
    _grown_from(gmsh, controls, size)
    into["notes"].append(got["words"])


def load_notes(loaded: dict[str, Any]) -> list[str]:
    """What the mesher's own preparation of the part did (engineer/gmsh_prep), said with every build: degenerate edges
    dropped, and parts left as drawn where the fragment into one conformal mesh went wrong."""
    notes = []
    d = loaded.get("prepared") or {}
    if d.get("edges"):
        notes.append(f"{d['edges']} edge(s) shorter than the CAD's own tolerance on {d.get('parts', 1)} part(s) were "
                     "merged into their neighbours before meshing (they stop the surface mesher)")
    if d.get("skins"):
        notes.append(f"{d['skins']} zero-thickness skin(s) on {d.get('skin_parts', 1)} part(s) - a face lying on "
                     "another face of the same part with no material between them - were left out of the mesh (the CAD "
                     "is unchanged; no material was removed)")
    if loaded.get("bond_words"):
        notes.append(str(loaded["bond_words"]))
    return notes + list(loaded.get("read_words") or [])


#: gmsh's own names for its Mesh.Algorithm (2D) and Mesh.Algorithm3D numbers (the gmsh reference manual's option table)
GMSH_2D_NAMES = {1: "MeshAdapt", 2: "Automatic", 3: "Initial mesh only", 5: "Delaunay", 6: "Frontal-Delaunay",
                 7: "BAMG", 8: "Frontal-Delaunay for quads", 9: "Packing of parallelograms", 11: "Quasi-structured quad"}
GMSH_3D_NAMES = {1: "Delaunay", 3: "Initial mesh only", 4: "Frontal", 7: "MMG3D", 9: "R-tree", 10: "HXT"}


def tool_of(gmsh, *, settings: bool = True) -> dict[str, Any]:
    """THE MESHER AS THIS BUILD RAN IT (UI brief item 4, the pipeline canvas): gmsh's own version string and - once the
    build has set them - the 2D and 3D algorithms read back from gmsh, never from the commands.
    A value gmsh does not give is left out."""
    out: dict[str, Any] = {"name": "gmsh"}
    version = str(getattr(gmsh, "__version__", "") or "")
    if version:
        out["version"] = version
    try:
        # the CAD kernel it reads STEP with, as gmsh's own build info says it ("OCC version: 7.8.1")
        for part in str(gmsh.option.getString("General.BuildInfo")).split(";"):
            name, _, value = part.partition(":")
            if name.strip() == "OCC version" and value.strip():
                out["occ_version"] = value.strip()
    except Exception:  # noqa: BLE001, S110 - an older gmsh without the option: not said
        pass
    if not settings:
        return out
    for key, option, names in (("surface_algorithm", "Mesh.Algorithm", GMSH_2D_NAMES),
                               ("volume_algorithm", "Mesh.Algorithm3D", GMSH_3D_NAMES)):
        try:
            n = int(gmsh.option.getNumber(option))
        except Exception:  # noqa: BLE001, S112 - an option gmsh does not answer is not said
            continue
        out[key] = names.get(n, f"{option} {n}")
    return out


def _build(job: dict[str, Any]) -> None:
    import gmsh

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer import second_order as SECOND
    from meshpipeline.engineer import surface_tips as TIPS
    from meshpipeline.engineer.gmsh_prep import stop_unjoined

    out = Path(job["out"])
    controls = list(job.get("controls") or [])
    scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    result: dict[str, Any] = {"ok": False, "engine": "gmsh", "applied": [], "notes": [], "error": ""}
    script = GS.of(controls)
    if script is not None and job.get("spot_base") and controls.index(script) < controls.index(SPOT.of(controls)[-1]):
        # (a fix at the stop of a scripted mesh goes on from the surface the script left, not from the script again)
        result["applied"].append({"id": script.get("id"), "op": GS.OP, "done": True, "note": "its surface is the one this build goes on from"})
        script = None
    factor = 1.0
    #: what the count did to the build's sizes, in words: Opus reads it with the mesh, or with the stop
    counts: dict[str, str] = {}
    loaded: dict[str, Any] = {}
    t0 = time.monotonic()
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 1)
    gmsh.option.setNumber("General.NumThreads", int(job.get("threads") or 2))
    # (the curves are meshed one by one, whatever the order: every vCPU, the same mesh)
    gmsh.option.setNumber("Mesh.MaxNumThreads1D", int(job.get("machine_cpus") or 0) or machine_cpus())
    result["tool"] = tool_of(gmsh, settings=False)
    try:
        if any(c.get("op") == "rework" for c in controls):
            return _rework(gmsh, job, out, controls, scene, result)
        def setup(into: dict[str, Any]) -> tuple[Any, ...]:
            return _prepared(gmsh, job, controls, scene, into)

        loaded, sizer, field, order, mesher, merges, structured = setup(result)
        if script is None:       # (Opus's own script may make the solid)
            SPOT.solid(gmsh)
            stop_unjoined(gmsh, loaded, job.get("reading"))
        result["tool"] = tool_of(gmsh)
        whole_f, volume_f = _landing(gmsh)

        def fresh_mesh(tried: bool) -> tuple[Any, ...]:
            # A PART READ FROM TRIANGLES (17 Dec): its faces stand on the triangles read, and clearing the mesh wipes
            # them (gmsh then looped for ever on a solid read from a volume .msh): every try after the first reads
            # the part again, with the same commands (their rows already said once)
            if not loaded.get("surface"):
                gmsh.model.mesh.clear()
                return loaded, sizer, field, order, mesher, merges, structured
            if not tried:
                return loaded, sizer, field, order, mesher, merges, structured
            gmsh.clear()
            return setup({"applied": [], "notes": []})
        straight = any(c.get("op") == "optimise" and c.get("method") == "straight_midsides" for c in controls)
        for c in controls:
            if c.get("op") == "exports":
                from meshpipeline.engineer.controls import EXPORTS_BUILT
                fm = [str(f).lower() for f in c.get("formats") or []]
                built = [f for f in fm if f in EXPORTS_BUILT]
                later = {"k": "LS-DYNA .k", "med": "MED", "cgns": "CGNS"}
                not_yet = [later.get(f, f) for f in fm if f not in EXPORTS_BUILT]
                result["applied"].append({
                    "id": c.get("id"), "op": "exports", "done": not not_yet,
                    "note": "; ".join(([", ".join(f"mesh.{f}" for f in built) + " written with the delivery"]
                                       if built else [])
                                      + ([", ".join(not_yet) + " not built yet (later); the .inp, .bdf, .cdb and "
                                          ".msh are written"] if not_yet else []))})
            if c.get("op") == "group":
                what = ", ".join(map(str, c.get("faces") or c.get("parts") or []))
                result["applied"].append({"id": c.get("id"), "op": "group", "done": True,
                                          "note": f"{what} named {c.get('name')!r} in the solver files ("
                                                  + ("a surface and node set" if c.get("faces") else "an element set")
                                                  + " in each)"})
            if c.get("op") in ("layers", "flow"):
                result["applied"].append({"id": c.get("id"), "op": c["op"], "done": False,
                                          "note": "an FEA solid mesh has no boundary layers or flow; they are for "
                                                  "CFD"})
        target = next((int(c["elements"]) for c in reversed(controls) if c.get("op") == "count_target"), None)
        volume = sum(float(p.get("volume_mm3") or 0) for p in scene.get("parts") or [] if isinstance(p, dict))
        factor = 1.0
        tries: list[tuple[float, int]] = []
        tried = False
        mesh_s = 0.0
        base = job.get("curve_base") or job.get("spot_base") or job.get("fill_base")
        base_factor = (SPOT.read(Path(base)) or {}).get("size_factor") if base else None
        if base_factor:
            factor = float(base_factor)         # (the kept mesh's own scale)
        elif target and volume and script is None:      # (a script's sizes are its own)
            # (its rule reads the count from faces at the size asked, whatever they are meshed at afterwards)
            factor, aims, stopped = _aim(gmsh, target, volume, max(whole_f, 1.0), fresh_mesh)
            tried = True
            result["count_aim"] = aims
            if stopped:
                counts["count_not_aimed"] = (
                    f"the size for the {target:,} elements asked is read from surface meshes of the part, and that stopped at "
                    f"surface mesh {len(aims) + 1} ({stopped}): every size is x {factor:.3g}")
                result["notes"].append(counts["count_not_aimed"])
        # (a build going on from a stop carries a fix with its base: its count is what it is, and is said)
        corrects = bool(target) and script is None and not any("base" in c for c in controls)
        for _i in range(COUNT_BUILDS if corrects else 1):
            gmsh.option.setNumber("Mesh.MeshSizeFactor", factor * whole_f)
            loaded, sizer, field, order, mesher, merges, structured = fresh_mesh(tried)
            tried = True
            t_mesh = time.monotonic()
            refilled = CURVE.refilled(gmsh, job, controls, result)      # (only its curving failed: nothing before it is made again)
            if refilled:
                pass
            elif script is not None:
                _scripted(gmsh, script, job, result)
            else:
                _generate(gmsh, merges, volume_f, result["notes"], out,
                          tets=functools.partial(_spot_fixed, gmsh, job, controls, merges, result) if SPOT.of(controls) else None,
                          split={"fixes": FILLED.of(controls, SPLIT.OP), "applied": result["applied"],
                                 "cores": int(job.get("machine_cpus") or 1)},
                          filled_by=functools.partial(_fill_again, gmsh, job, controls, result))
            mesh_s = time.monotonic() - t_mesh
            n = sum(len(t) for t in gmsh.model.mesh.getElements(3)[1])
            tries.append((factor, n))
            if refilled or not target or n == 0 or COUNT_BAND[0] <= n / target <= COUNT_BAND[1] \
                    or not corrects or _i == COUNT_BUILDS - 1:
                break
            was = factor
            factor *= (n / target) ** (1.0 / 3.0)
            counts["count_corrected"] = (f"the first build came to {n:,} elements where {target:,} were asked, so every size was "
                                         f"changed once, from x {was:.3g} to x {factor:.3g}, and it was built again")
            result["notes"].append(counts["count_corrected"])
        if target and tries:
            # (the mesh made last is the one kept: making an earlier one again would be another whole build)
            best_f, best_n = tries[-1]
            if "count_corrected" in counts:
                result["notes"].remove(counts["count_corrected"])
                counts["count_corrected"] += f": {best_n:,} elements"
                result["notes"].append(counts["count_corrected"])
            c = next(c for c in reversed(controls) if c.get("op") == "count_target")
            said = f"{best_n:,} elements by the script, whose sizes are its own" if script is not None else \
                counts.get("count_corrected") or f"every size x {best_f:.3g}, set from surface meshes, came to {best_n:,} elements in one build"
            result["applied"].append({"id": c.get("id"), "op": "count_target", "done": True, "note": "; ".join(
                [f"{said} (asked {target:,})", *([counts["count_not_aimed"]] if "count_not_aimed" in counts else [])])})
            if script is None:
                result["size_factor"] = round(best_f, 4)
        # NO SHAPE PASS UNASKED (the audit, 16 Dec): the worst linear shape is said; a pass is the engineer's
        worst = _worst_tet4(gmsh)
        if worst is not None:
            result["worst_linear_shape"] = round(worst, 4)
            if worst < SLIVER_FLOOR:
                result["notes"].append(f"worst element shape {worst:.3g} before any shape pass,{_worst_at(gmsh, (4,))}")
        if not refilled:
            _optimise(gmsh, controls, result)
        if order >= 2 and straight:
            # the engineer chose straight midside nodes: every quadratic element keeps its linear shape
            gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
            SECOND.make(gmsh)
            c = next(c for c in controls if c.get("op") == "optimise" and c.get("method") == "straight_midsides")
            result["applied"].append({"id": c.get("id"), "op": "optimise", "done": True,
                                      "note": "quadratic elements with straight midside nodes (each keeps its "
                                              "linear shape; curved faces are a little less true)"})
        elif order >= 2:
            worst = CURVE.run(gmsh, job, controls, merges, result)      # (elements folded there: the build stops)
            if worst is not None and worst < SLIVER_FLOOR:
                result["notes"].append(_curved_words(_worst_linear(gmsh), worst, _worst_at(gmsh, (11, 17, 18, 19))))
        if merges:
            from meshpipeline.engines.gmsh import fea_tiny as TINY

            TINY.fold_in(gmsh, merges)
        _structured_built(gmsh, structured, result["applied"])
        if job.get("resurface"):
            from meshpipeline.engineer import surface_remesh as REMESH
            said = REMESH.drop_loose(gmsh)
            if said:
                result["notes"].append(said)
        each: dict[str, Any] = {}
        facts, arrays = GF.mesh_facts(gmsh, each=each)
        facts["order"] = order
        CURVE.measured(result.pop("kept_straight", []), facts, arrays)
        if lost := TIPS.measured(gmsh):
            facts["lost_tips"] = lost
            result["notes"].append(TIPS.words(lost))
        if itself := made_itself(gmsh):         # (at the same sizes, on the face as it is: told, not hidden)
            facts["not_unrolled"] = {"count": len(itself), "faces": itself}
            result["notes"].append(f"{len(itself)} large round face(s) came out empty where they are meshed unrolled flat, so gmsh "
                                   f"meshed them on the face itself, at the same sizes: {', '.join(itself[:12])}")
        from meshpipeline.engineer import asked_places as AP
        from meshpipeline.engineer.mesh_facts import MeshFacts
        from meshpipeline.engineer.size_rows import solid_rows
        scale = float(result.get("size_factor") or 1.0)
        facts["finer"] = AP.finer(controls, scene, float(sizer.growth) - 1.0, scale=scale, needed=[
            {"faces": [r["face"]], "size_mm": r["size_mm"], "why": "its curves and thin walls (automatic refinement)",
             "not_on": [f"E{e}" for e in sizer.on_edges]}
            for r in getattr(sizer, "auto_rows", None) or []] + [
            {"faces": r["at"], "size_mm": r["size_mm"], "why": "where a face bends tightest (automatic refinement)",
             "not_on": [f"E{e}" for e in sizer.on_edges]} for r in getattr(sizer, "bent_rows", None) or []])
        ST.before_measuring(result)
        solid_rows(controls, result["applied"], MeshFacts(facts, arrays), scale=scale, why_off=_off_why(gmsh))
        walls = GF.through_wall(scene, facts.get("faces") or {})
        if walls:
            facts["through_wall"] = walls
        _joints(gmsh, controls, facts, result)
        THROUGH.check(gmsh, job, controls, facts, result)       # (parts that go through each other: the build stops)
        _limits(controls, facts, result["applied"])
        _rest_rowed(controls, result["applied"])
        result["elements"] = int(facts["elements"])
        # THE SPEED TABLE'S SAMPLE (engineer/mesher_speed): the mesher, the threads it ran on and the seconds of the
        # mesh that was kept (surfaces and volume, gmsh's optimiser included), beside its count
        if not refilled:                # (a kept fill was not made here: no sample)
            filler = int(gmsh.option.getNumber("Mesh.Algorithm3D"))         # (a fix at a spot may have changed it)
            result["speed"] = {"mesher": next((k for k, v in VOLUME_MESHERS.items() if v == filler),
                                              mesher or DEFAULT_VOLUME_MESHER),
                               "threads": int(gmsh.option.getNumber("General.NumThreads")),
                               "mesh_seconds": round(mesh_s, 2), "elements": int(facts["elements"])}
        if facts["elements"] == 0:
            raise RuntimeError("gmsh made no volume elements")
        gmsh.option.setNumber("Mesh.Binary", 1)      # written and read several times faster than text
        gmsh.write(str(out / "mesh.msh"))
        result["in_file"] = BACK.counted(gmsh)       # (what the file has to hold: read back when this program has ended)
        GF.keep_arrays(out / "mesh_facts.npz", arrays)
        if each:
            GF.keep_each(out, each.pop("tags"), each)
        write_json(out / "mesh_facts.json", facts)
        result.update(ok=True, mesh_path=str(out / "mesh.msh"), facts_path=str(out / "mesh_facts.json"),
                      arrays_path=str(out / "mesh_facts.npz"))
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        from meshpipeline.engineer.gmsh_prep import from_triangles
        result["error"] = f"{type(exc).__name__}: {exc}"
        if script is None or isinstance(exc, SPOT.Stopped):      # (a stop is one in a scripted mesh too)
            stop = exc if isinstance(exc, SPOT.Stopped) else SPOT.failed(gmsh, exc, out)
            if stop.faces and stop.kind != "fix" and not (out / SPOT.SURFACE).exists():
                SPOT.keep(gmsh, out)
            at_once = {"faces_meshed_at_once": 1 if job.get("one_thread") else int(gmsh.option.getNumber("General.NumThreads")),
                       **({"just_before": SPLIT_SAID} if split_race(out / "build.log") else {})} if stop.kind == "surface" else {}
            cut = SPOT.look(gmsh, stop, out, Path(job["spot_base"]) if job.get("spot_base") else None)
            lying = []
            if stop.kind == "volume" and not stop.at:       # ("a segment and a facet intersect": gmsh does not say where)
                from meshpipeline.engineer import touching as TOUCH
                if lying := TOUCH.told(gmsh, stop.parts):
                    stop.at, stop.count = [r["at_mm"] for r in lying], len(lying)
                    stop.faces = sorted({*stop.faces, *(f for r in lying for f in r["faces"])})
            by = {n: k for k, n in SPOT.FILLERS.items()}.get(int(gmsh.option.getNumber("Mesh.Algorithm3D")), "")
            GS.leave(gmsh, out)
            SPOT.say(out, stop, scene, size_factor=factor, **at_once, **({"cut_again": cut} if cut else {}),
                     **({"edges_on_a_face_not_split_there": [{k: r[k] for k in ("edge", "face", "at_mm")} for r in lying]}
                        if lying else {}),
                     **({"filled_with": by} if by and stop.kind == "volume" else {}), **counts,
                     **({"lost_tips": lost} if (lost := TIPS.measured(gmsh)) else {}),
                     **({"read_from_triangles": True} if from_triangles(gmsh) else {}))
            result["error"] = f"stopped at one spot: {stop}"
    finally:
        result["seconds"] = round(time.monotonic() - t0, 2)
        write_json(out / "result.json", result)
        gmsh.finalize()


def _surface(gmsh, factor: float) -> dict[str, Any]:
    """The surface mesh at every size x `factor` (the volume untouched): its triangles and quadrilaterals and their
    area, mm^2."""
    gmsh.option.setNumber("Mesh.MeshSizeFactor", factor)
    t0 = time.monotonic()
    surfaces(gmsh)
    return {**_surface_now(gmsh), "seconds": round(time.monotonic() - t0, 2)}


def _aim(gmsh, target: int, volume: float, whole_f: float,
         fresh_mesh: Callable[[bool], Any]) -> tuple[float, list[dict[str, Any]], str]:
    """THE SIZE FACTOR FOR A COUNT TARGET, from surface meshes only: (factor, the surface meshes made, why it stopped
    before it settled, or ""). Up to
    SURFACE_AIMS of them, each scaled by the cube root of how far the count its surface holds is from the target
    (SURFACE_TETS T + VOLUME_TETS V (T / A)^1.5), until it settles."""
    f, points = 1.0, []
    try:
        for _i in range(SURFACE_AIMS):
            gmsh.option.setNumber("Mesh.MeshSizeFactor", f * whole_f)      # (a surface made from triangles is made here)
            fresh_mesh(True)
            pt = {"factor": f, **_surface(gmsh, f * whole_f)}
            points.append(pt)
            t, a = pt["triangles"] + 2 * pt["quads"], pt["area_mm2"]
            if not (t and a > 0):
                break
            nxt = f * ((SURFACE_TETS * t + VOLUME_TETS * volume * (t / a) ** 1.5) / target) ** (1.0 / 3.0)
            settled = abs(nxt / f - 1.0) < 0.02
            f = nxt
            if settled:
                break
    except Exception as exc:  # noqa: BLE001 - told with the build, whose own surface step stops where the surface fails
        print(f"count aim stopped: {exc}", file=sys.stderr)
        return f, points, str(exc).strip() or type(exc).__name__
    return f, points, ""


def _surface_now(gmsh) -> dict[str, Any]:
    """The surface mesh as it stands: its triangles and quadrilaterals and their area, mm^2."""
    import numpy as np

    tags, xyz, _ = gmsh.model.mesh.getNodes()
    X = xyz.reshape(-1, 3)
    index = np.full(int(tags.max()) + 1 if len(tags) else 1, -1, dtype=np.int64)
    index[tags.astype(np.int64)] = np.arange(len(tags))
    _t, tri = gmsh.model.mesh.getElementsByType(2)
    T = index[np.asarray(tri, dtype=np.int64).reshape(-1, 3)]
    a = 0.5 * np.linalg.norm(np.cross(X[T[:, 1]] - X[T[:, 0]], X[T[:, 2]] - X[T[:, 0]]), axis=1) if len(T) \
        else np.zeros(0)
    quads = len(gmsh.model.mesh.getElementsByType(3)[0])
    out = {"triangles": int(len(T)), "quads": int(quads), "area_mm2": round(float(a.sum()), 3)}
    if len(a) and a.sum() > 0:
        # (each triangle's size - the edge of an equilateral one of its area - at the area-weighted quartiles)
        h = np.sqrt(4.0 * a / np.sqrt(3.0))
        order = np.argsort(h)
        cum = np.cumsum(a[order]) / a.sum()
        for q in (50, 75, 90):
            out[f"h{q}_mm"] = round(float(h[order][min(len(h) - 1, int(np.searchsorted(cum, q / 100.0)))]), 5)
    return out


#: THE CAD'S OWN LINE ON A CUT (16 Dec): a tessellation fine enough to stand beside a flow mesh's first layer - the
#: scene's light one (diag / 30, 16 points round a circle) sat 0.08 mm off a 0.6 mm trailing edge, inside its layers
#: the fine tessellation's distance from the CAD, asked of the kernel as a share of the part's diagonal, and its points
#: round a circle
FINE_SAG, FINE_POINTS_PER_CIRCLE = 1.0 / 100_000.0, 90


def _fine(job: dict[str, Any]) -> None:
    """The part's fine tessellation (cad_fine.npz: nodes mm, triangles), for the gap to the CAD and the red CAD line on
    a cut: the CAD kernel's own triangles, FINE_POINTS_PER_CIRCLE round a curve, each held to the face it is on
    (engines/true_drawing: the kernel's word for its sag is not kept) with how far it may still be off. (The
    part was meshed for this once: a size-graded mesh has no bound on its cost where tiny curved faces sit on a big
    part - 25 minutes for a bolted joint whose own mesh took five.) A face the kernel cannot tessellate is left out and
    named (22 Dec: two slivers of 0.1 mm2 took the whole drawing from a part of 1.5 m), and how far it reaches is what the
    drawing may be off along its border. None at all: nothing is written, and the caller's light one stands in."""
    import gmsh
    import numpy as np
    from OCP.BRep import BRep_Builder
    from OCP.BRepGProp import BRepGProp
    from OCP.BRepTools import BRepTools
    from OCP.GProp import GProp_GProps
    from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED, TopAbs_SOLID
    from OCP.TopExp import TopExp, TopExp_Explorer
    from OCP.TopoDS import TopoDS, TopoDS_Shape
    from OCP.TopTools import TopTools_IndexedMapOfShape

    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engines import cad_shape as SHAPE
    from meshpipeline.engines import true_drawing

    out = Path(job["out"])
    brep = out / "cad_fine.brep"
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 1)
    try:
        GF.load(gmsh, job["cad"], float(job.get("unit_to_mm") or 1.0), job.get("reading"), kept=out,
                scene=out / "scene.json")
        b = gmsh.model.getBoundingBox(-1, -1)
        gmsh.write(str(brep))                # (the shape as the mesher reads it, in mm)
    finally:
        gmsh.finalize()
    diag = float(np.linalg.norm(np.subtract(b[3:], b[:3]))) or 1.0
    shape = TopoDS_Shape()
    try:
        BRepTools.Read_s(shape, str(brep), BRep_Builder())
    finally:
        brep.unlink(missing_ok=True)
    true_drawing.draw(shape, diag * FINE_SAG, 2.0 * np.pi / FINE_POINTS_PER_CIRCLE)
    # each face once, however many solids share it
    faces = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(shape, TopAbs_FACE, faces)
    X: list[Any] = []
    T: list[Any] = []
    of: list[Any] = []
    left: list[Any] = []
    undrawn: list[float] = []
    reach = 0.0
    at = 0
    for f in range(1, faces.Extent() + 1):
        drawn = true_drawing.of_face(TopoDS.Face_s(faces.FindKey(f)), diag * FINE_SAG * true_drawing.HELD)
        if drawn is None:
            area, round_it = GProp_GProps(), GProp_GProps()
            BRepGProp.SurfaceProperties_s(faces.FindKey(f), area)
            BRepGProp.LinearProperties_s(faces.FindKey(f), round_it)
            undrawn.append(abs(float(area.Mass())))
            # (no place on it is farther from its border than this: a circle has it at its middle, a strip half of it)
            reach = max(reach, 2.0 * undrawn[-1] / max(float(round_it.Mass()), 1e-300))
            continue
        X.append(drawn[0])
        T.append(drawn[1] + at)
        of.append(np.full(len(drawn[1]), f, dtype=np.int64))
        left.append(drawn[2])
        at += len(drawn[0])
    if undrawn:
        print(f"fine tessellation: {len(undrawn)} face(s) the CAD kernel could not tessellate, {sum(undrawn):.3g} mm2 in all, "
              "left out", flush=True)
    if not X:
        return
    nodes, tris, face = np.concatenate(X), np.concatenate(T), np.concatenate(of)
    off = SHAPE.off_at_borders(nodes, tris, np.concatenate(left), diag * SHAPE.SAME_PLACE, reach)
    # WHAT EACH SOLID IS: its faces with their outward side, and its volume read twice - the kernel's integral and what
    # its faces enclose. A file whose solid states another volume than its faces hold is then known as that, never taken for a fault of the mesh
    sides: list[tuple[int, int, int]] = []
    solids: list[list[float]] = []
    parts = TopExp_Explorer(shape, TopAbs_SOLID)
    while parts.More():
        solid = parts.Current()
        parts.Next()
        mine = []
        inner = TopExp_Explorer(solid, TopAbs_FACE)
        while inner.More():
            mine.append((faces.FindIndex(inner.Current()), -1 if inner.Current().Orientation() == TopAbs_REVERSED else 1))
            inner.Next()
        rows = [np.nonzero(face == f)[0] for f, _side in mine]
        wound = np.concatenate([tris[r][:, ::side] for r, (_f, side) in zip(rows, mine, strict=True)] + [tris[:0]])
        held, opening = SHAPE.surface_volume(nodes, wound, off[np.concatenate([*rows, np.zeros(0, np.int64)])])
        if held < 0:
            mine, held = [(f, -side) for f, side in mine], -held
        sides += [(len(solids), f, side) for f, side in mine]
        whole = GProp_GProps()
        BRepGProp.VolumeProperties_s(solid, whole)
        c = whole.CentreOfMass()
        solids.append([abs(float(whole.Mass())), held, opening, c.X(), c.Y(), c.Z()])
    np.savez_compressed(out / "cad_fine.npz", X=nodes, T=tris, face=face, off=off, undrawn=np.array(undrawn),
                        sides=np.array(sides, dtype=np.int64).reshape(-1, 3), solids=np.array(solids).reshape(-1, 6))


def main(argv: list[str]) -> int:
    verb, job_path = argv[1], argv[2]
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    Path(job["out"]).mkdir(parents=True, exist_ok=True)
    if verb == "scene":
        _scene(job)
    elif verb == "build":
        from meshpipeline.engines.signs_of_life import leave_marks
        marks = leave_marks(job["out"], "solid")    # (engineer/surface_watch tells a quiet step that works by them)
        try:
            _build(job)
        finally:
            marks.set()
    elif verb == "fine":
        _fine(job)
    else:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
