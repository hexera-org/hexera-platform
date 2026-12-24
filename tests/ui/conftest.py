# Responsibility: Serve the UI tier the page a user is served, in a real browser.
# Boundaries: the page comes from the running application, not from a file.
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
from _chrome import INSTALL_HINT, Browser, find_chrome, usable_chrome

REPO = Path(__file__).parents[2]
#: the page's one copy (the console's static tree), and the test-only files served beside it
STATIC = REPO / "apps" / "console" / "public" / "static"
#: the tree the in-process app actually SERVES: STATIC, unless STATIC_DIR names another copy of it (release validation
#: serves the app image's own copy). A test that drops a file in for the browser to load writes it here.
SERVED_STATIC = Path(os.environ.get("STATIC_DIR") or STATIC)
FIXTURE_STATIC = Path(__file__).parent / "fixtures" / "static"
#: the shell's own entry scripts, which a ?mock=1 page loads through the fixture's mock_boot.js instead
_ENTRY = re.compile(r'<script type="module" src="/static/js/(?:main|shell/refit|core/press)\.js"></script>\n?')
_MOCK_BOOT = '<script type="module" src="/static/js/api/mock_boot.js"></script>\n'


def mock_shell(html: str) -> str:
    """The /ui shell as a ?mock=1 page loads it: the page's three entry scripts swapped for the demo part's boot
    module (which installs the workspace shim, then imports the same three in the same order)."""
    first = _ENTRY.search(html)
    assert first, "the /ui shell no longer loads /static/js/main.js as a module script"
    return html[:first.start()] + _MOCK_BOOT + _ENTRY.sub("", html[first.start():])


class FixtureOverlay:
    """THE TEST FIXTURES BESIDE THE PAGE (the demo part behind ?mock=1, its push and event lists): nothing of them ships
    in the product tree. A path under /static that tests/ui/fixtures/static holds is served from there; /ui?mock=1 is
    the page's shell booting through mock_boot.js; everything else is the application's - the in-process app, or the
    server at `upstream` (a built image, UI_BROWSER_BASE_URL), reached over HTTP."""

    def __init__(self, app=None, upstream: str = ""):
        self.app, self.upstream = app, upstream.rstrip("/")

    async def __call__(self, scope, receive, send):
        from starlette.responses import FileResponse, HTMLResponse
        if scope["type"] == "http":
            path = scope["path"]
            if path.startswith("/static/"):
                f = (FIXTURE_STATIC / path[len("/static/"):]).resolve()
                if f.is_file() and FIXTURE_STATIC.resolve() in f.parents:
                    return await FileResponse(f, headers={"Cache-Control": "no-cache"})(scope, receive, send)
            if (path == "/ui" or path.startswith("/ui/")) and parse_qs(scope["query_string"].decode()).get("mock") == ["1"]:
                html = await self._shell()
                return await HTMLResponse(mock_shell(html), headers={"Cache-Control": "no-cache"})(scope, receive, send)
        if self.app is not None:
            return await self.app(scope, receive, send)
        return await self._proxy(scope, receive, send)

    async def _shell(self) -> str:
        if self.app is not None:
            # the tree the in-process app serves (STATIC_DIR - release validation points it at the app image's copy)
            return (SERVED_STATIC / "index.html").read_text(encoding="utf-8")
        import httpx
        async with httpx.AsyncClient() as c:
            r = await c.get(f"{self.upstream}/ui")
            r.raise_for_status()
            return r.text

    async def _proxy(self, scope, receive, send):
        from starlette.responses import Response
        if scope["type"] != "http":          # a socket to a built image is not stood in for: closed at once
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1013})
            return
        import httpx
        body = b""
        while True:
            m = await receive()
            body += m.get("body", b"")
            if not m.get("more_body"):
                break
        qs = scope["query_string"].decode()
        url = f"{self.upstream}{scope['path']}" + (f"?{qs}" if qs else "")
        drop = {"host", "content-length", "connection", "accept-encoding"}
        headers = [(k.decode(), v.decode()) for k, v in scope["headers"] if k.decode().lower() not in drop]
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.request(scope["method"], url, headers=headers, content=body)
        keep = {k: v for k, v in r.headers.items()
                if k.lower() not in {"content-length", "content-encoding", "transfer-encoding", "connection"}}
        await Response(r.content, status_code=r.status_code, headers=keep)(scope, receive, send)


def _serve(asgi, host: str = "127.0.0.1"):
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(asgi, host=host, port=0, log_level="error", access_log=False))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 30
    while not server.started:
        if time.time() > deadline:
            raise AssertionError("the application did not start for the browser suite")
        time.sleep(0.05)
    return server, thread, server.servers[0].sockets[0].getsockname()[1]


