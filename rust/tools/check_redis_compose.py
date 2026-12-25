"""The B-08 composition table: for each (REDIS_URL, REDIS_PASSWORD, REDIS_TLS, REDIS_TLS_CA_CERT_FILE,
REDIS_TLS_CHECK_HOSTNAME), what the installed redis-py 5.2.1 (adapters/_shared/redis_client: from_url(connection_url,
**{**ssl_options, **kwargs})), kombu 5.4.2 (Celery's broker: ssl=broker_use_ssl) and Celery 5.4.0's result backend
(redis_backend_use_ssl) do, as the canonical lines of redis_client/tests.rs `render`.
Writes rust/app/src/redis_client/compose.jsonl (with the expected lines: Python's own, or Err where Python raises
or has a setting rust/app/src/redis_client.rs does not model), which redis_client::tests::every_setting_composes_as_python_does
reads. Run from the repository root: .venv/bin/python -I rust/tools/check_redis_compose.py"""
import json
import ssl
import sys
import types
from pathlib import Path

sys.modules["dotenv"] = None  # hermetic: nothing here reads the developer's .env
ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
import redis  # noqa: E402
import redis.asyncio as aioredis  # noqa: E402
from celery import Celery  # noqa: E402
from celery.backends.redis import RedisBackend  # noqa: E402
from kombu import Connection as KConnection  # noqa: E402
from kombu.transport.redis import Channel  # noqa: E402

from meshpipeline.settings.redis_connection import connection_url, ssl_options  # noqa: E402

# gen_table.py's canonical line and celery_app's broker transport options
_REQS = {ssl.CERT_NONE: "none", ssl.CERT_OPTIONAL: "optional", ssl.CERT_REQUIRED: "required"}


def _s(v):
    return "-" if v is None else json.dumps(v, ensure_ascii=False)


def _line(kind, where, db, user, pw, tls):
    out = f"{kind} {where} db={db} user={_s(user)} pass={_s(pw)}"
    if tls is not None:
        reqs, check, ca, cert, key = tls
        out += f" tls(reqs={reqs} host_check={'true' if check else 'false'} ca={_s(ca)} cert={_s(cert)} key={_s(key)})"
    return out


g = types.SimpleNamespace(REQS=_REQS, s=_s, line=_line, OPTS={
    "socket_timeout": 30, "socket_connect_timeout": 10, "socket_keepalive": True,
    "socket_keepalive_options": {4: 60, 5: 15, 6: 4}, "health_check_interval": 25, "retry_on_timeout": True})

KW = {"socket_timeout": 5, "socket_connect_timeout": 5}


def sync_view(url, opts):
    pool = redis.ConnectionPool.from_url(url, **{**opts, **KW})
    c = pool.make_connection()
    extra = []
    if c.client_name is not None or c.protocol not in (2, "2"):
        extra.append("client_name/protocol")
    if getattr(c, "socket_keepalive", False) or c.health_check_interval or c.retry_on_timeout:
        extra.append("keepalive/health/retry")
    if c.username and not c.password:
        extra.append("username without password")
    if isinstance(c, redis.UnixDomainSocketConnection):
        return g.line("unix", g.s(c.path), c.db, c.username, c.password, None), extra
    tls = None
    if isinstance(c, redis.SSLConnection):
        if bool(c.certfile) != bool(c.keyfile):
            extra.append("client cert half")
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = c.check_hostname
            ctx.verify_mode = c.cert_reqs
        except ValueError as e:
            extra.append(f"every connect raises ValueError: {e}")
        tls = (g.REQS[c.cert_reqs], c.check_hostname, c.ca_certs, c.certfile, c.keyfile)
    return g.line("tcp", f"{c.host}:{c.port}", c.db, c.username, c.password, tls), extra


def async_opts(opts):
    """adapters/_shared/redis_client.async_ssl_options() over these options (main #698): `ssl_cert_reqs` as its str."""
    opts = dict(opts)
    if isinstance(opts.get("ssl_cert_reqs"), ssl.VerifyMode):
        opts["ssl_cert_reqs"] = {ssl.CERT_NONE: "none", ssl.CERT_OPTIONAL: "optional",
                                 ssl.CERT_REQUIRED: "required"}[opts["ssl_cert_reqs"]]
    return opts


def async_view(url, opts):
    c = aioredis.ConnectionPool.from_url(url, **{**async_opts(opts), **KW}).make_connection()
    if isinstance(c, aioredis.UnixDomainSocketConnection):
        return g.line("unix", g.s(c.path), c.db, c.username, c.password, None)
    tls = None
    if isinstance(c, aioredis.SSLConnection):
        x = c.ssl_context
        tls = (g.REQS[x.cert_reqs], x.check_hostname, x.ca_certs, x.certfile, x.keyfile)
    return g.line("tcp", f"{c.host}:{c.port}", c.db, c.username, c.password, tls)


def redis_py(url, opts):
    try:
        v, extra = sync_view(url, opts)
    except Exception as e:  # noqa: BLE001
        return f"raise {type(e).__name__}: {e}"
    try:
        a = async_view(url, opts)
    except Exception as e:  # noqa: BLE001
        a = f"raise {type(e).__name__}: {e}"
    if a != v:
        extra.append(f"asyncio connects otherwise: {a}")
    return v + (f" +extra({', '.join(extra)})" if extra else "")


