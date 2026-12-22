import { isAxiosError } from 'axios'
import { type FormEvent, useEffect, useRef, useState } from 'react'
import api from '../services/api'
import OwnerInspectionForms from './OwnerInspectionForms'
import CampaignInspectionReport from './CampaignInspectionReport'
import CampaignMultiDocumentReview from './CampaignMultiDocumentReview'

const v3Enabled =
  import.meta.env.VITE_GATE3_V3_ENABLED === 'true'

type InspectionStatus = 'open' | 'submitted' | 'revoked' | 'expired' | 'membership_lost'

interface CampaignInspection {
  visit_id: string
  vendor_id: string
  title: string | null
  status: InspectionStatus
  submission_id: string | null
  documents?: {
    ordinal: number
    form_version_id: string
    title: string | null
  }[]
}

interface Membership {
  campaign_assignment_id: string
  vendor_id: string
  name: string
}

interface CampaignInspectionsPage {
  issuance_open: boolean
  assignable_memberships: Membership[]
  inspections: CampaignInspection[]
  next_after_visit_id: string | null
}

interface PublishedForm {
  form_version_id: string
  title: string
  draft_revision: number
}

interface SavedIssuance {
  key: string
  body: string
}

const statusLabels: Record<InspectionStatus, string> = {
  open: 'Open',
  submitted: 'Submitted',
  revoked: 'Revoked',
  expired: 'Expired',
  membership_lost: 'Campaign membership removed',
}


function readSaved(key: string): SavedIssuance | undefined {
  try {
    const encoded = sessionStorage.getItem(key)
    if (!encoded) return undefined
    const value = JSON.parse(encoded)
    return typeof value?.key === 'string' && typeof value?.body === 'string' ? value : undefined
  } catch {
    return undefined
  }
}

interface InspectionPanelProps {
  campaignId: string
  ownerId: string
  tenant: string
}

export default function CampaignInspectionsPanel(props: InspectionPanelProps) {
  const [multi, setMulti] = useState(false)

  return <div className="space-y-4">
    {v3Enabled && (
      <div className="flex gap-2">
        <button
          type="button"
          aria-pressed={!multi}
          className={`rounded border px-4 py-2 ${!multi ? 'bg-blue-600 text-white' : ''}`}
          onClick={() => setMulti(false)}
        >
          Single form
        </button>
        <button
          type="button"
          aria-pressed={multi}
          className={`rounded border px-4 py-2 ${multi ? 'bg-blue-600 text-white' : ''}`}
          onClick={() => setMulti(true)}
        >
          Two forms
        </button>
      </div>
    )}
    <InspectionPanel key={multi ? 'v3' : 'v2'} {...props} multi={multi} />
  </div>
}

