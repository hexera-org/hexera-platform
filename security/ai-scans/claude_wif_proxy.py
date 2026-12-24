#!/usr/bin/env python3
"""Local proxy that lets API-key-only tools call the Claude API with Workload Identity Federation.

Responsibility: accept Anthropic Messages API requests on a local port, attach a short-lived
  Anthropic access token obtained by exchanging this GitHub Actions job's OIDC token, and
  forward them to https://api.anthropic.com. Tools (Strix via LiteLLM, Shannon) are pointed at
  this proxy with a dummy API key, so no long-lived Anthropic key exists anywhere.
Owns: the token exchange and refresh (federated tokens live ~10 minutes; scans run for hours),
  header rewriting (drop the dummy x-api-key, set Authorization: Bearer), optional model-name
  mapping, and streaming responses back unchanged.
Boundaries: runs only inside a GitHub Actions job with `permissions: id-token: write`. Never
  logs tokens or request bodies. Binds 0.0.0.0 so Docker containers on the runner reach it
  through host-gateway; GitHub-hosted runners accept no inbound traffic from outside.

Config (environment):
  ACTIONS_ID_TOKEN_REQUEST_URL / ACTIONS_ID_TOKEN_REQUEST_TOKEN  set by GitHub for id-token jobs
  ANTHROPIC_FEDERATION_RULE_ID, ANTHROPIC_ORGANIZATION_ID, ANTHROPIC_SERVICE_ACCOUNT_ID,
  ANTHROPIC_WORKSPACE_ID                                       from the Claude Console WIF setup
  PROXY_PORT (default 8787)
  CLAUDE_MODEL_MAP  optional "from=to,from2=to2" rewrite of the request's model field
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import threading
import time
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM_HOST = "api.anthropic.com"
AUDIENCE = "https://api.anthropic.com"
REFRESH_MARGIN_S = 120
HOP_HEADERS = {
    "host",
    "x-api-key",
    "authorization",
    "content-length",
    "connection",
    "keep-alive",
    "proxy-connection",
    "transfer-encoding",
    "accept-encoding",
    "te",
    "upgrade",
}


def log(msg: str) -> None:
    print(f"[claude-wif-proxy] {time.strftime('%H:%M:%S')} {msg}", file=sys.stderr, flush=True)


class TokenSource:
    """Exchanges the job's GitHub OIDC token for an Anthropic access token and caches it."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at = 0.0
        self.exchanges = 0

    def _github_jwt(self) -> str:
        url = os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"]
        sep = "&" if "?" in url else "?"
        req = urllib.request.Request(
            f"{url}{sep}audience={urllib.parse.quote(AUDIENCE, safe='')}",
            headers={"Authorization": f"Bearer {os.environ['ACTIONS_ID_TOKEN_REQUEST_TOKEN']}"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)["value"]

    def _exchange(self) -> None:
        body = {
            "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
            "assertion": self._github_jwt(),
            "federation_rule_id": os.environ["ANTHROPIC_FEDERATION_RULE_ID"],
            "organization_id": os.environ["ANTHROPIC_ORGANIZATION_ID"],
            "service_account_id": os.environ["ANTHROPIC_SERVICE_ACCOUNT_ID"],
        }
        if os.environ.get("ANTHROPIC_WORKSPACE_ID"):
            body["workspace_id"] = os.environ["ANTHROPIC_WORKSPACE_ID"]
        req = urllib.request.Request(
            f"https://{UPSTREAM_HOST}/v1/oauth/token",
            data=json.dumps(body).encode(),
            headers={"content-type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=30) as resp:
                data = json.load(resp)
        except urllib.error.HTTPError as exc:
            # The API returns an opaque 401 on any rule mismatch; the deny reason is on the
            # Console's Workload identity > history page. Never print the assertion.
            raise RuntimeError(f"token exchange failed: HTTP {exc.code}") from None
        self._token = data["access_token"]
        self._expires_at = time.time() + float(data.get("expires_in", 600))
        self.exchanges += 1
        log(f"token exchange #{self.exchanges} ok, valid {int(data.get('expires_in', 600))}s")

    def get(self) -> str:
        with self._lock:
            if self._token is None or time.time() > self._expires_at - REFRESH_MARGIN_S:
                self._exchange()
            assert self._token is not None
            return self._token

    def invalidate(self) -> None:
        with self._lock:
            self._expires_at = 0.0


TOKENS = TokenSource()
MODEL_MAP = dict(pair.split("=", 1) for pair in os.environ.get("CLAUDE_MODEL_MAP", "").split(",") if "=" in pair)

# Anthropic beta that enables thinking.block_binding.prefix_mismatch_behavior. Without it the
# API 400s ("Invalid signature in thinking block ... bound to a different conversation") on resent
# extended-thinking blocks, which kills Strix and hangs Shannon mid-scan (run 51612451318).
THINKING_BETA = "thinking-binding-controls-2026-08-01"


def rewrite_model(body: bytes) -> bytes:
    """Rewrite the model field and tolerate stale extended-thinking blocks.

    Anthropic rejects (400) requests whose resent ``thinking`` blocks carry a signature bound to
    a different conversation prefix. We opt into the documented ``drop_block`` behaviour so a stale
    block is ignored instead of failing the whole request.
    """
    if not body:
        return body
    try:
        data = json.loads(body)
    except ValueError:
        return body
    if not isinstance(data, dict):
        return body
    changed = False
    if MODEL_MAP and data.get("model") in MODEL_MAP:
        data["model"] = MODEL_MAP[data["model"]]
        changed = True
    thinking = data.get("thinking")
    if isinstance(thinking, dict):
        binding = thinking.get("block_binding")
        if not isinstance(binding, dict):
            binding = {}
            thinking["block_binding"] = binding
        if binding.get("prefix_mismatch_behavior") != "drop_block":
            binding["prefix_mismatch_behavior"] = "drop_block"
            changed = True
    if changed:
        return json.dumps(data).encode()
    return body


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"  # close-delimited responses: lets us stream SSE as-is

    def log_message(self, fmt: str, *args: object) -> None:  # no default access log
        return

    def _forward(self) -> None:
        if self.path == "/healthz":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok\n")
            return
        length = int(self.headers.get("content-length") or 0)
        raw = self.rfile.read(length) if length else b""
        body = rewrite_model(raw)
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP_HEADERS}
        # Opt into the thinking-binding beta only for requests that use extended thinking, so
        # non-thinking calls are untouched. Append rather than clobber any client-supplied betas.
        if b'"thinking"' in raw:
            beta_key = next((k for k in headers if k.lower() == "anthropic-beta"), None)
            if beta_key is not None:
                betas = [b.strip() for b in headers[beta_key].split(",") if b.strip()]
                if THINKING_BETA not in betas:
                    betas.append(THINKING_BETA)
                    headers[beta_key] = ", ".join(betas)
            else:
                headers["anthropic-beta"] = THINKING_BETA
        for attempt in (1, 2):
            headers["Authorization"] = f"Bearer {TOKENS.get()}"
            headers["Content-Length"] = str(len(body))
            conn = http.client.HTTPSConnection(UPSTREAM_HOST, timeout=900)
            conn.request(self.command, self.path, body=body or None, headers=headers)
            resp = conn.getresponse()
            if resp.status == 401 and attempt == 1:
                resp.read()
                conn.close()
                TOKENS.invalidate()  # token revoked or expired early: exchange again once
                continue
            break
        if resp.status >= 400:
            log(f"{self.command} {self.path} -> {resp.status}")
        self.send_response(resp.status)
        for k, v in resp.getheaders():
            if k.lower() not in {"transfer-encoding", "connection", "content-length"}:
                self.send_header(k, v)
        self.send_header("Connection", "close")
        self.end_headers()
        while True:
            chunk = resp.read1(65536)
            if not chunk:
                break
            self.wfile.write(chunk)
            self.wfile.flush()
        conn.close()

    def do_POST(self) -> None:
        self._forward()

    def do_GET(self) -> None:
        self._forward()


def main() -> None:
    port = int(os.environ.get("PROXY_PORT", "8787"))
    TOKENS.get()  # fail fast if the federation rule does not match this run
    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)  # noqa: S104 - Docker containers on the runner reach it via host-gateway
    log(f"listening on :{port}, model map: {MODEL_MAP or 'none'}")
    server.serve_forever()


if __name__ == "__main__":
    main()
