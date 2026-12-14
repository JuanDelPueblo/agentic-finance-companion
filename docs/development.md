# Development

This guide covers the day-to-day work on the code: running the checks, keeping the API
contract in sync, running the evaluations, and how a change reaches the hosted app. It
assumes you have the app running as described in the [setup guide](setup.md). For how the
backend is built, read the [architecture](architecture.md). For endpoints, settings, and CI
jobs, read the [reference](reference.md).

## Checks

| Suite | Command |
|---|---|
| Backend lint and format | `cd backend && uv run ruff check . && uv run ruff format --check .` |
| Backend tests | `cd backend && uv run pytest` |
| Frontend unit tests | `cd frontend && npm test` |
| End-to-end tests | `cd frontend && npx playwright test` |

Most backend tests need a real PostgreSQL database, because the calculations depend on
PostgreSQL's exact decimal arithmetic. Without a test database, `pytest` skips those
tests. CI always runs them, so run them yourself before you open a pull request.

1. With the Compose stack running, create a test database once.

    ```sh
    docker compose exec db createdb -U finance finance_test
    ```

2. Run the tests against it.

    ```sh
    cd backend
    TEST_DATABASE_URL=postgresql+psycopg://finance:finance@localhost:5432/finance_test uv run pytest
    ```

    The last line reports the number of tests that passed and were skipped.

The test database name must end in `_test`, which keeps a test run from wiping a real
database. Each run drops and recreates the schema, then applies every Alembic migration.
Each test rolls back its own changes.

The frontend and end-to-end tests use simulated API responses and need no containers or
credentials.

## API contract

FastAPI generates the OpenAPI document (`backend/openapi.json`) from the backend's routes
and response models. The frontend generates its TypeScript types
(`frontend/src/api/schema.d.ts`) from that document. A backend change that breaks the
frontend then shows up as a type error instead of a bug in the browser.

After you change a schema or a route:

1. Regenerate the OpenAPI document.

    ```sh
    cd backend && uv run python scripts/export_openapi.py
    ```

2. Regenerate the TypeScript types from the repository root.

    ```sh
    cd frontend && npm ci && npm run generate:api
    ```

3. Fix any type errors that `cd frontend && npm run typecheck` reports.
4. Commit the regenerated files with your change.

CI fails if the committed files are out of date or if the frontend no longer type-checks
against them. While the backend runs, you can browse and try the API at
<http://localhost:8000/docs>.

## Evaluations

`backend/evals/` holds the sets that measure the planner and the replanning check. Each
folder has its own README or rubric.

| Folder | What it measures |
|---|---|
| `missing_context/` | Whether the detector asks for the right totals, on 30 synthetic profiles. It calls the hosted LLM. |
| `replanning/` | Whether the replanning check flags material events and ignores the rest, on 60 labeled events. It calls no LLM. |
| `grounding/` | The rubric for checking that every claim and number in a plan comes from its context. |
| `scope/` | The 30 adversarial notes and the rubric for checking that plans stay out of investment, product, debt, tax, and legal advice. |

For example, run the replanning evaluation against a test database. Every write is rolled
back.

```sh
cd backend
uv run python -m evals.replanning.run \
  --database-url postgresql+psycopg://finance:finance@localhost:5432/finance_test \
  --output evals/replanning/results.json
```

The command prints the share of material and immaterial events that were flagged, for the
development and held-out sets.

## Deployment

The app runs at <https://agf.uncoil.ing>. When every CI job passes on `main`, the
`publish` job pushes two images to the GitHub Container Registry (GHCR),
`agentic-finance-backend` and `agentic-finance-frontend`, each tagged `main` and with the
commit SHA. The server checks for a new `main` image every few minutes and redeploys. Each
deploy runs `alembic upgrade head` before the backend starts, so a migration merged to
`main` reaches the server's database.

The production frontend image is built from `frontend/Dockerfile.prod`: it builds the app
and serves it with nginx. On the server, requests under `/api` go to the backend and every
other path goes to the frontend.

The Clerk publishable key is built into the frontend bundle, so set the repository's
`VITE_CLERK_PUBLISHABLE_KEY` Actions variable before publishing. Add the deployed address
to the API's `CLERK_AUTHORIZED_PARTIES`.

## Documentation site

MkDocs reads `mkdocs.yml` and builds the pages in `docs/`. Run the same strict build as CI
from the repository root.

```sh
uvx --with-requirements docs/requirements.txt mkdocs build --strict
```

The build writes the site to `site/`. A push to `main` that changes `docs/` publishes it to
GitHub Pages.
