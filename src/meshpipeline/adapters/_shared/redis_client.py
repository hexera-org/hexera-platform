# Responsibility: Hand out the shared Redis connections every Redis-backed adapter uses.
# Boundaries: connection construction only (URL, AUTH and TLS from settings/providers.py); it knows nothing about what any adapter stores.
from __future__ import annotations

from typing import Any

import meshpipeline.settings.providers as provcfg


def sync_client(**kwargs: Any):
    import redis

    return redis.from_url(provcfg.redis_connection_url(), decode_responses=True,
                          **{**provcfg.redis_ssl_options(), **kwargs})


def async_ssl_options() -> dict[str, object]:
    # redis-py's asyncio RedisSSLContext (5.x) only sets cert_reqs when it is given as a STRING
    # ("none" / "optional" / "required"); an ssl.VerifyMode leaves the attribute unset and every
    # connection then fails with "'RedisSSLContext' object has no attribute 'cert_reqs'". The sync
    # client and Celery accept both forms, so only the async path converts.
    import ssl

    opts = dict(provcfg.redis_ssl_options())
    reqs = opts.get("ssl_cert_reqs")
    if isinstance(reqs, ssl.VerifyMode):
        opts["ssl_cert_reqs"] = {ssl.CERT_NONE: "none", ssl.CERT_OPTIONAL: "optional",
                                 ssl.CERT_REQUIRED: "required"}[reqs]
    return opts


def async_client(**kwargs: Any):
    import redis.asyncio as aioredis

    return aioredis.from_url(provcfg.redis_connection_url(), **{**async_ssl_options(), **kwargs})
