# C4 geometry worker image (job runner + jude_kernel). Build context: repository root.
# Sandbox hardening (rlimits, read-only FS, no network) follows in XC-FND-09.
FROM python:3.12.16-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.10.6 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/kernel packages/kernel
COPY services/api services/api
COPY services/worker services/worker
COPY tools/pyproject.toml tools/pyproject.toml
RUN uv sync --frozen --no-dev --no-editable --package jude-worker

FROM python:3.12.16-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home jude
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 WORKER_HEALTH_PORT=8001
USER jude
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/healthz', timeout=2)"]
CMD ["python", "-m", "jude_worker"]
