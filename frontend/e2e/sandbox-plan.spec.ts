import { expect, test } from '@playwright/test'

test('links a sandbox bank and generates a plan after history finishes syncing', async ({ page }) => {
  const profile = { user_id: 'test-user', email: 'sandbox@example.com', display_name: 'Sandbox Tester' }
  const plan = {
    plan_id: 'plan-1',
    month: '2026-12-01',
    created_at: '2026-12-01T12:00:00Z',
    funding: { from_income: '300.00', from_cash: '0.00' },
    allocations: [{
      category: 'SAVINGS',
      kind: 'savings',
      amount: '300.00',
      reason: 'Build a cash reserve.',
      goal: 'Emergency fund',
    }],
    summary: 'Set aside $300.00 for emergencies.',
    reply: 'The allocation supports your savings goal.',
    cited_figures: [],
  }
  let attempts = 0
  await page.route('https://cdn.plaid.com/link/v2/stable/link-initialize.js', (route) =>
    route.fulfill({
      contentType: 'application/javascript',
      body: `window.Plaid = {
        create({ token, onSuccess }) {
          if (token !== 'sandbox-link-token') throw new Error('Unexpected Link token');
          return {
            open() {
              onSuccess('sandbox-public-token', { institution: { name: 'First Platypus Bank' } });
            },
            destroy() {}
          };
        }
      };`,
    }),
  )

  await page.route(/^https?:\/\/[^/]+\/api\//, async (route) => {
    const request = route.request()
    const { pathname } = new URL(request.url())
    if (pathname === '/api/health') {
      return route.fulfill({ json: { status: 'ok', database: { connected: true } } })
    }
    if (pathname === '/api/auth/login') {
      expect(request.postDataJSON()).toEqual({ username: profile.email, password: 'test-only' })
      return route.fulfill({ json: { access_token: 'test-token', token_type: 'bearer' } })
    }
    expect((await request.allHeaders()).authorization).toBe('Bearer test-token')
    if (pathname === '/api/auth/me') return route.fulfill({ json: profile })
    if (pathname.startsWith('/api/financial-state/')) return route.fulfill({ json: { by_currency: [] } })
    if (pathname === '/api/plaid/link-token') {
      expect(request.method()).toBe('POST')
      expect(request.postDataJSON()).toEqual({})
      return route.fulfill({ json: { link_token: 'sandbox-link-token' } })
    }
    if (pathname === '/api/plaid/exchange') {
      expect(request.method()).toBe('POST')
      expect(request.postDataJSON()).toEqual({
        public_token: 'sandbox-public-token', institution_name: 'First Platypus Bank',
      })
      return route.fulfill({
        json: { item_id: 'item-1', institution_name: 'First Platypus Bank', connection_status: 'healthy' },
      })
    }
    if (pathname === '/api/plans/latest') {
      return route.fulfill({ status: 404, json: { detail: 'No plan yet' } })
    }
    if (pathname === '/api/plans') {
      expect(request.method()).toBe('POST')
      expect(request.postDataJSON()).toEqual({ note: 'Build an emergency fund' })
      if (attempts++ === 0) {
        return route.fulfill({ status: 409, json: { detail: 'Your bank history is still loading.' } })
      }
      return route.fulfill({ json: { updated: true, problem: null, plan } })
    }
    throw new Error(`Unexpected endpoint ${pathname}`)
  })

  await page.goto('/')
  await page.getByRole('button', { name: 'Login', exact: true }).click()
  await page.getByLabel('Email').fill(profile.email)
  await page.getByLabel('Password').fill('test-only')
  await page.getByRole('button', { name: 'Log in', exact: true }).click()
  await page.getByRole('button', { name: 'Connect bank', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Sandbox sign-in' })).toBeVisible()
  await page.getByRole('button', { name: 'Connect with Plaid' }).click()
  await expect(page.getByRole('status')).toContainText('Bank linked.')
  await page.getByRole('button', { name: 'Open financial plan' }).click()
  await expect(page.getByText('You don’t have a plan yet.')).toBeVisible()
  const note = page.getByLabel('What should the plan consider? (optional)')
  await note.fill('Build an emergency fund')
  await page.getByRole('button', { name: 'Generate plan', exact: true }).click()
  await expect(page.getByRole('status')).toContainText('Plaid is still syncing')
  await expect(note).toHaveValue('Build an emergency fund')
  await page.getByRole('button', { name: 'Try generating again' }).click()
  await expect(page.getByText(plan.summary)).toBeVisible()
  await expect(page.getByText(plan.reply)).toBeVisible()
})
