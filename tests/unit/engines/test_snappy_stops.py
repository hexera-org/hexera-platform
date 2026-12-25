# Responsibility: Verify that whatever ends a program of a snappyHexMesh run - a crash, no sign of life, no memory, an ending
#   with nothing left - is ONE stop: the step it was in, what happened in facts, the good steps kept; and that a run given one of
#   them goes on from it, making nothing good again (native, stages).
# Boundaries: the native runner with stand-in programs on its PATH that do what each real one leaves behind. No OpenFOAM.
from __future__ import annotations

import json
import shlex
from pathlib import Path

import pytest

from meshpipeline.contracts.mesh_execution import RC_INFRASTRUCTURE
from meshpipeline.engines.snappy import native as N
from meshpipeline.engines.snappy import stages as ST
from meshpipeline.engines.snappy.snappy_runner import CONTACT_LINE_FILE, _feature_extract_dict
from meshpipeline.sandbox import safe_exec

DICT = """castellatedMesh true; snap true; addLayers true;
geometry { wall.stl { type triSurfaceMesh; name wall; } }
castellatedMeshControls { features ( { file "wall.eMesh"; level 2; } ); }
addLayersControls { layers { wall { nSurfaceLayers 3; } } }
"""
#: what each stand-in does when it works: it writes its files, and its name into `ran`
MK = 'mk(){ mkdir -p "$1"; for f in points faces owner neighbour; do echo x > "$1/$f"; done; ' \
     'printf "1\\n(\\nwall { type wall; nFaces 0; startFace 0; }\\n)\\n" > "$1/boundary"; }\nran(){ echo "$1" >> ran; }\n'
WORKS = {
    "surfaceFeatureExtract": 'ran surfaceFeatureExtract; echo "End" > constant/triSurface/wall.eMesh; echo End',
    "blockMesh": "ran blockMesh; mk constant/polyMesh; echo End",
    "decomposePar": "ran decomposePar; for p in 0 1; do mk processor$p/constant/polyMesh; done; echo End",
    "mpirun": 'while [ "$1" != snappyHexMesh ] && [ "$1" != checkMesh ]; do shift; done; exec "$@"',
    "snappyHexMesh": """
[ -s constant/triSurface/wall.eMesh ] || { echo "--> FOAM FATAL IO ERROR:"; echo "Could not open wall.eMesh"; exit 1; }
on() { grep -q "$1 true" system/snappyHexMeshDict; }
k=0
for s in castellatedMesh snap addLayers; do
  on $s || continue
  [ "$STOP_AT" = $s ] && { echo "at work on $s"; eval "$STOP_HOW"; }
  ran $s; k=$((k+1)); for p in 0 1; do mk processor$p/$k/polyMesh; done
  echo "Writing mesh to time $k"; echo "Wrote mesh in = 1 s."
done
echo "Finished meshing without any errors"
""",
    "reconstructParMesh": "ran reconstructParMesh; mk constant/polyMesh; echo End",
    "createPatch": "ran createPatch; echo End",
    "checkMesh": 'ran checkMesh; echo "Mesh stats"; echo "    cells:            1000"; echo "Mesh OK."; echo End',
}
KILLED, HANGS, NOTHING, SAYS = ("kill -SEGV $$", "exec sleep 60", "exit 0",
                                'echo "--> FOAM FATAL ERROR:"; echo "cell 7 has no anchor"; exit 1')


@pytest.fixture
def run(tmp_path, monkeypatch):
    """A case and its stand-ins; run(tool="crash words", ...) runs the native runner with these programs changed."""
    monkeypatch.setattr(N, "_rank_count", lambda **_k: 2)
    real = safe_exec.run_guarded
    monkeypatch.setattr(N, "run_guarded", lambda *a, **k: real(*a, **{**k, "stall_s": 4.0, "poll_s": 0.2}))
    ws = tmp_path / "ws"
    (ws / "constant" / "triSurface").mkdir(parents=True)
    (ws / "system").mkdir()
    (ws / "system" / "controlDict").write_text("writeFormat ascii;\n")
    (ws / "system" / "snappyHexMeshDict").write_text(DICT)
    (ws / "system" / "surfaceFeatureExtractDict").write_text(_feature_extract_dict(["wall.stl"]))

    def go(stop_at: str = "", stop_how: str = "", **changed: str):
        folder = tmp_path / "bin"
        folder.mkdir(exist_ok=True)
        for name, body in {**WORKS, **changed}.items():
            (folder / name).write_text(f"#!/bin/bash\n{MK}{body}\n")
            (folder / name).chmod(0o755)
        rc = tmp_path / "bashrc"
        rc.write_text(f'export PATH="{folder}:$PATH" STOP_AT="{stop_at}" STOP_HOW={shlex.quote(stop_how)}\n')
        (ws / "ran").unlink(missing_ok=True)
        out = N._run_snappy_local(ws, bashrc=str(rc), timeout=60)
        return out, (ws / "ran").read_text().split() if (ws / "ran").exists() else []
    go.ws = ws
    return go


