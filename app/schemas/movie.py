from pydantic import BaseModel, ConfigDict


class MovieRead(BaseModel):
    # allow building this schema straight from a SQLAlchemy Movie object
    model_config = ConfigDict(from_attributes=True)

    id: int
    title: str
    overview: str | None
    poster_path: str | None
    runtime_minutes: int | None
