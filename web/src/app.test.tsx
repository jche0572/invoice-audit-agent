// 前端离线测试覆盖中文文案、提交、复核、已完成只读状态和原件请求。
import { afterEach, expect, test, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { api, type Audit } from './api'
import { ReportDetails } from './components'
import { decisions, displayDecision, fields, policies, reviewReasonTexts, statuses } from './labels'
import { ReviewPage } from './pages/ReviewPage'
import { SubmitPage } from './pages/SubmitPage'

const invoice = {
  invoice_no: '12345678',
  issue_date: '2026-10-01',
  seller: '商店',
  buyer: '公司',
  item: '餐费',
  pre_tax_amount: 100,
  tax_rate: 0.06,
  tax_amount: 6,
  total_amount: 106,
}
const report = {
  decision: 'human_review',
  baseline_decision: 'human_review',
  summary: '需核对票面',
  reasons: ['P14：号码不一致'],
  findings: [{ policy: 'P14', decision: 'human_review', message: '号码不一致' }],
  policy_texts: { P14: '核对发票原件' },
  needs_review: true,
  review_reason: '关键字段有差异',
  extraction: { invoice },
  crosscheck: {
    invoice_no: {
      first: '12345678',
      second: { invoice_no_large: '87654321', invoice_no_small: '12345678' },
      checks: { invoice_no_large: false, invoice_no_small: true },
      consistent: false,
      source: 'second_read',
      cannot_verify: false,
    },
    total_amount: {
      first: 3495,
      second: { total_amount_lowercase: '3495.00' },
      checks: { total_amount_lowercase: true },
      consistent: true,
      source: 'second_read',
      cannot_verify: false,
    },
  },
}
const audit = {
  audit_id: 'a1',
  claim_id: 'BX1',
  employee: '张伟',
  claim_amount: 106,
  status: 'pending_review',
  created_at: '2026-10-01T00:00:00Z',
  updated_at: '2026-10-01T00:00:00Z',
  pending: report,
  report: null,
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

function mockFetch(
  current: Audit = audit,
  pending: Audit[] = [audit],
  contentType = 'image/png',
) {
  const calls: { url: string; options?: RequestInit }[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, options?: RequestInit) => {
    calls.push({ url, options })
    if (url === '/audits/a1/invoice') {
      return {
        ok: true,
        headers: new Headers({ 'content-type': contentType }),
        blob: async () => new Blob(['invoice'], { type: contentType }),
      }
    }
    const data = url === '/audits/a1' ? current
      : url.startsWith('/audits?') ? pending
        : url === '/corrections' ? [] : { id: 1 }
    return { ok: true, json: async () => data }
  }))
  vi.stubGlobal('URL', class extends URL {
    static createObjectURL = vi.fn(() => 'blob:invoice')
    static revokeObjectURL = vi.fn()
  })
  return calls
}

function renderReview() {
  render(
    <MemoryRouter initialEntries={['/review/a1']}>
      <Routes>
        <Route path="/review/:auditId" element={<ReviewPage reviewer="王芳" />} />
        <Route path="/workbench" element={<div>工作台</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

test('状态和字段都映射为中文', () => {
  expect(displayDecision('approve')).toBe('通过')
  expect(displayDecision('reject')).toBe('驳回')
  expect(displayDecision('human_review')).toBe('待人工复核')
  for (const label of [
    ...Object.values(decisions), ...Object.values(statuses),
    ...Object.values(fields), ...Object.values(policies),
  ]) {
    expect(label).not.toMatch(/approve|reject|human_review|pending_review|invoice_no/)
  }
})

test('接口错误转为友好中文', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: false,
    status: 500,
    json: async () => ({ detail: 'RawError MODEL quota exceeded' }),
  })))
  await expect(api.list()).rejects.toThrow('操作未完成，请检查信息后重试。')
})

test('复核页显示不一致读数并记录采纳值', async () => {
  const calls = mockFetch()
  renderReview()
  expect(await screen.findByText('读数不一致')).toBeInTheDocument()
  expect(screen.getAllByText('3495.00')).toHaveLength(2)
  fireEvent.click(screen.getAllByText('采纳此值')[0])
  await waitFor(() => expect(calls.some(call =>
    call.url === '/audits/a1/corrections')).toBe(true))
  expect(JSON.parse(calls.find(call =>
    call.url === '/audits/a1/corrections')!.options?.body as string)).toMatchObject({
    field: 'invoice_no', corrected_value: '87654321', reviewer: '王芳',
  })
})

