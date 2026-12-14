// 提交页先识别发票字段，再让员工补充报销信息并查看审核结果。
import { useEffect, useRef, useState } from 'react'
import { UploadCloud } from 'lucide-react'
import { api, type Audit, type Invoice } from '../api'
import { EmployeeResult, ErrorBox, reportOf } from '../components'
import { fields } from '../labels'
import { formatAmount, formatField, isAmountField } from '../format'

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

  async function choose(next: File | null) {
    if (!next) return
    setError('')
    setMessage('')
    setReason(null)
    setInvoice(null)
    setResult(null)
    setFile(null)
    if (!['application/pdf', 'image/jpeg', 'image/png'].includes(next.type)) {
      setError('请上传 PDF、JPG 或 PNG 发票。')
      return
    }
    if (next.size > 10 * 1024 * 1024) {
      setError('单个文件不能超过 10MB。')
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
      setError('请先上传发票。')
      return
    }
    if (!invoiceNo.trim()) {
      setError('请填写发票号码后提交。')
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
          <div className="eyebrow">员工报销</div>
          <h1>提交报销</h1>
          <p className="muted">上传发票后核对识别结果，补充报销信息即可提交。</p>
        </div>
      </div>
      <ErrorBox message={error} />
      <form onSubmit={submit}>
        <section className="card">
          <h2>01　上传发票</h2>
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
                      更换发票
                    </button>
                  </div>
                  {previewUrl && (file.type === 'application/pdf' ? (
                    <iframe title="发票预览" src={`${previewUrl}#page=1&view=FitH&toolbar=0`} />
                  ) : (
                    <img src={previewUrl} alt="发票预览" />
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
                  <span>拖拽到这里，或点击选择文件</span>
                  <span className="muted">PDF、JPG、PNG · 单文件不超过 10MB</span>
                </label>
              )}
            </div>
            <div>
              {recognizing && <p className="notice" role="status">正在识别发票字段…</p>}
              {message && <p className="notice">{message}{reason === 'busy' && file && (
                <button type="button" disabled={recognizing} onClick={() => void recognize(file)}>重新识别</button>
              )}</p>}
              {invoice && (
                <>
                  <h3>识别出的发票字段</h3>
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
          <h2>02　补充报销信息</h2>
          <div className="grid">
            <label className="field">报销单编号<input value={claimId} readOnly /></label>
            <label className="field">
              提交日期
              <input
                type="date"
                value={submitDate}
                onChange={event => setSubmitDate(event.target.value)}
                required
              />
            </label>
            <label className="field">员工<input value={employee} readOnly /></label>
            <label className="field">部门<input value={department} readOnly /></label>
            <label className="field">
              费用类别
              <select value={category} onChange={event => setCategory(event.target.value)}>
                {['餐饮', '住宿', '交通', '办公用品'].map(item => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </label>
            <label className="field">
              报销金额（元）
              <input
                aria-label="报销金额"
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
              发票号码
              <input
                className="mono"
                value={invoiceNo}
                onChange={event => setInvoiceNo(event.target.value)}
                required
              />
            </label>
            {category === '餐饮' && (
              <label className="field">
                就餐人数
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
                  入住城市<input value={city} onChange={event => setCity(event.target.value)} />
                </label>
                <label className="field">
                  入住晚数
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
              {busy ? '正在提交…' : '提交审核'}
            </button>
          </div>
        </section>
      </form>
      {result && (
        <section className="card">
          <h2>审核结果 · {result.claim_id}</h2>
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
          >提交下一张</button>
        </section>
      )}
      <p className="muted">
        用样例发票试一试：可从项目 data/generated/invoices 选择 PDF 上传。
      </p>
    </>
  )
}
