# Responsibility: Guard the pipeline's step 6 for every program the product starts beside itself: it is started by one of the
#   shared runners, or stands in the short table below with what happens when it crashes, hangs, runs out of memory or writes
#   nothing; and whoever calls a runner does not lose its failure.
# Boundaries: reads the source (pipeline_source), runs nothing. An `if` that ignores a returned "it failed" is not seen here:
#   only what is raised, and an exit code thrown away, can be told from the source.
"""THE PIPELINE (approved 22 Dec 2026), step 6: a step that fails stops the build there, whatever the reason - bad cells, a
crash, a hang, out of memory, nothing written - and Opus is asked. Code never works around a failure by itself.

The tables only shrink. A new start, or a new `except` that loses a runner's failure, fails the test: use a runner and let the
failure through. A row that matches nothing any more fails too: take it out. Lines are not named, so code may move."""
from __future__ import annotations

import ast

import pytest
from tests.unit.engineer import pipeline_source as PS

BASE = "meshpipeline.engineer.routes.base"
#: the runners: each stops its program only when it goes quiet, ends all it started, and says how it ended (run_child and
#: run_watched by the exit code they return, run_step and run_guarded by an exception as well)
RUNNERS = {f"{BASE}.run_child", f"{BASE}.run_watched", "meshpipeline.engines.watched_step.run_step",
           "meshpipeline.sandbox.safe_exec.run_guarded"}
#: where the runners start their programs
RUNS = {("engineer.routes.base", "_here"), ("engines.watched_step", "run_step"), ("sandbox.safe_exec", "run_guarded")}
RULE = "the_pipeline.md, step 6: a step that crashes, hangs, runs out of memory or writes nothing stops the build there and Opus is asked"

#: a colleague's own code: called, never edited here. A repair that does not come back is "not repaired", said on its card.
NOT_OURS = "cad.repair."

