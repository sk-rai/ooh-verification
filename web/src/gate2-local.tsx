import { type FormEvent, useRef, useState } from 'react'
import { createRoot } from 'react-dom/client'

type Version = { form_version_id: string; title: string; draft_revision: number }
type Vendor = { vendor_id: string; name: string }
type AssignedDocument = { ordinal: number; document_instance_id: string; form_version_id: string }
type Assignment = {
  visit_id: string
  assignment_id: string
  expires_at: string
  documents?: AssignedDocument[]
}
type HistoricalDocument = AssignedDocument & {
  title: string | null
  revision_id: string
  answers: unknown
  evidence: unknown[]
  definition: unknown
}
type HistoricalSubmission = {
  submission_id: string
  visit_id: string
  accepted_revision: number
  submitted_at: string
  documents: HistoricalDocument[]
}
type Attempt = { key: string; body: string; apiVersion?: 2 | 3 }
type Session = { tenant: string; owner: string; token: string }
type CorrectionStatus = 'pending' | 'expired' | 'revoked' | 'sealed_awaiting_decision' | 'accepted' | 'rejected'
type CorrectionDecision = {
  source_submission_id: string
  follow_up_visit_id: string
  follow_up_submission_id: string
  outcome: 'accepted' | 'rejected'
  reason: string | null
  decided_by_client_id: string
  decided_at: string
}
type Correction = {
  status: CorrectionStatus
  reason: string
  issued_at: string
  issued_by_client_id: string
  follow_up_visit_id: string
  follow_up_submission_id: string | null
  expires_at: string
  decision: CorrectionDecision | null
  is_current: boolean
}
type CorrectionHistory = {
  source_visit_id: string
  source_submission_id: string
  effective_submission_id: string
  correction: Correction | null
  attempts: Correction[]
}
type InspectionReport = {
  source_visit_id: string
  source_submission_id: string
  effective_submission_id: string
  selected_submission: HistoricalSubmission
  correction_attempts: Correction[]
}
type CorrectionAttempt = {
  visit: string
  followUp?: string
  key: string
  body: string
}

const correctionLabels: Record<CorrectionStatus, string> = {
  pending: 'Pending',
  expired: 'Expired',
  revoked: 'Revoked',
  sealed_awaiting_decision: 'Awaiting owner decision',
  accepted: 'Accepted',
  rejected: 'Rejected',
}

function correctionRoute(visit: string) {
  return `/api/v3/inspection-visits/${encodeURIComponent(visit)}/corrections`
}

class ApiError extends Error {
  constructor(readonly status: number, code: string) {
    super(`${status} ${code}`)
  }
}

async function api<T>(path: string, tenant: string, token?: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers)
  headers.set('X-Tenant-ID', tenant)
  if (token) headers.set('Authorization', `Bearer ${token}`)
  if (init.body) headers.set('Content-Type', 'application/json')
  const response = await fetch(path, { ...init, headers })
  const data = await response.json()
  if (!response.ok) {
    const detail = data.detail
    const code = typeof detail === 'object' ? detail?.code : undefined
    throw new ApiError(response.status, typeof code === 'string' ? code : 'REQUEST_FAILED')
  }
  return data as T
}

type DraftSummary = {
  draft_id: string
  title: string
  revision: number
  published_form_version_id: string | null
}
type DraftDetail = DraftSummary & { rules: Record<string, unknown> }
type DraftPage = { drafts: DraftSummary[]; next_after_draft_id: string | null }
type DraftSaved = { draft_id: string; revision: number }
type DraftPublished = { draft_id: string; draft_revision: number; form_version_id: string }

const draftsRoute = '/api/v2/inspection-form-drafts'

