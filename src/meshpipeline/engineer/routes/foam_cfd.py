# Responsibility: The engineer's CFD routes on the OpenFOAM meshers a user names (snappyHexMesh, cfMesh), round a body and through a part: each build's case written by that mesher's own configure step from the engineer's commands, run by its own runner where the CFD mesher runs, then measured the same way as the hex core's.
# Owns: the command-to-strategy mapping for snappyHexMesh and cfMesh, the child program (`python -m meshpipeline.engineer.routes.foam_cfd measure|scene <job.json>`) and the parent's build.
# Boundaries: no sizing rule of its own - what the engineer did not command is the mesher's own sizing from the part (snappy_runner.configure_mesh, cfmesh_runner.configure_mesh). A command the mesher has no setting for comes back as not done, in plain words, so the engineer can say so or ask for another engine.
# Collaborates with: engines/cfd_engineer.py (picks this route for a typed engine), engineer/routes/hexcore.py (staging, measures), engineer/routes/hexcore_internal.py and engines/bodyfit/internal.py (the fluid found once through a part, its openings' facts), engines/snappy/snappy_runner.py, engines/cfmesh/cfmesh_runner.py, engines/dispatch.run_engine_local, engines/far_field.py.
from __future__ import annotations

import json
import shutil
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from meshpipeline.contracts import fix_spot as FX
from meshpipeline.contracts import stop_places as PLACES
from meshpipeline.engineer import fluid_skin as SKIN
from meshpipeline.engineer import foam_spot
from meshpipeline.engineer import mesh_as as MA
from meshpipeline.engineer.routes import cfd_route
from meshpipeline.engineer.routes import stands as ST
from meshpipeline.engineer.routes.base import STALL_S, BuildResult, write_json
from meshpipeline.engineer.routes.gmsh_cfd import GmshCfd
from meshpipeline.engineer.surface_fix import CFMESH
from meshpipeline.engines.count_aim import CLASH

MODULE = "meshpipeline.engineer.routes.foam_cfd"
#: the staged surface every OpenFOAM mesher reads (metres; agents/builder/attempt._stage_surface, bodyfit staging)
SURFACE = "input.stl"
#: Opus's fix at the spot a build failed at (engineer/spot, engineer/foam_spot)
FIX = "fix_spot"


def _rows(applied: list[dict[str, Any]], c: dict[str, Any], done: bool, note: str) -> None:
    applied.append({"id": c.get("id"), "op": c.get("op"), "done": bool(done), "note": note})


def _mm(m: float) -> str:
    return f"{m * 1e3:.4g} mm"


def _region_feature(r: dict[str, Any], cell_m: float, name: str) -> dict[str, Any] | None:
    """A region in the air (the engineer's mm, the staged frame) as cfMesh's objectRefinement (metres)."""
    from meshpipeline.engineer.routes.hexcore import _region_m
    got = _region_m(r)
    if got is None:
        return None
    if "box" in got:
        b = got["box"]
        lo, hi = [min(b[i], b[i + 3]) for i in range(3)], [max(b[i], b[i + 3]) for i in range(3)]
        return {"name": name, "type": "box", "cellSize": cell_m, "centre": [(lo[i] + hi[i]) / 2 for i in range(3)],
                "lengthX": hi[0] - lo[0], "lengthY": hi[1] - lo[1], "lengthZ": hi[2] - lo[2]}
    if "sphere" in got:
        s = got["sphere"]
        return {"name": name, "type": "sphere", "cellSize": cell_m, "centre": s[:3], "radius": s[3]}
    if "cylinder" in got:
        c = got["cylinder"]
        return {"name": name, "type": "cone", "cellSize": cell_m, "p0": c[:3], "p1": c[3:6], "radius0": c[6],
                "radius1": c[6]}
    if "cone" in got:
        c = got["cone"]
        return {"name": name, "type": "cone", "cellSize": cell_m, "p0": c[:3], "p1": c[3:6], "radius0": c[6],
                "radius1": c[7] if len(c) > 7 else 0.0}
    return None


def _whole_wall(where: Any, scene: dict[str, Any]) -> bool:
    from meshpipeline.engineer.routes.hexcore import _wall_place
    return _wall_place(list(where or ["all"]), scene) == "wall"


