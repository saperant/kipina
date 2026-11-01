# Kipinä production image: gunicorn + WhiteNoise, data in /data.
# Build: docker build -t kipina .   (podman works the same)

FROM docker.io/library/python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project --extra postgres --extra redis
COPY . .
RUN uv sync --frozen --no-dev --extra postgres --extra redis
RUN KIPINA_ENV=production KIPINA_ALLOWED_HOSTS=build KIPINA_DATA_DIR=/tmp/build-data KIPINA_STATIC_ROOT=/app/staticfiles \
    .venv/bin/python manage.py collectstatic --noinput -v0 \
 && rm -rf /tmp/build-data

FROM docker.io/library/python:3.12-slim
RUN useradd --system --uid 1000 --home-dir /app kipina \
 && mkdir /data && chown kipina /data
WORKDIR /app
COPY --from=build --chown=kipina /app /app
ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    KIPINA_ENV=production \
    KIPINA_DATA_DIR=/data \
    KIPINA_STATIC_ROOT=/app/staticfiles
USER kipina
VOLUME ["/data"]
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"
ENTRYPOINT ["/app/deploy/entrypoint.sh"]
CMD ["gunicorn", "-c", "/app/deploy/gunicorn.conf.py", "config.wsgi"]
