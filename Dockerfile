FROM ghcr.io/astral-sh/uv:python3.13-trixie-slim AS builder
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0 UV_NO_DEV=1
WORKDIR /app
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-install-project
COPY pyproject.toml uv.lock README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked

FROM python:3.13-slim-trixie
RUN groupadd --gid 10001 scheduler \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin scheduler \
    && mkdir -p /tmp/gastroflow-scheduler \
    && chown scheduler:scheduler /tmp/gastroflow-scheduler
COPY --from=builder --chown=scheduler:scheduler /app /app
ENV PATH=/app/.venv/bin:$PATH PYTHONUNBUFFERED=1
WORKDIR /app
USER scheduler
HEALTHCHECK --interval=15s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-m", "gastroflow_scheduler.healthcheck"]
CMD ["python", "-m", "gastroflow_scheduler"]
