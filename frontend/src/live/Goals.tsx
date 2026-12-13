import { useCallback, useState, type FormEvent } from 'react'

import { errorMessage, requireData, type Api } from '../api/client'
import { categoryName, formatMoney } from './format'
import { RequestStatus } from './ui'
import { useResource } from './useResource'

export function Goals({ api }: { api: Api }) {
  const load = useCallback(async (signal: AbortSignal) =>
    requireData(await api.GET('/api/goals', { signal }), 'Could not load goals.'), [api])
  const result = useResource(load, 'Could not load goals.')
  const [confirming, setConfirming] = useState<string>()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')

  async function createGoal(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const form = event.currentTarget
    const fields = new FormData(form)
    const name = String(fields.get('name')).trim()
    if (!name) {
      setError('Enter a goal name.')
      return
    }
    setBusy(true)
    setError('')
    try {
      requireData(await api.POST('/api/goals', {
        body: { name, target_amount: String(fields.get('amount')), target_date: String(fields.get('date')) || null },
      }), 'Could not create the goal.')
      form.reset()
      setConfirming(undefined)
      result.reload()
    } catch (problem) {
      setError(errorMessage(problem, 'Could not create the goal.'))
    } finally {
      setBusy(false)
    }
  }

  async function removeGoal(goalId: string) {
    if (busy) return
    setBusy(true)
    setError('')
    try {
      requireData(await api.DELETE('/api/goals/{goal_id}', { params: { path: { goal_id: goalId } } }), 'Could not delete the goal.')
      setConfirming(undefined)
      result.reload()
    } catch (problem) {
      setError(errorMessage(problem, 'Could not delete the goal.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <form className="editor" onSubmit={createGoal}>
        <h2>Add a goal</h2>
        <div className="form-grid">
          <label>Goal name<input name="name" required maxLength={120} readOnly={busy} /></label>
          <label>Target amount (USD)<input name="amount" type="number" inputMode="decimal" min="0.01" max="9999999999.99" step="0.01" required readOnly={busy} /></label>
          <label>Target date (optional)<input name="date" type="date" readOnly={busy} /></label>
        </div>
        <div className="editor-actions"><button className="button button-primary" disabled={busy}>Add goal</button></div>
      </form>
      {error && <p className="form-error" role="alert">{error}</p>}
      <h2 className="history-heading">Your goals</h2>
      <RequestStatus {...result} label="Loading goals…" />
      {result.data?.length === 0 && <p className="empty-state">You haven’t added any goals yet.</p>}
      <ul className="entry-list history-list">
        {result.data?.map((goal) => (
          <li className="history-card" key={goal.goal_id}>
            <div className="balance-row">
              <strong>{goal.name}</strong>
              <span className="balance-amount">Target {formatMoney(goal.target_amount, 'USD')}</span>
            </div>
            <p className="fine-print">{categoryName(goal.status)}{goal.target_date && ` · Due ${new Date(goal.target_date + 'T00:00:00').toLocaleDateString()}`}</p>
            <div className="editor-actions">
              {confirming === goal.goal_id ? <>
                <span>Delete this goal?</span>
                <button className="text-button" onClick={() => setConfirming(undefined)} disabled={busy}>Cancel</button>
                <button className="button button-secondary button-small" onClick={() => void removeGoal(goal.goal_id)} disabled={busy}>Confirm delete</button>
              </> : <button className="text-button" aria-label={`Delete ${goal.name}`} onClick={() => setConfirming(goal.goal_id)} disabled={busy}>Delete</button>}
            </div>
          </li>
        ))}
      </ul>
    </>
  )
}
