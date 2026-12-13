// 复核操作栏收集意见，并提交人工通过或驳回决定。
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
        复核意见
        <textarea
          value={comment}
          onChange={event => onComment(event.target.value)}
          placeholder="写明核对依据与处理意见"
        />
      </label>
      {selfReview && <p className="error">不能复核自己提交的单据。</p>}
      <div className="row decision-actions">
        <button
          className="button"
          disabled={selfReview || busy}
          onClick={() => onReview('approve')}
        >
          通过 · Ctrl/⌘+Enter
        </button>
        <button
          className="button danger"
          disabled={selfReview || busy}
          onClick={() => onReview('reject')}
        >
          驳回 · Ctrl/⌘+Shift+Enter
        </button>
      </div>
    </div>
  )
}
