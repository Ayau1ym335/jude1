"""The worker loop (FN-JOB-02; EH-JOB).

Each iteration: reap expired leases, claim the oldest queued job, run its handler, record the
outcome. Outcome rules (EH-JOB):

| Outcome | Job |
|---|---|
| kernel OK | outputs stored (``blob_io``), succeeded, result = job-result/1 envelope |
| input blob missing or corrupt | failed BLOB_MISSING (no retry) |
| blob store unreachable | idempotent, attempts < 3 -> queued; else failed STORAGE_UNAVAILABLE |
| kernel REJECTED / FAILED | failed with the kernel reason code; never retried (deterministic) |
| handler exception | idempotent and attempts < 3 -> queued again, else failed JOB_HANDLER_ERROR |
| CPU / memory limit | failed JOB_RESOURCE_LIMIT (no retry) |
| no handler for the type | failed JOB_TYPE_UNKNOWN |
| lease lost while running | nothing written: the reaper / another worker owns the job now |
| worker died (lease expired) | reaper: idempotent, attempts < 3 -> queued; else JOB_LEASE_EXPIRED |
"""

from collections.abc import Mapping
import logging
import threading
from typing import Any, Protocol

import psycopg

from jude_platform.blobs import BlobStore, BlobStoreUnavailableError
from jude_worker.jobs import queue
from jude_worker.jobs.blob_io import (
    BLOB_MISSING,
    InputBlobMissingError,
    load_inputs,
    store_outputs,
)
from jude_worker.jobs.context import job_context
from jude_worker.jobs.executor import Handler, Outcome, Tick

log = logging.getLogger("jude_worker.loop")
POLL_SECONDS = 0.25  # FN-JOB-02: poll at least every 250 ms
HANDLER_ERROR = "JOB_HANDLER_ERROR"
TYPE_UNKNOWN = "JOB_TYPE_UNKNOWN"
STORAGE_UNAVAILABLE = "STORAGE_UNAVAILABLE"


class Executor(Protocol):
    def run(
        self, handler: Handler, payload: Mapping[str, Any], correlation_id: str, tick: Tick
    ) -> Outcome: ...


class Worker:
    def __init__(
        self,
        conn: psycopg.Connection[Any],
        worker_id: str,
        handlers: Mapping[str, Handler],
        executor: Executor,
        lease_s: float = queue.LEASE_SECONDS,
        store: BlobStore | None = None,
    ) -> None:
        """``store`` moves job blobs (``blob_io``); without one, handlers get the bare payload
        and output meshes are not stored (tests of the queue contract only)."""
        self.conn, self.worker_id, self.handlers = conn, worker_id, handlers
        self.executor, self.lease_s, self.store = executor, lease_s, store

    def run_once(self) -> str | None:
        """One iteration; returns the job's resulting status, or None if the queue was empty."""
        requeued, expired = queue.reap(self.conn)
        if requeued or expired:
            log.warning(
                "job.leases_reaped", extra={"component": f"requeued={requeued} failed={expired}"}
            )
        job = queue.claim(self.conn, self.worker_id, self.lease_s)
        if job is None:
            return None
        extra = {"job_id": str(job.id), "job_type": job.type, "attempts": job.attempts}
        with job_context(str(job.id), job.type, job.payload) as cid:
            handler = self.handlers.get(job.type)
            if handler is None:
                queue.fail(self.conn, job.id, self.worker_id, TYPE_UNKNOWN)
                status = "failed"
            else:
                status = self._run(job, handler, cid)
            log.info("job.outcome", extra={**extra, "job_status": status})
        return status

    def _run(self, job: queue.ClaimedJob, handler: Handler, cid: str) -> str:
        payload: Mapping[str, Any] = job.payload
        if self.store is not None:
            try:
                payload = load_inputs(self.store, job.payload)
            except InputBlobMissingError:
                queue.fail(self.conn, job.id, self.worker_id, BLOB_MISSING)
                return "failed"
            except BlobStoreUnavailableError:
                return queue.retry_or_fail(self.conn, job, self.worker_id, STORAGE_UNAVAILABLE)

        def tick() -> bool:
            return queue.heartbeat(self.conn, job.id, self.worker_id, self.lease_s)

        return self._record(job, self.executor.run(handler, payload, cid, tick))

    def _record(self, job: queue.ClaimedJob, out: Outcome) -> str:
        if out.kind == "ok":
            assert out.envelope is not None  # noqa: S101 - executor contract
            envelope = out.envelope
            if self.store is not None and out.blobs:
                try:
                    envelope = {**envelope, "output_blobs": store_outputs(self.store, out.blobs)}
                except BlobStoreUnavailableError:
                    return queue.retry_or_fail(self.conn, job, self.worker_id, STORAGE_UNAVAILABLE)
            return (
                "succeeded"
                if queue.succeed(self.conn, job.id, self.worker_id, envelope)
                else "lost"
            )
        if out.kind in ("rejected", "failed"):
            code = out.code or HANDLER_ERROR
            return (
                "failed"
                if queue.fail(self.conn, job.id, self.worker_id, code, out.envelope)
                else "lost"
            )
        if out.kind == "resource_limit":
            queue.fail(self.conn, job.id, self.worker_id, "JOB_RESOURCE_LIMIT")
            return "failed"
        if out.kind == "lease_lost":
            return "lost"
        return queue.retry_or_fail(self.conn, job, self.worker_id, HANDLER_ERROR)

    def run_forever(
        self, stop: threading.Event, listen: psycopg.Connection[Any] | None = None
    ) -> None:
        """Loop until ``stop``; wake on NOTIFY jude_job_queued, poll every <= 250 ms anyway."""
        if listen is not None:
            listen.execute("LISTEN jude_job_queued")
        while not stop.is_set():
            if self.run_once() is not None:
                continue
            if listen is not None:
                for _ in listen.notifies(timeout=POLL_SECONDS, stop_after=1):
                    pass
            else:
                stop.wait(POLL_SECONDS)
