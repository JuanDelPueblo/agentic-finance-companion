import { useCallback, useState } from 'react'

import { requireData, type Api, type Schemas } from '../api/client'
import { categoryName, formatMoney, monthLabel } from './format'
import { RequestStatus } from './ui'
import { useResource } from './useResource'

type Balance = Schemas['AvailableCashSummary'] | Schemas['CreditBalanceOwedSummary']

function BalanceCard({ label, balance }: { label: string; balance: Balance }) {
  return (
    <div className="history-card">
      <h3>{label}</h3>
      {!balance.by_currency.length && <p className="fine-print">No balance data yet.</p>}
      {balance.by_currency.map((row) => (
        <div className="live-balance" key={row.currency_code}>
          <strong>{formatMoney(row.amount, row.currency_code)} <span className="fine-print">{row.currency_code}</span></strong>
          <p className="fine-print">
            {row.included_accounts} accounts included
            {row.missing_balance_accounts > 0 && ` · ${row.missing_balance_accounts} missing balances`}
          </p>
          {row.oldest_sync_at && <p className="fine-print">Oldest sync {new Date(row.oldest_sync_at).toLocaleString()}</p>}
        </div>
      ))}
      {balance.unknown_currency_accounts > 0 && <p className="fine-print">{balance.unknown_currency_accounts} accounts excluded because currency is unavailable.</p>}
    </div>
  )
}

export function Balances({ api, onConnect }: { api: Api; onConnect: () => void }) {
  const load = useCallback(async (signal: AbortSignal) => {
    const [cash, credit] = await Promise.all([
      api.GET('/api/financial-state/available-cash', { signal }),
      api.GET('/api/financial-state/credit-balance-owed', { signal }),
    ])
    return { cash: requireData(cash, 'Could not load cash balances.'), credit: requireData(credit, 'Could not load credit balances.') }
  }, [api])
  const result = useResource(load, 'Could not load balances.')
  const noBank = result.data && !result.data.cash.by_currency.length && !result.data.credit.by_currency.length
  if (noBank) return (
    <section className="live-section editor get-started">
      <h2>Start here: connect your bank</h2>
      <p>Link a bank account to see your balances and spending, and to get a monthly plan. This version uses Plaid’s test bank, so you don’t need a real account.</p>
      <button className="button button-primary" onClick={onConnect}>Connect your bank</button>
    </section>
  )
  return (
    <section className="live-section">
      <div className="list-heading">
        <h2>Balances</h2>
        <button className="button button-secondary button-small" onClick={onConnect}>Connect bank</button>
      </div>
      <RequestStatus {...result} label="Loading balances…" />
      {result.data && <p className="fine-print">Test data from Plaid Sandbox, not real money.</p>}
      {result.data && <div className="live-balance-grid">
        <BalanceCard label="Available cash" balance={result.data.cash} />
        <BalanceCard label="Credit balance owed" balance={result.data.credit} />
      </div>}
    </section>
  )
}

export function MonthlyFinances({ api, history }: { api: Api; history: boolean }) {
  const [today] = useState(() => new Date())
  const currentMonth = today.toISOString().slice(0, 7)
  const [month, setMonth] = useState(() =>
    new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth() - 1, 1)).toISOString().slice(0, 7),
  )
  const selected = history ? month : currentMonth
  const load = useCallback(async (signal: AbortSignal) => {
    const params = { query: { month: `${selected}-01` } }
    const [cashflow, categories] = await Promise.all([
      api.GET('/api/financial-state/net-monthly-cashflow', { params, signal }),
      api.GET('/api/financial-state/category-breakdown', { params, signal }),
    ])
    return {
      cashflow: requireData(cashflow, 'Could not load monthly cash flow.'),
      categories: requireData(categories, 'Could not load spending categories.'),
    }
  }, [api, selected])
  const result = useResource(load, 'Could not load monthly activity.')

  return (
    <section className="live-section">
      <div className="list-heading">
        <h2>{monthLabel(`${selected}-01`)}</h2>
        {history && <label className="live-month">Month
          <input type="month" value={month} max={currentMonth} onChange={(event) => {
            const value = event.target.value
            if (/^\d{4}-\d{2}$/.test(value) && !value.startsWith('0000') && value <= currentMonth) setMonth(value)
          }} />
        </label>}
      </div>
      <RequestStatus {...result} label="Loading monthly activity…" />
      {result.data && <>
        <h3>Monthly cash flow</h3>
        {!result.data.cashflow.by_currency.length && <p className="empty-state">No recorded cash flow for this month.</p>}
        {result.data.cashflow.by_currency.map((row) => (
          <div key={row.currency_code} className="live-section">
            <p className="fine-print">{row.currency_code} · {row.included_transactions} transactions</p>
            <div className="metrics">
              <div><span>Income</span><strong>{formatMoney(row.income, row.currency_code)}</strong></div>
              <div><span>Net spending</span><strong>{formatMoney(row.spending, row.currency_code)}</strong></div>
              <div><span>Net cash flow</span><strong>{formatMoney(row.net_cash_flow, row.currency_code)}</strong></div>
            </div>
          </div>
        ))}
        {result.data.cashflow.unknown_currency_transactions > 0 && <p className="fine-print">{result.data.cashflow.unknown_currency_transactions} transactions excluded because currency is unavailable.</p>}
        <h3 className="history-heading">Spending breakdown</h3>
        {!result.data.categories.by_currency.some((group) => group.categories.length) &&
          <p className="empty-state">No categorized spending for this month.</p>}
        {result.data.categories.by_currency.filter((group) => group.categories.length).map((group) => (
          <div className="history-card live-section" key={group.currency_code}>
            <h4>{group.currency_code}</h4>
            <ul className="balance-list">
              {group.categories.map((category) => (
                <li key={category.category}>
                  <div className="balance-row">
                    <strong>{categoryName(category.category)}</strong>
                    {category.share_percent !== null && <span className="fine-print">{category.share_percent.toFixed(1)}%</span>}
                    <span className="balance-amount">{formatMoney(category.amount, group.currency_code)}</span>
                  </div>
                  {category.share_percent !== null && <div className="progress-track" aria-hidden="true">
                    <span style={{ width: `${Math.max(0, Math.min(100, category.share_percent))}%` }} />
                  </div>}
                </li>
              ))}
            </ul>
          </div>
        ))}
        {result.data.categories.unknown_currency_transactions > 0 && <p className="fine-print">{result.data.categories.unknown_currency_transactions} spending transactions excluded because currency is unavailable.</p>}
      </>}
    </section>
  )
}
