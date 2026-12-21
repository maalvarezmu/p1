from fastapi import Depends, FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_session

app = FastAPI(title=settings.app_name)

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/health/db")
async def health_check_db(session: AsyncSession = Depends(get_session)):
    result = await session.execute(text("SELECT 1"))
    value = result.scalar_one()
    return {"status": "ok", "result": value}