#: (module, function) -> what happens when that program crashes, hangs, runs out of memory or writes nothing
ALLOWED: dict[tuple[str, str], str] = {
    # -- steps of a build: the failure goes up as an exception or as words
    ("cad.alpha_wrap.watched", "run_child"): "a runner of its own (quiet or crawling: stopped, never by a clock); how it ended comes back as ChildOutcome",
    ("cad.alpha_wrap.inside", "_run_inside_watched"): "handed to that runner with a memory limit; crash, memory and quiet come back as why",
    ("cad.midsurface", "run_bounded"): "ends 'error' or 'timeout' (quiet), never an answer; extract_file makes a stop of it (stopped_at), asked in shell_run.read_walls",
    ("cad.midsurface", "run_warm"): "as run_bounded, in a process kept for the next reading",
    ("cad.two_skins", "fork_call"): "raises Stalled or ValueError; a wall not made so is a stop at that wall",
    ("cad.shell_fuse", "troubled_pairs"): "it looks for the pair of faces a join fails on: a process that dies or hangs IS the answer",
    ("engines.gmsh.fea_parallel2d", "mesh_surfaces"): "a worker that wrote nothing: raised, naming its faces; a hang is seen by the build's own runner",
    ("engines.gmsh.fea_region_tools", "_fill_made"): "crash, limit or nothing written come back as why the place was not filled",
    ("engines.gmsh.shell_adapter", "_mesh_shell_child"): "a face it hangs on is a stop at that face; a crash or quiet is raised to the sheet's stop",
    ("engines.shell_spot", "_apart"): "crash or quiet come back as words to the fix that asked for it",
    ("engines.build_machine", "run_job"): "run_child's far side: the exit code goes home, and it is run_child that watches and stops it",
    ("sandbox.picture_jail", "run"): "the locked box for Opus's script: how it ended comes back to Opus as the script's own error",
    # -- the same work shared among processes: a piece whose process died is made in the caller, where it raises if it can't be
    ("cad.fork_map", "fork_map"): "the pieces of a dead worker are made here by the same function, and raise here",
    ("engines.gmsh.shell_by_part", "fork_map"): "the pieces of a dead worker are made here by the same function, and raise here",
    ("cad.fea_joins", "_spawned"): "None: all pairs are measured here; a pair not measured stands in the record as unmeasured",
    ("engines.radius_chords", "cast_all"): "the points of a dead worker are cast here",
    ("engines.bodyfit.prism_layers", "_gap_limits"): "raises; a worker killed from outside leaves the stage quiet, and its runner (run_step) stops it",
    ("engines.fea_size_field", "_Pool.__init__"): "a dead worker's answer raises in the sizing that asked",
    ("engines.fea_writers", "start_all"): "the file is taken away and its row says the writer stopped",
    # -- finishing: the mesh made stands, and the record says the pass was not made
    ("engines.fea_mmg", "remesh"): "an improving pass on a made volume: it stays as it was, the row says why",
    ("engines.gmsh.shell_adapter", "_bounded"): "an improving pass on a made sheet: it stays as it was, the record says why",
    ("engines.gmsh.shell_adapter", "_Beside.__init__"): "a candidate made beside the first mesh: one that dies is made in its turn or noted as not made",
    ("engines.gmsh.shell_quadqs", "remesh.guarded"): "an improving pass on made faces: they stay as they were, the record says why",
    ("engines.shell_run", "_ps"): "reads the processor time of a process; no reading is no reading",
    # -- before a build: the file is read or checked, and a reading that failed is said
    ("cad.bounded_steps", "_one_child"): "every step ends FINISHED, ERROR, TIME or STOPPED with its words",
    ("cad.fluid_volume", "run_bounded"): "the check before the card: {'error': why}",
    ("cad.iges_read", "trial_read"): "it tries whether reading the file crashes: a crash is the answer, in words",
    ("engineer.gmsh_facts", "_split_tried"): "a triangle file gmsh cannot split into faces is read as one face; the part's facts say so and why",
    ("cad.fork_map", "beside"): "a card before the join: without it the first card comes after the join, and the log says why",
    ("cad.beside", "Beside.__init__"): "no answer: the caller does the same reading itself",
    # -- measures and versions beside the mesh
    ("engines.cad_shape", "nearest"): "only in the measure's own process (cad_gap.read_build): a worker that dies ends it at once, and that is told",
    ("engines.passage", "_bounded"): "raises; the measure is missing in the record, the mesh stands",
    ("engines.determinism", "_netgen_version"): "a version number for the record",
    ("engines.snappy.native", "_foam_version"): "a version number for the record",
    ("cad.alpha_wrap.watched", "program_version"): "a version number: 0 is read as an old program",
    ("engines.model_check", "run_ccx"): "CalculiX on a finished analysis model: {'ran': False, 'why': ...}",
    ("engines.product_mesh_check", "_run_child"): "a lab check only tests run: crash, limit and exit code are its result",
    # -- pictures, files to look at, and the job itself
    ("application.repair_viewer", "_build_in_child"): "the picture of a repaired part: without it the card has no picture",
    ("render.stage_views", "_read_msh_apart"): "the picture of a step: raises UnreadableMesh, the step says it has none",
    ("runtime.drawing_child", "programs"): "a picture for Opus or the chat raises PictureFailed; a part's reading (runtime.reading_child) is "
                                           "asked for again, and what it had read stays",
    ("sandbox.render_child", "ChildRenderSession.start"): "the reviewer's pictures: raises ReviewRenderError",
    ("sandbox.capture", "SessionCapture.assemble_video"): "the old review video (feat/clean-docs takes it out)",
    ("agents.builder.tools.research", "run_python"): "a small calculation the older builder asks for: its error is its answer",
    ("application.lease_keeper", "start"): "keeps the job's place in the queue, meshes nothing",
}

#: Starts whose failure code works round by itself, or that nothing uses any more: (what happens, who takes it out). Must be empty.
KNOWN_OPEN: dict[tuple[str, str], tuple[str, str]] = {
    ("engines.bodyfit.local_rework", "fill"): (
        "a fill that crashes, or runs past a clock of 300 s, is followed by the next filler of FILL_TRIES, started by code", "a10cb870df50a3356"),
    ("cad.midsurface", "_join_general_bounded"): (
        "a join of the mid-faces that stands still is made a second time round those faces by code, then left out; told, not asked", "ab11bd4a864d4897d"),
    ("engines.gmsh.shell_region_tools", "_gmsh_fill"): (
        "a fill that fails, or runs past a clock of 15 s, is followed by gmsh's next method, started by code", "ab11bd4a864d4897d"),
    ("engines.gmsh.shell_region_tools", "_graded_fill"): (
        "a fill that fails, or runs past a clock, is followed by up to two other methods of gmsh, started by code", "ab11bd4a864d4897d"),
    ("engines.gmsh.shell_quadqs", "_forked_now"): (
        "a crash or hang of the quad mesher on no face it named: started again by code with its clean-up of cavities off, then with all of it off",
        "ab11bd4a864d4897d"),
    ("engines.shell_run", "_fork"): (
        "thick regions kept solid: when that mesh fails, the all-sheet mesh is delivered in its place by code; told, not asked", "ab11bd4a864d4897d"),
    ("engines.gmsh.shell_adapter", "run_following"): (
        "a sheet run stopped by a clock (cap_s) though it moves; only the old shell_machine starts it; feat/clean-fea takes both out",
        "aaf530a94567f5797"),
    ("engines.fea_tetwild", "run_part"): ("nothing calls it any more; feat/clean-docs takes the file out", "a76043c84ff3e586a"),
}


