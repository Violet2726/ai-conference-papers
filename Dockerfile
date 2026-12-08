FROM python:3.12.16-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016

COPY --from=ghcr.io/astral-sh/uv:0.9.28 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev
ENV PATH="/app/.venv/bin:$PATH" DATA_DIR=/var/lib/scisvc
RUN useradd --system --uid 10001 --create-home scisvc && mkdir -p /var/lib/scisvc/.cache /home/scisvc && ln -s /var/lib/scisvc/.cache /home/scisvc/.cache && chown -R scisvc:scisvc /var/lib/scisvc
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=3)"]
CMD ["uvicorn", "scisvc.app:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
