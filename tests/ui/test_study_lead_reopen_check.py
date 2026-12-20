# Responsibility: Verify the page opens the part check's stage again when Opus did ("actually it is CFD"): live, once its
#   reply is in - the reply, then the check is read again - and after a reload of a finished run's page. A reply that
#   opens nothing reads no check.
# Boundaries: the page's own wiring (apps/console/public/static/js/shell/composer.js settle and reopenStage, apps/console/public/static/js/main.js openRun); only
#   the network is stood in for. The stage itself is tests/ui/test_geometry_stage_*.
from __future__ import annotations

import json

import pytest
from tests.ui.test_run_in_chat import INTAKE, READ, _history, _job, _say, _stub, _talk

pytestmark = pytest.mark.ui

ASK = "actually it is CFD, air flowing through it"
REPLY = "Opening the part check again for the air flowing through it."
LINE = "Checking your part."

# Opus's reply (`c.got`), and the reads of the part check counted: it is not there, so the watch just asks
NET = r"""(() => {
  const c = window.__RB; c.checks = 0;
  const real = window.fetch;
  const json = (x, s) => Promise.resolve(new Response(JSON.stringify(x), {status: s || 200,
    headers: {'Content-Type': 'application/json'}}));
  window.fetch = (u, o) => {
    if (String(u).includes('/api/v1/chat/engineer/')) return json(c.got);
    if (/\/geometry\/[^/]+\/check($|\?)/.test(String(u))) { c.checks += 1; return json({status: 'scouting'}); }
    return real(u, o);
  };
})();"""


def _live(live, session: str, got: dict) -> None:
    live.evaluate(_stub({"jobs": {}, "history": {}, "got": got, "replies": [
        {"session_id": session, "reply": "", "reply_later": True, "engineer_reply": "k1", "done": False}]}))
    live.evaluate(NET)
    live.evaluate("""(async () => { (await import('/static/js/shell/composer.js')).setEngineerPoll(40); })()""")
    _talk(live, session, INTAKE[:1])
    _say(live, ASK)


def test_opus_opening_the_part_check_again_opens_the_stage_live(live):
    # (a line of ours under Opus's reply - "Checking your part." - is not said: DESIGN "Chat content", 20 Dec)
    _live(live, "ro-live", {"status": "done", "reply": REPLY, "restage": True, "then": {"reply": LINE, "choices": []},
                            "brief": None, "awaiting_confirmation": False, "followup": None})
    live.wait_for("window.__RB.checks > 0", what="the part check read again")
    order = live.evaluate(READ)["order"]
    assert order[-2:] == ["U:" + ASK, "A:" + REPLY], order


def test_a_reply_that_opens_nothing_reads_no_check(live):
    why = "I couldn't open the part check again here. Upload the part again and say what it is for."
    _live(live, "ro-no", {"status": "done", "reply": REPLY, "then": {"reply": why, "choices": []}, "brief": None,
                          "awaiting_confirmation": False, "followup": None})
    live.wait_for("document.getElementById('cc').innerText.includes(" + json.dumps(REPLY) + ")", what="the reply")
    live.evaluate("new Promise((r) => setTimeout(r, 600))")
    assert live.evaluate("window.__RB.checks") == 0
    assert why not in live.evaluate("document.getElementById('cc').innerText")


@pytest.mark.parametrize("restage", [True, False])
def test_a_reload_of_a_finished_run_opens_the_stage_only_while_the_check_waits(live, base_url, restage):
    job, session = f"ro-job-{int(restage)}", f"ro-sess-{int(restage)}"
    said = [{"role": "assistant", "content": INTAKE[0]}, {"role": "user", "content": "yes, proceed", "job_id": job},
            {"role": "user", "content": ASK}, {"role": "assistant", "content": REPLY},
            {"role": "assistant", "content": LINE}]
    cfg = {"jobs": {job: _job(job, session, "succeeded")}, "replies": [], "got": {},
           "history": {session: {**_history(session, said), "last_job_id": job, "job_id": None, "restage": restage}}}
    live._send("Page.addScriptToEvaluateOnNewDocument", {"source": _stub(cfg) + NET})
    live.open(f"{base_url}/ui?job={job}", ready="document.querySelectorAll('#cc .im').length >= 4")
    if restage:
        live.wait_for("window.__RB.checks > 0", what="the part check read again")
    else:
        live.evaluate("new Promise((r) => setTimeout(r, 1000))")
        assert live.evaluate("window.__RB.checks") == 0
