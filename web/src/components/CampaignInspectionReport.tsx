import { useEffect, useState } from 'react'
import api from '../services/api'

const pdfExportEnabled =
  import.meta.env.VITE_GATE3_PDF_EXPORT_ENABLED === 'true'

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = filename
  document.body.appendChild(link)
  link.click()
  link.remove()
  setTimeout(() => URL.revokeObjectURL(url), 1000)
}

interface Evidence { evidence_id: string; receipt_id: string; repeat_item_id: string | null; field_id: string; slot_id: string }
interface Report {
  campaign_code: string; vendor_id: string; visit_id: string; submission_id: string; accepted_revision: number; submitted_at: string; manifest_digest: string
  documents: { ordinal: number; document_instance_id: string; title: string; form_version_id: string; answers: { document: Record<string, unknown>; items: { repeat_item_id: string; answers: Record<string, unknown> }[] }; evidence: Evidence[] }[]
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

export default function CampaignInspectionReport({
  base, visitId, tenant, effective = false, submissionId,
}: {
  base: string
  visitId: string
  tenant: string
  effective?: boolean
  submissionId?: string
}) {
  const [report, setReport] = useState<Report>()
  const [error, setError] = useState(false)
  const [pdfBusy, setPdfBusy] = useState(false)
  const [pdfError, setPdfError] = useState('')
  useEffect(() => {
    const controller = new AbortController()
    setReport(undefined)
    setError(false)

    const path = effective ? 'effective-report' : 'report'

    api.get(`${base}/inspections/${visitId}/${path}`, {
      headers: { 'X-Tenant-ID': tenant },
      signal: controller.signal,
      params: submissionId ? { submission_id: submissionId } : undefined,
    }).then(({ data }) => {
      if (controller.signal.aborted) return

      setReport(effective ? {
        ...data.selected_submission,
        campaign_code: data.campaign_code,
        vendor_id: data.vendor_id,
      } : data)
    })
      .catch(() => { if (!controller.signal.aborted) setError(true) })
    return () => controller.abort()
  }, [base, visitId, tenant, effective, submissionId])
  if (error) return <p role="alert" className="text-red-700 py-3">Unable to load sealed inspection report.</p>
  if (!report) return <p role="status" className="py-3">Loading sealed report...</p>
  function download() {
    downloadBlob(
      new Blob([JSON.stringify(report, null, 2)], { type: 'application/json' }),
      `inspection-${report?.submission_id}.json`
    )
  }

  async function downloadPdf() {
    if (!report || pdfBusy) return

    const submissionId = report.submission_id
    setPdfBusy(true)
    setPdfError('')

    try {
      const { data } = await api.get(
        `${base}/inspections/${visitId}/${effective ? 'effective-report' : 'report'}/pdf`,
        {
          headers: { 'X-Tenant-ID': tenant },
          responseType: 'blob',
          params: effective ? { submission_id: submissionId } : undefined,
        }
      )

      if (data.type !== 'application/pdf') {
        throw new Error('Unexpected PDF response')
      }

      downloadBlob(data, `inspection-${submissionId}.pdf`)
    } catch {
      setPdfError('Unable to generate the completed inspection PDF. Please try again.')
    } finally {
      setPdfBusy(false)
    }
  }

  return <article className="my-3 border rounded-lg p-4 space-y-3 bg-gray-50 text-sm">
    <div className="flex justify-between items-start gap-2"><div><h4 className="font-semibold text-lg">Sealed inspection report</h4><p>{report.campaign_code} · Vendor {report.vendor_id} · Revision {report.accepted_revision}</p><p>{new Date(report.submitted_at).toLocaleString()}</p></div><div className="flex flex-col items-end gap-2">
      <button type="button" className="text-blue-700" onClick={download}>
        Download report JSON
      </button>
      {pdfExportEnabled && (
        <button
          type="button"
          className="rounded bg-blue-600 px-3 py-2 text-white disabled:opacity-50"
          disabled={pdfBusy}
          onClick={() => void downloadPdf()}
        >
          {pdfBusy ? 'Preparing PDF...' : 'Download completed PDF'}
        </button>
      )}
    </div></div>
    {pdfError && (
      <p role="alert" className="text-red-700">{pdfError}</p>
    )}
    <p className="break-all text-xs text-gray-600">Submission {report.submission_id}</p>
    {report.documents.map(doc => <section key={doc.document_instance_id} className="space-y-2"><h5 className="font-medium">{report.documents.length > 1 ? `Document ${doc.ordinal} - ` : ''}{doc.title}</h5>
      {doc.answers.items.map((item, index) => <div key={item.repeat_item_id} className="bg-white rounded border p-3"><h6 className="font-medium mb-2">Observation {index + 1}</h6><dl className="grid grid-cols-2 gap-2">{Object.entries(item.answers).map(([field, value]) => <div key={field}><dt className="capitalize text-gray-500">{field}</dt><dd>{format(value)}</dd></div>)}</dl>
        {doc.evidence.filter(e => e.repeat_item_id === item.repeat_item_id).map(e => <div key={e.receipt_id} className="mt-2"><p className="text-gray-600">{e.field_id} → {e.slot_id}</p><Photo tenant={tenant} path={`${base}/inspections/${report.visit_id}/evidence/${e.evidence_id}`} /></div>)}
      </div>)}
    </section>)}
    <p className="text-xs text-gray-600 break-all">Manifest SHA-256 {report.manifest_digest}</p>
  </article>
}
