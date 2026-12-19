import { useEffect, useState } from 'react'

interface DemoForm {
  demo_id: string
  title: string
  summary: string
  demo_version: number
  observation_count: number
  json_path: string
  pdf_path: string
}

export default function AdminDemoForms({ apiBase }: { apiBase: string }) {
  const [open, setOpen] = useState(false)
  const [forms, setForms] = useState<DemoForm[]>([])
  const [loading, setLoading] = useState(false)
  const [error, setError] = useState('')
  const [downloading, setDownloading] = useState<string | null>(null)

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    setLoading(true)
    setError('')
    fetch(`${apiBase}/api/admin/demo-forms`, {
      headers: { Authorization: `Bearer ${localStorage.getItem('admin_token') || ''}` },
      signal: controller.signal,
    }).then(async response => {
      if (!response.ok) throw new Error('Could not load demo forms. Check your admin session.')
      const data = await response.json() as { forms: DemoForm[] }
      if (!controller.signal.aborted) setForms(data.forms)
    }).catch(() => {
      if (!controller.signal.aborted) setError('Could not load demo forms. Check your admin session.')
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    return () => controller.abort()
  }, [open, apiBase])

  async function download(form: DemoForm, format: 'json' | 'pdf') {
    const key = `${form.demo_id}.${format}`
    setDownloading(key)
    setError('')
    try {
      const response = await fetch(`${apiBase}${format === 'json' ? form.json_path : form.pdf_path}`, {
        headers: { Authorization: `Bearer ${localStorage.getItem('admin_token') || ''}` },
      })
      if (!response.ok) throw new Error('Download failed')
      const url = URL.createObjectURL(await response.blob())
      const link = document.createElement('a')
      link.href = url
      link.download = key
      document.body.appendChild(link)
      link.click()
      link.remove()
      window.setTimeout(() => URL.revokeObjectURL(url), 1000)
    } catch {
      setError('Download failed. Try again or sign in as an administrator.')
    } finally {
      setDownloading(null)
    }
  }

  const actionStyle = {
    padding: '8px 12px', border: '1px solid #475569', background: '#334155',
    color: '#f1f5f9', borderRadius: 6, cursor: 'pointer', fontSize: 13,
  }
  return (
    <section style={{ background: '#1e293b', border: '1px solid #334155', borderRadius: 10, marginBottom: 24, padding: '16px 20px' }}>
      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 16, flexWrap: 'wrap' }}>
        <div>
          <h2 style={{ color: '#f1f5f9', margin: 0, fontSize: 17 }}>Demo inspection forms</h2>
          <p style={{ color: '#94a3b8', margin: '5px 0 0', fontSize: 13 }}>Illustrative service templates with matching JSON and printable PDFs.</p>
        </div>
        <button type="button" aria-expanded={open} onClick={() => setOpen(value => !value)} style={actionStyle}>
          {open ? 'Close library' : 'Open demo library'}
        </button>
      </div>
      {open && <div style={{ marginTop: 16 }}>
        {loading && <p role="status" style={{ color: '#94a3b8' }}>Loading templates...</p>}
        {error && <p role="alert" style={{ color: '#fca5a5' }}>{error}</p>}
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))', gap: 12 }}>
          {forms.map(form => (
            <article key={form.demo_id} style={{ background: '#0f172a', padding: 16, borderRadius: 8, display: 'flex', flexDirection: 'column' }}>
              <p style={{ margin: '0 0 7px', color: '#5eead4', fontSize: 12 }}>{form.observation_count} observations · v{form.demo_version}</p>
              <h3 style={{ margin: 0, color: '#f1f5f9', fontSize: 16 }}>{form.title}</h3>
              <p style={{ fontSize: 13, color: '#cbd5e1', lineHeight: 1.5, flex: 1, marginBottom: 12 }}>{form.summary}</p>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button type="button" disabled={downloading !== null} onClick={() => void download(form, 'pdf')} style={actionStyle}>Download PDF</button>
                <button type="button" disabled={downloading !== null} onClick={() => void download(form, 'json')} style={actionStyle}>Download JSON</button>
              </div>
            </article>
          ))}
        </div>
      </div>}
    </section>
  )
}
