# Agentic Finance Companion

The Agentic Finance Companion helps college students and early-career adults with
irregular income build a monthly financial plan. It reads their bank data through Plaid,
asks for what the bank data can't show, and has a large language model (LLM) draft a plan
that the backend checks before showing it.

To run the app on your computer, follow the [setup guide](setup.md). To change the code,
read the [development guide](development.md). The [architecture](architecture.md) page
explains how the backend is built, and the [reference](reference.md) lists its endpoints,
calculation rules, settings, and CI jobs. The hosted app is at
<https://agf.uncoil.ing>, and its demo needs no account.

## Current state

The app works end to end on Plaid Sandbox, Plaid's test environment with fake banks. A
user signs in, links a Sandbox bank, answers the planner's questions, and gets a checked
plan. When a bank update or a goal change affects the plan, the app tells the user and
offers to make a new one.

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

## How the parts fit together

The browser loads a React single-page app. The app sends every request under `/api` to a
FastAPI backend, which stores its data in PostgreSQL. The backend calls Plaid for bank
data and an LLM provider (Anthropic or OpenAI) for plan drafts. Clerk, a hosted sign-in
service, issues the session tokens that the backend checks on each request.

## Repository layout

| Path | Contents |
|---|---|
| `backend/` | FastAPI app, worker entry point, tests, and `openapi.json` |
| `backend/evals/` | Evaluation sets and runners for the planner and the replanning check |
| `frontend/` | React app and tests |
| `docs/` | This site |
| `compose.yaml` | PostgreSQL, API, worker, and frontend for local development |
| `.env.example` | Settings for PostgreSQL, Clerk, Plaid, and the LLM, with comments |

## Project links

- [Final presentation](https://docs.google.com/presentation/d/1sQaMF1635XRoz4qmuzOsa5IsOEOqYfVEeLfO0OEVCBc/edit?usp=sharing)
- [Elevator pitch video](https://youtu.be/dfloRoDQzWY)
- [Source code](https://github.com/JuanDelPueblo/agentic-finance-companion)
- [Test runs](https://github.com/JuanDelPueblo/agentic-finance-companion/actions/workflows/ci.yml)

## Team

Edyan A. Cruz Vélez, Julio Camacho, and Ángel A. Martínez Maldonado. Capstone project,
University of Puerto Rico at Mayagüez, Fall 2026. Advisor: Fernando Torre.