def _plan(ws: Path, stage: str) -> None:
    (ws / ST.PLAN).write_text(json.dumps({"from": stage, "areas": [], "close": False}))


@pytest.mark.parametrize(("how", "words"), [(KILLED, "SIGSEGV"), (HANGS, "no sign of life"), (NOTHING, "no whole mesh"),
                                            (SAYS, "cell 7 has no anchor")])
@pytest.mark.parametrize(("stage", "fault", "kept"), [("castellatedMesh", "castellated", []), ("snap", "snapped", ["castellated"]),
                                                      ("addLayers", "layered", ["castellated", "snapped"])])
def test_snappy_stopped_in_any_stage_is_a_stop_there_with_the_stages_before_it_kept(run, stage, fault, kept, how, words):
    out, _ran = run(stage, how)
    assert out["rc"] not in (0, None, RC_INFRASTRUCTURE) and out["fault_stage"] == fault and words in out["said"]
    assert out["stages_kept"] == kept
    # no mesh is handed over in its place: neither the background box nor the wall without its layers
    assert not (run.ws / "constant" / "polyMesh").exists() and not out.get("quality") and "kept_pass" not in out
    assert out.get("goes_on_from", {}).get("plan", {}).get("from") == (kept[-1] if kept else None)


@pytest.mark.parametrize("tool", ["surfaceFeatureExtract", "blockMesh", "decomposePar", "reconstructParMesh", "createPatch"])
@pytest.mark.parametrize(("how", "words"), [(KILLED, "SIGSEGV"), (HANGS, "no sign of life"), (NOTHING, "left no"),
                                            (SAYS, "cell 7 has no anchor")])
def test_a_program_round_snappy_that_stops_is_named_with_its_own_words(run, tool, how, words):
    if tool == "createPatch":
        (run.ws / "system" / "createPatchDict").write_text("x")
        how = how if how != NOTHING else "rm constant/polyMesh/boundary; exit 0"
    out, _ran = run(**{tool: how})
    assert out["rc"] not in (0, None, RC_INFRASTRUCTURE) and out["fault_stage"] == tool and words in out["said"], out["said"]
    after = tool in ("reconstructParMesh", "createPatch")
    assert out["stages_kept"] == (["castellated", "snapped", "layered"] if after else [])


def test_a_mesh_whose_parts_were_not_put_together_goes_on_from_its_layers(run):
    run(reconstructParMesh=KILLED)
    _plan(run.ws, "layered")
    out, ran = run()
    assert out["rc"] == 0 and ran == ["reconstructParMesh", "checkMesh"] and out["quality"]["cells"] == 1000


@pytest.mark.parametrize(("kept", "made"), [("castellated", ["snap", "addLayers"]), ("snapped", ["addLayers"])])
def test_a_good_stage_is_never_made_again_after_a_stop_nor_after_a_mesh_that_was_finished(run, kept, made):
    out, _ran = run()
    assert out["rc"] == 0 and out["stages_kept"] == ["castellated", "snapped"]      # (kept for a fix after the reviewer's look too)
    _plan(run.ws, kept)
    (run.ws / "constant" / "triSurface" / "wall.eMesh").unlink()          # (a build's own case is new: every run reads the edges)
    out, ran = run()
    assert out["rc"] == 0 and ran == ["surfaceFeatureExtract", *made, "reconstructParMesh", "checkMesh"]


@pytest.mark.parametrize("how", [KILLED, HANGS, NOTHING])
def test_a_mesh_whose_check_did_not_finish_stands_and_is_not_called_good(run, how, monkeypatch):
    from meshpipeline.engines.snappy import foam_exec
    real = safe_exec.run_guarded
    monkeypatch.setattr(foam_exec, "run_guarded", lambda *a, **k: real(*a, **{**k, "stall_s": 4.0, "poll_s": 0.2}))
    out, _ran = run(checkMesh=how)
    assert out["rc"] == 0 and out["not_checked"] and "quality" not in out
    assert (run.ws / "constant" / "polyMesh" / "owner").is_file() and not (run.ws / "mesh_quality.json").exists()
    assert out["stages_kept"] == ["castellated", "snapped"]


def test_a_check_out_of_memory_is_made_on_the_bigger_machine_with_the_mesh_as_it_lies(run, monkeypatch):
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.contracts.native_time import run_off_the_wall
    from meshpipeline.engines.snappy import foam_exec
    real, room = safe_exec.run_guarded, []

    def guarded(*a, **k):
        if not room:
            raise safe_exec.MemoryExpired(["checkMesh"], 60, used_gib=29.5, limit_gib=31.2)
        return real(*a, **k)
    monkeypatch.setattr(foam_exec, "run_guarded", guarded)
    out, _ran = run()
    assert out["rc"] == 0 and out["out_of_memory"] and out["used_gib"] == 29.5 and "29.5 of 31.2" in out["not_checked"]
    assert out["goes_on_from"]["plan"] == {"areas": [], "from": ST.FINISHED, ST.LIES_THERE: "layered"}
    first = [out]

    def once(_cap):
        if first:
            return first.pop()
        room.append(1)
        got, ran = run()
        assert ran == ["checkMesh"]                               # (nothing is made again)
        return got
    done = run_off_the_wall(run.ws, once, engine="snappy")
    assert done["rc"] == 0 and done["quality"]["cells"] == 1000 and "not_checked" not in done and "out_of_memory" not in done
    assert MM.read(run.ws)["where"] == "gce" and "went on from the finished mesh" in done["stage_words"]


