# One image: the React build is served by the same FastAPI process that runs the service.

FROM node:22-alpine AS frontend
WORKDIR /build
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# Only a proxy inside the host's private network may tell us a visitor's address. Anybody could
# send that header, and would otherwise dodge the limit on password guesses.
ENV TRUSTED_PROXIES=127.0.0.0/8,10.0.0.0/8,172.16.0.0/12,192.168.0.0/16,100.64.0.0/10,fc00::/7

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
CMD ["sh", "-c", "alembic upgrade head && exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1 --no-access-log --proxy-headers --forwarded-allow-ips=${TRUSTED_PROXIES} --timeout-graceful-shutdown 10"]
