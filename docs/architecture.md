# Architecture

This page explains how the backend is built: how a request moves through it, what each
module does, and why it was designed that way. Exact endpoint behavior, calculation rules,
settings, and table columns are in the [reference](reference.md).

## Request path

The React app and the API share one origin, and every API path starts with `/api`. In
development, the Vite dev server forwards `/api` to the backend (`frontend/vite.config.ts`,
target set by `API_PROXY_TARGET`). In production, the server's router sends `/api` to the
backend container and every other path to the nginx container that serves the built app.
The frontend's API client (`frontend/src/api/client.ts`) attaches the user's Clerk session
token as a `Bearer` header to each request.

On the backend, a protected route depends on `get_current_user_id`
(`backend/app/dependencies.py`). That dependency verifies the token, finds or creates the
local user, and passes the user's ID to the route. Every database query in a route filters
by that ID, so one user can never read another user's data. Each request gets its own
async SQLAlchemy session from `get_session` (`backend/app/core/db.py`), drawn from a pool
of 10 connections plus 10 overflow.

## Modules

| Module | Path | Responsibility |
|---|---|---|
| App | `backend/app/main.py` | Creates the FastAPI app, mounts the routers, and serves `/api/health`. |
| Settings and database | `backend/app/core/db.py` | Reads settings from the environment and `.env`, and creates the database engine and sessions. |
| Sign-in | `backend/app/auth/` | Verifies Clerk session tokens and serves `/api/auth/me`. |
| Current user | `backend/app/dependencies.py` | Turns a verified token into a local user, creating the user on first sign-in. |
| Bank data | `backend/app/plaid/` | Plaid Link tokens, bank connections, transaction sync, and webhooks. |
| Financial state | `backend/app/financial_state/` | Computes the six financial quantities from stored accounts and transactions. |
| Goals | `backend/app/goals/` | Adds, lists, and removes savings goals. |
| Planning | `backend/app/planning/` | Questions, context, plan generation, validation, and flagging plans after a change. |
| LLM adapter | `backend/app/llm.py` | Calls Anthropic or OpenAI and returns a validated reply. |
| Models | `backend/app/models/` | SQLAlchemy models for the 12 tables. |
| Worker | `backend/app/worker.py` | A placeholder process that waits for shutdown. It doesn't process jobs yet. |
| Migrations | `backend/alembic/` | Alembic migrations that create and change the schema. |

## Sign-in

Clerk handles registration and sign-in in the browser. The backend never sees a password.
`verified_clerk_user_id` (`backend/app/auth/clerk.py`) accepts a request only when all of
these hold:

- the `Authorization` header carries a Bearer token;
- the token is a Clerk session token, not another Clerk token type;
- its signature verifies against `CLERK_JWT_KEY`, and its `azp` claim (the web address that
  requested it) is in `CLERK_AUTHORIZED_PARTIES`;
- its issuer equals `CLERK_ISSUER`, its subject (the Clerk user ID) is a non-empty string,
  and it has a numeric expiration time.

Anything else returns 401. The key is checked locally, so verifying a token makes no call
to Clerk.

`get_current_user` then looks up `users.auth_subject`. On a user's first request, it
inserts the row with `ON CONFLICT DO NOTHING` on the unique `auth_subject` constraint and
reads it back, so two first requests that arrive together still create a single user.

The project started with its own registration and password login. It moved to Clerk so
that the team doesn't store passwords or build account recovery. The migrations from that
period remain in `backend/alembic/versions/`.

## Bank data

### Plaid client

`backend/app/plaid/client.py` wraps the Plaid Python SDK. The SDK blocks, so `call` runs
each SDK method in a thread to keep the async server free for other requests. A Plaid
error becomes a `PlaidError` with an HTTP status: 409 for `ITEM_LOGIN_REQUIRED`, which the
user fixes by signing in to the bank again; 400 for invalid input; and 502 for anything
else. The client always uses Plaid's Sandbox environment.

Plaid access tokens are encrypted with Fernet, a symmetric encryption scheme from the
`cryptography` package, using `TOKEN_ENCRYPTION_KEY`. The database stores only the
encrypted token (`plaid_items.access_token_encrypted`).

### Linking and syncing

`link_item` (`backend/app/plaid/sync.py`) exchanges Plaid Link's public token for an access
token, saves the connection (a row in `plaid_items`), and commits before syncing. A sync
that fails then doesn't lose the access token.

`sync_item` imports the connection's accounts, then calls Plaid's `/transactions/sync` in a
loop until Plaid reports no more pages. Each page carries added, modified, and removed
transactions and a cursor that marks the position in the stream:

- added and modified transactions are inserted or updated by their Plaid transaction ID;
- removed transactions are deleted;
- the cursor and Plaid's history status are saved on the connection.

