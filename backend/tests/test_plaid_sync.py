from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.financial_state.engine import get_monthly_spending
from app.models import Account, PlaidItem, Transaction
from app.plaid import sync
from app.plaid.client import PlaidError
from app.plaid.router import PlaidWebhook, receive_webhook
from tests.test_financial_state import add_account, add_item, add_user

pytestmark = pytest.mark.anyio


def plaid_transaction(account: Account, transaction_id: str, **fields: Any) -> dict[str, Any]:
    """A transaction as it appears in a /transactions/sync page, after to_dict()."""
    return {
        "transaction_id": transaction_id,
        "account_id": account.plaid_account_ref,
        "amount": 50.0,
        "date": date(2026, 11, 3),
        "name": "Campus Store",
        "merchant_name": "Campus Store",
        "pending": False,
        "personal_finance_category": {
            "primary": "GENERAL_MERCHANDISE",
            "detailed": "GENERAL_MERCHANDISE_BOOKSTORES_AND_NEWSSTANDS",
        },
        "transaction_code": "purchase",
        **fields,
    }


@pytest.fixture
def plaid_pages(monkeypatch) -> list[dict[str, Any]]:
    """Replaces the Plaid API; each sync call returns the next queued page."""
    pages: list[dict[str, Any]] = []

    async def fake_call(_method, _request):
        return SimpleNamespace(to_dict=lambda: pages.pop(0))

    monkeypatch.setattr(sync, "call", fake_call)
    monkeypatch.setattr(sync, "get_plaid", lambda: SimpleNamespace(transactions_sync=None))
    return pages


def page(added: list[dict[str, Any]]) -> dict[str, Any]:
    return {"added": added, "modified": [], "removed": [], "next_cursor": "c1", "has_more": False}


async def synced_transactions(session: AsyncSession, item: PlaidItem) -> list[Transaction]:
    await sync._sync_transactions(session, item, access_token="access-sandbox-test")
    await session.flush()
    rows = await session.scalars(
        select(Transaction).join(Account).where(Account.item_id == item.item_id)
    )
    return list(rows)


async def test_sync_stores_the_transaction_code_and_both_categories(
    session: AsyncSession, plaid_pages: list
) -> None:
    item = await add_item(session, await add_user(session), history_status="NOT_READY")
    account = await add_account(session, item, "0.00")
    first_page = page([plaid_transaction(account, "t1")])
    plaid_pages.append(first_page | {"transactions_update_status": "INITIAL_UPDATE_COMPLETE"})

    [row] = await synced_transactions(session, item)

    assert item.history_status == "INITIAL_UPDATE_COMPLETE"
    assert row.transaction_code == "purchase"
    assert row.category == "GENERAL_MERCHANDISE"
    assert row.category_detailed == "GENERAL_MERCHANDISE_BOOKSTORES_AND_NEWSSTANDS"


async def test_a_synced_refund_lowers_monthly_spending(
    session: AsyncSession, plaid_pages: list
) -> None:
    user = await add_user(session)
    item = await add_item(session, user)
    account = await add_account(session, item, "0.00")
    plaid_pages.append(
        page(
            added=[
                plaid_transaction(account, "purchase", amount=50.0),
                plaid_transaction(account, "refund", amount=-20.0, transaction_code="refund"),
            ]
        )
    )
    await synced_transactions(session, item)

    summary = await get_monthly_spending(session, user.user_id, date(2026, 11, 1))

    [usd] = summary.by_currency
    assert usd.amount == Decimal("30.00")
    assert usd.included_transactions == 2


async def test_sync_applies_posted_pending_modified_and_removed_transactions(
    session: AsyncSession, plaid_pages: list
) -> None:
    item = await add_item(session, await add_user(session))
    account = await add_account(session, item, "0.00")
    plaid_pages.append(
        page(
            [
                plaid_transaction(account, "pending", amount=12.5, pending=True),
                plaid_transaction(account, "changed", amount=40.0),
                plaid_transaction(account, "reversed"),
            ]
        )
    )
    await synced_transactions(session, item)
    # Plaid reports a pending transaction that posted as its removed pending id plus an
    # added posted transaction that points back to it.
    plaid_pages.append(
        {
            "added": [
                plaid_transaction(account, "posted", amount=12.5, pending_transaction_id="pending")
            ],
            "modified": [plaid_transaction(account, "changed", amount=42.0)],
            "removed": [{"transaction_id": "pending"}, {"transaction_id": "reversed"}],
            "next_cursor": "c2",
            "has_more": False,
        }
    )

    rows = await synced_transactions(session, item)

    assert {(row.plaid_transaction_ref, row.amount, row.sync_state) for row in rows} == {
        ("posted", Decimal("12.5"), "posted"),
        ("changed", Decimal("42.0"), "posted"),
    }


@pytest.mark.parametrize(
    ("error_code", "status"),
    [("ITEM_LOGIN_REQUIRED", "login_required"), ("ITEM_NOT_FOUND", "disconnected")],
)
async def test_a_failed_sync_flags_the_item_for_reconnection(
    session: AsyncSession, monkeypatch, error_code: str, status: str
) -> None:
    item = await add_item(session, await add_user(session))
    await session.commit()  # sync_item rolls back to here on failure

    async def failing_call(_method, _request):
        raise PlaidError("ITEM_ERROR", error_code, "Plaid failed")

    monkeypatch.setattr(sync, "call", failing_call)
    monkeypatch.setattr(sync, "decrypt_token", lambda token: token)
    monkeypatch.setattr(sync, "get_plaid", lambda: SimpleNamespace(accounts_get=None))

    with pytest.raises(PlaidError):
        await sync.sync_item(session, item)

    await session.refresh(item)
    assert item.connection_status == status


@pytest.mark.parametrize(
    ("webhook_code", "error_code", "status"),
    [
        ("PENDING_EXPIRATION", None, "login_required"),
        ("PENDING_DISCONNECT", None, "login_required"),
        ("USER_ACCOUNT_REVOKED", None, "login_required"),
        ("ERROR", "ITEM_LOGIN_REQUIRED", "login_required"),
        ("USER_PERMISSION_REVOKED", None, "disconnected"),
        ("NEW_ACCOUNTS_AVAILABLE", None, "healthy"),
    ],
)
async def test_an_item_webhook_sets_the_connection_status(
    session: AsyncSession, webhook_code: str, error_code: str | None, status: str
) -> None:
    item = await add_item(session, await add_user(session))
    webhook = PlaidWebhook(
        webhook_type="ITEM",
        webhook_code=webhook_code,
        item_id=item.plaid_item_ref,
        error={"error_code": error_code} if error_code else None,
    )

    await receive_webhook(webhook, session)

    assert item.connection_status == status


async def test_login_repaired_webhook_clears_the_reconnection_flag(session: AsyncSession) -> None:
    item = await add_item(session, await add_user(session))
    item.connection_status = "login_required"
    webhook = PlaidWebhook(
        webhook_type="ITEM", webhook_code="LOGIN_REPAIRED", item_id=item.plaid_item_ref
    )

    await receive_webhook(webhook, session)

    assert item.connection_status == "healthy"
