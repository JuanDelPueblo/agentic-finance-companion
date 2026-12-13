from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Annotated

from pydantic import BaseModel, Field, NonNegativeInt, PlainSerializer

# Plaid sends amounts as floats, so a stored balance can be 61569.0. Responses always
# show money as a string with exactly two decimals, such as "61569.00".
Money = Annotated[
    Decimal,
    PlainSerializer(
        lambda amount: str(amount.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)),
        return_type=str,
    ),
]


class AvailableCashForCurrency(BaseModel):
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")  # USD, CAD, etc
    amount: Money | None
    included_accounts: NonNegativeInt
    missing_balance_accounts: NonNegativeInt
    oldest_sync_at: datetime | None


class AvailableCashSummary(BaseModel):
    by_currency: list[AvailableCashForCurrency]
    unknown_currency_accounts: NonNegativeInt


class CreditBalanceOwedForCurrency(BaseModel):
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")
    amount: Money | None
    included_accounts: NonNegativeInt
    missing_balance_accounts: NonNegativeInt
    oldest_sync_at: datetime | None


class CreditBalanceOwedSummary(BaseModel):
    by_currency: list[CreditBalanceOwedForCurrency]
    unknown_currency_accounts: NonNegativeInt


class MonthlyAmountForCurrency(BaseModel):
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")
    amount: Money
    included_transactions: NonNegativeInt


class MonthlyAmountSummary(BaseModel):
    month: date  # First day of requested month
    by_currency: list[MonthlyAmountForCurrency]
    unknown_currency_transactions: NonNegativeInt


class MonthlyNetCashFlowForCurrency(BaseModel):
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")
    income: Money
    spending: Money
    net_cash_flow: Money
    included_transactions: NonNegativeInt


class MonthlyNetCashFlowSummary(BaseModel):
    month: date  # First day of requested month
    by_currency: list[MonthlyNetCashFlowForCurrency]
    unknown_currency_transactions: NonNegativeInt


class SpendingCategory(BaseModel):
    category: str
    amount: Money
    included_transactions: NonNegativeInt
    share_percent: float | None


class CategoryBreakdownForCurrency(BaseModel):
    currency_code: str = Field(pattern=r"^[A-Z]{3}$")
    categories: list[SpendingCategory]


class CategoryBreakdownSummary(BaseModel):
    month: date  # First day of requested month
    by_currency: list[CategoryBreakdownForCurrency]
    unknown_currency_transactions: NonNegativeInt
