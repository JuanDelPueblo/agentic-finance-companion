import { useAuth, useClerk, useUser } from '@clerk/react'

import { App } from '../App'
import { LiveApp } from './LiveApp'

export function ClerkApp() {
  const { getToken, isLoaded, isSignedIn, sessionId } = useAuth()
  const { openSignIn, openSignUp, signOut } = useClerk()
  const { user } = useUser()

  if (!isLoaded) return <App authMessage="Account sign-in is loading. Please try again in a moment." />

  if (!isSignedIn) return <App onAuth={(mode) => {
    if (mode === 'Login') openSignIn()
    else openSignUp()
  }} />

  return <LiveApp
    key={sessionId}
    getToken={getToken}
    onSignOut={() => signOut()}
    profile={{ name: user?.fullName, email: user?.primaryEmailAddress?.emailAddress }}
  />
}
