# Responsibility: Let the builder look something up, and compute values in a jail.
# Boundaries: run_python executes model-authored code under seccomp and Landlock, with no network.
# Collaborates with: sandbox/sandbox_exec.py.
from __future__ import annotations

import logging
import subprocess
from pathlib import Path

import meshpipeline.settings.policy as polcfg

logger = logging.getLogger(__name__)


# `run_python` and `web_search` are one family because the Builder's role prompt pairs them as
# one discipline (prompts/builder/system.txt), so a change to it changes both. Both are strictly
# advisory: neither may alter the mesh or the workspace contract.
from meshpipeline.agents.builder.tools.workspace import (
    _PROTECTED_PATHS,
    _restore_protected,
)

SCHEMAS: list[dict] = [
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": (
                "Search the web for meshing guidance you don't already know - mesh "
                "spec syntax, less-common boundary/region setups, or physics for an "
                "unfamiliar geometry/regime. A search "
                "sub-agent retrieves and DISTILLS the results, returning a short answer "
                "(not raw pages). Prefer your own knowledge first; search only when "
                "genuinely uncertain. Do NOT search for the standard external-aero "
                "thresholds already in your system prompt."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "A specific, self-contained question (include the mesher/tool context).",
                    },
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_python",
            "description": (
                "Execute a short Python 3 snippet in the workspace and return its stdout. Use this to "
                "COMPUTE numeric values precisely - never do arithmetic in your head. E.g. derive domain "
                "corners from the body extents and a requested multiple, a first-layer thickness, "
                "or a cell-count estimate. print() whatever you need back. No network; ~15s limit."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "code": {"type": "string", "description": "Python 3 source; print() the values you need back."},
                },
                "required": ["code"],
            },
        },
    },
]


def web_search(query: str, job_id: str = "") -> dict:
    # Runs inside asyncio.to_thread (off the main loop), so a fresh event loop
    # via asyncio.run is safe here.
    import asyncio as _asyncio
    try:
        from meshpipeline.agent_tools.shared.web_search import web_search
        result = _asyncio.run(web_search(query, job_id=job_id))
        return {"result": result or "No answer returned."}
    except Exception as exc:
        logger.warning("Builder web_search tool failed: %s", exc)
        return {"error": f"web_search failed: {exc}"}

def _kill_group(pid: int | None) -> None:
    if pid is None:
        return
    import os as _os
    import signal as _signal
    try:
        _os.killpg(pid, _signal.SIGKILL)
    except (ProcessLookupError, PermissionError, OSError):
        pass


