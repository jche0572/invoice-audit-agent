// 我的报销页按当前员工查询历史单据，并展开对应审核报告。
import { useEffect, useState, Fragment } from 'react'
import { api, type Audit } from '../api'
import { Badge, Empty, ErrorBox, Loading, ReportDetails, reportOf } from '../components'
import { displayDecision } from '../labels'
import { formatAmount } from '../format'
import { CURRENCY, LOCALE, t } from '../i18n'

export function MyAuditsPage({ employee }: { employee: string }) {
  const [rows, setRows] = useState<Audit[] | null>(null)
  const [error, setError] = useState('')
  const [opened, setOpened] = useState('')

  useEffect(() => {
    let active = true
    setRows(null)
    api.list({ employee })
      .then(data => { if (active) setRows(data) })
      .catch(caught => { if (active) setError(caught.message) })
    return () => { active = false }
  }, [employee])

  return (
    <>
      <div className="page-head">
        <div>
          <div className="eyebrow">{t('员工记录', 'Employee')}</div>
          <h1>{t('我的报销', 'My claims')}</h1>
          <p className="muted">{t('查看提交记录与审核理由', 'Your submitted claims and the reasons behind each decision')}</p>
        </div>
      </div>
      <ErrorBox message={error} />
      {rows === null ? (
        error ? null : <Loading />
      ) : rows.length === 0 ? (
        <Empty text={t('你还没有提交过报销。', 'You haven’t submitted any claims yet.')} />
      ) : (
        <div className="card table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th>{t('报销单编号', 'Claim ID')}</th>
                <th>{t('提交时间', 'Submitted')}</th>
                <th>{t('金额', 'Amount')}</th>
                <th>{t('状态', 'Status')}</th>
                <th>{t('结论', 'Decision')}</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {rows.map(row => (
                <Fragment key={row.audit_id}>
                  <tr
                    onClick={() => setOpened(opened === row.audit_id ? '' : row.audit_id)}
                    style={{ cursor: 'pointer' }}
                  >
                    <td className="mono">{row.claim_id}</td>
                    <td>{new Date(row.created_at).toLocaleString(LOCALE)}</td>
                    <td className="money">{CURRENCY}{formatAmount(row.claim_amount)}</td>
                    <td><Badge value={row.status} /></td>
                    <td>{displayDecision(reportOf(row)?.decision)}</td>
                    <td>{t('查看详情', 'Details')}</td>
                  </tr>
                  {opened === row.audit_id && reportOf(row) && (
                    <tr>
                      <td colSpan={6}><ReportDetails report={reportOf(row)!} /></td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  )
}
