from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Seat Reservation Engine"
    debug: bool = False

    database_url: str = ""
    tmdb_access_token: str = ""

settings = Settings()
