from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_name: str = "Seat Reservation Engine"
    debug: bool = False

    database_url: str = "postgresql+psycopg://seat_user:change_me@localhost:5432/seat_reservation"

settings = Settings()
