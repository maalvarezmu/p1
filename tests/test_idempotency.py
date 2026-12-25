"""Tests for the idempotency layer (store/get response, Redis-backed).

An Idempotency-Key lets a client safely retry an unsafe POST: the first
successful response is stored, and a retry with the same key replays it
instead of re-running the operation. These tests verify the store/replay
cycle and that keys are scoped per operation and per user.
"""

from app.core.idempotency import get_stored_response, store_response


async def test_unseen_key_returns_none(redis):
    result = await get_stored_response("confirm", user_id=1, key="abc")
    assert result is None

async def test_stored_response_is_replayed(redis):
    body = {"order_id": 10, "status": "confirmed"}
    await store_response("confirm", user_id=1, key="abc", status=200, body=body)

    replayed = await get_stored_response("confirm", user_id=1, key="abc")
    assert replayed == {"status": 200, "body": body}

async def test_key_is_scoped_per_user(redis):
    body = {"order_id": 10}
    await store_response("confirm", user_id=1, key="shared", status=200, body=body)

    # Same key, different user -> must not leak the other user's result.
    other = await get_stored_response("confirm", user_id=2, key="shared")
    assert other is None

async def test_key_is_scoped_per_operation(redis):
    body = {"order_id": 10}
    await store_response("confirm", user_id=1, key="shared", status=200, body=body)

    # Same key and user, different operation scope -> independent.
    other = await get_stored_response("cancel", user_id=1, key="shared")
    assert other is None

async def test_ttl_is_set(redis):
    await store_response("confirm", user_id=1, key="abc", status=200, body={})

    # The record must expire, not live forever.
    ttl = await redis.ttl("idem:confirm:1:abc")
    assert ttl > 0
