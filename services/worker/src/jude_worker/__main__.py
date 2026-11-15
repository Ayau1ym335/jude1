"""Worker entry point: `python -m jude_worker`.

Until the job runner exists (FN-JOB-02) the process only serves its health
endpoint and exits cleanly on SIGTERM/SIGINT.
"""

import os
import signal
import threading

from jude_worker.health import make_server


def main() -> None:
    port = int(os.environ.get("WORKER_HEALTH_PORT", "8001"))
    server = make_server("0.0.0.0", port)  # noqa: S104 - container-internal port
    threading.Thread(target=server.serve_forever, daemon=True).start()

    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    print(f"jude-worker: health on :{port}", flush=True)
    stop.wait()
    server.shutdown()


if __name__ == "__main__":
    main()