def test_on_the_largest_machine_a_check_out_of_memory_is_told_with_its_number(run, monkeypatch):
    from meshpipeline.contracts import mesh_machine as MM
    from meshpipeline.engines.snappy import foam_exec

    def guarded(*_a, **_k):
        raise safe_exec.MemoryExpired(["checkMesh"], 60, used_gib=930.0, limit_gib=961.0)
    monkeypatch.setattr(foam_exec, "run_guarded", guarded)
    MM.write(run.ws, {"where": "gce", "machine": MM.CEILING.name})
    out, _ran = run()
    assert out["rc"] == 0 and "930" in out["not_checked"] and "out_of_memory" not in out and "goes_on_from" not in out


def test_a_step_of_our_own_that_breaks_is_a_stop_too(run, monkeypatch):
    monkeypatch.setattr(ST, "collect", lambda *_a, **_k: (_ for _ in ()).throw(ValueError("a list could not be read")))
    out, _ran = run()
    assert out["rc"] not in (0, None, RC_INFRASTRUCTURE) and out["fault_stage"] == ST.OWN and "a list could not be read" in out["said"]


def test_faults_are_never_put_on_layers_the_mesh_does_not_have(tmp_path):
    assert ST.at_fault(tmp_path, lambda *_a: True, fatal=False, skewed=5, last="snapped") == ("snapped", 5)
    assert ST.at_fault(tmp_path, lambda *_a: True, fatal=True, skewed=0, last="layered") == ("", 0)       # (nothing to compare with)


def test_the_line_where_the_body_meets_its_floor_is_the_case_s_own_and_is_read(run):
    """It is written with the case: no program has to leave it, and an edge file an earlier run left is still never taken for this one's."""
    (run.ws / "system" / "snappyHexMeshDict").write_text(
        DICT.replace("level 2; } )", f'level 2; }} {{ file "{CONTACT_LINE_FILE}"; level 4; }} )'))
    line, wall = (run.ws / "constant" / "triSurface" / n for n in (CONTACT_LINE_FILE, "wall.eMesh"))
    line.write_text("the line")
    out, _ran = run(snappyHexMesh=f"[ -s constant/triSurface/{CONTACT_LINE_FILE} ] || exit 1\n" + WORKS["snappyHexMesh"])
    assert out["rc"] == 0 and line.read_text() == "the line", out
    wall.write_text("an earlier run's")
    out, _ran = run(surfaceFeatureExtract=NOTHING)
    assert out["fault_stage"] == "surfaceFeatureExtract" and "wall.eMesh" in out["said"] and CONTACT_LINE_FILE not in out["said"]
    assert not wall.exists() and line.exists()


def test_the_last_words_of_a_run_are_words():
    assert ST.last_words("Layer addition iteration 0\n--------------------------\n") == "the last it did: Layer addition iteration 0"


STARS = "// " + "*" * 73 + " //"


@pytest.mark.parametrize(("spoil", "words"), [(": > processor1/{at}/polyMesh/points", "points is empty"),
                                              ("head -c 60 processor1/{at}/polyMesh/faces > f; mv f processor1/{at}/polyMesh/faces",
                                               "faces stops before its end")])
@pytest.mark.parametrize("when", ["as snappyHexMesh ended", "before the parts were put together"])
def test_one_cores_file_empty_or_cut_off_is_named_and_that_mesh_is_no_good_step(run, spoil, words, when):
    whole = WORKS["snappyHexMesh"].replace("done\necho", f"""  for p in 0 1; do for f in points faces owner neighbour; do
    printf '/*---- banner ----*/\\nFoamFile\\n1(7)\\n{STARS}\\n' > processor$p/$k/polyMesh/$f; done; done
done
echo""")
    assert whole != WORKS["snappyHexMesh"]
    if when == "as snappyHexMesh ended":
        out, _ran = run(snappyHexMesh=whole + spoil.format(at=3))
        assert out["fault_stage"] == "layered" and f"processor1/3/polyMesh/{words}" in out["said"]
    else:
        out, _ran = run(snappyHexMesh=whole, reconstructParMesh=f"{spoil.format(at='constant')}; echo '--> FOAM FATAL IO ERROR:'; "
                        "echo 'file: processor1/constant/polyMesh/points at line 0.'; exit 1")
        assert out["fault_stage"] == "reconstructParMesh" and "file: processor1/constant/polyMesh/points" in out["said"]
    assert out["rc"] not in (0, None) and out["stages_kept"] == ["castellated", "snapped"] and out["goes_on_from"]["plan"]["from"] == "snapped"
