import { useEffect, useState, type FormEvent } from 'react'
import api from '../services/api'

interface Template {
  demo_id: string
  title: string
  summary: string
  observations: { ordinal: number; title: string; prompt: string }[]
  draft: { title: string; rules: Record<string, unknown> }
}
interface Draft {
  draft_id: string
  title: string
  revision: number
  published_form_version_id: string | null
}

const draftsPath = '/api/v2/inspection-form-drafts'

export default function OwnerInspectionForms({ tenant, onPublished }: { tenant: string; onPublished: () => void }) {
  const [open, setOpen] = useState(false)
  const [templates, setTemplates] = useState<Template[]>([])
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [selected, setSelected] = useState('')
  const [title, setTitle] = useState('')
  const [loading, setLoading] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [reload, setReload] = useState(0)
  const template = templates.find(item => item.demo_id === selected)
  const headers = { 'X-Tenant-ID': tenant }

  useEffect(() => {
    if (!open) return
    const controller = new AbortController()
    const config = { headers: { 'X-Tenant-ID': tenant }, signal: controller.signal }
    setLoading(true)
    setError('')
    Promise.all([api.get('/api/v2/inspection-demo-templates', config), api.get(draftsPath, config)])
      .then(([library, list]) => {
        if (controller.signal.aborted) return
        setTemplates(library.data.templates)
        setDrafts(list.data.drafts)
        setCursor(list.data.next_after_draft_id)
      }).catch(() => { if (!controller.signal.aborted) setError('Could not load templates and drafts.') })
      .finally(() => { if (!controller.signal.aborted) setLoading(false) })
    return () => controller.abort()
  }, [tenant, open, reload])

  async function save(event: FormEvent) {
    event.preventDefault()
    if (!template || !title.trim() || busy) return
    setBusy(true); setError(''); setNotice('')
    try {
      await api.post(draftsPath, { title: title.trim(), rules: template.draft.rules }, { headers })
      setNotice('Draft saved. Publish the saved revision before assignment.')
      setSelected(''); setTitle('')
    } catch { setError('Draft save was not confirmed. Review the refreshed draft list before saving again.') }
    finally { setBusy(false); setReload(n => n + 1) }
  }

  async function publish(draft: Draft) {
    if (busy || !window.confirm(`Publish ${draft.title}, revision ${draft.revision}?`)) return
    setBusy(true); setError(''); setNotice('')
    try {
      await api.post(`${draftsPath}/${draft.draft_id}/publish`, { expected_revision: draft.revision }, { headers })
      setNotice('Form published. It is available for assignment.')
    } catch { setError('Publication was not confirmed. Review the refreshed draft status.') }
    finally { setBusy(false); setReload(n => n + 1); onPublished() }
  }

  async function loadMore() {
    if (!cursor || busy) return
    setBusy(true); setError('')
    try {
      const { data } = await api.get(draftsPath, { headers, params: { after_draft_id: cursor } })
      setDrafts(previous => [...previous, ...data.drafts]); setCursor(data.next_after_draft_id)
    } catch { setError('Could not load more drafts.') }
    finally { setBusy(false) }
  }

  return <div className="rounded-lg border border-gray-200 bg-gray-50 p-4 space-y-3">
    <div className="flex items-center justify-between gap-3">
      <div><h4 className="font-medium text-gray-900">Inspection form library</h4><p className="text-sm text-gray-600">Choose a service template, save a draft and publish it.</p></div>
      <button type="button" className="text-blue-700 text-sm font-medium" onClick={() => setOpen(!open)} aria-expanded={open}>{open ? 'Close' : 'Manage forms'}</button>
    </div>
    {open && <div className="space-y-4">
      {loading && <p role="status">Loading forms...</p>}
      {error && <p role="alert" className="text-red-700 text-sm">{error}</p>}
      {notice && <p role="status" className="text-green-700 text-sm">{notice}</p>}
      <form onSubmit={save} className="space-y-3">
        <label className="block text-sm font-medium">Demo template
          <select className="block w-full rounded border-gray-300 mt-1" value={selected} disabled={busy || loading} onChange={e => { setSelected(e.target.value); setTitle(templates.find(t => t.demo_id === e.target.value)?.title || '') }}>
            <option value="">Choose a template</option>{templates.map(t => <option key={t.demo_id} value={t.demo_id}>{t.title}</option>)}
          </select>
        </label>
        {template && <>
          <p className="text-sm text-gray-600">{template.summary}</p>
          <ol className="list-decimal pl-5 text-sm text-gray-700">{template.observations.map(o => <li key={o.ordinal}>{o.title} — {o.prompt}</li>)}</ol>
          <label className="block text-sm font-medium">Form title<input required maxLength={120} className="block w-full rounded border-gray-300 mt-1" disabled={busy} value={title} onChange={e => setTitle(e.target.value)} /></label>
          <button disabled={busy} className="rounded bg-blue-600 px-4 py-2 text-white text-sm disabled:opacity-50">Save draft</button>
        </>}
      </form>
      <div className="border-t pt-3"><h5 className="text-sm font-medium mb-2">Saved drafts</h5>
        {!loading && !drafts.length && <p className="text-sm text-gray-600">No drafts yet.</p>}
        {drafts.map(d => <div key={d.draft_id} className="flex items-center justify-between gap-2 py-2 border-b text-sm"><div>{d.title} (revision {d.revision})<p className="text-gray-500">{d.published_form_version_id ? 'Published' : 'Unpublished'}</p></div>
          {!d.published_form_version_id && <button type="button" disabled={busy} onClick={() => void publish(d)} className="rounded border px-3 py-1.5 text-blue-700">Publish</button>}
        </div>)}
        {cursor && <button type="button" disabled={busy} onClick={() => void loadMore()} className="text-blue-700 text-sm mt-2">Load more drafts</button>}
      </div>
    </div>}
  </div>
}
