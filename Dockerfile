# syntax=docker/dockerfile:1.7

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DB_PATH=/app/data/bot.db \
    WEBAPP_HOST=0.0.0.0 \
    WEBAPP_PORT=8080

WORKDIR /app

# Create non-root user and persistent runtime directories
RUN groupadd --gid 10001 fstars \
    && useradd --uid 10001 --gid fstars --shell /usr/sbin/nologin --create-home fstars \
    && mkdir -p /app/data /app/logs \
    && chown -R fstars:fstars /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY --chown=fstars:fstars main.py config.py ./
COPY --chown=fstars:fstars bot ./bot
COPY --chown=fstars:fstars database ./database
COPY --chown=fstars:fstars services ./services
COPY --chown=fstars:fstars webapp ./webapp
COPY --chown=fstars:fstars tests ./tests

USER fstars

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import os, urllib.request; port = os.getenv('WEBAPP_PORT', os.getenv('PORT', '8080')); urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=3)"

CMD ["python", "main.py"]
