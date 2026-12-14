// 共用组件展示状态、报告、加载反馈和空数据提示。
import type { Audit, Report } from './api'
import { displayDecision, displayStatus, fields, policies, reviewReasonTexts } from './labels'
import { formatField, isAmountField } from './format'

export function Badge({ value }: { value?: string | null }) {
  return (
    <span className={`badge ${value || ''}`}>
      {value === 'done' || value === 'pending_review'
        ? displayStatus(value) : displayDecision(value)}
    </span>
  )
}

export function ErrorBox({ message }: { message: string }) {
  return message ? <div className="error" role="alert">{message}</div> : null
}

export function Loading() {
  return (
    <>
      <div className="skeleton" />
      <div className="skeleton" />
      <div className="skeleton" />
    </>
  )
}

export function Empty({ text }: { text: string }) {
  return <div className="card muted">{text}</div>
}

export const reportOf = (audit: Audit): Report | null => audit.pending || audit.report

export function ReportDetails({ report }: { report: Report }) {
  const plainReasons = reviewReasonTexts(report)
  return (
    <div className="detail">
      <p>{report.summary}</p>
      <p>
        <Badge value={report.decision} />
        {plainReasons.length
          ? `　转人工原因：${plainReasons.join('；')}`
          : report.review_reason && `　${report.review_reason}`}
      </p>
      <h3>审核理由</h3>
      <ul>{report.reasons.map((reason, index) => <li key={index}>{reason}</li>)}</ul>
      <h3>检查发现</h3>
      {report.findings.length ? report.findings.map((finding, index) => (
        <p key={index}>
          {finding.policy} · {policies[finding.policy] || '制度核对'}：{finding.message}
        </p>
      )) : <p className="muted">未发现违反制度的情况</p>}
      {report.extraction.invoice && (
        <>
          <h3>发票字段</h3>
          <div className="values">
            {Object.entries(fields).map(([key, label]) => (
              <div className="value" key={key}>
                <label>{label}</label>
                <strong className={isAmountField(key) ? 'money' : ''}>
                  {formatField(key, report.extraction.invoice?.[
                    key as keyof typeof report.extraction.invoice
                  ])}
                </strong>
              </div>
            ))}
          </div>
        </>
      )}
      {report.review && (
        <p className="muted">复核：{report.review.reviewer} · {report.review.comment}</p>
      )}
    </div>
  )
}
