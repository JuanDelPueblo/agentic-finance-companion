# Agentic Finance Companion

A capstone project to help students and early-career adults with irregular income
turn their bank data into a financial plan.

Capstone project, University of Puerto Rico at Mayagüez, Fall 2026.

## Team

| Member | GitHub | Area |
|---|---|---|
| Edyan A. Cruz Vélez | [JuanDelPueblo](https://github.com/JuanDelPueblo) | Infrastructure and integrations |
| Julio Camacho | [CdoxHype](https://github.com/CdoxHype) | Backend and planning engine |
| Ángel A. Martínez Maldonado | [AngelMartinez33](https://github.com/AngelMartinez33) | Frontend and user experience |

## Current state

The app works end to end on Plaid Sandbox, Plaid's test environment with fake banks. A user signs in, links a Sandbox bank, answers the planner's questions, and gets a checked plan. When a bank update or a goal change affects the plan, the app tells the user and offers to make a new one.

| Part | State |
|---|---|
| Accounts and sign-in | Done: Clerk handles sign-in, and the backend verifies each session token |
| Plaid linking, transaction sync, and webhooks | Done on Plaid Sandbox |
| Financial-state calculations | Done: six endpoints under `/api/financial-state` |
| LLM adapter | Done: Anthropic and OpenAI, with replies checked against a schema |
| Plan generation and validation | Done: `POST /api/plans`, checked by a deterministic validator |
| Missing-context questions | Done: the planner asks for missing monthly totals before it plans |
| Replanning after events | Done: a bank sync or goal change that matters flags the plan for an update |
| Web interface | Done: connected to the API at <https://agf.uncoil.ing>, with a demo |

Compose runs the frontend, API, PostgreSQL, and a worker that waits for shutdown.
Alembic manages the database schema. Job processing is planned for later.

## Quick start

Run from the repository root with Docker Compose or Podman Compose.

```sh
docker compose up --build -d   # or: podman compose up --build -d
```

Open the [frontend](http://localhost:5173) or the
[interactive API reference](http://localhost:8000/docs). The stack starts with local
defaults. See the [setup guide](docs/setup.md) for configuration and host commands.

## Database migrations

With Docker Compose and uv installed, run this from the repository root to start
only PostgreSQL, apply the migrations, and verify the schema. For Podman, replace
`docker compose` with `podman compose`.

```sh
docker compose up -d --wait db &&
(
  cd backend &&
  uv run --locked alembic upgrade head &&
  uv run --locked alembic current &&
  uv run --locked alembic check
)
```

The initial migration creates 12 application tables. Alembic also creates
`alembic_version` to track the applied revision.

## Documentation

See [the documentation site](https://juandelpueblo.github.io/agentic-finance-companion/),
or read it in [`docs/`](docs/): [Overview](docs/index.md), [Setup](docs/setup.md), and
[Development](docs/development.md).

## License

Released under the [MIT License](LICENSE).
