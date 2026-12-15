// 界面语言在构建时由 VITE_APP_LANG 决定（Docker 构建参数 APP_LANG=en 时为英文版），默认中文。
const lang = String(import.meta.env.VITE_APP_LANG ?? 'zh').trim().toLowerCase()

export const IS_EN = lang.startsWith('en')

/** 按当前语言返回中文或英文文案。 */
export const t = (zh: string, en: string) => (IS_EN ? en : zh)

/** 日期时间的显示区域：英文版按澳洲习惯。 */
export const LOCALE = IS_EN ? 'en-AU' : 'zh-CN'

/** 列表金额前的币种符号。 */
export const CURRENCY = IS_EN ? '$' : '¥ '

// 报销类别的内部值保持中文，与后端枚举一致；英文版只翻译显示。
export const CATEGORIES = ['餐饮', '住宿', '交通', '办公用品'] as const
const CATEGORY_EN: Record<string, string> = {
  餐饮: 'Meals', 住宿: 'Accommodation', 交通: 'Transport', 办公用品: 'Office supplies',
}
export const categoryLabel = (value: string) => (IS_EN ? CATEGORY_EN[value] || value : value)
