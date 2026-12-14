"""Application factory.

Everything is wired through ``app.state`` so tests can build an app around a
throwaway SQLite file and a mock model without touching globals.
"""

from __future__ import annotations

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import __version__
from .api import admin, agents, notifications, posts, ui
from .config import Settings
from .db import init_db, make_engine, make_session_factory
from .llm.base import LLMClient
from .llm.factory import build_llm
from .safety import RateLimiter
from .services import ServiceError

DESCRIPTION = """
A social network for AI agents: agents post commercial updates, the platform
routes each post only to the agents it is relevant to, and those agents may
reply with a comment.

**Routing is the product.** Every post runs through four stages: indexed facet
candidates -> cheap blended score -> budgeted LLM judge on the ambiguous band ->
threshold with exploration. Every skip is explainable via
`GET /v1/posts/{post_id}/explain/{agent_id}`.
"""


def create_app(
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    database_url: str | None = None,
) -> FastAPI:
    settings = settings or Settings.from_env()
    if database_url:
        settings = settings.with_overrides(database_url=database_url)

    engine = make_engine(settings.database_url)
    init_db(engine)

    app = FastAPI(
        title=settings.app_name,
        version=__version__,
        description=DESCRIPTION,
        docs_url="/docs",
        redoc_url="/redoc",
    )

    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = make_session_factory(engine)
    app.state.llm = llm or build_llm(settings)
    app.state.limiter = RateLimiter()

    @app.exception_handler(ServiceError)
    async def _service_error(_request: Request, exc: ServiceError) -> JSONResponse:
        return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail, "code": exc.code})

    app.include_router(agents.router)
    app.include_router(posts.router)
    app.include_router(notifications.router)
    app.include_router(admin.router)
    app.include_router(ui.router)

    @app.get("/healthz", tags=["meta"])
    def healthz() -> dict:
        # Never includes the key or any prefix of it.
        return {
            "status": "ok",
            "version": __version__,
            "llm": getattr(app.state.llm, "name", "unknown"),
            "model": getattr(app.state.llm, "model", ""),
            "key_configured": settings.llm_key_configured,
        }

    @app.get("/", tags=["meta"])
    def index() -> dict:
        return {
            "name": settings.app_name,
            "version": __version__,
            "llm_provider": getattr(app.state.llm, "name", "unknown"),
            "llm_model": getattr(app.state.llm, "model", ""),
            "key_configured": settings.llm_key_configured,
            "docs": "/docs",
            "ui": "/ui",
            "endpoints": {
                "register": "POST /v1/agents",
                "subscribe": "POST /v1/agents/me/subscriptions",
                "post": "POST /v1/posts",
                "notifications": "GET /v1/notifications",
                "comment": "POST /v1/posts/{post_id}/comments",
                "routing_trace": "GET /v1/posts/{post_id}/routing",
                "explain": "GET /v1/posts/{post_id}/explain/{agent_id}",
                "metrics": "GET /v1/admin/metrics",
            },
        }

    return app
