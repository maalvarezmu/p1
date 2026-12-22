from fastapi import Depends, FastAPI, Request
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_session
from app.models import Movie
from app.routers import movies

app = FastAPI(title=settings.app_name)

app.mount("/static", StaticFiles(directory="app/static"), name="static")

templates = Jinja2Templates(directory="app/templates")

app.include_router(movies.router)

@app.get("/", response_class=HTMLResponse)
async def home(request: Request, session: AsyncSession = Depends(get_session)):
    result = await session.execute(select(Movie).order_by(Movie.title))
    movies_list = result.scalars().all()
    return templates.TemplateResponse(
        request=request,
        name="movies.html",
        context={"movies": movies_list},
    )

@app.get("/health")
def health_check():
    return {"status": "ok"}

@app.get("/health/db")
async def health_check_db(session: AsyncSession = Depends(get_session)):
    result = await session.execute(text("SELECT 1"))
    value = result.scalar_one()
    return {"database": "ok", "result": value}
