"""Small cache-backed fixed-window rate limiter (Redis cache in production)."""
import time

from django.core.cache import cache


def hit(key: str, limit: int, window_seconds: float) -> bool:
    """Register one hit. Returns True when the hit is allowed, False when the limit is exceeded."""
    bucket = int(time.time() // window_seconds)
    cache_key = f"rl:{key}:{bucket}"
    added = cache.add(cache_key, 1, timeout=int(window_seconds) + 2)
    if added:
        return True
    try:
        count = cache.incr(cache_key)
    except ValueError:
        cache.set(cache_key, 1, timeout=int(window_seconds) + 2)
        return True
    return count <= limit


def client_ip(request):
    forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
    if forwarded:
        return forwarded.split(",")[0].strip()[:64]
    return request.META.get("REMOTE_ADDR", "")[:64]
