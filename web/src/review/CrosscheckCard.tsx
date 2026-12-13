// 关键字段卡片并排展示两次读数，供复核员核对和采纳。
import type { Comparison } from '../api'
import { fields, readings } from '../labels'
import { formatField, isAmountField } from '../format'

type Props = {
  data: Record<string, Comparison>
  corrected: Record<string, string>
  onCorrect: (field: string, value: string) => void
  readOnly: boolean
}

export function CrosscheckCard({ data, corrected, onCorrect, readOnly }: Props) {
  const entries = Object.entries(data)
  // 有差异的字段先展示，减少复核员查找异常的时间。
  entries.sort((a, b) => Number(b[1].consistent !== true) - Number(a[1].consistent !== true))

  return (
    <section className="card">
      <h2>关键字段核对</h2>
      {entries.map(([field, comparison]) => (
        <div
          className={`compare ${comparison.consistent !== true ? 'flag' : ''}`}
          key={field}
        >
          <div className="spread">
            <strong>{fields[field] || '关键字段'}</strong>
            <span className="muted">
              {comparison.consistent === false
                ? '读数不一致'
                : comparison.cannot_verify ? '无法完整核对' : '读数一致'}
            </span>
          </div>
          <div className="compare-values">
            <div className="read">
              <label>首次识别</label>
              <strong className={isAmountField(field) ? 'money' : 'mono'}>
                {formatField(field, comparison.first)}
              </strong>
            </div>
            {Object.entries(comparison.second).map(([source, value]) => (
              <div
                className={`read ${comparison.checks[source] === false ? 'bad' : ''}`}
                key={source}
              >
                <label>{readings[source] || '票面读数'}</label>
                <strong className={isAmountField(field) && source !== 'total_amount_uppercase' ? 'money' : 'mono'}>
                  {formatField(field, value)}
                </strong>
                {!readOnly && value !== '' &&
                  (field !== 'total_amount' || source !== 'total_amount_uppercase') && (
                    <div>
                      <button className="link" onClick={() => onCorrect(field, String(value))}>
                        采纳此值
                      </button>
                    </div>
                  )}
              </div>
            ))}
          </div>
          {corrected[field] && <p className="muted">已更正为：{formatField(field, corrected[field])}</p>}
        </div>
      ))}
    </section>
  )
}
