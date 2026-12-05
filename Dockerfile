# Sentinel "cloud mode": everything in ONE container (for Render's free plan).
# Sentinel (dashboard + API) listens on $PORT. The demo services frontend / orders / payments
# run inside the same container as processes on 127.0.0.1:8001-8003, managed by sentinel-core/procman.py.
# Local docker mode (docker compose + uvicorn on port 9000) does not use this file.
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    SENTINEL_MODE=cloud

WORKDIR /app
COPY sentinel-core/requirements.txt sentinel-core/requirements.txt
COPY demo-app/service/requirements.txt demo-app/service/requirements.txt
RUN pip install -r sentinel-core/requirements.txt -r demo-app/service/requirements.txt

COPY sentinel-core sentinel-core
COPY demo-app demo-app
COPY dashboard/dist dashboard/dist

WORKDIR /app/sentinel-core
EXPOSE 10000
# Render sets $PORT (10000 by default). Keep exec so Ctrl+C / redeploys stop the demo services too.
CMD ["sh", "-c", "exec python -m uvicorn monitor:app --host 0.0.0.0 --port ${PORT:-10000} --no-access-log"]