def _starts() -> list[PS.Place]:
    return [p for p in PS.starts() if not p.module.startswith(NOT_OURS)]


def test_every_child_program_goes_through_a_runner():
    found = _starts()
    assert RUNS <= {p.key for p in found}, "a runner no longer starts its program where it did: put its place into RUNS"
    new = [str(p) for p in found if p.key not in RUNS and p.key not in ALLOWED and p.key not in KNOWN_OPEN]
    assert not new, (
        "a program is started past the shared runners, so nobody is told when it crashes, hangs or runs out of memory:\n  "
        + "\n  ".join(new) + "\nStart it with engineer/routes/base.run_child or run_watched, or engines/watched_step.run_step, and let "
        f"its failure through.\nThe rule: {RULE}.")


def test_the_table_of_child_programs_only_shrinks():
    there = {p.key for p in _starts()}
    gone = sorted(k for k in {**ALLOWED, **KNOWN_OPEN} if k not in there)
    assert not gone, f"these start nothing any more: take their rows out of ALLOWED or KNOWN_OPEN: {gone}"
    assert not set(ALLOWED) & set(KNOWN_OPEN)
    assert all(len(v) > 20 for v in ALLOWED.values()) and all(what and who for what, who in KNOWN_OPEN.values())


# ------------------------------------------------------------------------------------------------- who calls a runner
#: (module, function, what it calls) -> why the failure is not lost though the `except` says nothing
QUIET: dict[tuple[str, str, str], str] = {
    ("engineer.cad_gap", "_reference", "_fine_file"): "the light surface stands in, and the measure says so with its own error",
    ("engineer.cad_gap", "prepare.make", "_fine_file"): "a head start only: the measure makes the file itself, or says it could not",
    ("engineer.cfd_cut", "Cutter.__call__", "fine_cad"): "the light surface stands in, and the picture says so",
    ("cad.face_names", "read_named_faces_guarded", "run_guarded"): "the file's own face names: every face keeps its number",
    ("cad.face_names", "record_for_staging", "read_named_faces_guarded"): "the file's own face names: every face keeps its number",
    ("cad.fea_assembly", "read_body_names", "run_guarded"): "the file's own part names: every part keeps its number",
    ("cad.fea_assembly", "measure_assembly", "read_body_names"): "the file's own part names: every part keeps its number",
    ("engines.fea_driver", "prepare_assembly", "read_body_names"): "the file's own part names: every part keeps its number",
    ("engines.fea_plan_options", "bounded", "run_guarded"): "the older planner's sizing, never on a part of Opus's (opus_run.never_on_opus)",
    ("engines.bodyfit.local_rework", "_start_check.run", "check_mesh"): "the check of the mesh before the change: its numbers are missing, and said",
    ("engines.cad_fidelity", "_restaged", "stage_internal_surface"): "a measure on a finished mesh: said as not measured",
    ("engines.snapgrid.native", "export_volume", "_run"): "a file the reviewer cuts pictures from",
}

#: the same, where the failure IS lost or worked round: (what happens, who takes it out). Must be empty in the end.
QUIET_OPEN: dict[tuple[str, str, str], tuple[str, str]] = {
    ("engines.fea_driver", "_plain_solids_in_mm", "staged_mm_per_unit"): (
        "loose faces are sewn in metres only when the part's size could not be read: only the log says so", "a8775567bdfe437eb"),
    ("engines.vmtk.vmtk_runner", "export_openfoam_case", "run_guarded"): (
        "the OpenFOAM case was not written: only the log says so; goes with VMTK", "a3e9305e76f2ff6e0"),
}

#: calls that throw the runner's exit code away: what is read in its place
CODE_NOT_READ: dict[tuple[str, str], str] = {
    ("engineer.cad_gap", "_fine_file"): "the file it writes; none is noted, and the measure says it used the light surface",
    ("engineer.routes.hexcore", "HexCore._plan_first"): "result.json; without it the build plans once more and stops with the reason",
    ("cad.fluid_volume", "run_bounded"): "the file it writes; none is {'error': why}",
}


@pytest.fixture(scope="module")
def runner_calls():
    """Every call of a runner, and of every function a runner's failure passes through on its way up."""
    return PS.reached(RUNNERS, "engines", "engineer", "cad")[0]


