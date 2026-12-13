# Evaluation stack (isolated from production/dev)

Separate Neo4j, PostgreSQL and Redis for ICCIDS evaluation runs. Nothing here
shares containers, volumes, network, ports, credentials or hostnames with
`docker-compose.yml`.

| | dev/production stack | evaluation stack |
|---|---|---|
| Compose project | `chronosgraph-backend` | `chronosgraph-eval` |
| Postgres / Redis / Neo4j HTTP / Neo4j Bolt / API | 5433 / 6379 / 7474 / 7687 / 8000 | 5434 / 6380 / 7475 / 7688 / 8001 (127.0.0.1 only) |
| In-network hostnames | `postgres`, `redis`, `neo4j` | `eval-postgres`, `eval-redis`, `eval-neo4j` |
| Volumes | `*_postgres_data`, ... | `chronosgraph_eval_*` |

## Setup
```powershell
cd chronosgraph-backend
copy .env.eval.example .env.eval      # then edit: new passwords, your Groq key
```
`.env.eval` holds secrets: do not commit it, and use credentials different from
production. The compose file never reads the production `.env`.

## Start
Always pass the env file explicitly:
```powershell
docker compose -f docker-compose.eval.yml --env-file .env.eval up -d --build
# optional API + worker for end-to-end smoke tests:
docker compose -f docker-compose.eval.yml --env-file .env.eval --profile full up -d
```
Run scripts inside `eval-runner`:
```powershell
docker compose -f docker-compose.eval.yml --env-file .env.eval exec eval-runner python -c "from app.config import settings; print(settings.neo4j_uri, settings.llm_model)"
```

## Verify isolation
```powershell
docker compose -f docker-compose.eval.yml --env-file .env.eval ps
# production hostnames must NOT resolve in the eval network:
docker compose -f docker-compose.eval.yml --env-file .env.eval exec eval-runner python -c "import socket; [print(h, socket.gethostbyname_ex(h) if h.startswith('eval-') else 'resolves!' if socket.getaddrinfo(h,None) else '') for h in ['eval-neo4j']]"
```
Expected: `neo4j`, `postgres`, `redis` fail to resolve; `eval-*` resolve; the
effective `settings.neo4j_uri` is `bolt://eval-neo4j:7687`.

Known limit: production publishes its ports on the host, so a container *could*
reach them through `host.docker.internal`. They would reject the evaluation
credentials, and the evaluation runner will refuse to start unless
`EVAL_STACK=1` and every DB host starts with `eval-`.

## Stop / teardown
```powershell
# stop, keep data
docker compose -f docker-compose.eval.yml --env-file .env.eval down
# stop and DELETE ONLY evaluation data (the named chronosgraph_eval_* volumes)
docker compose -f docker-compose.eval.yml --env-file .env.eval down -v
```
`down -v` is scoped to this compose project's volumes; it cannot touch the
production volumes.
