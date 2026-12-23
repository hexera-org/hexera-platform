# Responsibility: a record that outgrows its limit after a run of big meshes still answers: the part's reading and the arrays of the
#   mesh they have are kept first, and what is not kept is said as that.
# Boundaries: files on disk only; no mesh, no model, no store.
# Collaborates with: engineer/record.py (pack, repoint), engineer/mesh_facts.py (NotKept), engineer/session.py (_call).
from __future__ import annotations

import asyncio
import json
import tarfile

import pytest
from tests.unit.engineer import synthetic_parts as SP
from tests.unit.engineer.recorded import Recorded, checker_passes, reply, session

from meshpipeline.engineer import record as REC
from meshpipeline.engineer.mesh_facts import NOT_KEPT, MeshFacts, NotKept


def _record(folder, delivered="b2", builds=4):
    """A record of four builds with 40 bytes of arrays each, a read part and one picture."""
    for i in range(1, builds + 1):
        b = folder / "builds" / f"b{i}"
        b.mkdir(parents=True)
        (b / "mesh_facts.json").write_text("{}")
        (b / "mesh_facts.npz").write_bytes(b"x" * 40)
    for d in ("scene", "pictures"):
        (folder / d).mkdir()
    (folder / "scene" / "scene.json").write_text("{}")
    (folder / "scene" / "scene.npz").write_bytes(b"x" * 30)
    (folder / "pictures" / "L1.png").write_bytes(b"x" * 10)
    (folder / "session.json").write_text(json.dumps({"delivered": delivered, "builds": {
        f"b{i}": {"ok": True, "facts_path": f"/srv/a/builds/b{i}/mesh_facts.json", "arrays_path": f"/srv/a/builds/b{i}/mesh_facts.npz"}
        for i in range(1, builds + 1)}}))
    return folder


def _kept(folder, tmp_path, monkeypatch, room):
    numbers = sum(p.stat().st_size for p in folder.rglob("*") if p.is_file() and p.suffix == ".json")
    monkeypatch.setattr(REC, "MAX_BYTES", numbers + room)
    with tarfile.open(REC.pack(folder, tmp_path / "r.tgz")) as tar:
        return {n for n in tar.getnames() if n.endswith((".npz", ".png"))}, set(tar.getnames())


@pytest.mark.parametrize("room,arrays", [(200, {"b1", "b2", "b3", "b4"}), (150, {"b2", "b3", "b4"}), (75, {"b2"}), (35, set())])
def test_the_part_and_the_mesh_they_have_are_kept_first(tmp_path, monkeypatch, room, arrays):
    big, every = _kept(_record(tmp_path / "engineer"), tmp_path, monkeypatch, room)
    assert "scene/scene.npz" in big                       # (no message is answered without it)
    assert {n.split("/")[1] for n in big if n.startswith("builds/")} == arrays
    assert {f"builds/b{i}/mesh_facts.json" for i in range(1, 5)} <= every and "session.json" in every


def test_a_big_mesh_that_does_not_fit_takes_no_room_from_what_does(tmp_path, monkeypatch):
    here = _record(tmp_path / "engineer")
    (here / "builds" / "b2" / "mesh_facts.npz").write_bytes(b"x" * 5000)
    big, _every = _kept(here, tmp_path, monkeypatch, 120)
    assert "scene/scene.npz" in big and {"builds/b4/mesh_facts.npz", "builds/b3/mesh_facts.npz"} <= big
    assert "builds/b2/mesh_facts.npz" not in big


def test_a_part_whose_arrays_were_left_out_is_read_again(tmp_path):
    here = _record(tmp_path / "engineer")
    REC.repoint(here)
    assert (here / "scene" / "scene.json").exists()
    (here / "scene" / "scene.npz").unlink()               # (as a record stored before this kept it)
    REC.repoint(here)
    assert not (here / "scene").exists()


def test_a_look_at_a_mesh_whose_elements_are_not_kept_is_told_so_once_and_plainly(tmp_path):
    here = _record(tmp_path / "engineer")
    (here / "builds" / "b2" / "mesh_facts.npz").unlink()
    REC.repoint(here)
    s = json.loads((here / "session.json").read_text())
    assert s["builds"]["b2"]["arrays_path"] == ""
    with pytest.raises(NotKept):
        MeshFacts(s["builds"]["b2"]["facts_path"], s["builds"]["b2"]["arrays_path"])


def test_opus_is_told_so_by_the_tool_itself(tmp_path):
    eng = Recorded([reply(("look_mesh_sizes", {"build": "b1", "where": ["F1"]})), reply(("reply", {"message": "Not kept here."}))])
    s = session(tmp_path, SP.two_blocks(tmp_path), eng, checker_passes())
    (tmp_path / "gone").mkdir()
    (tmp_path / "gone" / "mesh_facts.json").write_text("{}")
    s.s["builds"]["b1"] = {"ok": True, "facts_path": str(tmp_path / "gone" / "mesh_facts.json"), "arrays_path": ""}
    s.s["delivered"] = "b1"
    asyncio.run(s.talk("how big are the elements on that face?"))
    told = [json.loads(m["content"]) for m in eng.requests[1][0] if m.get("name") == "look_mesh_sizes"]
    assert told == [{"refused": NOT_KEPT}]
