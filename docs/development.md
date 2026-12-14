# Development

This guide explains how the backend is organized, how to run the checks, and how a change
reaches the hosted app. It assumes you have the app running as described in the
[setup guide](setup.md).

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

## Bank connections

Plaid Link is the window where a user signs in to their bank. The frontend opens it with a
link token, and the backend then saves the bank connection. The backend reads transactions
with Plaid's `/transactions/sync` endpoint, which returns only the changes since a saved
cursor. Repeating a sync therefore never duplicates transactions, which polling by date
range could.

| Endpoint | What it does |
|---|---|
| `POST /api/plaid/link-token` | Creates a link token. To repair a broken bank connection, send its `item_id`. |
| `POST /api/plaid/exchange` | Saves the bank connection from Plaid Link and imports its accounts and transactions. |
| `POST /api/plaid/webhook` | Receives updates from Plaid, imports new transactions, and records connections that need the user to sign in again. It rejects with 401 any request without a valid Plaid signature (the `Plaid-Verification` header) made in the last 5 minutes for that exact body. |

Each sync stores Plaid's history status in `plaid_items.history_status`. Plaid delivers
about 30 days first and the full history within minutes, and the planner waits for the
status `HISTORICAL_UPDATE_COMPLETE`.

## Plans and goals

A plan covers the current month. The backend computes the user's finances, an LLM
proposes how to split the month's money, and the backend checks the proposal before the
user sees it. The LLM never computes a figure itself, because LLMs don't guarantee exact
or repeatable arithmetic. The code is in `backend/app/planning/`.

| Endpoint | What it does |
|---|---|
| `POST /api/plans` | Makes a plan for the current month, or returns questions first. Optional body: `{"note": "..."}`, the user's request in their own words (up to 500 characters). |
| `POST /api/plans/clarifications` | Saves the user's answers to the planner's questions. It doesn't make a plan. |
| `GET /api/plans/latest` | Returns the user's most recent plan, with `pending_update` set when the plan needs an update. |
| `POST /api/goals` | Adds a savings goal: a name, a target amount, and an optional target date. |
| `GET /api/goals` | Lists the user's goals. |
| `DELETE /api/goals/{goal_id}` | Removes a goal. |

### How a plan is made

1. **Bank readiness.** `POST /api/plans` returns 409 and makes no plan when the user has no
   bank connection, when a connection needs to be repaired or linked again, or when Plaid
   is still delivering a connection's history. The frontend shows the message (`detail`)
   next to a **Try generating again** button.

2. **Missing context.** Bank data can't show income that hasn't arrived, bills that
   haven't been paid, or cash held elsewhere. A detector, which is an LLM call with a
   fixed schema, decides whether any of three totals for the rest of the month is
   uncertain: income still expected (`remaining_income`), essential bills still unpaid
   (`remaining_essential_bills`), and cash usable now (`available_cash`). If one is, the
   response has `updated: false` and a `clarification` object with the questions, the
   planning date, and a hash of the financial context. No plan is made yet.

    The frontend sends the answers to `POST /api/plans/clarifications` with that date and
    hash, then calls `POST /api/plans` again. The answers expire when the date changes or
    when new bank data changes the hash, and a stale submission returns 409. A detector
    failure returns 503, so the planner never skips the questions. The full rules are in
    `backend/evals/missing_context/README.md`.

3. **Context.** `context.py` builds what the LLM sees from the financial-state engine. It
   uses only USD amounts and never includes account IDs or tokens. It has:
    - available cash and credit owed;
    - income, spending, and spending by category for the last 3 complete months;
    - the user's goals.

    It also computes:
    - **expected income:** the lowest of those 3 months, so aid that arrives once a semester
      isn't counted again in later months;
    - **essential minimums:** last month's loan payments and rent and utilities;
    - **runway:** how many months available cash covers those essentials;
    - **estimated shortfall:** how much the essentials left this month exceed the income
      and cash left, using estimates where the user gave no answer;
    - **shortfall:** the same gap, set only when the user has confirmed all three totals.

    A confirmed answer replaces its estimate: confirmed income replaces expected income,
    confirmed bills replace the essential minimums, and confirmed cash replaces the linked
    cash. The backend saves this context and its SHA-256 hash in `financial_states`.

4. **Proposal.** The LLM replies with a `PlanProposal` (`schemas.py`):
    - funding, split between income and cash;
    - one allocation per category, each with a short reason;
    - a summary that starts with how much the user can spend this month;
    - a reply to the user's note, or `""` when there is no note;
    - the context figures the text cites.

5. **Validation.** `validator.py` checks the proposal:
    - the funding fits expected income and available cash;
    - the allocations add up to the funding;
    - categories and goals exist;
    - essentials aren't cut below last month. If there is a shortfall, the plan must instead
      spend all the money on essentials and cite the shortfall;
    - every `$` amount in the summary, the reply, and each allocation's reason is in the
      plan or cited from the context;
    - the reply is empty when there is no note.

    If anything fails, the LLM is asked again with the problems listed, up to twice.

6. **Saving.** A plan that passes is saved with status `presented`. Each reply that failed
   a check is saved with status `rejected`, so retries can be counted. Every saved plan has
   a `plan_validations` row with its violations. If no plan passes, or the LLM can't be
   reached, the endpoint returns the last valid plan with `updated: false` and the reason.
   If there is no earlier plan, it returns 503.

### Flagging a plan after a change

After a Plaid sync and after a goal is added or removed, `replan.py` decides whether the
change matters to the latest plan. It compares the money left after the plan's remaining
spending just before and just after the change. That amount is cash plus expected income,
less what each planned category hasn't spent yet, so planned activity such as paying the
budgeted rent leaves it unchanged. The change matters when:

- the plan is for an earlier month;
- the goals changed;
- the money left moved by at least USD 50.00 or 10% of the plan's spending without
  savings, whichever is larger.

A change that matters saves its reason in `user_context` with the key
`pending_plan_update`. `GET /api/plans/latest` returns the reason as `pending_update`
until the user makes a new plan, and the Plan screen asks the user to make one. The
backend doesn't make the new plan itself, because a new transaction usually makes the
user's earlier answers stale, so the user has to answer the questions again first. The
rule, its known limits, and its evaluation are in `backend/evals/replanning/README.md`.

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
