# Setup

## Run in containers

With Docker Compose or Podman Compose installed, run from the repository root.

```sh
docker compose up --build -d   # or: podman compose up --build -d
```

Open [localhost:5173](http://localhost:5173). The page reads **Backend: ok** when the
API can reach PostgreSQL. The API reference is at [localhost:8000/docs](http://localhost:8000/docs).
The worker starts alongside the API and waits for shutdown.

Stop the stack with `docker compose down` or `podman compose down`.

## Run on the host

To run the API and frontend on the host, install [uv](https://docs.astral.sh/uv/)
and Node.js 24. Start PostgreSQL from the repository root.

```sh
docker compose up -d db   # or: podman compose up -d db
cd backend
uv sync --locked
uv run uvicorn app.main:app --reload
```

In a second terminal, start the frontend from the repository root.

```sh
cd frontend
npm ci
npm run dev
```

## Local settings

Copy `.env.example` to `.env` if you want to override the PostgreSQL defaults.
Compose builds the container connection URL from the `POSTGRES_*` settings.
When running the API on the host, update `DATABASE_URL` to match any changes to
the database credentials or published port.

## Plaid Sandbox

The Plaid Sandbox is Plaid's test environment with fake banks. Follow these steps to
load Sandbox accounts and transactions into your local database without a frontend.

You need Plaid Sandbox keys from the
[Plaid dashboard](https://dashboard.plaid.com/developers/keys).

1. Copy `.env.example` to `.env` if you don't have a `.env` yet.
2. In `.env`, set `PLAID_CLIENT_ID` and `PLAID_SANDBOX_SECRET` to your Sandbox keys.
3. Generate an encryption key with the command in `.env.example`, and set
   `TOKEN_ENCRYPTION_KEY` to it.
4. Start PostgreSQL from the repository root:

    ```sh
    docker compose up -d --wait db   # or: podman compose up -d --wait db
    ```

5. Create the tables. From `backend/`, run:

    ```sh
    uv run alembic upgrade head
    ```

6. Link a Sandbox bank:

    ```sh
    uv run python scripts/plaid_sandbox_link.py
    ```

    The script prints `Linked First Platypus Bank as item <id> with <n> transactions.`
    The accounts and transactions are now in PostgreSQL, under a local test user.

## Plaid endpoints

Plaid Link is the window where a user signs in to their bank. The frontend opens it with
a link token, and the backend then saves the bank connection.

| Endpoint | What it does |
|---|---|
| `POST /api/plaid/link-token` | Creates a link token. To reconnect a broken bank connection, send its `item_id`. |
| `POST /api/plaid/exchange` | Saves the bank connection from Plaid Link and imports its accounts and transactions. |
| `POST /api/plaid/webhook` | Receives updates from Plaid. Imports new transactions and records connections that need a new sign-in. Rejects with 401 any request without a valid Plaid signature (the `Plaid-Verification` header) made in the last 5 minutes for that exact body. |

## Plans and goals

A plan covers the current month. The backend computes the user's finances, the LLM
proposes how to split the month's money, and the backend checks the proposal before the
user sees it.

| Endpoint | What it does |
|---|---|
| `POST /api/plans` | Makes a plan for the current month. Optional body: `{"note": "..."}`, the user's request in their own words (up to 500 characters). Needs `ANTHROPIC_API_KEY` (or `OPENAI_API_KEY` with `LLM_PROVIDER=openai`). |
| `GET /api/plans/latest` | Returns the user's most recent plan. |
| `POST /api/goals` | Adds a savings goal: a name, a target amount, and an optional target date. |
| `GET /api/goals` | Lists the user's goals. |
| `DELETE /api/goals/{goal_id}` | Removes a goal. |

How a plan is made (`backend/app/planning/`):

1. If Plaid is still delivering the transaction history of any of the user's bank
   connections, the endpoint returns 409 and makes no plan. Plaid delivers about 30 days
   first and the full history within minutes. Each sync stores Plaid's status in
   `plaid_items.history_status`, and the planner waits for `HISTORICAL_UPDATE_COMPLETE`.

2. `context.py` builds what the LLM sees from the financial-state engine. It uses only
   USD amounts and never includes account IDs or tokens. It has:
    - available cash and credit owed;
    - income, spending, and spending by category for the last 3 complete months;
    - the user's goals.

    It also computes:
    - **expected income:** the lowest of those 3 months, so aid that arrives once a semester
      isn't counted again in later months;
    - **essential minimums:** last month's loan payments and rent and utilities;
    - **runway:** how many months available cash covers those essentials;
    - **shortfall:** how much those essentials exceed expected income plus cash, if they do.

    The backend saves this context and its SHA-256 hash in `financial_states`.

3. The LLM replies with a `PlanProposal` (`schemas.py`):
    - funding, split between income and cash;
    - one allocation per category, each with a short reason;
    - a summary that starts with how much the user can spend this month;
    - a reply to the user's note, or `""` when there is no note;
    - the context figures the text cites.

4. `validator.py` checks the proposal:
    - the funding fits expected income and available cash;
    - the allocations add up to the funding;
    - categories and goals exist;
    - essentials aren't cut below last month. If there is a shortfall, the plan must instead
      spend all the money on essentials and cite the shortfall;
    - every `$` amount in the summary, the reply, and each allocation's reason is in the
      plan or cited from the context;
    - the reply is empty when there is no note.

    If anything fails, the LLM is asked again with the problems listed, up to twice.

5. A plan that passes is saved with status `presented`. Each reply that failed a check is
   saved with status `rejected`, so retries can be counted. Every saved plan has a
   `plan_validations` row with its violations. If
   no plan passes, or the LLM can't be reached, the endpoint returns the last valid plan
   with `updated: false` and the reason. If there is no earlier plan, it returns 503.
