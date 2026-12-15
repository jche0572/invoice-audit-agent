// 接口模块定义审核数据类型，并把网络和服务错误转换为业务提示（中文版或英文版）。
import { IS_EN, t } from './i18n'
export type Invoice = {
  invoice_no: string
  issue_date: string
  seller: string
  buyer: string
  item: string
  pre_tax_amount: number
  tax_rate: number
  tax_amount: number
  total_amount: number
}

export type Claim = {
  claim_id: string
  employee: string
  department: string
  submit_date: string
  category: string
  claim_amount: number
  invoice_no: string
  invoice_file?: string
  attendees?: number | null
  city?: string | null
  nights?: number | null
}

export type Finding = { policy: string; decision: string; message: string }
export type Comparison = {
  first: string | number
  second: Record<string, string | number>
  checks: Record<string, boolean | null>
  consistent: boolean | null
  source: string
  cannot_verify: boolean
}
export type ReviewRecord = {
  reviewer: string
  decision: string
  comment: string
  reviewed_at: string
}
export type Report = {
  decision: string
  baseline_decision: string | null
  summary: string
  reasons: string[]
  findings: Finding[]
  policy_texts: Record<string, string>
  needs_review: boolean
  review_reason: string | null
  extraction: { invoice: Invoice | null }
  crosscheck?: Record<string, Comparison> | null
  review?: ReviewRecord | null
}
export type Audit = {
  audit_id: string
  claim_id: string
  employee: string | null
  claim_amount: number | null
  status: string
  created_at: string
  updated_at: string
  report: Report | null
  pending: Report | null
}
export type AssistantAnswer = {
  answer: string
  steps: { tool: string; args: Record<string, string>; result: string }[]
}

// 只把面向用户的业务提示显示出来，技术报错（字段名、校验细节等）统一换成通用提示。
// 中文版：不含英文单词即视为业务提示；英文版：不含下划线、括号和校验细节的短句。
function isFriendly(detail: string): boolean {
  if (!IS_EN) return !/[A-Za-z_]{3,}/.test(detail)
  return detail.length <= 200 && !/[_{}[\]<>]|validation error|Traceback|Exception/i.test(detail)
}

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  try {
    const response = await fetch(path, options)
    if (!response.ok) {
      let detail: unknown
      try {
        detail = (await response.json()).detail
      } catch {
        // 非 JSON 错误也用统一提示，避免原始服务信息进入界面。
      }
      if (path === '/invoices/extract' && typeof detail === 'string' && /[\u3400-\u9fff]/.test(detail)) {
        throw new Error(detail)
      }
      if (response.status === 413) throw new Error(t('单个文件不能超过 10MB', 'Each file must be 10 MB or smaller'))
      if (typeof detail === 'string' && isFriendly(detail)) throw new Error(detail)
      throw new Error(t('操作未完成，请检查信息后重试。', 'That didn\u2019t work. Please check the details and try again.'))
    }
    return await response.json() as T
  } catch (error) {
    if (error instanceof Error && !/fetch|network|Failed to/i.test(error.message)) throw error
    throw new Error(t('暂时无法连接服务，请稍后重试。', 'Can\u2019t reach the service right now. Please try again shortly.'))
  }
}

const json = (body: unknown): RequestInit => ({
  method: 'POST',
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export type Sample = {
  claim_id: string
  submit_date: string
  category: string
  claim_amount: number
  invoice_no: string
  attendees: number | null
  city: string | null
  nights: number | null
  file: string
}

export const api = {
  samples: () => request<Sample[]>('/samples'),
  sampleFile: async (sample: Sample) => {
    const response = await fetch(`/samples/${encodeURIComponent(sample.file)}`)
    if (!response.ok) throw new Error(t('样例发票暂时无法载入。', 'The sample invoice couldn\u2019t be loaded.'))
    return new File([await response.blob()], sample.file, { type: 'application/pdf' })
  },
  list: (params?: { status?: string; employee?: string }) =>
    request<Audit[]>(`/audits?${new URLSearchParams(params).toString()}`),
  get: (id: string) => request<Audit>(`/audits/${encodeURIComponent(id)}`),
  extract: (file: File) => {
    const body = new FormData()
    body.append('file', file)
    return request<{ invoice: Invoice | null; message: string; reason: 'busy' | 'unavailable' | 'unreadable' | null }>('/invoices/extract', {
      method: 'POST', body,
    })
  },
  submit: (claim: Claim, file: File) => {
    const body = new FormData()
    body.append('claim', JSON.stringify(claim))
    body.append('file', file)
    return request<Audit>('/audits', { method: 'POST', body })
  },
  correct: (id: string, reviewer: string, field: string, corrected_value: string) =>
    request<{ id: number }>(`/audits/${encodeURIComponent(id)}/corrections`,
      json({ reviewer, field, corrected_value })),
  corrections: () => request<{ audit_id: string; field: string; corrected_value: string }[]>(
    '/corrections',
  ),
  review: (id: string, reviewer: string, decision: 'approve' | 'reject', comment: string) =>
    request<Audit>(`/audits/${encodeURIComponent(id)}/review`,
      json({ reviewer, decision, comment })),
  assistant: (id: string, question: string) =>
    request<AssistantAnswer>(`/audits/${encodeURIComponent(id)}/assistant`, json({ question })),
}
