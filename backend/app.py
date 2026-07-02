"""FastAPI application factory.

Serves the REST/WebSocket API under /api and the static dashboard at /.
On startup it initializes the database and resumes the engine if it was left
running. Designed to be launched by uvicorn (see run.py) or embedded by the
desktop launcher (desktop/main.py).
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.api.routes import router
from backend.config import FRONTEND_DIR, get_settings
from backend.logging_config import setup_logging
from backend.storage.db import get_settings_profile, init_db, session_scope
from backend.trading.engine import get_engine
from backend.validation import validate_settings


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()
    with session_scope() as db:
        profile = get_settings_profile(db)
        resume = profile.engine_running
        v = validate_settings(profile)
        for issue in v.issues:
            import logging
            log = logging.getLogger("tradebot")
            if issue.level == "error":
                log.error("Config: %s", issue.message)
            else:
                log.warning("Config: %s", issue.message)
    if resume:
        get_engine().start()
    yield
    get_engine().stop()


def create_app() -> FastAPI:
    app = FastAPI(title="KuCoin TradeBot", version="1.0.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(router)

    @app.get("/health")
    def health():
        return {"status": "ok"}

    # Serve the dashboard.
    if FRONTEND_DIR.exists():
        app.mount("/assets", StaticFiles(directory=str(FRONTEND_DIR / "assets")), name="assets")

        @app.get("/")
        def index():
            return FileResponse(str(FRONTEND_DIR / "index.html"))

    return app


app = create_app()
