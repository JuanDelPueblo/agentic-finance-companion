/* oxlint-disable react/only-export-components -- The test alias supplies both the provider and its hooks. */
import { createContext, useContext, useState, type ReactNode } from 'react'

export const clerkTestTokenKey = 'clerk-test-token'

type Session = {
  isSignedIn: boolean
  openSignIn: () => void
  openSignUp: () => void
  signOut: () => Promise<void>
}

const SessionContext = createContext<Session | null>(null)

export function ClerkProvider({ children }: { children: ReactNode }) {
  const [isSignedIn, setSignedIn] = useState(() => !!sessionStorage.getItem(clerkTestTokenKey))
  const [dialog, setDialog] = useState<'Sign in' | 'Sign up'>()

  return (
    <SessionContext.Provider value={{
      isSignedIn,
      openSignIn: () => setDialog('Sign in'),
      openSignUp: () => setDialog('Sign up'),
      async signOut() {
        sessionStorage.removeItem(clerkTestTokenKey)
        setSignedIn(false)
      },
    }}>
      {children}
      {dialog && <section role="dialog" aria-label={dialog}>
        <button onClick={() => setDialog(undefined)}>Cancel</button>
        <button onClick={() => {
          sessionStorage.setItem(clerkTestTokenKey, 'test-token')
          setSignedIn(true)
          setDialog(undefined)
        }}>Continue as test user</button>
      </section>}
    </SessionContext.Provider>
  )
}

export function useClerk() {
  const session = useContext(SessionContext)
  if (!session) throw new Error('Missing the Clerk test provider')
  return session
}

async function getToken() {
  return sessionStorage.getItem(clerkTestTokenKey)
}

export function useAuth() {
  const { isSignedIn } = useClerk()
  return { isLoaded: true, isSignedIn, sessionId: isSignedIn ? 'test-session' : null, getToken }
}

export function useUser() {
  const { isSignedIn } = useClerk()
  return { user: isSignedIn ? { fullName: 'Alex', primaryEmailAddress: { emailAddress: 'alex@example.com' } } : null }
}
