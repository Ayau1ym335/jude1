"""FastAPI application factory.

/api/v1 holds the public API (IDR-05); /livez, /readyz and /metrics are internal probes
(XC-FND-11). Every request runs inside RequestContextMiddleware (correlation ID, request log
line, metrics, DS-24 500s); refusals use the DS-24 envelope (jude_api.platform.errors).
"""

from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
import os
import threading
from typing import Any

from fastapi import APIRouter, FastAPI
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
import psycopg

from jude_api.domain.aud import verify as audit_verify
from jude_api.domain.aud.export import router as audit_csv_router
from jude_api.domain.aud.routes import router as audit_router
from jude_api.domain.cas.prescriptions import router as prescriptions_router
from jude_api.domain.cas.routes import router as cases_router
from jude_api.domain.cas.secondary_use import router as secondary_use_router
from jude_api.domain.cfg.reason_categories import router as reason_categories_router
from jude_api.domain.cfg.routes import router as config_router
from jude_api.domain.iam.review import router as account_review_router
from jude_api.domain.iam.routes import router as auth_router
from jude_api.domain.iam.user_routes import router as users_router
from jude_api.domain.scn.cleanup import completion_handlers as cleanup_completions
from jude_api.domain.scn.cleanup import router as scan_cleanup_router
from jude_api.domain.scn.confirm import router as scan_confirm_router
from jude_api.domain.scn.gate import completion_handlers as gate_completions
from jude_api.domain.scn.gate import router as scan_gate_router
from jude_api.domain.scn.integrity import completion_handlers as integrity_completions
from jude_api.domain.scn.integrity import router as scan_integrity_router
from jude_api.domain.scn.metadata import router as scan_metadata_router
from jude_api.domain.scn.original import router as scan_original_router
from jude_api.domain.scn.outcome import router as scan_outcome_router
from jude_api.domain.scn.override import router as scan_override_router
from jude_api.domain.scn.parse import completion_handlers as scan_completions
from jude_api.domain.scn.routes import router as scans_router
from jude_api.domain.scn.size_check import completion_handlers as size_completions
from jude_api.domain.scn.size_check import router as scan_size_router
from jude_api.domain.scn.units import completion_handlers as unit_completions
from jude_api.domain.scn.units import router as scan_unit_router
from jude_api.domain.uix.about import intended_use
from jude_api.domain.uix.about import router as about_router
from jude_api.domain.uix.display import router as display_router
from jude_api.domain.uix.formatting import router as formatting_router
from jude_api.domain.uix.selection import router as selection_router
from jude_api.platform import completion, config_safety, deps
from jude_api.platform.authz import assert_every_route_authorised
from jude_api.platform.blb_routes import router as blobs_router
from jude_api.platform.deps import requester
from jude_api.platform.errors import install_error_handlers
from jude_api.platform.iam import assert_mutations_need_a_session
from jude_api.platform.idempotency import assert_mutations_are_idempotent
from jude_api.platform.job_routes import router as jobs_router
from jude_api.platform.middleware import Metrics, RequestContextMiddleware
from jude_api.platform.probes import DEFAULT_CHECKS, Check, probe_router
from jude_api.platform.schemas import ERROR_RESPONSES, HealthResponse
from jude_platform.dbconn import connect_timeout_s
from jude_platform.logs import build_version, configure_logging

API_PREFIX = "/api/v1"
# Version of the contract document (IF-01): the major version of the URI. Additive changes keep
# it; a breaking change means /api/v2. The build version is in /metrics and in every log line.
API_CONTRACT_VERSION = "1"
DISTRIBUTION = "jude-api"

DbCheck = Callable[[], None]


def postgres_check() -> None:
    """Raise if Postgres is not reachable. Reads JUDE_DATABASE_URL."""
    url = os.environ["JUDE_DATABASE_URL"]
    with psycopg.connect(url, connect_timeout=connect_timeout_s()) as conn:
        conn.execute("SELECT 1")


def operation_id(route: APIRoute) -> str:
    """Stable operationId = the endpoint function name (the generated client's method names)."""
    return route.name


