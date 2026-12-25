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


def _run(*more: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(RATCHET), *more], cwd=REPO,
                          capture_output=True, text=True)


@pytest.fixture()
def run_with(tmp_path):
    """The ratchet against the baseline with one line more. A copy: the tree's own file is never written."""
    def run(line: str) -> subprocess.CompletedProcess:
        copy = tmp_path / "baseline.txt"
        copy.write_text(BASELINE.read_text(encoding="utf-8") + line + "\n", encoding="utf-8")
        return _run("--baseline", str(copy))
    return run


def test_the_baseline_has_no_stale_entries_right_now():
    r = _run()
    assert r.returncode == 0, f"the ratchet is not green:\n{r.stdout}\n{r.stderr}"
    assert "no longer occur" not in r.stdout


def test_a_reintroduced_stale_entry_is_rejected(run_with):
    cured = ('src/meshpipeline/engines/vmtk/vmtk_runner.py::union-attr::Item "None" of '
             '"RunPolicy | None" has no attribute "fail_hint"')
    r = run_with(cured)
    assert r.returncode == 1, "a stale baseline entry was accepted"
    assert "no longer occur" in r.stdout
    assert "fail_hint" in r.stdout, "the offending entry must be named, not just counted"


def test_a_ghost_path_is_still_rejected(run_with):
    r = run_with("src/meshpipeline/does_not_exist.py::attr-defined::whatever")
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
