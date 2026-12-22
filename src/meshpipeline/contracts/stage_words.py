# Responsibility: THE MESHER'S STAGES IN PLAIN WORDS: what each stage key the mesher reports is called to the user and
#   which kind of work (step) it belongs to, and the words for a stage the table does not know.
# Boundaries: a table and its lookup; it reads only its argument.
# Collaborates with: contracts/narration.py (which re-exports it and narrates the stages), application/build_graph.py
#   (each mesher step's words), application/build_ledger_record.py (the kind of each step).
from __future__ import annotations

#: The kinds of work a step row can be. Each has its own status icon in the UI; "say" is a commentary line.
KINDS = ("read", "measure", "plan", "refine", "layer", "fill", "check", "export", "machine", "say")

#: What the running mesher is doing, by the stage key engines/mesher_stage and runtime/mesh_runner report.
#: The user reads THESE words, never the mesher's own label: those name tools and phases ("castellating").
#: THE KIND IS THE STEP (owner, 6 Dec: one format on every route): "Creating the mesh" shows the same five steps for
#: every mesher, and the kind says which one a stage is part of (apps/console/public/static/js/core/run_format.KIND_STEP): machine = getting
#: the machine ready, read/measure/refine = meshing the surface, fill = filling the volume, layer = boundary layers,
#: check/export = improving the elements. A mesher that fills before it snaps (snappy) keeps its snap in the fill.
STAGES: dict[str, tuple[str, str]] = {
    "uploading":    ("machine", "Sending your part to the mesh machine"),
    "starting":     ("machine", "Getting the mesher ready"),
    "background":   ("fill",    "Laying out the starting cells"),
    "features":     ("measure", "Finding the sharp edges"),
    "castellating": ("fill",    "Refining the cells around your part"),
    "octree":       ("fill",    "Sizing the cells around your part"),
    "sizing":       ("refine",  "Setting the element sizes"),
    # the FEA engineer's gmsh build, read from its own log (engines/mesher_log): its first stage
    "edges":        ("refine",  "Meshing the edges"),
    "snapping":     ("fill",    "Fitting the cells to your surfaces"),
    "surface":      ("refine",  "Meshing the surfaces"),
    "layers":       ("layer",   "Building boundary layers"),
    "cells":        ("fill",    "Filling the volume"),
    "volume":       ("fill",    "Filling the volume"),
    "optimising":   ("check",   "Improving the elements"),
    "improving":    ("check",   "Improving cell quality"),
    "curving":      ("check",   "Curving the elements onto the surface"),
    "balancing":    ("check",   "Finishing up"),
    "splitting":    ("machine", "Splitting the work across processors"),
    "joining":      ("check",   "Joining the pieces back together"),
    # RUN-10: the faster machine could not be started, so the run went to the standard one (cloud_run_client)
    "machine_fallback": ("machine", "The faster machine was not available, so it meshes on the standard one"),
    # RUN-10: the fastest machine could not be started, so the run went to the next fast one (cloud_run_client)
    "machine_fallback_vm": ("machine", "The fastest machine was not available, so it meshes on another fast one"),
    "patches":      ("export",  "Naming the boundaries"),
    "checking":     ("check",   "Checking the cells"),
    "returning":    ("export",  "Sending the finished mesh back"),
    # fTetWild's stages (engines/fea_tetwild): its fill, its improvement rounds, its face names. No product route runs a
    # fTetWild fill since the FEA ladder's last rung (LAD-fea-9) went on 20 Dec; the CAD repair runs only its binary
    "ftetwild":           ("fill",   "Filling the volume a second way"),
    "ftetwild_improving": ("check",  "Improving the elements, round by round"),
    "ftetwild_sizing":    ("check",  "Refining the elements to the sizes asked for"),
    "ftetwild_faces":     ("export", "Naming the faces after your CAD"),
    # the hex core's own steps, which it notes itself (engines/mesher_stage.note; engines/bodyfit/runner)
    "wall":         ("refine",  "Meshing the wall"),
    "wall_mend":    ("refine",  "Mending the wall"),
    "wrap":         ("refine",  "Wrapping the part in a clean wall"),
    "cubes":        ("fill",    "Filling the core with cubes"),
    "fill_again":   ("fill",    "Filling again, with the layers eased where they stopped"),
    # the FEA mesher's last two steps (engines/gmsh/fea_adapter)
    "settling":     ("check",   "Checking the curved elements"),
    "writing":      ("export",  "Writing the solver files"),
    # the shell and surface route's own steps, which its run notes itself (engines/shell_progress): a step with its
    # own numbers carries its own line ("First mesh done: 9,412 elements, 96% quads"); these are the words without
    "midsurface":    ("measure", "Making the mid-surface"),
    "shell_faces":   ("refine",  "Meshing the faces"),
    "shell_first":   ("refine",  "First mesh done"),
    "shell_trying":  ("refine",  "Trying other ways to mesh the faces"),
    "shell_better":  ("check",   "A better mesh is kept"),
    "shell_more":    ("check",   "Using the time left for more quality passes"),
    "shell_quality": ("check",   "Improving the elements"),
    "shell_local":   ("machine", "Meshing on this machine"),
    "shell_thick":   ("fill",    "Finishing the thick regions as solid elements"),
    # AILOOP-11: the AI tidy of the finished shell (engines/shell_ai_loop): "Looking at 12 areas", "Area 4 of 12: ..."
    "shell_tidy":    ("check",   "Tidying the mesh"),
}
#: A stage key this table does not know still narrates - as plain meshing, never as its raw label.
UNKNOWN_STAGE = ("fill", "Meshing your part")


def stage_words(key: str) -> tuple[str, str]:
    """(kind, words) for a mesher stage key, never the mesher's own label."""
    return STAGES.get(str(key or "").strip().lower(), UNKNOWN_STAGE)


__all__ = ["KINDS", "STAGES", "UNKNOWN_STAGE", "stage_words"]
