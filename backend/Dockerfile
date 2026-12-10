# SkillBridge AI API image.  Migrations are run by a separate one-shot service,
# never from the application startup path.
FROM python:3.13-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /srv/skillbridge

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY scripts ./scripts

RUN addgroup --system --gid 10001 app \
    && adduser --system --uid 10001 --ingroup app --home /srv/skillbridge app \
    && chown -R app:app /srv/skillbridge

USER app

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3).status == 200 else 1)"

# Proxy headers are resolved by app.security.resolve_client_ip against the
# TRUSTED_PROXY_IPS allowlist.  Uvicorn's --proxy-headers is deliberately not
# used: with a wildcard allowlist it trusts the left-most X-Forwarded-For value,
# which a client can forge and thereby bypass per-IP rate limiting.
CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port 8000 --no-proxy-headers --workers ${WEB_CONCURRENCY:-2}"]
