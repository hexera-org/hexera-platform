#!/usr/bin/env python3
"""A fake model provider for rust/tools/check_models.sh: the Anthropic Messages API and the OpenAI chat
completions and Responses APIs, answered from a script, every request logged.

Stdlib only. Run: fake_models.py <port>. Provider paths (by suffix, so any base URL prefix works):
  .../chat/completions   (OpenAI chat completions: DeepInfra)
  .../responses          (OpenAI Responses)
  .../v1/messages        (Anthropic Messages)

Control (the drivers use these between scenarios):
  POST /_control/script  {"responses": [spec, ...]}  replace the queue of answers
  GET  /_control/log     {"requests": [...], "unused": n}  and clear the log
Each provider request takes the next spec from the queue:
  {"status": 200, "json": {...}, "headers": {...}}            a JSON body
  {"status": 200, "raw": "text", "content_type": "..."}       a body sent as it is (malformed bodies)
  {"status": 200, "sse": [{"event": "...", "data": {...}}]}   a server-sent event stream; "data" may be a
                                                              string, sent as it is; "event" may be omitted;
                                                              an event's "sleep" waits that long before it
                                                              (a slow stream: no read waits long, the whole does)
  {"sleep": 2.5, ...}                                         wait this long before answering (timeouts)
  {"close": true}                                             drop the connection without an answer
A request with no spec left is answered 500 {"error": "fake_models: no scripted response"} and logged.

The log keeps, per request: the method, the path, the headers that matter (credentials MASKED, never their
value) and the JSON body. Header names that carry only the client's own identity (user-agent, x-stainless-os
and the rest of the SDK's platform headers) are listed by name only, under "other_headers".
"""
from __future__ import annotations

import json
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

#: compared by value (credentials masked)
KEPT = ("content-type", "accept", "anthropic-version", "anthropic-beta", "x-stainless-retry-count",
        "x-stainless-read-timeout", "x-stainless-timeout", "x-stainless-helper-method",
        "x-stainless-stream-helper", "openai-organization", "openai-project")
MASKED = ("authorization", "x-api-key")
#: the client's own identity and transport: listed by name, value not kept
TRANSPORT = ("host", "content-length", "connection", "accept-encoding", "user-agent", "transfer-encoding")

_lock = threading.Lock()
_queue: list[dict] = []
_log: list[dict] = []


def _mask(name: str, value: str) -> str:
    # never the key itself: the scheme, and whether the made-up check key was sent
    if name == "authorization":
        scheme, _, rest = value.partition(" ")
        return f"{scheme} <{'test-key' if rest == 'test-key' else 'other'}>"
    return f"<{'test-key' if value == 'test-key' else 'other'}>"


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *_args) -> None:  # quiet
        return

    def _body(self) -> bytes:
        n = int(self.headers.get("content-length") or 0)
        return self.rfile.read(n) if n else b""

    def _send(self, status: int, body: bytes, ctype: str = "application/json", extra: dict | None = None) -> None:
        # one request per connection: a pooled connection the server has dropped would make a client
        # retry on its own, and whether that happens would depend on timing, not on the code checked
        self.close_connection = True
        self.send_response(status)
        self.send_header("connection", "close")
        self.send_header("content-type", ctype)
        self.send_header("content-length", str(len(body)))
        for k, v in (extra or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path == "/_control/log":
            with _lock:
                out = {"requests": list(_log), "unused": len(_queue)}
                _log.clear()
            self._send(200, json.dumps(out).encode())
            return
        self._send(404, b'{"error": "not found"}')

    def do_POST(self) -> None:
        raw = self._body()
        if self.path == "/_control/script":
            spec = json.loads(raw or b"{}")
            with _lock:
                _queue[:] = list(spec.get("responses") or [])
                _log.clear()
            self._send(200, b'{"ok": true}')
            return
        headers = {k.lower(): v for k, v in self.headers.items()}
        kept = {k: headers[k] for k in KEPT if k in headers}
        for k in MASKED:
            if k in headers:
                kept[k] = _mask(k, headers[k])
        other = sorted(k for k in headers if k not in KEPT and k not in MASKED and k not in TRANSPORT)
        try:
            body: object = json.loads(raw) if raw else None
        except ValueError:
            body = {"$raw": raw.decode("utf-8", "replace")}
        with _lock:
            spec = _queue.pop(0) if _queue else None
            _log.append({"method": "POST", "path": self.path, "headers": kept, "other_headers": other,
                         "body": body, "scripted": spec is not None})
        if spec is None:
            self._send(500, b'{"error": "fake_models: no scripted response"}')
            return
        if spec.get("sleep"):
            time.sleep(float(spec["sleep"]))
        if spec.get("close"):
            self.close_connection = True
            try:
                self.connection.shutdown(2)
            except OSError:
                pass
            return
        status = int(spec.get("status", 200))
        extra = dict(spec.get("headers") or {})
        try:
            if "sse" in spec:
                self._stream(status, spec["sse"], extra)
            elif "raw" in spec:
                self._send(status, str(spec["raw"]).encode(), spec.get("content_type", "application/json"), extra)
            else:
                self._send(status, json.dumps(spec.get("json", {})).encode(), "application/json", extra)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the client gave up (a timeout scenario): nothing to answer

    def _stream(self, status: int, events: list, extra: dict) -> None:
        chunks = []
        for ev in events:
            data = ev.get("data")
            text = data if isinstance(data, str) else json.dumps(data)
            head = f"event: {ev['event']}\n" if ev.get("event") else ""
            chunks.append((float(ev.get("sleep") or 0), f"{head}data: {text}\n\n".encode()))
        self.close_connection = True
        self.send_response(status)
        self.send_header("connection", "close")
        self.send_header("content-type", "text/event-stream")
        self.send_header("transfer-encoding", "chunked")
        for k, v in extra.items():
            self.send_header(k, str(v))
        self.end_headers()
        for gap, c in chunks:
            if gap:
                time.sleep(gap)
            self.wfile.write(f"{len(c):x}\r\n".encode() + c + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()


def main() -> None:
    port = int(sys.argv[1])
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    server.daemon_threads = True
    print(f"fake_models listening on {port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
