import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo
from dotenv import load_dotenv

@dataclass(frozen=True)
class Settings:
    environment: str
    timezone: ZoneInfo
    currency: str


def get_settings() -> Settings:
    load_dotenv(override=False)
    environment = os.getenv("APP_ENV", "local")
    if environment not in {"local", "test", "production"}:
        raise ValueError("Invalid APP_ENV")
    currency = os.getenv("APP_CURRENCY", "MXN")
    if currency != "MXN":
        raise ValueError("Only MXN is supported in this foundation")
    return Settings(environment, ZoneInfo(os.getenv("APP_TIMEZONE", "America/Mexico_City")), currency)
