// 发票字段卡片展示识别结果，并允许待复核单据更正字段。
import { useState } from 'react'
import type { Invoice } from '../api'
import { fields } from '../labels'
import { formatField, isAmountField } from '../format'
import { t } from '../i18n'

type Props = {
  invoice: Invoice | null
  corrected: Record<string, string>
  onCorrect: (field: string, value: string) => void
  readOnly: boolean
}

export function InvoiceFieldsCard({ invoice, corrected, onCorrect, readOnly }: Props) {
  const [editing, setEditing] = useState('')
  const [value, setValue] = useState('')

  function save(field: string) {
    if (value.trim() && value.trim() !== String(invoice?.[field as keyof Invoice] ?? '')) {
      onCorrect(field, value.trim())
    }
    setEditing('')
  }

  return (
    <section className="card">
      <h2>{t('发票字段', 'Invoice fields')}</h2>
      <div className="table-wrap">
        <table className="table">
          <tbody>
            {Object.entries(fields).map(([field, label]) => (
              <tr key={field}>
                <th>{label}</th>
                <td>
                  {editing === field && !readOnly ? (
                    <input
                      aria-label={t(`编辑${label}`, `Edit ${label}`)}
                      autoFocus
                      value={value}
                      onChange={event => setValue(event.target.value)}
                      onBlur={() => save(field)}
                      onKeyDown={event => {
                        if (event.key === 'Enter') {
                          event.preventDefault()
                          save(field)
                        }
                      }}
                    />
                  ) : readOnly ? (
                    <span className={isAmountField(field) ? 'money' : 'mono'}>
                      {formatField(field, corrected[field] || invoice?.[field as keyof Invoice])}
                    </span>
                  ) : (
                    <button
                      className={`link ${isAmountField(field) ? 'money' : 'mono'}`}
                      onClick={() => {
                        setEditing(field)
                        // 税率输入沿用接口小数格式，避免把 13% 直接提交给数字校验。
                        setValue(corrected[field] || String(invoice?.[field as keyof Invoice] ?? ''))
                      }}
                    >
                      {formatField(field, corrected[field] || invoice?.[field as keyof Invoice])}　✎
                    </button>
                  )}
                  {corrected[field] && <span className="badge done">{t('已更正', 'Corrected')}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  )
}
