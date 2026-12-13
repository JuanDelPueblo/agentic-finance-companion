import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'

import { App } from '../App'

afterEach(() => {
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

it('signs in with the API, shows real monthly data, and returns to login on expiration', async () => {
  const user = userEvent.setup()
  const fetchApi = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/health') return Response.json({ status: 'ok', database: { connected: true } })
    if (url.pathname === '/api/auth/login') {
      expect(request.headers.get('Content-Type')).toBe('application/x-www-form-urlencoded')
      const form = await request.formData()
      expect(form.get('username')).toBe('alex@example.com')
      expect(form.get('password')).toBe('password123')
      return Response.json({ access_token: 'test-token', token_type: 'bearer' })
    }
    expect(request.headers.get('Authorization')).toBe('Bearer test-token')
    switch (url.pathname) {
      case '/api/auth/me':
        return Response.json({ display_name: 'Alex', email: 'alex@example.com', user_id: 'user-1' })
      case '/api/financial-state/available-cash':
        return Response.json({ by_currency: [{ currency_code: 'USD', amount: '1250.00', included_accounts: 1 }], unknown_currency_accounts: 0 })
      case '/api/financial-state/credit-balance-owed':
        return Response.json({ by_currency: [], unknown_currency_accounts: 0 })
      case '/api/financial-state/net-monthly-cashflow':
        return Response.json({ by_currency: [{ currency_code: 'USD', income: '500.00', spending: '100.00', net_cash_flow: '400.00', included_transactions: 2 }] })
      case '/api/financial-state/category-breakdown':
        return Response.json({
          by_currency: url.searchParams.get('month') === '2024-12-01'
            ? [{ currency_code: 'USD', categories: [{ category: 'FOOD_AND_DRINK', amount: '100.00', share_percent: 100 }] }]
            : [],
        })
      case '/api/goals':
        return Response.json({ detail: 'Could not validate credentials' }, { status: 401 })
      default:
        throw new Error(`Unexpected request ${url.pathname}`)
    }
  })
  vi.stubGlobal('fetch', fetchApi)

  render(<App />)
  await user.click(screen.getByRole('button', { name: /^Login$/ }))
  await user.type(screen.getByLabelText('Email'), 'alex@example.com')
  await user.type(screen.getByLabelText('Password'), 'password123')
  await user.click(screen.getByRole('button', { name: 'Log in' }))
  expect(await screen.findByText('Welcome, Alex.')).toBeVisible()
  expect(await screen.findByText(/\$1,250\.00/)).toBeVisible()
  expect(await screen.findByText('$400.00')).toBeVisible()

  await user.click(screen.getByRole('button', { name: 'History' }))
  fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2024-12' } })
  expect(await screen.findByText('Food and drink')).toBeVisible()

  await user.click(screen.getByRole('button', { name: /^Goals$/ }))
  expect(await screen.findByText(/Your session expired/)).toBeVisible()
  expect(sessionStorage.getItem('agentic-finance-session')).toBeNull()
})

