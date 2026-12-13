"""FastAPI application entrypoint."""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.config import Settings, get_settings
from app.database import Database
from app.routers import auth_web, dashboard_web, n8n_api
from app.utils import mask_proxy, utc_iso_to_local_display, utc_iso_to_local_input

APP_DIR = Path(__file__).resolve().parent


def create_app(settings: Optional[Settings] = None) -> FastAPI:
    cfg = settings or get_settings()
    db = Database(db_path=cfg.database_path, migrations_dir=cfg.migrations_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.run_migrations()
        yield

    app = FastAPI(
        title=cfg.app_name,
        version="1.0.0",
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )

    app.state.settings = cfg
    app.state.db = db

    templates = Jinja2Templates(directory=str(APP_DIR / "templates"))
    templates.env.filters["mask_proxy"] = mask_proxy
    templates.env.filters["fmt_local_dt"] = lambda val: utc_iso_to_local_display(val, cfg.timezone_offset_hours)
    templates.env.filters["to_local_input_dt"] = lambda val: utc_iso_to_local_input(val, cfg.timezone_offset_hours)
    app.state.templates = templates

    app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")

    @app.get("/health", tags=["system"])
    def healthcheck():
        with db.connect() as conn:
            conn.execute("SELECT 1").fetchone()
        return {"status": "ok"}

    app.include_router(auth_web.router)
    app.include_router(dashboard_web.router)
    app.include_router(n8n_api.router)

    return app


app = create_app()