test('结论卡只列出需人工复核的去重业务原因', async () => {
  const reviewReason = '详细复核理由包含多处发票号码 12345678901234567890'
  const current = {
    ...audit,
    pending: {
      ...report,
      review_reason: reviewReason,
      findings: [
        { policy: 'P12', decision: 'human_review', message: '票号不一致' },
        { policy: 'P14', decision: 'human_review', message: '关键字段不一致' },
        { policy: 'P14', decision: 'human_review', message: '另一字段不一致' },
        { policy: 'P01', decision: 'reject', message: '超出提交期限' },
      ],
    },
  }
  mockFetch(current)
  renderReview()
  const verdict = (await screen.findByText('系统建议结论')).closest('section')!
  const reasonLine = verdict.querySelector('.notice')
  expect(reasonLine).toHaveTextContent(
    '转人工原因：填写的发票号码和发票上的不一致；发票上的号码或金额没能确认读对',
  )
  expect(reasonLine).not.toHaveTextContent(/P12|P14|发票号码核对|关键字段核对不一致/)
  expect(reasonLine).not.toHaveTextContent(reviewReason)
  render(<ReportDetails report={current.pending} />)
  const detailReason = document.querySelector('.detail > p:nth-of-type(2)')
  expect(detailReason).toHaveTextContent(
    '转人工原因：填写的发票号码和发票上的不一致；发票上的号码或金额没能确认读对',
  )
  expect(detailReason).not.toHaveTextContent(/P12|P14/)
  expect(screen.queryByText(reviewReason)).not.toBeInTheDocument()
})

test('未知人工复核制度只显示一次通用原因', () => {
  expect(reviewReasonTexts({
    ...report,
    findings: [
      { policy: 'P01', decision: 'human_review', message: '待核对' },
      { policy: 'P02', decision: 'human_review', message: '待核对' },
    ],
  })).toEqual(['需要财务对照发票原件确认'])
})

test('没有人工复核发现时保留原复核理由', async () => {
  const reviewReason = '请人工核对原件'
  mockFetch({
    ...audit,
    pending: { ...report, findings: [], review_reason: reviewReason },
  })
  renderReview()
  const verdict = (await screen.findByText('系统建议结论')).closest('section')!
  expect(verdict).toHaveTextContent(`需人工复核：${reviewReason}`)
})

test('提交后用业务原因提示员工，缺少人工复核发现时保留原理由', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true, json: async () => ({ invoice, message: '识别完成' }),
  })))
  const submit = vi.spyOn(api, 'submit').mockResolvedValue({
    ...audit,
    pending: {
      ...report,
      review_reason: '详细理由包含发票号码 12345678901234567890',
      findings: [
        { policy: 'P12', decision: 'human_review', message: '号码不一致' },
        { policy: 'P14', decision: 'human_review', message: '金额待核对' },
      ],
    },
  })
  render(<SubmitPage employee="张伟" department="市场部" />)
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
    target: { files: [new File(['pdf'], 'invoice.pdf', { type: 'application/pdf' })] },
  })
  await screen.findByText('识别完成')
  fireEvent.click(screen.getByRole('button', { name: '提交审核' }))
  const notice = await screen.findByText(/已转人工复核：/)
  expect(notice).toHaveTextContent(
    '已转人工复核：填写的发票号码和发票上的不一致；发票上的号码或金额没能确认读对',
  )
  expect(notice).not.toHaveTextContent(/P12|P14|12345678901234567890/)

  submit.mockResolvedValue({
    ...audit,
    pending: { ...report, findings: [], review_reason: '请人工核对原件' },
  })
  fireEvent.click(screen.getByRole('button', { name: '提交下一张' }))
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
    target: { files: [new File(['pdf'], 'invoice.pdf', { type: 'application/pdf' })] },
  })
  await screen.findByText('识别完成')
  fireEvent.click(screen.getByRole('button', { name: '提交审核' }))
  expect(await screen.findByText('已转人工复核：请人工核对原件')).toBeInTheDocument()
})

test('复核页显示 13% 税率，编辑时提交接口小数', async () => {
  const changed = { ...invoice, tax_rate: 0.13 }
  const calls = mockFetch({ ...audit, pending: { ...report, extraction: { invoice: changed } } })
  renderReview()
  const rate = await screen.findByRole('button', { name: /13%/ })
  fireEvent.click(rate)
  const input = screen.getByLabelText('编辑税率')
  expect(input).toHaveValue('0.13')
  fireEvent.change(input, { target: { value: '0.17' } })
  fireEvent.keyDown(input, { key: 'Enter' })
  await waitFor(() => expect(calls.some(call => call.url === '/audits/a1/corrections')).toBe(true))
  expect(JSON.parse(calls.find(call => call.url === '/audits/a1/corrections')!.options?.body as string))
    .toMatchObject({ field: 'tax_rate', corrected_value: '0.17' })
})

test('采纳票面票号后用 ⌘+Enter 通过并返回工作台', async () => {
  const calls = mockFetch()
  renderReview()
  await screen.findByText('读数不一致')
  fireEvent.click(screen.getAllByText('采纳此值')[0])
  await waitFor(() => expect(calls.some(call => call.url === '/audits/a1/corrections')).toBe(true))
  fireEvent.change(screen.getByPlaceholderText('写明核对依据与处理意见'), {
    target: { value: '票面大号与小号一致，采纳正确票号' },
  })
  fireEvent.keyDown(window, { key: 'Enter', metaKey: true })
  await screen.findByText('工作台')
  expect(JSON.parse(calls.find(call => call.url === '/audits/a1/review')!.options?.body as string))
    .toMatchObject({ decision: 'approve', reviewer: '王芳' })
})

