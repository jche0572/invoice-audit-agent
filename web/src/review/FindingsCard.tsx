// 检查发现卡片展示制度命中项及对应的原文依据。
import type { Report } from '../api'
import { policies } from '../labels'
import { t } from '../i18n'

export function FindingsCard({ report }: { report: Report }) {
  return (
    <section className="card">
      <h2>{t('检查发现', 'Findings')}</h2>
      {report.findings.length ? report.findings.map((finding, index) => (
        <div className="find" key={index}>
          <strong>{finding.policy} · {policies[finding.policy] || t('制度核对', 'Policy check')}</strong>
          <p>{finding.message}</p>
          <details>
            <summary>{t('查看制度原文', 'Policy text')}</summary>
            <p>{report.policy_texts[finding.policy] || t('暂无制度原文', 'Policy text not available')}</p>
          </details>
        </div>
      )) : <p className="muted">{t('未发现违反制度的情况', 'No policy violations found')}</p>}
    </section>
  )
}
