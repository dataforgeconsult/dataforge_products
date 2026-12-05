# syntax=docker/dockerfile:1.7
# ---------- web app
FROM node:22-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json* ./
RUN npm ci --no-audit --no-fund || npm install --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---------- runtime
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    NXE_WEB_DIR=/app/web/dist NXE_DATABASE_URL=sqlite:////data/nxe.db NXE_LAKEHOUSE_DIR=/data/lake
RUN apt-get update && apt-get install -y --no-install-recommends curl tini \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/pyproject.toml backend/
COPY backend/nexus_energy backend/nexus_energy
RUN pip install "./backend[postgres]"
COPY --from=web /web/dist /app/web/dist
RUN useradd -u 10001 -m nxe && mkdir -p /data && chown -R nxe /data
USER 10001
EXPOSE 8093
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fsS http://127.0.0.1:8093/health || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "nxe"]
CMD ["api"]
