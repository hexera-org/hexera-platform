# Responsibility: Turn the deployment's Redis settings into the URL and TLS options a client dials with.
# Boundaries: pure string and dict construction; it opens no connection and reads no environment.
"""How a process reaches Redis once AUTH and in-transit encryption are on (pen test B-08).

The deployment states three things separately, and none of them carries a credential in a
readable place:

- ``REDIS_URL`` - host, port and database only (``redis://10.0.0.3:6379/0``). It lands in Cloud Run
  specs, instance metadata and the worker env object, so a credentialed URL there is refused by the
  deploy scripts.
- ``REDIS_PASSWORD`` - the Memorystore AUTH string, injected from Secret Manager at process start
  (a Cloud Run secret reference, or ``startup.sh`` on a worker). Empty means no AUTH.
- ``REDIS_TLS`` and ``REDIS_TLS_CA_CERT_FILE`` - in-transit encryption, verified against the
  instance's own server CA. Off by default.

The URL this module builds holds the password and lives only in process memory. With every
setting at its default, it returns ``REDIS_URL`` unchanged, so a deployment that has not enabled
AUTH or TLS behaves exactly as before.
"""
from __future__ import annotations

import ssl
from urllib.parse import quote, urlsplit, urlunsplit


def connection_url(url: str, password: str = "", tls: bool = False) -> str:
    """``url`` with the AUTH password in its authority and, under ``tls``, the ``rediss`` scheme.

    The port is left as stated: a Memorystore instance with in-transit encryption reports 6378,
    and create-data-tier.sh writes REDIS_URL from what the instance reports.

    A URL that already carries credentials keeps them: that is the local stack's own form, and the
    deploy scripts refuse one before it reaches a hosted runtime.
    """
    if not password and not tls:
        return url
    parts = urlsplit(url)
    scheme = parts.scheme
    if tls and scheme == "redis":
        scheme = "rediss"
    netloc = parts.netloc
    host_port = netloc.rsplit("@", 1)[-1]
    has_credentials = "@" in netloc
    if password and not has_credentials:
        netloc = f":{quote(password, safe='')}@{host_port}"
    return urlunsplit((scheme, netloc, parts.path, parts.query, parts.fragment))


def ssl_options(tls: bool, ca_cert_file: str = "", check_hostname: bool = False) -> dict[str, object]:
    """The redis-py / kombu / Celery TLS keyword arguments, or ``{}`` when TLS is off.

    The certificate is always VERIFIED against ``ca_cert_file``, the instance's own server CA
    (``gcloud redis instances describe ... --format='value(serverCaCerts[].cert)'``). Hostname
    checking is a separate switch and is off by default: clients dial Memorystore by private IP, and
    Google does not document an IP subject alternative name on its server certificate. The CA is
    unique to the instance, so a valid chain already identifies it.
    """
    if not tls:
        return {}
    options: dict[str, object] = {
        "ssl_cert_reqs": ssl.CERT_REQUIRED,
        "ssl_check_hostname": check_hostname,
    }
    if ca_cert_file:
        options["ssl_ca_certs"] = ca_cert_file
    return options