function FormDrafts({ session, busy, run, onVersions }: {
  session: Session
  busy: boolean
  run: (action: () => Promise<void>) => Promise<void>
  onVersions: (versions: Version[]) => void
}) {
  const [summaries, setSummaries] = useState<DraftSummary[]>()
  const [cursor, setCursor] = useState<string | null>(null)
  const [selected, setSelected] = useState<DraftDetail>()
  const [title, setTitle] = useState('')
  const [rulesText, setRulesText] = useState('{}')
  const [notice, setNotice] = useState('')
  const [validation, setValidation] = useState('')
  const dirty = title !== (selected?.title ?? '') ||
    rulesText !== (selected ? JSON.stringify(selected.rules, null, 2) : '{}')

  function request<T>(path: string, init?: RequestInit) {
    return api<T>(path, session.tenant, session.token, init)
  }

  function showDraft(draft?: DraftDetail) {
    setSelected(draft)
    setTitle(draft?.title ?? '')
    setRulesText(draft ? JSON.stringify(draft.rules, null, 2) : '{}')
    setValidation('')
    setNotice('')
  }

  async function listDrafts(after?: string) {
    const query = after ? `?${new URLSearchParams({ after_draft_id: after })}` : ''
    const page = await request<DraftPage>(draftsRoute + query)
    setSummaries(current => after
      ? [...(current ?? []), ...page.drafts.filter(draft =>
        !current?.some(existing => existing.draft_id === draft.draft_id),
      )]
      : page.drafts)
    setCursor(page.next_after_draft_id)
  }

  function openDraft(id: string) {
    if (dirty && !window.confirm('Discard unsaved draft edits and load the saved revision?')) return
    void run(async () => {
      showDraft(await request<DraftDetail>(`${draftsRoute}/${encodeURIComponent(id)}`))
    })
  }

  function saveDraft(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setValidation('')
    setNotice('')
    const trimmedTitle = title.trim()
    if (!trimmedTitle) {
      setValidation('Enter a title.')
      return
    }

    let rules: Record<string, unknown>
    try {
      const parsed: unknown = JSON.parse(rulesText)
      if (parsed === null || typeof parsed !== 'object' || Array.isArray(parsed)) {
        throw new Error('Expected rules object')
      }
      rules = parsed as Record<string, unknown>
    } catch {
      setValidation('Enter a valid JSON object for the form rules.')
      return
    }

    void run(async () => {
      const path = selected ? `${draftsRoute}/${encodeURIComponent(selected.draft_id)}` : draftsRoute
      const body = { title: trimmedTitle, rules, ...(selected && { expected_revision: selected.revision }) }
      const saved = await request<DraftSaved>(path, {
        method: selected ? 'PUT' : 'POST', body: JSON.stringify(body),
      })
      showDraft({
        draft_id: saved.draft_id, title: trimmedTitle, revision: saved.revision,
        rules, published_form_version_id: null,
      })
      setNotice(`Saved revision ${saved.revision}.`)
      await listDrafts()
    })
  }

  function publishDraft() {
    if (!selected || dirty || selected.published_form_version_id) return
    const draft = selected
    setValidation('')
    setNotice('')
    void run(async () => {
      const published = await request<DraftPublished>(
        `${draftsRoute}/${encodeURIComponent(draft.draft_id)}/publish`,
        { method: 'POST', body: JSON.stringify({ expected_revision: draft.revision }) },
      )
      setSelected({ ...draft, published_form_version_id: published.form_version_id })
      setNotice(`Published revision ${published.draft_revision}.`)
      const versions = await request<{ versions: Version[] }>('/api/v2/inspection-form-versions')
      onVersions(versions.versions)
      await listDrafts()
    })
  }

  return <section aria-labelledby="form-drafts">
    <h2 id="form-drafts">Form drafts</h2>
    <button type="button" disabled={busy} onClick={() => void run(() => listDrafts())}>
      {summaries ? 'Refresh draft list' : 'Load drafts'}
    </button>{' '}
    <button type="button" disabled={busy} onClick={() => {
      if (!dirty || window.confirm('Discard unsaved draft edits and start a new draft?')) showDraft()
    }}>New draft</button>
    {summaries && (summaries.length ? <ul>
      {summaries.map(draft => <li key={draft.draft_id}>
        <button type="button" disabled={busy} onClick={() => openDraft(draft.draft_id)}>
          Open {draft.title} (revision {draft.revision})
        </button>
        {' '}{draft.published_form_version_id ? 'Published' : 'Unpublished'}
      </li>)}
    </ul> : <p>No drafts.</p>)}
    {cursor && <button type="button" disabled={busy} onClick={() => {
      void run(() => listDrafts(cursor))
    }}>Load more drafts</button>}
    <form onSubmit={saveDraft}>
      <p><label>Draft title{' '}
        <input value={title} onChange={event => setTitle(event.target.value)}
          maxLength={120} required disabled={busy} />
      </label></p>
      <p><label>Rules JSON{' '}
        <textarea value={rulesText} onChange={event => setRulesText(event.target.value)}
          rows={12} cols={60} style={{ width: '100%', fontFamily: 'monospace' }}
          spellCheck={false} required disabled={busy} />
      </label></p>
      {selected && <p>Saved revision {selected.revision}{' '}
        {selected.published_form_version_id ? '— Published' : '— Unpublished'}
      </p>}
      <button disabled={busy || (!!selected && !dirty)}>Save draft</button>{' '}
      {selected && <button type="button" disabled={busy}
        onClick={() => openDraft(selected.draft_id)}>Reload saved draft</button>}
    </form>
    <p><button type="button"
      disabled={busy || !selected || dirty || !!selected?.published_form_version_id}
      onClick={publishDraft}>Publish saved revision</button></p>
    {dirty && <p>Save your edits before publishing.</p>}
    {validation && <p role="alert">{validation}</p>}
    {notice && <p role="status">{notice}</p>}
  </section>
}

