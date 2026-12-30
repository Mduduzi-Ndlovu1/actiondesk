# ActionDesk — the Night Desk
# Build:  docker build -t actiondesk .
# Run:    docker run --rm -p 8030:8030 -e ACTIONDESK_ENGINE=house actiondesk
# (Docker was not available in the build environment; the image build is unverified there.)
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    ACTIONDESK_ENGINE=house \
    ACTIONDESK_DB=/data/actiondesk.db

WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir fastapi uvicorn pydantic httpx
COPY actiondesk ./actiondesk

RUN useradd --create-home --uid 10001 desk \
    && mkdir -p /data && chown -R desk:desk /data /app
USER desk

EXPOSE 8030
HEALTHCHECK --interval=30s --timeout=3s --start-period=5s \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8030/api/health', timeout=2)"

CMD ["python", "-m", "actiondesk", "--host", "0.0.0.0", "--port", "8030"]
