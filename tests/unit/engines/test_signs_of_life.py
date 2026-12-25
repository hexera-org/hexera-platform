# Responsibility: test a quiet mesher step - its own code leaves marks while it gets on, none while it goes round or hangs; the few crooked places of a fill put right where they are.
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest

from meshpipeline.engines import signs_of_life as SL
from meshpipeline.engines.bodyfit import runner as R


def _module(tmp_path: Path, text: str) -> str:
    """A step of ours: a file under a folder called meshpipeline, which leaves its marks."""
    p = tmp_path / "meshpipeline" / "step.py"
    p.parent.mkdir()
    p.write_text(text)
    return str(p)


HEAD = ("import sys, time\nfrom meshpipeline.engines.signs_of_life import leave_marks\n"
        "leave_marks(sys.argv[1], 'iP', every_s=0.05)\n")


def test_a_step_that_gets_on_leaves_marks_and_one_that_goes_round_leaves_no_more(tmp_path):
    import os
    prog = _module(tmp_path, HEAD + "def a():\n    time.sleep(0.4)\ndef b():\n    time.sleep(0.4)\na()\nb()\n"
                   "end = time.time() + 1.0\nwhile time.time() < end:\n    time.sleep(0.01)\n")
    env = {**os.environ, "PYTHONPATH": str(Path(SL.__file__).parents[2])}
    subprocess.run([sys.executable, prog, str(tmp_path)], check=True, env=env)
    lines = (tmp_path / SL.FILE).read_text().splitlines()
    assert any(" a:" in x for x in lines) and any(" b:" in x for x in lines)
    # the loop at the end is a second of the run: its two or three lines are new once, not at each look
    assert len(lines) <= 6


def test_our_own_code_that_goes_round_the_same_lines_says_that_it_computes_and_gmsh_does_not(tmp_path):
    env = {**os.environ, "PYTHONPATH": str(Path(SL.__file__).parents[2])}
    head = HEAD.replace("every_s=0.05", "every_s=0.05, still_s=1.0")
    loop = "def work(s):\n    end = time.time() + s\n    while time.time() < end:\n        pass\n"
    wait = "def work(s):\n    time.sleep(s)\n"
    gmsh = tmp_path / "lib" / "gmsh.py"
    gmsh.parent.mkdir()
    gmsh.write_text("import time\n" + loop)
    said = {}
    for name, text in (("ours", loop + "work(5)\n"), ("waits", wait + "work(5)\n"),
                       ("gmsh", f"sys.path.insert(0, {str(gmsh.parent)!r})\nimport gmsh\ngmsh.work(5)\n")):
        d = tmp_path / name
        d.mkdir()
        subprocess.run([sys.executable, _module(d, head + text), str(d)], check=True, env=env)
        said[name] = [x for x in (d / SL.FILE).read_text().splitlines() if "still computing after" in x]
    assert len(said["ours"]) >= 2 and "work:" in said["ours"][0], said
    assert not said["waits"] and not said["gmsh"], said


def test_the_file_of_marks_is_watched_for_every_stage(tmp_path):
    for stage in ("surface", "isurface", "iP", "P", "iB"):
        assert tmp_path / SL.FILE in R.stage_outputs(tmp_path, stage)


def test_a_mark_never_ends_a_stage(tmp_path):
    stop = SL.leave_marks(tmp_path / "no such folder", "iP", every_s=0.01)
    time.sleep(0.05)
    stop.set()


def test_the_few_crooked_places_are_straightened_and_the_boundary_stays(tmp_path):
    from meshpipeline.engines.bodyfit import straighten as ST
    spatial = pytest.importorskip("scipy.spatial")
    g = np.stack(np.meshgrid(*[np.arange(6.0)] * 3, indexing="ij"), -1).reshape(-1, 3)
    rng = np.random.default_rng(3)
    inside = ((g > 0) & (g < 5)).all(axis=1)
    X = g + np.where(inside[:, None], rng.uniform(-0.12, 0.12, g.shape), 0.0)
    tets = spatial.Delaunay(X + rng.uniform(-1e-6, 1e-6, X.shape)).simplices
    vol = np.abs(ST._volumes(X[tets]))
    tets = tets[vol > 1e-3]
    p = X[tets]
    turn = ((p[:, 1] - p[:, 0]) * np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 0])).sum(1) < 0
    tets[turn] = tets[turn][:, [0, 2, 1, 3]]
    before = np.degrees(np.arccos(ST.face_cosines(X, tets, ST.neighbours(tets)).min()))
    bar = before - 8.0
    X2, rec = ST.straighten(X, tets, bar_deg=bar)
    after = np.degrees(np.arccos(ST.face_cosines(X2, tets, ST.neighbours(tets)).min()))
    assert rec["before"] == round(before, 2) and rec["after"] == round(after, 2)
    assert after < before and rec["bad_after"] < rec["bad_before"]
    nb = ST.neighbours(tets)
    edge = np.unique(np.concatenate([tets[nb[:, i] < 0][:, ST._FACES[i]].ravel() for i in range(4)]))
    assert np.array_equal(X2[edge], X[edge])
    assert (ST._volumes(X2[tets]) > 0).all()
    # nothing past the bar: nothing moves
    X3, rec = ST.straighten(X, tets, bar_deg=before + 1.0)
    assert np.array_equal(X3, X) and rec["moved"] == 0


def test_the_user_is_told_what_the_fill_does_from_gmshs_own_lines(monkeypatch):
    from meshpipeline.contracts.narration import plain
    from meshpipeline.engines.bodyfit import heard as H
    said = [("Info    : Recovering 129950 missing facet(s)", "Fitting the fill to the layers and the outer cells"),
            ("Info    : Tetrahedrizing 208334 nodes...", "Fitting the fill to the layers and the outer cells"),
            ("Info    : It. 57500 - 57203 nodes created - worst tet radius 1.41 (nodes removed 0 3)",
             "Filling the volume: 57,203 points placed"),
            ("Info    : Delaunay of      26060 points on   4 threads - mesh.nvert: 208334",
             "Filling the volume: 208,334 points placed"),
            ("Info    : Improving      74451 tet. on   4 thrd (S & ER)", "Improving the fill: 74,451 cells to look at"),
            ("Info    : 25344 edge swaps, 1604 node relocations (volume = 1.58e+06): worst = 0 / average = 0.70",
             "Improving the fill's cells")]
    for line, words in said:
        assert H.doing(line) == words and plain(words) == words
    assert H.doing("\n".join(line for line, _w in said)) == said[-1][1]        # the last one said is what it does now
    assert H.doing("Info    : 1671163 nodes 4167973 elements") == ""

    class Gmsh:
        class option:
            getNumber = staticmethod(lambda _k: 4.0)
            setNumber = staticmethod(lambda _k, _v: None)
    told: list[str] = []
    monkeypatch.setattr(H, "tells", told.append)
    with H.heard(Gmsh) as out:
        os.write(1, said[2][0].encode() + b"\n")
        while b"nodes created" not in out.text.encode():
            time.sleep(0.01)
        os.write(1, said[4][0].encode() + b"\n")
    assert told == [said[2][1]]                 # (at most one a TELL_EVERY_S)
