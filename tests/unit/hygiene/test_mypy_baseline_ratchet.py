# Responsibility: Verify the type baseline holds no stale or ghost entry, and no blanket ignore replaced a fix.
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[3]
RATCHET = REPO / "devtools" / "quality" / "mypy_ratchet.py"
BASELINE = REPO / "devtools" / "quality" / "mypy_baseline.txt"


def _run(baseline: Path = BASELINE) -> subprocess.CompletedProcess:
    """The ratchet against `baseline`: the repository's own file is only ever read (another test, or `make premerge`
    beside this one, reads it at the same time)."""
    code = ("import runpy, sys; from pathlib import Path; m = runpy.run_path(sys.argv[1]); "
            "m['main'].__globals__['BASELINE'] = Path(sys.argv[2]); del sys.argv[1:]; raise SystemExit(m['main']())")
    return subprocess.run([sys.executable, "-c", code, str(RATCHET), str(baseline)], cwd=REPO,
                          capture_output=True, text=True)


@pytest.fixture()
def with_entry(tmp_path):
    def add(entry: str) -> Path:
        mine = tmp_path / BASELINE.name
        mine.write_text(BASELINE.read_text() + entry + "\n")
        return mine
    return add


def test_the_baseline_has_no_stale_entries_right_now():
    r = _run()
    assert r.returncode == 0, f"the ratchet is not green:\n{r.stdout}\n{r.stderr}"
    assert "no longer occur" not in r.stdout


def test_a_reintroduced_stale_entry_is_rejected(with_entry):
    cured = ('src/meshpipeline/engines/vmtk/vmtk_runner.py::union-attr::Item "None" of '
             '"RunPolicy | None" has no attribute "fail_hint"')
    r = _run(with_entry(cured))
    assert r.returncode == 1, "a stale baseline entry was accepted"
    assert "no longer occur" in r.stdout
    assert "fail_hint" in r.stdout, "the offending entry must be named, not just counted"


def test_a_ghost_path_is_still_rejected(with_entry):
    r = _run(with_entry('src/meshpipeline/does_not_exist.py::attr-defined::whatever'))
    assert r.returncode == 1
    assert "do not exist" in r.stdout


def test_the_baseline_is_the_only_one():
    found = [p for p in (REPO / "devtools").rglob("*mypy*baseline*") if p.is_file()]
    assert found == [BASELINE], f"expected exactly one baseline, found {found}"


@pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")
def test_no_blanket_ignores_were_added_in_place_of_fixing():
    text = BASELINE.read_text()
    assert "# type: ignore" not in text
    for entry in text.splitlines():
        assert entry.count("::") >= 2, f"malformed baseline entry: {entry!r}"
