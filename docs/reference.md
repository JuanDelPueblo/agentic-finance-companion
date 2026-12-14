# Reference

This page lists the API's endpoints, the rules behind each financial quantity, the
settings, the CI jobs, and the version numbers stored with each plan. For how the pieces fit
together, read the [architecture](architecture.md). The OpenAPI document,
`backend/openapi.json`, has the full request and response schemas, and a running backend
serves it interactively at <http://localhost:8000/docs>.

## Endpoints

Every endpoint except `/api/health` and `/api/plaid/webhook` needs a Clerk session token
in an `Authorization: Bearer` header. A missing, expired, or invalid token returns 401.
Money in requests and responses is a string with exactly two decimals, such as `"250.00"`.

### System and account

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `GET /api/health` | None | 200 with `{"status":"ok","database":{"connected":true}}`. If the database is unreachable, `status` is `degraded` and `connected` is `false`. | None |
| `GET /api/auth/me` | None | 200 with `user_id`, `email`, and `display_name`. The first call creates the local user. | 401 |

### Bank connections

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `POST /api/plaid/link-token` | `{"item_id": null}` for a new bank, or the connection's `item_id` to repair it | 200 with `link_token` | 404 if the connection isn't the user's. Plaid errors return 400, 409, or 502. |
| `POST /api/plaid/exchange` | `public_token` from Plaid Link and an optional `institution_name` | 200 with `item_id`, `institution_name`, and `connection_status`. Accounts and transactions are imported before the response. | Plaid errors return 400, 409, or 502. |
| `POST /api/plaid/webhook` | Plaid's webhook body, signed in the `Plaid-Verification` header | 204 | 401 if the signature, age, or body hash check fails |

### Financial state

All six endpoints are `GET` requests. The three monthly ones take an optional `month`
query parameter, a date such as `2026-11-15`, and use the calendar month that contains it.
Without it, they use the current month in UTC.

| Path | Query | Returns, for each currency |
|---|---|---|
| `/api/financial-state/available-cash` | None | `amount`, `included_accounts`, `missing_balance_accounts`, `oldest_sync_at` |
| `/api/financial-state/credit-balance-owed` | None | `amount`, `included_accounts`, `missing_balance_accounts`, `oldest_sync_at` |
| `/api/financial-state/monthly-income` | `month` | `amount`, `included_transactions` |
| `/api/financial-state/net-monthly-spending` | `month` | `amount`, `included_transactions` |
| `/api/financial-state/net-monthly-cashflow` | `month` | `income`, `spending`, `net_cash_flow`, `included_transactions` |
| `/api/financial-state/category-breakdown` | `month` | `categories`, each with `category`, `amount`, `included_transactions`, and `share_percent` |

Each response wraps its rows in `by_currency` and counts the accounts or transactions it
skipped because they have no currency (`unknown_currency_accounts` or
`unknown_currency_transactions`). The monthly responses also return `month`, the first day
of the month used.

### Goals

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `GET /api/goals` | None | 200 with the user's goals | 401 |
| `POST /api/goals` | `name` (1 to 120 characters), `target_amount` (more than 0, up to 12 digits with 2 decimals), and an optional `target_date` | 201 with the goal | 422 for invalid input |
| `DELETE /api/goals/{goal_id}` | None | 204 | 404 if the goal isn't the user's |

Adding or removing a goal flags the latest plan for an update.

### Plans

| Method and path | Request | Success | Errors |
|---|---|---|---|
| `POST /api/plans` | Optional `{"note": "..."}`, up to 500 characters | 200 with `updated`, `problem`, `plan`, and `clarification`. See the outcomes below. | 409 if the bank isn't ready, 503 if the question check fails or no plan can be made and none exists |
| `POST /api/plans/clarifications` | `as_of_date` and `context_hash` from the questions, the same `note`, and `answers` with all three keys | 200 with the merged answers. No plan is made. | 409 if the bank isn't ready or the date or hash is stale, 422 if every answer is `null` |
| `GET /api/plans/latest` | None | 200 with the latest presented plan and `pending_update`, which is `null` or the reason it needs an update | 404 if there's no plan yet |

`POST /api/plans` has three outcomes with status 200:

- **New plan:** `updated` is `true`, and `plan` is the new plan.
- **Questions first:** `updated` is `false`, `problem` asks the user to answer the
  questions, and `clarification` has `as_of_date`, `context_hash`, and `questions`.
  `plan` is the previous plan, or `null`.
- **No valid plan:** `updated` is `false`, `problem` gives the reason, and `plan` is the
  previous plan.

The three answer keys are `remaining_income`, `remaining_essential_bills`, and
`available_cash`. Each is a non-negative amount, or `null` to leave it unanswered or keep
an earlier answer. Zero is a valid answer.

## Financial-state rules

These rules describe `backend/app/financial_state/engine.py`.

**Rules for every quantity**

- Plaid's sign convention applies: an amount is positive when money leaves the account and
  negative when money comes in.
- Only posted transactions count. Pending transactions never count.
- A month runs from day 1 up to, but not including, day 1 of the next month.
- Amounts are grouped by the account's currency and sorted by currency code. A currency
  appears only when at least one row counts for it.
- An account or transaction with no currency isn't grouped. It's counted in
  `unknown_currency_accounts` or `unknown_currency_transactions`.
- Only the user's own connections count.
- Money is rounded half up to two decimals.

**Each quantity**

1. **Available cash:** the sum of the available balances of depository accounts, such as
   checking and savings. Overdrawn balances count as negative. An account with no balance
   is counted in `missing_balance_accounts`, and if no account in a currency has a
   balance, `amount` is `null`. `oldest_sync_at` is the oldest sync time among those
   accounts' connections, or `null` if one was never synced.
