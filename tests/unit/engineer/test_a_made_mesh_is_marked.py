# Responsibility: Verify the two marks in the folder of a build that say how far its mesh has come: made (nothing has read it yet) and
#   checked (everything but the trial solve), and that a build goes on from its own folder as from another one.
from __future__ import annotations

import json
import time

import pytest

from meshpipeline.engineer.routes import base, stands


def _build(folder, controls=()):
    (folder / "case" / "constant" / "polyMesh").mkdir(parents=True)
    (folder / "case" / "constant" / "polyMesh" / "owner").write_text("1")
    job = {"out": str(folder), "controls": list(controls)}
    (folder / "job.json").write_text(json.dumps(job))
    (folder / "result.json").write_text(json.dumps({"ok": False, "applied": [{"id": "c1"}]}))
    return job


class Route:
    module = "nothing"


@pytest.mark.parametrize("ends", [0, 9, "the worker"])
def test_the_mesh_is_marked_made_before_anything_reads_it(tmp_path, monkeypatch, ends):
    out = tmp_path / "builds" / "b1"
    _build(out)
    seen = []

    def child(module, args, **kw):
        seen.append(stands.is_made(out))
        if ends == "the worker":
            raise KeyboardInterrupt
        return ends, 1.0, "gone"
    monkeypatch.setattr(base, "run_child", child)
    if ends == "the worker":
        with pytest.raises(KeyboardInterrupt):
            stands.measured(Route(), out, time.monotonic(), 60.0)
    else:
        stands.measured(Route(), out, time.monotonic(), 60.0)
    assert seen == [stands.UNMEASURED]
    assert stands.is_made(out) == ("" if ends == 0 else stands.UNMEASURED)
    assert (stands.mesh_in(out) is None) == (ends == 0)


def test_a_build_goes_on_from_the_mesh_in_its_own_folder(tmp_path):
    out = tmp_path / "builds" / "b1"
    job = _build(out, [{"id": "c1", "op": "size"}])
    assert stands.standing(out, job) is None
    stands.made(out)
    assert stands.standing(out, job) == out
    # (another build that asks the same goes on from it too, one that asks something else does not)
    other = tmp_path / "builds" / "b2"
    assert stands.standing(other, {**job, "out": str(other), "controls": [{"id": "c7", "op": "size"}]}) == out
    assert stands.standing(other, {**job, "out": str(other), "controls": [{"id": "c1", "op": "layers"}]}) is None
    # (nor does the machine it was asked on make it another one, or a setting a later version has and nobody filled)
    asked = {**job, "out": str(other), "threads": 32, "a_new_choice": None, "state": {**(job.get("state") or {}), "a_new_one": False}}
    assert stands.standing(other, asked) == out
    assert stands.standing(other, {**asked, "a_new_choice": "finer"}) is None
    stands.go_on(out, out, {**job, "controls": [{"id": "c9", "op": "size"}]})
    assert (out / "case" / "constant" / "polyMesh" / "owner").is_file()
    assert json.loads((out / "result.json").read_text())["applied"] == [{"id": "c9"}]


def test_checked_is_on_disk_when_it_returns(tmp_path):
    stands.checked(tmp_path)
    assert (tmp_path / stands.CHECKED).is_file()


def test_a_build_that_ran_to_its_end_gives_the_same_again_for_the_same_commands_only(tmp_path):
    controls = [{"id": "c1", "op": "size", "size_mm": 4.0}]
    got = base.BuildResult(build_id="b1", ok=True, seconds=3.0, mesh_path="m", elements=7)
    stands.keep_end(tmp_path, got, controls)
    assert stands.ended(tmp_path, controls) == got
    assert stands.is_made(tmp_path) == stands.MEASURED
    assert stands.ended(tmp_path, [{**controls[0], "size_mm": 5.0}]) is None
    # (a machine that did not run it says nothing of it: it runs again)
    (tmp_path / stands.ENDED).unlink()
    stands.keep_end(tmp_path, base.BuildResult(build_id="b1", ok=False, seconds=0.0, ours=True, error="lost"), controls)
    assert stands.ended(tmp_path, controls) is None
