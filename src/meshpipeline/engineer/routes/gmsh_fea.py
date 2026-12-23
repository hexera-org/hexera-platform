# Responsibility: The FEA solid route on gmsh for the engineer: scene facts of the CAD, and a build that carries the engineer's commands out as gmsh's own controls, then measures the mesh.
# Owns: the child program (`python -m meshpipeline.engineer.routes.gmsh_fea scene|build <job.json>`) and its parent runner.
# Boundaries: no decision of what to mesh; a command it cannot carry out comes back as not done, with gmsh's words.
# Collaborates with: engineer/gmsh_facts.py, engineer/gmsh_sizes.py, engineer/routes/base.py, engineer/session.py.
from __future__ import annotations

import functools
import json
import shutil
import sys
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from meshpipeline.engineer import gmsh_script as GS
from meshpipeline.engineer import spot as SPOT
from meshpipeline.engineer.routes.base import STALL_S, STALLED, BuildResult, exit_words, run_child, write_json
from meshpipeline.engines.gmsh.driver import SICN_FLOOR
from meshpipeline.engines.gmsh.fea_tiny import TINY_SHARE
from meshpipeline.engines.mesher_log import crossings_left, mend_failed, split_race, stopped_at
from meshpipeline.engines.region_size import field_for

MODULE = "meshpipeline.engineer.routes.gmsh_fea"
#: ONE BUILD TO A COUNT TARGET (Areen, 20 Dec: "aim for about 150k" took up to 3 whole 3D meshes, 14 min each on a dirty
#: part): every size is scaled together by the factor whose SURFACE mesh lands the target (_aim: up to SURFACE_AIMS
#: surface meshes, seconds each, inside the build); the volume is meshed once. It is built again (COUNT_BUILDS at most)
#: only when the real count lands outside COUNT_BAND x the target, and the build's notes say so. Never said as a count.
SURFACE_AIMS = 4
COUNT_BUILDS = 2
COUNT_BAND = (0.67, 1.65)
#: tetrahedra per surface triangle and per V (T / A)^1.5 (dev box lab fit, 21 Dec: 61 builds of 11 parts)
SURFACE_TETS, VOLUME_TETS = 1.37, 0.85
#: gmsh's pass that untangles quadratic midside nodes curved onto the CAD (Mesh.HighOrderOptimize: 2 = elastic +
#: optimisation), told to the engineer in defaults()
HIGH_ORDER_OPTIMIZE = 2


