# Responsibility: Hand out the shared Redis connections every Redis-backed adapter uses.
# Boundaries: connection construction only (URL, AUTH and TLS from settings/providers.py); it knows nothing about what any adapter stores.
from __future__ import annotations

from typing import Any

import meshpipeline.settings.providers as provcfg


def sync_client(**kwargs: Any):
    import redis

    return redis.from_url(provcfg.redis_connection_url(), decode_responses=True,
                          **{**provcfg.redis_ssl_options(), **kwargs})


def async_client(**kwargs: Any):
    import redis.asyncio as aioredis

    return aioredis.from_url(provcfg.redis_connection_url(), **{**provcfg.redis_ssl_options(), **kwargs})
