"""Redis AUTH and in-transit encryption settings (pen test B-08).

The defaults must leave REDIS_URL exactly as stated - nothing may change for a deployment that has
not enabled AUTH or TLS on its instance - and the password must reach the client without ever being
part of a value the deploy writes anywhere.
"""
from __future__ import annotations

import ssl
from pathlib import Path

from meshpipeline.settings.redis_connection import connection_url, ssl_options

REPO = Path(__file__).resolve().parents[3]


def test_defaults_leave_the_url_untouched():
    for url in ("redis://localhost:6379/0", "redis://10.62.22.164:6379/0", "redis://redis:6379/0"):
        assert connection_url(url) == url
        assert connection_url(url, "", False) == url
    assert ssl_options(False, "/etc/ca.pem") == {}


def test_the_password_is_quoted_into_the_authority():
    url = connection_url("redis://10.0.0.3:6379/0", "p@ss/w:rd", False)
    assert url == "redis://:p%40ss%2Fw%3Ard@10.0.0.3:6379/0"


def test_tls_switches_the_scheme_and_keeps_the_port():
    assert connection_url("redis://10.0.0.3:6378/0", "", True) == "rediss://10.0.0.3:6378/0"
    assert connection_url("redis://10.0.0.3:6378/0", "pw", True) == "rediss://:pw@10.0.0.3:6378/0"


def test_a_url_that_already_carries_credentials_keeps_them():
    assert connection_url("redis://:local@redis:6379/0", "other", False) == "redis://:local@redis:6379/0"


def test_tls_always_verifies_the_server():
    opts = ssl_options(True, "/etc/hexera/redis-ca/ca.pem")
    assert opts["ssl_cert_reqs"] == ssl.CERT_REQUIRED
    assert opts["ssl_ca_certs"] == "/etc/hexera/redis-ca/ca.pem"
    assert opts["ssl_check_hostname"] is False
    assert ssl_options(True, "/x.pem", check_hostname=True)["ssl_check_hostname"] is True


def test_every_redis_client_dials_the_built_url():
    shared = (REPO / "src/meshpipeline/adapters/_shared/redis_client.py").read_text(encoding="utf-8")
    assert "provcfg.REDIS_URL" not in shared
    assert shared.count("provcfg.redis_connection_url()") == 2
    celery = (REPO / "src/meshpipeline/adapters/pipeline_execution/celery_app.py").read_text(encoding="utf-8")
    assert "broker_use_ssl=provcfg.redis_ssl_options()" in celery
    assert "redis_backend_use_ssl=provcfg.redis_ssl_options()" in celery


def test_the_worker_reads_the_auth_string_by_name_and_mounts_the_ca():
    startup = (REPO / "deploy/gcp/worker/startup.sh").read_text(encoding="utf-8")
    assert '"REDIS_PASSWORD:redis-password-secret"' in startup
    assert startup.count('${REDIS_CA_MOUNT[@]+"${REDIS_CA_MOUNT[@]}"}') == 4
