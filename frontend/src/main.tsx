import { ClerkProvider } from '@clerk/react'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'

import { App } from './App'
import { ClerkApp } from './live/ClerkApp'

const publishableKey = import.meta.env.VITE_CLERK_PUBLISHABLE_KEY

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {publishableKey ? (
      <ClerkProvider publishableKey={publishableKey} appearance={{ variables: {
        colorPrimary: '#12624d', borderRadius: '0.7rem', fontFamily: 'inherit',
      } }}>
        <ClerkApp />
      </ClerkProvider>
    ) : <App />}
  </StrictMode>,
)
