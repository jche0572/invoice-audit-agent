// 人工复核页汇总证据、原件和操作，并对已完成单据展示只读留痕。
import { useCallback, useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, type Audit } from '../api'
import { Badge, Empty, ErrorBox, Loading, reportOf } from '../components'
import { reviewReasonTexts } from '../labels'
import { AssistantPanel } from '../review/AssistantPanel'
import { CrosscheckCard } from '../review/CrosscheckCard'
import { DecisionBar } from '../review/DecisionBar'
import { FindingsCard } from '../review/FindingsCard'
import { InvoiceFieldsCard } from '../review/InvoiceFieldsCard'
import { InvoiceViewer } from '../review/InvoiceViewer'

export function ReviewPage({ reviewer }: { reviewer: string }) {
  const { auditId = '' } = useParams()
  const navigate = useNavigate()
  const [audit, setAudit] = useState<Audit | null>(null)
  const [pending, setPending] = useState<Audit[]>([])
  const [corrected, setCorrected] = useState<Record<string, string>>({})
  const [comment, setComment] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    let active = true
    setAudit(null)
    setError('')
    setCorrected({})
    // 换单时清空意见，防止上一张的复核意见被误提交到下一张。
    setComment('')
    Promise.all([api.get(auditId), api.list({ status: 'pending_review' }), api.corrections()])
      .then(([one, list, corrections]) => {
        if (!active) return
        setAudit(one)
        setPending(list)
        setCorrected(Object.fromEntries(
          corrections.filter(row => row.audit_id === auditId)
            .map(row => [row.field, row.corrected_value]),
        ))
      })
      .catch(caught => { if (active) setError(caught.message) })
    return () => { active = false }
  }, [auditId])

  const index = pending.findIndex(row => row.audit_id === auditId)
  const report = audit ? reportOf(audit) : null
  const plainReasons = report ? reviewReasonTexts(report) : []
  const selfReview = audit?.employee === reviewer
  // 服务端状态是最终依据；旧列表中残留的单据也不能继续操作。
  const canReview = audit?.status === 'pending_review' && index >= 0

  const correct = useCallback(async (field: string, value: string) => {
    if (!canReview) return
    try {
      await api.correct(auditId, reviewer, field, value)
      setCorrected(old => ({ ...old, [field]: value }))
      setError('')
    } catch (caught) {
      setError((caught as Error).message)
    }
  }, [auditId, reviewer, canReview])

  const review = useCallback(async (decision: 'approve' | 'reject') => {
    if (!canReview || selfReview || busy) return
    if (!comment.trim()) {
      setError('请先填写复核意见。')
      return
    }
    setBusy(true)
    setError('')
    try {
      await api.review(auditId, reviewer, decision, comment)
      const next = pending.find(row => row.audit_id !== auditId)
      navigate(next ? `/review/${next.audit_id}` : '/workbench')
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }, [canReview, selfReview, busy, comment, auditId, reviewer, pending, navigate])

  useEffect(() => {
    function key(event: KeyboardEvent) {
      if ((event.ctrlKey || event.metaKey) && event.key === 'Enter') {
        event.preventDefault()
        void review(event.shiftKey ? 'reject' : 'approve')
      }
    }
    window.addEventListener('keydown', key)
    return () => window.removeEventListener('keydown', key)
  }, [review])

  return (
    <>
      <div className="page-head">
        <div>
          <Link className="link" to="/workbench">← 返回工作台</Link>
          <div className="eyebrow review-eyebrow">财务复核</div>
          <h1>{audit?.claim_id || '复核单据'}</h1>
          <div className="row">
            <span>{audit?.employee || '—'}</span>
            <Badge value={audit?.status} />
            {canReview ? (
              <span className="muted">第 {index + 1} / {pending.length} 张</span>
            ) : audit?.status === 'done' ? <span className="muted">已完成</span> : null}
          </div>
        </div>
        {canReview && (
          <div className="row">
            <button
              className="button secondary"
              disabled={index <= 0}
              onClick={() => navigate(`/review/${pending[index - 1].audit_id}`)}
            >上一张</button>
            <button
              className="button secondary"
              disabled={index >= pending.length - 1}
              onClick={() => navigate(`/review/${pending[index + 1].audit_id}`)}
            >下一张</button>
          </div>
        )}
      </div>
      <ErrorBox message={error} />
      {!audit ? (
        error ? <Empty text="无法载入这张单据。" /> : <Loading />
      ) : !report ? (
        <Empty text="暂无审核报告。" />
      ) : (
        <div className="review-layout">
          <div>
            <section className="card">
              <h2>系统建议结论</h2>
              <p><Badge value={report.decision} /></p>
              <p>{report.summary}</p>
              {plainReasons.length ? (
                <p className="notice">转人工原因：{plainReasons.join('；')}</p>
              ) : report.review_reason && (
                <p className="notice">需人工复核：{report.review_reason}</p>
              )}
            </section>
            {audit.status === 'done' && (
              <section className="card">
                <h2>复核记录</h2>
                {report.review ? (
                  <div>
                    <p>复核人：{report.review.reviewer}</p>
                    <p>决定：<Badge value={report.review.decision} /></p>
                    <p>意见：{report.review.comment}</p>
                    <p>时间：{new Date(report.review.reviewed_at).toLocaleString('zh-CN')}</p>
                  </div>
                ) : <p className="muted">该单据无人工复核记录。</p>}
              </section>
            )}
            {report.crosscheck && (
              <CrosscheckCard
                data={report.crosscheck}
                corrected={corrected}
                onCorrect={correct}
                readOnly={!canReview}
              />
            )}
            <InvoiceFieldsCard
              invoice={report.extraction.invoice}
              corrected={corrected}
              onCorrect={correct}
              readOnly={!canReview}
            />
            <FindingsCard report={report} />
            <AssistantPanel auditId={auditId} onError={setError} />
            {canReview && (
              <DecisionBar
                comment={comment}
                onComment={setComment}
                onReview={review}
                selfReview={selfReview}
                busy={busy}
              />
            )}
          </div>
          <InvoiceViewer id={auditId} />
        </div>
      )}
    </>
  )
}
