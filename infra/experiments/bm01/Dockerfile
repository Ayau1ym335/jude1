# syntax=docker/dockerfile:1
# XC-EXP-BM01 (BM-01): synthetic scaling series of the shipped kernel. Python 3.12,
# linux/amd64 (IDR-09). Build from the repository root after `jude-fixtures build` (the s6-s8
# phantoms are pinned by hash, not committed):
#   docker build --platform linux/amd64 -f infra/experiments/bm01/Dockerfile -t jude-bm01:exp .
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.10.6@sha256:2f2ccd27bbf953ec7a9e3153a4563705e41c852a5e1912b438fc44d88d6cb52c

FROM ${UV_IMAGE} AS uv

# The kernel's locked, non-dev dependency closure, exported from uv.lock: no drift.
FROM ${PYTHON_IMAGE} AS lock
COPY --from=uv /uv /bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
COPY tools ./tools
RUN uv export --frozen --package jude-kernel --no-dev --no-emit-workspace -o /tmp/requirements.txt

FROM ${PYTHON_IMAGE}
COPY --from=uv /uv /bin/uv
COPY --from=lock /tmp/requirements.txt /tmp/requirements.txt
RUN uv pip install --system --no-cache --only-binary :all: --require-hashes -r /tmp/requirements.txt
COPY packages/kernel/src/jude_kernel /opt/bm01/jude_kernel
COPY tests/fixtures/T1 /opt/bm01/fixtures/T1
COPY tests/fixtures/T3 /opt/bm01/fixtures/T3
# TD-19 regime and the X-06 §6.3 cache. numba will not use a cache directory it cannot write
# to (X-01 finding 7), so the build-time cache is copied to the /tmp tmpfs at start.
ENV OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMBA_NUM_THREADS=1 \
    NUMBA_CPU_NAME=generic \
    NUMBA_CACHE_DIR=/tmp/numba-cache \
    PYTHONPATH=/opt/bm01 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN NUMBA_CACHE_DIR=/opt/bm01/numba-cache python -c \
    "from jude_kernel.shared.warmup import warm_up; print(warm_up())"
COPY infra/experiments/bm01/bench.py /opt/bm01/bench.py
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin bm01
USER 10001
ENTRYPOINT ["python", "/opt/bm01/bench.py"]
