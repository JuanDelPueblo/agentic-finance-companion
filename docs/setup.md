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

## Clerk authentication

Use the same Clerk application for the browser and the API.

- Set `CLERK_JWT_KEY` to the Clerk JWT verification public key and `CLERK_ISSUER` to the session token issuer in the root `.env`. Set `CLERK_AUTHORIZED_PARTIES` to a JSON array containing the exact frontend origins, such as `["http://localhost:5173"]`.
- When using Compose, set `VITE_CLERK_PUBLISHABLE_KEY` in the root `.env`. When running Vite on the host, set it in `frontend/.env.local` instead. Restart the relevant services after changing these settings.
- For the CI-built frontend image, set the repository's `VITE_CLERK_PUBLISHABLE_KEY` Actions variable before publishing. Configure the deployed origin in the API's `CLERK_AUTHORIZED_PARTIES`.

The publishable key is embedded in the frontend bundle. The Demo remains available without Clerk configuration. See the [Clerk React quickstart](https://clerk.com/docs/react/getting-started/quickstart).

## Plaid Sandbox

The frontend uses Plaid Sandbox, which provides fake banks and transactions.

1. Copy `.env.example` to `.env`. Fill in `PLAID_CLIENT_ID` and `PLAID_SANDBOX_SECRET` from the [Plaid dashboard](https://dashboard.plaid.com/developers/keys). Generate `TOKEN_ENCRYPTION_KEY` using the command in the example file. Configure Clerk as described above.
2. Set `ANTHROPIC_API_KEY` for plan generation, or set `LLM_PROVIDER=openai` and `OPENAI_API_KEY`.
3. Set `PLAID_WEBHOOK_URL` to a public HTTPS URL that forwards to the backend's `POST /api/plaid/webhook` route. Configure it before linking a bank so Plaid can notify the API when history is ready. For testing on your computer, forward that route through an HTTPS tunnel you control.
4. Start the stack and apply migrations from the repository root.

    ```sh
    docker compose up --build -d
    docker compose exec backend uv run alembic upgrade head
    ```

5. Open [localhost:5173](http://localhost:5173), choose **Signup**, and create a local test account. Choose **Connect bank** from Home or Profile. In Plaid Link, select **First Platypus Bank** and enter the Sandbox credentials `user_good` and `pass_good`. See [Plaid Sandbox](https://plaid.com/docs/sandbox/).
6. Open **History** to see imported activity. Open **Plan** and choose **Generate plan**. If Plaid is still importing transaction history, wait for the webhook delivery and retry. See [Plaid Transactions webhooks](https://plaid.com/docs/transactions/webhooks/).

To seed the database from the command line, run `uv run python scripts/plaid_sandbox_link.py` from `backend/` after applying migrations. The script uses its own local test user.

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

1. The endpoint returns 409 and makes no plan in three cases: the user has no bank
   connection, a connection needs to be repaired or linked again, or Plaid is still
   delivering a connection's transaction history. The frontend shows the 409 message
   (`detail`) next to a "Try generating again" button. Plaid delivers about 30 days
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