class GmshFea:
    """FEA solid meshes on gmsh: tetrahedra (linear or quadratic), hexahedra where the shape is made of blocks."""

    name = "gmsh"
    purpose = "fea"
    #: the module that says and fixes the spots a build stops at (engineer/session.fix_spot)
    fixer: Any = SPOT

    def fixer_of(self, stop: dict[str, Any]) -> Any:
        """The code of the step that stopped: a flat section's, a thin sheet's, or the solid parts'."""
        from meshpipeline.engineer import plane_spot, sheet_spot
        return next((m for m in (plane_spot, sheet_spot) if stop.get("stage") == m.STAGE), self.fixer)

    def unforeseen(self, run_dir: Path, build_id: str, why: str) -> None:
        """A build that failed and named no stop: it still reaches Opus as one (contracts/fix_spot)."""
        from meshpipeline.contracts import fix_spot as FX
        from meshpipeline.engineer import mesh_as as MA
        from meshpipeline.engineer import plane_spot, sheet_spot
        controls, parts = _read_json(run_dir / "builds" / build_id / "job.json").get("controls") or [], self._part_ids(run_dir)
        stage = plane_spot.STAGE if MA.plane(controls, parts) else sheet_spot.STAGE if MA.thin(controls, parts) else ""
        FX.unforeseen(run_dir / "builds" / build_id, why, **({"stage": stage} if stage else {}))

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
        #: a build that fails at a spot stops there for Opus to fix (engineer/spot): the engineer's session asks for it
        self.spots = False
        #: the surface watchdog's state per build (_watched)
        self._quiet: dict[str, dict[str, Any]] = {}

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
                {"id": "valid", "says": "no inverted elements", "measure": {"what": "inverted"}, "at_most": 0}]

    def defaults(self, scene) -> dict[str, Any]:
        """What gmsh does with anything left unset, told to the engineer before it decides."""
        from meshpipeline.engineer import gmsh_sizes as GS
        from meshpipeline.engines.gmsh import fea_cusp as CUSP
        # (the sizer's own numbers, sized on this part: re-audit end_to_end R8; the volume mesher the build really
        # uses when none is set, R11 - it said "hxt" while the build ran Delaunay)
        return {"element_order": {"value": DEFAULT_ORDER, "words": "quadratic (10-node tetrahedra) unless set "
                                  "linear"},
                **GS.defaults_said(_diag(scene)),
                "volume_mesher": _default_said(default_mesher(getattr(scene, "facts", None))),
                "shape_pass": "none unless set (set_optimise: netgen, relocate, untangle, gmsh, mmg); the build "
                              "says the worst linear shape before any pass",
                # (numbers the build applies on its own, told: clean-out fea R1, 20 Dec)
                "curved_elements": {"high_order_optimize": HIGH_ORDER_OPTIMIZE,
                                    "words": "quadratic elements are curved onto the CAD and gmsh's elastic + "
                                             f"optimisation pass (Mesh.HighOrderOptimize={HIGH_ORDER_OPTIMIZE}) "
                                             "untangles their midside nodes; set_optimise straight_midsides keeps "
                                             "them straight instead"},
                "count_target": {"builds": 1, "most_builds": COUNT_BUILDS,
                                 "words": "a count target scales every size together by the factor a quick surface "
                                          "mesh of the part, inside the build, says lands the count, so ONE volume "
                                          "build lands near it; it is built a second time only when the real count "
                                          "is far off, and the build's notes then say so"},
                "thin_sheet": {"words": "with set_mesh_as: every wall keeps the CAD's thickness, the sheet is quads with a "
                                        "triangle where one fits better, first order, and its size follows the wall, "
                                        "the curves and the holes unless a size is set"},
                "rework_growth": {"words": "a rework regrades its area to the kept elements at the growth set with "
                                           "set_growth (the same default rate otherwise)"},
                # (the automatic cusp pass, told like the curved elements: re-audit 4 fea note, CUSP-1)
                "cusps": {"cusp_deg": CUSP.CUSP_DEG,
                          "words": "on a CAD part, a face that narrows to a point (two edges under "
                                   f"{CUSP.CUSP_DEG:g} degrees) at a split line between two faces of one smooth "
                                   "surface is meshed through that point on every build; the CAD is never changed, "
                                   "and each build's notes list every cusp closed or left as drawn, and why"}}

    def scene(self, run_dir: Path) -> Path:
        job = {"cad": self.cad, "unit_to_mm": self.k, "out": str(run_dir / "scene"),
               **({"reading": dict(self.reading)} if self.reading else {}),
               **({"part": dict(self.part)} if self.part else {})}
        write_json(run_dir / "scene" / "job.json", job)
        code, _s, tail = run_child(MODULE, ["scene", str(run_dir / "scene" / "job.json")],
                                   log=run_dir / "scene" / "scene.log", watch=run_dir / "scene")
        out = run_dir / "scene" / "scene.json"
        if code != 0 or not out.exists():
            raise RuntimeError(f"the part could not be read: {tail}")
        return out

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        from meshpipeline.engineer import mesh_as as MA
        parts = self._part_ids(run_dir)
        if MA.plane(controls, parts):
            from meshpipeline.engineer.routes import plane_fea, sheet_fea
            if Path(self.cad).suffix.lower() not in sheet_fea.CAD:
                return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine=self.name, applied=[], notes=[],
                                   error="a 2D model stands on a flat CAD face and this file is triangles: it needs the "
                                         "part as STEP or IGES")
            return plane_fea.build(self, run_dir, build_id, controls, stall_s=stall_s)
        if MA.thin(controls, parts):
            # THIN SHEET IS A SETTING OF THIS ROUTE (Areen, 22 Dec): the parts set so are meshed on the middle of their
            # walls, with the solid ones in the same model (sheet_fea) - the same commands, facts and review
            from meshpipeline.engineer.routes import sheet_fea
            if Path(self.cad).suffix.lower() not in sheet_fea.CAD:
                return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine=self.name, applied=[], notes=[],
                                   error="a thin sheet is read from CAD faces and this file is triangles: it needs the "
                                         "part as STEP or IGES")
            return sheet_fea.build(self, run_dir, build_id, controls, stall_s=stall_s)
        # (with Opus at the stops, no solid is a stop like any other: engineer/spot.solid says where it is open)
        if self.no_solid and not self.spots:
            return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine=self.name, applied=[], notes=[],
                               error=f"no solid can be meshed from this part: {self.no_solid}")
        if (run_dir / "scene" / "scene.json").exists() and not parts and not self.spots and Path(self.cad).suffix.lower() != ".stl":
            return BuildResult(build_id=build_id, ok=False, seconds=0.0, engine=self.name, applied=[], notes=[],
                               error="the file holds surfaces and no solid, so there is nothing to fill: set_mesh_as "
                                     "thin_sheet for 'all', with the thickness the user gives")
        self._quiet.pop(build_id, None)
        if GS.of(controls) is not None:
            # (the script is the way this part is meshed: nothing of ours is tried in its place)
            return self._build_once(run_dir, build_id, controls, stall_s=max(stall_s, GS.WALL_S))
        if self.spots:
            return self._to_the_spot(run_dir, build_id, controls, stall_s)
        r = self._as_worked_before(run_dir, build_id, controls, stall_s)
        if r is not None:
            return r
        r = self._watched(run_dir, build_id, controls, stall_s=stall_s)
        r, used = self._plain_again(run_dir, build_id, controls, r, stall_s)
        r = self._triangles_again(run_dir, build_id, used, r, stall_s)
        if self._triangles:
            return r
        first = r
        r = self._one_thread_again(run_dir, build_id, used, r, stall_s)
        # (one thread is kept for what follows only when it got the surface through)
        one = r is not first and not split_race(run_dir / "builds" / build_id / "build.log")
        how: dict[str, Any] = {"one_thread": True} if one else {}
        r = self._delaunay_again(run_dir, build_id, used, r, stall_s, how)
        tried = r
        r = self._each_part_again(run_dir, build_id, used, r, stall_s, how)
        r = r if r is tried else self._delaunay_again(run_dir, build_id, used, r, stall_s, {**how, "each_part": True})
        return self._kernel_again(run_dir, build_id, used, r, stall_s)

    @property
    def _triangles(self) -> bool:
        """Whether the part is read from triangles."""
        from meshpipeline.engineer.gmsh_facts import SURFACE_SUFFIXES
        return Path(self.cad).suffix.lower() in SURFACE_SUFFIXES

    def _as_worked_before(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]],
                          stall_s: float) -> BuildResult | None:
        """THE WAY THAT WORKED IS TAKEN FIRST (mesh hunt, 22 Dec: gmsh's own faces failed on a part's first build, the
        remeshed surface held, and the second build waited on gmsh's own faces again until its time was gone): a part of
        triangles whose newest good build in this run stands on a remeshed surface is built that way at once. None: no
        such build, or it does not work with these sizes (every way is then tried, as for a first build)."""
        if not self._triangles or any(c.get("op") == "rework" for c in controls):
            return None
        done = []
        for res in (run_dir / "builds").glob("*/result.json"):
            try:
                if res.parent.name != build_id and json.loads(res.read_text(encoding="utf-8")).get("ok"):
                    done.append((res.stat().st_mtime, json.loads((res.parent / "job.json").read_text(encoding="utf-8"))))
            except (OSError, ValueError):
                continue
        job = max(done, key=lambda d: d[0])[1] if done else {}
        if not job.get("remesh_triangles") or job.get("cad") != self.cad:
            return None
        how = {k: job[j] for k, j in (("volume_mesher", "volume_mesher"), ("places", "places"),
                                      ("raw", "raw_triangles"), ("wrap", "wrap_triangles")) if job.get(j)}
        r = self._watched(run_dir, build_id, controls, stall_s=stall_s, remesh=True, **how)
        if r.ok or r.facts_path:
            return r
        out = run_dir / "builds" / build_id
        if (out / "build.log").exists():
            (out / "build.log").replace(out / "build_as_before.log")
        (out / "result.json").unlink(missing_ok=True)
        return None

    def _triangles_again(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], r: BuildResult,
                         stall_s: float) -> BuildResult:
        """A PART OF TRIANGLES GMSH COULD NOT MESH (mesh hunt, 22 Dec: 57 of 84 real triangle files, a clean aerofoil
        among them): gmsh first makes smooth faces out of the triangles and meshes those; that is what fails, crosses
        itself or never ends. Local fix, never fatal: the build made again in a fresh child on a surface remeshed
        straight from the triangles (engineer/surface_remesh), its volume by HXT, then by Delaunay. Said."""
        out = run_dir / "builds" / build_id
        if r.ok or r.facts_path or not self._triangles or any(c.get("op") == "rework" for c in controls):
            return r
        first, again = str(r.error), r
        name, places = "build_faces.log", []
        # the surface remeshed, HXT; mended at each place HXT stops on it; Delaunay; the triangles as drawn, mended
        ways: list[dict[str, Any]] = [{}, *({"places": 1} for _ in range(PLACES_MAX)), {"volume_mesher": "delaunay"},
                                      {"raw": True}]
        for n, how in enumerate(ways):
            if "places" in how:
                at = stopped_at(out / "build.log")
                if at is None or at in places:
                    continue
                places.append(at)
                how = {"places": [at]}
            if (out / "build.log").exists():
                (out / "build.log").replace(out / name)
            name = f"build_remeshed_{n + 1}.log"
            again = self._watched(run_dir, build_id, controls, stall_s=stall_s, remesh=True, **how)
            again.seconds = round(float(again.seconds or 0.0) + float(r.seconds or 0.0), 1)
            if again.ok or NO_REMESH in str(again.error) and not how:
                break
            r = again
        if not again.ok and OFF_TRIANGLES in first:
            # (its own surface was off the triangles, not broken: better than none, and the note says how far)
            last = self._watched(run_dir, build_id, controls, stall_s=stall_s, loose=True)
            last.seconds = round(float(last.seconds or 0.0) + float(again.seconds or 0.0), 1)
            again = last if last.ok else again
        if not again.ok:
            # (the last way: wrapped from outside, measured and said - a surface that cannot cross itself; by Delaunay
            # where HXT dies on it, as it did of its own memory fault adding a point on the wrap)
            for how in ({}, {"volume_mesher": "delaunay"}):
                if how:
                    (out / "build.log").replace(out / "build_wrap_hxt.log")
                last = self._watched(run_dir, build_id, controls, stall_s=stall_s, remesh=True, wrap=True, **how)
                last.seconds = round(float(last.seconds or 0.0) + float(again.seconds or 0.0), 1)
                if last.ok:
                    return last
                again.seconds = last.seconds
                again.error = f"{str(again.error)[:300]}; wrapped from outside: {str(last.error)[:300]}"
                if not hxt_fell(out / "build.log"):
                    break
        return again

    def _to_the_spot(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], stall_s: float) -> BuildResult:
        """A BUILD OPUS DRIVES (22 Dec: "Opus governs the entire pipeline"): made once, and where it fails it stops and
        says where (engineer/spot). No other mesher, size or order of parts is tried in Opus's place. The one thing
        done again here is gmsh's own thread fault (_one_thread_again): the same faces at the same sizes, no choice."""
        from meshpipeline.engineer import surface_watch as SW
        out = run_dir / "builds" / build_id

        def once(**how: Any) -> BuildResult:
            watch = SW.SurfaceWatch(out / "build.log", threads=1 if how.get("one_thread") else self.threads)
            self._quiet[build_id] = {"watch": watch}
            r = self._build_once(run_dir, build_id, controls, stall_s=stall_s, **how)
            # (a rework that could not run says why itself: its base stands, and no spot stopped)
            if not r.ok and SPOT.read(out) is None and not any(c.get("op") == "rework" for c in controls):
                nowhere = (f"the volume mesher threw away nearly every point it tried for {watch.quiet_for:g} s; "
                           if watch.nowhere else "")
                stop = SPOT.from_log(out, nowhere + str(r.error)[-600:], threads=watch.threads,
                                     quiet=[] if nowhere else [t for t, _a in watch.fired])
                if (last := SPOT.base_of(run_dir, controls)) is not None and not (out / SPOT.SURFACE).exists():
                    # (the mesher died in the fix itself: the good surface is the build's before, and goes on from there)
                    stop = SPOT.Stopped(f"this fix did not work ({stop}); the surface is as it was in {last.name}",
                                        stop.faces, stop.parts, stop.at, kind="fix")
                SPOT.say(out, stop, _read_json(run_dir / "scene" / "scene.json"))
                r.error = f"stopped at one spot: {stop}"
                died.append((stop, watch.quiet_s))
            return r

        def placed(r: BuildResult) -> BuildResult:
            """A mesher that died or hung and left only suspects, or none: the place is looked for (engineer/find_spot)."""
            if not died or r.ok or len(died[-1][0].faces) == 1:
                return r
            from meshpipeline.engineer import find_spot
            stop = find_spot.complete(died[-1][0], out, cores=machine_cpus(), stall_s=min(stall_s, died[-1][1]))
            SPOT.say(out, stop, _read_json(run_dir / "scene" / "scene.json"))
            r.error = f"stopped at one spot: {stop}"
            return r

        died: list[tuple[Any, float]] = []
        r = once()
        if r.ok or not split_race(out / "build.log"):
            return placed(r)
        died.clear()
        (out / "build.log").replace(out / "build_threads.log")
        (out / SPOT.FILE).unlink(missing_ok=True)
        return self._said_again(out, placed(once(one_thread=True)), r, "gmsh stopped while meshing faces side by side, so the "
                                "build was made again one face at a time (same sizes)")

    def _one_thread_again(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], r: BuildResult,
                          stall_s: float) -> BuildResult:
        """GMSH DIED WHILE ITS THREADS SPLIT A SHARED EDGE (mesh hunt, 21 Dec: a pipe bend stopped in the surface step
        on two threads, on one thread never; an aircraft was built in 2 of 4 runs on two threads and in 3 of 3 on one):
        where the outline of a face crosses itself, gmsh splits edges that another thread is meshing from. Local fix,
        never fatal: the build made once more in a fresh child, the faces one at a time. Only a build that died in that
        step. Said."""
        out = run_dir / "builds" / build_id
        log = out / "build.log"
        if r.ok or r.facts_path or any(c.get("op") == "rework" for c in controls) or not split_race(log):
            return r
        log.replace(out / "build_threads.log")
        again = self._watched(run_dir, build_id, controls, stall_s=stall_s, one_thread=True)
        return self._said_again(out, again, r, "gmsh stopped while meshing faces side by side, so the build was made "
                                "again one face at a time (same sizes)")

    @staticmethod
    def _said_again(out: Path, again: BuildResult, r: BuildResult, said: str) -> BuildResult:
        """A build made again: what was done goes in its notes (and its own record) and both times count."""
        again.notes = [*(again.notes or []), said]
        res_path = out / "result.json"
        if res_path.exists():
            res = json.loads(res_path.read_text(encoding="utf-8"))
            res.update({"notes": again.notes})
            write_json(res_path, res)
        again.seconds = round(float(again.seconds or 0.0) + float(r.seconds or 0.0), 1)
        return again

    def _delaunay_again(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], r: BuildResult,
                        stall_s: float, how: dict[str, Any]) -> BuildResult:
        """HXT FAILED ON A SOUND SURFACE (mesh hunt, 21 Dec: it cannot tell apart two pockets between the same faces, and
        it died of its own memory fault on a perforated plate): local fix, never fatal - the volume is filled once more
        in a fresh child by Delaunay, which takes both, with any cusp left as drawn. Not when the surface still crosses
        itself: no volume mesher fills that. how: how the build that failed was made (its parts on their own, its
        faces one at a time), kept. Said."""
        out = run_dir / "builds" / build_id
        log = out / "build.log"
        if r.ok or r.facts_path or any(c.get("op") == "rework" for c in controls) or not hxt_fell(log):
            return r
        each_part = bool(how.get("each_part"))
        log.replace(out / ("build_each_hxt.log" if each_part else "build_hxt.log"))
        again = self._watched(run_dir, build_id, controls, stall_s=stall_s, volume_mesher="delaunay", **how)
        if not again.ok:
            again.seconds = round(float(again.seconds or 0.0) + float(r.seconds or 0.0), 1)
            return again
        if each_part:       # (why the parts are on their own was said by the build this one replaces)
            again.notes = [*(again.notes or []), *(r.notes or [])[-1:]]
        return self._said_again(out, again, r, "gmsh's HXT could not fill this part's volume, so gmsh's Delaunay "
                                "filled it instead (same surface sizes)")

    def _each_part_again(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], r: BuildResult,
                         stall_s: float, how: dict[str, Any]) -> BuildResult:
        """PARTS THAT CANNOT BE MESHED TOGETHER (ASM9, 21 Dec: a bolt's under-head fillet grazes its washer's bore along
        a line; the two surface meshes cross there and the volume mesh of the assembly failed): local fix, never fatal -
        an assembly's failed build is made again once, in a fresh child (a failed volume mesh leaves gmsh meshing
        nothing more), with every part volume-meshed on its own (engineer/gmsh_prep.mark_each); faces the parts share
        stay shared, and the joints tie them where they only touch. Said."""
        if r.ok or r.facts_path or any(c.get("op") == "rework" for c in controls) or self._parts(run_dir) < 2:
            return r
        out = run_dir / "builds" / build_id
        if mend_failed(out / "build.log"):
            how = {**how, "mend": False}        # (the surface is the same one: what no finer size mended is not tried again)
        if (out / "build.log").exists():
            (out / "build.log").replace(out / "build_together.log")
        again = self._watched(run_dir, build_id, controls, stall_s=stall_s, each_part=True, **how)
        said = (f"the parts could not be meshed together ({str(r.error)[:160]}), so the build was made again with each "
                "part volume-meshed on its own: faces the parts share are still shared, and where they only touch the "
                "joints tie them")
        return self._said_again(out, again, r, said)

    def _kernel_again(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], r: BuildResult,
                      stall_s: float) -> BuildResult:
        """A CAD FACE GMSH CANNOT MESH (mesh hunt, 22 Dec: "Impossible to mesh periodic surface", "The 1D mesh seems not
        to be forming a closed loop", on solids sound as drawn): the last way, never fatal - the build made once more in
        a fresh child on the CAD kernel's own triangles, remeshed (engineer/kernel_surface), every part on its own.
        The error of the way before it stands when this fails too. Said."""
        out = run_dir / "builds" / build_id
        if r.ok or r.facts_path or any(c.get("op") == "rework" for c in controls):
            return r
        for n, how in enumerate(({}, {"volume_mesher": "delaunay"})):
            if (out / "build.log").exists():
                (out / "build.log").replace(out / ("build_faces.log" if n == 0 else "build_kernel_hxt.log"))
            again = self._watched(run_dir, build_id, controls, stall_s=stall_s, kernel=True, each_part=True, **how)
            again.seconds = round(float(again.seconds or 0.0) + float(r.seconds or 0.0), 1)
            if again.ok:
                return again
            r.seconds = again.seconds
            if not hxt_fell(out / "build.log"):
                break
        r.error = f"{str(r.error)[:400]}; from the CAD kernel's own triangles: {str(again.error)[:300]}"
        return r

    @staticmethod
    def _part_ids(run_dir: Path) -> list[str]:
        try:
            scene = json.loads((run_dir / "scene" / "scene.json").read_text(encoding="utf-8"))
            return [str(p["id"]) for p in scene.get("parts") or []]
        except (OSError, ValueError):
            return []

    def _parts(self, run_dir: Path) -> int:
        return len(self._part_ids(run_dir))

    def _plain_again(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], r: BuildResult,
                     stall_s: float) -> tuple[BuildResult, list[dict[str, Any]]]:
        """The build made again with every face as drawn when merged tiny faces failed it; (the result, the commands
        it was built with)."""
        merge = next((c for c in reversed(controls) if c.get("op") == "small_features" and c.get("merge", True)), None)
        if r.ok or merge is None or r.facts_path or _volume_stage(r.error) \
                or any(c.get("op") == "rework" for c in controls):
            # (a local fix that failed says why itself: with no faces merged it is another part than its base's, and the
            # second try only said "the commands changed" over the real reason, 22 Dec)
            # (a volume mesh that failed is not the merged faces': their surfaces were meshed - the parts go on their
            # own instead, _each_part_again)
            return r, controls
        # MERGES THAT CRASH OR HANG THE MESHER (live job 0402ab09, 18 Dec: faces under 1 mm merged on a valve housing;
        # gmsh died on one merged surface in two runs and hung on another in a third): local fix, never fatal - built
        # again once with every face as drawn, said
        out = run_dir / "builds" / build_id
        if (out / "build.log").exists():
            (out / "build.log").replace(out / "build_merged.log")
        plain = [dict(c, merge=False) if c is merge else c for c in controls]
        again = self._watched(run_dir, build_id, plain, stall_s=stall_s)
        said = (f"gmsh did not finish meshing the merged tiny faces ({str(r.error).split(':')[0][:120]}), so the build was made "
                "again with every face as drawn (no faces merged)")
        rows = [dict(a) for a in (again.applied or [])]
        row = next((a for a in rows if a.get("op") == "small_features" and a.get("id") == merge.get("id")), None)
        if row is None:
            rows.append({"id": merge.get("id"), "op": "small_features", "done": False, "note": said})
        else:
            row["note"] = f"{row.get('note') or ''}; {said}".lstrip("; ")
            row["merged"] = False
        again.applied = rows
        again.notes = [*(again.notes or []), said]
        again.seconds = round(float(again.seconds or 0.0) + float(r.seconds or 0.0), 1)
        res_path = out / "result.json"
        if res_path.exists():  # the build's own record says it too
            res = json.loads(res_path.read_text(encoding="utf-8"))
            res.update({"applied": rows, "notes": again.notes})
            write_json(res_path, res)
        return again, plain

    def _watched(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
                 stall_s: float = STALL_S, **how: Any) -> BuildResult:
        """A build with the per-surface watchdog (engineer/surface_watch, H1/H4): a surface that keeps the log quiet
        past SURFACE_QUIET_S stops the build, and it is built again with only that surface's next ladder step (refine
        its curves, another 2D algorithm, a compound with its neighbours). The steps found stay for this build's later
        rungs, and MAX_REBUILDS bounds them all together. What moves is never stopped by a clock."""
        from meshpipeline.engineer import surface_watch as SW

        kept = self._quiet.setdefault(build_id, {"done": {}, "steps": {}, "rebuilds": 0, "watch": None})
        said: list[str] = []
        spent = 0.0
        out = run_dir / "builds" / build_id
        while True:
            watch = kept["watch"] = SW.SurfaceWatch(out / "build.log",
                                                    threads=1 if how.get("one_thread") else self.threads)
            r = self._build_once(run_dir, build_id, controls, stall_s=stall_s, **how)
            spent += float(r.seconds or 0.0)
            if r.ok or not watch.fired:
                break
            if watch.nowhere:
                said.append("the volume mesher threw away nearly every point it tried for "
                            f"{watch.quiet_for:g} s and was stopped")
                break
            if self._triangles:
                said.append(f"the surface mesher went quiet for {watch.quiet_for:g} s and was stopped")
                break                    # (its faces have no curves to refine: _triangles_again)
            nxt = SW.next_steps(kept["done"], watch.fired) if kept["rebuilds"] < SW.MAX_REBUILDS else None
            if nxt is None:
                said.append(f"the surface mesher went quiet for {watch.quiet_for:g} s on surface "
                            + ", ".join(f"{t} ({a})" for t, a in watch.fired)
                            + " again after the steps it was given (refined curves, another 2D algorithm, a compound); "
                              "stopped")
                break
            kept["steps"].update(nxt)
            kept["rebuilds"] += 1
            said.append(SW.words(nxt, watch.quiet_for, watch.fired))
            if (out / "build.log").exists():
                (out / "build.log").replace(out / f"build_quiet{kept['rebuilds']}.log")
        if said:
            r.notes = [*(r.notes or []), *said]
            r.seconds = round(spent, 1)
        return r

    def _build_once(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
                    stall_s: float = STALL_S, each_part: bool = False, volume_mesher: str = "",
                    one_thread: bool = False, mend: bool = True, remesh: bool = False,
                    loose: bool = False, places: list[list[float]] | None = None, raw: bool = False,
                    wrap: bool = False, kernel: bool = False) -> BuildResult:
        out = run_dir / "builds" / build_id
        job = {"cad": self.cad, "unit_to_mm": self.k, "out": str(out), "controls": controls,
               **({"reading": dict(self.reading)} if self.reading else {}),
               **({"each_part": True} if each_part else {}),
               **({"volume_mesher": volume_mesher} if volume_mesher else {}),
               **({"one_thread": True} if one_thread else {}),
               **({} if mend else {"mend": False}),
               **({"remesh_triangles": True} if remesh else {}),
               **({"loose": True} if loose else {}),
               **({"places": places} if places else {}),
               **({"raw_triangles": True} if raw else {}),
               **({"wrap_triangles": True} if wrap else {}),
               **({"kernel_triangles": True} if kernel else {}),
               **({"spots": True} if self.spots else {}),
               **({"resurface": new} if (new := SPOT.resurfaced(run_dir, controls)) else {}),
               **({"spot_base": str(base)} if (base := SPOT.base_of(run_dir, controls)) else {}),
               "scene": str(run_dir / "scene" / "scene.json"), "threads": self.threads,
               # (the vCPUs HXT runs on: this machine's)
               "machine_cpus": machine_cpus()}
        kept = self._quiet.get(build_id) or {}
        watch = kept.get("watch")
        if kept.get("steps"):
            job["surface_steps"] = {str(k): v for k, v in kept["steps"].items()}
        write_json(out / "job.json", job)
        # THE MESHER'S OWN PROGRESS, read from its log as it runs (engines/mesher_log): its stage and count to the run
        # box, its pace kept, and a stall measured against that pace told to the user and to Opus
        from meshpipeline.engines.mesher_log import GmshLogReader
        reader: Any = GmshLogReader(out / "build.log")
        child_stall = stall_s
        if watch is not None:
            from meshpipeline.engineer.surface_watch import WatchedReader
            reader, child_stall = WatchedReader(reader, watch, stall_s), min(stall_s, watch.quiet_s)
        # (watch=None: the log is the progress the surface watch reads; the reader's progress.json, rewritten on every
        # poll in the build folder, made a watched folder look busy for good)
        code, seconds, tail = run_child(MODULE, ["build", str(out / "job.json")], stall_s=child_stall,
                                        log=out / "build.log", watch=None, reader=reader)
        stalled = reader.stalls[-1] if reader.stalls else None
        res_path = out / "result.json"
        if res_path.exists():
            res = json.loads(res_path.read_text(encoding="utf-8"))
            r = BuildResult.from_dict({**res, "build_id": build_id, "seconds": round(seconds, 1)})
            if code != 0 and r.ok:
                r.ok, r.error = False, f"the mesher stopped ({exit_words(code)}): {tail}"
            if stalled:
                r.notes = [*(r.notes or []), _stall_note(stalled)]
            return r
        if stalled:
            tail = f"{_stall_note(stalled)}\n{tail}"
        why = ("it made no progress for a long stretch (nothing new in its log or folder), so it was stopped"
               if code == STALLED else f"the mesher stopped ({exit_words(code)})")
        return BuildResult(build_id=build_id, ok=False, seconds=round(seconds, 1), engine=self.name,
                           error=f"{why}: {tail}")


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


