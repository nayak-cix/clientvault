# syntax=docker/dockerfile:1.7

FROM python:3.11.11-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends \
    build-essential \
    libpq-dev \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.prod.txt ./
RUN pip wheel --no-cache-dir --wheel-dir /wheels -r requirements.prod.txt


FROM python:3.11.11-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app \
    PATH="/home/clientvault/.local/bin:${PATH}"

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    libpq5 \
    poppler-utils \
    tesseract-ocr \
    tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

RUN groupadd --gid 10001 clientvault \
    && useradd --uid 10001 --gid 10001 --create-home --shell /usr/sbin/nologin clientvault

WORKDIR /app

COPY --from=builder /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels /wheels/*.whl \
    && rm -rf /wheels

COPY --chown=clientvault:clientvault alembic.ini ./alembic.ini
COPY --chown=clientvault:clientvault alembic ./alembic
COPY --chown=clientvault:clientvault app ./app
COPY --chown=clientvault:clientvault docker/entrypoint.sh /app/docker/entrypoint.sh

RUN chmod 0755 /app/docker/entrypoint.sh \
    && mkdir -p /var/lib/clientvault/evidence /var/lib/clientvault/backups \
    && chown -R clientvault:clientvault /var/lib/clientvault /app \
    && chmod 0750 /var/lib/clientvault /var/lib/clientvault/evidence /var/lib/clientvault/backups

USER 10001:10001

EXPOSE 8000
STOPSIGNAL SIGTERM

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import sys, urllib.request; r = urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health/ready', timeout=4); sys.exit(0 if r.status == 200 else 1)"

ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["api"]
