# SkillBridge AI API image.  Migrations run in a separate one-shot Compose
# service, never from the application startup path.
#
# The builder installs the pinned requirements into a virtual environment; the
# runtime stage copies only that environment and the application source.  No
# tests, caches, virtualenv from the host, Git data, or credentials are copied.

FROM python:3.13-slim-bookworm AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /build
COPY requirements.txt ./
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --no-cache-dir -r requirements.txt \
    && find /opt/venv -type d -name __pycache__ -prune -exec rm -rf {} +


FROM python:3.13-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH=/opt/venv/bin:$PATH \
    HOME=/home/app

RUN groupadd --system --gid 10001 app \
    && useradd --system --uid 10001 --gid app --home-dir /home/app \
        --create-home --shell /usr/sbin/nologin app

WORKDIR /srv/skillbridge

COPY --from=builder /opt/venv /opt/venv
COPY --chown=app:app alembic.ini ./
COPY --chown=app:app migrations ./migrations
COPY --chown=app:app app ./app
COPY --chown=app:app scripts ./scripts

USER 10001:10001

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"]

STOPSIGNAL SIGTERM

# Proxy headers are resolved by app.security.resolve_client_ip against the
# TRUSTED_PROXY_IPS allowlist.  Uvicorn's --proxy-headers is deliberately not
# used: with a wildcard allowlist it trusts the left-most X-Forwarded-For value,
# which a client can forge and thereby bypass per-IP rate limiting.  exec keeps
# uvicorn as PID 1 so SIGTERM reaches it directly for graceful shutdown.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --workers ${WEB_CONCURRENCY:-2}"]
