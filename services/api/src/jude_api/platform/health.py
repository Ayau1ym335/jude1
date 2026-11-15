"""Liveness endpoint (XC-FND-02). Readiness and metrics follow in XC-FND-11."""

from fastapi import APIRouter

from jude_api import __version__

router = APIRouter(tags=["platform"])


@router.get("/health")
def health() -> dict[str, str]:
    """Report that the API process is up. Touches no database or storage."""
    return {"status": "ok", "service": "api", "version": __version__}
