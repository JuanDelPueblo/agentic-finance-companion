// Types are generated from the backend's OpenAPI document.
import createClient from 'openapi-fetch'

import type { components, paths } from './schema'

export type Schemas = components['schemas']

export function createApi(token?: string, onUnauthorized?: () => void) {
  const client = createClient<paths>({
    baseUrl: globalThis.location?.origin ?? '',
    headers: token ? { Authorization: `Bearer ${token}` } : undefined,
    fetch: (request) => globalThis.fetch(request),
  })
  if (onUnauthorized) {
    client.use({
      onResponse({ response, request }) {
        if (response.status === 401 && !request.signal.aborted) onUnauthorized()
      },
    })
  }
  return client
}

export const api = createApi()
export type Api = typeof api

export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

export function requireData<T>(
  result: { data?: T; error?: unknown; response: Response },
  fallback: string,
): T {
  if (result.response.ok) return result.data as T
  const error = result.error
  const detail = error && typeof error === 'object' && 'detail' in error ? error.detail : null
  throw new ApiError(result.response.status, typeof detail === 'string' ? detail : fallback)
}

export function errorMessage(error: unknown, fallback: string) {
  return error instanceof ApiError ? error.message : fallback
}