function InspectionPanel({
  campaignId, ownerId, tenant, multi,
}: InspectionPanelProps & { multi: boolean }) {
  const tenantHeaders = { 'X-Tenant-ID': tenant }
  const base = `/api/${multi ? "v3" : "v2"}/campaigns/${encodeURIComponent(campaignId)}`
  const storageKey = `${multi ? 'gate3' : 'gate2'}-campaign-issuance:${tenant || 'default'}:${ownerId}:${campaignId}`
  const busy = useRef(false)
  const [saved, setSaved] = useState(() => readSaved(storageKey))
  const [issuing, setIssuing] = useState(false)
  const [issueError, setIssueError] = useState('')
  const [issued, setIssued] = useState('')
  const [page, setPage] = useState<CampaignInspectionsPage>()
  const [rows, setRows] = useState<CampaignInspection[]>([])
  const [forms, setForms] = useState<PublishedForm[]>([])
  const [formsError, setFormsError] = useState(false)
  const [cursor, setCursor] = useState<string | null>(null)
  const [reload, setReload] = useState(0)
  const [loading, setLoading] = useState(true)
  const [error, setError] = useState('')
  const [reportVisit, setReportVisit] = useState<string | null>(null)

  useEffect(() => {
    const controller = new AbortController()
    setLoading(true)
    setError('')
    api.get<CampaignInspectionsPage>(`${base}/inspections`, {
      signal: controller.signal,
      headers: tenantHeaders,
      params: cursor ? { after_visit_id: cursor } : undefined,
    }).then(({ data }) => {
      if (controller.signal.aborted) return
      setPage(data)
      setRows(current => cursor ? [...current, ...data.inspections] : data.inspections)
    }).catch(() => {
      if (!controller.signal.aborted) setError('Could not load campaign inspections.')
    }).finally(() => {
      if (!controller.signal.aborted) setLoading(false)
    })
    return () => controller.abort()
  }, [base, cursor, reload])

  const canIssue = Boolean(page?.issuance_open && page.assignable_memberships.length)

  useEffect(() => {
    if (!canIssue) return
    const controller = new AbortController()
    setFormsError(false)
    api.get<{ versions: PublishedForm[] }>('/api/v2/inspection-form-versions', {
      signal: controller.signal,
      headers: tenantHeaders,
    }).then(({ data }) => {
      if (!controller.signal.aborted) setForms(data.versions)
    }).catch(() => {
      if (!controller.signal.aborted) setFormsError(true)
    })
    return () => controller.abort()
  }, [canIssue, reload])

  function refresh() {
    setCursor(null)
    setReload(value => value + 1)
  }

  async function send(attempt: SavedIssuance) {
    if (busy.current) return
    busy.current = true
    setIssuing(true)
    setIssueError('')
    setIssued('')
    try {
      // Save before dispatch. A failed storage write must prevent the POST.
      sessionStorage.setItem(storageKey, JSON.stringify(attempt))
      setSaved(attempt)
      const { data } = await api.post<{ visit_id: string; assignment_id: string }>(
        `${base}/inspection-assignments`,
        attempt.body,
        { headers: { ...tenantHeaders, 'Idempotency-Key': attempt.key } },
      )
      if (!data?.visit_id || !data.assignment_id) {
        throw new Error('Incomplete issuance acknowledgement')
      }
      sessionStorage.removeItem(storageKey)
      setSaved(undefined)
      setIssued(data.visit_id)
      refresh()
    } catch (failure) {
      const response = isAxiosError(failure) ? failure.response : undefined
      const detail = response?.data?.detail
      const code = typeof detail?.code === 'string' ? detail.code : undefined
      if (
        code === 'CAMPAIGN_NOT_FOUND' ||
        code === 'CAMPAIGN_MEMBERSHIP_NOT_FOUND' ||
        code === 'CAMPAIGN_INSPECTION_WINDOW_CLOSED' ||
        code === 'PUBLISHED_FORM_NOT_FOUND' ||
        code === 'ASSIGNABLE_VENDOR_NOT_FOUND'
      ) {
        sessionStorage.removeItem(storageKey)
        setSaved(undefined)
        setIssueError('The campaign, vendor or published form is no longer eligible.')
        refresh()
      } else if (code === 'IDEMPOTENCY_PAYLOAD_MISMATCH') {
        setIssueError('The saved request conflicts with the server record. Review the campaign before issuing again.')
      } else {
        setIssueError('Issuance was not confirmed. Retry the saved request if available.')
      }
    } finally {
      busy.current = false
      setIssuing(false)
    }
  }

  function issue(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy.current || saved || !canIssue) return
    const fields = new FormData(event.currentTarget)
    const membership = page?.assignable_memberships.find(
      entry => entry.campaign_assignment_id === fields.get('membership'),
    )
    const form = forms.find(entry => entry.form_version_id === fields.get('form'))
    const second = multi
      ? forms.find(entry => entry.form_version_id === fields.get('secondForm'))
      : undefined

    if (!membership || !form || (multi && !second)) return

    const title = second ? `${form.title}, then ${second.title}` : form.title

    if (!window.confirm(`Issue ${title} to ${membership.name} (${membership.vendor_id})?`)) return
    void send({
      key: crypto.randomUUID(),
      body: JSON.stringify({
        campaign_assignment_id: membership.campaign_assignment_id,
        vendor_id: membership.vendor_id,
        ...(multi && second
          ? { form_version_ids: [form.form_version_id, second.form_version_id] }
          : { form_version_id: form.form_version_id }),
      }),
    })
  }

  return (
    <section aria-labelledby="campaign-inspections-heading" className="space-y-4">
      <h3 id="campaign-inspections-heading" className="text-lg font-medium text-gray-900">
        {multi ? 'Two-form campaign inspections' : 'Campaign inspections'}
      </h3>

      {error && (
        <div role="alert" className="text-sm text-gray-700">
          <p>{error}</p>
          <button type="button" className="text-blue-600" onClick={() => setReload(n => n + 1)}>
            Retry
          </button>
        </div>
      )}

      {!multi && <OwnerInspectionForms tenant={tenant} onPublished={refresh} />}
      {multi && <button type="button" className="text-blue-700 text-sm" onClick={refresh}>Refresh inspections and forms</button>}
      {issueError && <p role="alert">{issueError}</p>}
      {issued && <p role="status">Inspection issued.</p>}
      {saved ? (
        <button type="button" disabled={issuing} onClick={() => void send(saved)}>
          Retry saved issuance
        </button>
      ) : canIssue && forms.length > 0 && !formsError && !loading && !error && (
        <form onSubmit={issue} className="space-y-4">
          <label className="block">
            Campaign vendor
            <select name="membership" defaultValue="" required disabled={issuing}>
              <option value="" disabled>Select a vendor</option>
              {page?.assignable_memberships.map(entry => (
                <option key={entry.campaign_assignment_id} value={entry.campaign_assignment_id}>
                  {entry.name} ({entry.vendor_id})
                </option>
              ))}
            </select>
          </label>
          <label className="block">
            {multi ? 'First published form' : 'Published form'}
            <select name="form" defaultValue="" required disabled={issuing}>
              <option value="" disabled>Select a published form</option>
              {forms.map(form => (
                <option key={form.form_version_id} value={form.form_version_id}>
                  {form.title} (revision {form.draft_revision})
                </option>
              ))}
            </select>
          </label>
          {multi && (
            <label className="block">
              Second published form
              <select name="secondForm" defaultValue="" required disabled={issuing}>
                <option value="" disabled>Select the second form</option>
                {forms.map(form => (
                  <option key={form.form_version_id} value={form.form_version_id}>
                    {form.title} (revision {form.draft_revision})
                  </option>
                ))}
              </select>
            </label>
          )}
          <button type="submit" disabled={issuing}>
            {multi ? 'Issue two-form inspection' : 'Issue inspection'}
          </button>
        </form>
      )}
      {formsError && (
        <p role="alert">
          Published forms could not be loaded.{' '}
          <button type="button" className="text-blue-600" onClick={refresh}>Retry forms</button>
        </p>
      )}

      {!loading && !error && rows.length === 0 && (
        <p className="text-sm text-gray-600">No inspections assigned.</p>
      )}
      {rows.length > 0 && (
        <ul className="space-y-4">
          {rows.map(row => (
            <li key={row.visit_id} className="border-b border-gray-200">
              {multi && row.documents ? (
                <ol className="list-decimal pl-5 text-sm font-medium text-gray-900">
                  {row.documents.map(document => (
                    <li key={document.ordinal}>{document.title ?? 'Inspection form'}</li>
                  ))}
                </ol>
              ) : (
                <p className="text-sm font-medium text-gray-900">{row.title ?? 'Inspection'}</p>
              )}
              <p className="text-sm text-gray-600">
                Vendor {row.vendor_id} · {statusLabels[row.status]}
              </p>
              {row.status === 'submitted' && row.submission_id && (
                <button type="button" className="text-blue-700 text-sm py-2" onClick={() => setReportVisit(current => current === row.visit_id ? null : row.visit_id)}>
                  {reportVisit === row.visit_id ? 'Close report' : 'View completed inspection'}
                </button>
              )}
              {reportVisit === row.visit_id && (
                multi
                  ? <CampaignMultiDocumentReview
                      key={row.visit_id}
                      base={base}
                      visitId={row.visit_id}
                      ownerId={ownerId}
                      tenant={tenant}
                      onChanged={refresh}
                    />
                  : <CampaignInspectionReport
                      key={row.visit_id}
                      base={base}
                      visitId={row.visit_id}
                      tenant={tenant}
                    />
              )}
            </li>
          ))}
        </ul>
      )}
      {loading && <p role="status" className="text-sm text-gray-600">Loading inspections…</p>}
      {page?.next_after_visit_id && !loading && !error && (
        <button
          type="button"
          className="text-blue-600"
          onClick={() => setCursor(page.next_after_visit_id)}
        >
          Load more
        </button>
      )}
    </section>
  )
}
