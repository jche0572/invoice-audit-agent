// 原件查看器用 GET 响应类型选择图片或 PDF，并以容器宽度为缩放基准。
import { useEffect, useRef, useState } from 'react'
import { t } from '../i18n'

export function InvoiceViewer({ id }: { id: string }) {
  const [source, setSource] = useState('')
  const [fileType, setFileType] = useState<'pdf' | 'image'>('pdf')
  const [zoom, setZoom] = useState(1)
  const [rotation, setRotation] = useState(0)
  const [imageRatio, setImageRatio] = useState(1)
  const [viewerRatio, setViewerRatio] = useState(1)
  const [viewerWidth, setViewerWidth] = useState(0)
  const body = useRef<HTMLDivElement>(null)
  const pdfSource = `${source}#page=1&${zoom === 1
    ? 'view=FitH' : `zoom=${Math.round(zoom * 100)}`}`

  useEffect(() => {
    if (!body.current || typeof ResizeObserver === 'undefined') return
    const observer = new ResizeObserver(([entry]) => {
      setViewerRatio(entry.contentRect.width / entry.contentRect.height)
      setViewerWidth(entry.contentRect.width)
    })
    observer.observe(body.current)
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    const controller = new AbortController()
    let objectUrl = ''
    setSource('')
    setZoom(1)
    setRotation(0)
    // 一次 GET 同时取得内容和类型，避免额外 HEAD 请求在控制台留下 404。
    fetch(`/audits/${encodeURIComponent(id)}/invoice`, { signal: controller.signal })
      .then(response => {
        if (!response.ok) throw new Error(t('无法加载发票原件', 'Couldn\u2019t load the original invoice'))
        setFileType(response.headers.get('content-type')?.startsWith('image/') ? 'image' : 'pdf')
        return response.blob()
      })
      .then(blob => {
        if (controller.signal.aborted) return
        objectUrl = URL.createObjectURL(blob)
        setSource(objectUrl)
      })
      .catch(() => { if (!controller.signal.aborted) setSource('') })
    return () => {
      controller.abort()
      if (objectUrl) URL.revokeObjectURL(objectUrl)
    }
  }, [id])

  return (
    <section className="card viewer">
      <div className="spread viewer-heading">
        <h2>{t('发票原件', 'Original invoice')}</h2>
        <div className="row viewer-tools">
          <button
            className="button secondary small"
            onClick={() => setZoom(value => Math.max(0.5, value - 0.2))}
            aria-label={t('缩小', 'Zoom out')}
          >−</button>
          <button
            className="button secondary small"
            onClick={() => setZoom(value => Math.min(3, value + 0.2))}
            aria-label={t('放大', 'Zoom in')}
          >＋</button>
          <button className="button secondary small" onClick={() => setZoom(1)}>
            {t('适应宽度', 'Fit width')}
          </button>
          <button
            className="button secondary small"
            onClick={() => setRotation(value => value + 90)}
          >{t('旋转 90°', 'Rotate 90°')}</button>
          {source && (
            <a className="button secondary small" href={source} target="_blank" rel="noreferrer">
              {t('新窗口打开', 'Open in new tab')}
            </a>
          )}
        </div>
      </div>
      <div className="viewer-body" ref={body}>
        {source && (fileType === 'image' ? (
          <img
            alt={t('发票原件', 'Original invoice')}
            src={source}
            onLoad={event => setImageRatio(
              event.currentTarget.naturalWidth / event.currentTarget.naturalHeight,
            )}
            style={{
              width: `${zoom * (rotation % 180 ? Math.min(1, imageRatio) : 1) * 100}%`,
              transform: `rotate(${rotation}deg)`,
              marginTop: rotation % 180
                ? Math.max(0, viewerWidth * zoom * Math.min(1, imageRatio) *
                  (1 - 1 / imageRatio) / 2)
                : 0,
            }}
          />
        ) : (
          <iframe
            key={pdfSource}
            title={t('发票原件', 'Original invoice')}
            src={pdfSource}
            style={{
              transform: `rotate(${rotation}deg) scale(${rotation % 180
                ? Math.min(1, viewerRatio) : 1})`,
            }}
          />
        ))}
      </div>
    </section>
  )
}
