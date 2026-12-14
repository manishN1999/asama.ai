FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend ./backend
COPY frontend ./frontend
COPY scripts ./scripts
COPY run_local.sh ./
COPY .env.example ./

RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /app /data
USER appuser

ENV DATABASE_URL=sqlite:////data/agent_social.db \
    BACKEND_PORT=8000

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import os,httpx,sys;port=os.environ.get('PORT','8000');sys.exit(0 if httpx.get(f'http://127.0.0.1:{port}/api/v1/health',timeout=3).status_code==200 else 1)"

CMD ["sh", "-c", "python -m uvicorn backend.asgi:app --host 0.0.0.0 --port ${PORT:-8000}"]
