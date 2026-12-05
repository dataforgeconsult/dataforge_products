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
    OGP_WEB_DIR=/app/web/dist OGP_DATABASE_URL=sqlite:////data/ogp.db OGP_LAKEHOUSE_DIR=/data/lake
RUN apt-get update && apt-get install -y --no-install-recommends curl tini \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/pyproject.toml backend/
COPY backend/opengov_pulse backend/opengov_pulse
RUN pip install "./backend[postgres]"
COPY --from=web /web/dist /app/web/dist
RUN useradd -u 10001 -m ogp && mkdir -p /data && chown -R ogp /data
USER 10001
EXPOSE 8091
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fsS http://127.0.0.1:8091/health || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "ogp"]
CMD ["api"]
