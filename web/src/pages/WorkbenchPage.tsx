// 复核员工作台从审核列表计算统计、筛选结果和待处理入口。
import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { api, type Audit } from '../api'
import { Badge, Empty, ErrorBox, Loading, reportOf } from '../components'
import { policies } from '../labels'
import { formatAmount } from '../format'

export function WorkbenchPage() {
  const [rows, setRows] = useState<Audit[] | null>(null)
  const [error, setError] = useState('')
  const [filter, setFilter] = useState('全部')
  const [query, setQuery] = useState('')

  useEffect(() => { api.list().then(setRows).catch(caught => setError(caught.message)) }, [])
  const today = new Date().toLocaleDateString('en-CA')
  const stats = [
    ['待复核', rows?.filter(row => row.status === 'pending_review').length || 0],
    ['今日已处理', rows?.filter(row => row.status === 'done' &&
      new Date(row.updated_at).toLocaleDateString('en-CA') === today).length || 0],
    ['驳回数', rows?.filter(row => row.report?.decision === 'reject').length || 0],
    ['自动通过数', rows?.filter(row => row.report?.decision === 'approve' &&
      !row.report.review).length || 0],
  ] as const
  const visible = rows?.filter(row =>
    (filter === '全部' || (filter === '待复核'
      ? row.status === 'pending_review' : row.status === 'done')) &&
    `${row.claim_id} ${row.employee}`.includes(query),
  ) || []

  return (
    <>
      <div className="page-head">
        <div>
          <div className="eyebrow">财务工作台</div>
          <h1>单据工作台</h1>
          <p className="muted">集中处理需人工核对的单据</p>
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
                {['全部', '待复核', '已完成'].map(item => (
                  <button
                    className={`tab ${filter === item ? 'active' : ''}`}
                    onClick={() => setFilter(item)}
                    key={item}
                  >{item}</button>
                ))}
              </div>
              <input
                className="search"
                aria-label="搜索单据"
                placeholder="搜索编号或员工"
                value={query}
                onChange={event => setQuery(event.target.value)}
              />
            </div>
            {visible.length === 0 ? (
              <p className="muted no-results">没有符合条件的单据。</p>
            ) : (
              <div className="table-wrap">
                <table className="table">
                  <thead>
                    <tr>
                      <th>报销单编号</th><th>员工</th><th>提交时间</th><th>金额</th>
                      <th>结论 / 状态</th><th>转人工原因</th><th />
                    </tr>
                  </thead>
                  <tbody>
                    {visible.map(row => (
                      <tr key={row.audit_id}>
                        <td className="mono">{row.claim_id}</td>
                        <td>{row.employee || '—'}</td>
                        <td>{new Date(row.created_at).toLocaleString('zh-CN')}</td>
                        <td className="money">¥ {formatAmount(row.claim_amount)}</td>
                        <td>
                          <Badge value={row.status === 'pending_review'
                            ? 'human_review' : row.report?.decision} />
                        </td>
                        <td>
                          {reportOf(row)?.findings
                            .filter(finding => finding.decision === 'human_review')
                            .map(finding => policies[finding.policy] || '需人工核对')
                            .join('、') || reportOf(row)?.review_reason || '—'}
                        </td>
                        <td>
                          {row.status === 'pending_review' && (
                            <Link className="link" to={`/review/${row.audit_id}`}>复核 →</Link>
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
      {rows?.length === 0 && <Empty text="目前没有审核单据。" />}
    </>
  )
}
