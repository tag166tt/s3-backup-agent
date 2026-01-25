# syntax=docker/dockerfile:1.7
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venv

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
      ca-certificates tzdata \
    && rm -rf /var/lib/apt/lists/*

RUN python -m pip install --no-cache-dir --upgrade pip uv

# Copy dependency metadata first (cache-friendly)
COPY pyproject.toml uv.lock* /app/

# Create the venv and sync deps INTO IT
RUN uv venv /opt/venv \
 && uv sync --frozen --no-dev \
 && /opt/venv/bin/python -c "import prometheus_client; print('prometheus_client OK')"

# Copy the rest of your app
COPY . /app

ENV VIRTUAL_ENV=/opt/venv
ENV PATH="/opt/venv/bin:$PATH"

ENV BACKUP_DATA_ROOT=/data \
    BACKUP_MAX_CONCURRENCY=4 \
    BACKUP_JITTER_SECONDS=0 \
    BACKUP_KEY_SUFFIX=.zip.enc \
    HEALTHCHECK_FILE=/tmp/last_success \
    HEALTHCHECK_MAX_AGE_SECONDS=7200

VOLUME ["/data"]

HEALTHCHECK \
  --interval=60s \
  --timeout=5s \
  --start-period=30s \
  --retries=3 \
  CMD ["python", "healthcheck.py"]

EXPOSE 8000
CMD ["python", "-m", "runner"]
