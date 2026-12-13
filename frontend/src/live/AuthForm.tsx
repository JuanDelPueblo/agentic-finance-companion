import { useEffect, useRef, useState, type FormEvent } from 'react'

import { api, errorMessage, requireData } from '../api/client'

export type AuthMode = 'Login' | 'Signup'

export function AuthForm({ mode, onBack, onSwitch, onLogin }: {
  mode: AuthMode
  onBack: () => void
  onSwitch: () => void
  onLogin: (token: string) => void
}) {
  const signup = mode === 'Signup'
  const heading = useRef<HTMLHeadingElement>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [registered, setRegistered] = useState(false)

  useEffect(() => heading.current?.focus(), [])

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    const fields = new FormData(event.currentTarget)
    const email = String(fields.get('email')).trim()
    const password = String(fields.get('password'))
    setBusy(true)
    setError('')
    try {
      if (signup && !registered) {
        requireData(await api.POST('/api/auth/register', {
          body: { email, password, display_name: String(fields.get('name')).trim() || null },
        }), 'Could not create your account.')
        setRegistered(true)
      }
      const token = requireData(await api.POST('/api/auth/login', {
        body: { username: email, password, scope: '' },
        bodySerializer: (body) => new URLSearchParams({ username: body.username, password: body.password }),
        headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
      }), 'Could not sign in.')
      onLogin(token.access_token)
    } catch (problem) {
      setError(errorMessage(problem, 'Could not reach the API. Please try again.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="screen">
      <h1 ref={heading} tabIndex={-1}>{signup && !registered ? 'Create an account' : 'Log in'}</h1>
      <form onSubmit={submit}>
        <div className="form-grid live-fields">
          <label>Email<input name="email" type="email" autoComplete="email" required readOnly={busy || registered} /></label>
          <label>Password<input name="password" type="password" autoComplete={signup && !registered ? 'new-password' : 'current-password'} required minLength={signup && !registered ? 8 : undefined} readOnly={busy} /></label>
          {signup && !registered && <label>Display name (optional)<input name="name" autoComplete="name" maxLength={120} readOnly={busy} /></label>}
        </div>
        {registered && <p role="status">Account created. Sign in to continue.</p>}
        {error && <p className="form-error" role="alert">{error}</p>}
        <div className="step-actions">
          <button type="button" className="button button-secondary" onClick={onBack} disabled={busy}>Back</button>
          <div className="step-next">
            <button type="button" className="text-button" onClick={onSwitch} disabled={busy}>{signup ? 'Use an existing account' : 'Create an account'}</button>
            <button className="button button-primary" disabled={busy}>{busy ? 'Please wait…' : signup && !registered ? 'Sign up' : 'Log in'}</button>
          </div>
        </div>
      </form>
    </section>
  )
}
