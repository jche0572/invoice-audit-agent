import { expect, test } from 'vitest'
import { formatAmount, formatField } from './format'

test('金额统一显示两位小数，税率显示百分比', () => {
  expect(formatAmount(106)).toBe('106.00')
  expect(formatAmount(null)).toBe('—')
  for (const field of ['pre_tax_amount', 'tax_amount', 'total_amount', 'claim_amount']) {
    expect(formatField(field, '3495')).toBe('3495.00')
  }
  expect(formatField('tax_rate', 0.13)).toBe('13%')
  expect(formatField('tax_rate', 0.06)).toBe('6%')
  expect(formatField('tax_rate', 0.17)).toBe('17%')
  expect(formatField('total_amount', '壹佰元整')).toBe('壹佰元整')
  expect(formatField('invoice_no', '00123456')).toBe('00123456')
})
