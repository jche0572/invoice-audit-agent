// 界面文案集中映射内部字段、状态、制度和助手工具名称。
import type { Report } from './api'

export const decisions: Record<string, string> = {
  approve: '通过', reject: '驳回', human_review: '待人工复核',
}
export const statuses: Record<string, string> = {
  pending_review: '待复核', done: '已完成',
}
export const fields: Record<string, string> = {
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
export const readings: Record<string, string> = {
  invoice_no_large: '票面大号',
  invoice_no_small: '票面小号',
  total_amount_lowercase: '小写金额',
  total_amount_uppercase: '大写金额',
  uppercase_converted: '大写金额（换算）',
  text_rule: '票面文字',
}
export const policies: Record<string, string> = {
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
export const reviewReasons: Record<string, string> = {
  P07: '打车费超过单张标准，需要补充行程说明',
  P10: '费用类别和发票内容对不上',
  P11: '报销金额较大，需要财务确认',
  P12: '填写的发票号码和发票上的不一致',
  P13: '发票上有需要核实的备注文字',
  P14: '发票上的号码或金额没能确认读对',
}
export const toolLabels: Record<string, string> = {
  get_report: '查本单报告',
  employee_history: '查员工历史',
  similar_reviews: '查同类复核案例',
  get_policy: '查制度原文',
}
export const displayDecision = (value?: string | null) => decisions[value || ''] || '待确认'
export const displayStatus = (value?: string | null) => statuses[value || ''] || '待确认'
const reviewReasonText = (policy: string) =>
  reviewReasons[policy] || '需要财务对照发票原件确认'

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
