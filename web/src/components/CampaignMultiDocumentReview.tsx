import { isAxiosError } from 'axios'
import { useEffect, useRef, useState } from 'react'
import api from '../services/api'
import CampaignInspectionReport from './CampaignInspectionReport'

const issuanceEnabled =
  import.meta.env.VITE_GATE3_CORRECTION_ISSUANCE_ENABLED === 'true'

const reviewEnabled =
  import.meta.env.VITE_GATE3_CORRECTION_REVIEW_ENABLED === 'true'

interface Attempt {
  follow_up_visit_id: string
  follow_up_submission_id: string | null
  status: string
  reason: string
  issued_at: string
  decision: {
    outcome: 'accepted' | 'rejected'
    reason: string | null
  } | null
}

interface History {
  source_submission_id: string
  effective_submission_id: string
  correction: Attempt | null
  attempts: Attempt[]
}

interface SavedAction {
  path: string
  key: string
  body: string
}

function readSaved(key: string, path: string): SavedAction | undefined {
  try {
    const value = JSON.parse(sessionStorage.getItem(key) || 'null')

    if (
      value && typeof value.key === 'string' &&
      typeof value.body === 'string' &&
      typeof value.path === 'string' &&
      (
        value.path === path ||
        (
          value.path.startsWith(path + '/') &&
          value.path.endsWith('/decision')
        )
      )
    ) return value
  } catch {
    return undefined
  }

  return undefined
}

