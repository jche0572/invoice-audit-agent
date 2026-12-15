// 提交页先识别发票字段，再让员工补充报销信息并查看审核结果。
import { useEffect, useRef, useState } from 'react'
import { UploadCloud } from 'lucide-react'
import { api, type Audit, type Invoice, type Sample } from '../api'
import { EmployeeResult, ErrorBox, reportOf } from '../components'
import { fields } from '../labels'
import { formatAmount, formatField, isAmountField } from '../format'
import { CATEGORIES, categoryLabel, t } from '../i18n'

export function SubmitPage({ employee, department }: { employee: string; department: string }) {
  const fileInput = useRef<HTMLInputElement>(null)
  const [file, setFile] = useState<File | null>(null)
  const [previewUrl, setPreviewUrl] = useState('')
  const [invoice, setInvoice] = useState<Invoice | null>(null)
  const [recognizing, setRecognizing] = useState(false)
  const [message, setMessage] = useState('')
  const [reason, setReason] = useState<'busy' | 'unavailable' | 'unreadable' | null>(null)
  const [error, setError] = useState('')
  const [drag, setDrag] = useState(false)
  const [category, setCategory] = useState('餐饮')
  const [amount, setAmount] = useState('')
  const [invoiceNo, setInvoiceNo] = useState('')
  const [attendees, setAttendees] = useState('')
  const [city, setCity] = useState('')
  const [nights, setNights] = useState('')
  const [submitDate, setSubmitDate] = useState(new Date().toLocaleDateString('en-CA'))
  const [claimId, setClaimId] = useState(() => `BX${Date.now()}`)
  const [busy, setBusy] = useState(false)
  const [result, setResult] = useState<Audit | null>(null)
  const [sampleIndex, setSampleIndex] = useState(0)
  const [loadingSample, setLoadingSample] = useState(false)
  const resultReport = result ? reportOf(result) : null

  useEffect(() => {
    if (!file) {
      setPreviewUrl('')
      return
    }
    const url = URL.createObjectURL(file)
    setPreviewUrl(url)
    return () => URL.revokeObjectURL(url)
  }, [file])

  // 演示：载入一张样例发票，并按样例报销单带出类别、金额等信息（含故意出错的样例）。
  async function trySample() {
    setLoadingSample(true)
    setError('')
    try {
      const samples = await api.samples()
      if (samples.length === 0) throw new Error(t('暂无样例发票。', 'No sample invoices are available.'))
      const sample: Sample = samples[sampleIndex % samples.length]
      setSampleIndex(index => index + 1)
      const next = await api.sampleFile(sample)
      setCategory(sample.category)
      setAttendees(sample.attendees ? String(sample.attendees) : '')
      setCity(sample.city || '')
      setNights(sample.nights ? String(sample.nights) : '')
      setSubmitDate(sample.submit_date)
      await choose(next)
      // 识别会用票面值填金额和号码；样例按报销单原样填写，才能复现金额或号码填错的情况。
      setAmount(formatAmount(sample.claim_amount))
      setInvoiceNo(sample.invoice_no)
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setLoadingSample(false)
    }
  }

  async function choose(next: File | null) {
    if (!next) return
    setError('')
    setMessage('')
    setReason(null)
    setInvoice(null)
    setResult(null)
    setFile(null)
    if (!['application/pdf', 'image/jpeg', 'image/png'].includes(next.type)) {
      setError(t('请上传 PDF、JPG 或 PNG 发票。', 'Please upload the invoice as a PDF, JPG or PNG.'))
      return
    }
    if (next.size > 10 * 1024 * 1024) {
      setError(t('单个文件不能超过 10MB。', 'Each file must be 10 MB or smaller.'))
      return
    }
    setFile(next)
    await recognize(next)
  }

  async function recognize(next: File) {
    setRecognizing(true)
    setError('')
    try {
      const response = await api.extract(next)
      setInvoice(response.invoice)
      setMessage(response.message)
      setReason(response.reason)
      if (response.invoice) {
        setAmount(formatAmount(response.invoice.total_amount))
        setInvoiceNo(response.invoice.invoice_no)
      }
    } catch (caught) {
      setMessage((caught as Error).message)
      setReason(null)
    } finally {
      setRecognizing(false)
    }
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault()
    if (!file) {
      setError(t('请先上传发票。', 'Please upload an invoice first.'))
      return
    }
    if (!invoiceNo.trim()) {
      setError(t('请填写发票号码后提交。', 'Please enter the invoice number before submitting.'))
      return
    }
    setBusy(true)
    setError('')
    try {
      const audit = await api.submit({
        claim_id: claimId,
        employee,
        department,
        submit_date: submitDate,
        category,
        claim_amount: Number(amount),
        invoice_no: invoiceNo,
        attendees: category === '餐饮' ? Number(attendees) || null : null,
        city: category === '住宿' ? city || null : null,
        nights: category === '住宿' ? Number(nights) || null : null,
      }, file)
      setResult(audit)
      // 提交成功后立即换新编号，直接换发票再提交也不会重复使用同一编号。
      setClaimId(`BX${Date.now()}`)
    } catch (caught) {
      setError((caught as Error).message)
    } finally {
      setBusy(false)
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <div className="eyebrow">{t('员工报销', 'Employee')}</div>
          <h1>{t('提交报销', 'Submit a claim')}</h1>
          <p className="muted">{t('上传发票后核对识别结果，补充报销信息即可提交。', 'Upload an invoice, check what was read, add the claim details and submit.')}</p>
        </div>
      </div>
      <ErrorBox message={error} />
      <form onSubmit={submit}>
        <section className="card">
          <div className="spread">
            <h2>{t('01　上传发票', '01  Upload the invoice')}</h2>
            <button
              className="button secondary small"
              type="button"
              disabled={loadingSample || recognizing || busy}
              onClick={() => void trySample()}
            >
              {loadingSample ? t('正在载入样例…', 'Loading sample…') : t('用样例发票试试', 'Try a sample invoice')}
            </button>
          </div>
          <input
            ref={fileInput}
            id="invoice-file"
            className="invoice-input"
            type="file"
            accept="application/pdf,image/jpeg,image/png"
            onChange={event => {
              const next = event.target.files?.[0] || null
              event.target.value = ''
              void choose(next)
            }}
          />
          <div className={file ? 'invoice-layout' : ''}>
            <div>
              {file ? (
                <>
                  <div className="spread invoice-file">
                    <span>{file.name}</span>
                    <button className="button secondary small" type="button" onClick={() => fileInput.current?.click()}>
                      {t('更换发票', 'Change invoice')}
                    </button>
                  </div>
                  {previewUrl && (file.type === 'application/pdf' ? (
                    <iframe title={t('发票预览', 'Invoice preview')} src={`${previewUrl}#page=1&view=FitH&toolbar=0`} />
                  ) : (
                    <img src={previewUrl} alt={t('发票预览', 'Invoice preview')} />
                  ))}
                </>
              ) : (
                <label
                  htmlFor="invoice-file"
                  className={`drop ${drag ? 'drag' : ''}`}
                  onDragOver={event => { event.preventDefault(); setDrag(true) }}
                  onDragLeave={() => setDrag(false)}
                  onDrop={event => {
                    event.preventDefault()
                    setDrag(false)
                    void choose(event.dataTransfer.files[0])
                  }}
                >
                  <UploadCloud size={27} />
                  <span>{t('拖拽到这里，或点击选择文件', 'Drag the invoice here, or click to choose a file')}</span>
                  <span className="muted">{t('PDF、JPG、PNG · 单文件不超过 10MB', 'PDF, JPG or PNG · up to 10 MB')}</span>
                </label>
              )}
            </div>
            <div>
              {recognizing && <p className="notice" role="status">{t('正在识别发票字段…', 'Reading the invoice…')}</p>}
              {message && <p className="notice">{message}{reason === 'busy' && file && (
                <button type="button" disabled={recognizing} onClick={() => void recognize(file)}>{t('重新识别', 'Read again')}</button>
              )}</p>}
              {invoice && (
                <>
                  <h3>{t('识别出的发票字段', 'Fields read from the invoice')}</h3>
                  <div className="values">
                    {Object.entries(fields).map(([key, label]) => (
                      <div className="value" key={key}>
                        <label>{label}</label>
                        <strong className={key === 'invoice_no' ? 'mono' : isAmountField(key) ? 'money' : ''}>
                          {formatField(key, invoice[key as keyof Invoice])}
                        </strong>
                      </div>
                    ))}
                  </div>
                </>
              )}
            </div>
          </div>
        </section>
        <section className="card">
          <h2>{t('02　补充报销信息', '02  Claim details')}</h2>
          <div className="grid">
            <label className="field">{t('报销单编号', 'Claim ID')}<input value={claimId} readOnly /></label>
            <label className="field">
              {t('提交日期', 'Submission date')}
              <input
                type="date"
                value={submitDate}
                onChange={event => setSubmitDate(event.target.value)}
                required
              />
            </label>
            <label className="field">{t('员工', 'Employee')}<input value={employee} readOnly /></label>
            <label className="field">{t('部门', 'Department')}<input value={department} readOnly /></label>
            <label className="field">
              {t('费用类别', 'Expense category')}
              <select value={category} onChange={event => setCategory(event.target.value)}>
                {CATEGORIES.map(item => (
                  <option key={item} value={item}>{categoryLabel(item)}</option>
                ))}
              </select>
            </label>
            <label className="field">
              {t('报销金额（元）', 'Claim amount (AUD)')}
              <input
                aria-label={t('报销金额', 'Claim amount')}
                type="number"
                min="0"
                step="0.01"
                value={amount}
                onChange={event => setAmount(event.target.value)}
                onBlur={() => { if (amount) setAmount(formatAmount(amount)) }}
                required
              />
            </label>
            <label className="field">
              {t('发票号码', 'Invoice number')}
              <input
                className="mono"
                value={invoiceNo}
                onChange={event => setInvoiceNo(event.target.value)}
                required
              />
            </label>
            {category === '餐饮' && (
              <label className="field">
                {t('就餐人数', 'Attendees')}
                <input
                  type="number"
                  min="1"
                  value={attendees}
                  onChange={event => setAttendees(event.target.value)}
                />
              </label>
            )}
            {category === '住宿' && (
              <>
                <label className="field">
                  {t('入住城市', 'City')}<input value={city} onChange={event => setCity(event.target.value)} />
                </label>
                <label className="field">
                  {t('入住晚数', 'Nights')}
                  <input
                    type="number"
                    min="1"
                    value={nights}
                    onChange={event => setNights(event.target.value)}
                  />
                </label>
              </>
            )}
          </div>
          <div className="right submit-actions">
            <button className="button" disabled={busy || recognizing}>
              {busy ? t('正在提交…', 'Submitting…') : t('提交审核', 'Submit for audit')}
            </button>
          </div>
        </section>
      </form>
      {result && (
        <section className="card">
          <h2>{t('审核结果', 'Audit result')} · {result.claim_id}</h2>
          {resultReport && <EmployeeResult report={resultReport} />}
          <button
            className="button secondary"
            onClick={() => {
              setResult(null)
              setFile(null)
              setInvoice(null)
              setAmount('')
              setInvoiceNo('')
              setClaimId(`BX${Date.now()}`)
            }}
          >{t('提交下一张', 'Submit another')}</button>
        </section>
      )}
      <p className="muted">
        {t('没有发票？点上方「用样例发票试试」，会载入一张虚构样例并带出报销信息，其中有些样例故意填错，用来演示驳回和转人工。',
          'No invoice handy? Click \u201cTry a sample invoice\u201d above. It loads a fictional sample with its claim details; some samples contain deliberate mistakes to show rejections and human review.')}
      </p>
    </>
  )
}
