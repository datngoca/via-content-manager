"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


@dataclass(frozen=True)
class Settings:
    app_name: str
    database_path: Path
    migrations_dir: Path
    admin_username: str
    admin_password: str
    secret_key: str
    n8n_api_key: str
    session_max_age: int
    cookie_secure: bool
    timezone_offset_hours: int
    host: str
    port: int


def get_settings() -> Settings:
    db_raw = os.getenv("DATABASE_PATH", str(BASE_DIR / "data" / "app.db"))
    db_path = Path(db_raw)
    if not db_path.is_absolute():
        db_path = (BASE_DIR / db_path).resolve()

    return Settings(
        app_name=os.getenv("APP_NAME", "ViaOps Manager"),
        database_path=db_path,
        migrations_dir=BASE_DIR / "migrations",
        admin_username=os.getenv("ADMIN_USERNAME", "admin"),
        admin_password=os.getenv("ADMIN_PASSWORD", "changeme123"),
        secret_key=os.getenv("SECRET_KEY", "dev-only-change-this-secret-key-in-production"),
        n8n_api_key=os.getenv("N8N_API_KEY", "n8n-dev-api-key-change-me"),
        session_max_age=int(os.getenv("SESSION_MAX_AGE", str(7 * 24 * 3600))),
        cookie_secure=os.getenv("COOKIE_SECURE", "false").lower() in ("1", "true", "yes"),
        timezone_offset_hours=int(os.getenv("TIMEZONE_OFFSET_HOURS", "7")),
        host=os.getenv("HOST", "0.0.0.0"),
        port=int(os.getenv("PORT", "8000")),
    )
