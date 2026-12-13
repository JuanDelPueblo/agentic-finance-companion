# Agentic Finance Companion

The capstone aims to help students and early-career adults with irregular income
build a financial plan. It connects accounts through Plaid, computes the financial state,
asks for what the bank data can't show, and validates a plan drafted by an LLM.

## Current state

The app works end to end on Plaid Sandbox data: a user signs in, links a Sandbox bank,
answers any questions, and gets a validated plan. The app asks for a new plan when a bank
sync or goal change matters to it. A demo with synthetic data needs no account.

| Part | State |
|---|---|
| Accounts and sign-in | Done: Clerk sign-in, with session tokens verified by the backend |
| Plaid linking, transaction sync, and webhooks | Done on Plaid Sandbox |
| Financial-state calculations | Done: six endpoints under `/api/financial-state` |
| LLM adapter | Done: Anthropic and OpenAI, with validated structured replies |
| Plan generation and validation | Done: `POST /api/plans`, checked by a deterministic validator |
| Missing-context questions | Done: the planner asks for missing totals before it plans |
| Replanning after events | Done: a bank sync or goal change that matters flags the plan for an update |
| Web interface | Done: connected to the API at <https://agf.uncoil.ing>, with a demo |

## Project links

- [Source code](https://github.com/JuanDelPueblo/agentic-finance-companion)
- [Test runs](https://github.com/JuanDelPueblo/agentic-finance-companion/actions/workflows/ci.yml)

## Team

Edyan A. Cruz Vélez, Julio Camacho, and Ángel A. Martínez Maldonado. Capstone project,
University of Puerto Rico at Mayagüez, Fall 2026. Advisor: Fernando Torre.

## Architecture

```text
Browser ──► React app ──/api──► FastAPI backend ──► PostgreSQL
                                     ├──► Plaid
                                     └──► LLM provider
```

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI app, worker entry point, tests, and `openapi.json` |
| `frontend/` | React app and tests |
| `docs/` | This site |
| `compose.yaml` | PostgreSQL, API, worker, and frontend for local development |
| `.env.example` | Local PostgreSQL settings |
