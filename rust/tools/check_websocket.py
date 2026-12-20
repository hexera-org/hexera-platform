"""WebSockets through the front door: the same ticket-authenticated job stream and chat stream, the same
bad-ticket refusal, and the same refusal of a ticket used on the other kind of stream (a chat ticket is
scoped `chat:<session>`), opened against the Python API directly and through the Rust front door, must
behave alike. Each server mints its own tickets.

Usage: python3 rust/tools/check_websocket.py <python-port> <front-door-port>
"""
import asyncio
import json
import sys
import urllib.request

import websockets

JOB = "0a10b000-0000-4000-8000-000000000001"
SESSION = "0a5e0000-0000-4000-8000-000000000001"
JOB_STREAM = f"/api/v1/ws/{JOB}/stream"
CHAT_STREAM = f"/api/v1/ws/chat/{SESSION}/stream"


def ticket(port: int, chat: bool = False) -> str:
    path, body = ("/api/v1/ws/chat-ticket", {"session_id": SESSION}) if chat else ("/api/v1/ws/ticket", {"job_id": JOB})
    req = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=json.dumps(body).encode(),
                                 headers={"X-User-Id": "recorder-user", "Content-Type": "application/json"})
    return json.load(urllib.request.urlopen(req))["ticket"]


async def stream(port: int, t: str, path: str = JOB_STREAM) -> list:
    seen = []
    try:
        async with websockets.connect(f"ws://127.0.0.1:{port}{path}?ticket={t}", open_timeout=10) as ws:
            while len(seen) < 3:
                msg = json.loads(await asyncio.wait_for(ws.recv(), timeout=4))
                seen.append(sorted(msg) if isinstance(msg, dict) else msg)
    except websockets.ConnectionClosed as e:
        seen.append(("closed", e.rcvd.code if e.rcvd else None, e.rcvd.reason if e.rcvd else None))
    except websockets.InvalidStatus as e:  # closed before accept: Starlette answers the handshake with HTTP 403
        seen.append(("refused", e.response.status_code))
    except TimeoutError:
        seen.append("quiet")
    return seen


async def main(py: int, fd: int) -> int:
    results = {}
    for name, port in (("python", py), ("front door", fd)):
        results[name] = {
            "valid ticket": await stream(port, ticket(port)),
            "bad ticket": await stream(port, "not-a-ticket"),
            "chat ticket on its chat": await stream(port, ticket(port, chat=True), CHAT_STREAM),
            "chat ticket on a job": await stream(port, ticket(port, chat=True)),
            "job ticket on a chat": await stream(port, ticket(port), CHAT_STREAM),
        }
        print(name, json.dumps(results[name]))
    same = results["python"] == results["front door"]
    print("SAME" if same else "DIFFERENT")
    return 0 if same else 1

sys.exit(asyncio.run(main(int(sys.argv[1]), int(sys.argv[2]))))
