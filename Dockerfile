FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HOST=0.0.0.0 \
    PORT=8789 \
    IG_SESSION_FILE=/data/session.json

WORKDIR /app

# git dibutuhkan untuk menginstal instagrapi dari GitHub pada requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

RUN adduser --disabled-password --gecos "" desk \
    && mkdir -p /data \
    && chown -R desk:desk /app /data \
    && chmod 700 /data

COPY --chown=desk:desk main.py ./
COPY --chown=desk:desk backend ./backend
COPY --chown=desk:desk frontend ./frontend

USER desk

EXPOSE 8789

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8789\")}/health', timeout=3)" || exit 1

CMD ["python", "main.py"]
