export type PlaidHandler = { open: () => void; destroy: () => void }

type Plaid = {
  create: (options: {
    token: string
    onSuccess: (token: string, metadata: { institution: { name: string } | null }) => void
    onExit: (error: { display_message?: string | null } | null) => void
  }) => PlaidHandler
}

declare global {
  interface Window {
    Plaid?: Plaid
  }
}

let loading: Promise<Plaid> | undefined

export function loadPlaid(): Promise<Plaid> {
  if (window.Plaid) return Promise.resolve(window.Plaid)
  loading ??= new Promise<Plaid>((resolve, reject) => {
    const script = document.createElement('script')
    script.src = 'https://cdn.plaid.com/link/v2/stable/link-initialize.js'
    script.async = true
    script.onload = () => {
      if (window.Plaid) resolve(window.Plaid)
      else reject(new Error('Plaid Link did not initialize.'))
    }
    script.onerror = () => reject(new Error('Could not load Plaid Link.'))
    document.head.append(script)
  }).catch((error: unknown) => {
    document.querySelector('script[src="https://cdn.plaid.com/link/v2/stable/link-initialize.js"]')?.remove()
    loading = undefined
    throw error
  })
  return loading
}
