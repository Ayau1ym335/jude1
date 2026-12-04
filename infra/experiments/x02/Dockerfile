# syntax=docker/dockerfile:1
# XC-EXP-02 (X-02): the kernel's self-intersection detector (FN-KVL-05) against the CGAL oracle,
# synthetic part. Python 3.12, linux/amd64 (IDR-09). CGAL is GPL and oracle-only (IDR-16): it
# is in this experiment image and the nightly oracle stage, never in a shipped image.
#   docker build --platform linux/amd64 -f infra/experiments/x02/Dockerfile -t jude-x02:exp .
ARG PYTHON_IMAGE=python:3.12.16-slim-bookworm@sha256:935c3c5b12357a7e10caa9c1e6ca5692344d97cf229832ef584be2cec9fc03df
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.10.6@sha256:2f2ccd27bbf953ec7a9e3153a4563705e41c852a5e1912b438fc44d88d6cb52c

FROM ${UV_IMAGE} AS uv

# The kernel's locked closure and the locked oracle group, exported from uv.lock: no drift.
FROM ${PYTHON_IMAGE} AS lock
COPY --from=uv /uv /bin/uv
WORKDIR /src
COPY pyproject.toml uv.lock ./
COPY packages ./packages
COPY services ./services
COPY tools ./tools
RUN uv export --frozen --package jude-kernel --no-dev --no-emit-workspace -o /tmp/kernel.txt \
 && uv export --frozen --only-group oracle --no-emit-workspace --no-emit-project -o /tmp/oracle.txt

FROM ${PYTHON_IMAGE}
COPY --from=uv /uv /bin/uv
COPY --from=lock /tmp/kernel.txt /tmp/oracle.txt /tmp/
RUN uv pip install --system --no-cache --only-binary :all: --require-hashes \
      -r /tmp/kernel.txt -r /tmp/oracle.txt
COPY packages/kernel/src/jude_kernel /opt/x02/jude_kernel
COPY tools/fixtures/src/jude_fixtures /opt/x02/jude_fixtures
COPY tests/fixtures/T3 /opt/x02/fixtures/T3
# TD-19 regime and the X-06 §6.3 cache (copied to the /tmp tmpfs at start: X-01 finding 7).
ENV OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    NUMBA_NUM_THREADS=1 \
    NUMBA_CPU_NAME=generic \
    NUMBA_CACHE_DIR=/tmp/numba-cache \
    PYTHONPATH=/opt/x02 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
RUN NUMBA_CACHE_DIR=/opt/x02/numba-cache python -c \
    "from jude_kernel.shared.warmup import warm_up; print(warm_up())"
COPY infra/experiments/x02/bench.py /opt/x02/bench.py
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin x02
USER 10001
ENTRYPOINT ["python", "/opt/x02/bench.py"]
