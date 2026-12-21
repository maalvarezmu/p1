from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.core.config import settings

# The engine manages the connection pool to Postgres.
engine = create_async_engine(
    settings.database_url,
    echo=settings.debug,  
    pool_pre_ping=True,   # check the connection is alive before using it
)

# Session factory: each request gets its own session.
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    expire_on_commit=False,
    autoflush=False,
)

async def get_session() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI dependency: open a session per request and close it at the end."""
    async with AsyncSessionLocal() as session:
        yield session
