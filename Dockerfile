# syntax=docker/dockerfile:1
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPENBLAS_NUM_THREADS=1 \
    HOME=/tmp

RUN --mount=type=cache,target=/var/lib/apt/lists,sharing=locked \
    apt-get update && apt-get install -y --no-install-recommends fonts-noto-cjk fonts-dejavu-core

WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY stylecard/*.py ./stylecard/
COPY stylecard/static/ ./stylecard/static/
COPY stylecard/models/ ./stylecard/models/
RUN python -m pip install --no-cache-dir ".[server]"

USER 10001:10001
EXPOSE 8000
CMD ["python", "-m", "uvicorn", "stylecard.hosted:create_app", "--factory", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]
