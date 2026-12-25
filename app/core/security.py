"""Simulated authentication: trust an X-User-Id header and resolve it to a User."""

from fastapi import Depends, Header, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_session
from app.models import User


async def get_current_user(
    x_user_id: int = Header(..., alias="X-User-Id"),
    session: AsyncSession = Depends(get_session),
) -> User:
    """Resolve the X-User-Id header to a real User row, or fail with 401."""
    user = await session.get(User, x_user_id)
    if user is None:
        raise HTTPException(status_code=401, detail="Unknown X-User-Id")
    return user
