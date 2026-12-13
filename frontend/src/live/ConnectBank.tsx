import { useEffect, useRef, useState } from 'react'

import { errorMessage, requireData, type Api, type Schemas } from '../api/client'
import { loadPlaid, type PlaidHandler } from './plaid'

export function ConnectBank({ api, onBack, onHome, onPlan }: {
  api: Api
  onBack: () => void
  onHome: () => void
  onPlan: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [linked, setLinked] = useState<Schemas['LinkedItem']>()
  const handler = useRef<PlaidHandler | null>(null)
  const active = useRef<AbortController | null>(null)

  useEffect(() => () => {
    active.current?.abort()
    handler.current?.destroy()
  }, [])

  async function connect() {
    if (busy) return
    const controller = new AbortController()
    active.current = controller
    setBusy(true)
    setError('')
    setLinked(undefined)
    const releaseHandler = () => {
      const instance = handler.current
      handler.current = null
      instance?.destroy()
    }
    try {
      const plaid = await loadPlaid()
      if (controller.signal.aborted) return
      const token = requireData(await api.POST('/api/plaid/link-token', { body: {}, signal: controller.signal }), 'Could not start bank linking.')
      if (controller.signal.aborted) return
      handler.current = plaid.create({
        token: token.link_token,
        async onSuccess(publicToken, metadata) {
          releaseHandler()
          try {
            const item = requireData(await api.POST('/api/plaid/exchange', {
              body: { public_token: publicToken, institution_name: metadata.institution?.name ?? null },
              signal: controller.signal,
            }), 'Could not finish linking the bank.')
            if (!controller.signal.aborted) setLinked(item)
          } catch (problem) {
            if (!controller.signal.aborted) setError(errorMessage(problem, 'Could not finish linking the bank.'))
          } finally {
            if (!controller.signal.aborted) setBusy(false)
          }
        },
        onExit(problem) {
          releaseHandler()
          if (controller.signal.aborted) return
          if (problem) setError(problem.display_message || 'Plaid could not complete the connection. Please try again.')
          setBusy(false)
        },
      })
      handler.current.open()
    } catch (problem) {
      releaseHandler()
      if (controller.signal.aborted) return
      setError(errorMessage(problem, 'Could not open Plaid Link. Please try again.'))
      setBusy(false)
    }
  }

  return (
    <>
      <p className="intro">Link a test bank through Plaid Sandbox to see sample balances and spending.</p>
      {!linked && <div className="editor">
        <h2>Sandbox sign-in</h2>
        <p className="fine-print">Choose First Platypus Bank in Plaid Link. Enter <code>user_good</code> as the username and <code>pass_good</code> as the password.</p>
      </div>}
      <div className="bank-card">
        <div>
          <h2>{linked?.institution_name ?? (linked ? 'Bank account' : 'Bank connection')}</h2>
          {linked && <p role="status">Bank linked. Plan generation is available once Plaid finishes syncing transaction history.</p>}
        </div>
        {!linked && <button className="button button-primary" disabled={busy} onClick={() => void connect()}>{busy ? 'Connecting…' : 'Connect with Plaid'}</button>}
      </div>
      {error && <p className="form-error" role="alert">{error}</p>}
      <div className="step-actions">
        <button className="button button-secondary" onClick={onBack}>Back</button>
        {linked && <div className="step-next">
          <button className="button button-secondary" onClick={onHome}>View balances</button>
          <button className="button button-primary" onClick={onPlan}>Open financial plan</button>
        </div>}
      </div>
    </>
  )
}
