FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    GARMIN_MCP_DATA_DIR=/data \
    GARMIN_MCP_HOST=0.0.0.0 \
    GARMIN_MCP_PORT=8000

RUN pip install --no-cache-dir uv
WORKDIR /app

COPY pyproject.toml uv.lock README.md LICENSE ./
COPY src ./src
RUN uv sync --frozen --no-dev

RUN useradd --create-home --uid 10001 app && mkdir -p /data && chown -R app:app /app /data
USER app

EXPOSE 8000
VOLUME ["/data"]
ENTRYPOINT ["/app/.venv/bin/garmin-open-mcp"]
CMD ["serve"]