export default function CampaignMultiDocumentReview({
  base, visitId, ownerId, tenant, onChanged,
}: {
  base: string
  visitId: string
  ownerId: string
  tenant: string
  onChanged: () => void
}) {
  const path = `${base}/inspections/${visitId}/corrections`
  const storageKey = `gate3-correction:${tenant}:${ownerId}:${visitId}`
  const [history, setHistory] = useState<History>()
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [reason, setReason] = useState('')
  const [rejectionReason, setRejectionReason] = useState('')
  const [selected, setSelected] = useState('')
  const [saved, setSaved] = useState(() => readSaved(storageKey, path))
  const [busy, setBusy] = useState(false)
  const [reload, setReload] = useState(0)
  const busyRef = useRef(false)

  useEffect(() => {
    const controller = new AbortController()

    api.get<History>(path, {
      headers: { 'X-Tenant-ID': tenant },
      signal: controller.signal,
    }).then(({ data }) => {
      if (!controller.signal.aborted) setHistory(data)
    }).catch(failure => {
      if (controller.signal.aborted) return

      // A follow-up can be reviewed directly without source corrections.
      if (isAxiosError(failure) && failure.response?.status === 404) {
        setHistory(undefined)
      } else {
        setError('Unable to load correction history.')
      }
    })

    return () => controller.abort()
  }, [path, tenant, reload])

  async function send(action: SavedAction) {
    if (busyRef.current) return

    busyRef.current = true
    setBusy(true)
    setError('')
    setNotice('')

    try {
      sessionStorage.setItem(storageKey, JSON.stringify(action))
      setSaved(action)

      const { data } = await api.post(action.path, action.body, {
        headers: {
          'X-Tenant-ID': tenant,
          'Idempotency-Key': action.key,
        },
      })

      if (!data?.visit_id && !data?.outcome) {
        throw new Error('Incomplete correction acknowledgement')
      }

      sessionStorage.removeItem(storageKey)
      setSaved(undefined)
      setNotice('Correction operation confirmed.')
      setReason('')
      setRejectionReason('')
      setSelected('')
      setReload(value => value + 1)
      onChanged()

    } catch (failure) {
      const code = isAxiosError(failure)
        ? failure.response?.data?.detail?.code
        : undefined

      const definitive = [
        'CORRECTION_ALREADY_ISSUED',
        'CORRECTION_ALREADY_DECIDED',
        'CORRECTION_ATTEMPT_STALE',
        'CAMPAIGN_INSPECTION_WINDOW_CLOSED',
        'CAMPAIGN_MEMBERSHIP_NOT_FOUND',
        'CORRECTION_FOLLOW_UP_NOT_SEALED',
      ]

      if (definitive.includes(code)) {
        sessionStorage.removeItem(storageKey)
        setSaved(undefined)
        setError(`Correction operation declined: ${code}`)
        setReload(value => value + 1)
      } else {
        setError('Correction operation was not confirmed. Retry the saved request.')
      }
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }

  function issue() {
    if (!history || !reason.trim() || saved) return
    if (!window.confirm('Issue a fresh correction inspection?')) return

    const current = history.correction

    void send({
      path,
      key: crypto.randomUUID(),
      body: JSON.stringify({
        source_submission_id: history.source_submission_id,
        reason: reason.trim(),
        ...(current ? {
          replace_follow_up_visit_id: current.follow_up_visit_id,
        } : {}),
      }),
    })
  }

  function decide(outcome: 'accepted' | 'rejected') {
    const current = history?.correction

    if (!history || !current?.follow_up_submission_id || saved) return
    if (outcome === 'rejected' && !rejectionReason.trim()) return
    if (!window.confirm(`Confirm correction decision: ${outcome}?`)) return

    void send({
      path: `${path}/${current.follow_up_visit_id}/decision`,
      key: crypto.randomUUID(),
      body: JSON.stringify({
        source_submission_id: history.source_submission_id,
        follow_up_submission_id: current.follow_up_submission_id,
        outcome,
        ...(outcome === 'rejected' ? {
          reason: rejectionReason.trim(),
        } : {}),
      }),
    })
  }

  const current = history?.correction

  const canIssue = issuanceEnabled && history && (
    !current || ['expired', 'revoked', 'rejected'].includes(current.status)
  )

  const canDecide = reviewEnabled &&
    current?.status === 'sealed_awaiting_decision'

  return <div className="space-y-4">
    {history && (
      <section className="rounded-lg border bg-gray-50 p-4 space-y-3">
        <div className="flex items-center justify-between gap-3">
          <h4 className="font-semibold">Correction history</h4>
          <button
            type="button"
            className="text-blue-700 text-sm"
            disabled={busy}
            onClick={() => {
              setReload(value => value + 1)
              onChanged()
            }}
          >
            Refresh review
          </button>
        </div>
        <p className="text-sm break-all">
          Effective submission {history.effective_submission_id}
        </p>

        {history.attempts.length === 0 && (
          <p className="text-sm">No correction attempts.</p>
        )}

        {history.attempts.map(attempt => (
          <div key={attempt.follow_up_visit_id} className="rounded border bg-white p-3 text-sm">
            <p className="font-medium">
              {attempt.status.replace(/_/g, ' ')}
            </p>
            <p>{attempt.reason}</p>
            {attempt.decision?.reason && (
              <p>Decision reason {attempt.decision.reason}</p>
            )}
            <p className="text-xs break-all">
              Visit {attempt.follow_up_visit_id}
            </p>
          </div>
        ))}

        <label className="block text-sm">
          Report selection
          <select
            className="block w-full rounded border p-2"
            value={selected}
            onChange={event => setSelected(event.target.value)}
          >
            <option value="">Effective report</option>
            <option value={history.source_submission_id}>Original report</option>
            {history.attempts.filter(a => a.follow_up_submission_id).map(a => (
              <option key={a.follow_up_visit_id} value={a.follow_up_submission_id!}>
                Follow-up ({a.status.replace(/_/g, ' ')})
              </option>
            ))}
          </select>
        </label>

        {saved ? (
          <button type="button" disabled={busy} onClick={() => void send(saved)}>
            Retry saved correction operation
          </button>
        ) : (
          <>
            {canIssue && (
              <div className="space-y-2">
                <label className="block text-sm">
                  Correction reason
                  <textarea
                    className="block w-full rounded border p-2"
                    maxLength={1000}
                    value={reason}
                    onChange={e => setReason(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  disabled={busy || !reason.trim()}
                  className="rounded bg-blue-600 px-3 py-2 text-white disabled:opacity-50"
                  onClick={issue}
                >
                  {current ? 'Issue replacement correction' : 'Issue correction'}
                </button>
              </div>
            )}

            {canDecide && (
              <div className="space-y-2">
                <button
                  type="button"
                  disabled={busy}
                  className="rounded bg-green-700 px-3 py-2 text-white"
                  onClick={() => decide('accepted')}
                >
                  Accept correction
                </button>
                <label className="block text-sm">
                  Rejection reason
                  <textarea
                    className="block w-full rounded border p-2"
                    maxLength={1000}
                    value={rejectionReason}
                    onChange={e => setRejectionReason(e.target.value)}
                  />
                </label>
                <button
                  type="button"
                  disabled={busy || !rejectionReason.trim()}
                  className="rounded bg-red-700 px-3 py-2 text-white disabled:opacity-50"
                  onClick={() => decide('rejected')}
                >
                  Reject correction
                </button>
              </div>
            )}
          </>
        )}
      </section>
    )}

    {notice && <p role="status" className="text-green-700">{notice}</p>}
    {error && <p role="alert" className="text-red-700">{error}</p>}

    <CampaignInspectionReport
      key={`${visitId}:${selected}:${reload}`}
      base={base}
      visitId={visitId}
      tenant={tenant}
      effective
      submissionId={selected || undefined}
    />
  </div>
}
