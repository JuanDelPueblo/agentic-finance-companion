// Types are generated from the backend's OpenAPI document.
import createClient from 'openapi-fetch'

import type { components, paths } from './schema'

export type Schemas = components['schemas']

export function createApi(getToken?: () => Promise<string | null>) {
  const client = createClient<paths>({
    baseUrl: globalThis.location?.origin ?? '',
    fetch: (request) => globalThis.fetch(request),
  })
  if (getToken) {
    client.use({
      async onRequest({ request }) {
        const token = await getToken()
        if (!token) throw new ApiError(401, 'Your Clerk session is unavailable. Log in again to continue.')
        request.headers.set('Authorization', `Bearer ${token}`)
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
