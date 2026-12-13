import { fireEvent, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, expect, it, vi } from 'vitest'

import { ClerkProvider, clerkTestTokenKey } from '../../e2e/fixtures/clerk'
import { ClerkApp } from './ClerkApp'

vi.mock('@clerk/react', () => import('../../e2e/fixtures/clerk'))

afterEach(() => {
  vi.unstubAllGlobals()
  sessionStorage.clear()
})

it('uses fresh Clerk tokens for data requests and reports a rejected session', async () => {
  const user = userEvent.setup()
  const fetchApi = vi.fn(async (request: Request) => {
    const url = new URL(request.url)
    if (url.pathname === '/api/health') return Response.json({ status: 'ok', database: { connected: true } })
    expect(request.headers.get('Authorization')).toBe(`Bearer ${sessionStorage.getItem(clerkTestTokenKey)}`)
    switch (url.pathname) {
      case '/api/auth/me':
        return Response.json({ display_name: null, email: null, user_id: 'user-1' })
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

  render(<ClerkProvider><ClerkApp /></ClerkProvider>)
  await user.click(screen.getByRole('button', { name: /^Login$/ }))
  await user.click(screen.getByRole('button', { name: 'Continue as test user' }))
  expect(await screen.findByText('Welcome, Alex.')).toBeVisible()
  expect(await screen.findByText(/\$1,250\.00/)).toBeVisible()
  expect(await screen.findByText('$400.00')).toBeVisible()

  sessionStorage.setItem(clerkTestTokenKey, 'refreshed-token')
  await user.click(screen.getByRole('button', { name: 'History' }))
  fireEvent.change(screen.getByLabelText('Month'), { target: { value: '2024-12' } })
  expect(await screen.findByText('Food and drink')).toBeVisible()

  await user.click(screen.getByRole('button', { name: /^Goals$/ }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Could not validate credentials')
  await user.click(screen.getByRole('button', { name: 'Profile' }))
  await user.click(screen.getByRole('button', { name: 'Log out' }))
  expect(screen.getByRole('button', { name: 'Login' })).toBeVisible()
  expect(sessionStorage.getItem(clerkTestTokenKey)).toBeNull()
})

it('manages goals, keeps the previous plan when generation fails, and exchanges a Plaid token', async () => {
  sessionStorage.setItem(clerkTestTokenKey, 'test-token')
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
        return Response.json({ display_name: null, email: null, user_id: 'user-1' })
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

  render(<ClerkProvider><ClerkApp /></ClerkProvider>)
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
  expect(await screen.findByText(/bank history is still loading/)).toBeVisible()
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

it('asks the planner’s questions, sends the answers, and then shows the plan', async () => {
  sessionStorage.setItem(clerkTestTokenKey, 'test-token')
  const user = userEvent.setup()
  const plan = {
    plan_id: 'plan-1', month: '2026-12-01', created_at: '2026-12-13T00:00:00Z',
    summary: 'You can spend $900.00 this month.', reply: '', cited_figures: [],
    funding: { from_income: '0.00', from_cash: '900.00' },
    allocations: [{ category: 'RENT_AND_UTILITIES', amount: '900.00', kind: 'essential', goal: null, reason: 'Rent' }],
  }
  const clarification = {
    as_of_date: '2026-12-13',
    context_hash: 'a'.repeat(64),
    questions: [
      { field: 'remaining_essential_bills', question: 'How much in essential bills is still unpaid this month?' },
      { field: 'available_cash', question: 'How much cash can you use now?' },
    ],
  }
  let planRequests = 0
  const answers = vi.fn()
  vi.stubGlobal('fetch', vi.fn(async (request: Request) => {
    switch (new URL(request.url).pathname) {
      case '/api/auth/me':
        return Response.json({ display_name: null, email: null, user_id: 'user-1' })
      case '/api/plans/latest':
        return Response.json({ detail: 'No plan yet' }, { status: 404 })
      case '/api/plans':
        expect(await request.json()).toEqual({ note: 'Rent is due soon' })
        if (planRequests++ === 0) {
          return Response.json({ updated: false, problem: 'Please answer these questions before making a new plan.', plan: null, clarification })
        }
        return Response.json({ updated: true, problem: null, plan })
      case '/api/plans/clarifications':
        answers(await request.json())
        return Response.json({ remaining_income: null, remaining_essential_bills: '600.00', available_cash: '1200.50' })
      default:
        return Response.json({ by_currency: [] })
    }
  }))

  render(<ClerkProvider><ClerkApp /></ClerkProvider>)
  await user.click(await screen.findByRole('button', { name: /^Plan$/ }))
  await user.type(await screen.findByLabelText(/What should the plan consider/), 'Rent is due soon')
  await user.click(screen.getByRole('button', { name: 'Generate plan' }))

  expect(await screen.findByRole('heading', { name: 'Before we make your plan' })).toBeVisible()
  expect(screen.queryByText(/Showing your last plan/)).toBeNull()
  await user.type(screen.getByLabelText(clarification.questions[0].question), '600')
  await user.type(screen.getByLabelText(clarification.questions[1].question), '$1,200.5')
  await user.click(screen.getByRole('button', { name: 'Submit answers' }))

  expect(await screen.findByText(plan.summary)).toBeVisible()
  expect(answers).toHaveBeenCalledWith({
    as_of_date: clarification.as_of_date,
    context_hash: clarification.context_hash,
    note: 'Rent is due soon',
    answers: { remaining_income: null, remaining_essential_bills: '600.00', available_cash: '1200.50' },
  })
  expect(screen.queryByRole('heading', { name: 'Before we make your plan' })).toBeNull()
})
