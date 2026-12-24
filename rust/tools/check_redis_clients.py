"""check_redis_tls.sh's Python half of the client comparison: the app's own clients under the phase's settings
(REDIS_URL, REDIS_PASSWORD, REDIS_TLS, REDIS_TLS_CA_CERT_FILE, REDIS_TLS_CHECK_HOSTNAME): adapters/_shared/redis_client's
`sync_client` and `async_client` (redis-py, `from_url(redis_connection_url(), **{**redis_ssl_options(), **kwargs})`) and
celery_app's broker connection (kombu with `broker_use_ssl` and celery_app's transport options), each connecting and
writing `tls-check:py:<client>`, and celery_app's result backend (`redis_backend_use_ssl`), only built (Celery builds it
before any `apply_async`). Printed as `LIVE <client> ok|refused (<error>)`; a settings module that raises on import
(a `bool_env` ConfigurationError) refuses all four."""
import asyncio
import sys
from pathlib import Path

sys.modules["dotenv"] = None  # hermetic: nothing here reads the developer's .env
sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

CLIENTS = ("sync", "async", "broker", "backend")
try:
    from meshpipeline.adapters._shared.redis_client import async_client, sync_client
    from meshpipeline.adapters.pipeline_execution.celery_app import celery_app
except Exception as e:  # noqa: BLE001 - the settings refuse: nothing connects
    for name in CLIENTS:
        print(f"LIVE {name} refused ({type(e).__name__}: {e})")
    sys.exit(0)


def outcome(name, step):
    try:
        step()
        print(f"LIVE {name} ok")
    except Exception as e:  # noqa: BLE001 - any refusal is the outcome
        print(f"LIVE {name} refused ({type(e).__name__}: {e})")


def blocking():
    sync_client(socket_timeout=5, socket_connect_timeout=5).set("tls-check:py:sync", "sync")


async def asyncio_client():
    c = async_client(socket_timeout=5, socket_connect_timeout=5)
    try:
        await c.set("tls-check:py:async", "async")
    finally:
        await c.aclose()


def broker():
    with celery_app.connection_for_write() as conn:
        conn.default_channel.client.set("tls-check:py:broker", "broker")


outcome("sync", blocking)
outcome("async", lambda: asyncio.run(asyncio_client()))
outcome("broker", broker)
outcome("backend", lambda: celery_app.backend)
