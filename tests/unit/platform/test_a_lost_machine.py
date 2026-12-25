# Responsibility: Pin what happens when the machine a mesh is made on is taken away: it is known at once from Compute Engine's
# own word, the same input goes once more to a new machine of the same size, a result that was written counts whatever became
# of the machine, and a machine lost twice is told as a lost machine - never as a spot on the part.
# Boundaries: no real machine and no real bucket. Flow runs go through the real exchange on a clock that is moved by hand; FEA
# builds go through the real exchange, the real build child and the real gmsh, on "machines" that are folders of this test.
from __future__ import annotations

import hashlib
import io
import json
import tarfile
import threading
import time
from types import SimpleNamespace

import pytest
from tests.unit.engineer import synthetic_parts as SP

from meshpipeline.adapters.mesh_execution import cloud_run_client as C
from meshpipeline.adapters.mesh_execution import gce_vm as G
from meshpipeline.adapters.mesh_execution import gcs_exchange
from meshpipeline.artifact_keys import progress_key_beside, result_key_beside, stop_key_beside
from meshpipeline.contracts import mesh_execution as ME
from meshpipeline.contracts import mesh_machine as MM
from meshpipeline.contracts import mesh_progress, native_time
from meshpipeline.contracts.failure_cause import not_run_kind
from meshpipeline.engineer.routes import base
from meshpipeline.engineer.routes.gmsh_fea import GmshFea
from meshpipeline.engineer.routes.stands import machine_fault
from meshpipeline.engineer.session import EngineerSession
from meshpipeline.engines import build_machine as BM

KEY = hashlib.sha256(b"a lost machine").hexdigest()
OUT = C.coordinates_for(KEY).output_object_key
#: (as it is before the unit tier stands in for it: conftest)
REAL_ASK = getattr(getattr(G, "MachineWatch", None), "_ask", None)
#: every route's own name for its mesher on the machine
FLOW = ["snappy", "bodyfit", "cfmesh", "netgen"]


class Blob:
    def __init__(self, bucket, key):
        self.bucket, self.key = bucket, key

    def exists(self):
        self.bucket.look()
        return self.key in self.bucket.store

    @property
    def generation(self):
        return self.bucket.store[self.key][0]

    def download_as_bytes(self):
        return self.bucket.store[self.key][1]

    def download_to_filename(self, path):
        with open(path, "wb") as fh:
            fh.write(self.bucket.store[self.key][1])

    def upload_from_string(self, data, **_kw):
        self.bucket.put(self.key, data)

    def delete(self):
        self.bucket.cleared.append(self.key)
        del self.bucket.store[self.key]


class Bucket:
    def __init__(self, look=lambda: None):
        self.store, self.gen, self.look, self.cleared = {}, 0, look, []

    def put(self, key, data):
        self.gen += 1
        self.store[key] = (self.gen, data if isinstance(data, bytes) else str(data).encode())

    def blob(self, key, **_kw):
        return Blob(self, key)

    def get_blob(self, key):
        self.look()
        return Blob(self, key) if key in self.store else None


def _tar(files):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tf.addfile(info, io.BytesIO(data))
    return buf.getvalue()


