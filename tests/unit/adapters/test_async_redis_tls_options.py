# Responsibility: Pin that the async Redis client gets TLS options its RedisSSLContext can apply.
import ssl

from meshpipeline.adapters._shared import redis_client


def test_async_options_give_cert_reqs_as_a_string(monkeypatch, tmp_path):
    ca = tmp_path / "ca.pem"
    ca.write_text("x")
    monkeypatch.setattr(redis_client.provcfg, "redis_ssl_options",
                        lambda: {"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_check_hostname": False,
                                 "ssl_ca_certs": str(ca)})
    opts = redis_client.async_ssl_options()
    assert opts["ssl_cert_reqs"] == "required"
    assert opts["ssl_ca_certs"] == str(ca)


def test_async_ssl_context_accepts_the_options(monkeypatch, tmp_path):
    from redis.asyncio.connection import RedisSSLContext

    monkeypatch.setattr(redis_client.provcfg, "redis_ssl_options",
                        lambda: {"ssl_cert_reqs": ssl.CERT_REQUIRED, "ssl_check_hostname": False})
    opts = redis_client.async_ssl_options()
    ctx = RedisSSLContext(cert_reqs=opts["ssl_cert_reqs"], check_hostname=False)
    assert ctx.cert_reqs == ssl.CERT_REQUIRED


def test_tls_off_stays_empty(monkeypatch):
    monkeypatch.setattr(redis_client.provcfg, "redis_ssl_options", lambda: {})
    assert redis_client.async_ssl_options() == {}
