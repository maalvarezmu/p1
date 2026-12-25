# syntax=docker/dockerfile:1

# ---- Stage 1: build the virtualenv with uv ------------------------------
# uv ships a ready-made image with a pinned Python; we build an isolated
# .venv here so the final image carries only the installed dependencies,
# not uv's own cache or build tooling.
FROM ghcr.io/astral-sh/uv:python3.13-bookworm-slim AS builder

# uv settings: compile .pyc on install (faster cold start) and copy packages
# into the venv instead of symlinking to the global cache (self-contained).
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Install dependencies first, in their own layer, so editing app code does
# not invalidate the (slow) dependency install. Only the lockfiles are needed.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

# Now bring in the source and install the project itself.
COPY . .
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev

# ---- Stage 2: minimal runtime image -------------------------------------
FROM python:3.13-slim-bookworm AS runtime

# Don't buffer stdout/stderr (logs appear immediately) and don't write .pyc.
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PATH="/app/.venv/bin:$PATH"

# Run as a non-root user.
RUN useradd --create-home --uid 1000 appuser

WORKDIR /app

# Copy the built virtualenv and the application code from the builder.
COPY --from=builder --chown=appuser:appuser /app /app

USER appuser

EXPOSE 8000

# Apply migrations, then start the server. Migrations are idempotent, so this
# is safe to run on every boot of a single instance.
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