If any Plaid call fails, the whole sync rolls back, so nothing is half-imported and the
next sync starts again from the saved cursor. Syncing with a cursor instead of fetching by
date range means a repeated sync never duplicates transactions.

Plaid reports amounts as positive when money leaves the account. The backend keeps that
sign convention in `transactions.amount` and uses it in every calculation.

### Webhooks

Plaid notifies the backend through `POST /api/plaid/webhook`. Before the route runs,
`verify_plaid_webhook` (`backend/app/plaid/webhook_verification.py`) checks the
`Plaid-Verification` header, a JWT that Plaid signs:

1. The header's algorithm must be `ES256`. Pinning the algorithm stops a token signed
   another way, for example with the public key as an HMAC secret, from passing.
2. The key ID must match a current Plaid verification key. Keys are fetched from Plaid once
   and cached in memory.
3. The signature must verify, and the token must be no more than 5 minutes old, so a
   captured webhook can't be replayed later.
4. The SHA-256 hash of the request body must equal the token's `request_body_sha256`
   claim, compared in constant time.

A request that fails any check returns 401. The route then stores the event in
`webhook_events` and commits before acting on it, so a failure while handling an event
doesn't lose the notification. It handles two webhook types:

- **`TRANSACTIONS` with `SYNC_UPDATES_AVAILABLE`:** runs `sync_item`, then checks whether
  the new data matters to the user's plan (see [Flagging a plan](#flagging-a-plan-after-a-change)).
- **`ITEM`:** updates the connection's status. `LOGIN_REPAIRED` sets it back to `healthy`.
  The other codes map to `login_required`, which the user fixes through Plaid Link in
  update mode, or to `disconnected`, which needs the bank linked again. The mapping is
  `CONNECTION_STATUS_FOR_CODE` in `backend/app/plaid/sync.py`.

Webhooks for connections the backend doesn't know are acknowledged and ignored.

## Financial-state engine

`backend/app/financial_state/engine.py` computes six quantities from the stored accounts
and transactions: available cash, credit balance owed, monthly income, net monthly
spending, monthly net cash flow, and spending by category. It counts only posted
transactions, groups every amount by currency, and does all arithmetic with Python's
`Decimal` on PostgreSQL `NUMERIC` columns. Floating-point numbers would round cents
unpredictably. The output is sorted by currency code and by amount, so identical data
always produces identical output, whatever order the database returns rows in.

