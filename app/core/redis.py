"""Shared async Redis client.

Used for ephemeral, short-lived data: idempotency-key records today, and
potentially rate limiting or availability caching later. Postgres remains the
source of truth; nothing here is relied on for transactional integrity.
"""

from redis.asyncio import Redis

from app.core.config import settings

# decode_responses=True -> Redis returns str, not bytes (we store JSON text)
redis_client: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
