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
ARG WITH_SPARK=false
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    DFRE_WEB_DIR=/app/web/dist DFRE_DATABASE_URL=sqlite:////data/dfre.db DFRE_LAKEHOUSE_DIR=/data/lakehouse
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr poppler-utils curl tini \
    && if [ "$WITH_SPARK" = "true" ]; then apt-get install -y --no-install-recommends openjdk-17-jre-headless; fi \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY backend/pyproject.toml backend/
COPY backend/dataforge_re backend/dataforge_re
RUN pip install "./backend[postgres,ml,ocr,iot]" \
    && if [ "$WITH_SPARK" = "true" ]; then pip install "./backend[spark]"; fi
COPY --from=web /web/dist /app/web/dist
RUN useradd -u 10001 -m dfre && mkdir -p /data && chown -R dfre /data
USER 10001
EXPOSE 8090
HEALTHCHECK --interval=30s --timeout=5s CMD curl -fsS http://127.0.0.1:8090/health || exit 1
ENTRYPOINT ["/usr/bin/tini", "--", "dfre"]
CMD ["api"]