def _places(c: dict[str, Any], scene: dict[str, Any], applied: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The faces, edges and regions a size command names, as snappyHexMesh is given them (engines/snappy/sized_places), and
    its row: what this part has none of is said there."""
    from meshpipeline.engineer.routes.hexcore import _region_m
    size, regions, names = float(c["size_mm"]) * 1e-3, [], []
    shut: list[str] = []
    faces_of = {str(p["id"]): [str(f) for f in p.get("faces") or []] for p in scene.get("parts") or []}
    for w in c.get("where") or []:
        if isinstance(w, dict):
            got = _region_m(w)
            regions += [got] if got else []
            shut += [] if got else ["a region that could not be read (a box, sphere, cylinder, cone or point with a radius)"]
        else:
            names += faces_of.get(str(w)) or [str(w)]
    faces, edges = ([n for n in dict.fromkeys(names) if n in {str(x["id"]) for x in scene.get(kind) or []}] for kind in ("faces", "edges"))
    shut += [n for n in names if n not in faces and n not in edges]
    said = [f"{what} {', '.join(on[:4])}{f' and {len(on) - 4} more' if len(on) > 4 else ''}" for what, on in (("on", faces), ("along", edges)) if on]
    said += [f"in the {next(iter(r))}" for r in regions]
    left = f"not on this part: {', '.join(shut)}" if shut else ""
    _rows(applied, c, bool(said), "; ".join(x for x in (
        f"cells of {_mm(size)} {', '.join(said)}" if said else "not applied", left) if x))
    named: list[dict[str, Any]] = [{"faces": faces, "edges": edges}] if faces or edges else []
    return [{"id": c.get("id"), "size_m": size, **p} for p in [*named, *({"region": r} for r in regions)]]


def _flow_of(controls: list[dict[str, Any]], ff: dict[str, Any]) -> str:
    """The flow's direction: the engineer's last flow command, else the run's own."""
    return next((str(c["direction"]) for c in reversed(controls) if c.get("op") == "flow" and c.get("direction")),
                "") or str(ff.get("flow_axis") or "")


def _air_of(controls: list[dict[str, Any]]) -> dict[str, Any]:
    """The mesher's own settings for the cells in the air, where the far field's command sets them ({}: its own rules): behind
    the body, and the largest, far out."""
    from meshpipeline.engines.cfmesh.cfmesh_runner import FAR  # (snappy_runner.FAR_SET is the same name)

    def asked(key: str) -> float:
        return next((float(c[key]) * 1e-3 for c in reversed(controls) if c.get("op") == "domain" and c.get(key)), 0.0)
    wake, far = asked("wake_cell_mm"), asked("far_cell_mm")
    return {**({"wake": {"cell_m": wake}} if wake else {}), **({FAR: far} if far else {})}


def far_box(analysis: dict[str, Any], controls: list[dict[str, Any]], ff: dict[str, Any],
            applied: list[dict[str, Any]], notes: list[str], *, floor: bool = False, up: str | None = None,
            ) -> tuple[list[float], list[float]]:
    """The far-field box, by the platform's one far-field rule (engines/far_field), on the commanded flow axis and
    margins - else the run's declared flow axis and the rule's own margins, said. `floor`: the body stands on a ground.
    `up`: which way is up in the file."""
    from meshpipeline.engines import far_field as FF
    bmin, bmax = list(analysis["bbox_min"]), list(analysis["bbox_max"])
    flow = _flow_of(controls, ff)
    for c in controls:
        if c.get("op") == "flow":
            _rows(applied, c, True, f"the far-field box is laid along {flow}")
    ref_m, flat, ruler_words = FF.chosen_ruler(bmin, bmax, flow or None, ff)
    ruler = FF.ruler_of(bmin, bmax, flow or None, ref_m)
    dom = next((c for c in reversed(controls) if c.get("op") == "domain"), None)
    ext: dict[str, float] = {}
    if dom is not None:
        lengths = str(dom.get("unit") or "mm") == "lengths"
        for k, key in (("upstream", "upstream"), ("downstream", "downstream"), ("sides", "lateral"),
                       ("top", "vertical"), ("bottom", "vertical")):
            if dom.get(k) is not None and key not in ext:
                ext[key] = float(dom[k]) if lengths else float(dom[k]) * 1e-3 / max(ruler, 1e-12)
        wake = dom.get("wake_cell_mm")
        said = []
        if ext:
            said.append("the far-field box: " + ", ".join(f"{k} {v:.3g} body lengths" for k, v in ext.items()) + f" ({ruler_words})")
        if dom.get("far_cell_mm"):
            said.append(f"cells of {float(dom['far_cell_mm']):g} mm far out, the largest in the box")
        if wake:
            said.append(f"the box behind the body asked at {float(wake):.4g} mm (it is refined in halves of the background cell: "
                        "its finest cells are the first at or under that)")
        _rows(applied, dom, bool(said), "; ".join(said) or "no side of the box and no cell size in it was given")
    margins = FF.margins_from(None, ext or None, own=FF.own_margins(
        bmin, bmax, flow or None, ref_m, flat=flat, up_axis=up or ff.get("up_axis"), floor=floor))
    if not ext:
        notes.append("far field: the platform's own margins in body lengths (" + ", ".join(
            f"{k} {v:g}" for k, v in margins.items() if isinstance(v, (int, float))) + f"; {ruler_words})")
    dmin, dmax = FF.far_field_box(bmin, bmax, margins, flow_axis=flow or None, reference_length_m=ref_m,
                                  up_axis=up or ff.get("up_axis"))
    return list(dmin), list(dmax)


#: a size on the whole body, in its row
BODY_WORDS = ("cells of {} on the body, its edges too; they double step by step away from it (the largest is the far field's own "
              "size, far_cell_mm; the built size is measured)")
#: a base size inside a part, in its row: the cells of the fluid, on every mesher
EVEN_WORDS = ("cells of {} through the part, in the middle as on the wall; finer only where an opening or a size set in a place "
              "needs it (the built size is measured)")
#: how far the wall cell written may be from the one asked: the box takes a whole number of background cells
WALL_ROUNDING = 0.1
#: what a place's row says after the size asked, where another was written
WRITTEN = "; written "


def _finer(row: dict[str, Any], got: dict[str, Any]) -> None:
    """The size's row says where the wall is finer than the size, how fine and why (engines/thin_body)."""
    more = got.get("finer_than_asked") or {}
    if more and more["told"] not in str(row.get("note")):
        row["note"], row["finer"] = f"{row.get('note')}. {more['told']}", more["sizes"]


class FoamCfd(GmshCfd):
    """CFD on one of the platform's OpenFOAM meshers, built for the engineer: `base` is the run's staged workspace (its
    metre surface, its patch contract, its flow facts); each build is a copy of it with the engineer's commands as the
    mesher's strategy."""

    name = ""
    purpose = "cfd"
    module = MODULE
    #: what the mesher makes, for the engineer and the user
    makes = ""
    #: what can be done at the spot a build stopped at (engineer/session.fix_spot): each mesher its own; none here
    fixer: Any = None
    #: Opus's fixes for the build being made
    _fixes: list[dict[str, Any]] = []
    #: the run the build being made is one of: what its earlier builds measured (engines/snappy/count_case.earlier)
    _run_dir: Path | None = None

    def __init__(self, cad_path: str | Path, unit_to_mm: float = 1.0, threads: int = 2, *, base: str | Path = "",
                 state: Any = None, job_id: str = ""):
        from meshpipeline.engineer.routes.hexcore import plan_state
        super().__init__(cad_path, unit_to_mm, threads)
        self.base = str(base or "")
        self.state = plan_state(state)
        self.job_id = str(job_id or "")
        self.geometry = None
        try:
            from meshpipeline.pipeline.geometry_state import materialized
            self.geometry = materialized(state or {}) if isinstance(state, dict) else None
        except Exception:      # noqa: BLE001 - no execution geometry (the lab): the staged metres stand
            self.geometry = None

    # ------------------------------------------------------------------ what each mesher sets (subclasses)
    def strategy(self, controls: list[dict[str, Any]], scene: dict[str, Any], analysis: dict[str, Any],
                 applied: list[dict[str, Any]], notes: list[str]) -> dict[str, Any]:
        raise NotImplementedError

    def defaults(self, scene) -> dict[str, Any]:
        # the mesher's own numbers and what it adds by itself, from the runner that uses them (never copied here)
        from meshpipeline.engines.runtime import get_engine
        return {"far_field": "the platform's far-field margins in body lengths along the flow",
                **get_engine(self.name).external_defaults()}

    # ------------------------------------------------------------------ the build
    def _surface(self, case: Path):
        """The case's metre surface as the meshers take it (cad/prepared_surface): the run's own record of how it was
        made metres, else - a case staged in metres by the run, with no execution geometry at hand - in metres."""
        from meshpipeline.cad.prepared_surface import PreparedSurface
        from meshpipeline.cad.staging import staged_surface
        path = case / SURFACE
        if self.geometry is not None:
            return staged_surface(self.geometry, path)
        from meshpipeline.contracts.coordinate_state import from_source_file
        from meshpipeline.contracts.geometry_units import GeometryInterpretation, LengthUnit, ResolutionBasis
        interp = GeometryInterpretation(interpretation_id="staged-metres", owner_id="engineer",
                                        geometry_source_id="staged", unit=LengthUnit("m"), scale_to_metres=1.0,
                                        basis=ResolutionBasis.file_declared, evidence="staged in metres by the run")
        return PreparedSurface(path=path, source_id="staged", interpretation_id="staged-metres",
                               consumed=from_source_file(interp))

    def _stage(self, case: Path, job: dict[str, Any]) -> str:
        """The run's staged inputs into this build's case, with no reading of the user's words left in them (the
        engineer's commands only); '' when staged, else why not."""
        from meshpipeline.engineer.routes.hexcore import NOT_INPUTS, commands_only, flow_round
        base = Path(self.base) if self.base else None
        if base is not None and base.is_dir():
            for f in base.iterdir():
                if f.is_file() and f.name not in NOT_INPUTS and not f.name.endswith(".log"):
                    shutil.copy2(f, case / f.name)
        if not (case / SURFACE).exists():
            # no staged surface (a lab case from the CAD alone): the scene's own triangles, in metres
            import numpy as np

            from meshpipeline.cad.stl_io import write_stl_binary
            a = np.load(Path(job["scene"]).with_suffix(".npz"))
            write_stl_binary(case / SURFACE, a["X"][a["T"]] * 1e-3)
        flow_round(case, self.state)
        commands_only(case, None)
        return ""

    def _configure(self, run_dir: Path, case: Path, job: dict[str, Any], controls: list[dict[str, Any]],
                   applied: list[dict[str, Any]], notes: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        """This build's case written by the mesher's own configure step: (what it wrote, the plan kept beside the
        build). Round a body: the far-field box and the mesher's strategy from the engineer's commands."""
        import meshpipeline.settings.policy as polcfg
        from meshpipeline.cad.analysis import analyze_surface
        from meshpipeline.engines.far_field import flow_axis_of
        from meshpipeline.engines.ground_plane import floor_of, ground_patch_name, into_the_ground
        from meshpipeline.engines.runtime import get_engine
        from meshpipeline.engines.workspace_facts import contract_patches, contract_wall_patch, read_far_field_request
        self._stage(case, job)
        self._scripts(run_dir, case / SURFACE, applied)
        scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
        surface = self._surface(case)
        analysis = analyze_surface(surface)
        ff = read_far_field_request(case) or {}
        patches, up = self.ground(controls, contract_patches(case), ff.get("up_axis") or self.state.get("up_axis"), applied)
        floor, flow = floor_of(up), _flow_of(controls, ff)
        name = ground_patch_name(patches)
        if name and flow and (why := into_the_ground(name, floor, flow_axis_of(flow)[0])):
            return {"success": False, "error": why}, {"engine": self.name}
        dmin, dmax = far_box(analysis, controls, ff, applied, notes, floor=bool(name), up=up)
        flat = self._flat(case, controls, applied, flow)
        if flat is not None:
            surface = self._surface(case)
        strategy = self.strategy(controls, scene, analysis, applied, notes)
        self._surfaces_of(case, job, strategy, applied)
        self._last_rows(controls, applied)
        wall = contract_wall_patch(case) or "wall"
        got = get_engine(self.name).configure_mesh(
            case, geometry_file=SURFACE, strategy=strategy, wall_patch=wall,
            contract_patches=patches if flat is None else [
                *(p for p in patches if str(p.get("type") or "") != "empty"), {"name": "frontAndBack", "type": "empty"}],
            args={"domain_min": dmin, "domain_max": dmax, "up_axis": up,
                  **({} if flat is None else {"dimensionality": "2D", "axis": flat})},
            cell_budget=int(strategy.pop("_cells", 0) or polcfg.CELL_HARD_LIMIT), surface=surface)
        from meshpipeline.engines import far_field as FF
        body = list(analysis["bbox_min"]), list(analysis["bbox_max"])
        if name:                               # (the case's floor lies where the body stands, whatever the box's own margin)
            axis, side = floor
            (dmin if side == "min" else dmax)[axis] = (body[0] if side == "min" else body[1])[axis]
        ruler = FF.chosen_ruler(*body, flow or None, ff)[0]
        return got, {"engine": self.name, "strategy": strategy, "wall": wall, "domain_min": dmin, "domain_max": dmax,
                     "reach_m": FF.box_reach(*body, dmin, dmax, flow_axis=flow or None, up_axis=up, ground=bool(name)),
                     "ruler_m": FF.ruler_of(*body, flow or None, ruler), **({} if flat is None else {"flat": flat})}

    #: round the part, or (_Inside) through it
    flow = "external"

    def _flat(self, case: Path, controls: list[dict[str, Any]], applied: list[dict[str, Any]], flow: str) -> int | None:
        """The axis a 2D flow's section is across (cfMesh's alone: CfMeshCfd); None: a 3D mesh."""
        return None

    def _surfaces_of(self, case: Path, job: dict[str, Any], strategy: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """The faces and edges with a size of their own, written into the case as the surfaces the mesher refines round."""
        from meshpipeline.engines.snappy import sized_places as SP
        if not strategy.get(SP.KEY):
            return
        asked = strategy[SP.KEY]
        strategy[SP.KEY] = SP.write(case, Path(job["scene"]).with_suffix(".npz"), asked)
        kept = {p["id"] for p in strategy[SP.KEY]}
        for r in applied:
            if r.get("op") == "size" and r.get("id") in {p["id"] for p in asked} - kept:
                r["done"], r["note"] = False, "not applied: the part's surface has nothing of the faces or edges named"

    def ground(self, controls: list[dict[str, Any]], patches: list[dict[str, Any]], up: str | None,
               applied: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], str | None]:
        """The run's boundaries and which way is up, with the engineer's ground command over them as the hex core takes one
        (hexcore._with_ground); said as not done on a mesher that lays no ground."""
        from meshpipeline.engineer.routes.hexcore import _with_ground
        from meshpipeline.engines.ground_plane import floor_of, up_word
        from meshpipeline.engines.registry import ENGINE_CATALOG
        for c in (c for c in controls if c.get("op") == "ground"):
            on = bool(c.get("on", True))
            if on and not ENGINE_CATALOG[self.name].supports_ground_plane:
                _rows(applied, c, False, f"{self.makes.split(':')[0]} cannot stand the body on a ground: it is meshed in "
                                         "free air, with the box's floor away from it")
                continue
            got = _with_ground({"intake_patches": patches, "up_axis": up}, c, None)
            patches, up = got["intake_patches"], got["up_axis"]
            _rows(applied, c, True, f"the body stands on the ground: the box's floor lies under it (up is {up_word(floor_of(up))})"
                  if on else "no ground: the body is in free air")
        return patches, up

    def _scripts(self, run_dir: Path, surface: Path, applied: list[dict[str, Any]]) -> None:
        """Opus's scripts at the spots, on the triangles this mesher will read (engineer/surface_fix)."""
        from meshpipeline.engineer import surface_fix as SF
        if any(c.get("how") == "script" for c in self._fixes):
            SF.scripts(run_dir, surface, self._fixes, applied, cores=self.threads, cad=self.cad, to_mm=self.k)
        SF.leave(surface.parent.parent, surface, cad=self.cad, to_mm=self.k)

    def fix(self, run_dir: Path, case: Path, controls: list[dict[str, Any]], got: dict[str, Any],
            applied: list[dict[str, Any]], notes: list[str]) -> None:
        """Opus's fixes at the spots a build before this one failed at, into the case just written. This mesher keeps no
        stage to go on from: they are not made, said."""
        for c in controls:
            if c.get("op") == FIX and c.get("how") in ("go_on", "as_is"):
                _rows(applied, c, True, "nothing changed: the same run made again" if c["how"] == "go_on" else
                      "what checkMesh finds that a solver still runs on is kept in the mesh")
            elif c.get("op") == FIX and c.get("how") != foam_spot.SURFACE_AS_IS and not any(r.get("id") == c.get("id") for r in applied):
                _rows(applied, c, False, f"{self.makes.split(':')[0]} makes its mesh in one go: it has no stage to go on "
                                         "from at one spot")

    def configured_rows(self, got: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """The applied rows brought to what the mesher's configure step wrote (none here: the commands stand)."""

    def count_clash(self, case: Path) -> str:
        """The count asked put on the written case, where the mesher drives to it by itself: '' or why it cannot be."""
        return ""

    def as_meshed(self, case: Path, got: dict[str, Any]) -> dict[str, Any]:
        """The configured case as the mesh machine left it, where it sets the sizes again itself (none here: as written)."""
        return got

    def built_rows(self, ran: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """The applied rows brought to what the mesher built, from its own log (none here)."""

    def _last_rows(self, controls: list[dict[str, Any]], applied: list[dict[str, Any]]) -> None:
        """The rows of the commands this mesher has no setting for (a local rework, the rest): not done, said."""
        for c in controls:
            if c.get("op") == "exports":
                from meshpipeline.engineer.routes.hexcore import LEFT_OUT
                _rows(applied, c, True, LEFT_OUT)
        from meshpipeline.engineer.routes.gmsh_cfd import unused_rows
        unused_rows(controls, applied, self.makes.split(":")[0])

    def try_rework(self, run_dir: Path, c: dict[str, Any], controls: list[dict[str, Any]], *,
                   stall_s: float = STALL_S) -> dict[str, Any] | None:
        from meshpipeline.engineer.routes.hexcore import try_rework
        return try_rework(self, run_dir, c, controls, stall_s=stall_s)

    def in_place(self, run_dir: Path, bid: str) -> dict[str, Any]:
        from meshpipeline.engineer.routes.hexcore import flow_in_place
        return flow_in_place(run_dir / "builds" / bid)

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        if any(c.get("op") == "rework" for c in controls):
            from meshpipeline.engineer.routes.hexcore import rework_build
            self._fixes: list[dict[str, Any]] = []
            return rework_build(self, run_dir, build_id, controls, stall_s=stall_s)
        out = run_dir / "builds" / build_id
        case = out / "case"
        self._run_dir = run_dir
        shutil.rmtree(case, ignore_errors=True)
        case.mkdir(parents=True, exist_ok=True)
        self.handed = None
        t0 = time.monotonic()
        scene_path = run_dir / "scene" / "scene.json"
        job = {"out": str(out), "scene": str(scene_path), "engine": self.name, "cad": self.cad, "unit_to_mm": self.k,
               "controls": list(controls)}
        applied: list[dict[str, Any]] = []
        notes: list[str] = []

        def failed(why: str, *, ours: bool = False) -> BuildResult:
            write_json(out / "result.json", {"ok": False, "engine": self.name, "applied": applied, "notes": notes,
                                             "error": why})
            return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1),
                               engine=self.name, applied=applied, notes=notes, error=why, ours=ours)


        self._fixes = [c for c in controls if c.get("op") == FIX]
        if (stood := ST.standing(out, job)) is not None:
            ST.go_on(stood, out, job)               # (this very mesh stands: only its measuring stopped)
            return ST.measured(self, out, t0, stall_s)

        try:
            # the mesher's own case skeleton (system/controlDict and the rest), as every fresh attempt of it gets one -
            # the staged inputs copied in after are files only (19 Dec lab: cfMesh stopped on no controlDict)
            from meshpipeline.engines.registry import get_spec
            get_spec(self.name).scaffold_workspace(case)
            got, plan = self._configure(run_dir, case, job, [c for c in controls if c.get("op") != FIX], applied, notes)
            if isinstance(got, dict) and got.get("success") and (why := self.count_clash(case)):
                got = {"success": False, "error": CLASH + why}
            if isinstance(got, dict) and got.get("success"):
                self.fix(run_dir, case, controls, got, applied, notes)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            got = {"error": f"the {self.makes.split(':')[0]} case could not be written: {type(exc).__name__}: {exc}"}
        if not isinstance(got, dict) or not got.get("success"):
            # (a hole in the surface is often why: the stop is then at the hole)
            why = str((got or {}).get("error") or "the mesher refused the case")
            return failed(self.surface_stop(run_dir, out, case, controls, None, applied, notes, why) or why)
        self.configured_rows(got, applied)
        for key in ("size_floor_note", "layers_note"):
            if got.get(key):
                notes.append(str(got[key]))
        # what the mesher's own plan decided by itself (wake, thin parts, budget raises and cuts), told with the build
        notes += [str(x) for x in got.get("told") or [] if str(x).strip()]
        write_json(out / "plan.json", {**plan, "controls": controls, "configured": {k: v for k, v in got.items() if k not in ("next",)}})
        if why := self.surface_stop(run_dir, out, case, controls, self.wall_cell_mm(got), applied, notes):
            return failed(why)
        # RUN-9 / RUN-13: a big plan meshes on a bigger or faster machine, decided before it meshes; told only when the
        # plan was coarsened to fit the biggest one (contracts/mesh_machine.route_build)
        from meshpipeline.contracts import mesh_machine as MM
        machine = MM.route_build(case, self.planned_cells(got), engine=self.name, job_id=self.job_id)
        if machine is not None and machine.get("over_ceiling"):
            notes.append(str(machine["words"]))
        try:
            from meshpipeline.engineer.routes.hexcore import run_case
            from meshpipeline.engines import cfd_exports
            cfd_exports.ask(case, controls)
            ran = run_case(case, job_id=self.job_id, pass_no=self._pass(run_dir), engine=self.name)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(ST.not_run(exc), ours=True)
        if fault := ST.machine_fault(ran):
            return failed(ST.not_run(fault), ours=True)
        meshed = self.as_meshed(case, got)
        if meshed is not got:
            got = meshed
            self.configured_rows(got, applied)
            write_json(out / "plan.json", {**plan, "controls": controls, "configured": {k: v for k, v in got.items() if k not in ("next",)}})
        write_json(out / "native.json", ran)        # all the runner said: a stop is written from it
        if ran.get("stage_words"):
            notes.append(str(ran["stage_words"]))
        if int(ran.get("rc", 1)) != 0 or not (case / "constant" / "polyMesh" / "owner").exists():
            from meshpipeline.engineer import foam_spot as FS
            tail = FS.too_big(ran["oversize"]) if ran.get("oversize") else FX.ends(ran.get("log_tail"))
            return failed("the mesher stopped making progress, so it was stopped" if ran.get("stalled") else
                          f"{self.makes.split(':')[0]} made no mesh of this case: {tail}")
        if ran.get("not_checked"):                   # (the mesh is there and nothing is known of it: a stop that keeps it)
            return failed(f"the mesh was made and is not judged: {ran['not_checked']}")
        self.built_rows({**ran, "case": str(case)}, applied)
        write_json(out / "result.json", {"ok": False, "engine": self.name, "applied": applied, "notes": notes,
                                         "error": ""})
        write_json(out / "job.json", job)
        return ST.measured(self, out, t0, stall_s)

    #: whether this mesher fills the surface it is handed: then nothing may be wrong on it. The others read it, and go through a
    #: hole wider than their cells there
    fills_the_skin = False
    #: the triangles inside a part as this build hands them to its mesher ({patch: file}, the wall's name, a point in the fluid, mm)
    handed: tuple[dict[str, Path], str, Any] | None = None

    def surface_handed(self, case: Path, controls: list[dict[str, Any]]) -> tuple[dict[str, Path], str, Any] | None:
        """The closed surface the mesher is about to read: ({patch: its file}, the wall's name, a point in the fluid in mm or
        None for the air round the part); None: this build hands it none that closes (a 2D flow's band of one section)."""
        if self.flow == "internal":
            if self.handed is None:
                return None
            # (as the mesher's own case holds them, where it wrote each patch out again)
            there = {n: case / "constant" / "triSurface" / f"{_surface_name(n)}.stl" for n in self.handed[0]}
            return {n: there[n] if there[n].is_file() else f for n, f in self.handed[0].items()}, *self.handed[1:]
        return None if MA.flat_flow(controls) or not (case / SURFACE).is_file() else ({"wall": case / SURFACE}, "wall", None)

    def wall_cell_mm(self, configured: dict[str, Any]) -> float | None:
        """The wall's cell this build's case was written with."""
        return float(configured.get("wall_cell_size") or 0) * 1e3 or None

    def surface_stop(self, run_dir: Path, out: Path, case: Path, controls: list[dict[str, Any]], cell_mm: float | None,
                     applied: list[dict[str, Any]], notes: list[str], refused: str = "") -> str:
        """The surface measured before the mesher starts (engineer/fluid_skin), on every flow mesher that reads triangles: ""
        when it may start, else why the build stops here, the stop written beside it. `refused`: why the case could not be made."""
        got = self.surface_handed(case, controls)
        return SKIN.before(out, got, run_dir / "scene", cell_mm=cell_mm, controls=controls, uploaded=SKIN.of_triangles(self.cad),
                           fills=self.fills_the_skin, applied=applied, notes=notes, refused=refused) if got else ""

    def planned_cells(self, configured: dict[str, Any]) -> int | None:
        """The cells this build's written case plans to make, for its machine (RUN-9 / RUN-13); None: the mesher's own
        configure step already routed it (cfMesh's run plan)."""
        return None

    def _pass(self, run_dir: Path) -> int:
        from meshpipeline.engineer.routes.hexcore import next_pass
        return next_pass(run_dir)


def _heights(c: dict[str, Any], n: int, own_growth: float) -> tuple[float, dict[str, float], float | None, str, str]:
    """The layer heights one command asks snappyHexMesh for: (growth, the strategy's `first_layer_m` or `stack_m`, the
    whole stack in metres (None: no height asked), the words, why it cannot all hold: '' when it can)."""
    g = max(float(c.get("growth") or own_growth), 1.0)
    first, total = (float(c[k]) * 1e-3 if c.get(k) else None for k in ("first_mm", "total_mm"))
    if first is None and total is None:
        return g, {}, None, "", ""

    def stack(rate: float) -> float:
        return float(first or 0.0) * sum(rate ** k for k in range(n))
    clash = ""
    if first is not None and total is not None:
        if not c.get("growth") and n > 1 and total >= n * first:
            lo, hi = 1.0, 2.0                             # the growth that makes both hold
            while stack(hi) < total:
                hi *= 2.0
            for _ in range(60):
                g = (lo + hi) / 2.0
                lo, hi = (g, hi) if stack(g) < total else (lo, g)
        elif abs(stack(g) - total) > 0.02 * total:
            clash = (f"not all of it can hold: {n} layers from {_mm(first)} growing {g:g} are {_mm(stack(g))} in all, "
                     f"not the {_mm(total)} asked; the first layer was kept")
    if first is not None:
        return g, {"first_layer_m": first}, stack(g), (f", the first {_mm(first)} high, {_mm(stack(g))} in all"), clash
    return g, {"stack_m": float(total or 0.0)}, total, f", {_mm(float(total or 0.0))} in all", ""


def _layer_rows(c: dict[str, Any], scene: dict[str, Any], applied: list[dict[str, Any]], words: str) -> None:
    whole = _whole_wall(c.get("where"), scene)
    _rows(applied, c, whole, words + ("" if whole else " (not as asked: this mesher lays its layers on the whole wall, "
                                                         "not on single faces)"))


class SnappyCfd(FoamCfd):
    """snappyHexMesh: hexahedra cut to the wall, split hexahedra and polyhedra where cells are cut, layers added after
    snapping. Sizes are levels: each halves the background cell."""

    name = "snappy"
    makes = "snappyHexMesh: hexahedra cut to the wall, polyhedra where cells are cut"
    #: this build's layer stage checks every cell it makes: Opus's fix (foam_spot "layer_check")
    layer_check = False
    #: the module that says and fixes the spots (engineer/session.fix_spot)
    fixer: Any = foam_spot
    #: the layers command in force: (its row, the layers, the whole stack in metres or None), for built_rows
    _asked_layers: tuple[dict[str, Any], int, float | None] | None = None
    #: the wall size in force: (its row, metres), for configured_rows
    _wall_asked: tuple[dict[str, Any], float] | None = None
    #: the count in force: its row, for configured_rows
    _count_asked: dict[str, Any] | None = None
    layer_rule = "the last layer is a set share of the wall cell"

    @staticmethod
    def own_wall_mm(*, inside: bool, extent_mm: float | None, width_mm: float | None, bore_mm: float | None) -> tuple[float | None, bool]:
        from meshpipeline.engines.snappy.snappy_runner import INTERNAL_CELLS_ACROSS
        return (bore_mm / INTERNAL_CELLS_ACROSS / 2.0, True) if inside and bore_mm else (None, False)

    @classmethod
    def own_layers(cls, c: dict[str, Any], *, inside: bool, wall_mm: float | None, bore_mm: float | None) -> tuple[int, float | None, float | None]:
        from meshpipeline.engines.bodyfit.plan import asked_first
        from meshpipeline.engines.snappy import snappy_runner as SN
        n, own, last = ((SN.INTERNAL_LAYERS, SN.INTERNAL_EXPANSION, SN.INTERNAL_LAST_LAYER_REL) if inside else
                        (SN.EXTERNAL_LAYERS, SN.EXTERNAL_EXPANSION, SN.EXTERNAL_LAST_LAYER_REL))
        first, total = (float(c[k]) if c.get(k) else None for k in ("first_mm", "total_mm"))
        n = int(c["count"]) if c.get("count") is not None else n
        g = _heights(c, n, own)[0]
        return n, g, asked_first(wall_mm, g, n, first=first, total=total, last_rel=last)[0] or None

    @staticmethod
    def told_by_the_mesher(ws: Path) -> list[str]:
        from meshpipeline.engines.snappy.snappy_runner import cut_short
        return [w for w in [cut_short(ws)] if w]

    def configured_rows(self, got, applied) -> None:
        """The count's row says the wall cell it came to. A size the case was not written with, on the wall or in a place, is
        said with the size written; a coarser one as not done."""
        from meshpipeline.engineer import foam_spot as FS
        from meshpipeline.engines.snappy import count_case as CC
        from meshpipeline.engines.snappy import sized_places as SP
        if self._count_asked is not None and got.get("count"):
            self._count_asked["note"] = CC.words(got)
        for p in got.get(SP.KEY) or []:
            row = next((r for r in applied if r.get("op") == "size" and r.get("id") == p["id"]), None)
            if row is None:
                continue
            head, _said, _was = str(row["note"]).partition(WRITTEN)
            if p.get("wall_finer"):
                row["done"] = False
                row["note"] = (f"{head}{WRITTEN}at the wall's own {_mm(p['cell_m'])}, finer than that already: snappyHexMesh makes "
                               f"a place finer than the wall, never coarser. {_mm(p['size_m'])} or more on the whole wall lets it be")
            elif p["cell_m"] > p["size_m"] * (1.0 + WALL_ROUNDING):
                row["done"], row["note"] = False, f"{head}{WRITTEN}at {_mm(p['cell_m'])}, the finest it can halve to here"
            elif p["cell_m"] < p["size_m"] * (1.0 - WALL_ROUNDING):
                row["note"] = f"{head}{WRITTEN}at {_mm(p['cell_m'])}, the first halving of its largest cell under that"
        if self._wall_asked is None:
            return
        row, asked = self._wall_asked
        wrote = (FS.wall_cell_mm(got) or 0.0) * 1e-3
        if wrote > 0 and abs(wrote / asked - 1.0) > WALL_ROUNDING:
            row["done"] = False
            row["note"] = f"wall cells of {_mm(wrote)} written, not the {_mm(asked)} asked"
        _finer(row, got)

    def as_meshed(self, case, got):
        from meshpipeline.engines.snappy import count_case as CC
        return {**got, **CC.outcome(case)} if CC.read(case) else got

    def _count(self, controls: list[dict[str, Any]], applied: list[dict[str, Any]], s: dict[str, Any]) -> bool:
        """The count asked, into the strategy: it sets the wall cell (engines/snappy/count_case). False without one."""
        from meshpipeline.engines.count_aim import quote_of
        from meshpipeline.engines.snappy import count_case as CC
        from meshpipeline.engines.snappy.snappy_runner import COUNT_SET
        c = next((c for c in reversed(controls) if c.get("op") == "count_target" and c.get("elements")), None)
        if c is None:
            return False
        s.update({"max_cells": int(float(c["elements"])), COUNT_SET: True, "count_quote": quote_of(c),
                  "count_known": CC.earlier(self._run_dir, hold=bool(self._fixes)) if self._run_dir else {}})
        _rows(applied, c, True, "it sets the wall cell")
        self._count_asked = applied[-1]
        return True

    def _layers_asked(self, row: dict[str, Any], n: int, stack: float | None, clash: str) -> None:
        if self._asked_layers is not None and self._asked_layers[0].get("id") != row.get("id"):
            was = self._asked_layers[0]
            was["done"], was["note"] = False, "not kept: the layers set after it are the ones built"
        if clash:
            row["done"], row["note"] = False, f"{clash}; {row['note']}"
        self._asked_layers = (row, n, stack)

    def built_rows(self, ran, applied) -> None:
        """The layers row carries what was asked; what was built is said from the finished mesh, as every mesher's
        (built_sizes.onto): Opus judges whether that is good enough. What closing faces did is said here."""
        shut = dict(ran.get("faces_closed") or {})
        for r in applied:
            if shut and r.get("how") == "close":
                r["done"] = int(shut.get("left") or 0) < int(shut.get("flagged") or 0)
                r["note"] += (f": {shut.get('flagged')} flagged, {shut.get('left')} left; {shut.get('points_moved')} points "
                              f"of the mesh moved, {_mm(float(shut.get('farthest_mm') or 0.0) * 1e-3)} at most"
                              + "; the face most out of square: " + " degrees before, ".join(
                                  f"{float(v):.3g}" for v in shut.get("non_ortho") or ()) + " after"
                              + (f"; {shut['stopped']}. The mesh is as it was before that" if shut.get("stopped") else
                                 "; closing the rest would leave a worse face, so it was not made" if shut.get("left") else ""))
        if self._asked_layers is None:
            return
        row, n, stack = self._asked_layers
        if n and any(r is row for r in applied):
            row["asked"] = {"layers": n, **({"height_mm": float(f"{stack * 1e3:.3g}")} if stack else {})}

    def fix(self, run_dir, case, controls, got, applied, notes) -> None:
        from meshpipeline.engineer import foam_spot as FS
        FS.write(case, run_dir, controls, got, run_dir / "scene" / "scene.npz", applied, notes)

    def _stopped(self, run_dir: Path, build_id: str, r: BuildResult, *, fixes: bool) -> BuildResult:
        """The spot this build failed at or left bad cells at, told to Opus: the step, what happened in facts, the places."""
        from meshpipeline.engineer import foam_spot as FS
        from meshpipeline.engines.snappy.stages import CHECK, HELPERS, OWN, STAGES, wants_layers
        out = run_dir / "builds" / build_id

        def of(name: str | Path) -> dict[str, Any]:
            try:
                return dict(json.loads((out / name).read_text(encoding="utf-8")))
            except (OSError, ValueError, TypeError):
                return {}
        nat, plan, q = of("native.json"), of("plan.json"), of("case/mesh_quality.json")
        cell, points = FS.wall_cell_mm(plan.get("configured") or {}), []
        stage, count = str(nat.get("fault_stage") or ""), 0
        more_: dict[str, Any] = {}
        found: list[str] = []
        if r.ok:
            fatal, skewed = [str(x) for x in q.get("fatal") or []], int(q.get("skew_faces") or 0)
            kept_so = any(c.get("how") == "as_is" for c in FS.of(plan.get("controls") or [])) and not fatal
            if not fatal and (not skewed or kept_so):
                if skewed:
                    r.notes.append(f"{skewed} faces stay more skewed than OpenFOAM's check allows, the worst "
                                   f"{float(q.get('max_skewness') or 0):.3g}: kept as it is, by choice")
                return r
            at = [[float(v) * 1e3 for v in p[:3]] for p in q.get("fatal_points") or []]
            points = at + [[float(v) * 1e3 for v in p[:3]] for p in q.get("skew_points") or []]
            bad = max(int(q.get("fatal_count") or 0), len(at), len(fatal))
            count, kind = (bad if fatal else 0) + skewed, stage or "layered"
            unplaced = [str(x) for x in q.get("fatal_unplaced") or []]
            found = [*([", ".join(fatal) + (f" ({bad:,} cells or faces)" if at else "")
                        + (f"; no place is known of: {', '.join(unplaced)}" if unplaced else "")] if fatal else []),
                     *([f"{skewed} faces more skewed than it allows (the worst {float(q.get('max_skewness') or 0):.3g})"]
                       if skewed else [])]
            before = int(nat.get("skewed_before_layers") or 0)
            why = f"checkMesh found {' and '.join(found)}; " + (
                "the step that made them is not known" if not stage else f"made by {FS.WHY.get(kind, kind)}" + (
                    ", so they were there before any layer" if kind == "snapped" else
                    f", but {before} of the skewed ones were there before the layers" if before else ", the stage before had none"))
            more_ = {"mesh_is_valid_but_for_skewed_faces": True} if not fatal else {}
            if (out / "case" / "constant" / "polyMesh" / "owner").is_file():
                more_["finished_mesh_kept"] = True
        elif nat.get("not_checked"):
            kind, why = CHECK, r.error
            more_ = {"crashed": True, "finished_mesh_kept": True}
        elif not nat or stage == "split":
            kind, why = "fix" if fixes else "case", str(nat.get("said") or r.error)
        else:
            kind = stage or "start"
            big = dict(nat.get("oversize") or {})
            who = "the run" if kind == OWN else kind if kind in HELPERS else "snappyHexMesh"
            why = f"{who} stopped while {FS.DOING.get(kind, 'making the mesh')}: {nat.get('said') or r.error}"
            if big:
                kind = "too big"
                why = FS.too_big(big)
            else:
                more_["crashed"] = True
        from meshpipeline.engineer import surface_fix as SF
        from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
        surface = out / "case" / (FLUID_BOUNDARY if getattr(self, "flow", "") == "internal" else SURFACE)
        if points:
            there = FS.wall_cells_at(out / "mesh_facts.npz", points, float(cell)) if cell else []
            why += SF.at_places(surface, points, statistics.median(there) if there else cell)      # (as built there)
        elif kind not in ("too big", "fix", *FS.AFTER):      # (a fix that could not be made says why itself; the spot stands)
            at, n, more = SF.on_surface(surface, count)
            if more_.get("crashed") or found:
                # (a stage that crashed, or a check that names none, has no place: what the surface has is told as that, never as where it crashed)
                more_.update(the_surface_it_was_given=more.strip(". "), faults_of_that_surface=[
                    p for p, _on in PLACES.rows(at, FS.JOIN_CELLS * float(cell or 1.0))])
            else:
                points, count, why = at, n, why + more
        if not wants_layers(out / "case"):
            more_["no_layers"] = True
        scene = run_dir / "scene" / "scene.json"
        FS.say(out, why=why, kind=kind, scene=of(scene.resolve()), scene_npz=scene.with_suffix(".npz"), cell_mm=cell,
               points_mm=points, count=count, **more_, stages=[
                   s for s in STAGES
                   if s in (nat.get("stages_kept") or []) or s in FS.stages_kept(run_dir, plan.get("controls") or [])])
        r.ok, r.error = False, f"stopped at one spot: {why}"
        res = of("result.json")
        for row in [*r.applied, *(res.get("applied") or [])]:
            if row.get("op") == FIX and not row.get("measured") and not (out / "mesh_facts.json").exists():
                row["note"] = f"{row.get('note')}. Not measured: this build left no mesh to read"
        write_json(out / "result.json", {**res, "ok": False, "error": r.error})
        return r

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        """One build, once. What it stopped at, whatever that was, and what its check found is a stop with its place: what
        is changed there is Opus's to say (_stopped), and the steps that were good are gone on from."""
        from meshpipeline.engineer import foam_spot as FS
        self._asked_layers = self._wall_asked = self._count_asked = None
        self.layer_check = any(c.get("how") == "layer_check" for c in FS.of(controls))
        r = super().build(run_dir, build_id, controls, stall_s=stall_s)
        out = run_dir / "builds" / build_id
        if r.ours or r.error.startswith(CLASH) or SKIN.stopped(r):
            return r          # (our own machine failed, numbers that cannot all hold, or a stop already written before the mesher)
        if r.ok and FS.cells_built(run_dir, out, controls, r.applied):
            write_json(out / "result.json", {**json.loads((out / "result.json").read_text(encoding="utf-8")),
                                             "applied": r.applied})
        return self._stopped(run_dir, build_id, r, fixes=bool(FS.of(controls)))

    def wall_cell_mm(self, configured: dict[str, Any]) -> float | None:
        return foam_spot.wall_cell_mm(configured)

    def planned_cells(self, configured: dict[str, Any]) -> int | None:
        # the case's maxGlobalCells: the pass budget, the engineer's count and the mesher's own raises included (RUN-13)
        return int(configured.get("max_cells") or 0) or None

    def strategy(self, controls, scene, analysis, applied, notes):
        from meshpipeline.engines.snappy import sized_places as SP
        from meshpipeline.engines.snappy.snappy_runner import WALL_SET
        s: dict[str, Any] = _air_of(controls)
        counted = self._count(controls, applied, s)
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            if not _whole_wall(c.get("where"), scene):
                s[SP.KEY] = [*(s.get(SP.KEY) or []), *_places(c, scene, applied)]
            else:
                s[WALL_SET] = float(c["size_mm"]) * 1e-3
                _rows(applied, c, True, BODY_WORDS.format(_mm(s[WALL_SET])))
                self._wall_asked = (applied[-1], s[WALL_SET])
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            s["n_layers"] = n
            words = f"{n} layers on the wall" if n else "no boundary layers"
            from meshpipeline.engines.snappy.snappy_runner import EXTERNAL_EXPANSION
            s.pop("first_layer_m", None)
            s.pop("stack_m", None)
            clash, stack = "", None
            if n:
                g, high, stack, said, clash = _heights(c, n, EXTERNAL_EXPANSION)
                s.update(high)
                if c.get("growth") or high:
                    s["expansion_ratio"] = g          # snappyHexMesh's expansionRatio: the engineer's growth, as built
                    words += f", growing {g:.4g}"
                words += said
            _layer_rows(c, scene, applied, words)
            self._layers_asked(applied[-1], n, stack, clash)
        for c in controls:
            if c.get("op") == "quality_limits":
                from meshpipeline.engines.snappy.snappy_runner import MAX_INTERNAL_SKEWNESS as _SKEW
                skew = c.get("max_skewness")
                if skew is not None and float(skew) <= float(_SKEW):
                    s["quality"] = "strict"
                    _rows(applied, c, True, f"snappyHexMesh's strict quality controls (checkMesh skewness under "
                                            f"{_SKEW:g})")
                else:
                    _rows(applied, c, False, "not applied: snappyHexMesh has its balanced and strict quality controls "
                                             f"only (strict: skewness under {_SKEW:g}); the built figures are measured")
        if WALL_SET not in s and not counted:
            notes.append("wall cells: snappyHexMesh's own level from the part")
        if self.layer_check:
            s["quality"] = "strict"
        return s


def _section(T: Any, axis: int) -> tuple[Any, float, float] | None:
    """(the outline of the part's flat end, its segments (n, 2, 3); the two ends' places on the axis) of a triangle surface
    that is one section pulled straight along `axis`; None when it is not (its volume is not the end's area times its
    depth, or its two ends differ)."""
    import numpy as np
    from numpy.lib.recfunctions import unstructured_to_structured
    lo, hi = float(T[..., axis].min()), float(T[..., axis].max())
    tol = 1e-4 * max(hi - lo, 1e-12)
    N = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0]) / 2
    low, high = ((np.abs(T[..., axis] - at) < tol).all(axis=1) for at in (lo, hi))
    volume = abs(float(np.einsum("ij,ij->i", T.mean(axis=1), N).sum()) / 3)
    ends = [float(np.abs(N[e, axis]).sum()) for e in (low, high)]
    if volume <= 0 or any(abs(e * (hi - lo) - volume) > 0.01 * volume for e in ends):
        return None
    flat = T[low].copy()
    flat[..., axis] = lo
    grid = max(float(np.ptp(T.reshape(-1, 3), axis=0).max()) * 1e-7, 1e-15)
    keys = np.round(flat / grid).astype(np.int64)
    names = unstructured_to_structured(keys.reshape(-1, 3))
    ids = np.unique(names, return_inverse=True)[1].reshape(-1, 3)
    side = np.concatenate([ids[:, [i, (i + 1) % 3]] for i in range(3)])
    seg = np.concatenate([flat[:, [i, (i + 1) % 3]] for i in range(3)])
    _u, first, n = np.unique(np.sort(side, axis=1), axis=0, return_index=True, return_counts=True)
    return seg[first[n == 1]], lo, hi


