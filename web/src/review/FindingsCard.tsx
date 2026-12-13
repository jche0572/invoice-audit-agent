// 检查发现卡片展示制度命中项及对应的原文依据。
import type { Report } from '../api'
import { policies } from '../labels'

export function FindingsCard({ report }: { report: Report }) {
  return (
    <section className="card">
      <h2>检查发现</h2>
      {report.findings.length ? report.findings.map((finding, index) => (
        <div className="find" key={index}>
          <strong>{finding.policy} · {policies[finding.policy] || '制度核对'}</strong>
          <p>{finding.message}</p>
          <details>
            <summary>查看制度原文</summary>
            <p>{report.policy_texts[finding.policy] || '暂无制度原文'}</p>
          </details>
        </div>
      )) : <p className="muted">未发现违反制度的情况</p>}
    </section>
  )
}
