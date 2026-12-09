"""FastAPI application factory, security headers, static serving, and sample seeding."""

from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import Settings, get_settings
from app.db import get_conn, init_db
from app.routes import analyze, browse, matches, notifications, reports
from app.services.gemini import GeminiClient, build_gemini_client
from app.services.rate_limit import RateLimiter
from app.services.seed import seed_sample_reports

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"


def create_app(
    settings: Settings | None = None,
    gemini_client: GeminiClient | None = None,
) -> FastAPI:
    """Create and configure the FastAPI application."""
    cfg = settings or get_settings()
    ai_client = gemini_client or build_gemini_client(
        api_key=cfg.gemini_api_key,
        models=cfg.gemini_fallback_models,
        timeout_seconds=cfg.gemini_timeout_seconds,
    )

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        init_db(cfg.db_path)
        if cfg.seed_demo_data:
            with get_conn(cfg.db_path) as conn:
                seed_sample_reports(conn, ai_client, cfg)
        yield

    app = FastAPI(
        title="Lost & Found Detective",
        version="2.0.0",
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.gemini = ai_client
    app.state.rate_limiter = RateLimiter(
        max_requests=cfg.rate_limit_max_requests,
        window_seconds=cfg.rate_limit_window_seconds,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=cfg.cors_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type", "X-Report-Token"],
    )

    @app.middleware("http")
    async def add_security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self'; "
            "script-src 'self'; object-src 'none'; base-uri 'self'; "
            "form-action 'self'; frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
        response.headers["Permissions-Policy"] = (
            "geolocation=(self), camera=(), microphone=()"
        )
        return response

    app.include_router(reports.router)
    app.include_router(matches.router)
    app.include_router(notifications.router)
    app.include_router(analyze.router)
    app.include_router(browse.router)

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    if STATIC_DIR.is_dir():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

        @app.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
