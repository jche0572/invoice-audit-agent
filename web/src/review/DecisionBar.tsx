// 复核操作栏收集意见，并提交人工通过或驳回决定。
import { t } from '../i18n'
export function DecisionBar({ comment, onComment, onReview, selfReview, busy }: {
  comment: string
  onComment: (value: string) => void
  onReview: (decision: 'approve' | 'reject') => void
  selfReview: boolean
  busy: boolean
}) {
  return (
    <div className="action-bar">
      <label className="field">
        {t('复核意见', 'Review comment')}
        <textarea
          value={comment}
          onChange={event => onComment(event.target.value)}
          placeholder={t('写明核对依据与处理意见', 'What you checked and why you decided this way')}
        />
      </label>
      {selfReview && <p className="error">{t('不能复核自己提交的单据。', 'You can\u2019t review a claim you submitted.')}</p>}
      <div className="row decision-actions">
        <button
          className="button"
          disabled={selfReview || busy}
          onClick={() => onReview('approve')}
        >
          {t('通过', 'Approve')} · Ctrl/⌘+Enter
        </button>
        <button
          className="button danger"
          disabled={selfReview || busy}
          onClick={() => onReview('reject')}
        >
          {t('驳回', 'Reject')} · Ctrl/⌘+Shift+Enter
        </button>
      </div>
    </div>
  )
}