# --------------------------------------------------------------------------------------- flow: the exchange on a hand-moved clock
class World:
    """Compute Engine, its machines and the bucket, on one clock. `plan`: what becomes of each machine started, in turn:
    `speaks` / `lost` / `done` in seconds after its start, None for never."""

    def __init__(self, monkeypatch, tmp_path, plan, *, answers=True):
        self.t, self.plan, self.answers = 1_000_000.0, list(plan), answers
        self.bucket, self.machines, self.deleted, self.said = Bucket(self.tick), [], [], []
        # (theirs alone: a thread another test left behind would move a clock of the whole process)
        clock = SimpleNamespace(time=lambda: self.t, sleep=self.sleep, monotonic=lambda: self.t)
        monkeypatch.setattr(C, "time", clock)
        monkeypatch.setattr(G, "time", clock)
        monkeypatch.setattr(C, "require_cloudrun_config", lambda: None)
        monkeypatch.setattr(C, "worker_room", lambda *a, **k: None)
        monkeypatch.setattr(C.provcfg, "GCP_MESH_BUCKET", "b", raising=False)
        monkeypatch.setattr(gcs_exchange, "storage_client", lambda: SimpleNamespace(bucket=lambda n: self.bucket))
        monkeypatch.setattr(G, "trigger_vm", self.start)
        monkeypatch.setattr(G, "delete_vm", self.delete)
        monkeypatch.setattr(G, "list_vms", lambda session=None: [])
        monkeypatch.setattr(G, "describe_vm", lambda name, session=None: None)
        if hasattr(G, "MachineWatch"):
            monkeypatch.setattr(G.MachineWatch, "_ask", lambda watch: self.ask(watch.ref))
        self.ws = tmp_path / "ws"
        self.ws.mkdir()
        (self.ws / "case.json").write_text("{}")
        MM.write(self.ws, MM.choose(process_gib=100.0, workspace_gib=10.0))

    def sleep(self, s):
        self.t += s

    def start(self, **kw):
        todo = self.plan.pop(0)
        if isinstance(todo, Exception):
            raise todo
        ref = G.VmReference(f"projects/p/zones/z/instances/m{len(self.machines) + 1}")
        self.machines.append({**todo, "at": self.t, "ref": ref, "beat": -1, "status": "RUNNING", "asked": kw})
        return ref

    def delete(self, ref, *, why):
        self.deleted.append(why)
        for m in self.machines:
            if m["ref"].instance_name == ref.instance_name:
                m["status"] = "NO_SUCH_MACHINE"
        return True

    def ask(self, ref):
        if not self.answers:
            raise ConnectionError("no route to Compute Engine")
        self.tick()
        return next(m["status"] for m in self.machines if m["ref"] == ref)

    def tick(self):
        for m in self.machines:
            age = self.t - m["at"]
            if m["status"] != "RUNNING":
                continue
            if m.get("lost") is not None and age >= m["lost"]:
                m["status"] = m.get("then", "STOPPING")
                if m.get("last_words"):
                    self.bucket.put(result_key_beside(OUT), json.dumps(m["last_words"]))
                continue
            if m.get("done") is not None and age >= m["done"]:
                m["status"] = m.get("then", "RUNNING")
                self.bucket.put(OUT, _tar({"mesh.txt": f"made on m{self.machines.index(m) + 1}".encode()}))
                self.bucket.put(result_key_beside(OUT), json.dumps({"rc": 0, "timed_out": False, "log_tail": ""}))
                m["done"] = None
                m["speaks"] = None
            elif m.get("speaks") is not None and age >= m["speaks"] and int(age // 60) > m["beat"]:
                m["beat"] = int(age // 60)
                self.bucket.put(progress_key_beside(OUT), json.dumps({"key": "castellating", "progress_at": self.t}))

    def run(self, engine="snappy", timeout=72_000):
        t0 = self.t
        with mesh_progress.relaying(self.said.append):
            got = C.run_mesh_remote(self.ws, engine=engine, timeout=timeout, operation_key=KEY)
        return got, self.t - t0


@pytest.fixture
def world(monkeypatch, tmp_path):
    return lambda plan, **kw: World(monkeypatch, tmp_path, plan, **kw)


HOUR = 3600.0
WHOLE = {"speaks": 60.0, "done": 2 * HOUR}


@pytest.mark.parametrize("engine", FLOW)
@pytest.mark.parametrize("then", ["STOPPING", "TERMINATED", "NO_SUCH_MACHINE"])
def test_a_flow_mesh_whose_machine_is_lost_part_way_is_made_on_a_new_one(world, engine, then):
    w = world([{"speaks": 60.0, "lost": HOUR, "then": then}, WHOLE])
    got, took = w.run(engine)
    assert got["rc"] == 0 and (w.ws / "mesh.txt").read_text() == "made on m2"
    assert len(w.machines) == 2 and took < 3 * HOUR + 120                    # known at once, not after 20 minutes
    first, second = (m["asked"] for m in w.machines)
    assert first == second                                                  # the same input, on a machine of the same size
    assert [s.get("key") for s in w.said].count("machine_lost") == 1
    # ... which the build's notes tell
    noted = native_time.run_off_the_wall(w.ws, lambda _cap: got, engine=engine)
    assert "stopped part way" in noted["stage_words"] and "new one" in noted["stage_words"]


@pytest.mark.parametrize("gone", [True, False], ids=["lost between two builds", "its first machine"])
def test_a_build_that_starts_on_a_new_machine_says_so_in_one_line(world, monkeypatch, gone):
    from meshpipeline.contracts import narration
    monkeypatch.setattr(G, "_replaced", {"job-1"} if gone else set())
    w = world([WHOLE])
    with ME.vm_hold("job-1"):
        assert w.run()[0]["rc"] == 0
    assert [s.get("key") for s in w.said].count("machine_next") == int(gone) and not G._replaced
    words = narration.stage_words("machine_next")[1]
    assert narration.plain(words) == words


def test_one_lost_before_its_first_sign_of_life_is_known_at_once_too(world):
    w = world([{"speaks": None, "lost": 40.0}, WHOLE])
    got, took = w.run()
    assert got["rc"] == 0 and len(w.machines) == 2 and took < 2 * HOUR + 300


def test_a_name_compute_engine_does_not_know_yet_is_a_machine_still_being_made(world, monkeypatch):
    w = world([WHOLE])
    ask = w.ask
    monkeypatch.setattr(w, "ask", lambda ref: G.NO_SUCH if w.t - w.machines[0]["at"] < G.INSERT_WATCH_S - 5 else ask(ref))
    got, _ = w.run()
    assert got["rc"] == 0 and len(w.machines) == 1


@pytest.mark.parametrize("then", ["TERMINATED", "NO_SUCH_MACHINE"])
def test_a_result_that_was_written_counts_whatever_became_of_the_machine(world, monkeypatch, then):
    w = world([{**WHOLE, "then": then}])
    # (it lands between the look for the result and the question about the machine)
    looks = {"n": 0}
    exists = Blob.exists

    def late(blob):
        was = w.bucket.look
        if blob.key == result_key_beside(OUT) and looks["n"] == 0 and w.t - 1_000_000.0 >= 2 * HOUR:
            looks["n"], w.bucket.look = 1, (lambda: None)
        try:
            return exists(blob)
        finally:
            w.bucket.look = was
    monkeypatch.setattr(Blob, "exists", late)
    got, _ = w.run()
    assert got["rc"] == 0 and len(w.machines) == 1 and looks["n"] == 1
    assert not [s for s in w.said if s.get("key") == "machine_lost"]


def test_a_dying_machine_s_finished_mesh_is_taken_and_no_second_one_started(world, monkeypatch):
    done = {"rc": 0, "timed_out": False, "log_tail": ""}
    w = world([{"speaks": 60.0, "lost": HOUR}])
    delete = w.delete

    def slow(ref, *, why):                       # (it still gets its result out while it is being deleted)
        w.bucket.put(OUT, _tar({"mesh.txt": b"made on m1"}))
        w.bucket.put(result_key_beside(OUT), json.dumps(done))
        return delete(ref, why=why)
    monkeypatch.setattr(G, "delete_vm", slow)
    got, _ = w.run()
    assert got["rc"] == 0 and len(w.machines) == 1 and (w.ws / "mesh.txt").read_text() == "made on m1"
    assert not [s for s in w.said if s.get("key") == "machine_lost"]


@pytest.mark.parametrize("engine", FLOW)
def test_lost_twice_is_told_as_lost_machines_and_as_a_fault_of_ours(world, engine):
    w = world([{"speaks": 60.0, "lost": HOUR}, {"speaks": 60.0, "lost": HOUR / 2}])
    got, took = w.run(engine)
    assert got["rc"] == ME.RC_INFRASTRUCTURE and got["machine_lost"] and not got["timed_out"]
    assert len(w.machines) == 2 and took < 1.5 * HOUR + 120
    said = machine_fault(got)                    # (what a flow route's build says of it: ours, no try of Opus's)
    assert "both machines were lost" in said and not_run_kind(said) == "gone"
    assert "spot" not in said and "part " not in said.replace("part way", "")


def test_with_no_answer_from_google_the_signs_of_life_count_as_they_did(world):
    w = world([{"speaks": 60.0, "lost": HOUR}], answers=False)
    got, took = w.run()
    assert not_run_kind(got["log_tail"]) == "gone" and "no word for 20 minutes" in got["log_tail"]
    assert len(w.machines) == 1 and took == pytest.approx(HOUR + C.WAIT_STALL_S, abs=90)


def test_with_no_answer_from_google_a_mesh_that_is_made_comes_home(world):
    w = world([WHOLE], answers=False)
    got, _ = w.run()
    assert got["rc"] == 0 and len(w.machines) == 1


def test_a_machine_that_wrote_that_it_was_shut_down_is_lost_even_with_no_answer(world, monkeypatch):
    words = {"rc": -3, "timed_out": False, "vm_ended": {"why": "machine_stopped", "exit_code": "137"}, "log_tail": "x"}
    w = world([{"speaks": 60.0, "lost": HOUR, "last_words": words}, WHOLE])
    ask = w.ask
    # (no answer until it is being deleted)
    monkeypatch.setattr(w, "ask", lambda ref: ask(ref) if w.deleted else (_ for _ in ()).throw(ConnectionError()))
    got, took = w.run()
    assert got["rc"] == 0 and len(w.machines) == 2 and took < 3 * HOUR + 120


def test_nothing_the_lost_machine_left_is_read_as_the_new_one_s(world, monkeypatch):
    w = world([{"speaks": 60.0, "lost": HOUR}, {"speaks": 300.0, "done": HOUR}])
    seen = []
    start = w.start
    monkeypatch.setattr(G, "trigger_vm", lambda **kw: seen.append(sorted(w.bucket.store)) or start(**kw))
    got, _ = w.run()
    assert got["rc"] == 0 and seen[1] == [C.coordinates_for(KEY).input_object_key]


def test_a_job_that_was_cancelled_gets_no_second_machine(world, monkeypatch):
    # (its owner's cancel lets its machine go: the machine is gone before the wait has heard of the cancel)
    w = world([{"speaks": 60.0, "lost": HOUR}])

    class Watch:
        def __call__(self):
            return None

        def fresh(self):
            return ME.CANCELLED_BY_OWNER
    with ME.abandonment_watch(Watch()):
        got, _ = w.run()
    assert len(w.machines) == 1 and C.ABANDONED_MARKER in got["log_tail"]


def test_when_no_new_machine_can_be_had_both_things_are_told(world):
    w = world([{"speaks": 60.0, "lost": HOUR}, G.MachineRefused("no c2d-standard-32 VM could be started: QUOTA_EXCEEDED")])
    got, _ = w.run()
    assert got["rc"] == ME.RC_INFRASTRUCTURE and "stopped part way" in got["log_tail"] and "no new one" in got["log_tail"]
    assert machine_fault(got)


# ---------------------------------------------------------------------------------------------- the question to Compute Engine
class Answer:
    def __init__(self, code, body=None):
        self.status_code, self._body = code, body

    def json(self):
        return self._body


def test_only_google_s_own_word_says_that_a_machine_is_gone(monkeypatch):
    import requests
    now, answers, asked, tokens = [0.0], [], [], []
    monkeypatch.setattr(G, "time", SimpleNamespace(time=lambda: now[0]))
    monkeypatch.setattr(C, "_access_token", lambda: tokens.append(1) or "tok")
    monkeypatch.setattr(requests, "get", lambda url, headers, timeout: asked.append(url) or answers.pop(0))
    monkeypatch.setattr(G.MachineWatch, "_ask", REAL_ASK)
    watch = G.MachineWatch(G.VmReference("projects/p/zones/z/instances/m1"))

    def look(answer, after=2.0):
        now[0] += after
        answers.append(answer)
        return watch.lost()
    assert look(Answer(404)) is False                                       # still being made
    assert look(Answer(200, {"status": "PROVISIONING"})) is False
    assert look(Answer(200, {"status": "RUNNING"})) is False
    assert len(tokens) == 1                                                 # one token serves many looks
    for refusal in (Answer(429), Answer(503), Answer(403), Answer(401), Answer(200, {})):
        assert look(refusal, after=G.ASK_AGAIN_S + 1) is False              # no answer is not "gone"
        before = len(asked)
        now[0] += 2.0
        assert watch.lost() is False and len(asked) == before               # ... and is not asked for at every look
    for down in ("STOPPING", "TERMINATED", "SUSPENDED", "REPAIRING"):
        assert look(Answer(200, {"status": down}), after=G.ASK_AGAIN_S + 1) is True
    assert look(Answer(404)) is True                                        # it was there, and is no more
    assert asked[0].endswith("/projects/p/zones/z/instances/m1?fields=status")


# --------------------------------------------------------------------------------------- FEA: the real build child and mesher
class Shop:
    """The executor of FEA builds: the real exchange, with machines that are folders here. `lose`: how many of the machines are
    taken away once their mesher has written `after`."""

    def __init__(self, monkeypatch, tmp_path, *, lose=0, after="Meshing 1D", none_left=False):
        self.tmp, self.lose, self.after, self.none_left = tmp_path, lose, after, none_left
        self.bucket, self.status, self.stops, self.t0, self.up = Bucket(self.hurry), {}, {}, time.monotonic(), "c2d-standard-32"
        self.had = ""
        self.lines: list = []
        monkeypatch.setattr(C, "POLL_S", 0.05)
        monkeypatch.setattr(C, "LOST_LOOK_S", 0.02, raising=False)
        monkeypatch.setattr(C, "require_cloudrun_config", lambda: None)
        monkeypatch.setattr(C, "worker_room", lambda *a, **k: None)
        monkeypatch.setattr(C.provcfg, "GCP_MESH_BUCKET", "b", raising=False)
        monkeypatch.setattr(gcs_exchange, "storage_client", lambda: SimpleNamespace(bucket=lambda n: self.bucket))
        monkeypatch.setattr(G, "trigger_vm", self.start)
        monkeypatch.setattr(G, "delete_vm", self.delete)
        monkeypatch.setattr(ME, "_executor", self)
        if hasattr(G, "MachineWatch"):
            monkeypatch.setattr(G.MachineWatch, "_ask", lambda watch: self.status[watch.ref.instance_name])
        monkeypatch.setattr(mesh_progress, "report", self.lines.append)

    def hurry(self):
        # (released code waits 20 minutes for a machine that is gone: it is not waited for here)
        if time.monotonic() - self.t0 > 60:
            raise TimeoutError("the wait went on for a machine that was gone")

    def machine_up_now(self):
        return self.up

    def machine_had(self):
        return self.had

    def run(self, ws, *, engine, timeout):
        self.passes = getattr(self, "passes", 0) + 1
        return C.run_mesh_remote(ws, engine=engine, timeout=timeout,
                                 operation_key=hashlib.sha256(f"{self.passes}".encode()).hexdigest())

    def start(self, *, input_uri, output_uri, **_kw):
        n = len(self.status) + 1
        if self.none_left and n > 1:
            raise G.MachineRefused("no c2d-standard-32 VM could be started: ZONE_RESOURCE_POOL_EXHAUSTED")
        ref = G.VmReference(f"projects/p/zones/z/instances/m{n}")
        self.status[ref.instance_name], self.stops[ref.instance_name] = "RUNNING", threading.Event()
        there = self.tmp / f"m{n}"
        there.mkdir()
        with tarfile.open(fileobj=io.BytesIO(self.bucket.store[input_uri.removeprefix("gs://b/")][1])) as tf:
            tf.extractall(there, filter="data")
        threading.Thread(target=self.work, args=(ref.instance_name, there, output_uri.removeprefix("gs://b/"), n <= self.lose),
                         daemon=True).start()
        return ref

    def delete(self, ref, *, why):
        self.status[ref.instance_name] = "NO_SUCH_MACHINE"
        self.stops[ref.instance_name].set()
        return True

    def work(self, name, there, out, taken):
        got: dict = {}
        child = threading.Thread(target=lambda: got.update(BM.run_job(there)))
        child.start()
        while child.is_alive():
            time.sleep(0.02)
            try:
                said = BM.said(there)
            except (OSError, ValueError):
                continue
            if taken and self.after in said["text"]:
                self.bucket.put(progress_key_beside(out), json.dumps({"progress_at": time.time(), "build": said}))
                self.status[name] = "STOPPING"
                (there / BM.STOP_FILE).touch()
                return
            self.bucket.put(progress_key_beside(out), json.dumps({"progress_at": time.time(), "build": said}))
            if stop_key_beside(out) in self.bucket.store or self.stops[name].is_set():
                (there / BM.STOP_FILE).touch()
        files = {p.relative_to(there).as_posix(): p.read_bytes() for p in there.rglob("*") if p.is_file()}
        self.bucket.put(out, _tar(files))
        self.bucket.put(result_key_beside(out), json.dumps(got))


SIZE = [{"id": "S1", "op": "size", "where": ["all"], "size_mm": 5.0}]


@pytest.fixture
def shop(monkeypatch, tmp_path):
    return lambda **kw: Shop(monkeypatch, tmp_path, **kw)


@pytest.fixture
def part(tmp_path):
    """A part that was read, on the worker as always: (the run's folder, its route)."""
    route = GmshFea(SP.two_blocks(tmp_path))
    route.scene(tmp_path / "run")
    return tmp_path / "run", route


def _made(part, bid="b1"):
    """The build as Opus's session makes it (session._made)."""
    run, route = part
    me = SimpleNamespace(dir=run, caps=SimpleNamespace(stall_s=base.STALL_S), s={"engine": "gmsh"}, twice="")
    return EngineerSession._made(me, route, bid, SIZE)


def _nothing_is_built_here(monkeypatch):
    monkeypatch.setattr(base, "_here", lambda *a, **k: pytest.fail("it was built on the worker"))


@pytest.mark.parametrize("after", ["Meshing 1D", "Meshing 3D"])
def test_an_fea_build_whose_machine_is_lost_is_made_on_a_new_one(tmp_path, part, shop, after, monkeypatch):
    s = shop(lose=1, after=after)
    _nothing_is_built_here(monkeypatch)
    got, run = _made(part), part[0]
    assert got.ok, got.error
    assert len(s.status) == 2 and not (run / "builds" / "b1" / "spot.json").exists()
    kept, there = ((d / "builds" / "b1" / "build.log").read_text() for d in (run, tmp_path / "m2" / BM.RUN))
    assert kept == there                                                    # (nothing of the lost one's log is in it)
    assert [x.get("key") for x in s.lines].count("machine_lost") == 1
    assert any("stopped part way" in n for n in got.notes or [])


def test_an_fea_build_lost_twice_is_a_lost_machine_and_no_spot_on_the_part(part, shop, monkeypatch):
    s = shop(lose=2)
    _nothing_is_built_here(monkeypatch)
    from meshpipeline.engineer import find_spot
    monkeypatch.setattr(find_spot, "complete", lambda *a, **k: pytest.fail("a place was looked for on the part"))
    got, run = _made(part), part[0]
    assert len(s.status) == 2 and not got.ok and got.ours
    assert "both machines were lost" in got.error and "nothing in them was judged" in got.error
    assert "spot" not in got.error and not (run / "builds" / "b1" / "spot.json").exists()


def test_an_fea_build_for_which_no_new_machine_is_had_is_made_here_and_the_user_knows(part, shop):
    s = shop(lose=1, none_left=True)
    got = _made(part)
    assert got.ok, got.error
    said = [x["words"] for x in s.lines if x.get("key") == "shell_local"]
    assert len(said) == 1 and "on this machine" in said[0]


def test_the_next_build_after_a_lost_machine_gets_a_machine_again(part, shop, monkeypatch):
    s = shop()
    assert _made(part).ok and len(s.status) == 1
    s.up, s.had = "", "c2d-standard-32"                 # (lost between two builds, while Opus thought)
    _nothing_is_built_here(monkeypatch)
    assert _made(part, "b2").ok and len(s.status) == 2


def test_a_job_s_machine_is_remembered_by_its_type_until_the_job_ends(monkeypatch):
    vm = {"name": "m1", "status": "RUNNING", "labels": {"job": G.job_label("j-1")},
          "machineType": "zones/z/machineTypes/c2d-standard-32", "metadata": {"items": [{"key": "mesh-run", "value": "x|"}]}}
    vms = [vm]
    monkeypatch.setattr(G, "list_vms", lambda session=None: list(vms))
    monkeypatch.setattr(gcs_exchange, "storage_client", lambda: SimpleNamespace(bucket=lambda n: Bucket()))
    monkeypatch.setattr(G, "delete_vm", lambda ref, why: True)
    assert G.had("j-1") == "" and G.up_now("j-1") == "c2d-standard-32"
    vms.clear()
    assert G.up_now("j-1") == "" and G.had("j-1") == "c2d-standard-32" and G.had("j-2") == ""
    # the one that took its place is the job's ready machine too, with no label of a conversation
    vms.append(vm)
    assert G.ready_machine("j-1") == "c2d-standard-32"
    G.release_job_vms("j-1")
    assert G.had("j-1") == ""


def test_the_silence_of_a_machine_is_never_read_as_the_silence_of_its_mesher(tmp_path, monkeypatch):
    # (Google gives no answer, and the machine says nothing for longer than a mesher may be quiet)
    monkeypatch.setattr(BM, "MACHINE_QUIET_S", 0.3, raising=False)
    (tmp_path / "run" / "scene").mkdir(parents=True)
    out = tmp_path / "run" / "builds" / "b1"
    base.write_json(out / "job.json", {"out": str(out)})

    class Executor:
        def machine_up_now(self):
            return "c2d-standard-32"

        def run(self, ws, *, engine, timeout):
            ME.waited_build().heard({"from": 0, "text": "Meshing 3D...\n", "moves": 0})
            time.sleep(2.0)
            return {"rc": 0, "engineer_build": {"code": 0}}
    monkeypatch.setattr(ME, "_executor", Executor())
    code, _s, _tail = base.run_child("meshpipeline.engineer.routes.gmsh_fea", ["build", str(out / "job.json")],
                                     log=out / "build.log", stall_s=0.8, poll_s=0.05)
    assert code == 0


def test_a_machine_is_silent_only_after_several_of_its_pulses():
    from meshpipeline.runtime.mesh_runner import BEACON_PULSE_S
    assert 3 * BEACON_PULSE_S <= BM.MACHINE_QUIET_S < 300.0


def test_the_user_reads_one_plain_line():
    from meshpipeline.contracts import narration as N
    kind, words = N.stage_words("machine_lost")
    assert (kind, words) == ("machine", "The machine building your mesh stopped. Building it again on a new one")
    assert N.plain(words) == words
