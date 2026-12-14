# Setup

This guide runs the whole app on your computer: the database, the API, and the web app.
Part 1 starts the app with its demo. Part 2 adds sign-in, a Plaid Sandbox bank, and plan
generation.

## Prerequisites

- [Docker](https://docs.docker.com/get-docker/) with Compose, or
  [Podman](https://podman.io/docs/installation) with `podman compose`. The commands below
  use `docker`. With Podman, replace `docker` with `podman`.
- [Git](https://git-scm.com/downloads), to download the code.
- For Part 2 only:
    - free accounts at [Clerk](https://clerk.com) for sign-in and
      [Plaid](https://dashboard.plaid.com/signup) for bank data;
    - an API key from [Anthropic](https://platform.claude.com) or
      [OpenAI](https://platform.openai.com) for plan drafts, which are billed by usage;
    - a public HTTPS address that forwards to your computer, such as an HTTPS tunnel you
      control. Plaid sends its updates there.

## Part 1: Run the app and its demo

1. Download the code and open its folder.

    ```sh
    git clone https://github.com/JuanDelPueblo/agentic-finance-companion.git
    cd agentic-finance-companion
    ```

2. Start the four services: the database (`db`), the API (`backend`), the background
   worker (`worker`), and the web app (`frontend`). The worker is a placeholder that waits
   for future background jobs.

    ```sh
    docker compose up --build -d
    ```

3. Check that all four services are running.

    ```sh
    docker compose ps
    ```

    The list shows `db`, `backend`, `worker`, and `frontend`, each with a status of `Up`
    or `running`.

4. Create the database tables.

    ```sh
    docker compose exec backend uv run alembic upgrade head
    ```

    You'll see lines that start with `INFO  [alembic.runtime.migration] Running upgrade`.

5. Check that the API can reach the database.

    ```sh
    curl http://localhost:8000/api/health
    ```

    You'll see `{"status":"ok","database":{"connected":true}}`.

6. Open <http://localhost:5173> in a browser. The footer reads
   **Backend: ok. Database: connected.** Choose **Try the demo** to walk through the app
   with synthetic data. The demo needs no account and no settings.

The API reference is at <http://localhost:8000/docs>. To stop the app, run
`docker compose down`. Your data stays in a Docker volume until you run
`docker compose down -v`.

## Part 2: Sign in, link a Sandbox bank, and make a plan

The settings in this part go in a file named `.env` in the repository root. Compose
reads it when the services start. The `.env` file holds secrets, so never commit it.

1. Create the settings file from the example.

    ```sh
    cp .env.example .env
    ```

2. Set up sign-in. In the [Clerk dashboard](https://dashboard.clerk.com), create an
   application, then copy three values into `.env`:

    - `VITE_CLERK_PUBLISHABLE_KEY`: the publishable key, which starts with `pk_test_`.
    - `CLERK_JWT_KEY`: the JWT public key from the API keys page. Paste it as one line,
      with each line break written as `\n`.
    - `CLERK_ISSUER`: the Frontend API URL, such as `https://your-app.clerk.accounts.dev`.

    Leave `CLERK_AUTHORIZED_PARTIES='["http://localhost:5173"]'` as it is. It lists the web
    addresses that may send session tokens to the API.

3. Set up Plaid. In the [Plaid dashboard](https://dashboard.plaid.com/developers/keys),
   copy your client ID into `PLAID_CLIENT_ID` and your Sandbox secret into
   `PLAID_SANDBOX_SECRET`.

4. Set `PLAID_WEBHOOK_URL` to your public HTTPS address followed by
   `/api/plaid/webhook`. Plaid calls this address to report new transactions and to say
   when a bank's full transaction history is ready. The planner waits for the full
   history, so plan generation needs this setting.

5. Create the key that encrypts Plaid access tokens in the database.

    ```sh
    docker compose exec backend uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
    ```

    The command prints a 44-character key that ends in `=`. Put it in
    `TOKEN_ENCRYPTION_KEY`.

6. Set up plan drafts. Put an Anthropic API key in `ANTHROPIC_API_KEY`. To use OpenAI
   instead, set `LLM_PROVIDER=openai` and put the key in `OPENAI_API_KEY`.

7. Restart the services so they read the new settings.

    ```sh
    docker compose up -d --force-recreate
    ```

8. Open <http://localhost:5173> and choose **Signup**. Create an account in the Clerk
   window. You'll land on **Home** with the prompt **Start here: connect your bank**.

9. Choose **Connect your bank**, then **Connect with Plaid**. In Plaid Link, choose
   **First Platypus Bank** and enter the username `user_good` and the password
   `pass_good`. You'll see **Bank linked.** with the bank's name.

10. Choose **View balances**. **Home** shows the Sandbox balances, marked
    **Test data from Plaid Sandbox, not real money.**

11. Open **Plan** and choose **Generate plan**. If the planner needs more information,
    the screen shows **Before we make your plan** with up to three questions about this
    month. Answer them and choose **Submit answers**. The plan appears after
    **Building and checking your plan…**.

To link a Sandbox bank from the command line instead of the browser, run
`uv run python scripts/plaid_sandbox_link.py` from `backend/` after step 7. The script
uses its own local test user.

## Run on the host instead of in containers

This setup runs the API and the web app directly on your computer, which restarts them
faster after a change. It needs [uv](https://docs.astral.sh/uv/) and Node.js 24.

1. Start only the database.

    ```sh
    docker compose up -d db
    ```

2. In one terminal, install the backend's packages, create the tables, and start the API.

    ```sh
    cd backend
    uv sync --locked
    uv run alembic upgrade head
    uv run uvicorn app.main:app --reload
    ```

    You'll see `Uvicorn running on http://127.0.0.1:8000`.

3. In a second terminal, start the web app from the repository root.

    ```sh
    cd frontend
    npm ci
    npm run dev
    ```

    You'll see `Local:   http://localhost:5173/`.

On the host, the API reads `DATABASE_URL` from `.env`. If you changed the database
password or port, update `DATABASE_URL` to match. The web app reads
`VITE_CLERK_PUBLISHABLE_KEY` from `frontend/.env.local`, not from the root `.env`.

## Troubleshooting

**The footer reads "Cannot reach the backend. Check that it is running."**
The API container isn't running or is still starting. Run `docker compose logs backend`
and look for the last error. If the error is about a missing package, rebuild with
`docker compose up --build -d`.

**The footer reads "Database: not connected."**
The API can't reach PostgreSQL. Run `docker compose ps` and check that `db` is running.
If you changed `POSTGRES_PASSWORD` after the first start, the database volume still has
the old password. Run `docker compose down -v` to delete the volume, then start again
from Part 1, step 2.

**Signing in works, but every page shows an error.**
The API rejected the session token. Check that `CLERK_JWT_KEY` and `CLERK_ISSUER` come
from the same Clerk application as `VITE_CLERK_PUBLISHABLE_KEY`, and that
`CLERK_AUTHORIZED_PARTIES` contains the exact address in your browser's address bar.

**Generate plan shows "Your bank history is still loading. Try again in a minute."**
Plaid sends the first 30 days of transactions right away and the full history within
minutes. The app learns that the history is complete only through the webhook. Check that
`PLAID_WEBHOOK_URL` reaches your computer, then try again.

**Generate plan shows "The assistant is unavailable right now."**
The API couldn't reach the LLM provider. Check that the API key for the provider named in
`LLM_PROVIDER` is set, then restart with `docker compose up -d --force-recreate`.

## Next steps

- To change the code, run the tests, or regenerate the API contract, read the
  [development guide](development.md).
- To use the hosted app instead, open <https://agf.uncoil.ing>.
