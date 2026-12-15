// 复核助手面板展示只读参考资料，结论仍由复核员决定。
import { useState } from 'react'
import { api, type AssistantAnswer } from '../api'
import { toolLabels } from '../labels'
import { t } from '../i18n'

export function AssistantPanel({ auditId, onError }: {
  auditId: string
  onError: (message: string) => void
}) {
  const [question, setQuestion] = useState('')
  const [answer, setAnswer] = useState<AssistantAnswer | null>(null)

  async function ask() {
    if (!question.trim()) return
    try {
      setAnswer(await api.assistant(auditId, question.trim()))
      onError('')
    } catch (error) {
      onError((error as Error).message)
    }
  }

  return (
    <section className="card">
      <h2>{t('复核助手', 'Review assistant')}</h2>
      <div className="row">
        <input
          className="search assistant-input"
          aria-label={t('向复核助手提问', 'Ask the review assistant')}
          placeholder={t('输入需要核对的问题', 'e.g. Has this employee claimed similar meals before?')}
          value={question}
          onChange={event => setQuestion(event.target.value)}
          onKeyDown={event => { if (event.key === 'Enter') void ask() }}
        />
        <button className="button" onClick={ask}>{t('提问', 'Ask')}</button>
      </div>
      {answer && (
        <div className="notice assistant-result">
          <p>{answer.answer}</p>
          <details>
            <summary>{t('查阅资料', 'What the assistant looked up')}</summary>
            {answer.steps.map((step, index) => (
              <p key={index}>
                <strong>{toolLabels[step.tool] || t('资料查询', 'Lookup')}</strong>{t('：', ': ')}{step.result}
              </p>
            ))}
          </details>
        </div>
      )}
      <p className="muted assistant-note">{t('仅供参考，结论由复核员决定。', 'For reference only; the reviewer makes the decision.')}</p>
    </section>
  )
}
