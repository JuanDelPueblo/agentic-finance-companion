import { useCallback, useState, type FormEvent } from 'react'

import { ApiError, errorMessage, requireData, type Api, type Schemas } from '../api/client'
import { categoryName, formatMoney, monthLabel } from './format'
import { RequestStatus } from './ui'
import { useResource } from './useResource'

export function Plan({ api }: { api: Api }) {
  const load = useCallback(async (signal: AbortSignal) => {
    const result = await api.GET('/api/plans/latest', { signal })
    if (result.response.status === 404) return null
    return requireData(result, 'Could not load your latest plan.')
  }, [api])
  const result = useResource(load, 'Could not load your latest plan.')
  const [generated, setGenerated] = useState<Schemas['PlanResponse']>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [historyLoading, setHistoryLoading] = useState(false)
  const plan = generated?.plan ?? result.data

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const note = String(new FormData(event.currentTarget).get('note')).trim()
    setBusy(true)
    setError('')
    setHistoryLoading(false)
    try {
      setGenerated(requireData(await api.POST('/api/plans', { body: { note: note || null } }), 'Could not generate a plan.'))
    } catch (problem) {
      if (problem instanceof ApiError && problem.status === 409) {
        setHistoryLoading(true)
      } else {
        setError(errorMessage(problem, 'Could not generate a plan. Please try again.'))
      }
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      {!generated && <RequestStatus {...result} label="Loading your latest plan…" />}
      {result.data === null && !plan && <p className="empty-state live-section">You don’t have a plan yet.</p>}
      {generated?.updated === false && <p className="empty-state live-section" role="status">{generated.problem} Showing your last plan.</p>}
      {plan && <section className="live-section">
        <h2>{monthLabel(plan.month)}</h2>
        <p className="fine-print">Generated {new Date(plan.created_at).toLocaleDateString()} · USD</p>
        <p className="intro">{plan.summary}</p>
        {plan.reply && <p className="intro">{plan.reply}</p>}
        <div className="metrics">
          <div><span>Funding from income</span><strong>{formatMoney(plan.funding.from_income, 'USD')}</strong></div>
          <div><span>Funding from cash</span><strong>{formatMoney(plan.funding.from_cash, 'USD')}</strong></div>
        </div>
        <h3>Recommended allocations</h3>
        <ul className="balance-list">
          {plan.allocations.map((row, index) => (
            <li key={`${row.category}-${index}`}>
              <div className="balance-row">
                <strong>{categoryName(row.category)}</strong>
                <span className="fine-print">{categoryName(row.kind)}{row.goal && ` · ${row.goal}`}</span>
                <span className="balance-amount">{formatMoney(row.amount, 'USD')}</span>
              </div>
              <p className="fine-print">{row.reason}</p>
            </li>
          ))}
        </ul>
        {plan.cited_figures.length > 0 && <details className="history-card live-section">
          <summary>Figures used in this plan</summary>
          <dl className="live-figures">
            {plan.cited_figures.map((figure, index) => (
              <div key={`${figure.field}-${index}`}><dt>{figureName(figure.field)}</dt><dd>{figure.value}</dd></div>
            ))}
          </dl>
        </details>}
      </section>}
      <form className="editor" onSubmit={generate}>
        <div className="form-grid live-fields">
          <label>What should the plan consider? (optional)<textarea name="note" maxLength={500} rows={3} readOnly={busy} /></label>
        </div>
        {error && <p className="form-error" role="alert">{error}</p>}
        {historyLoading && <p className="empty-state" role="status">Plaid is still syncing your bank history. Give it a minute, then try again.</p>}
        {busy && <p className="fine-print" role="status">Building and checking your plan…</p>}
        <div className="editor-actions"><button className="button button-primary" disabled={busy || result.loading}>{historyLoading ? 'Try generating again' : 'Generate plan'}</button></div>
      </form>
    </>
  )
}

function figureName(field: string) {
  const history = /^history\[(\d+)\]\.(.+)$/.exec(field)
  if (history) {
    const monthsAgo = 3 - Number(history[1])
    return `${categoryName(history[2])} (${monthsAgo} ${monthsAgo === 1 ? 'month' : 'months'} before the plan)`
  }
  return categoryName(field)
}