#: what a script at a place of a finished 2D flow mesh comes to
SCRIPT_2D = "a script at a place works on the cells of a 3D mesh, and this one is a single layer of cells: it was not run"


class CfMeshCfd(FoamCfd):
    """cfMesh (cartesianMesh): hexahedra inside, polyhedra at the wall, layers. Sizes are absolute cells, refined by
    halving."""

    name = "cfmesh"
    makes = "cfMesh: hexahedra inside, polyhedra at the wall"
    layer_rule = "no layers unless they are set; cfMesh splits its wall cell into the ones that are"

    @staticmethod
    def found_layers() -> tuple[int, float]:
        from meshpipeline.engines.cfmesh.cfmesh_runner import DEFAULT_LAYER_GROWTH
        return 0, DEFAULT_LAYER_GROWTH

    def _flat(self, case: Path, controls: list[dict[str, Any]], applied: list[dict[str, Any]], flow: str) -> int | None:
        """THE 2D FLOW SETTING (engineer/mesh_as): the case's surface as cartesian2DMesh takes it - the part's section, one
        band along the axis it is pulled along (returned: 0, 1, 2), its two ends off. ValueError when it is no one section."""
        import numpy as np

        from meshpipeline.cad.stl_io import write_stl_binary
        from meshpipeline.engineer.gmsh_facts import surface_triangles
        row = next((c for c in reversed(controls) if c.get("op") == "mesh_as"), None)
        if row is None:
            return None
        if row.get("as") != MA.FLOW_2D:
            _rows(applied, row, True, "3D")
            return None
        T = np.asarray(surface_triangles(case / SURFACE), float)
        found = {i: got for i in (2, 1, 0) if (got := _section(T, i)) is not None}
        across = [i for i in found if "xyz"[i] not in flow]
        if not across:
            raise ValueError(f"the flow runs along {flow}, the way the part is pulled: a 2D flow crosses its section, so set "
                             "the flow direction across it or mesh it 3D" if found else
                             "a 2D flow needs the part as one section pulled straight along x, y or z; this part's section "
                             "changes along each")
        axis = across[0]
        rims, lo, hi = found[axis]
        a, b = rims[:, 0], rims[:, 1]
        up = np.eye(3)[axis] * (hi - lo)
        write_stl_binary(case / SURFACE, np.concatenate([np.stack([a, b, b + up], 1), np.stack([a, b + up, a + up], 1)]))
        _rows(applied, row, True, f"2D, one cell deep: the part's section across {'xyz'[axis]}, {(hi - lo) * 1e3:.4g} mm deep, "
                                  "its front and back one `empty` patch")
        return axis

    fixer: Any = CFMESH

    def _configure(self, run_dir, case, job, controls, applied, notes):
        """Opus's fix "cells" is a size in the fluid round the places, which cfMesh takes as one of its own regions."""
        from meshpipeline.engineer.surface_fix import cells_where
        ids = set()
        for c in self._fixes:
            if c.get("how") == "cells":
                where, size = cells_where(run_dir, c)
                controls = [*controls, {"id": c.get("id"), "op": "size", "size_mm": size, "where": where}]
                ids.add(c.get("id"))
        got = super()._configure(run_dir, case, job, controls, applied, notes)
        from meshpipeline.engines.cfmesh.native import build_to_ceiling
        build_to_ceiling(case)
        for r in applied:
            if r.get("id") in ids:
                r["op"] = FIX
        return got

    def _place(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *, stall_s: float) -> BuildResult:
        """A finished 2D mesh changed at the places asked (engines/flat_rework, CFD-flat1), never meshed again: the
        base's case, its other commands' rows as they came out there, and a row for each place."""
        from meshpipeline.engineer.routes.hexcore import _result, rework_case, rework_rows, run_case
        from meshpipeline.engines import cfd_exports
        from meshpipeline.engines.bodyfit import spot_script as SS
        from meshpipeline.engines.bodyfit.local_rework import REWORK_FILE
        from meshpipeline.engines.cfmesh.cfmesh_runner import DEFAULT_LAYER_GROWTH
        from meshpipeline.engines.cfmesh.native import TWO_D_MARKER
        out, t0 = run_dir / "builds" / build_id, time.monotonic()

        def failed(why: str, applied: list[dict[str, Any]] | None = None, *, ours: bool = False) -> BuildResult:
            return BuildResult(build_id=build_id, ok=False, seconds=round(time.monotonic() - t0, 1), engine=self.name, ours=ours,
                               applied=list(_result(out).get("applied") or []) if applied is None else applied, error=why)
        if refused := SCRIPT_2D if any(c.get("tool") == SS.TOOL for c in controls if c.get("op") == "rework") else \
                rework_case(self, run_dir, out, controls, stall_s=stall_s):
            return failed(refused, [{"id": c.get("id"), "op": "rework", "done": False, "note": refused}
                                    for c in controls if c.get("op") == "rework"])
        case = out / "case"
        (case / TWO_D_MARKER).touch()          # (a base from an earlier run comes back without its dot files)
        st = json.loads((out / "plan.json").read_text(encoding="utf-8")).get("strategy") or {}
        ask = json.loads((case / REWORK_FILE).read_text(encoding="utf-8"))
        write_json(case / REWORK_FILE, {**ask, "layers": {"count": int(st.get("n_layers") or 0), "first_m": st.get("first_layer_thickness"),
                                                          "growth": float(st.get("thickness_ratio") or DEFAULT_LAYER_GROWTH)}})
        write_json(out / "job.json", {"out": str(out), "scene": str(run_dir / "scene" / "scene.json"), "engine": self.name,
                                      "cad": self.cad, "unit_to_mm": self.k, "controls": controls})
        try:
            cfd_exports.ask(case, controls)
            ran = run_case(case, job_id=self.job_id, pass_no=self._pass(run_dir), engine=self.name)
        except Exception as exc:  # noqa: BLE001 - one bad build is reported, never fatal to the run
            return failed(ST.not_run(exc), ours=True)
        if fault := ST.machine_fault(ran):
            return failed(ST.not_run(fault), ours=True)
        write_json(out / "native.json", ran)
        if int(ran.get("rc", 1)) != 0:
            return failed(f"the places could not be changed: {FX.ends(ran.get('log_tail'))}")
        rework_rows(out)
        return ST.measured(self, out, t0, stall_s)

    def try_rework(self, run_dir: Path, c: dict[str, Any], controls: list[dict[str, Any]], *,
                   stall_s: float = STALL_S) -> dict[str, Any] | None:
        # (a 2D mesh is changed in its own plane in seconds: the build itself finds out what comes of it)
        if MA.flat_flow(controls):
            return {"changed": False, "note": SCRIPT_2D} if c.get("tool") == "script" else None
        return super().try_rework(run_dir, c, controls, stall_s=stall_s)

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], *,
              stall_s: float = STALL_S) -> BuildResult:
        if any(c.get("op") == "rework" for c in controls) and MA.flat_flow(controls):
            return self._place(run_dir, build_id, controls, stall_s=stall_s)
        from meshpipeline.engineer import surface_fix as SF
        made = SF.finished(run_dir, controls)
        if made:
            r = SF.on_the_mesh(self, run_dir, build_id, controls, made, stall_s=stall_s)
        else:
            r = super().build(run_dir, build_id, controls, stall_s=stall_s)
        if r.ours or SKIN.stopped(r):
            return r
        from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
        out = run_dir / "builds" / build_id
        try:
            cell = float(json.loads((out / "plan.json").read_text())["configured"].get("wall_cell_size") or 0) * 1e3
        except (OSError, ValueError, KeyError, TypeError):
            cell = 0.0
        return SF.stopped(run_dir, build_id, r, makes=self.makes, cell_mm=cell or None, fixes=bool(foam_spot.of(controls)),
                          kept_so=SF.keeps(controls), at_mm=_openings_lost(out / "case"),
                          surface=out / "case" / (FLUID_BOUNDARY if getattr(self, "flow", "") == "internal" else SURFACE))

    def strategy(self, controls, scene, analysis, applied, notes):
        s: dict[str, Any] = _air_of(controls)
        features: list[dict[str, Any]] = []
        self._wall_row: tuple[dict[str, Any], float] | None = None
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            cell = float(c["size_mm"]) * 1e-3
            regions = [w for w in c.get("where") or [] if isinstance(w, dict)]
            if regions:
                got = [_region_feature(r, cell, f"{c.get('id') or 'region'}_{i}") for i, r in enumerate(regions)]
                got = [g for g in got if g is not None]
                features += got
                _rows(applied, c, bool(got), f"cells of {_mm(cell)} in {len(got)} region(s) of the air (cfMesh "
                                             "objectRefinements)" if got else "not applied: the region could not be "
                                                                              "read")
            elif not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "not applied: cfMesh's settings here size the whole wall or a region, not single faces")
            elif self.flow == "internal":
                from meshpipeline.engines.cfmesh.cfmesh_runner import EVEN
                s[EVEN] = cell
                _rows(applied, c, True, EVEN_WORDS.format(_mm(cell)))
                self._wall_row = (applied[-1], cell)
            else:
                s["wall_cell"] = cell
                _rows(applied, c, True, BODY_WORDS.format(_mm(cell)))
                self._wall_row = (applied[-1], cell)
        if features:
            s["features"] = features
        count = next((c for c in reversed(controls) if c.get("op") == "count_target" and c.get("elements")), None)
        self._count_asked = None
        if count is not None:
            s["_cells"] = int(float(count["elements"]))
            _rows(applied, count, True, "it sets every size nobody set")
            self._count_asked = (count, applied[-1], features)
        for c in controls:
            if c.get("op") != "layers":
                continue
            n = int(c.get("count") or 0)
            s["n_layers"] = n
            words = f"{n} layers on the wall" if n else "no boundary layers"
            if n and c.get("growth"):
                s["thickness_ratio"] = float(c["growth"])
                words += f" growing {float(c['growth']):g}"
            first = c.get("first_mm")
            if n and not first and c.get("total_mm"):         # (the height of all of them: the first one that makes it)
                from meshpipeline.engines.bodyfit.plan import stack_height
                from meshpipeline.engines.cfmesh.cfmesh_runner import DEFAULT_LAYER_GROWTH
                first = float(c["total_mm"]) / stack_height(1.0, float(c.get("growth") or DEFAULT_LAYER_GROWTH), n)
                words += f", {float(c['total_mm']):g} mm in all"
            if n and first:
                s["first_layer_thickness"] = float(first) * 1e-3
                words += f", first layer {float(first):.3g} mm"
            _layer_rows(c, scene, applied, words)
        for c in controls:
            if c.get("op") != "quality_limits":
                continue
            _rows(applied, c, False, "not applied: cfMesh has no quality setting while meshing; the built figures are "
                                     "measured")
        if self._wall_row is None:
            notes.append("wall cells: cfMesh's own size from the part's wetted area and the cells it may spend")
        return s

    #: the count in force: its command, its row, the regions with a size of their own
    _count_asked: tuple[dict[str, Any], dict[str, Any], list[dict[str, Any]]] | None = None

    def count_clash(self, case):
        from meshpipeline.engines.cfmesh import count_drive as CD
        from meshpipeline.engines.count_aim import quote_of
        if self._count_asked is None:
            return ""
        c, _row, regions = self._count_asked
        return CD.count_set(case, int(float(c["elements"])), quote=quote_of(c), regions=regions)

    def as_meshed(self, case, got):
        from meshpipeline.engines.cfmesh import budgets as B
        drive = B.read_record(case).get("count_drive") or {}
        if not drive.get("tries") or not got.get("wall_cell_size"):
            return got
        wall = float(got["wall_cell_size"]) * float(drive["factor"])
        if self._count_asked is not None:
            self._count_asked[1]["note"] = (f"wall cells of {_mm(wall)}, the size this count comes to here; cfMesh's own first "
                                            "counts: " + ", ".join(f"{int(t['cells']):,}" for t in drive["tries"]))
        return {**got, "wall_cell_size": wall}

    def configured_rows(self, got: dict[str, Any], applied: list[dict[str, Any]]) -> None:
        """The commanded wall cell's row says the wall cell cfMesh's case was written with, when that is not the one
        commanded (its halvings from the background, a passage's caps): the reason is in the build's notes."""
        commanded = getattr(self, "_wall_row", None)
        wrote = got.get("wall_cell_size")
        if commanded is None or not wrote:
            return
        row, asked = commanded
        if abs(float(wrote) - asked) > max(1e-3 * asked, 1e-6):
            row["note"] = (f"wall cells of {_mm(float(wrote))} written, not the {_mm(asked)} commanded (the reason is "
                           "in this build's notes; the built size is measured)")
        _finer(row, got)


