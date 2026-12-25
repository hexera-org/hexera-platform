# Responsibility: Pen test F-01 - run_python's jail requires Landlock as well as seccomp; without it, nothing runs.
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from meshpipeline.agents.builder import tools
from meshpipeline.sandbox import sandbox_exec as se


def _must_not_run(*a, **k):
    raise AssertionError("model code was started without the full jail")


@pytest.mark.parametrize("seccomp, landlock", [(True, False), (False, True), (False, False)])
def test_run_python_refuses_without_both_controls(tmp_path, monkeypatch, seccomp, landlock):
    monkeypatch.setattr(tools.research.polcfg, "MESH_SCRIPT_SCAN_ENABLED", False, raising=False)
    monkeypatch.setattr(tools.research.polcfg, "RUN_PYTHON_REQUIRE_SANDBOX", True, raising=False)
    monkeypatch.setattr(se, "_SECCOMP_READY", seccomp)
    monkeypatch.setattr(se, "_LANDLOCK_READY", landlock)
    monkeypatch.setattr(tools.research.subprocess, "run", _must_not_run)
    out = tools.research.run_python(tmp_path, "print('hi')")
    assert "error" in out and "refusing to run un-jailed model code" in out["error"]
    if not landlock:
        assert "landlock" in out["error"]


def test_the_jail_requires_landlock_whenever_it_requires_seccomp():
    import inspect

    sig = inspect.signature(se.jail_preexec)
    assert sig.parameters["require_landlock"].default is None   # None -> follows require_seccomp


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="preexec jail is Linux-only")
def test_the_child_exits_before_running_when_landlock_is_missing(tmp_path, monkeypatch):
    # the preexec itself fails closed: Landlock "unavailable" -> exit 127, the code never runs
    monkeypatch.setattr(se, "_LANDLOCK_READY", False)
    marker = tmp_path / "ran"
    proc = subprocess.run([sys.executable, "-c", f"open({str(marker)!r}, 'w').write('x')"],
                          capture_output=True, timeout=30,
                          preexec_fn=se.jail_preexec(require_seccomp=True, workspace_fd=None))
    assert proc.returncode == 127
    assert not marker.exists()


def test_support_is_reported_in_one_line():
    line = se.support_summary()
    assert "seccomp=" in line and "landlock=" in line and "\n" not in line
    assert isinstance(se.landlock_supported(), bool)


def _policy(env: dict, cwd) -> subprocess.CompletedProcess:
    # every variable explicit (see tests/unit/settings/test_hardened_runtime_policy.py on why)
    base = {"PATH": os.environ.get("PATH", ""), "MESH_API_KEY": "k", "USER_TOKEN_SECRET": "s",
            "OPENAI_API_KEY": "x", "DEEPINFRA_API_KEY": "", "POSTGRES_PASSWORD": "pw",
            "DATABASE_URL": "", "WEB_SEARCH_ENABLED": "false",
            "REDIS_URL": "redis://localhost:6379/0", "CORS_ORIGINS": "https://app.example.com"}
    code = "import meshpipeline.settings.policy as p; print('REQ', p.RUN_PYTHON_REQUIRE_SANDBOX)"
    return subprocess.run([sys.executable, "-c", code], env={**base, **env}, cwd=str(cwd),
                          capture_output=True, text=True, timeout=60)


def test_a_hosted_environment_cannot_turn_the_jail_off(tmp_path):
    refused = _policy({"ENV": "production", "RUN_PYTHON_REQUIRE_SANDBOX": "false"}, tmp_path)
    assert refused.returncode != 0 and "RUN_PYTHON_REQUIRE_SANDBOX" in refused.stderr
    default = _policy({"ENV": "production"}, tmp_path)
    assert default.returncode == 0, default.stderr
    assert "REQ True" in default.stdout
