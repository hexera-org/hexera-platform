#!/usr/bin/env python3
# Responsibility: Run what CI blocks a merge on - lint, types, repository contracts, the unit tier - on one machine
# with many cores in a few minutes, so a branch is known good before it is merged and not after.
# Owns: the order, the cores each test process gets, the second run of what failed, and the one list of failures.
# Boundaries: it decides nothing about a test; files, times and commands are read from where CI reads them
# (shard_tests.py, test_durations.json, the Makefile). Containers, browser and image lanes stay CI's.

# WHY THIS EXISTS (22 Dec). Main was red for three days because each branch was compared with main ("the same failures
# as on main") while most merges were cut off by the next one before CI had ended. This says pass or fail by itself:
#     python devtools/quality/premerge.py            in a git checkout of the branch merged with main
from __future__ import annotations

import argparse
import os
import queue
import re
import shutil
import signal
import site
import subprocess
import sys
import tempfile
import threading
import time
import venv
from importlib import metadata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import shard_tests  # noqa: E402 - the sibling script, imported from its own directory

ROOT = shard_tests.ROOT
#: cores a test process gets: gmsh and OpenMP tests start several threads, and share a core badly
CORES_EACH = 4
#: a file measured over this many seconds is CI's (`--all` runs it here too): one of them would outlast all the rest
LONG_S = 90.0
#: files are put together in one process up to this many measured seconds: a pytest start costs about 3 s
TOGETHER_S = 15.0
#: a process that has not ended by then hangs
STUCK_S = 900


def missing_packages() -> list[str]:
    """What the requirements pin and this Python does not have: a test that fails for it says nothing of the branch."""
    out = []
    for name in ("runtime.txt", "dev.txt"):
        for line in (ROOT / "requirements" / name).read_text(encoding="utf-8").splitlines():
            pin = re.match(r"([A-Za-z0-9._-]+)(?:\[[^\]]*\])?==([^\s;#]+)(.*)", line)
            if not pin or "sys_platform" in pin[3] or "python_version" in pin[3]:
                continue
            try:
                have = metadata.version(pin[1])
            except metadata.PackageNotFoundError:
                have = "none"
            if have != pin[2]:
                out.append(f"{pin[1]}=={pin[2]} (here: {have})")
    # (the deploy and settings tests render the tracked compose file)
    if not shutil.which("docker") or subprocess.run(["docker", "compose", "version"], capture_output=True).returncode:
        out.append("docker compose (a plugin of docker: docker-compose-v2)")
    return out


def this_trees_python(folder: Path) -> str:
    """A Python with the packages of this one in which `meshpipeline` is THIS tree, as CI's `pip install -e .` gives
    it: some tests start a process of their own with an environment of their own, where no PYTHONPATH is left."""
    venv.create(folder / "py", with_pip=False, symlinks=True)
    mine = next((folder / "py" / "lib").glob("python*")) / "site-packages" / "tree.pth"
    mine.write_text(f"{ROOT / 'src'}\n" + "".join(f"import site; site.addsitedir({p!r})\n" for p in site.getsitepackages()),
                    encoding="utf-8")
    return str(folder / "py" / "bin" / "python")