def kombu(url, opts):
    try:
        conn = KConnection(url, ssl=opts or None)
        fake = types.SimpleNamespace(
            connection=types.SimpleNamespace(client=conn, default_port=6379),
            max_connections=10, connection_class=redis.Connection, connection_class_ssl=redis.SSLConnection,
            **g.OPTS)
        fake._prepare_virtual_host = Channel._prepare_virtual_host.__get__(fake)
        fake._filter_tcp_connparams = Channel._filter_tcp_connparams.__get__(fake)
        c = redis.ConnectionPool(**Channel._connparams(fake)).make_connection()
    except Exception as e:  # noqa: BLE001
        return f"raise {type(e).__name__}: {e}"
    extra = []
    tls = None
    if isinstance(c, redis.SSLConnection):
        if bool(c.certfile) != bool(c.keyfile):
            extra.append("client cert half")
        if c.check_hostname not in (True, False):
            extra.append(f"check_hostname {c.check_hostname!r}")
        try:
            ctx = ssl.create_default_context()
            ctx.check_hostname = bool(c.check_hostname)
            ctx.verify_mode = c.cert_reqs
        except ValueError as e:
            extra.append(f"every connect raises ValueError: {e}")
        tls = (g.REQS[c.cert_reqs], bool(c.check_hostname), c.ca_certs, c.certfile, c.keyfile)
    if c.username and not c.password:
        extra.append("username without password")
    if isinstance(c, redis.UnixDomainSocketConnection):
        return "unix (extra)"
    v = g.line("tcp", f"{c.host}:{c.port}", c.db, c.username, c.password, tls)
    return v + (f" +extra({', '.join(extra)})" if extra else "")


def backend(url, opts):
    app = Celery("check", set_as_current=False)
    app.conf.redis_backend_use_ssl = opts or None
    try:
        RedisBackend(url=url, app=app)
        return "ok"
    except Exception as e:  # noqa: BLE001
        return f"raise {type(e).__name__}"


URLS = ["redis://localhost:6379/0", "redis://10.0.0.3:6378/0", "rediss://10.0.0.3:6378/0", "redis://:own@h:6379/1",
        "redis://user:pw@h/2", "rediss://h:6378/0?ssl_cert_reqs=none", "rediss://h/0?ssl_cert_reqs=optional&ssl_check_hostname=true",
        "redis://h/0?ssl_ca_certs=/url/ca.pem", "rediss://h/0?ssl_ca_certs=/url/ca.pem", "rediss://h/0?ssl_check_hostname=false",
        "rediss://h/0?ssl_check_hostname=true", "rediss://h/0?ssl_cert_reqs=bogus", "unix:///tmp/redis.sock",
        "unix:///tmp/redis.sock?db=3", "redis:///0", "REDIS://h/0", "  redis://h/0", "redis://h/0?db=4",
        "redis://[::1]:6379/0", "redis://h/0?password=q", "redis://h/0?username=u", "rediss://h/0?ssl_cert_reqs=%2572equired",
        "redis://h:6379", "rediss://h/0?ssl_certfile=/c.pem&ssl_keyfile=/k.pem", "redis://h/0?ssl_cert_reqs=required",
        "redis://u:@h/0", "redis://[::1/0", "rediss://h/0?ssl_cert_reqs=CERT_NONE", "redis://h/0\n"]
PASSWORDS = ["", "s3cret", "p@ss:w/rd?#[]%+ &=", " spaced ", "\u3000pässwörd\u3000", "密码🔑", "\t"]
TLS = [(False, "", False), (True, "", False), (True, "/etc/redis/ca.pem", False), (True, "/etc/redis/ca.pem", True),
       (False, "/etc/redis/ca.pem", True), (True, "", True)]
ASYNC = "+extra(asyncio connects otherwise: raise AttributeError: 'RedisSSLContext' object has no attribute 'cert_reqs')"
rows = []
for url in URLS:
    for raw in PASSWORDS:
        for tls, ca, check in TLS:
            row = {"url": url, "password": raw, "tls": tls, "ca": ca, "check": check}
            try:
                composed = connection_url(url, raw.strip(), tls)
            except Exception as e:  # noqa: BLE001
                row.update(redis_py=f"raise {type(e).__name__}", kombu=f"raise {type(e).__name__}", backend=f"raise {type(e).__name__}")
                rows.append(row)
                continue
            opts = ssl_options(tls, ca, check)
            row.update(redis_py=redis_py(composed, opts), kombu=kombu(composed, opts), backend=backend(composed, opts))
            rows.append(row)

with open(ROOT / "rust/app/src/redis_client/compose.jsonl", "w", encoding="utf-8") as out:
    for r in rows:
        for f in ("redis_py", "kombu"):
            py = r[f]
            bare = py[: -len(ASYNC) - 1] if py.endswith(" " + ASYNC) else py
            r["want_" + f] = "Err" if py.startswith("raise") or "+extra(" in bare else py
        out.write(json.dumps(r, ensure_ascii=False) + "\n")
print(f"{len(rows)} rows")
