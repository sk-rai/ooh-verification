import { useEffect, useState } from 'react'
import api from '../services/api'

interface Evidence { evidence_id: string; receipt_id: string; repeat_item_id: string | null; field_id: string; slot_id: string }
interface Report {
  campaign_code: string; vendor_id: string; submission_id: string; accepted_revision: number; submitted_at: string; manifest_digest: string
  documents: { title: string; form_version_id: string; answers: { document: Record<string, unknown>; items: { repeat_item_id: string; answers: Record<string, unknown> }[] }; evidence: Evidence[] }[]
}
function format(value: unknown): string {
  if (value === null || value === undefined) return '—'
  if (typeof value === 'object' && 'value' in value && 'unit' in value) return `${value.value} ${value.unit}`
  return typeof value === 'object' ? JSON.stringify(value) : String(value)
}
function Photo({ path, tenant }: { path: string; tenant: string }) {
  const [open, setOpen] = useState(false)
  const [url, setUrl] = useState('')
  const [error, setError] = useState(false)
  useEffect(() => {
    if (!open) return
    let objectUrl = ''
    const controller = new AbortController()
    setError(false)
    api.get(path, { headers: { 'X-Tenant-ID': tenant }, responseType: 'blob', signal: controller.signal })
      .then(({ data }) => { if (!controller.signal.aborted) { objectUrl = URL.createObjectURL(data); setUrl(objectUrl) } })
      .catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => { controller.abort(); if (objectUrl) URL.revokeObjectURL(objectUrl); setUrl('') }
  }, [open, path, tenant])
  return <div><button type="button" className="text-blue-700 text-sm" onClick={() => setOpen(!open)}>{open ? 'Hide photo' : 'View sealed photo'}</button>
    {open && (error ? <p role="alert">Photo could not be loaded.</p> : url ? <img src={url} alt="Sealed inspection evidence" className="max-h-80 max-w-full rounded mt-2" /> : <p>Loading photo...</p>)}
  </div>
}

export default function CampaignInspectionReport({ base, visitId, tenant }: { base: string; visitId: string; tenant: string }) {
  const [report, setReport] = useState<Report>()
  const [error, setError] = useState(false)
  useEffect(() => {
    const controller = new AbortController()
    api.get(`${base}/inspections/${visitId}/report`, { headers: { 'X-Tenant-ID': tenant }, signal: controller.signal })
      .then(({ data }) => { if (!controller.signal.aborted) setReport(data) })
      .catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [base, visitId, tenant])
  if (error) return <p role="alert" className="text-red-700 py-3">Unable to load sealed inspection report.</p>
  if (!report) return <p role="status" className="py-3">Loading sealed report...</p>
  function download() {
    const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }))
    const link = document.createElement('a'); link.href = url; link.download = `inspection-${report?.submission_id}.json`; document.body.appendChild(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000)
  }
  return <article className="my-3 border rounded-lg p-4 space-y-3 bg-gray-50 text-sm">
    <div className="flex justify-between items-start gap-2"><div><h4 className="font-semibold text-lg">Sealed inspection report</h4><p>{report.campaign_code} · Vendor {report.vendor_id} · Revision {report.accepted_revision}</p><p>{new Date(report.submitted_at).toLocaleString()}</p></div><button type="button" className="text-blue-700" onClick={download}>Download report JSON</button></div>
    <p className="break-all text-xs text-gray-600">Submission {report.submission_id}</p>
    {report.documents.map(doc => <section key={doc.form_version_id} className="space-y-2"><h5 className="font-medium">{doc.title}</h5>
      {doc.answers.items.map((item, index) => <div key={item.repeat_item_id} className="bg-white rounded border p-3"><h6 className="font-medium mb-2">Observation {index + 1}</h6><dl className="grid grid-cols-2 gap-2">{Object.entries(item.answers).map(([field, value]) => <div key={field}><dt className="capitalize text-gray-500">{field}</dt><dd>{format(value)}</dd></div>)}</dl>
        {doc.evidence.filter(e => e.repeat_item_id === item.repeat_item_id).map(e => <div key={e.receipt_id} className="mt-2"><p className="text-gray-600">{e.field_id} → {e.slot_id}</p><Photo tenant={tenant} path={`${base}/inspections/${visitId}/evidence/${e.evidence_id}`} /></div>)}
      </div>)}
    </section>)}
    <p className="text-xs text-gray-600 break-all">Manifest SHA-256 {report.manifest_digest}</p>
  </article>
}
