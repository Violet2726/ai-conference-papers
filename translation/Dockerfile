# The container serves text only. Isolated PDF execution uses the native Linux installation.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS build
WORKDIR /app
ENV UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
RUN python -m pip install --disable-pip-version-check --no-cache-dir uv==0.14.0
COPY pyproject.toml uv.lock README.md LICENSE ./
RUN uv sync --locked --no-dev --no-install-project --python /usr/local/bin/python
COPY src/ ./src/
RUN uv sync --locked --no-dev --no-editable --python /usr/local/bin/python

FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14
ENV PATH="/app/.venv/bin:$PATH" DATA_DIR=/var/lib/scisvc \
    PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY --from=build /app/.venv /app/.venv
COPY LICENSE /app/LICENSE
RUN groupadd --system --gid 10001 scisvc && \
    useradd --system --no-create-home --uid 10001 --gid 10001 scisvc && \
    install -d -o scisvc -g scisvc -m 0700 /var/lib/scisvc
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=3)"]
CMD ["scisvc", "serve", "--container"]
