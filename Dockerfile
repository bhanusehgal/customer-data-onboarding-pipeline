# API image. Build from the repo root: docker build -t onboarding-api .
FROM python:3.13-slim AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv/backend

COPY backend/pyproject.toml ./
COPY backend/app ./app
RUN pip install ".[postgres]"

COPY backend/config ./config
COPY backend/alembic.ini ./
COPY backend/alembic ./alembic
# Sample data backs the mock billing API and the portal's evaluation page; drop both in a customer VPC.
COPY data/samples /srv/data/samples
COPY eval/reports /srv/eval/reports

RUN useradd --create-home --uid 10001 app && mkdir -p /srv/backend/uploads && chown -R app /srv/backend/uploads
USER app
EXPOSE 8000
HEALTHCHECK --interval=15s --timeout=3s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
