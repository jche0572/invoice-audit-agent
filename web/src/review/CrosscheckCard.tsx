// 关键字段卡片并排展示两次读数，供复核员核对和采纳。
import type { Comparison } from '../api'
import { fields, readings } from '../labels'
import { formatField, isAmountField } from '../format'
import { t } from '../i18n'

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
      <h2>{t('关键字段核对', 'Key-field cross-check')}</h2>
      {entries.map(([field, comparison]) => (
        <div
          className={`compare ${comparison.consistent !== true ? 'flag' : ''}`}
          key={field}
        >
          <div className="spread">
            <strong>{fields[field] || t('关键字段', 'Key field')}</strong>
            <span className="muted">
              {comparison.consistent === false
                ? t('读数不一致', 'Readings differ')
                : comparison.cannot_verify ? t('无法完整核对', 'Couldn\u2019t fully verify') : t('读数一致', 'Readings match')}
            </span>
          </div>
          <div className="compare-values">
            <div className="read">
              <label>{t('首次识别', 'First read')}</label>
              <strong className={isAmountField(field) ? 'money' : 'mono'}>
                {formatField(field, comparison.first)}
              </strong>
            </div>
            {Object.entries(comparison.second).map(([source, value]) => (
              <div
                className={`read ${comparison.checks[source] === false ? 'bad' : ''}`}
                key={source}
              >
                <label>{readings[source] || t('票面读数', 'Reading')}</label>
                <strong className={isAmountField(field) && source !== 'total_amount_uppercase' ? 'money' : 'mono'}>
                  {formatField(field, value)}
                </strong>
                {!readOnly && value !== '' &&
                  (field !== 'total_amount' || source !== 'total_amount_uppercase') && (
                    <div>
                      <button className="link" onClick={() => onCorrect(field, String(value))}>
                        {t('采纳此值', 'Use this value')}
                      </button>
                    </div>
                  )}
              </div>
            ))}
          </div>
          {corrected[field] && <p className="muted">{t('已更正为：', 'Corrected to: ')}{formatField(field, corrected[field])}</p>}
        </div>
      ))}
    </section>
  )
}
