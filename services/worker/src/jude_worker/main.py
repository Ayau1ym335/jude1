"""Worker process entry point: kernel warm-up, health endpoint, job loop (FN-JOB-02)."""

from collections.abc import Callable, Mapping
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
import signal
import socket
import threading
import uuid

import psycopg

import jude_kernel
from jude_kernel.core.result import IMAGE_DIGEST_RE
from jude_platform.blobs import blob_store_from_env
from jude_platform.dbconn import connect_timeout_s
from jude_platform.logs import configure_logging
from jude_worker.jobs.executor import ForkExecutor, Handler, Limits
from jude_worker.jobs.handlers import make_handlers
from jude_worker.jobs.loop import Worker
from jude_worker.jobs.queue import LEASE_SECONDS
from jude_worker.kernel_warmup import warm_up

log = logging.getLogger("jude_worker")

HEALTH_PATH = "/healthz"

DbCheck = Callable[[], None]


def postgres_check() -> None:
    """Raise if Postgres is not reachable. Reads JUDE_DATABASE_URL."""
    url = os.environ["JUDE_DATABASE_URL"]
    with psycopg.connect(url, connect_timeout=connect_timeout_s()) as conn:
        conn.execute("SELECT 1")


def image_digest_from_env(env: Mapping[str, str] = os.environ) -> str:
    """The worker image's digest for every OpResult (IF-03): JUDE_IMAGE_DIGEST, no default."""
    digest = env.get("JUDE_IMAGE_DIGEST", "")
    if not IMAGE_DIGEST_RE.fullmatch(digest):
        raise RuntimeError("JUDE_IMAGE_DIGEST must be set to 'sha256:<64 hex>' (IF-03)")
    return digest


ENVIRONMENTS = ("production", "test")


def environment_from_env(env: Mapping[str, str] = os.environ) -> str:
    """JUDE_ENVIRONMENT, production or test (FN-CFG-07), with no default."""
    value = env.get("JUDE_ENVIRONMENT", "")
    if value not in ENVIRONMENTS:
        raise RuntimeError("JUDE_ENVIRONMENT must be set to production or test (FN-CFG-07)")
    return value


def refuse_test_values_in_production(environment: str) -> None:
    """FN-CFG-07 step 1: in production, a test_only configuration version stops the worker."""
    from jude_worker.jobs.cfg import EXIT_TEST_VALUE, TestValueInProductionError, check

    with psycopg.connect(os.environ["JUDE_DATABASE_URL"]) as conn:
        try:
            check(conn, environment)
        except TestValueInProductionError:
            raise SystemExit(EXIT_TEST_VALUE) from None


def health_payload(db_check: DbCheck) -> tuple[int, dict[str, object]]:
    try:
        db_check()
    except Exception:  # any failure means "not healthy"; details stay out of the response
        return 503, {"status": "unavailable", "service": "worker", "checks": {"database": "fail"}}
    return 200, {
        "status": "ok",
        "service": "worker",
        "kernel_version": jude_kernel.KERNEL_VERSION,
        "checks": {"database": "ok"},
    }


def make_health_server(host: str, port: int, db_check: DbCheck) -> ThreadingHTTPServer:
    class HealthHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path != HEALTH_PATH:
                self.send_error(404)
                return
            status, payload = health_payload(db_check)
            body = json.dumps(payload).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format: str, *args: object) -> None:
            return  # access logs come with XC-FND-11 structured logging

    return ThreadingHTTPServer((host, port), HealthHandler)


def main() -> None:
    configure_logging("worker", distribution="jude-worker")
    environment = environment_from_env()  # fail fast: no default (FN-CFG-07)
    refuse_test_values_in_production(environment)
    limits = Limits.from_env()  # fail fast: no default limits (SEC-07)
    image_digest = image_digest_from_env()
    warm_up()  # every numba kernel loaded before /healthz answers (X-06 §6.4)
    port = int(os.environ.get("JUDE_WORKER_HEALTH_PORT", "8001"))
    server = make_health_server("0.0.0.0", port, postgres_check)  # noqa: S104 — container-internal port
    stop = threading.Event()

    def _shutdown(signum: int, frame: object) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)

    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    worker_id = f"{socket.gethostname()}-{os.getpid()}-{uuid.uuid4().hex[:8]}"
    handlers = make_handlers(image_digest, test_only_jobs=environment == "test")
    jobs = threading.Thread(target=run_jobs, args=(stop, worker_id, limits, handlers), daemon=True)
    jobs.start()
    log.info("worker.started", extra={"port": port, "component": f"{len(handlers)} job types"})
    stop.wait()
    server.shutdown()


def run_jobs(
    stop: threading.Event, worker_id: str, limits: Limits, handlers: Mapping[str, Handler]
) -> None:
    """Job loop thread; on a crash the process stops so the container restarts it."""
    url = os.environ["JUDE_DATABASE_URL"]
    store = blob_store_from_env()  # job blob I/O (TSK-UIX-02-B)
    try:
        with psycopg.connect(url) as conn, psycopg.connect(url, autocommit=True) as listen:
            executor = ForkExecutor(limits, LEASE_SECONDS)
            Worker(conn, worker_id, handlers, executor, store=store).run_forever(stop, listen)
    except Exception:
        log.exception("worker.loop_crashed")
        stop.set()


if __name__ == "__main__":
    main()
