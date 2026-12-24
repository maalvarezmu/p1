"""Opt-in idempotency for unsafe POSTs, backed by Redis.

When a client sends an Idempotency-Key header, the first successful response
(status + JSON body) is stored under a namespaced key. A retry with the same
key replays that stored response instead of re-running the operation, so a
lost response followed by a client retry never double-executes.
"""

import json

from app.core.redis import redis_client

# idempotency records live 24h; a network retry happens within seconds
IDEMPOTENCY_TTL_SECONDS = 24 * 60 * 60

def _redis_key(scope: str, user_id: int, key: str) -> str:
    # namespaced by operation and user so a reused key can't leak another's result
    return f"idem:{scope}:{user_id}:{key}"

async def get_stored_response(scope: str, user_id: int, key: str) -> dict | None:
    """Return the stored {status, body} for this key, or None if unseen."""
    raw = await redis_client.get(_redis_key(scope, user_id, key))
    return json.loads(raw) if raw is not None else None

async def store_response(
    scope: str, user_id: int, key: str, status: int, body: dict
) -> None:
    """Persist the response so a retry with the same key can replay it."""
    payload = json.dumps({"status": status, "body": body})
    await redis_client.setex(_redis_key(scope, user_id, key), IDEMPOTENCY_TTL_SECONDS, payload)
