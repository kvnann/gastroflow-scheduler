# gastroflow-scheduler

Python service of Gastroflow that builds shift plans. It consumes `schedule.generate` jobs from
BullMQ (queued by the NestJS backend), solves them with OR-Tools CP-SAT under the German labor
rules, and answers on `schedule.result`.

The worker (`python -m gastroflow_scheduler`) takes one job at a time, reports progress on the
generate job, adds the result to `schedule.result` and writes a heartbeat file that the container
health check reads (`python -m gastroflow_scheduler.healthcheck`, no Redis call). SIGTERM finishes
the current job before the process exits.

```sh
docker build -t gastroflow-scheduler:local .
```

Tests marked `redis` need a server: set `REDIS_URL` (they fail in CI when it is missing and skip
elsewhere).

## Commands

Requires [uv](https://docs.astral.sh/uv/) and Python 3.13 (installed by uv).

```sh
uv sync --locked                 # install dependencies
uv run ruff check                # lint
uv run ruff format --check       # formatting
uv run pytest                    # tests, including the 60 s performance test
uv run pytest -m 'not slow'      # tests without the performance test
```

Run `lefthook install` once to enable the pre-commit hook (gitleaks, ruff).

## Environment

Copy `.env.example` and adjust. Values are validated at start.

| Variable                     | Default                             | Meaning                                  |
| ---------------------------- | ----------------------------------- | ---------------------------------------- |
| `REDIS_URL`                  | required                            | Redis used by BullMQ                     |
| `SOLVER_THREADS`             | `4`                                 | CP-SAT worker threads (1-32)             |
| `HEARTBEAT_FILE`             | `/tmp/gastroflow-scheduler/heartbeat` | File touched by the liveness heartbeat |
| `HEARTBEAT_INTERVAL_SECONDS` | `10`                                | Heartbeat period (1-60)                  |
| `HEARTBEAT_MAX_AGE_SECONDS`  | `30`                                | Health check fails when older            |
| `LOG_LEVEL`                  | `INFO`                              | Log level                                |

## Contract

The job payloads are defined by the JSON Schema files of `@kvnann/gastroflow-contracts`. They are
fetched, never copied: the pinned version lives in `[tool.gastroflow.contracts]` of
`pyproject.toml`. `scripts/fetch_contract.py` downloads the tarball from the configured registry,
verifies its sha512 integrity and extracts the schemas into `.cache/contracts/<version>/`.

```sh
NODE_AUTH_TOKEN=<token with read:packages> uv run python scripts/fetch_contract.py
```

The test session fetches the schemas by itself when the cache is missing and `NODE_AUTH_TOKEN`
(or `GITHUB_TOKEN`) is set; without a token the tests fail with an instruction. Rules the JSON
Schema cannot express (Monday-to-Sunday period of 1-6 weeks, one demand entry per date, complete
months, status/error pairing) are enforced by the Pydantic validators.

## Owner prerequisites

- GitHub repository `kvnann/gastroflow-scheduler`.
- Read access of this repository to the `@kvnann/gastroflow-contracts` package (package settings,
  "Manage Actions access"), so CI's `GITHUB_TOKEN` can download the schemas.
- `lefthook` and `gitleaks` installed locally.