#: what gmsh says when the VOLUME mesh fails (every surface was meshed): the merged faces are not the cause
VOLUME_STAGE_WORDS = ("3D mesh failed", "PLC Error", "facet intersect", "recover constrained")


def _volume_stage(error: Any) -> bool:
    return any(w in str(error or "") for w in VOLUME_STAGE_WORDS)


def _stall_note(fact: dict[str, Any]) -> str:
    """A stall this build had, as Opus reads it with the build (engines/mesher_log.opus_fact's numbers)."""
    from meshpipeline.engines.mesher_log import STOP_MULTIPLE
    return (f"the mesher went quiet for {fact['quiet_s']:g} s in its {fact.get('stage') or 'first'} stage, "
            f"{fact['times']:g}x the slowest stretch this build had had ({fact['slowest_s']:g} s; it is stopped only "
            f"past {STOP_MULTIPLE:g}x)")


# ---------------------------------------------------------------------------------------------------- child side
def _scene(job: dict[str, Any]) -> None:
    import gmsh
    import numpy as np

    from meshpipeline.engineer import gmsh_facts as GF

    out = Path(job["out"])
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 1)
    try:
        loaded = GF.load(gmsh, job["cad"], float(job.get("unit_to_mm") or 1.0), job.get("reading"), keep=out)
        facts, arrays = GF.scene_facts(gmsh, surface=bool(loaded.get("surface")))
        # (what read the part, with its own version: the pipeline canvas's CAD in, engineer/build_trace)
        loaded["reader"] = tool_of(gmsh, settings=False)
        part = dict(job.get("part") or {})
        loaded.update({k: v for k, v in part.items() if k != "check_box_mm"})
        if part.get("check_box_mm"):
            # THE SIZES AGREE WITH THE CHECK'S (17 Dec): the part's box as read here against the box the geometry
            # check measured; a difference is said in the facts Opus reads
            from meshpipeline.engineer.part_input import agreement
            got = agreement(facts.get("box_mm"), part["check_box_mm"])
            if got is not None:
                loaded["check"] = got
        facts["loaded"] = loaded
        np.savez_compressed(out / "scene.npz", **arrays)
        write_json(out / "scene.json", facts)
    finally:
        gmsh.finalize()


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
                                         "better quality on this kind of part)"}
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
                            + f"small features read against {h:.3g} mm elements: " + "; ".join(said)
                            + ("" if changed else "; set_small_features width_mm merges faces under a width you "
                               "choose, and set_mesh_faces_as_one meshes chosen touching faces as one")})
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
            note += (". A quadrilateral face meets the tetrahedra through pyramids, and the tetrahedra beside them "
                     "usually hold the worst shapes (plate lab: worst 0.27 -> 0.03); structured faces suit a part "
                     "that is structured throughout")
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
            recs = MEND.mend_shapes_model(gmsh, vols, targets=[
                {"id": "floor", "figure": "scaled_jacobian", "op": ">=", "target": float(SHAPE_FLOOR)}])
            fixed = sum(int(r.get("mended") or 0) + int(r.get("moved_inside") or 0) + int(r.get("moved_on_cad") or 0)
                        for r in recs)
            words = (f"the local mend changed {fixed:,} node(s) or element(s) round the worst shapes"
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
            gmsh.model.mesh.setCompound(2, tags)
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
        result["error"] = (f"the rework could not run: {why}. Nothing was built. Drop the rework for a full rebuild "
                           "from the CAD, or rework another build")
    try:
        base_job = json.loads((bdir / "job.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return refuse(f"there is no build {base} to rework")
    if _plain(base_job.get("controls") or []) != _plain(controls):
        return refuse(f"the commands changed since {base} (a rework keeps every other command as it was)")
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
    cad = _Late(lambda: RT.Cad(job["cad"], load=lambda: GF.load(gmsh, job["cad"], k, job.get("reading"))))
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
                whole, got = LW.rework(whole, cad, tool, rows, {**(c.get("args") or {}), "growth": rate}, GF.tet_measures)
                changed = changed or got.ok
                step(f"{tool} on the area")
            except Exception as exc:  # noqa: BLE001 - an area the tools cannot rework stays as it was; never fatal
                row(c, False, f"{tool} could not rework that area ({type(exc).__name__}: {str(exc)[:160]}); it is as "
                              f"it was in {base}")
                continue
            row(c, bool(got.ok), f"{tool} on {where} ({len(rows):,} elements of {base}): " + (got.note or got.status)
                + ("" if got.ok else "; that area is as it was in " + base))
        if not changed:
            _as_base(bdir, out, base, base_job, result)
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
        # (the base's own finer places, and the areas made finer here)
        from meshpipeline.engineer import asked_places as AP
        facts["finer"] = [*(json.loads((bdir / "mesh_facts.json").read_text(encoding="utf-8")).get("finer") or []),
                          *AP.finer([{**c, "op": "size", "size_mm": (c.get("args") or {}).get("size_mm"), "where": _area_refs(c)}
                                     for c in reworks if (c.get("args") or {}).get("size_mm")], scene, rate - 1.0)]
        walls = GF.through_wall(scene, facts.get("faces") or {})
        if walls:
            facts["through_wall"] = walls
        step("measured it")
        kept = _joints_kept(bdir, whole.changed_faces)
        _joints(whole.msh, controls, facts, result, kept=kept)
        step("checked the joints")
        bad = opened()
        step("gmsh opened the file")
        if bad:
            (out / "mesh.msh").unlink()
            return refuse(f"gmsh cannot open the mesh it leaves ({bad})")
    finally:
        if opened:
            opened()             # (gmsh is read by one at a time)
        cad.close()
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
    return list(where.get("faces") or []) or [{k: where[k] for k in ("box", "point", "radius_mm") if k in where}]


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


def _as_base(bdir: Path, out: Path, base: str, base_job: dict[str, Any], result: dict[str, Any]) -> None:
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
                "one end is not narrow: see the cusp notes)")
    out = []
    if rows:
        out.append(f"faces narrower than {asked:.3g} mm merged: " + ", ".join(
            f"F{r['face']} ({r['width_m']:.3g} mm) into F{r['into']}" for r in rows[:12]))
    if kept:
        out.append("kept as drawn: " + ", ".join(f"F{r['face']} ({r['width_m']:.3g} mm, {r['why']})" for r in kept[:12]))
    return "; ".join(out)


def _cusps(gmsh, loaded: dict[str, Any], merges: dict[str, Any]) -> list[dict[str, Any]]:
    """CUSP-1 (18 Dec): the cusps at split lines (engines/gmsh/fea_cusp), on a CAD part gmsh meshes itself; never a
    face or curve a tiny-face merge already meshes as one."""
    if loaded.get("surface"):
        return []
    from meshpipeline.engines.gmsh import fea_cusp as CUSP
    from meshpipeline.engines.gmsh import fea_tiny as TINY

    own = TINY.members(merges) if TINY.active(merges) else []
    return CUSP.plan(gmsh, skip_faces=[t for d, t in own if d == 2], skip_curves=[t for d, t in own if d == 1])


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


def hxt_fell(log: Path) -> bool:
    """Whether this build's log ends in HXT filling the volume (an error or a crash there), on a surface that does not
    cross itself."""
    try:
        text = log.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    cut = text.rfind("Meshing 3D...")
    if cut < 0 or "HXT" not in text[cut:] and "Creating an empty mesh with" not in text[cut:]:
        return False
    if "Done meshing 3D" in text[cut:] or "Meshing 2D..." in text[cut:]:
        return False
    return not crossings_left(text)


#: on the model: the last build of this same surface was not mended by finer sizes, so they are not tried again
NO_MEND = "meshpipeline.no_mend"
#: on the model: a surface off the triangles' volume is meshed as it is
LOOSE = "meshpipeline.loose"


#: places the volume mesher may name on one remeshed surface, each mended and tried again
PLACES_MAX = 5


def _uncross(gmsh, notes: list[str] | None, settle: Any = None, only_there: bool = False, at: Any = None,
             row: dict[str, Any] | None = None) -> None:
    """The surface mesh freed of the places where it crosses itself (engineer/surface_cross), before the volume. A
    part whose triangles are all there is of it is left as it is. `only_there`: the
    faces that cross are all that changes (Opus's own fix), never the whole surface. `at`: that fix, for the faces or the
    place it names (engineer/spot.others), and what came of it goes on its `row`."""
    from meshpipeline.engineer import gmsh_sizes as SIZES_NOW
    from meshpipeline.engineer import surface_cross as CROSS
    from meshpipeline.engineer import surface_tips as TIPS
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
    undo = SPOT.holder(gmsh) if only_there else None
    try:
        # (two parts that only touch along a line cross at any size: no finer size is tried on them, engineer/spot)
        now = CROSS.find(gmsh)
        pairs = now["pairs"]
        if not pairs:
            return              # (nothing crosses inside what is filled together)
        leave = frozenset(k for k, on in SPOT.touching(gmsh, pairs).items() if on) | SPOT.others(now, at)
        finer = not gmsh.model.getAttribute(NO_MEND) and len(leave) < len(pairs)
        got = CROSS.mend(gmsh, remesh, SIZES_NOW.background_now(), finer=finer, undo=undo,
                         leave=leave if finer else frozenset())
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the volume mesher judges the surface as it is
        print(f"surface_cross failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        if undo is not None:    # (Opus's own fix: it is told, with the surface as it was, never left to guess)
            undo()
            raise SPOT.Stopped(f"this fix did not work ({type(exc).__name__}: {exc}); the surface is as it was before it",
                               [], [], [], kind="fix") from exc
        return
    if got:
        print(f"surface_cross: {got['first']} crossing(s) -> {got['left']} in {got['rounds']} round(s), "
              f"{got['between']} of them between two bodies")
        if row is not None:
            row.update(done=got["left"] < got["first"], note=f"{row['note']}. {SPOT.finer_words(got)}")
        if notes is not None:
            notes.append(got["words"])
    left = max((t["long"] for t in TIPS.lost_tips(gmsh)), default=0.0)
    if notes is not None and made:
        notes.append(f"{made} sharp tip{'s' if made != 1 else ''} the surface mesher left out or made flat (thinner there "
                     "than any one size) meshed again in rings on the CAD, up to the point")
    if notes is not None and left:
        notes.append(f"THE LAST {left:.3g} mm OF A SHARP TIP IS NOT IN THE MESH: the part is thinner there than its "
                     "elements; ask a finer size at the tip when its end matters")


def _tips(gmsh) -> int:
    """The sharp tips the surface mesh lost, made again (engineer/surface_tips); how many. Never fatal."""
    from meshpipeline.engineer.surface_tips import make_tips

    try:
        return make_tips(gmsh)
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: the tip is left as the mesher made it
        print(f"surface_tips failed: {exc}", file=sys.stderr)
        return 0


def _volume(gmsh, volume_factor: float, notes: list[str] | None = None, settle: Any = None,
            folder: Any = None, spots: bool = False, mend: Any = None,
            as_is: bool = False, row: dict[str, Any] | None = None) -> None:
    """The volume, meshed volume_factor times the size field (the faces already meshed at it). `folder`: the build's,
    where the finished surface is kept for its step's picture. `spots`: Opus drives (engineer/spot) - a surface that
    crosses itself stops the build, and is meshed finer only when `mend`, Opus's own fix "finer", asks for it; `as_is`, its "fill_with": filled
    as it stands (a mesher gets through some crossings, a flat sliver's above all)."""
    from meshpipeline.engineer.gmsh_prep import generate_volumes, keep_surface, surface_once

    surface_once(gmsh)
    _held(gmsh, notes, as_is or bool(gmsh.model.getAttribute(LOOSE)))
    if mend or not spots:
        _uncross(gmsh, notes, settle, spots, mend, row)
    if folder is not None:
        keep_surface(gmsh, folder)
    if spots:
        SPOT.keep(gmsh, folder)
        if not as_is:
            SPOT.check(gmsh)

    # (parts the load left as drawn are meshed on their own, after the conformal rest: gmsh_prep.generate_volumes)
    if abs(volume_factor - 1.0) < 1e-9:
        generate_volumes(gmsh)
        if spots:
            SPOT.filled(gmsh)
        return
    f0 = float(gmsh.option.getNumber("Mesh.MeshSizeFactor"))
    gmsh.option.setNumber("Mesh.MeshSizeFactor", f0 * volume_factor)
    try:
        generate_volumes(gmsh)
    finally:
        gmsh.option.setNumber("Mesh.MeshSizeFactor", f0)
    if spots:
        SPOT.filled(gmsh)


#: the build's note when engineer/split_hex could not split the mesh and gmsh's own split was used (wave 12 decision 2:
#: every never-fatal rail is said, so Opus reviews the build with that fact)
SPLIT_FELL_BACK = ("the hexahedra were split by gmsh's own split, not the one that keeps them valid: that split failed "
                   "({why}). gmsh's own split can put new nodes across a hole's seam and fold hexahedra there")


def _scripted(gmsh, script: dict[str, Any], job: dict[str, Any], result: dict[str, Any]) -> list[dict[str, Any]]:
    """The mesh by Opus's own script (engineer/gmsh_script), in place of _generate; no cusp is closed by it."""
    said = GS.mesh(gmsh, str(script.get("code") or ""), cores=int(job.get("machine_cpus") or 1))
    result["applied"].append({"id": script.get("id"), "op": GS.OP, "done": True, "note": said})
    from meshpipeline.engineer.gmsh_prep import keep_surface
    keep_surface(gmsh, Path(job["out"]))
    return []


def _spot_resurfaced(gmsh, job: dict[str, Any], fixes: list[dict[str, Any]], result: dict[str, Any]
                     ) -> list[dict[str, Any]]:
    """The volume in a surface Opus had made from the part's triangles (_prepared), with its other fixes on it."""
    last, fill = fixes[-1], ("fill_apart", "fill_with")
    if last.get("how") not in (*fill, "resurface"):
        raise SPOT.Stopped(f"{last.get('how')} works on gmsh's own faces, and this surface was made from the part's "
                           "triangles: ask a finer size there (set_size on its faces) or resurface again",
                           sorted(SPOT.named(last)), [], [], kind="fix")
    said = [SPOT.fix(gmsh, c, cores=1) if c.get("how") in (*fill, "resurface") else "its size is in the surface made anew"
            if c.get("size_mm") else "replaced by the surface made anew" for c in fixes]
    result["applied"] += [{"id": c.get("id"), "op": SPOT.OP, "done": True, "note": s}
                          for c, s in zip(fixes, said, strict=True)]
    if any(c.get("how") == "fill_with" for c in fixes):
        _machine_threads(gmsh, next(str(c["volume_mesher"]) for c in reversed(fixes) if c.get("how") == "fill_with"), job)
        result["tool"] = tool_of(gmsh)
    _volume(gmsh, _landing(gmsh)[1], result["notes"], None, Path(job["out"]), bool(job.get("spots")), False,
            last.get("how") == "fill_with")
    return []


def _spot_fixed(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], merges: dict[str, Any], cusps: Any,
                result: dict[str, Any]) -> list[dict[str, Any]]:
    """The mesh with Opus's fixes at the spots a build stopped at (engineer/spot): from the stopped build's own surface
    and the last fix alone, or - when anything else changed since - a fresh surface with every fix on it. Returns the
    cusps closed on it."""
    from meshpipeline.engineer.gmsh_prep import make_surface
    out, fixes, cores = Path(job["out"]), SPOT.of(controls), int(job.get("machine_cpus") or 1)
    if job.get("resurface"):
        return _spot_resurfaced(gmsh, job, fixes, result)
    base = Path(job["spot_base"]) if job.get("spot_base") else None
    # (faces meshed again beside merged tiny ones need the merge made again: the whole surface then)
    keeps = fixes[-1].get("how") in ("fill_apart", "fill_with") or not _tiny(merges)
    kept = base is not None and keeps and SPOT.restore(gmsh, base)
    done: list[dict[str, Any]] = []
    try:
        if kept:
            said = [SPOT.fix(gmsh, c, cores=cores) if c is fixes[-1] or c.get("how") in ("fill_apart", "fill_with")
                    else "kept from the build before" for c in fixes]
            done = (SPOT.read(base) or {}).get("cusps") or []
        else:
            def surface() -> None:
                if any(not c.get("left") for c in cusps or []):
                    done.extend(_cusped(gmsh, merges, cusps))
                    return
                make_surface(gmsh)
                if _tiny(merges):
                    _settle(gmsh, merges)
            said = SPOT.afresh(gmsh, fixes, surface)
            said = [s or SPOT.fix(gmsh, c, cores=cores) for s, c in zip(said, fixes, strict=True)]
    except SPOT.Stopped:
        raise               # (the fix worked, and the next face stopped: that is the new spot)
    except Exception as exc:
        if kept:
            c = fixes[-1]
            raise SPOT.Stopped(f"this fix did not work ({exc}); the surface is as it was before it",
                               sorted(SPOT.named(c)), [int(p[1:]) for p in c.get("parts") or []], [], kind="fix") from exc
        raise
    result["applied"] += [{"id": c.get("id"), "op": SPOT.OP, "done": True, "note": s}
                          for c, s in zip(fixes, said, strict=True)]
    result["notes"].append("the surface of the build that stopped was kept, and only the spot changed" if kept else
                           "the surface was made afresh, with the fixes at the spots on it")
    result["cusps_closed"] = done
    if any(c.get("how") == "fill_with" for c in fixes):
        _machine_threads(gmsh, next(SPOT.filler_of(c) for c in reversed(fixes) if c.get("how") == "fill_with"), job)
        result["tool"] = tool_of(gmsh)
    mend = next((c for c in reversed(fixes[-1:] if kept else fixes) if c.get("how") == "finer"), None)
    _volume(gmsh, _landing(gmsh)[1], result["notes"], (lambda: _settle(gmsh, merges)) if _tiny(merges) else None, out,
            bool(job.get("spots")), mend, fixes[-1].get("how") == "fill_with",
            next((r for r in reversed(result["applied"]) if mend and r.get("op") == SPOT.OP and r.get("id") == mend.get("id")), None))
    done[:] = _still_closed(gmsh, done)
    return done


def _generate(gmsh, merges: dict[str, Any], cusps: list[dict[str, Any]] | None = None,
              volume_factor: float = 1.0, notes: list[str] | None = None,
              folder: Any = None, spots: bool = False, tets: Any = None) -> list[dict[str, Any]]:
    """The mesh (_generate_tets, or what `tets()` makes); hexahedra by splitting are split after it, every one valid (engineer/split_hex:
    gmsh's own split put new nodes across a hole's seam and folded hexahedra there). `notes`: the build's notes, for
    what the split kept straight. Returns the cusps closed."""
    tets = tets or (lambda: _generate_tets(gmsh, merges, cusps, volume_factor, notes, folder, spots))
    if int(gmsh.option.getNumber("Mesh.SubdivisionAlgorithm")) != 2:
        return tets()
    gmsh.option.setNumber("Mesh.SubdivisionAlgorithm", 0)
    try:
        done = tets()
    finally:
        gmsh.option.setNumber("Mesh.SubdivisionAlgorithm", 2)
    try:
        from meshpipeline.engineer import split_hex as SPLIT
        said = SPLIT.words(SPLIT.split(gmsh, SLIVER_FLOOR))
    except Exception as exc:  # noqa: BLE001 - LOCAL FIX, NEVER FATAL: gmsh's own split, as it was
        print(f"split_hex failed, gmsh's split instead: {exc}", file=sys.stderr)
        if not len(gmsh.model.mesh.getElementsByType(5)[0]):
            gmsh.model.mesh.refine()
        said = SPLIT_FELL_BACK.format(why=(str(exc).strip() or type(exc).__name__)[:160])
    if said and notes is not None:
        notes.append(said)
    return done


def _generate_tets(gmsh, merges: dict[str, Any], cusps: list[dict[str, Any]] | None = None,
                   volume_factor: float = 1.0, notes: list[str] | None = None,
                   folder: Any = None, spots: bool = False) -> list[dict[str, Any]]:
    """The mesh: with tiny faces merged, the surfaces first and their nodes put back on the CAD (MESH-9); with cusps
    at split lines, the curves first and each split line aligned with its other edge, then the surfaces and the
    cusps closed (CUSP-1); then the volume. Returns the cusps closed. A mesh the cusps break is made again as drawn
    (each cusp says why), never a failed build."""
    tiny = _tiny(merges)
    if any(not c.get("left") for c in cusps or []):
        try:
            done = _cusped(gmsh, merges, cusps)
            _volume(gmsh, volume_factor, folder=folder, spots=spots)
            return _still_closed(gmsh, done)
        except SPOT.Stopped as stop:
            if stop.touch:          # (two parts that touch: no cusp's doing, and drawing them open changes nothing)
                raise
            _open_cusps(gmsh, cusps, stop)
        except Exception as exc:      # noqa: BLE001 - the cusps as drawn, said; the part is meshed without them
            _open_cusps(gmsh, cusps, exc)
    if tiny:
        gmsh.model.mesh.generate(2)
        _settle(gmsh, merges)
    _volume(gmsh, volume_factor, notes, (lambda: _settle(gmsh, merges)) if tiny else None, folder, spots)
    return []


def _still_closed(gmsh, done: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The cusps still closed: one beside a place meshed again since is as the CAD draws it (surface_cross._with_lent)."""
    from meshpipeline.engineer.surface_cross import lent
    on = {c for k, of in (lent(gmsh) if done else {}).items() for c in {k} | of}
    for c in done:
        if int(c["split"]) not in on:
            c["left"] = "a place beside it was meshed again, so it is as drawn"
    return [c for c in done if int(c["split"]) in on]


def _tiny(merges: Any) -> bool:
    return bool(merges and (merges.get("faces") or merges.get("chains")))


def _cusped(gmsh, merges: dict[str, Any], cusps: Any) -> list[dict[str, Any]]:
    """The surface with its cusps meshed through (CUSP-1); the cusps closed."""
    from meshpipeline.engines.gmsh import fea_cusp as CUSP

    gmsh.model.mesh.generate(1)
    CUSP.align(gmsh, cusps)
    gmsh.model.mesh.generate(2)
    if _tiny(merges):
        _settle(gmsh, merges)
    return CUSP.close(gmsh, cusps)


def _open_cusps(gmsh, cusps: Any, exc: Exception) -> None:
    for c in cusps:
        c["left"] = f"meshing through it failed ({str(exc)[:120]}), so the part was meshed as drawn"
    gmsh.model.mesh.clear()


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
                                                  "an element set); contact and ties are written for tetrahedra only"}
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
        words.append("the route meshes to its own floor and takes no shape target: " + (
            "set_optimise (netgen, mend) or a local size" if solid else "a local size") + " at the bad spots lifts the worst shape")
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


def _worst_tet10(gmsh, known: dict[int, float] | None = None) -> float | None:
    """The worst minSICN over the quadratic elements: 10-node tetrahedra and 20- or 27-node hexahedra (a split mesh at
    order 2), None when there are none. `known`: the kinds whose worst was just read (curved.unfold), not read again."""
    worst = None
    for kind in (11, 17, 12):
        tags, _n = gmsh.model.mesh.getElementsByType(kind)
        if len(tags):
            w = known[kind] if known and kind in known else \
                float(gmsh.model.mesh.getElementQualities(tags, "minSICN").min())
            worst = w if worst is None else min(worst, w)
    return worst


def _prepared(gmsh, job: dict[str, Any], controls: list[dict[str, Any]], scene: dict[str, Any],
              into: dict[str, Any]) -> tuple[Any, ...]:
    """The part read and every command set up as gmsh's own controls, nothing meshed yet (the build and the count
    probe start from the same setup): (loaded, sizer, field, order, mesher, merges, structured, cusps)."""
    from meshpipeline.engineer import gmsh_facts as GF
    from meshpipeline.engineer.gmsh_sizes import Sizer, set_background

    loaded = GF.load(gmsh, job["cad"], float(job.get("unit_to_mm") or 1.0), job.get("reading"),
                     kept=Path(job["scene"]).parent)
    into["notes"] += load_notes(loaded)
    if job.get("mend") is False:
        gmsh.model.setAttribute(NO_MEND, ["1"])
    if job.get("loose"):
        gmsh.model.setAttribute(LOOSE, ["1"])
    if job.get("each_part"):
        from meshpipeline.engineer.gmsh_prep import mark_each
        mark_each(gmsh)
    from meshpipeline.engineer import touching as TOUCH
    met = TOUCH.share(gmsh)
    if met:
        into["notes"].append(met["words"])
    new = job.get("resurface")
    sizer = Sizer(gmsh, scene)
    # (the sizes Opus gave a spot before the whole surface was made anew are sizes of that surface too)
    sizer_controls = controls + [{"id": c.get("id"), "op": "size", "where": c["faces"], "size_mm": c["size_mm"]}
                                 for c in SPOT.of(controls) if new and c.get("how") == "remesh" and c.get("size_mm")]
    field = sizer.run(sizer_controls)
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
    # curved (second order) elements: the elastic + optimisation pass that untangles midside nodes moved
    # onto the CAD
    gmsh.option.setNumber("Mesh.HighOrderOptimize", HIGH_ORDER_OPTIMIZE)
    # quadratic hexahedra, prisms and pyramids as the solvers take them (20, 15 and 13 nodes, no face or
    # centre nodes); a quadratic tetrahedron has 10 nodes either way
    gmsh.option.setNumber("Mesh.SecondOrderIncomplete", 1)
    order = _elements(gmsh, controls, into["applied"])
    mesher = _volume_mesher(gmsh, controls, into["applied"]) or unset
    if job.get("volume_mesher") in VOLUME_MESHERS:
        # (the build made again after HXT failed: GmshFea._delaunay_again, which says so)
        mesher = str(job["volume_mesher"])
        gmsh.option.setNumber("Mesh.Algorithm3D", VOLUME_MESHERS[mesher])
    _machine_threads(gmsh, mesher, job)
    if job.get("one_thread"):
        # (GmshFea._one_thread_again)
        gmsh.option.setNumber("Mesh.MaxNumThreads2D", 1)
    _compounds(gmsh, controls, into)
    if job.get("surface_steps"):
        # THE SURFACE WATCHDOG'S STEPS (engineer/surface_watch): only the surfaces that kept the mesher quiet
        from meshpipeline.engineer import surface_watch as SW
        into.setdefault("notes", []).extend(SW.apply(gmsh, job["surface_steps"]))
    if not loaded.get("surface") and sizer.by_name_on_curves():
        from meshpipeline.engines.gmsh import circle_minimum as CM
        CM.give_way(gmsh, sizer.by_name_on_curves())
    # (no element estimate - Areen, 21 Dec: MESH-24 sizes every short edge and narrow face, no budget)
    merges = _small_features(gmsh, controls, sizer, field, into["applied"], estimate=None, volume_mm3=0.0)
    structured = _structured(gmsh, controls, into["applied"])
    cusps = _cusps(gmsh, loaded, merges)
    if job.get("volume_mesher"):
        for c in cusps:
            c["left"] = "the volume could not be filled with it closed, so the part was meshed as drawn"
    if job.get("kernel_triangles") or new and not loaded.get("surface"):
        _from_kernel(gmsh, sizer, field, controls, into, new, Path(job["out"]), each_part=bool(new or job.get("each_part")))
        loaded["surface"] = True                      # (read again, not cleared, by a second try: _build)
        return loaded, sizer, None, order, mesher, {}, [], []
    if job.get("remesh_triangles") or new:
        _remeshed(gmsh, job, sizer, field, controls, into)
        return loaded, sizer, None, order, mesher, {}, [], []
    return loaded, sizer, field, order, mesher, merges, structured, cusps


#: said when the surface gmsh made of the triangles does not hold their volume
OFF_TRIANGLES = "the surface made from the triangles does not hold their volume"
#: ... to this share: sizes too coarse for a narrow round part cut its corners off
TRIANGLES_SHARE = 0.02


def _held(gmsh, notes: list[str] | None, loose: bool) -> None:
    """The surface mesh of a part read from triangles held against the triangles (gmsh_facts.HOLDS). Off by more than
    TRIANGLES_SHARE, the build is made again on a surface remeshed straight from them (_triangles_again); `loose`: that
    failed too, so it is meshed as it is and said."""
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
        notes.append(f"this mesh holds {100 * off:+.1f}% against the volume your triangles hold: its sizes are too "
                     "coarse for the part's narrow round places; finer sizes there bring it closer")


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
    """The faces remeshed straight from the triangles (engineer/surface_remesh), at the sizes asked; the volume then
    grows from them."""
    from meshpipeline.engineer import surface_remesh as REMESH

    size, new = float(gmsh.option.getNumber("Mesh.MeshSizeMax")), job.get("resurface") or {}
    try:
        got = REMESH.replace(gmsh, size, folder=Path(job["out"]), places=new.get("places") or job.get("places"),
                             raw=bool(job.get("raw_triangles")) or new.get("surface") == "as_drawn", drawn=_drawn(job),
                             wrap=bool(job.get("wrap_triangles")) or new.get("surface") == "wrapped",
                             off=new.get("distance_mm"), fold=new.get("fold_deg"), only=bool(new),
                             kept_in=Path(new["folder"]) if new.get("folder") else None,
                             **_asked_at(gmsh, sizer, field, controls, size))
    except ValueError as exc:
        raise _no_surface(NO_REMESH, exc, new) from exc
    _grown_from(gmsh, controls, size)
    into["notes"].append(("asked by the engineer: " if new else
                          "gmsh could not mesh the smooth faces it makes out of this part's triangles, so ") + got["words"])


def _no_surface(what: str, exc: Exception, asked: dict[str, Any] | None) -> Exception:
    """No surface came of the triangles. When Opus `asked` for one, it is its fix that did not work: taken off again, and
    the next one goes on from the surface before it (engineer/spot)."""
    if not asked:
        return RuntimeError(f"{what}: {exc}")
    return SPOT.Stopped(f"this fix did not work ({what}: {exc}); the surface is as it was before it", [], [], [], kind="fix")


def _from_kernel(gmsh, sizer: Any, field: int | None, controls: list[dict[str, Any]], into: dict[str, Any],
                 new: dict[str, Any] | None, folder: Path, *, each_part: bool) -> None:
    """The CAD's faces replaced by the CAD kernel's triangles, meshed again (engineer/kernel_surface)."""
    from meshpipeline.engineer import kernel_surface as KERNEL
    from meshpipeline.engineer.gmsh_prep import mark_each

    size = min(float(sizer._owner_base()), float(gmsh.option.getNumber("Mesh.MeshSizeMax")))
    new = new or {}
    asked = [float(c["size_mm"]) for c in controls if isinstance(c.get("size_mm"), int | float)]
    try:
        got = KERNEL.replace(gmsh, size, finest=min([size, *asked]), way=str(new.get("surface") or ""),
                             off=new.get("distance_mm"), fold=new.get("fold_deg"), folder=folder,
                             kept_in=Path(new["folder"]) if new.get("folder") else None, places=new.get("places"),
                             **_asked_at(gmsh, sizer, field, controls, size))
    except ValueError as exc:
        raise _no_surface("no sound surface came of the CAD kernel's triangles", exc, new) from exc
    if each_part:
        mark_each(gmsh)                               # (the model is a new one)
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
    return notes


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

    out = Path(job["out"])
    controls = list(job.get("controls") or [])
    scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
    result: dict[str, Any] = {"ok": False, "engine": "gmsh", "applied": [], "notes": [], "error": ""}
    script = GS.of(controls)
    factor = 1.0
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

        loaded, sizer, field, order, mesher, merges, structured, cusps = setup(result)
        if job.get("spots") and script is None:       # (Opus's own script may make the solid)
            SPOT.solid(gmsh)
        result["tool"] = tool_of(gmsh)
        cusp_rows = list(cusps)
        whole_f, volume_f = _landing(gmsh)

        def fresh_mesh(tried: bool) -> tuple[Any, ...]:
            # A PART READ FROM TRIANGLES (17 Dec): its faces stand on the triangles read, and clearing the mesh wipes
            # them (gmsh then looped for ever on a solid read from a volume .msh): every try after the first reads
            # the part again, with the same commands (their rows already said once)
            if not loaded.get("surface"):
                gmsh.model.mesh.clear()
                return loaded, sizer, field, order, mesher, merges, structured, cusps
            if not tried:
                return loaded, sizer, field, order, mesher, merges, structured, cusps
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
        cusps_done: list[dict[str, Any]] = []
        tried = False
        mesh_s = 0.0
        base_factor = (SPOT.read(Path(job["spot_base"])) or {}).get("size_factor") if job.get("spot_base") else None
        if base_factor:
            factor = float(base_factor)         # (the kept surface's own scale)
        elif target and volume:
            # (its rule reads the count from faces at the size asked, whatever they are meshed at afterwards)
            factor, aims = _aim(gmsh, target, volume, max(whole_f, 1.0), fresh_mesh)
            tried = tried or bool(aims)
            result["count_aim"] = aims
        for _i in range(COUNT_BUILDS if target and not SPOT.of(controls) else 1):
            gmsh.option.setNumber("Mesh.MeshSizeFactor", factor * whole_f)
            loaded, sizer, field, order, mesher, merges, structured, cusps = fresh_mesh(tried)
            tried = True
            t_mesh = time.monotonic()
            fixed = functools.partial(_spot_fixed, gmsh, job, controls, merges, cusps, result)
            cusps_done = (_scripted(gmsh, script, job, result) if script is not None else
                          _generate(gmsh, merges, cusps, volume_f, result["notes"], out, tets=fixed)
                          if SPOT.of(controls) else
                          _generate(gmsh, merges, cusps, volume_f, result["notes"], out, bool(job.get("spots"))))
            mesh_s = time.monotonic() - t_mesh
            n = sum(len(t) for t in gmsh.model.mesh.getElements(3)[1])
            tries.append((factor, n))
            if not target or n == 0 or COUNT_BAND[0] <= n / target <= COUNT_BAND[1] or _i == COUNT_BUILDS - 1:
                break
            was = factor
            factor *= (n / target) ** (1.0 / 3.0)
            result["notes"].append(f"the build landed {n:,} elements, far from the {target:,} asked, so it was built once more with every size x "
                                   f"{factor:.3g} (was x {was:.3g})")
        if target and tries:
            # (the mesh made last is the one kept: making an earlier one again would be another whole build)
            best_f, best_n = tries[-1]
            c = next(c for c in reversed(controls) if c.get("op") == "count_target")
            result["applied"].append({"id": c.get("id"), "op": "count_target", "done": True,
                                      "note": f"every size scaled by {best_f:.3g} to reach {best_n:,} elements "
                                              f"(asked {target:,}; the scale set from a surface mesh, "
                                              + (f"{len(tries)} builds: the first was far off" if len(tries) > 1
                                                 else "one build") + "; counts are never exact)"})
            result["size_factor"] = round(best_f, 4)
        # NO SHAPE PASS UNASKED (the audit, 16 Dec): the worst linear shape is said; a pass is the engineer's
        worst = _worst_tet4(gmsh)
        if worst is not None:
            result["worst_linear_shape"] = round(worst, 4)
            if worst < SLIVER_FLOOR:
                result["notes"].append(f"worst element shape {worst:.3g} before any shape pass (set_optimise "
                                       "netgen can lift it, moving nodes off the sizes asked)")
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
            SECOND.make(gmsh)
            worst = _worst_tet10(gmsh)
            if worst is not None and worst <= 0.0:
                # curving onto the CAD folded some elements even after the untangling pass: THOSE ones are kept straight
                # (engineer/curved; mesh hunt, 22 Dec: one folded element straightened the whole mesh, and round parts
                # lost 3 to 10% of their volume)
                from meshpipeline.engineer import curved as CURVED
                got = CURVED.unfold(gmsh)
                if got and not got["left"]:
                    worst = _worst_tet10(gmsh, got["worst"])
                    result["notes"].append(f"curving the quadratic elements onto the CAD folded {got['folded']:,} of "
                                           f"them, so {got['straight']:,} of {got['of']:,} midside nodes were kept "
                                           "straight there; every other element follows the CAD" + (
                                               f" ({got['whole']} thin round part{'s' if got['whole'] != 1 else ''} "
                                               "kept straight throughout: half-curved, the wall would be too thick)"
                                               if got["whole"] else ""))
            if worst is not None and worst <= 0.0:
                # still folded: the midside nodes all stay straight (a valid quadratic mesh, less true to the curved
                # faces), said so
                gmsh.model.mesh.setOrder(1)
                gmsh.option.setNumber("Mesh.SecondOrderLinear", 1)
                SECOND.make(gmsh)
                result["notes"].append("curving the quadratic elements onto the CAD folded some of them, so their "
                                       "midside nodes were kept straight")
            elif worst is not None and worst < SLIVER_FLOOR:
                lin = _worst_linear(gmsh)
                result["notes"].append(f"curving the quadratic elements onto the CAD left the worst shape at "
                                       f"{worst:.3g} (under the {SLIVER_FLOOR:g} floor); look_bad_elements shows "
                                       "where. Straight midside nodes (optimise straight_midsides) would keep each "
                                       "element's linear shape" + (f" ({lin:.3g} at worst)" if lin is not None
                                                                   else ""))
        if merges:
            from meshpipeline.engines.gmsh import fea_tiny as TINY

            if order >= 2:
                TINY.curve_midsides(gmsh, merges)
            TINY.fold_in(gmsh, merges)
        if cusp_rows:
            from meshpipeline.engines.gmsh import fea_cusp as CUSP

            if cusps_done and order >= 2 and not gmsh.option.getNumber("Mesh.SecondOrderLinear"):
                CUSP.curve_midsides(gmsh, cusps_done)
            rec = CUSP.record(cusp_rows, cusps_done)
            result["cusps"] = rec
            said = CUSP.words(rec)
            if said:
                result["notes"].append(said)
        _structured_built(gmsh, structured, result["applied"])
        if job.get("remesh_triangles") or job.get("kernel_triangles") or job.get("resurface"):
            from meshpipeline.engineer import surface_remesh as REMESH
            said = REMESH.drop_loose(gmsh)
            if said:
                result["notes"].append(said)
        each: dict[str, Any] = {}
        facts, arrays = GF.mesh_facts(gmsh, each=each)
        facts["order"] = order
        from meshpipeline.engineer import asked_places as AP
        from meshpipeline.engineer.mesh_facts import MeshFacts
        from meshpipeline.engineer.size_rows import solid_rows
        scale = float(result.get("size_factor") or 1.0)
        facts["finer"] = AP.finer(controls, scene, float(sizer.growth) - 1.0, scale=scale, needed=[
            {"faces": [r["face"]], "size_mm": r["size_mm"], "why": "its curves and thin walls (automatic refinement)",
             "not_on": [f"E{e}" for e in sizer.on_edges]}
            for r in getattr(sizer, "auto_rows", None) or []])
        solid_rows(controls, result["applied"], MeshFacts(facts, arrays), scale=scale, why_off=_off_why(gmsh))
        walls = GF.through_wall(scene, facts.get("faces") or {})
        if walls:
            facts["through_wall"] = walls
        _joints(gmsh, controls, facts, result)
        _limits(controls, facts, result["applied"])
        _rest_rowed(controls, result["applied"])
        result["elements"] = int(facts["elements"])
        # THE SPEED TABLE'S SAMPLE (engineer/mesher_speed): the mesher, the threads it ran on and the seconds of the
        # mesh that was kept (surfaces and volume, gmsh's optimiser included), beside its count
        filler = int(gmsh.option.getNumber("Mesh.Algorithm3D"))         # (a fix at a spot may have changed it)
        result["speed"] = {"mesher": next((k for k, v in VOLUME_MESHERS.items() if v == filler),
                                          mesher or DEFAULT_VOLUME_MESHER),
                           "threads": int(gmsh.option.getNumber("General.NumThreads")),
                           "mesh_seconds": round(mesh_s, 2), "elements": int(facts["elements"])}
        if facts["elements"] == 0:
            raise RuntimeError("gmsh made no volume elements")
        gmsh.option.setNumber("Mesh.Binary", 1)      # written and read several times faster than text
        gmsh.write(str(out / "mesh.msh"))
        GF.keep_arrays(out / "mesh_facts.npz", arrays)
        if each:
            GF.keep_each(out, each.pop("tags"), each)
        write_json(out / "mesh_facts.json", facts)
        result.update(ok=True, mesh_path=str(out / "mesh.msh"), facts_path=str(out / "mesh_facts.json"),
                      arrays_path=str(out / "mesh_facts.npz"))
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        from meshpipeline.engineer.gmsh_prep import from_triangles
        result["error"] = f"{type(exc).__name__}: {exc}"
        stop = None
        if job.get("spots") and script is None and result.get("applied") is not None:
            stop = exc if isinstance(exc, SPOT.Stopped) else SPOT.failed(gmsh, exc)
            if stop.faces and stop.kind != "fix" and not (out / SPOT.SURFACE).exists():
                SPOT.keep(gmsh, out)
            by = {n: k for k, n in SPOT.FILLERS.items()}.get(int(gmsh.option.getNumber("Mesh.Algorithm3D")), "")
            SPOT.say(out, stop, scene, size_factor=factor, cusps=result.pop("cusps_closed", []),
                     **({"filled_with": by} if by and stop.kind == "volume" else {}),
                     **({"read_from_triangles": True} if from_triangles(gmsh) else {}))
            result["error"] = f"stopped at one spot: {stop}"
        # WHERE it failed, when the surface said it (engineer/surface_cross): the faces and the place, for the next plan
        if stop is None:
            result["error"] += "".join(f". {n[0].upper()}{n[1:]}" for n in result["notes"] if "still crosses itself" in n)
    finally:
        result["seconds"] = round(time.monotonic() - t0, 2)
        write_json(out / "result.json", result)
        gmsh.finalize()


def _surface(gmsh, factor: float) -> dict[str, Any]:
    """The surface mesh at every size x `factor` (the volume untouched): its triangles and quadrilaterals and their
    area, mm^2."""
    gmsh.option.setNumber("Mesh.MeshSizeFactor", factor)
    t0 = time.monotonic()
    gmsh.model.mesh.generate(2)
    return {**_surface_now(gmsh), "seconds": round(time.monotonic() - t0, 2)}


def _aim(gmsh, target: int, volume: float, whole_f: float,
         fresh_mesh: Callable[[bool], Any]) -> tuple[float, list[dict[str, Any]]]:
    """THE SIZE FACTOR FOR A COUNT TARGET, from surface meshes only: (factor, the surface meshes made). Up to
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
    except Exception as exc:  # noqa: BLE001 - the factor so far; the build's count says the rest
        print(f"count aim stopped: {exc}", file=sys.stderr)
    return f, points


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
#: the fine tessellation's largest distance from the CAD as a share of the part's diagonal, and its points round a circle
FINE_SAG, FINE_POINTS_PER_CIRCLE = 1.0 / 100_000.0, 90


def _fine(job: dict[str, Any]) -> None:
    """The part's fine tessellation (cad_fine.npz: nodes mm, triangles), for the gap to the CAD and the red CAD line on
    a cut: the CAD kernel's own triangles, held to FINE_SAG of the part and FINE_POINTS_PER_CIRCLE round a curve. (The
    part was meshed for this once: a size-graded mesh has no bound on its cost where tiny curved faces sit on a big
    part - 25 minutes for a bolted joint whose own mesh took five.) A face the kernel cannot tessellate: none is written,
    and the caller's light tessellation stands in and says so."""
    import gmsh
    import numpy as np
    from OCP.BRep import BRep_Builder, BRep_Tool
    from OCP.BRepMesh import BRepMesh_IncrementalMesh
    from OCP.BRepTools import BRepTools
    from OCP.TopAbs import TopAbs_FACE
    from OCP.TopExp import TopExp_Explorer
    from OCP.TopLoc import TopLoc_Location
    from OCP.TopoDS import TopoDS, TopoDS_Shape

    from meshpipeline.engineer import gmsh_facts as GF

    out = Path(job["out"])
    brep = out / "cad_fine.brep"
    gmsh.initialize(["-noenv"])
    gmsh.option.setNumber("General.Terminal", 1)
    try:
        GF.load(gmsh, job["cad"], float(job.get("unit_to_mm") or 1.0), job.get("reading"))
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
    BRepMesh_IncrementalMesh(shape, diag * FINE_SAG, False, 2.0 * np.pi / FINE_POINTS_PER_CIRCLE, True)
    X: list[Any] = []
    T: list[Any] = []
    at = 0
    faces = TopExp_Explorer(shape, TopAbs_FACE)
    while faces.More():
        where = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(TopoDS.Face_s(faces.Current()), where)
        faces.Next()
        if tri is None or not tri.NbTriangles():
            print("fine tessellation: a face the CAD kernel could not tessellate", flush=True)
            return
        move = where.Transformation()
        pts = [tri.Node(n).Transformed(move) for n in range(1, tri.NbNodes() + 1)]
        X.append(np.array([(p.X(), p.Y(), p.Z()) for p in pts]))
        T.append(np.array([tri.Triangle(n).Get() for n in range(1, tri.NbTriangles() + 1)], dtype=np.int64) - 1 + at)
        at += len(pts)
    if X:
        np.savez_compressed(out / "cad_fine.npz", X=np.concatenate(X), T=np.concatenate(T))


def main(argv: list[str]) -> int:
    verb, job_path = argv[1], argv[2]
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    Path(job["out"]).mkdir(parents=True, exist_ok=True)
    if verb == "scene":
        _scene(job)
    elif verb == "build":
        _build(job)
    elif verb == "fine":
        _fine(job)
    else:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