it('manages goals, keeps the previous plan when generation fails, and exchanges a Plaid token', async () => {
  sessionStorage.setItem('agentic-finance-session', 'test-token')
  const user = userEvent.setup()
  const goal = { goal_id: 'goal-1', name: 'Emergency fund', target_amount: '250.25', target_date: null, status: 'active' }
  const plan = {
    plan_id: 'plan-1', month: '2026-12-01', created_at: '2026-12-01T00:00:00Z',
    summary: 'Set aside money for emergencies.', reply: '', cited_figures: [],
    funding: { from_income: '100.00', from_cash: '0.00' },
    allocations: [{ category: 'SAVINGS', amount: '100.00', kind: 'savings', goal: goal.name, reason: 'Emergency savings' }],
  }
  let goals: typeof goal[] = []
  let planRequests = 0
  const open = vi.fn()
  const destroy = vi.fn()
  vi.stubGlobal('Plaid', {
    create: ({ token, onSuccess }: {
      token: string
      onSuccess: (token: string, metadata: { institution: { name: string } }) => void
    }) => {
      expect(token).toBe('link-test')
      return { open: () => { open(); onSuccess('public-test', { institution: { name: 'Test Bank' } }) }, destroy }
    },
  })
  vi.stubGlobal('fetch', vi.fn(async (request: Request) => {
    const path = new URL(request.url).pathname
    expect(request.headers.get('Authorization')).toBe('Bearer test-token')
    switch (path) {
      case '/api/auth/me':
        return Response.json({ display_name: 'Alex', email: 'alex@example.com', user_id: 'user-1' })
      case '/api/financial-state/available-cash':
      case '/api/financial-state/credit-balance-owed':
      case '/api/financial-state/net-monthly-cashflow':
      case '/api/financial-state/category-breakdown':
        return Response.json({ by_currency: [] })
      case '/api/goals':
        if (request.method === 'POST') {
          expect(await request.json()).toEqual({ name: goal.name, target_amount: goal.target_amount, target_date: null })
          goals = [goal]
          return Response.json(goal, { status: 201 })
        }
        return Response.json(goals)
      case '/api/goals/goal-1':
        expect(request.method).toBe('DELETE')
        goals = []
        return new Response(null, { status: 204 })
      case '/api/plans/latest':
        return Response.json(plan)
      case '/api/plans':
        expect(await request.json()).toEqual({ note: 'Build emergency savings' })
        if (planRequests++ === 0) return Response.json({ detail: 'Your bank history is still loading.' }, { status: 409 })
        return Response.json({ updated: false, problem: 'The assistant is unavailable right now.', plan })
      case '/api/plaid/link-token':
        expect(await request.json()).toEqual({})
        return Response.json({ link_token: 'link-test' })
      case '/api/plaid/exchange':
        expect(await request.json()).toEqual({ public_token: 'public-test', institution_name: 'Test Bank' })
        return Response.json({ item_id: 'item-1', institution_name: 'Test Bank', connection_status: 'healthy' })
      default:
        throw new Error(`Unexpected request ${path}`)
    }
  }))

  render(<App />)
  await user.click(await screen.findByRole('button', { name: /^Goals$/ }))
  expect(await screen.findByText(/haven’t added any goals/)).toBeVisible()
  await user.type(screen.getByLabelText('Goal name'), goal.name)
  await user.type(screen.getByLabelText('Target amount (USD)'), goal.target_amount)
  await user.click(screen.getByRole('button', { name: 'Add goal' }))
  expect(await screen.findByText(goal.name)).toBeVisible()
  await user.click(screen.getByRole('button', { name: `Delete ${goal.name}` }))
  await user.click(screen.getByRole('button', { name: 'Confirm delete' }))
  expect(await screen.findByText(/haven’t added any goals/)).toBeVisible()

  await user.click(screen.getByRole('button', { name: /^Plan$/ }))
  expect(await screen.findByText(plan.summary)).toBeVisible()
  await user.type(screen.getByLabelText(/What should the plan consider/), 'Build emergency savings')
  await user.click(screen.getByRole('button', { name: 'Generate plan' }))
  expect(await screen.findByText(/Plaid is still syncing/)).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Try generating again' }))
  expect(await screen.findByText(/Showing your last plan/)).toBeVisible()
  expect(screen.getByText(plan.summary)).toBeVisible()

  await user.click(screen.getByRole('button', { name: 'Profile' }))
  await user.click(screen.getByRole('button', { name: 'Connect bank' }))
  await user.click(screen.getByRole('button', { name: 'Connect with Plaid' }))
  expect(await screen.findByText('Test Bank')).toBeVisible()
  expect(open).toHaveBeenCalledOnce()
  expect(destroy).toHaveBeenCalledOnce()
  await user.click(screen.getByRole('button', { name: 'Open financial plan' }))
  expect(await screen.findByText(plan.summary)).toBeVisible()
})