function App() {
  const busyRef = useRef(false)
  const [busy, setBusy] = useState(false)
  const [session, setSession] = useState<Session>()
  const [versions, setVersions] = useState<Version[]>([])
  const [vendors, setVendors] = useState<Vendor[]>([])
  const [attempt, setAttempt] = useState<Attempt>()
  const [includeSecondForm, setIncludeSecondForm] = useState(false)
  const [result, setResult] = useState<Assignment>()
  const [review, setReview] = useState<HistoricalSubmission>()
  const [report, setReport] = useState<InspectionReport>()
  const [correctionHistory, setCorrectionHistory] = useState<CorrectionHistory>()
  const [correctionAttempt, setCorrectionAttempt] = useState<CorrectionAttempt>()
  const [message, setMessage] = useState('')

  const storageKey = (s: Session) => `gate2-assignment:${s.tenant}:${s.owner}`
  const correctionStorageKey = (s: Session) => `gate2-correction:${s.tenant}:${s.owner}`

  async function run(action: () => Promise<void>) {
    if (busyRef.current) return
    busyRef.current = true
    setBusy(true)
    setMessage('')
    try {
      await action()
    } catch (error) {
      setMessage(error instanceof ApiError ? error.message : 'Request did not complete. Check the local API connection.')
    } finally {
      busyRef.current = false
      setBusy(false)
    }
  }

  function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const fields = new FormData(event.currentTarget)
    void run(async () => {
      const tenant = String(fields.get('tenant')).trim()
      const { access_token: token } = await api<{ access_token: string }>(
        '/api/auth/login', tenant, undefined, {
          method: 'POST',
          body: JSON.stringify({ email: fields.get('email'), password: fields.get('password') }),
        },
      )
      const profile = await api<{ client_id: string; tenant_id: string }>('/api/clients/me', tenant, token)
      if (profile.tenant_id !== tenant) throw new ApiError(403, 'TENANT_SCOPE_MISMATCH')
      const active = { tenant, owner: profile.client_id, token }
      const saved = sessionStorage.getItem(storageKey(active))
      const savedCorrection = sessionStorage.getItem(correctionStorageKey(active))
      const [forms, people] = await Promise.all([
        api<{ versions: Version[] }>('/api/v2/inspection-form-versions', tenant, token),
        api<{ vendors: Vendor[] }>('/api/v2/inspection-assignable-vendors', tenant, token),
      ])
      setVersions(forms.versions)
      setVendors(people.vendors)
      setAttempt(saved ? JSON.parse(saved) : undefined)
      setCorrectionAttempt(savedCorrection ? JSON.parse(savedCorrection) : undefined)
      setCorrectionHistory(undefined)
    setIncludeSecondForm(false)
      setResult(undefined)
      setReview(undefined)
    setSession(active)
    })
  }

  async function send(active: Session, saved: Attempt) {
    try {
      const route = saved.apiVersion === 3 ? '/api/v3/inspection-assignments' : '/api/v2/inspection-assignments'
      const accepted = await api<Assignment>(route, active.tenant, active.token, {
        method: 'POST',
        headers: { 'Idempotency-Key': saved.key },
        body: saved.body,
      })
      if (!accepted.visit_id || !accepted.assignment_id || !accepted.expires_at) {
        throw new Error('Incomplete acknowledgement')
      }
      if (saved.apiVersion === 3) {
        const expected = JSON.parse(saved.body).form_version_ids
        if (!Array.isArray(accepted.documents) || accepted.documents.length !== 2 ||
            !accepted.documents.every((document, index) =>
              document?.ordinal === index + 1 &&
              document.form_version_id === expected[index] &&
              document.document_instance_id
            ) ||
            accepted.documents[0].document_instance_id === accepted.documents[1].document_instance_id) {
          throw new Error('Incomplete document acknowledgement')
        }
      }
      sessionStorage.removeItem(storageKey(active))
      setAttempt(undefined)
      setResult(accepted)
    } catch (error) {
      if (error instanceof ApiError && [404, 422].includes(error.status)) {
        sessionStorage.removeItem(storageKey(active))
        setAttempt(undefined)
      }
      if (error instanceof ApiError && error.status === 401) {
      setSession(undefined)
      setReview(undefined)
    }
      throw error
    }
  }

  async function loadReview(active: Session, visit: string) {
    setReport(undefined)
    setReview(undefined)
    setCorrectionHistory(undefined)
    try {
      const sealed = await api<HistoricalSubmission>(
        `/api/v3/inspection-visits/${encodeURIComponent(visit)}/submission`,
        active.tenant,
        active.token,
      )
      setReview(sealed)
      try {
        setCorrectionHistory(await api<CorrectionHistory>(
          correctionRoute(visit), active.tenant, active.token,
        ))
      } catch (error) {
        // A readable v2 submission or a follow-up visit has no correction source view.
        if (!(error instanceof ApiError && error.status === 404 &&
              error.message === '404 SEALED_SUBMISSION_NOT_FOUND')) throw error
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        setSession(undefined)
        setReview(undefined)
        setCorrectionHistory(undefined)
      }
      throw error
    }
  }

  function openReport(visit: string, submissionId?: string) {
    if (!session) return
    const active = session
    const path = `/api/v3/inspection-visits/${encodeURIComponent(visit)}/report`
    const query = submissionId ? `?${new URLSearchParams({ submission_id: submissionId })}` : ''
    void run(async () => {
      try {
        const loaded = await api<InspectionReport>(path + query, active.tenant, active.token)
        if (loaded.source_visit_id !== visit ||
            loaded.selected_submission.submission_id !== (submissionId ?? loaded.effective_submission_id)) {
          throw new Error('Unexpected report selection')
        }
        setReport(loaded)
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          setSession(undefined)
          setReview(undefined)
          setCorrectionHistory(undefined)
          setReport(undefined)
        }
        throw error
      }
    })
  }

  function reviewVisit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const visit = String(new FormData(event.currentTarget).get('reviewVisit') ?? '').trim()
    if (session && visit) {
      const active = session
      void run(() => loadReview(active, visit))
    }
  }

  async function sendCorrection(active: Session, saved: CorrectionAttempt) {
    const base = correctionRoute(saved.visit)
    const route = saved.followUp ? `${base}/${encodeURIComponent(saved.followUp)}/decision` : base
    const request = JSON.parse(saved.body)
    try {
      const acknowledgement = await api<Record<string, unknown>>(route, active.tenant, active.token, {
        method: 'POST',
        headers: { 'Idempotency-Key': saved.key },
        body: saved.body,
      })
      if (!acknowledgement || acknowledgement.source_submission_id !== request.source_submission_id ||
          (saved.followUp
            ? acknowledgement.follow_up_visit_id !== saved.followUp ||
              acknowledgement.follow_up_submission_id !== request.follow_up_submission_id ||
              acknowledgement.outcome !== request.outcome
            : acknowledgement.source_visit_id !== saved.visit ||
              typeof acknowledgement.visit_id !== 'string' || !acknowledgement.visit_id ||
              typeof acknowledgement.assignment_id !== 'string' || !acknowledgement.assignment_id ||
              (acknowledgement.replaces_follow_up_visit_id ?? undefined) !== request.replace_follow_up_visit_id)) {
        throw new Error('Incomplete correction acknowledgement')
      }
    } catch (error) {
      if (error instanceof ApiError && [404, 409, 422].includes(error.status)) {
        sessionStorage.removeItem(correctionStorageKey(active))
        setCorrectionAttempt(undefined)
        if (error.status === 409) await loadReview(active, saved.visit)
      }
      if (error instanceof ApiError && error.status === 401) {
        setSession(undefined)
        setReview(undefined)
        setCorrectionHistory(undefined)
      }
      throw error
    }
    sessionStorage.removeItem(correctionStorageKey(active))
    setCorrectionAttempt(undefined)
    await loadReview(active, saved.visit)
  }

  function startCorrection(body: Record<string, string>, followUp?: string) {
    if (!session || !correctionHistory || correctionAttempt) return
    const active = session
    const visit = correctionHistory.source_visit_id
    void run(async () => {
      const saved = { visit, followUp, key: crypto.randomUUID(), body: JSON.stringify({
        ...body, source_submission_id: correctionHistory.source_submission_id,
      }) }
      sessionStorage.setItem(correctionStorageKey(active), JSON.stringify(saved))
      setCorrectionAttempt(saved)
      await sendCorrection(active, saved)
    })
  }

  function createAssignment(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!session || attempt) return
    const fields = new FormData(event.currentTarget)
    const active = session
    void run(async () => {
      const firstVersion = fields.get('version')
      const secondVersion = fields.get('secondVersion')
      const forms = includeSecondForm
        ? { form_version_ids: [firstVersion, secondVersion] }
        : { form_version_id: firstVersion }
      const saved: Attempt = {
        key: crypto.randomUUID(),
        apiVersion: includeSecondForm ? 3 : 2,
        body: JSON.stringify({
          ...forms,
          vendor_id: fields.get('vendor'),
          expires_in_hours: Number(fields.get('hours')),
        }),
      }
      sessionStorage.setItem(storageKey(active), JSON.stringify(saved))
      setAttempt(saved)
      setResult(undefined)
      await send(active, saved)
    })
  }

  const viewedSubmission = report?.selected_submission ?? review
  const currentCorrection = correctionHistory?.correction
  const mayReplace = currentCorrection && ['expired', 'revoked', 'rejected'].includes(currentCorrection.status)

  return <main style={{ maxWidth: '44rem', margin: '3rem auto', padding: '0 1rem', fontFamily: 'system-ui' }}>
    <h1>Inspection assignments</h1>
    {!session ? <form onSubmit={signIn}>
      <p><label>Tenant ID <input name="tenant" required /></label></p>
      <p><label>Email <input name="email" type="email" autoComplete="username" required /></label></p>
      <p><label>Password <input name="password" type="password" autoComplete="current-password" required /></label></p>
      <button disabled={busy}>Sign in</button>
    </form> : <>
      <button disabled={busy} onClick={() => { setSession(undefined); setResult(undefined); setReview(undefined); setReport(undefined); setCorrectionHistory(undefined); setCorrectionAttempt(undefined); setMessage('') }}>
        Sign out
      </button>
      {attempt ? <p><button disabled={busy} onClick={() => void run(() => send(session, attempt))}>
        Retry saved assignment
      </button></p> : <form onSubmit={createAssignment}>
        <p><label>{includeSecondForm ? 'Document 1 published form version' : 'Published form version'}{' '}
        <select name="version" defaultValue="" required>
          <option value="" disabled>Select a version</option>
          {versions.map(v => <option key={v.form_version_id} value={v.form_version_id}>
            {v.title} (revision {v.draft_revision})
          </option>)}
        </select></label></p>
        <p><label><input
        type="checkbox"
        checked={includeSecondForm}
        onChange={event => setIncludeSecondForm(event.target.checked)}
        disabled={busy || !versions.length}
      /> Add a second published form</label></p>
      {includeSecondForm && <p><label>Document 2 published form version{' '}
        <select name="secondVersion" defaultValue="" required>
          <option value="" disabled>Select a version</option>
          {versions.map(v => <option key={v.form_version_id} value={v.form_version_id}>
            {v.title} (revision {v.draft_revision})
          </option>)}
        </select>
      </label></p>}
      <p><label>Vendor <select name="vendor" defaultValue="" required>
          <option value="" disabled>Select a vendor</option>
          {vendors.map(v => <option key={v.vendor_id} value={v.vendor_id}>{v.name} ({v.vendor_id})</option>)}
        </select></label></p>
        <p><label>Expires in hours <input name="hours" type="number" min="1" max="720" defaultValue="168" required /></label></p>
        {(!versions.length || !vendors.length) && <p>Publish a form and make an active vendor available before assigning.</p>}
        <button disabled={busy || !versions.length || !vendors.length}>Create inspection assignment</button>
      </form>}
    </>}
    {message && <p role="alert">{message}</p>}
    {session && <FormDrafts
      key={`${session.tenant}:${session.owner}`}
      session={session} busy={busy} run={run} onVersions={setVersions}
    />}
    {session && <section aria-labelledby="historical-review">
      <h2 id="historical-review">Review a sealed visit</h2>
      <form onSubmit={reviewVisit}>
        <p><label>Visit ID <input name="reviewVisit" required /></label></p>
        <button disabled={busy}>Load sealed submission</button>
      </form>
      {correctionAttempt && <p>
        <button disabled={busy} onClick={() => {
          if (session) {
            const active = session
            void run(() => sendCorrection(active, correctionAttempt))
          }
        }}>Retry saved correction request</button>
      </p>}
      {correctionHistory && <section aria-labelledby="correction-history">
        <h3 id="correction-history">Correction history</h3>
        <p>Effective submission: <strong>{correctionHistory.effective_submission_id}</strong></p>
        {correctionHistory.attempts.length > 0 && <ol>
          {correctionHistory.attempts.map(attempt => <li key={attempt.follow_up_visit_id}>
            <p><strong>{correctionLabels[attempt.status]}</strong>{attempt.is_current && ' (current)'}</p>
            <p>{attempt.reason}</p>
            <p>Follow-up visit: {attempt.follow_up_visit_id}</p>
            <p>Issued by {attempt.issued_by_client_id} on {attempt.issued_at}</p>
            {attempt.status === 'pending' && <p>Expires: {attempt.expires_at}</p>}
            {attempt.decision && <p>
              Decision by {attempt.decision.decided_by_client_id} on {attempt.decision.decided_at}
              {attempt.decision.reason && <> — {attempt.decision.reason}</>}
            </p>}
            {attempt.follow_up_submission_id && <button type="button" disabled={busy} onClick={() => {
              if (session) {
                const active = session
                void run(() => loadReview(active, attempt.follow_up_visit_id))
              }
            }}>View follow-up seal</button>}
          </li>)}
        </ol>}
        {!correctionAttempt && (!currentCorrection || mayReplace) &&
          <form key={correctionHistory.source_visit_id} onSubmit={event => {
            event.preventDefault()
            const reason = String(new FormData(event.currentTarget).get('reason') ?? '').trim()
            if (!reason) return
            startCorrection(currentCorrection
              ? { reason, replace_follow_up_visit_id: currentCorrection.follow_up_visit_id }
              : { reason })
          }}>
            <p><label>Correction reason <textarea name="reason" maxLength={1000} required /></label></p>
            <button disabled={busy}>{mayReplace ? 'Issue replacement' : 'Request correction'}</button>
          </form>}
        {!correctionAttempt && currentCorrection?.status === 'sealed_awaiting_decision' &&
          currentCorrection.follow_up_submission_id &&
          <form onSubmit={event => {
            event.preventDefault()
            const submitter = (event.nativeEvent as SubmitEvent).submitter
            const outcome = submitter?.getAttribute('value')
            const followUpSubmission = currentCorrection.follow_up_submission_id
            if (!followUpSubmission || (outcome !== 'accepted' && outcome !== 'rejected')) return
            const reason = String(new FormData(event.currentTarget).get('rejectionReason') ?? '').trim()
            if (outcome === 'rejected' && !reason) {
              setMessage('Enter a rejection reason.')
              return
            }
            startCorrection({
              follow_up_submission_id: followUpSubmission, outcome,
              ...(outcome === 'rejected' ? { reason } : {}),
            }, currentCorrection.follow_up_visit_id)
          }}>
            <p><label>Rejection reason <textarea name="rejectionReason" maxLength={1000} /></label></p>
            <button disabled={busy} value="accepted">Accept correction</button>{' '}
            <button disabled={busy} value="rejected">Reject correction</button>
          </form>}
      </section>}
      {review && !report && <p>
        <button type="button" disabled={busy} onClick={() => openReport(review.visit_id)}>
          Open report
        </button>
      </p>}
      {report && <section aria-labelledby="inspection-report">
        <h3 id="inspection-report">Inspection report</h3>
        <p>Viewed submission: <strong>{report.selected_submission.submission_id}</strong></p>
        <p>Effective submission: <strong>{report.effective_submission_id}</strong></p>
        <p>
          {report.selected_submission.submission_id === report.effective_submission_id
            ? 'Viewing the effective seal.'
            : 'Viewing a historical seal.'}
        </p>
        <p><label>Report seal{' '}
          <select
            value={report.selected_submission.submission_id}
            disabled={busy}
            onChange={event => openReport(report.source_visit_id, event.target.value)}
          >
            <option value={report.source_submission_id}>Original submission</option>
            {report.correction_attempts.map(attempt => attempt.follow_up_submission_id &&
              <option key={attempt.follow_up_visit_id} value={attempt.follow_up_submission_id}>
                Follow-up {attempt.follow_up_visit_id} — {correctionLabels[attempt.status]}
              </option>,
            )}
          </select>
        </label></p>
        <button type="button" disabled={busy} onClick={() => openReport(report.source_visit_id)}>
          Show effective seal
        </button>{' '}
        <button type="button" disabled={busy} onClick={() => setReport(undefined)}>
          Close report
        </button>
      </section>}
      {viewedSubmission && <div aria-live="polite">
        <h3>{report ? 'Report documents' : 'Sealed submission'}</h3>
        <dl>
          <dt>Visit</dt><dd>{viewedSubmission.visit_id}</dd>
          <dt>Submission</dt><dd>{viewedSubmission.submission_id}</dd>
          <dt>Accepted revision</dt><dd>{viewedSubmission.accepted_revision}</dd>
          <dt>Submitted at</dt><dd>{viewedSubmission.submitted_at}</dd>
        </dl>
        <ol>{viewedSubmission.documents.map(document => <li key={document.document_instance_id}>
          <h4>{document.title ?? `Document ${document.ordinal}`}</h4>
          <dl>
            <dt>Pinned form version</dt><dd>{document.form_version_id}</dd>
            <dt>Document revision</dt><dd>{document.revision_id}</dd>
          </dl>
          <h5>Accepted answers</h5>
          <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
            {JSON.stringify(document.answers, null, 2)}
          </pre>
          <h5>Evidence references</h5>
          {document.evidence.length ? <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
            {JSON.stringify(document.evidence, null, 2)}
          </pre> : <p>No evidence references.</p>}
          <details>
            <summary>Pinned form definition</summary>
            <pre style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>
              {JSON.stringify(document.definition, null, 2)}
            </pre>
          </details>
        </li>)}</ol>
      </div>}
    </section>}
    {result && <section role="status">
      <h2>Assignment created</h2>
      <dl><dt>Visit</dt><dd>{result.visit_id}</dd><dt>Assignment</dt><dd>{result.assignment_id}</dd>
        <dt>Expires</dt><dd>{result.expires_at}</dd></dl>
    {result.documents && <>
      <h3>Issued documents</h3>
      <ol>{result.documents.map(document => {
        const version = versions.find(v => v.form_version_id === document.form_version_id)
        return <li key={document.document_instance_id}>
          {version ? `${version.title} (revision ${version.draft_revision})` : document.form_version_id}
        </li>
      })}</ol>
    </>}
    </section>}
  </main>
}

createRoot(document.getElementById('root')!).render(<App />)
