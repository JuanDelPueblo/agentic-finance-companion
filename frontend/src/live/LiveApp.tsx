import { useCallback, useEffect, useMemo, useRef, useState } from 'react'

import { createApi, requireData } from '../api/client'
import { ConnectBank } from './ConnectBank'
import { Balances, MonthlyFinances } from './Finances'
import { Goals } from './Goals'
import { Plan } from './Plan'
import { RequestStatus } from './ui'
import { useResource } from './useResource'

const destinations = ['Home', 'History', 'Goals', 'Plan', 'Profile'] as const
type Destination = (typeof destinations)[number]
type Screen = Destination | 'Connect bank account'

export function LiveApp({ token, onSignOut }: { token: string; onSignOut: (expired?: boolean) => void }) {
  const api = useMemo(() => createApi(token, () => onSignOut(true)), [token, onSignOut])
  const load = useCallback(async (signal: AbortSignal) =>
    requireData(await api.GET('/api/auth/me', { signal }), 'Could not verify your session.'), [api])
  const session = useResource(load, 'Could not reach the API to verify your session.')
  const [screen, setScreen] = useState<Screen>('Home')
  const [bankOrigin, setBankOrigin] = useState<Destination>('Home')
  const heading = useRef<HTMLHeadingElement>(null)
  const user = session.data

  useEffect(() => heading.current?.focus(), [screen, user])

  function openBank(origin: Destination) {
    setBankOrigin(origin)
    setScreen('Connect bank account')
  }

  if (!user) return (
    <main className="main">
      <section className="screen">
        <h1 ref={heading} tabIndex={-1}>Your account</h1>
        <RequestStatus {...session} label="Checking your session…" />
        <div className="step-actions end"><button className="button button-secondary" onClick={() => onSignOut()}>Log out</button></div>
      </section>
    </main>
  )

  return (
    <main className="main live-main">
      <nav className="app-nav live-nav" aria-label="Main navigation">
        {destinations.map((page) => (
          <button key={page} aria-current={screen === page ? 'page' : undefined} onClick={() => setScreen(page)}>{page}</button>
        ))}
      </nav>
      <section className="screen" key={screen}>
        <h1 ref={heading} tabIndex={-1}>{screen === 'Plan' ? 'Financial plan' : screen}</h1>
        {screen === 'Home' && <>
          <p className="intro">Welcome, {user.display_name || user.email}.</p>
          <Balances api={api} onConnect={() => openBank('Home')} />
          <MonthlyFinances api={api} history={false} />
          <div className="step-actions live-links">
            <button className="button button-secondary" onClick={() => setScreen('Goals')}>View financial goals</button>
            <button className="button button-secondary" onClick={() => setScreen('Plan')}>View financial plan</button>
          </div>
        </>}
        {screen === 'History' && <MonthlyFinances api={api} history />}
        {screen === 'Goals' && <Goals api={api} />}
        {screen === 'Plan' && <Plan api={api} />}
        {screen === 'Profile' && <>
          <div className="history-card live-section">
            {user.display_name && <h2>{user.display_name}</h2>}
            <p>{user.email}</p>
          </div>
          <div className="step-actions">
            <button className="button button-secondary" onClick={() => onSignOut()}>Log out</button>
            <button className="button button-primary" onClick={() => openBank('Profile')}>Connect bank</button>
          </div>
        </>}
        {screen === 'Connect bank account' && <ConnectBank api={api} onBack={() => setScreen(bankOrigin)} onHome={() => setScreen('Home')} onPlan={() => setScreen('Plan')} />}
      </section>
    </main>
  )
}