def other_lanes() -> set[str]:
    """The unit test files CI names one by one: they run in a lane of their own, with what they need installed there."""
    return set(re.findall(r"tests/unit/\S+?\.py", (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")))


def checks(py: str) -> list[tuple[str, list[str]]]:
    """The lanes of CI beside the tests, by the commands CI runs."""
    scripts = [str(p.relative_to(ROOT)) for d in ("deploy/gcp/scripts", "deploy/gcp/worker", "devtools/release", "devtools/env")
               for p in sorted((ROOT / d).glob("*.sh"))]
    return [("types", ["make", "typecheck", f"PY={py}"]), ("lint", ["make", "lint", f"RUFF={py} -m ruff"]),
            ("one dependency list", [py, "devtools/quality/check_dependency_drift.py"]),
            ("no secret in a deploy file", [py, "devtools/quality/check_deploy_secrets.py"]),
            ("deploy scripts parse", ["bash", "-c", 'for f in "$@"; do bash -n "$f" || exit 1; done', "-", *scripts])]


def groups(files: list[str], weight: dict[str, float]) -> list[list[str]]:
    """The files put together for one process each, the longest first."""
    out: list[list[str]] = []
    load = 0.0
    for path in sorted(files, key=lambda p: (-weight[p], p)):
        if not out or load + weight[path] > TOGETHER_S or len(out[-1]) >= 12:
            out.append([])
            load = 0.0
        out[-1].append(path)
        load += weight[path]
    return out


class Run:
    """The processes, each on cores of its own, and what failed in them."""

    def __init__(self, cores: list[int], folder: Path) -> None:
        self.folder, self.failed, self.lock, self.n = folder, [], threading.Lock(), 0
        self.seats: queue.Queue[list[int]] = queue.Queue()
        for k in range(max(1, len(cores) // CORES_EACH)):
            self.seats.put(cores[k * CORES_EACH:(k + 1) * CORES_EACH])

    def one(self, name: str, cmd: list[str], files: list[str] | None = None) -> None:
        seat = self.seats.get()
        log = self.folder / (re.sub(r"[^A-Za-z0-9]+", "_", name)[:120] + ".log")
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "OMP_NUM_THREADS": "2", "POSTGRES_PASSWORD": "test",
               "PYTEST_ADDOPTS": "--randomly-seed=8675309"}
        try:
            with open(log, "wb") as out:
                p = subprocess.Popen(cmd, cwd=ROOT, env=env, stdout=out, stderr=subprocess.STDOUT, start_new_session=True,
                                     preexec_fn=lambda: os.sched_setaffinity(0, seat))
                try:
                    rc = p.wait(STUCK_S)
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                    rc = -9
        finally:
            self.seats.put(seat)
        with self.lock:
            self.n += 1
            if rc not in (0, 5):                    # (5: a file that holds helpers and no test)
                self.failed.append((name, files, log, rc))

    def all(self, jobs: list[tuple[str, list[str], list[str] | None]]) -> None:
        todo: queue.Queue = queue.Queue()
        for job in jobs:
            todo.put(job)

        def work() -> None:
            while True:
                try:
                    job = todo.get_nowait()
                except queue.Empty:
                    return
                self.one(*job)
        threads = [threading.Thread(target=work) for _ in range(self.seats.qsize())]
        for t in threads:
            t.start()
        for t in threads:
            t.join()


def pytest(py: str, files: list[str]) -> list[str]:
    return [py, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-rfE", "-m", "not external_fixture", *files]


def said(log: Path) -> list[str]:
    """The failures a log names, or its last words."""
    lines = log.read_text(encoding="utf-8", errors="replace").splitlines()
    named = [ln[:200] for ln in lines if re.match(r"(FAILED|ERROR) tests/", ln)]
    return named or [ln[:200] for ln in lines if ln.strip()][-6:]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="What CI blocks a merge on, on this machine, in a few minutes.")
    ap.add_argument("--cores", type=int, help="how many cores to use (all this process may use)")
    ap.add_argument("--all", action="store_true", help=f"the files measured over {LONG_S:.0f} s too")
    args = ap.parse_args(argv)
    gone = missing_packages()
    if gone:
        print("This machine does not have what CI has. Missing, or another version:\n  " + "\n  ".join(gone)
              + "\npip install -c requirements/constraints.txt -r requirements/runtime.txt -r requirements/dev.txt")
        return 2
    t0 = time.monotonic()
    cores = sorted(os.sched_getaffinity(0))[-args.cores:] if args.cores else sorted(os.sched_getaffinity(0))
    folder = Path(tempfile.mkdtemp(prefix="premerge-"))
    files = shard_tests.tracked_test_files("tests/unit")
    weight = shard_tests._weights(files)
    lanes = other_lanes() & set(files)
    late = sorted(lanes | {p for p in files if weight[p] > LONG_S and not args.all})
    tests = groups([p for p in files if p not in set(late)], weight)
    py = this_trees_python(folder)
    beside = checks(py)
    print(f"{len(files) - len(late)} unit test files and {len(beside)} checks on {len(cores)} cores; logs in {folder}", flush=True)
    run = Run(cores, folder)
    run.all([(name, cmd, None) for name, cmd in beside] + [(g[0], pytest(py, g), g) for g in tests])
    first, run.failed = run.failed, []
    # WHAT FAILED RUNS ONCE MORE, each file by itself on the quiet machine: a failure that needs its neighbours or a
    # busy machine is told apart from one the branch really has
    again = sorted({f for _n, fs, _l, _r in first for f in fs or []})
    if again:
        print(f"first pass: {(time.monotonic() - t0) / 60:.1f} min; now {len(again)} files of the processes that failed, "
              "each alone", flush=True)
        run.all([(f"again {f}", pytest(py, [f]), [f]) for f in again])
    bad = [x for x in first if x[1] is None] + run.failed
    still = {f for _n, fs, _l, _r in run.failed for f in fs or []}
    for name, _fs, log, rc in sorted(bad):
        print(f"\n{name}: {'did not end' if rc == -9 else 'failed'} ({log})\n  " + "\n  ".join(said(log)))
    shaky = [ln for _n, fs, log, _r in first if fs for ln in said(log)
             if (m := re.search(r"tests/\S+?\.py", ln)) and m[0] not in still]
    if shaky:
        print("\nFailed beside other tests, passed alone (not counted; CI may see them):\n  " + "\n  ".join(shaky))
    if late:
        print(f"\nLeft to CI ({len(late)} files: over {LONG_S:.0f} s each, or in a lane of their own there): "
              + ", ".join(Path(p).stem for p in late))
    print(f"\n{'FAILED: ' + str(len(bad)) if bad else 'PASSED'} in {(time.monotonic() - t0) / 60:.1f} min")
    if not bad:
        shutil.rmtree(folder, ignore_errors=True)
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
