# One image: the React build is served by the same FastAPI process that runs the service.

FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
WORKDIR /srv/backend
ENV PYTHONUNBUFFERED=1 UV_LINK_MODE=copy PATH="/srv/backend/.venv/bin:$PATH"
COPY backend/pyproject.toml backend/uv.lock ./
RUN uv sync --frozen --no-dev
COPY backend/alembic.ini ./
COPY backend/migrations ./migrations
COPY backend/app ./app
COPY --from=frontend /build/dist /srv/frontend/dist
RUN useradd --system --no-create-home service
USER service
EXPOSE 8000
# Proxy headers: behind the host's proxy, login limits must see each visitor's own address.
# One worker on purpose: the event loops live in this process, and Postgres holds the state.
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log --proxy-headers --forwarded-allow-ips='*' --timeout-graceful-shutdown 10"]
