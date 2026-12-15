// 金额和税率统一按票面习惯展示，编辑时仍保留接口原值。
import { t } from './i18n'
export const isAmountField = (field: string) =>
  ['pre_tax_amount', 'tax_amount', 'total_amount', 'claim_amount'].includes(field)

export function formatAmount(value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') return '—'
  const number = Number(value)
  return Number.isFinite(number) ? number.toFixed(2) : String(value)
}

export function formatField(field: string, value: number | string | null | undefined): string {
  if (value === null || value === undefined || value === '') return t('未识别', 'Not read')
  if (field === 'tax_rate') return `${Number((Number(value) * 100).toFixed(10))}%`
  if (isAmountField(field) && /^\d+(?:\.\d+)?$/.test(String(value))) {
    return formatAmount(value)
  }
  return String(value)
}
