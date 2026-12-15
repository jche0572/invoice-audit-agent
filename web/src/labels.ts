// 界面文案集中映射内部字段、状态、制度和助手工具名称。
import type { Report } from './api'
import { IS_EN, t } from './i18n'

export const decisions: Record<string, string> = {
  approve: t('通过', 'Approved'),
  reject: t('驳回', 'Rejected'),
  human_review: t('待人工复核', 'Needs review'),
}
export const statuses: Record<string, string> = {
  pending_review: t('待复核', 'Pending review'), done: t('已完成', 'Done'),
}
export const fields: Record<string, string> = IS_EN ? {
  invoice_no: 'Invoice number',
  issue_date: 'Invoice date',
  seller: 'Supplier',
  buyer: 'Bill to',
  item: 'Description',
  pre_tax_amount: 'Amount excl. GST',
  tax_rate: 'GST rate',
  tax_amount: 'GST',
  total_amount: 'Total incl. GST',
} : {
  invoice_no: '发票号码',
  issue_date: '开票日期',
  seller: '销售方',
  buyer: '购买方',
  item: '项目名称',
  pre_tax_amount: '不含税金额',
  tax_rate: '税率',
  tax_amount: '税额',
  total_amount: '价税合计',
}
export const readings: Record<string, string> = IS_EN ? {
  invoice_no_large: 'Second read',
  invoice_no_small: 'Small print',
  total_amount_lowercase: 'Second read',
  total_amount_uppercase: 'Amount in words',
  uppercase_converted: 'Words (converted)',
  text_rule: 'Invoice text',
} : {
  invoice_no_large: '票面大号',
  invoice_no_small: '票面小号',
  total_amount_lowercase: '小写金额',
  total_amount_uppercase: '大写金额',
  uppercase_converted: '大写金额（换算）',
  text_rule: '票面文字',
}
export const policies: Record<string, string> = IS_EN ? {
  P01: 'Submission deadline',
  P02: 'Duplicate claim',
  P03: 'Claim amount check',
  P04: 'Invoice arithmetic',
  P05: 'Meals limit',
  P06: 'Accommodation limit',
  P07: 'Transport limit',
  P08: 'Office supplies limit',
  P09: 'Non-reimbursable item',
  P10: 'Category check',
  P11: 'Large claim',
  P12: 'Invoice number check',
  P13: 'Invoice text check',
  P14: 'Key fields don’t match',
} : {
  P01: '提交期限',
  P02: '重复报销',
  P03: '报销金额核对',
  P04: '发票金额核对',
  P05: '餐饮标准',
  P06: '住宿标准',
  P07: '交通标准',
  P08: '办公用品标准',
  P09: '不可报销项目',
  P10: '费用类别核对',
  P11: '大额报销',
  P12: '发票号码核对',
  P13: '发票内容核对',
  P14: '关键字段核对不一致',
}
export const reviewReasons: Record<string, string> = IS_EN ? {
  P07: 'The taxi fare is over the single-trip limit, so a trip explanation is needed',
  P10: 'The expense category doesn’t match what the invoice is for',
  P11: 'The claim is large, so Finance needs to confirm it',
  P12: 'The invoice number you entered doesn’t match the one on the invoice',
  P13: 'The invoice has a note that needs checking',
  P14: 'We couldn’t confirm the invoice number or total were read correctly',
} : {
  P07: '打车费超过单张标准，需要补充行程说明',
  P10: '费用类别和发票内容对不上',
  P11: '报销金额较大，需要财务确认',
  P12: '填写的发票号码和发票上的不一致',
  P13: '发票上有需要核实的备注文字',
  P14: '发票上的号码或金额没能确认读对',
}
export const toolLabels: Record<string, string> = IS_EN ? {
  get_report: 'This claim’s report',
  employee_history: 'Employee history',
  similar_reviews: 'Similar reviewed cases',
  get_policy: 'Policy text',
} : {
  get_report: '查本单报告',
  employee_history: '查员工历史',
  similar_reviews: '查同类复核案例',
  get_policy: '查制度原文',
}
export const displayDecision = (value?: string | null) => decisions[value || ''] || t('待确认', 'Pending')
export const displayStatus = (value?: string | null) => statuses[value || ''] || t('待确认', 'Pending')
const reviewReasonText = (policy: string) =>
  reviewReasons[policy] || t('需要财务对照发票原件确认', 'Finance needs to check it against the original invoice')

export function reviewReasonTexts(report: Report): string[] {
  return [...new Set(report.findings
    .filter(finding => finding.decision === 'human_review')
    .map(finding => reviewReasonText(finding.policy)))]
}

export function employeeReasons(report: Report): string[] {
  const reasons = [...new Set(report.findings
    .filter(finding => finding.decision === 'human_review' || finding.decision === 'reject')
    .map(finding => finding.decision === 'human_review'
      ? reviewReasonText(finding.policy)
      : finding.message))]
  if (reasons.length === 0 && report.decision === 'human_review' && report.review_reason) {
    return [report.review_reason]
  }
  return reasons
}