test('快捷键在意见框内提交通过', async () => {
  const calls = mockFetch()
  renderReview()
  const opinion = await screen.findByPlaceholderText('写明核对依据与处理意见')
  fireEvent.change(opinion, { target: { value: '核对原件后通过' } })
  fireEvent.keyDown(opinion, { key: 'Enter', ctrlKey: true })
  await waitFor(() => expect(calls.some(call => call.url === '/audits/a1/review')).toBe(true))
  expect(JSON.parse(calls.find(call =>
    call.url === '/audits/a1/review')!.options?.body as string).decision).toBe('approve')
})

test('已完成单据展示复核留痕且没有操作栏', async () => {
  const completed = {
    ...audit,
    status: 'done',
    pending: null,
    report: {
      ...report,
      decision: 'approve',
      review: {
        reviewer: '王芳', decision: 'approve', comment: '核对通过',
        reviewed_at: '2026-10-02T00:00:00Z',
      },
    },
  }
  mockFetch(completed, [])
  renderReview()
  expect(await screen.findByText('复核人：王芳')).toBeInTheDocument()
  expect(screen.getByText('意见：核对通过')).toBeInTheDocument()
  expect(screen.queryByPlaceholderText('写明核对依据与处理意见')).not.toBeInTheDocument()
  expect(screen.queryByText('上一张')).not.toBeInTheDocument()
  expect(screen.queryByText('采纳此值')).not.toBeInTheDocument()
})

test('原件查看器只发 GET 而不发 HEAD', async () => {
  const calls = mockFetch()
  renderReview()
  await screen.findByAltText('发票原件')
  expect(calls.filter(call => call.url === '/audits/a1/invoice')).toHaveLength(1)
  expect(calls.some(call => call.options?.method === 'HEAD')).toBe(false)
})

test('PDF 默认适应宽度，缩放后可恢复适应宽度', async () => {
  mockFetch(audit, [audit], 'application/pdf')
  renderReview()
  const viewer = await screen.findByTitle('发票原件')
  expect(viewer).toHaveAttribute('src', 'blob:invoice#page=1&view=FitH')
  fireEvent.click(screen.getByRole('button', { name: '放大' }))
  expect(screen.getByTitle('发票原件')).toHaveAttribute('src', 'blob:invoice#page=1&zoom=120')
  fireEvent.click(screen.getByRole('button', { name: '适应宽度' }))
  expect(screen.getByTitle('发票原件')).toHaveAttribute('src', 'blob:invoice#page=1&view=FitH')
})

test('识别成功后预填报销金额', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: true, json: async () => ({ invoice, message: '识别完成' }),
  })))
  render(<SubmitPage employee="张伟" department="市场部" />)
  const upload = document.querySelector('input[type="file"]') as HTMLInputElement
  fireEvent.change(upload, {
    target: { files: [new File(['pdf'], 'invoice.pdf', { type: 'application/pdf' })] },
  })
  await waitFor(() => expect(screen.getByLabelText('报销金额')).toHaveValue(106))
})

test('服务繁忙时可用同一文件重新识别', async () => {
  const fetchMock = vi.fn()
    .mockResolvedValueOnce({ ok: true, json: async () => ({
      invoice: null, reason: 'busy', message: '识别服务繁忙，请稍后点击重新识别。',
    }) })
    .mockResolvedValueOnce({ ok: true, json: async () => ({
      invoice, reason: null, message: '识别完成',
    }) })
  vi.stubGlobal('fetch', fetchMock)
  render(<SubmitPage employee="张伟" department="市场部" />)
  const file = new File(['pdf'], 'invoice.pdf', { type: 'application/pdf' })
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
    target: { files: [file] },
  })
  fireEvent.click(await screen.findByRole('button', { name: '重新识别' }))
  await waitFor(() => expect(screen.getByLabelText('报销金额')).toHaveValue(106))
  expect(fetchMock).toHaveBeenCalledTimes(2)
  expect((fetchMock.mock.calls[0][1].body as FormData).get('file')).toBe(file)
  expect((fetchMock.mock.calls[1][1].body as FormData).get('file')).toBe(file)
})

test('识别接口错误显示服务端中文原因', async () => {
  vi.stubGlobal('fetch', vi.fn(async () => ({
    ok: false, status: 422, json: async () => ({ detail: '请上传 PDF、JPG 或 PNG 发票' }),
  })))
  render(<SubmitPage employee="张伟" department="市场部" />)
  fireEvent.change(document.querySelector('input[type="file"]') as HTMLInputElement, {
    target: { files: [new File(['pdf'], 'invoice.pdf', { type: 'application/pdf' })] },
  })
  expect(await screen.findByText('请上传 PDF、JPG 或 PNG 发票')).toBeInTheDocument()
})
