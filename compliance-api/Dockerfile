FROM python:3.12-slim

# uv as a single binary, pinned to the version used locally
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /bin/uv

# No .pyc files in the image; logs go straight to `docker logs`;
# uv uses the image's Python 3.12 and never downloads another one
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /srv

# Dependencies first: this layer is cached until pyproject.toml or uv.lock changes.
# --locked: fail if uv.lock is out of date instead of silently re-resolving.
# --no-dev: production image without pytest/ruff.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-dev --no-cache

# Run the project's virtual environment (/srv/.venv) by default
ENV PATH="/srv/.venv/bin:$PATH"

COPY app ./app
# Migrations ship in the image: the deploy runs `alembic upgrade head` with it before starting the API
COPY alembic.ini ./
COPY migrations ./migrations

# The commit this image was built from (CD passes --build-arg GIT_SHA=...)
ARG GIT_SHA=dev
ENV GIT_SHA=${GIT_SHA}

# Do not run as root inside the container
RUN useradd --create-home appuser
USER appuser

EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
