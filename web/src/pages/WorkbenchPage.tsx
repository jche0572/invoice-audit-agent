// 复核员工作台从审核列表计算统计、筛选结果和待处理入口。
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type Audit } from '../api'
import { Badge, Empty, ErrorBox, Loading, reportOf } from '../components'
import { policies } from '../labels'
import { formatAmount } from '../format'
import { CURRENCY, LOCALE, t } from '../i18n'

export function WorkbenchPage() {
  const [rows, setRows] = useState<Audit[] | null>(null)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState<'all' | 'pending' | 'done'>('all')
  const [query, setQuery] = useState('')

  useEffect(() => { api.list().then(setRows).catch(caught => setError(caught.message)) }, [])
  const today = new Date().toLocaleDateString('en-CA')
  const stats = [
    [t('待复核', 'Pending review'), rows?.filter(row => row.status === 'pending_review').length || 0],
    [t('今日已处理', 'Done today'), rows?.filter(row => row.status === 'done' &&
      new Date(row.updated_at).toLocaleDateString('en-CA') === today).length || 0],
    [t('驳回数', 'Rejected'), rows?.filter(row => row.report?.decision === 'reject').length || 0],
    [t('自动通过数', 'Auto-approved'), rows?.filter(row => row.report?.decision === 'approve' &&
      !row.report.review).length || 0],
  ] as const
  const visible = rows?.filter(row =>
    (filter === 'all' || (filter === 'pending'
      ? row.status === 'pending_review' : row.status === 'done')) &&
    `${row.claim_id} ${row.employee}`.toLowerCase().includes(query.toLowerCase()),
  ) || []

  return (
    <>
      <div className="page-head">
        <div>
          <div className="eyebrow">{t('财务工作台', 'Finance')}</div>
          <h1>{t('单据工作台', 'Review workbench')}</h1>
          <p className="muted">{t('集中处理需人工核对的单据', 'Claims that need a human check, in one place')}</p>
        </div>
      </div>
      <ErrorBox message={error} />
      {rows === null ? error ? null : <Loading /> : (
        <>
          <div className="stats">
            {stats.map(([label, value]) => (
              <div className="card" key={label}>
                <div className="muted">{label}</div>
                <div className="stat money">{value}</div>
              </div>
            ))}
          </div>
          <div className="card">
            <div className="spread">
              <div className="tabs">
                {([['all', t('全部', 'All')], ['pending', t('待复核', 'Pending review')],
                  ['done', t('已完成', 'Done')]] as const).map(([key, label]) => (
                  <button
                    className={`tab ${filter === key ? 'active' : ''}`}
                    onClick={() => setFilter(key)}
                    key={key}
                  >{label}</button>
                ))}
              </div>
              <input
                className="search"
                aria-label={t('搜索单据', 'Search claims')}
                placeholder={t('搜索编号或员工', 'Search claim ID or employee')}
                value={query}
                onChange={event => setQuery(event.target.value)}
              />
            </div>
            {visible.length === 0 ? (
              <p className="muted no-results">{t('没有符合条件的单据。', 'No matching claims.')}</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>{t('报销单编号', 'Claim ID')}</th><th>{t('员工', 'Employee')}</th>
                      <th>{t('提交时间', 'Submitted')}</th><th>{t('金额', 'Amount')}</th>
                      <th>{t('结论 / 状态', 'Decision / status')}</th><th>{t('转人工原因', 'Review reason')}</th><th />
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map(row => (
                      <tr key={row.audit_id}>
                        <td className="mono">{row.claim_id}</td>
                        <td>{row.employee || '—'}</td>
                        <td>{new Date(row.created_at).toLocaleString(LOCALE)}</td>
                        <td className="money">{CURRENCY}{formatAmount(row.claim_amount)}</td>
                        <td>
                          <Badge value={row.status === 'pending_review'
                            ? 'human_review' : row.report?.decision} />
                        </td>
                        <td>
                          {reportOf(row)?.findings
                            .filter(finding => finding.decision === 'human_review')
                            .map(finding => policies[finding.policy] || t('需人工核对', 'Needs a human check'))
                            .join(t('、', ', ')) || reportOf(row)?.review_reason || '—'}
                        </td>
                        <td>
                          {row.status === 'pending_review' && (
                            <Link className="link" to={`/review/${row.audit_id}`}>{t('复核 →', 'Review →')}</Link>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
      {rows?.length === 0 && <Empty text={t('目前没有审核单据。', 'No claims yet.')} />}
    </>
  )
}
