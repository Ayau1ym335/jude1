"""Liveness endpoint for the worker container (XC-FND-02).

The worker has no public API; this stdlib server only answers GET /healthz
for the container healthcheck.
"""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import jude_kernel

from jude_worker import __version__


class HealthHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path != "/healthz":
            self.send_error(404)
            return
        body = json.dumps(
            {
                "status": "ok",
                "service": "worker",
                "version": __version__,
                "kernel_version": jude_kernel.__version__,
            }
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        """Silence per-request access logs (structured logging comes in XC-FND-11)."""


def make_server(host: str, port: int) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), HealthHandler)