The engine is plain code with no LLM involved. That makes every figure the planner sees
reproducible and testable against expected values. The exact rules for each quantity are in
the [reference](reference.md#financial-state-rules).

## Planning

A plan covers the current month. The backend computes the user's finances, an LLM proposes
how to split the month's money, and the backend checks the proposal before the user sees
it. The LLM never computes a figure, because LLMs don't guarantee exact or repeatable
arithmetic. Its job is to choose allocations and explain them. The code is in
`backend/app/planning/`, and `create_plan` in `router.py` runs these steps in order.

1. **Bank readiness.** The request returns 409 and makes no plan when the user has no bank
   connection, when a connection needs to be repaired or linked again, or when Plaid is
   still delivering a connection's history. The planner waits for the history status
   `HISTORICAL_UPDATE_COMPLETE`, because a plan built on the first 30 days would misjudge
   monthly income and spending.

2. **Missing context.** Bank data can't show income that hasn't arrived, bills that haven't
   been paid, or cash held elsewhere. `missing_context.py` asks the LLM, as a detector with
   a fixed output schema, whether any of three totals for the rest of the month is
   uncertain: income still expected (`remaining_income`), essential bills still unpaid
   (`remaining_essential_bills`), and cash usable now (`available_cash`). If any is, the
   response carries the questions, the planning date, and a hash of the context they were
   asked about, and no plan is made. A detector failure returns 503 instead of planning
   without the check.

    The answers go to `POST /api/plans/clarifications` and are stored in `user_context`
    under the key `planning_clarification`. They're tied to the date and the hash, so a new
    day or new bank data makes them stale. Using a hash means the backend doesn't have to
    guess which changes affect which answer.

3. **Context.** `context.py` builds what the LLM sees from the financial-state engine. It
   uses only USD amounts and never includes account IDs or tokens. Besides balances,
   3 months of history, and the user's goals, it computes expected income (the lowest of
   the last 3 months, so aid that arrives once a semester isn't counted again), essential
   minimums (last month's loan payments and rent and utilities), runway, and the shortfall.
   Confirmed answers replace the matching estimates. The context and its SHA-256 hash are
   saved in `financial_states`, so every plan can be traced to the exact figures it was
   built from.

4. **Proposal.** The planner prompt (`prompt.py`) and the context go to the LLM adapter,
   which asks for a `PlanProposal` (`schemas.py`): funding split between income and cash,
   one allocation per category with a reason, a summary, a reply to the user's note, and
   the context figures the text cites.

5. **Validation.** `validator.py` checks the proposal against the context: the funding
   fits, the allocations add up, categories and goals exist, essentials aren't cut, and
   every dollar amount in the text appears in the plan or in a cited figure. Any problems
   go back to the LLM in a follow-up message, up to twice.

6. **Saving.** A passing plan is saved in `plans` with status `presented`. Each reply that
   failed validation is saved with status `rejected`, and every saved plan gets a
   `plan_validations` row, so retries can be counted later. If no reply passes, the
   endpoint returns the previous valid plan marked `updated: false`.

## LLM adapter

`generate` in `backend/app/llm.py` is the only place the backend calls an LLM. It takes a
system prompt, a context object, an output schema (a Pydantic model), and an optional
`validate` function. `LLM_PROVIDER` picks Anthropic or OpenAI, and only the API call
differs between them. Both use the provider's structured-output mode with a JSON schema
generated from the Pydantic model.

The provider SDKs already retry timeouts, rate limits, and server errors. The adapter
retries only replies it can't use: a reply cut off at the token limit, a reply that
doesn't match the schema, or one that fails `validate`. It retries at most twice, sending
the problems back each time. A refusal stops immediately. Each call times out after
15 seconds and logs the model, attempt, stop reason, duration, and token counts.

The context argument must be one of the engine's schemas, never a database model, so
account IDs and access tokens can't reach the LLM by accident. Supporting two providers
lets the team compare cost and latency on the evaluation sets and avoids depending on one
vendor.

## Flagging a plan after a change

After a Plaid sync and after a goal is added or removed, `replan.py` decides whether the
change matters to the latest plan. Before the change, the caller captures the bank context.
After it, `material_changes` compares the money left after the plan's remaining spending:
cash plus expected income, less what each planned category hasn't spent yet. Planned
activity, such as paying the budgeted rent, lowers cash and the remaining rent by the same
amount and leaves the figure unchanged. The change matters when:

- the plan is for an earlier month;
- the goals changed;
- the money left moved by at least USD 50.00 or 10% of the plan's spending without savings,
  whichever is larger.

A change that matters saves its reason in `user_context` under the key
`pending_plan_update`. `GET /api/plans/latest` returns the newest reason saved after the
plan was created, as `pending_update`, so making a new plan clears it. The backend doesn't
make the new plan itself: a new transaction usually makes the user's earlier answers stale,
so the user has to answer the questions again first. The rule's known limits and its
evaluation are in `backend/evals/replanning/README.md`.

## Data model

PostgreSQL stores 12 tables, defined in `backend/app/models/`. Every table uses a UUID
primary key. Money columns are `NUMERIC`, and snapshots and answers are `JSONB`.

| Table | Holds |
|---|---|
| `users` | One row per Clerk user, keyed by the unique `auth_subject`. |
| `plaid_items` | One row per bank connection: the encrypted access token, connection status, sync cursor, and history status. |
| `accounts` | The accounts in each connection, with their type, balances, and currency. |
| `transactions` | Synced transactions with amount, date, category, Plaid transaction code, and `pending` or `posted` state. |
| `webhook_events` | Every Plaid webhook received, with when it was processed. |
| `jobs` | A queue table for background jobs. Nothing uses it yet. |
| `user_context` | Answers to the planner's questions (`planning_clarification`) and plan-update flags (`pending_plan_update`). |
| `goals` | Savings goals with a target amount and an optional date. |
| `financial_states` | The context each plan was built from, its hash, and the context version. |
| `plans` | Every proposal the LLM returned, with status `presented` or `rejected`. |
| `plan_validations` | The validator's result and violations for each plan. |
| `chat_messages` | Reserved for conversations about a plan. Nothing uses it yet. |

The relationships run from `users` outward: a user has connections, a connection has
accounts, and an account has transactions. Users also own goals, context entries, financial
states, and plans. Each plan points to the financial state it was built from and has its
validations.

## Design decisions

- **A modular monolith instead of microservices.** One FastAPI process with separate
  modules keeps a three-person team to a single deployment and a single database
  transaction per request, while each module can still be tested on its own.
- **PostgreSQL instead of MongoDB or SQLite.** Relational integrity fits the
  user-connection-account-transaction chain, `NUMERIC` stores money exactly, and `JSONB`
  stores snapshots without a schema per version.
- **Deterministic figures, LLM text.** The engine computes every number, and the validator
  rejects any dollar amount the LLM invents. The LLM only chooses and explains.
- **Store webhooks first.** Saving each event before acting on it means a crash while
  handling it leaves a record.
- **Questions before plans.** Asking for missing totals, instead of assuming bank data is
  complete, suits users whose aid or pay arrives irregularly.
- **Flag instead of replan.** Making a plan automatically after every change would
  usually stop at the same questions, so the backend records why the plan is out of date
  and lets the user start the new plan.
