FROM python:3.13-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-install-project --no-dev

COPY src/ src/
RUN uv sync --frozen --no-dev


FROM python:3.13-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends stockfish libcairo2 && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /app/.venv .venv/
COPY --from=builder /app/src src/

ENV PATH="/app/.venv/bin:/usr/games:$PATH"

CMD ["python", "-m", "chess_bot.bot"]
