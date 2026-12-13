import { useEffect, useState } from 'react'

import { errorMessage } from '../api/client'

export function useResource<T>(load: (signal: AbortSignal) => Promise<T>, fallback: string) {
  const [version, setVersion] = useState(0)
  const [result, setResult] = useState<{
    load: typeof load
    version: number
    data?: T
    error?: string
  }>()

  useEffect(() => {
    const controller = new AbortController()
    load(controller.signal).then(
      (data) => {
        if (!controller.signal.aborted) setResult({ load, version, data })
      },
      (error: unknown) => {
        if (!controller.signal.aborted) setResult({ load, version, error: errorMessage(error, fallback) })
      },
    )
    return () => controller.abort()
  }, [load, fallback, version])

  const current = result?.load === load && result.version === version ? result : undefined
  return {
    data: current?.data,
    error: current?.error,
    loading: !current,
    reload: () => setVersion((value) => value + 1),
  }
}