#: the engineer's OpenFOAM routes round a body, by engine name
ROUTES: dict[str, type[FoamCfd]] = {"snappy": SnappyCfd, "cfmesh": CfMeshCfd}


# ------------------------------------------------------------------------------------------- through a part
#: the patch files the inside routes stage each opening and the wall into, under the build's case
INSIDE_PATCHES = "_inside_patches"


def _bore_m(rec: dict[str, Any]) -> float:
    """The passage the mesher's own wall cell is sized from: the narrowest inlet's hydraulic diameter (metres), else the
    narrowest opening's, else a quarter of the fluid's smallest side."""
    from meshpipeline.engines.bodyfit.internal_plan import hydraulic_diameter
    roles = rec.get("roles") or {}
    rows = [(str(roles.get(n) or ""), float(o.get("flow_area") or o.get("area") or 0.0))
            for n, o in (rec.get("openings") or {}).items() if isinstance(o, dict)]
    inlets = [a for r, a in rows if r == "inlet" and a > 0.0] or [a for _r, a in rows if a > 0.0]
    if inlets:
        return hydraulic_diameter(min(inlets))
    lo, hi = rec.get("bbox_min") or [0, 0, 0], rec.get("bbox_max") or [1, 1, 1]
    return max(min(float(hi[i]) - float(lo[i]) for i in range(3)) / 4.0, 1e-6)