def _lost(calls) -> dict[tuple[str, str, str], str]:
    got = {}
    for s, call, name in calls:
        for h in PS.round_it(s, call):
            if PS.swallows(s, h):
                key = (s.module, s.name_of(call), name.rsplit(".", 1)[-1])
                got[key] = str(PS.Place(s.module, s.name_of(call), f"its `except` says nothing of a failure of {key[2]}", h.lineno))
    return got


def test_nobody_loses_the_failure_of_a_runner(runner_calls):
    assert len(runner_calls) > 100, "the calls of the runners are not found any more: pipeline_source.reached reads them wrongly"
    lost = _lost(runner_calls)
    new = [words for key, words in lost.items() if key not in QUIET and key not in QUIET_OPEN]
    assert not new, ("a step that crashed, hung or ran out of memory is lost on its way to Opus:\n  " + "\n  ".join(new)
                     + f"\nRaise it, write the stop, or put it in words into the build's result.\nThe rule: {RULE}.")
    gone = sorted(k for k in {**QUIET, **QUIET_OPEN} if k not in lost)
    assert not gone, f"these lose nothing any more: take their rows out of QUIET or QUIET_OPEN: {gone}"


def test_nobody_throws_the_exit_code_of_a_runner_away(runner_calls):
    thrown = {}
    for s, call, name in runner_calls:
        if name in RUNNERS and isinstance(s.up.get(call), ast.Expr):
            at = PS.Place(s.module, s.name_of(call), f"the exit code of {name.rsplit('.', 1)[-1]} is thrown away", call.lineno)
            thrown[at.key] = str(at)
    new = [words for key, words in thrown.items() if key not in CODE_NOT_READ]
    assert not new, ("a program's end is not looked at, so its crash or hang goes unnoticed:\n  " + "\n  ".join(new)
                     + f"\nRead the exit code and tell the failure.\nThe rule: {RULE}.")
    gone = sorted(k for k in CODE_NOT_READ if k not in thrown)
    assert not gone, f"these read the exit code now: take their rows out of CODE_NOT_READ: {gone}"


# ------------------------------------------------------------------------------------------------- the FEA routes' own steps
FEA = ("engineer.routes.gmsh_fea", "engineer.routes.sheet_fea", "engineer.routes.plane_fea", "engineer.gmsh_prep")
#: the steps of gmsh that make or change the mesh or the part, run inside the build's own program
STEP = r"^gmsh\.model\.(mesh\.(generate|refine|setOrder|recombine|optimize|classifySurfaces|createGeometry)|occ\.(fragment|fuse|cut|healShapes|importShapes))$"
#: as QUIET, for a step of gmsh inside an FEA route
STEP_QUIET: dict[tuple[str, str, str], str] = {
    ("engineer.gmsh_prep", "Prepared.take", "importShapes"): "the part kept from the last build: read and prepared again from the CAD, where a failure is raised",
}
STEP_OPEN: dict[tuple[str, str, str], tuple[str, str]] = {}


def test_no_fea_step_fails_in_silence():
    import re
    lost, seen = {}, 0
    for s in PS.sources("engineer"):
        if s.module not in FEA:
            continue
        for call in s.calls:
            name = s.full(call.func)
            if not re.match(STEP, name):
                continue
            seen += 1
            for h in PS.round_it(s, call):
                if PS.swallows(s, h):
                    key = (s.module, s.name_of(call), name.rsplit(".", 1)[-1])
                    lost[key] = str(PS.Place(s.module, s.name_of(call), f"its `except` says nothing of a failure of {name}", h.lineno))
    assert seen, "gmsh's steps are not found any more in the FEA routes: STEP or FEA names them wrongly"
    new = [words for key, words in lost.items() if key not in STEP_QUIET and key not in STEP_OPEN]
    assert not new, ("a step of an FEA build fails and nobody is told:\n  " + "\n  ".join(new)
                     + f"\nRaise it, or write the stop.\nThe rule: {RULE}.")
    gone = sorted(k for k in {**STEP_QUIET, **STEP_OPEN} if k not in lost)
    assert not gone, f"these are told now: take their rows out of STEP_QUIET or STEP_OPEN: {gone}"


# ------------------------------------------------------------------------------------------------- what is still open
@pytest.mark.xfail(strict=True, reason="places where code still works round a failure, with their owners: see the message")
def test_nothing_is_open():
    """Stays in every run as an expected failure while a row stands in one of the open tables; once they are empty this test
    passes, which strict turns into a failure: take the mark and the tables out then."""
    rows = [f"{'.'.join(k)}: {what} (owner {who})" for t in (KNOWN_OPEN, QUIET_OPEN, STEP_OPEN) for k, (what, who) in t.items()]
    assert not rows, "still open:\n  " + "\n  ".join(rows) + f"\nThe rule: {RULE}."
