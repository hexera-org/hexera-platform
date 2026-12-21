# Responsibility: Verify the gate on Opus's pictures (engineer/ws_tools/pictures.gate / startup_self_test, brief item 6:
#   "OPUS_PICTURES on only when the jail tests pass on the worker image"): the tools are offered only when the switch is
#   on AND this machine's jail self-test holds (sandbox/picture_jail.self_test); a kernel that cannot build the jail
#   keeps them off and the log says why (FAIL CLOSED); the switch off never runs the probe; the self-test reads every
#   check it makes and any "open" one, a missing answer or an inherited variable keeps pictures off; the chat worker
#   runs the self-test at its start and a self-test that breaks never stops the worker.
# Boundaries: no database, no model; the jail stood in for except in the one jailed test (skipped where the machine
#   has none).
from __future__ import annotations

import importlib
import inspect
import json
import logging
import sys

import pytest

from meshpipeline.sandbox import picture_jail as J

MOD = "meshpipeline.engineer.ws_tools.pictures"
HAVE, WHY = J.available()


def _load(monkeypatch, *, flag: str | None, jail=(True, ""), probes: list | None = None):
    def available():
        if probes is not None:
            probes.append(1)
        if isinstance(jail, Exception):
            raise jail
        return jail
    monkeypatch.setattr(J, "available", available)
    if flag is None:
        monkeypatch.delenv("OPUS_PICTURES", raising=False)
    else:
        monkeypatch.setenv("OPUS_PICTURES", flag)
    monkeypatch.delitem(sys.modules, MOD, raising=False)
    return importlib.import_module(MOD)


def _offered(R) -> bool:
    return R.registered("draw_picture") is not None and R.registered("post_picture") is not None


@pytest.fixture
def reg(registry_snapshot):
    registry_snapshot._tools.pop("draw_picture", None)
    registry_snapshot._tools.pop("post_picture", None)
    return registry_snapshot


# ------------------------------------------------------------------------------------------------ the gate
def test_the_switch_off_keeps_them_off_and_runs_no_probe(reg, monkeypatch, caplog):
    probes: list = []
    with caplog.at_level(logging.INFO, logger=MOD):
        mod = _load(monkeypatch, flag=None, probes=probes)
    assert not _offered(reg) and "draw_picture" not in reg.prompt_text("lead")
    assert mod.gate() == (False, "OPUS_PICTURES is off") and probes == []
    assert "pictures: off (OPUS_PICTURES is not set)" in caplog.text
    for off in ("0", "false", "", "no"):
        assert _load(monkeypatch, flag=off).gate()[0] is False


def test_the_switch_on_and_the_jail_holding_offers_them(reg, monkeypatch, caplog):
    with caplog.at_level(logging.INFO, logger=MOD):
        mod = _load(monkeypatch, flag="1")
    assert _offered(reg) and "draw_picture" in reg.prompt_text("lead")
    assert mod.gate() == (True, "")
    assert "pictures: on (OPUS_PICTURES is on and the picture jail holds on this kernel)" in caplog.text


@pytest.mark.parametrize("jail", [(False, "the picture jail could not be applied on this machine: nothing ran"),
                                  (False, "the jail did not hold: network open"),
                                  RuntimeError("no Landlock in this kernel")])
def test_a_kernel_that_cannot_build_the_jail_keeps_them_off_and_says_why(reg, monkeypatch, caplog, jail):
    with caplog.at_level(logging.INFO, logger=MOD):
        mod = _load(monkeypatch, flag="1", jail=jail)
    assert not _offered(reg) and "draw_picture" not in reg.prompt_text("lead")
    on, why = mod.gate()
    assert on is False and why
    warned = [r for r in caplog.records if r.levelno == logging.WARNING and r.name == MOD]
    assert len(warned) == 1, caplog.text
    msg = warned[0].getMessage()
    assert "pictures: OFF although OPUS_PICTURES is on" in msg and why in msg


def test_the_outcome_is_logged_once(reg, monkeypatch, caplog):
    mod = _load(monkeypatch, flag="1", jail=(False, "no Landlock"))
    caplog.clear()
    with caplog.at_level(logging.INFO, logger=MOD):
        assert mod.startup_self_test() is False and mod.startup_self_test() is False
    assert "OFF although" not in caplog.text            # (said once, when the module loaded)


# ------------------------------------------------------------------------------------------------ the self-test
def _ran(printed: dict | str, *, ok=True, jailed=True, error="") -> J.Run:
    text = printed if isinstance(printed, str) else json.dumps(printed)
    return J.Run(ok, [J.PNG] if ok else [], text + "\n", error, 0.5, jailed)


HELD = {"network": "closed", "system files": "closed", "other processes": "closed", "second process": "closed",
        "environment": ["HOME", "LANG", "LC_CTYPE", "MPLBACKEND", "MPLCONFIGDIR", "PATH", "TMPDIR"]}


@pytest.mark.parametrize("run, words", [
    (_ran(HELD), ""),
    (_ran({**HELD, "network": "open"}), "the jail did not hold: network open"),
    (_ran({**HELD, "other processes": "open", "second process": "open"}),
     "the jail did not hold: other processes open, second process open"),
    (_ran({k: v for k, v in HELD.items() if k != "system files"}), "the jail did not hold: system files not checked"),
    (_ran({**HELD, "environment": [*HELD["environment"], "DATABASE_URL"]}), "the child's environment held DATABASE_URL"),
    (_ran("", ok=False, jailed=False, error="the picture jail could not be applied on this machine: nothing ran"),
     "the picture jail could not be applied on this machine: nothing ran"),
    (_ran("", ok=False, error="the code stopped: it was killed"), "the self-test did not finish: the code stopped"),
    (_ran("not json"), "the self-test said nothing readable"),
])
def test_the_self_test_reads_every_check(monkeypatch, run, words):
    monkeypatch.setattr(J, "run", lambda *a, **k: run)
    ok, why = J.self_test()
    assert ok is (words == "") and why.startswith(words), why


def test_the_self_test_never_raises(monkeypatch):
    def boom(*a, **k):
        raise OSError("no /tmp")
    monkeypatch.setattr(J, "run", boom)
    assert J.self_test() == (False, "the jail could not be started: OSError: no /tmp")


@pytest.mark.skipif(not HAVE, reason=f"the picture jail is not available here: {WHY}")
def test_the_real_self_test_holds_here():
    assert J.self_test() == (True, "")


# ------------------------------------------------------------------------------------------------ the chat worker
def test_the_chat_worker_runs_the_self_test_at_its_start_and_never_dies_of_it(monkeypatch, caplog):
    from meshpipeline.runtime import celery_worker as CW
    src = inspect.getsource(CW._compose_thread_worker)
    assert src.index("_pictures_self_test()") < src.index("_load_chat()")
    P = importlib.import_module(MOD)                     # (the module the worker's own import finds)
    from meshpipeline.runtime import logging as RL
    called = []
    # the app's logging first (celery sends worker_init before it sets logging up), then the self-test
    monkeypatch.setattr(RL, "setup_logging", lambda: called.append("logging"))
    monkeypatch.setattr(P, "startup_self_test", lambda: called.append("self-test") or True)
    CW._pictures_self_test()
    assert called == ["logging", "self-test"]

    def boom():
        raise RuntimeError("broken")
    monkeypatch.setattr(P, "startup_self_test", boom)
    with caplog.at_level(logging.WARNING):
        CW._pictures_self_test()                       # no raise
    assert "pictures: the self-test could not run; pictures stay off" in caplog.text
