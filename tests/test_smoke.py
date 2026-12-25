"""Smoke test: confirms pytest-asyncio and the ASGI app wiring work."""

import httpx
from httpx import ASGITransport

from app.main import app


async def test_health_endpoint():
    transport = ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
