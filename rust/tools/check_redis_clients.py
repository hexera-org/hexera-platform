"""check_redis_tls.sh's Python half of the client comparison: redis-py's blocking and asyncio clients (as
adapters/_shared/redis_client builds them) and kombu's broker connection (celery_app's transport options), each
connecting to REDIS_URL and writing `tls-check:py:<client>`, printed as `LIVE <client> ok|refused (<error>)`."""
import asyncio
import os
import sys

sys.modules["dotenv"] = None  # hermetic: nothing here reads the developer's .env
import redis  # noqa: E402
import redis.asyncio as aioredis  # noqa: E402
from kombu import Connection  # noqa: E402

URL = os.environ["REDIS_URL"]
# celery_app's broker transport options (_SOCKET_OPTIONS)
OPTS = {"socket_timeout": 30, "socket_connect_timeout": 10, "socket_keepalive": True, "health_check_interval": 25,
        "retry_on_timeout": True}


def outcome(name, step):
    try:
        step()
        print(f"LIVE {name} ok")
    except Exception as e:  # noqa: BLE001 - any refusal is the outcome
        print(f"LIVE {name} refused ({type(e).__name__}: {e})")


def blocking():
    redis.from_url(URL, socket_timeout=5, socket_connect_timeout=5).set("tls-check:py:sync", "sync")


async def asyncio_client():
    c = aioredis.from_url(URL, socket_timeout=5, socket_connect_timeout=5)
    try:
        await c.set("tls-check:py:async", "async")
    finally:
        await c.aclose()


def broker():
    with Connection(URL, transport_options=OPTS, connect_timeout=10) as conn:
        conn.default_channel.client.set("tls-check:py:broker", "broker")


outcome("sync", blocking)
outcome("async", lambda: asyncio.run(asyncio_client()))
outcome("broker", broker)
