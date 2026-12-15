// 共用组件展示状态、报告、加载反馈和空数据提示。
import type { Audit, Report } from './api'
import { displayDecision, displayStatus, employeeReasons, fields, policies } from './labels'
import { formatField, isAmountField } from './format'
import { t } from './i18n'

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

export function EmployeeResult({ report }: { report: Report }) {
  const reasons = report.decision === 'approve' ? [] : employeeReasons(report)
  const policyCodes = [...new Set(report.findings.map(finding => finding.policy))]
  const headline = report.decision === 'approve' ? t('审核通过。', 'Approved.')
    : report.decision === 'reject' ? t('未通过，原因如下：', 'Not approved, because:')
      : t('已转财务复核，原因如下：', 'Sent to Finance for review, because:')

  return (
    <div className="employee-result">
      <Badge value={report.decision} />
      <p>{headline}</p>
      {reasons.length > 0 && (
        <ul>{reasons.map(reason => <li key={reason}>{reason}</li>)}</ul>
      )}
      {policyCodes.length > 0 && (
        <details>
          <summary>{t('查看相关报销制度', 'See the relevant policy')}</summary>
          {policyCodes.map(code => (
            <p key={code}>
              {policies[code] || t('制度核对', 'Policy check')}{t('：', ': ')}
              {(report.policy_texts[code] || t('暂无制度原文', 'Policy text not available'))
                .replace(/^P\d{2}\s*[^：:]*[：:]\s*/, '')
                .replace(/^P\d{2}\s*/, '')}
            </p>
          ))}
        </details>
      )}
      {report.review && (
        <p className="muted">{t('财务复核意见：', 'Finance reviewer’s comment: ')}{report.review.comment}{t('（', ' (')}{report.review.reviewer}{t('）', ')')}</p>
      )}
    </div>
  )
}

export function ReportDetails({ report }: { report: Report }) {
  return (
    <div className="detail">
      <EmployeeResult report={report} />
      {report.extraction.invoice && (
        <>
          <h3>{t('发票字段', 'Invoice fields')}</h3>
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
    </div>
  )
}
