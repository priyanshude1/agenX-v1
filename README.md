# agenX

A multi-user personal AI platform: expense tracking, capture and Gmail, a study helper and a job manager, behind one Telegram bot and one web dashboard. Full design in `Personal_AI_Platform_Build_Specification.md`.

Status: stage 0 (skeleton). Nothing functional yet.

## Run locally

```
cp .env.example .env
docker compose up --build
curl localhost:8080/health      # {"postgres":true,"redis":true,"worker":true}
```

## Develop and test

```
uv sync
docker compose -f compose.yml -f compose.dev.yml up -d postgres redis   # exposes DB/Redis on loopback
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

## Layout

| Path | Purpose |
| --- | --- |
| `src/agenx/api` | FastAPI app |
| `src/agenx/worker` | arq background worker |
| `src/agenx/{config,db,logging,errors}.py` | Shared core |
| `migrations/` | Alembic migrations |
| `infra/caddy` | Reverse proxy config |

Only Caddy publishes a port. Postgres, Redis and the API are reachable only on the internal Docker network.

Real personal data, prompts and secrets never go in this repository.
