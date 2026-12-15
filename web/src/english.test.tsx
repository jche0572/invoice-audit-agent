// 英文版（VITE_APP_LANG=en）界面测试：模块按英文重新载入，页面上不能残留中文，样例发票能一键带出报销信息。
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

const CJK = /[㐀-鿿]/

const invoice = {
  invoice_no: '70106513338726247317',
  issue_date: '2026-10-14',
  seller: 'Harbourside Dining Group Pty Ltd',
  buyer: 'Example Tech Pty Ltd',
  item: '*Catering services*Meals',
  pre_tax_amount: 125.53,
  tax_rate: 0.1,
  tax_amount: 12.55,
  total_amount: 138.08,
}
const report = {
  decision: 'human_review',
  baseline_decision: 'human_review',
  summary: 'The invoice number readings differ.',
  reasons: ['P14: readings differ'],
  findings: [{ policy: 'P14', decision: 'human_review', message: 'Invoice number readings don’t match' }],
  policy_texts: { P14: 'P14 Key-field cross-check: read twice.' },
  needs_review: true,
  review_reason: 'Key fields differ',
  extraction: { invoice },
  crosscheck: {
    invoice_no: {
      first: '70106513338726247317',
      second: { invoice_no_large: '70106513338726247311' },
      checks: { invoice_no_large: false },
      consistent: false,
      source: 'second_read',
      cannot_verify: false,
    },
  },
}
const audit = {
  audit_id: 'a1',
  claim_id: 'C0001',
  employee: 'Olivia Smith',
  claim_amount: 138.08,
  status: 'pending_review',
  created_at: '2026-10-27T00:00:00Z',
  updated_at: '2026-10-27T00:00:00Z',
  pending: report,
  report: null,
}
const sample = {
  claim_id: 'C0001', submit_date: '2026-10-27', category: '餐饮', claim_amount: 138.08,
  invoice_no: '70106513338726247317', attendees: 3, city: null, nights: null, file: 'C0001.pdf',
}

beforeEach(() => {
  vi.stubEnv('VITE_APP_LANG', 'en')
  vi.resetModules()
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = vi.fn(() => 'blob:invoice')
    static revokeObjectURL = vi.fn()
  })
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const path = String(input)
    const body = path === '/samples' ? [sample]
      : path.startsWith('/samples/') ? null
        : path === '/invoices/extract' ? { invoice, message: 'Invoice fields recognised.', reason: null }
          : path.startsWith('/audits?') ? [audit]
            : path === '/corrections' ? []
              : path.endsWith('/invoice') ? null
                : audit
    if (body === null) return new Response('%PDF-1.4', { headers: { 'content-type': 'application/pdf' } })
    return new Response(JSON.stringify(body), { headers: { 'content-type': 'application/json' } })
  }))
})

afterEach(() => {
  cleanup()
  vi.unstubAllEnvs()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

test('submit page is fully in English and the sample button fills in the claim', async () => {
  const { SubmitPage } = await import('./pages/SubmitPage')
  render(<SubmitPage employee="Olivia Smith" department="Marketing" />)
  expect(screen.getByRole('heading', { name: 'Submit a claim' })).toBeInTheDocument()
  expect(screen.getByRole('option', { name: 'Meals' })).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(CJK)

  fireEvent.click(screen.getByRole('button', { name: 'Try a sample invoice' }))
  await screen.findByText('Fields read from the invoice')
  await waitFor(() => expect(screen.getByLabelText('Claim amount')).toHaveValue(138.08))
  expect(screen.getByDisplayValue('70106513338726247317')).toBeInTheDocument()
  expect(screen.getByLabelText('Attendees')).toHaveValue(3)
  expect(screen.getByText('Total incl. GST')).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(CJK)
})

test('review page and workbench are fully in English', async () => {
  const { ReviewPage } = await import('./pages/ReviewPage')
  render(
    <MemoryRouter initialEntries={['/review/a1']}>
      <Routes><Route path="/review/:auditId" element={<ReviewPage reviewer="Grace Lee" />} /></Routes>
    </MemoryRouter>,
  )
  await screen.findByText('Key-field cross-check')
  expect(screen.getByText('Readings differ')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: /Approve/ })).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(CJK)
  cleanup()

  const { WorkbenchPage } = await import('./pages/WorkbenchPage')
  render(<MemoryRouter><WorkbenchPage /></MemoryRouter>)
  await screen.findByText('C0001')
  expect(screen.getByText('Key fields don’t match')).toBeInTheDocument()
  expect(screen.getByText('$138.08')).toBeInTheDocument()
  expect(document.body.textContent).not.toMatch(CJK)
})

test('friendly English API errors are shown, technical ones are hidden', async () => {
  const { api } = await import('./api')
  vi.stubGlobal('fetch', vi.fn(async () => new Response(
    JSON.stringify({ detail: 'You cannot review a claim you submitted' }), { status: 409 })))
  await expect(api.review('a1', 'Olivia Smith', 'approve', 'ok')).rejects.toThrow('You cannot review a claim you submitted')
  vi.stubGlobal('fetch', vi.fn(async () => new Response(
    JSON.stringify({ detail: 'Invalid claim: 1 validation error for Claim\nclaim_amount' }), { status: 422 })))
  await expect(api.review('a1', 'x', 'approve', 'ok')).rejects.toThrow('That didn’t work')
})
