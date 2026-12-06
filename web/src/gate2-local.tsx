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
  const [message, setMessage] = useState('')

  const storageKey = (s: Session) => `gate2-assignment:${s.tenant}:${s.owner}`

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
      const [forms, people] = await Promise.all([
        api<{ versions: Version[] }>('/api/v2/inspection-form-versions', tenant, token),
        api<{ vendors: Vendor[] }>('/api/v2/inspection-assignable-vendors', tenant, token),
      ])
      setVersions(forms.versions)
      setVendors(people.vendors)
      setAttempt(saved ? JSON.parse(saved) : undefined)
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

  function reviewVisit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (!session) return
    const active = session
    const visit = String(new FormData(event.currentTarget).get('reviewVisit') ?? '').trim()
    if (!visit) return

    void run(async () => {
      setReview(undefined)
      try {
        const sealed = await api<HistoricalSubmission>(
          `/api/v3/inspection-visits/${encodeURIComponent(visit)}/submission`,
          active.tenant,
          active.token,
        )
        setReview(sealed)
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) setSession(undefined)
        throw error
      }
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

  return <main style={{ maxWidth: '44rem', margin: '3rem auto', padding: '0 1rem', fontFamily: 'system-ui' }}>
    <h1>Inspection assignments</h1>
    {!session ? <form onSubmit={signIn}>
      <p><label>Tenant ID <input name="tenant" required /></label></p>
      <p><label>Email <input name="email" type="email" autoComplete="username" required /></label></p>
      <p><label>Password <input name="password" type="password" autoComplete="current-password" required /></label></p>
      <button disabled={busy}>Sign in</button>
    </form> : <>
      <button disabled={busy} onClick={() => { setSession(undefined); setResult(undefined); setReview(undefined); setMessage('') }}>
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
    {session && <section aria-labelledby="historical-review">
      <h2 id="historical-review">Review a sealed visit</h2>
      <form onSubmit={reviewVisit}>
        <p><label>Visit ID <input name="reviewVisit" required /></label></p>
        <button disabled={busy}>Load sealed submission</button>
      </form>
      {review && <div aria-live="polite">
        <h3>Sealed submission</h3>
        <dl>
          <dt>Visit</dt><dd>{review.visit_id}</dd>
          <dt>Submission</dt><dd>{review.submission_id}</dd>
          <dt>Accepted revision</dt><dd>{review.accepted_revision}</dd>
          <dt>Submitted at</dt><dd>{review.submitted_at}</dd>
        </dl>
        <ol>{review.documents.map(document => <li key={document.document_instance_id}>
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