class _Inside(FoamCfd):
    """Flow through a part on an OpenFOAM mesher the user named: the fluid the run found once (engines/bodyfit/
    internal.stage_fluid, the same staging the hex core plans from), each opening its own patch under the user's
    name, the wall the fluid touches; the case written by that mesher's own internal configure step from the
    engineer's commands, run where the CFD mesher runs and measured as the hex core's inside builds are. Mixed in
    before the mesher's round-a-body route."""

    flow = "internal"
    handed: tuple[dict[str, Path], str, Any] | None = None
    #: a chat on this route settles no other engine (engineer/catalog.connected)
    also_builds: tuple[str, ...] = ()

    def job_words(self) -> str:
        return (f"This is INTERNAL flow on {self.makes.split(':')[0]}, the mesher the user asked for: the fluid fills "
                "the part's inside and flows between its openings (the named inlets and outlets below). There is no "
                "far-field box, no ground and no flow axis to set. " + self.makes.split(":", 1)[-1].strip().capitalize()
                + "; boundary layers on the whole wetted wall.")

    def named(self) -> list[dict[str, Any]]:
        from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
        return HexCoreInternal.named(self)  # type: ignore[arg-type]

    def _staged_base(self, run_dir: Path) -> tuple[str, str]:
        from meshpipeline.engineer.routes.hexcore_internal import HexCoreInternal
        return HexCoreInternal._staged_base(self, run_dir)  # type: ignore[arg-type]

    def fixer_of(self, stop: dict[str, Any]) -> Any:
        """The code of the step that stopped: finding the fluid, or this mesher's own."""
        from meshpipeline.engineer import cfd_wall as CW
        return CW if stop.get("stage") == CW.STAGE else self.fixer

    def steps_after(self, stop: dict[str, Any]) -> dict[str, Any]:
        """The steps a build that stopped here did not reach, by name: the stop names their tools too (contracts/fix_spot)."""
        from meshpipeline.engineer import cfd_wall as CW
        return {"the mesh in that fluid": self.fixer} if stop.get("stage") == CW.STAGE else {}

    def build(self, run_dir: Path, build_id: str, controls: list[dict[str, Any]], **kw: Any) -> BuildResult:
        from meshpipeline.engineer.routes.hexcore_internal import on_fluid
        return on_fluid(self, Path(run_dir), build_id, controls, super().build, **kw)

    def _patch_files(self, case: Path, rec: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """(the wall's name, each patch's triangle file in the build's case): the wall as the staged one-file boundary
        holds it (every blind face and left-out opening folded in), each opening its staged lid."""
        from meshpipeline.cad.stl_io import read_stl_solids, write_stl_binary
        from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY, _abs
        wall = str(rec.get("wall_name") or "wall")
        here = case / INSIDE_PATCHES
        here.mkdir(parents=True, exist_ok=True)
        srcs: dict[str, Any] = {}
        for k, v in (rec.get("stls") or {}).items():
            srcs[wall if k in ("wall", wall) else str(k)] = str(_abs(case, str(v)))
        try:
            solids = read_stl_solids(case / FLUID_BOUNDARY) if (case / FLUID_BOUNDARY).exists() else {}
        except Exception as exc:
            # (never the wall file staged before it: what Opus's script changed on the boundary would be lost unsaid)
            raise RuntimeError(f"the boundary of the fluid ({FLUID_BOUNDARY}) could not be read: {type(exc).__name__}: {exc}") from exc
        import numpy as np
        tris = np.asarray(solids.get(wall) or [], float).reshape(-1, 3, 3)
        if len(tris):
            write_stl_binary(here / "wall.stl", tris)
            srcs[wall] = str(here / "wall.stl")
        return wall, srcs

    def _configure(self, run_dir: Path, case: Path, job: dict[str, Any], controls: list[dict[str, Any]],
                   applied: list[dict[str, Any]], notes: list[str]) -> tuple[dict[str, Any], dict[str, Any]]:
        from meshpipeline.engineer import script_fluid as SCRIPT_FLUID
        from meshpipeline.engineer.routes.hexcore import commands_only
        from meshpipeline.engineer.routes.hexcore_internal import NO_BOX, copy_staged
        from meshpipeline.engines.bodyfit.internal import read_staged
        base, why = self._staged_base(run_dir)
        if not base:
            return {"success": False, "error": why}, {}
        self.base = base
        if not copy_staged(Path(base), case):
            return {"success": False, "error": "the fluid inside the part was not found before this build"}, {}
        commands_only(case, None)
        rec = dict((read_staged(case) or {}).get("rec") or {})
        if not rec.get("interior_point") or not rec.get("stls"):
            return {"success": False, "error": "the fluid inside the part was not found before this build"}, {}
        scene = json.loads(Path(job["scene"]).read_text(encoding="utf-8"))
        if self._fixes:
            from meshpipeline.engines.bodyfit.internal import FLUID_BOUNDARY
            # (as it stands, should the script not be taken)
            self.handed = {"": case / FLUID_BOUNDARY}, str(rec.get("wall_name") or "wall"), [1e3 * float(v) for v in rec["interior_point"]]
            self._scripts(run_dir, case / FLUID_BOUNDARY, applied)
        wall, srcs = self._patch_files(case, rec)
        self.handed = {n: Path(f) for n, f in srcs.items()}, wall, [1e3 * float(v) for v in rec["interior_point"]]
        for c in controls:
            if c.get("op") in ("flow", "domain", "ground"):
                _rows(applied, c, False, NO_BOX)
        strategy = self.inside_strategy(controls, scene, rec, applied, notes)
        SCRIPT_FLUID.row(Path(base), controls, applied)
        self._surfaces_of(case, job, strategy, applied)
        self._last_rows(controls, applied)
        got = self.write_inside(case, rec, wall, srcs, strategy)
        roles = rec.get("roles") or {}
        # each opening as the case's patch is named (the meshers' surface names: letters, digits and _)
        ports = [{"name": _surface_name(n), "role": str(roles.get(n) or "outlet")} for n in srcs if n != wall]
        return got, {"engine": self.name, "flow": "internal", "strategy": strategy, "wall": wall, "ports": ports}

    def inside_strategy(self, controls, scene, rec, applied, notes) -> dict[str, Any]:
        raise NotImplementedError

    def write_inside(self, case: Path, rec: dict[str, Any], wall: str, srcs: dict[str, Any],
                     strategy: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError


def _surface_name(name: str) -> str:
    """An opening's name as the meshers name its surface: ASCII letters, digits and _, every other character _."""
    return "".join(ch if (ch.isascii() and ch.isalnum()) or ch == "_" else "_" for ch in name) or name


class SnappyInside(_Inside, SnappyCfd):
    """snappyHexMesh through a part: the background box round the fluid, castellated to the wall and the openings,
    cut at the point inside the fluid the staging found, snapped, layers added. Sizes are levels: each halves the
    background cell; the cells touching the wall are one level finer than the wall's own in a band eight cells deep."""

    def defaults(self, scene) -> dict[str, Any]:
        from meshpipeline.engines.snappy import snappy_runner as R
        return {"wall_cells": {"rule": f"the narrowest inlet's hydraulic diameter over {R.INTERNAL_CELLS_ACROSS}, "
                               "halved again in a band of cells along the wall (snappyHexMesh's near-wall band)"},
                "openings": "each opening its own patch, refined until its mouth stays open",
                "layers": {"count": R.INTERNAL_LAYERS, "growth": R.INTERNAL_EXPANSION,
                           "rule": f"{R.INTERNAL_LAYERS} layers growing {R.INTERNAL_EXPANSION:g}, the last "
                                   f"{R.INTERNAL_LAST_LAYER_REL:g} of the wall cell, on the whole wetted wall"},
                "cells_without_asking": _cell_limit(),
                "not_on_this_mesher": "a far-field box, a ground, a flow axis, layers on chosen faces only (count 0 for "
                                      "none), a size at a place coarser than the wall's"}

    def inside_strategy(self, controls, scene, rec, applied, notes) -> dict[str, Any]:
        from meshpipeline.engines.snappy import sized_places as SP
        from meshpipeline.engines.snappy import snappy_runner as R
        bore = _bore_m(rec)
        wall_m = bore / R.INTERNAL_CELLS_ACROSS / 2.0      # the cells on the wall: the near-wall band's
        s: dict[str, Any] = {"max_cells": _cell_limit(), "quality": "balanced", "n_layers": R.INTERNAL_LAYERS,
                             "expansion": R.INTERNAL_EXPANSION, "last_layer_rel": R.INTERNAL_LAST_LAYER_REL}
        sized = False
        counted = self._count(controls, applied, s)
        places: list[dict[str, Any]] = []
        for c in controls:
            if c.get("op") != "size" or not c.get("size_mm"):
                continue
            if not _whole_wall(c.get("where"), scene):
                places += _places(c, scene, applied)
                continue
            wall_m, sized = float(c["size_mm"]) * 1e-3, True
            s[R.WALL_SET] = wall_m
            _rows(applied, c, True, EVEN_WORDS.format(_mm(wall_m)))
            self._wall_asked = (applied[-1], wall_m)
        if not sized and not counted:
            own, wall_m = wall_m, SP.on_a_step(wall_m, places)
            notes.append(f"wall cells: snappyHexMesh's own size inside a part, {_mm(own)} (the inlet's "
                         f"{_mm(bore)} bore over {R.INTERNAL_CELLS_ACROSS}, halved along the wall)"
                         + ("" if own == wall_m else f", made {_mm(wall_m)} so that a size asked at a place is a halving of it"))
        s["wall_m"] = wall_m
        s[SP.KEY] = places
        for c in controls:
            if c.get("op") != "layers":
                continue
            if not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "inside a part the layers grow on the whole wetted wall, not on chosen faces "
                                         "only: set them on the wall (count 0 for none)")
                continue
            n = int(c.get("count") if c.get("count") is not None else R.INTERNAL_LAYERS)
            s["n_layers"] = max(0, n)
            words = f"{n} layers on the whole wetted wall" if n else "no boundary layers"
            s.pop("first_layer_m", None)
            s.pop("stack_m", None)
            clash, stack = "", None
            if n:
                g, high, stack, said, clash = _heights(c, n, R.INTERNAL_EXPANSION)
                s.update(high)
                if c.get("growth") or high:
                    s["expansion"] = g
                    words += f", growing {g:.4g}"
                words += said
            _rows(applied, c, True, words)
            self._layers_asked(applied[-1], n, stack, clash)
        for c in controls:
            if c.get("op") == "quality_limits":
                from meshpipeline.engines.snappy.snappy_runner import MAX_INTERNAL_SKEWNESS as _SKEW
                skew = c.get("max_skewness")
                if skew is not None and float(skew) <= float(_SKEW):
                    s["quality"] = "strict"
                    _rows(applied, c, True, f"snappyHexMesh's strict quality controls (checkMesh skewness under "
                                            f"{_SKEW:g})")
                else:
                    _rows(applied, c, False, "not applied: snappyHexMesh has its balanced and strict quality controls "
                                             f"only (strict: skewness under {_SKEW:g}); the built figures are measured")
        if self.layer_check:
            s["quality"] = "strict"
        return s

    def write_inside(self, case, rec, wall, srcs, strategy) -> dict[str, Any]:
        from meshpipeline.engines.bodyfit.internal_plan import hydraulic_diameter
        from meshpipeline.engines.snappy import snappy_runner as R
        prep = R.prepare_surface_internal(case, surfaces_src=srcs)
        sizes = {n: hydraulic_diameter(float(o.get("flow_area") or o.get("area") or 0.0))
                 for n, o in (rec.get("openings") or {}).items()
                 if isinstance(o, dict) and float(o.get("flow_area") or o.get("area") or 0.0) > 0.0}
        fluid = R.fluid_size(case, prep["names"], wall)
        return R.configure_internal(case, strategy, {
            "names": prep["names"], "features": prep["features"], "wall_key": wall, "fluid": fluid,
            "interior_point": rec["interior_point"], "bbox_min": rec["bbox_min"], "bbox_max": rec["bbox_max"],
            "n_layers": int(strategy["n_layers"]), "last_layer_rel": float(strategy["last_layer_rel"]),
            "max_cells": int(strategy["max_cells"]), "quality": str(strategy["quality"]), "port_sizes": sizes,
            "places": list(strategy.get("places") or []), "expansion_ratio": float(strategy["expansion"]),
            "first_layer_m": strategy.get("first_layer_m"), "stack_m": strategy.get("stack_m")})


class CfMeshInside(_Inside, CfMeshCfd):
    """cfMesh through a part: the fluid's own closed boundary (the wall and each opening's lid), filled with hexahedra
    inside and polyhedra at the wall, every passage that carries an opening meshed (cartesianMesh has no seed point)."""

    def defaults(self, scene) -> dict[str, Any]:
        from meshpipeline.engines.cfmesh.cfmesh_runner import CFMESH_CELLS_ACROSS
        return {"wall_cells": f"cfMesh's own size inside a part: about {CFMESH_CELLS_ACROSS:g} cells across the passages "
                              "it measures on the staged wall, refined by halving from its background cell",
                "openings": "each opening its own patch",
                "layers": "cfMesh's own standard stack on the whole wetted wall when no layers are set",
                "cells_without_asking": _cell_limit(),
                "not_on_this_mesher": "a far-field box, a ground, a flow axis, sizes on single faces, layers on "
                                      "chosen faces only (count 0 for none)"}

    def inside_strategy(self, controls, scene, rec, applied, notes) -> dict[str, Any]:
        # (there is no air round a part the fluid is inside of: the far field's cells are not set here)
        s = self.strategy([c for c in controls if c.get("op") != "domain" and (
            c.get("op") != "layers" or _whole_wall(c.get("where"), scene))], scene, {}, applied, notes)
        for c in controls:
            if c.get("op") == "layers" and not _whole_wall(c.get("where"), scene):
                _rows(applied, c, False, "inside a part the layers grow on the whole wetted wall, not on chosen faces "
                                         "only: set them on the wall (count 0 for none)")
        return s

    def write_inside(self, case, rec, wall, srcs, strategy) -> dict[str, Any]:
        from meshpipeline.engines.cfmesh import cfmesh_runner as C
        from meshpipeline.engines.cfmesh.native import build_to_ceiling
        from meshpipeline.engines.region_check import record_port_openings, trusted_declaration
        from meshpipeline.engines.workspace_facts import contract_patches, contract_wall_patch
        decl = [p for p in self.state.get("intake_patches") or [] if isinstance(p, dict)]
        bore = not rec.get("fluid_domain")
        sizing = trusted_declaration(decl, record_port_openings(case, rec.get("openings"), bore=bore,
                                                                intake_patches=decl))
        cells = int(strategy.pop("_cells", 0) or 0) or _cell_limit()
        got = C.configure_staged(case, t=rec, srcs=srcs, wall_key=wall, declaration=decl,
                                 sizing_declaration=sizing, strategy=strategy,
                                 wall_patch=contract_wall_patch(case) or wall,
                                 contract_patches=contract_patches(case), args={}, cell_budget=cells)
        build_to_ceiling(case)
        return got


def _closed_openings(ws: Path, plan: dict[str, Any], q: dict[str, Any], patches: list[dict[str, Any]]) -> list[str]:
    """The openings of this plan the mesh has no face of, onto its check `q` as what they are, a fault of the mesh: nothing
    flows through them (snappyHexMesh drops a patch it cut nothing at, and checkMesh finds that mesh sound)."""
    faces = {str(p["name"]): int(p.get("n_faces") or 0) for p in patches}
    gone = [str(p["name"]) for p in plan.get("ports") or [] if not faces.get(str(p["name"]))]
    if gone:
        from meshpipeline.engines.bodyfit.internal import STAGING_FACT
        try:
            staged = json.loads((ws / STAGING_FACT).read_text()).get("openings") or {}
        except (OSError, ValueError):
            staged = {}
        of = {_surface_name(str(n)): o for n, o in staged.items() if isinstance(o, dict)}
        at = [c for n in gone if (c := ((of.get(n) or {}).get("opening") or {}).get("centroid") or (of.get(n) or {}).get("centroid"))]
        q["fatal"] = [*(q.get("fatal") or []), *(f"no face of the opening {n}" for n in gone)]
        q["fatal_points"] = [*(q.get("fatal_points") or []), *([float(v) for v in c[:3]] for c in at)]
        q["fatal_count"], q["mesh_ok"] = int(q.get("fatal_count") or 0) + len(gone), False
    return gone


def _openings_lost(case: Path) -> list[list[float]]:
    """Where the openings are that came back with no faces (engines/cfmesh/native.OPENINGS_LOST_FILE), in mm."""
    from meshpipeline.engines.bodyfit.internal import STAGING_FACT
    from meshpipeline.engines.cfmesh.native import OPENINGS_LOST_FILE
    try:
        lost = json.loads((case / OPENINGS_LOST_FILE).read_text())
        openings = json.loads((case / STAGING_FACT).read_text()).get("openings") or {}
    except (OSError, ValueError):
        return []
    at = [((o := openings.get(n) or {}).get("opening") or {}).get("centroid") or o.get("centroid") for n in lost]
    return [[1000.0 * float(x) for x in p] for p in at if p]


def _cell_limit() -> int:
    import meshpipeline.settings.policy as polcfg
    return int(polcfg.CELL_HARD_LIMIT)


#: the engineer's OpenFOAM routes through a part, by engine name (engines/cfd_engineer.THROUGH_A_PART)
INSIDE_ROUTES: dict[str, type[FoamCfd]] = {"snappy": SnappyInside, "cfmesh": CfMeshInside}


# ---------------------------------------------------------------------------------------------------- child side
def _places_built(facts: dict[str, Any], arrays: dict[str, Any], applied: list[dict[str, Any]], controls: list[dict[str, Any]],
                  scene: dict[str, Any]) -> None:
    """Each size asked on faces, on edges or in a region, as measured there, onto its row (the words and the bar of every
    size row: engineer/size_rows): in a region its cells and the wall in it, each said."""
    from meshpipeline.engineer.asked_places import SIDES, words
    from meshpipeline.engineer.mesh_facts import MeshFacts
    from meshpipeline.engineer.size_rows import words as size_words
    asked = [c for c in controls if c.get("op") == "size" and c.get("size_mm") and not _whole_wall(c.get("where"), scene)]
    mesh_facts = MeshFacts({**facts, "cfd": facts.get("cfd") or {}}, arrays) if asked else None
    for c in asked:
        row = next((r for r in applied if r.get("id") == c.get("id") and r.get("op") == "size" and r.get("done")), None)
        size = float(c["size_mm"])
        got = mesh_facts.sides_where_asked(c["where"], size) if row is not None and mesh_facts is not None else []
        if row is None or not got:
            continue
        said = [size_words(SIDES.get(g["of"], g["of"]) if len(got) > 1 else "", g["mm"], size, by=g["by"], where=words(g),
                           one_by_one=g["one_by_one"]) for g in got]
        off = max(got, key=lambda g: abs(g["mm"] - size))
        row.update(done=all(ok for _w, ok in said), asked={"size_mm": size}, built={"size_mm": round(off["mm"], 4)},
                   note=f"{row['note']};{'' if len(got) == 1 else ' '}{'; '.join(w for w, _ok in said)}")


def _layers_short(applied: list[dict[str, Any]], ws: Path, walls: list[str], want: int, C: Any) -> None:
    """Where the layers fell short, onto the row that asked for them: the wall's mesh faces with fewer than the `want` asked,
    from the one count on the mesh (engines/layer_walls.by_face), at the places they lie. `C`: the wall faces' centres in mm."""
    import numpy as np

    from meshpipeline.engines import layer_walls as LW
    row = next((r for r in reversed(applied) if r.get("op") == "layers" and r.get("asked")), None)
    counted = LW.by_face(ws, walls)
    if row is None or want <= 0 or counted is None or len(counted[0]) != len(C):
        return
    n = counted[0]
    X = np.asarray(C, float)[n < want]
    if not len(X):
        return
    # (faces side by side are one place: twice the usual distance from one of them to the next)
    places = [p for p, _on in PLACES.rows(X, 2.0 * PLACES.apart(X))]
    rows, rest = PLACES.told(places)
    row["short"] = {"faces": len(X), "of": len(n), "with_none": int((n <= 0).sum()), "places": len(places), "most_at": rows,
                    **({"the_rest": rest} if rest else {})}


def _by_wall(got: dict[str, dict[str, Any]], applied: list[dict[str, Any]]) -> None:
    """The CAD faces whose layers fell short (built_sizes.by_cad_face) onto the layers row, the worst first."""
    row = next((r for r in reversed(applied) if r.get("op") == "layers" and r.get("built")), None)
    low = sorted((f for f in got if got[f]["fewer_pct"] or got[f]["none_pct"]), key=lambda f: got[f]["layers"] / got[f]["of"])
    if row is None or not low:
        return
    row["walls"] = [{"face": f, **{k: v for k, v in got[f].items() if k not in ("area", "each")}} for f in low]
    row["note"] += ("; wall by wall: " + PLACES.words([f"{f} {got[f]['layers']:.3g} of {got[f]['of']}" for f in low])
                    + (f", all of them on the other {len(got) - len(low)}" if len(got) > len(low) else ""))


def finer_asked(job: dict[str, Any], scene: dict[str, Any]) -> list[dict[str, Any]]:
    """The places this build's commands size finer than the wall (engineer/asked_places), growing back at the growth set."""
    from meshpipeline.engineer import asked_places as AP
    from meshpipeline.engines.fea_engineer import build_growth
    controls = list(job.get("controls") or [])
    return AP.finer(controls, scene, build_growth(controls) - 1.0, wall=True)


def _layers_asked(job: dict[str, Any]) -> int:
    """The layers the whole wall was asked (0: none)."""
    return max((int(float(c.get("count") or 0)) for c in job.get("controls") or [] if c.get("op") == "layers"), default=0)


def _heights_asked(job: dict[str, Any]) -> tuple[float | None, float | None]:
    """The first layer's height (metres) and the growth the wall was asked; None for one not said."""
    said = [c for c in job.get("controls") or [] if c.get("op") == "layers" and c.get("count")]
    last = said[-1] if said else {}
    return (float(last["first_mm"]) * 1e-3 if last.get("first_mm") else None, float(last["growth"]) if last.get("growth") else None)


def _measure(job: dict[str, Any]) -> None:
    from meshpipeline.engineer import fluid_cells as FC
    from meshpipeline.engineer.routes.hexcore import _checkmesh_failed, _result, _wall_facts, downloads, redone_areas
    from meshpipeline.engines import layer_walls as LW
    from meshpipeline.engines.array_zip import save
    from meshpipeline.engines.bodyfit.polymesh_surface import read_boundary_patches
    from meshpipeline.engines.ground_plane import is_ground

    out = Path(job["out"])
    ws = out / "case"
    scene_path = Path(job["scene"])
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    engine = str(job.get("engine") or "")
    result: dict[str, Any] = {**_result(out), "ok": False, "engine": engine, "error": ""}
    result.setdefault("applied", [])
    result.setdefault("notes", [])
    ST.before_measuring(result)
    try:
        plan = json.loads((out / "plan.json").read_text())
        if not (ws / "mesh_quality.json").exists():
            # AN UNMEASURED CHECK IS NEITHER FAILED NOR PASSED (wave 7 cfd R4): with no checkMesh record the build is
            # not measured - it fails as unmeasured, as the hex core's does - never "checkMesh faults: 1"
            raise FileNotFoundError("checkMesh left no record (mesh_quality.json) for this build: it was not measured")
        q = json.loads((ws / "mesh_quality.json").read_text())
        patches = read_boundary_patches(ws / "constant" / "polyMesh")
        if plan.get("flow") == "internal" and _closed_openings(ws, plan, q, patches):
            write_json(ws / "mesh_quality.json", q)
        # (the ground a body stands on is a wall of the mesh and no part of the body: its cells are not the body's)
        walls = [p["name"] for p in patches if str(p.get("type") or "") == "wall" and not is_ground(p["name"], "wall")] \
            or [str(plan.get("wall") or "wall")]
        flat = plan.get("flat")
        n, (first, growth) = _layers_asked(job), _heights_asked(job)
        was = dict(q)
        LW.onto(q, ws, [{"name": w, "type": "wall"} for w in walls], asked=n, first_m=first, growth=growth)
        if q != was:
            # (the delivery reads this same count: the mesh is walked once)
            write_json(ws / "mesh_quality.json", q)
        if q.get("layers_requested"):
            plan = {**plan, "layers": q["layers_requested"], "first_m": first or q.get("layer_first_planned_m"),
                    "wall_name": LW.PART if len(walls) > 1 else walls[0]}
        facts, arrays = _wall_facts(ws, scene, scene_path.with_suffix(".npz"), walls, flat=flat)
        facts["finer"] = finer_asked(job, scene)
        kinds = {k: int(q[k]) for k in ("hexahedra", "prisms", "pyramids", "tetrahedra", "polyhedra") if q.get(k)}
        facts.update(kinds=kinds, elements=int(q.get("cells") or sum(kinds.values())), nodes=None, order=1,
                     engine=engine)
        facts["quality"] = {"metric": "OpenFOAM checkMesh (wall sizes measured on the wall faces)",
                            "min": None, "inverted": len(q.get("fatal") or []),
                            "max_non_ortho": q.get("max_non_ortho"), "max_skewness": q.get("max_skewness"),
                            "mesh_ok": bool(q.get("mesh_ok")), **_checkmesh_failed(ws / "log.checkMesh")}
        from meshpipeline.engineer.routes.built_sizes import built_box, by_cad_face, layers_onto, onto
        if (built := (q.get("layer_built") or {}).get("median_built")) is not None:
            _by_wall(layers_onto(facts, float(built), {} if flat is not None else by_cad_face(ws, q, walls, arrays["O"], scene), scene),
                     result["applied"])
            if flat is None:
                _layers_short(result["applied"], ws, walls, int(q.get("layers_requested") or 0), arrays["C"])
        onto(facts, result["applied"], case=ws, q=q, plan=plan, controls=list(job.get("controls") or []),
             scene_npz=scene_path.with_suffix(".npz"), arrays=arrays)
        FC.onto(facts, arrays, ws, flat=None if flat is None else int(flat))
        _places_built(facts, arrays, result["applied"], list(job.get("controls") or []), scene)
        facts["cfd"] = {"engine": engine, **({} if flat is None else {"model": f"2D, one cell deep along {'xyz'[int(flat)]}"}), "patches": [p["name"] for p in patches],
                        **LW.told(q)}
        if plan.get("flow") == "internal":
            # through a part: each opening as the delivered patch is, and the fluid the staging found
            from meshpipeline.engineer import fluid_fit
            from meshpipeline.engineer.routes.hexcore_internal import opening_facts
            from meshpipeline.engines.bodyfit.internal import staged_facts
            facts["cfd"].update(flow="internal", openings=opening_facts(ws, plan), fluid=staged_facts(ws))
            fluid_fit.onto(facts, ws)
        else:
            dmin, dmax = plan.get("domain_min") or [], plan.get("domain_max") or []
            facts["cfd"]["box_mm"] = [round(float(v) * 1e3, 3) for v in [*dmin, *dmax]]
            facts["cfd"].update(built_box(plan.get("reach_m") or {}, plan.get("ruler_m")))
        if foam_spot.of(list(job.get("controls") or [])):
            try:
                foam_spot.on_mesh(out, list(job.get("controls") or []), result["applied"], walls,
                                  foam_spot.wall_cell_mm(plan.get("configured") or {}) or 0.0, _layers_asked(job))
            except Exception as exc:  # noqa: BLE001 - said on its own; the mesh stands without it
                result["notes"].append(f"what the fix did on the mesh could not be measured ({type(exc).__name__}: {exc})"[:300])
        facts["downloads"] = downloads(ws)
        redone_areas(result, facts)
        save(out / "mesh_facts.npz", arrays)
        write_json(out / "mesh_facts.json", facts)
        result.update(ok=True, elements=facts["elements"], mesh_path=str(ws / "constant" / "polyMesh"),
                      facts_path=str(out / "mesh_facts.json"), arrays_path=str(out / "mesh_facts.npz"))
        result["notes"].append("checkMesh: " + ("Mesh OK" if q.get("mesh_ok") else "see the failed checks"))
        # what the mesher did by itself inside this build (a count drive, its own warnings)
        result["notes"] += [str(x) for x in q.get("told") or [] if str(x).strip()]
        result["notes"] += cfd_route(engine).told_by_the_mesher(ws)
    except Exception as exc:      # noqa: BLE001 - one bad build is reported, never fatal to the run
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        write_json(out / "result.json", result)


def main(argv: list[str]) -> int:
    verb, job_path = argv[1], argv[2]
    job = json.loads(Path(job_path).read_text(encoding="utf-8"))
    Path(job["out"]).mkdir(parents=True, exist_ok=True)
    if verb == "measure":
        _measure(job)
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