def run_python(workspace: Path, code: str) -> dict:
    # Model-authored code. Defence in DEPTH:
    #   1. static scan rejects obvious network/subprocess/dynamic-import/env attempts;
    #   2. secret-scrubbed env - no provider/DB/MinIO creds reachable;
    #   3. OS JAIL (sandbox.sandbox_exec): seccomp blocks the socket syscall (NO
    #      network - kernel-enforced, unbypassable by python tricks) + rlimits.
    if polcfg.MESH_SCRIPT_SCAN_ENABLED:
        from meshpipeline.sandbox.safe_exec import scan_python_source
        _reason = scan_python_source(code, filename="run_python")
        if _reason:
            return {"error": (
                f"run_python rejected by safety scan: {_reason}. This tool is for "
                "local numeric computation only - no network I/O, no subprocess, and "
                "no reading process environment variables.")}
    from meshpipeline.sandbox.bounded_output import communicate_bounded
    from meshpipeline.sandbox.safe_exec import scrubbed_subprocess_env
    from meshpipeline.sandbox.sandbox_exec import jail_preexec, landlock_supported, seccomp_supported
    # BOTH CONTROLS OR NOTHING (pen test F-01): the network block AND filesystem confinement.
    _missing = [name for name, ok in (("seccomp", seccomp_supported()),
                                      ("landlock", landlock_supported())) if not ok]
    if _missing:
        if polcfg.RUN_PYTHON_REQUIRE_SANDBOX:
            logger.error("run_python refused: sandbox control(s) unavailable on this host: %s",
                         ", ".join(_missing))
            return {"error": (f"run_python sandbox unavailable on this host ({', '.join(_missing)} "
                              "could not be initialised) and RUN_PYTHON_REQUIRE_SANDBOX is on - "
                              "refusing to run un-jailed model code.")}
        logger.warning("run_python: running with a DEGRADED jail (missing: %s) because "
                       "RUN_PYTHON_REQUIRE_SANDBOX is off", ", ".join(_missing))
    import os as _os
    _ws_fd = None
    _proc_pid = None
    # PROTECTED-FILE INTEGRITY: the jail confines the child to the workspace (rw), so the snippet
    # *could* open/rename/delete an application-authored context file (request.txt, the patch
    # contract, …). Landlock grants can't carve a read-only hole under a read-write root, so we
    # snapshot the protected files' bytes before the run and RESTORE any that the child changed or
    # deleted afterwards - the child can never persist a mutation to approved context.
    _snap: dict[str, bytes | None] = {}
    for _rel in _PROTECTED_PATHS:
        _pp = (workspace / _rel)
        try:
            _snap[_rel] = _pp.read_bytes() if _pp.is_file() else None
        except OSError:
            _snap[_rel] = None
    try:
        # The script goes to the jailed child on STDIN - never staged as a file. The workspace is
        # writable by the child, so any file the unjailed parent wrote there could have been swapped
        # for a symlink by an earlier run and the write would land outside the jail.
        # O_PATH dir fd → Landlock confines the child to THIS workspace (rw) + RO
        # system paths, so it can't read sibling job workspaces.
        try:
            _o_path = getattr(_os, "O_PATH", _os.O_RDONLY)
            _ws_fd = _os.open(str(workspace), _o_path | _os.O_CLOEXEC | _os.O_DIRECTORY)
        except OSError:
            _ws_fd = None
        if _ws_fd is None and polcfg.RUN_PYTHON_REQUIRE_SANDBOX:
            logger.error("run_python refused: the workspace could not be opened for Landlock")
            return {"error": ("run_python could not confine itself to the job workspace and "
                              "RUN_PYTHON_REQUIRE_SANDBOX is on - refusing to run un-jailed model code.")}
        proc = subprocess.Popen(
            ["python3", "-"], cwd=str(workspace),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            env=scrubbed_subprocess_env(),
            # Own process group, so anything the snippet forked is killed in `finally` and cannot
            # outlive the call to race later parent-side writes into the workspace.
            start_new_session=True,
            preexec_fn=jail_preexec(require_seccomp=polcfg.RUN_PYTHON_REQUIRE_SANDBOX,
                                    require_landlock=polcfg.RUN_PYTHON_REQUIRE_SANDBOX,
                                    workspace_fd=_ws_fd),
        )
        _proc_pid = proc.pid
        # bounded: the snippet may print without end; the parent keeps only each stream's tail
        _out_b, _err_b = communicate_bounded(proc, input=code.encode("utf-8"), timeout=15,
                                             kill=lambda: _kill_group(_proc_pid))
        _out = _out_b.decode("utf-8", "replace")
        _err = _err_b.decode("utf-8", "replace")
        # Reap anything the snippet left running BEFORE the parent touches the workspace again.
        _kill_group(_proc_pid)
        _reverted = _restore_protected(workspace, _snap)
        if _reverted:
            return {"error": ("run_python attempted to modify application-authored, approved context "
                              f"file(s) {sorted(_reverted)} - the change was REVERTED. Those files are "
                              "immutable; write derived content to a different filename."),
                    "stdout": (_out or "")[-1000:]}
        return {
            "stdout": (_out or "")[-4000:],
            "stderr": (_err or "")[-1500:],
            "exit_code": proc.returncode,
            "guidance": "" if proc.returncode == 0 else "Python raised an error - fix the snippet and retry.",
        }
    except subprocess.TimeoutExpired:
        return {"error": "run_python timed out (15s). Keep it to a quick calculation."}
    except Exception as exc:
        return {"error": f"run_python failed: {exc}"}
    finally:
        # ALWAYS restore protected context, even on timeout/crash - a mutation must never persist
        # into the next tool call. Idempotent: a no-op if the normal path already restored.
        _kill_group(_proc_pid)
        _restore_protected(workspace, _snap)
        if _ws_fd is not None:
            try: _os.close(_ws_fd)
            except OSError: pass