def create_app(
    db_check: DbCheck = postgres_check,
    readiness_checks: Mapping[str, Check] = DEFAULT_CHECKS,
    *,
    test_only_routes: bool = False,
) -> FastAPI:
    """The API. ``test_only_routes`` mounts the walking-skeleton routes (XC-WSK-01): only in a
    test environment (FN-CFG-07), so they are never part of the production contract."""
    version = build_version(DISTRIBUTION)
    app = FastAPI(
        title="Jude API",
        version=API_CONTRACT_VERSION,
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=None,
        redoc_url=None,
        generate_unique_id_function=operation_id,
    )
    metrics = Metrics("api", version)
    app.add_middleware(RequestContextMiddleware, metrics=metrics)
    install_error_handlers(app)

    router = APIRouter(prefix=API_PREFIX, responses=ERROR_RESPONSES)

    @router.get(
        "/health",
        response_model=HealthResponse,
        responses={503: {"model": HealthResponse, "description": "Database unreachable"}},
    )
    def health() -> JSONResponse:
        try:
            db_check()
        except Exception:  # any failure means "not healthy"; details stay out of the response
            return JSONResponse(
                status_code=503,
                content={"status": "unavailable", "service": "api", "checks": {"database": "fail"}},
            )
        return JSONResponse(
            status_code=200,
            content={"status": "ok", "service": "api", "checks": {"database": "ok"}},
        )

    app.include_router(router)
    app.include_router(jobs_router)
    app.include_router(blobs_router)
    app.include_router(display_router)
    app.include_router(selection_router)
    app.include_router(formatting_router)
    app.include_router(config_router)
    app.include_router(cases_router)
    app.include_router(audit_router)
    app.include_router(audit_csv_router)
    app.include_router(scans_router)
    app.include_router(scan_original_router)
    app.include_router(scan_confirm_router)
    app.include_router(scan_integrity_router)
    app.include_router(scan_gate_router)
    app.include_router(scan_override_router)
    app.include_router(scan_outcome_router)
    app.include_router(scan_cleanup_router)
    app.include_router(reason_categories_router)
    app.include_router(scan_size_router)
    app.include_router(scan_unit_router)
    app.include_router(secondary_use_router)
    app.include_router(scan_metadata_router)
    app.include_router(about_router)
    if test_only_routes:
        from jude_api.domain.wsk.routes import router as wsk_router

        app.include_router(wsk_router)
    app.include_router(auth_router)
    app.include_router(account_review_router)  # before /users/{user_id}
    app.include_router(users_router)
    app.include_router(prescriptions_router)  # FN-CAS-07
    app.include_router(probe_router(metrics, readiness_checks))
    assert_mutations_need_a_session(app, requester)  # deny by default (FN-IAM-02, SEC-20)
    intended_use()  # SAF-01: a malformed statement file stops the start (fail fast)
    assert_every_route_authorised(app)  # deny by default (FN-IAM-04)
    assert_mutations_are_idempotent(app)  # exactly-once mutations (FN-API-01, NFR-07)
    return app


def build() -> FastAPI:
    """Entry point for uvicorn (``--factory jude_api.main:build``): logging first, then the app,
    then the job completion handler (FN-JOB-04) as a background thread of the API process."""
    configure_logging("api", distribution=DISTRIBUTION)
    environment = config_safety.environment_from_env()  # fail fast: no default (FN-CFG-07)
    with _app_connection() as conn:
        config_safety.check_no_test_only_in_production(conn, environment)
        config_safety.record_environment(conn, environment, deps.utc_now())
    test_only = environment == "test"
    app = create_app(test_only_routes=test_only)
    handlers = dict(completion.HANDLERS)
    handlers.update(scan_completions())  # FN-SCN-02
    handlers.update(unit_completions())  # FN-SCN-04
    handlers.update(integrity_completions())  # FN-SCN-05
    handlers.update(gate_completions())  # FN-SCN-06
    handlers.update(cleanup_completions())  # FN-SCN-11
    handlers.update(size_completions())  # FN-SCN-08
    if test_only:
        from jude_api.domain.wsk.routes import completion_handlers

        handlers.update(completion_handlers())

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        stop = threading.Event()
        thread = threading.Thread(
            target=completion.run_supervised,
            args=(_app_connection, handlers, deps.utc_now, stop),
            daemon=True,
            name="job-completion",
        )
        thread.start()
        nightly = threading.Thread(  # FN-AUD-03: scheduled chain verification (TD-25)
            target=audit_verify.run_nightly,
            args=(_app_connection, deps.utc_now, stop),
            daemon=True,
            name="audit-verify",
        )
        nightly.start()
        yield
        stop.set()
        thread.join(5)
        nightly.join(5)

    app.router.lifespan_context = lifespan
    return app


def _app_connection() -> psycopg.Connection[Any]:
    conn = psycopg.connect(os.environ["JUDE_DATABASE_URL"], connect_timeout=connect_timeout_s())
    conn.execute(f"SET ROLE {deps.APP_ROLE}")
    conn.commit()
    return conn
