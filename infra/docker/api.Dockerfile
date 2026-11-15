# C3 domain API image (FastAPI). Build context: repository root.
FROM python:3.12.16-slim-bookworm AS build
COPY --from=ghcr.io/astral-sh/uv:0.10.6 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY packages/kernel packages/kernel
COPY services/api services/api
COPY services/worker services/worker
COPY tools/pyproject.toml tools/pyproject.toml
RUN uv sync --frozen --no-dev --no-editable --package jude-api

FROM python:3.12.16-slim-bookworm
RUN useradd --system --uid 10001 --no-create-home jude
COPY --from=build /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
USER jude
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2)"]
CMD ["uvicorn", "jude_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
