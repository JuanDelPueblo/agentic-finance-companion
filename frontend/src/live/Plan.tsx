import { useCallback, useState, type FormEvent } from 'react'

import { ApiError, errorMessage, requireData, type Api, type Schemas } from '../api/client'
import { toCents } from '../demo'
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
  // Why the server can't make a plan yet (409), e.g. no bank or history still loading.
  const [blocked, setBlocked] = useState('')
  // The note sent with the last request. The answers must be sent with the same note.
  const [askedNote, setAskedNote] = useState<string | null>(null)
  const [answerError, setAnswerError] = useState('')
  const plan = generated?.plan ?? result.data
  const questions = generated?.clarification

  async function requestPlan(note: string | null) {
    setBusy(true)
    setError('')
    setBlocked('')
    try {
      setGenerated(requireData(await api.POST('/api/plans', { body: { note } }), 'Could not generate a plan.'))
    } catch (problem) {
      if (problem instanceof ApiError && problem.status === 409) {
        setBlocked(problem.message)
      } else {
        setError(errorMessage(problem, 'Could not generate a plan. Please try again.'))
      }
    } finally {
      setBusy(false)
    }
  }

  async function generate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const note = String(new FormData(event.currentTarget).get('note')).trim() || null
    setAskedNote(note)
    setAnswerError('')
    await requestPlan(note)
  }

  async function answer(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !questions) return
    const form = new FormData(event.currentTarget)
    const answers: Schemas['ConfirmedAnswers'] = {
      remaining_income: null, remaining_essential_bills: null, available_cash: null,
    }
    for (const { field } of questions.questions) {
      const cents = toCents(String(form.get(field) ?? '').replace(/[$,\s]/g, ''))
      if (cents === null) {
        setAnswerError('Enter each amount in dollars, such as 600 or 600.00. Enter 0 if none.')
        return
      }
      answers[field] = (cents / 100).toFixed(2)
    }
    setAnswerError('')
    setBusy(true)
    try {
      requireData(await api.POST('/api/plans/clarifications', {
        body: { as_of_date: questions.as_of_date, context_hash: questions.context_hash, note: askedNote, answers },
      }), 'Could not save your answers.')
    } catch (problem) {
      // 409 means the questions expired or the bank data changed: ask for new ones.
      setAnswerError(errorMessage(problem, 'Could not save your answers. Please try again.'))
      setBusy(false)
      return
    }
    await requestPlan(askedNote)
  }

  return (
    <>
      {!generated && <RequestStatus {...result} label="Loading your latest plan…" />}
      {result.data === null && !plan && <p className="empty-state live-section">You don’t have a plan yet.</p>}
      {generated?.updated === false && !questions && <p className="empty-state live-section" role="status">{generated.problem}{plan && ' Showing your last plan.'}</p>}
      {plan?.pending_update && !generated && <p className="empty-state live-section" role="status">Your finances changed since this plan. {plan.pending_update} Generate a new plan to update it.</p>}
      {questions && <form className="editor live-section" onSubmit={answer} key={questions.context_hash}>
        <h2>Before we make your plan</h2>
        <p className="fine-print">Your bank data doesn’t show everything the plan needs. Answer in US dollars, and enter 0 if none.</p>
        <div className="form-grid live-fields">
          {questions.questions.map((question) => (
            <label key={question.field}>{question.question}
              <input name={question.field} inputMode="decimal" autoComplete="off" required readOnly={busy} />
            </label>
          ))}
        </div>
        {answerError && <p className="form-error" role="alert">{answerError}</p>}
        <div className="editor-actions"><button className="button button-primary" disabled={busy}>Submit answers</button></div>
      </form>}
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
        {blocked && <p className="empty-state" role="status">{blocked}</p>}
        {busy && <p className="fine-print" role="status">Building and checking your plan…</p>}
        <div className="editor-actions"><button className="button button-primary" disabled={busy || result.loading}>{blocked ? 'Try generating again' : 'Generate plan'}</button></div>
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
