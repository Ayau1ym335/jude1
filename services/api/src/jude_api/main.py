"""App factory; every router is mounted under /api/v1 (IF-01)."""

from fastapi import FastAPI

from jude_api import __version__
from jude_api.platform import health

API_PREFIX = "/api/v1"


def create_app() -> FastAPI:
    app = FastAPI(
        title="Jude API",
        version=__version__,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=None,
        redoc_url=None,
    )
    app.include_router(health.router, prefix=API_PREFIX)
    return app


app = create_app()
