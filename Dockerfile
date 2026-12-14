# syntax=docker/dockerfile:1
FROM python:3.13-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.8.17 /uv /bin/uv
WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# The image that is deployed. It holds no test doubles, answer keys or web code.
FROM python:3.13-slim AS runtime
RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin app
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY src/investigator /app/investigator
COPY fixtures/mail.json /app/fixtures/mail.json
ENV PATH=/app/.venv/bin:$PATH PYTHONPATH=/app PYTHONUNBUFFERED=1
USER 10001
EXPOSE 8080
CMD ["python", "-m", "investigator.main"]

# Local contract check only. Adds the scripted model on top of the exact runtime layers.
FROM runtime AS smoke
COPY src/devkit /app/devkit
CMD ["python", "-m", "devkit.smoke_server"]

# Keep the deployable stage as the default target.
FROM runtime