@pytest.fixture(scope="session")
def base_url():
    external = os.environ.get("UI_BROWSER_BASE_URL")
    if external:
        # the built image serves the page; the fixtures are served beside it, by a local overlay that passes every
        # other request on to the image (reachable from the browser at the same host the image was given on)
        host = urlsplit(external).hostname or "127.0.0.1"
        server, thread, port = _serve(FixtureOverlay(upstream=external), host=host)
        yield f"http://{host}:{port}"
        server.should_exit = True
        thread.join(timeout=15)
        return

    os.environ.setdefault("STATIC_DIR", str(STATIC))
    os.environ.setdefault("DEEPINFRA_API_KEY", "x")
    os.environ.setdefault("POSTGRES_PASSWORD", "x")
    # The runtime data roots default to CWD-relative ./data and ./workspaces, and
    # api/v1/upload.py mkdirs its jobs dir at IMPORT time - so importing the app below created
    # data/jobs/ in the checkout. Set before the import, as tests/unit/conftest.py does.
    _runtime = Path(tempfile.mkdtemp(prefix="meshpipeline-ui-"))
    os.environ.setdefault("DATA_ROOT", str(_runtime / "data"))
    os.environ.setdefault("JOBS_DIR", str(_runtime / "data" / "jobs"))
    os.environ.setdefault("CORPUS_DIR", str(_runtime / "data" / "corpus"))
    os.environ.setdefault("WORKSPACE_BASE", str(_runtime / "workspaces"))
    from meshpipeline.api.app import app

    # UI_SERVE_HOST: where a browser in another network namespace reaches this server (release validation's
    # published-port browser fallback); loopback otherwise, as in CI
    host = os.environ.get("UI_SERVE_HOST") or "127.0.0.1"
    server, thread, port = _serve(FixtureOverlay(app), host=host)
    yield f"http://{host}:{port}"
    server.should_exit = True
    thread.join(timeout=15)
    shutil.rmtree(_runtime, ignore_errors=True)


@pytest.fixture(scope="session")
def browser():
    endpoint = os.environ.get("CHROME_CDP_URL")
    if endpoint:
        b = Browser.remote(endpoint)
        yield b
        b.close()
        return
    binary = find_chrome()
    if binary is None:
        pytest.fail(INSTALL_HINT, pytrace=False)
    broken = usable_chrome(binary)
    if broken:
        pytest.fail(
            f"the browser on this host cannot start: {broken}\n"
            "This is the host, not the page - it fails on about:blank with no product code "
            "loaded. Run the suite against a working browser, or set CHROME_CDP_URL to one "
            "(release validation does this automatically).", pytrace=False)
    b = Browser(binary)
    yield b
    b.close()


@pytest.fixture
def page(browser):
    p = browser.new_page()
    yield p
    browser.close_page(p)


@pytest.fixture(scope="session")
def event_vocabulary():
    supplied = os.environ.get("UI_EVENT_VOCABULARY")
    if supplied:
        types, stages = json.loads(supplied)
        assert types and stages, "UI_EVENT_VOCABULARY was supplied but is empty"
        return tuple(types), tuple(stages)
    import meshpipeline.events as E

    return tuple(E.EVENT_TYPES), tuple(E.STAGES)


#: the page's own package loader (main.js bootLive -> workspace/plugins.js): the same module URL, so the same instance
PACKAGES_IN = """(async () => {
  const m = await import('/static/js/workspace/plugins.js');
  const names = await m.loaded;
  return {names, failed: [...m.failed]};
})()"""


def workspace_in(page) -> list:
    """THE WORKSPACE PACKAGES ARE IN (19 Dec): the page is ready before its packages have loaded (each is asked for
    with a HEAD, then imported), and a push sent to a package's listener before then reached nobody - on a busy machine
    a viewer card never came (hexsweep-7). Waits for the loader; a package that should be there and did not load
    fails here, by name. The names that loaded."""
    page.wait_for("!!globalThis.__hexeraWorkspacePackages", what="the workspace package loader")
    got = page.evaluate(PACKAGES_IN, timeout=60)
    assert not got["failed"], f"workspace packages did not load: {got['failed']} (loaded: {got['names']})"
    assert "chat" in got["names"], f"the chat package is not there: loaded {got['names']}"
    return got["names"]


@pytest.fixture
def live(page, base_url):
    page.open(f"{base_url}/ui", ready="document.getElementById('stage').children.length > 0")
    workspace_in(page)
    return page


#: WORDS AS A PERSON SENDS THEM: typed into #chat-input and the Send button pressed (the console has no helper that
#: says words in the user's name). A JS async function of the words, for an evaluate: `await (TYPED)('static stress')`.
#: It resolves once the box took the words and the send itself is answered (the box open again) - not when a reply
#: the answer says comes later (engineerLater) lands.
TYPED = """(async (text) => {
  const inp = document.getElementById('chat-input'), btn = document.getElementById('send-btn');
  const sleep = (ms) => new Promise((res) => setTimeout(res, ms));
  inp.value = text; inp.dispatchEvent(new Event('input', {bubbles: true}));
  btn.click();
  for (let i = 0; i < 250 && inp.value === text; i++) await sleep(20);
  for (let i = 0; i < 1000 && inp.disabled; i++) await sleep(20);
})"""


def seed_builds(page, upto: int = 30, sid: str = "s-seeded") -> None:
    """Give the one build picker (workspace/builds/picker.js) a part whose ledger rows 1..`upto` are each a single
    build, so "Build k" is ledger row k: a test of words that name a build (the chat's run blocks, compare cells, the
    plot and checks windows - wave 9 decision 5) reads its builds by name the way the picker does, never "#n"."""
    page.evaluate(f"""(async () => {{
      const P = await import('/static/js/workspace/builds/picker.js');
      P.setPart({json.dumps(sid)});
      P.setBuilds(Array.from({{length: {int(upto)}}}, (_, i) => ({{number: i + 1, status: 'passed', facts: {{}}}})), []);
      return true; }})()""")


def assert_clean(page, what: str) -> None:
    page.settle()
    problems = []
    if page.page_errors:
        problems.append("uncaught page errors:\n    " + "\n    ".join(page.page_errors))
    if page.console_errors:
        problems.append("console errors:\n    " + "\n    ".join(page.console_errors))
    if page.failed_requests:
        problems.append("requests a user would see fail:\n    "
                        + "\n    ".join(page.failed_requests))
    assert not problems, f"{what} did not load cleanly:\n  " + "\n  ".join(problems)
