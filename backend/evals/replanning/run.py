"""Apply the events in events.json and count which ones flag the plan (indicator 3.2).

From backend: python -m evals.replanning.run --database-url postgresql+psycopg://.../x_test

Each event gets a synthetic user with its profile's bank history and plan. The runner reads
the bank data, applies the event as a sync or the goals API would, and calls the production
check. No LLM is called. Everything is rolled back, and the database name must end in
"_test".
"""

import argparse
import asyncio
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from itertools import count
from pathlib import Path
from typing import Any

from sqlalchemy import delete, make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.models import Account, FinancialState, Goal, PlaidItem, Plan, Transaction, User
from app.planning.replan import context_before_event, flag_if_material

EVENTS = Path(__file__).with_name("events.json")
_refs = count(1)


def month_offset(today: date, months: int) -> date:
    index = today.year * 12 + today.month - 1 + months
    return date(index // 12, index % 12 + 1, 1)


async def run_event(session: AsyncSession, profile: dict, event: dict, today: date) -> str | None:
    ref = next(_refs)
    user = User(email=f"replan-{ref}@example.com", auth_subject=f"replan_{ref}")
    session.add(user)
    await session.flush()
    item = PlaidItem(
        user_id=user.user_id,
        plaid_item_ref=f"replan-{ref}",
        access_token_encrypted="",
        connection_status="healthy",
        history_status="HISTORICAL_UPDATE_COMPLETE",
    )
    session.add(item)
    await session.flush()
    account = Account(
        item_id=item.item_id,
        plaid_account_ref=f"replan-{ref}",
        name="Checking",
        account_type="depository",
        available_balance=Decimal(profile["cash"]),
        currency_code="USD",
    )
    session.add(account)
    await session.flush()

    def transaction(amount: str, posted: date, category: str) -> Transaction:
        return Transaction(
            account_id=account.account_id,
            plaid_transaction_ref=f"replan-{next(_refs)}",
            amount=Decimal(amount),
            posted_date=posted,
            category=category,
            sync_state="posted",
        )

    history = [month_offset(today, months).replace(day=5) for months in (-3, -2, -1)]
    session.add_all(transaction(amount, history[i], "INCOME") for amount, i in profile["income"])
    for month in history:
        session.add_all(transaction(amount, month, c) for c, amount in profile["monthly"])
    for goal in profile["goals"]:
        session.add(goal_row(user.user_id, goal, today))
    plan = profile["plan"]
    state = FinancialState(
        user_id=user.user_id, input_hash="", engine_version="", state_snapshot={}
    )
    session.add(state)
    await session.flush()
    session.add(
        Plan(
            user_id=user.user_id,
            state_id=state.state_id,
            trigger_reason="requested",
            model_name="fixed",
            status="presented",
            plan_body={
                "month": today.replace(day=1).isoformat(),
                "funding": {"from_income": plan["from_income"], "from_cash": plan["from_cash"]},
                "allocations": [
                    {
                        "category": c,
                        "kind": "savings" if c == "SAVINGS" else "flexible",
                        "amount": a,
                        "reason": "",
                        "goal": None,
                    }
                    for c, a in plan["allocations"]
                ],
                "summary": "",
                "reply": "",
                "cited_figures": [],
            },
        )
    )
    await session.flush()

    before = await context_before_event(session, user.user_id, today)
    assert before is not None
    for amount, category in event.get("transactions", []):
        session.add(transaction(amount, today, category))
        account.available_balance -= Decimal(amount)
    if goal := event.get("add_goal"):
        session.add(goal_row(user.user_id, goal, today))
    if name := event.get("remove_goal"):
        await session.execute(delete(Goal).where(Goal.user_id == user.user_id, Goal.name == name))
    await session.flush()
    return await flag_if_material(session, user.user_id, before, today)


def goal_row(user_id: Any, goal: dict, today: date) -> Goal:
    return Goal(
        user_id=user_id,
        name=goal["name"],
        target_amount=Decimal(goal["target_amount"]),
        target_date=month_offset(today, goal["months"]),
        status="active",
    )


async def run(database_url: str, data: dict) -> dict:
    today = datetime.now(UTC).date()
    engine = create_async_engine(database_url, poolclass=NullPool)
    rows = []
    async with engine.connect() as connection:
        transaction = await connection.begin()
        async with AsyncSession(bind=connection, expire_on_commit=False) as session:
            for event in data["events"]:
                profile = data["profiles"][event["profile"]]
                reason = await run_event(session, profile, event, today)
                rows.append({"id": event["id"], "set": event["set"], "label": event["label"],
                             "flagged": reason is not None, "reason": reason})  # fmt: skip
        await transaction.rollback()
    await engine.dispose()
    metrics = {}
    for name in ("development", "heldout"):
        metrics[name] = {}
        for label in ("material", "immaterial"):
            selected = [r for r in rows if r["set"] == name and r["label"] == label]
            flagged = sum(r["flagged"] for r in selected)
            metrics[name][label] = f"{flagged} of {len(selected)}"
    return {"run_on": today.isoformat(), "metrics": metrics, "events": rows}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database-url", required=True)
    parser.add_argument("--output", type=Path, default=Path("local/replanning.json"))
    args = parser.parse_args()
    if not (make_url(args.database_url).database or "").endswith("_test"):
        parser.error("--database-url must name a database ending in _test")
    report = asyncio.run(run(args.database_url, json.loads(EVENTS.read_text())))
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rows = ",\n".join("  " + json.dumps(row) for row in report.pop("events"))
    head = json.dumps(report)[:-1]
    args.output.write_text(f'{head}, "events": [\n{rows}\n]}}\n')
    print(json.dumps(report["metrics"], indent=1))


if __name__ == "__main__":
    main()
