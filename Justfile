# Canonical developer commands (REPOSITORY_STRUCTURE_v1.0 §2). `just` lists them.
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

default:
    @just --list

# Install Python (uv workspace) and JS (pnpm workspace) dependencies
bootstrap:
    uv sync --all-packages
    pnpm install

# Build and start proxy, web, api, worker, postgres, storage fake; wait until all are healthy
up:
    docker compose up --build --wait --wait-timeout 600

# Stop the stack (add --volumes to also drop the local database)
down *args:
    docker compose down {{args}}

# Follow logs, optionally for given services: just logs api worker
logs *services:
    docker compose logs --follow {{services}}

# Check health endpoints through the proxy (stack must be up)
smoke:
    uv run python scripts/dev/smoke.py

# Run the Python test suites
test:
    uv run pytest

# Static checks available so far (ruff, mypy, eslint, import-linter follow in XC-FND-04)
lint:
    docker compose config --quiet
    pnpm --filter @jude/web typecheck
