import json
import os

import redis

STATS_CACHE_KEY = "events:stats"
STATS_CACHE_TTL = 60

_redis_client: redis.Redis | None = None


def get_redis() -> redis.Redis:
    global _redis_client
    if _redis_client is None:
        url = os.getenv("REDIS_URL", "redis://redis:6379/0")
        _redis_client = redis.from_url(url, decode_responses=True)
    return _redis_client


def get_cached_stats() -> dict | None:
    try:
        raw = get_redis().get(STATS_CACHE_KEY)
        return json.loads(raw) if raw is not None else None
    except redis.RedisError:
        return None


def set_cached_stats(data: dict) -> None:
    try:
        get_redis().setex(
            STATS_CACHE_KEY,
            STATS_CACHE_TTL,
            json.dumps(data, ensure_ascii=False),
        )
    except redis.RedisError:
        pass


def invalidate_stats_cache() -> None:
    try:
        get_redis().delete(STATS_CACHE_KEY)
    except redis.RedisError:
        pass