2. **Credit balance owed:** the same, for credit accounts, using the current balance. An
   overpaid card counts as zero, so it can't offset another card's debt. Loan and
   investment accounts are in neither quantity.
3. **Monthly income:** transactions in the month with category `INCOME` and a negative
   amount, reported as a positive sum.
4. **Net monthly spending:** transactions in the month with a positive amount and a
   category other than `INCOME`, `TRANSFER_IN`, or `TRANSFER_OUT`, minus refunds. A refund
   is a negative transaction with Plaid's transaction code `refund`, in any category. A
   negative transaction without that code doesn't reduce spending.
5. **Monthly net cash flow:** income (rule 3) and spending (rule 4) for each currency, and
   `net_cash_flow`, which is income minus spending. A transaction that is both income and a
   refund counts only as income here, so for that case this spending can differ from
   rule 4.
6. **Category breakdown:** the spending transactions from rule 4, grouped by category.
   A transaction with no category, or a refund in `INCOME`, `TRANSFER_IN`, or
   `TRANSFER_OUT`, is grouped as `UNCATEGORIZED`. `share_percent` is the category's amount
   divided by the currency's total, times 100, or `null` when the total is zero.
   Categories are sorted by amount, largest first, then by name.

Two consequences follow from these rules. A credit card payment from checking has category
`LOAN_PAYMENTS`, so a month with card purchases and the card's payment counts both as
spending. Because refunds subtract, a month's spending or a category's share can be zero,
negative, or above 100%.

## Configuration

The backend reads these settings from the environment and from `.env` in `backend/` or the
repository root (`backend/app/core/db.py`). The frontend reads
`VITE_CLERK_PUBLISHABLE_KEY` when it's built.

| Setting | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | None, required | The PostgreSQL URL, such as `postgresql+psycopg://finance:finance@localhost:5432/finance`. Compose sets it for the containers. |
| `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, `POSTGRES_PORT` | `finance`, `finance`, `finance`, `5432` | The local database container's credentials and published port. Compose builds the containers' `DATABASE_URL` from them. |
| `CLERK_JWT_KEY` | None | The Clerk public key that verifies session tokens. Write line breaks as `\n`. Every protected request fails without it. |
| `CLERK_ISSUER` | None | The issuer that session tokens must carry, the Clerk Frontend API URL. |
| `CLERK_AUTHORIZED_PARTIES` | `["http://localhost:5173"]` | A JSON array of the web addresses allowed to request tokens for the API. |
| `VITE_CLERK_PUBLISHABLE_KEY` | None | The Clerk publishable key built into the frontend. Without it, only the demo works. |
| `PLAID_CLIENT_ID`, `PLAID_SANDBOX_SECRET` | None | Plaid Sandbox credentials. |
| `PLAID_WEBHOOK_URL` | None | The public address Plaid sends webhooks to, passed to Plaid when a link token is made. |
| `TOKEN_ENCRYPTION_KEY` | None | The Fernet key that encrypts Plaid access tokens. Changing it makes stored tokens unreadable. |
| `LLM_PROVIDER` | `anthropic` | `anthropic` or `openai`. |
| `LLM_MODEL` | `claude-haiku-5-5` or `gpt-6-luna` | The model name. The default depends on the provider. |
| `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` | None | The key for the provider in use. |
| `API_PROXY_TARGET` | `http://localhost:8000` | Where the Vite dev server forwards `/api`. Compose sets it to the backend container. |
| `TEST_DATABASE_URL` | None | The database for the backend tests. Its name must end in `_test`. |

## CI jobs

`.github/workflows/ci.yml` runs on every pull request and on every push to `main`. The
`changes` job looks at which files changed, and a job for an unchanged part is skipped. A
skipped job counts as passed, so branch protection can require all of them.

| Job | Runs when these change | What it does |
|---|---|---|
| `changes` | Always | Decides which of the other jobs run. |
| `backend` | `backend/` | Ruff lint and format checks, then `pytest` against a PostgreSQL service with every migration applied. |
| `security` | `backend/` | `pip-audit` on the locked dependencies and Bandit on the backend code. |
| `frontend` | `frontend/` | Lint, type check, unit tests, and a production build. |
| `e2e` | `frontend/` | Playwright end-to-end tests in Chromium. |
| `contract` | `backend/`, `frontend/src/api/`, or the frontend's package files | Regenerates the OpenAPI document and the TypeScript types, and fails if they differ from the committed files or don't type-check. |
| `docs` | `docs/` or `mkdocs.yml` | The strict MkDocs build. |
| `publish` | A push to `main` that changes `backend/` or `frontend/`, after every other job passes | Builds and pushes the production images to GHCR. |

A change to the workflow file itself runs every job. A separate workflow,
`.github/workflows/pages.yml`, publishes this site when `docs/` changes on `main`.

## Versions stored with plans

Each plan records the versions of the code that built it, so results from different
versions can be told apart.

| Version | Value | Where it's stored | Defined in |
|---|---|---|---|
| Context | `3` | `financial_states.engine_version` | `CONTEXT_VERSION` in `backend/app/planning/context.py` |
| Validator | `4` | `plan_validations.validator_version` | `VALIDATOR_VERSION` in `backend/app/planning/validator.py` |
| Question prompt | `1` | Evaluation results | `PROMPT_VERSION` in `backend/app/planning/missing_context.py` |
| Model | Provider default or `LLM_MODEL` | `plans.model_name` | `DEFAULT_MODELS` in `backend/app/llm.py` |
