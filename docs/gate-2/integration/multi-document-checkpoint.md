# Gate 2 local two-document checkpoint

Tested source is commit `351dacd107860bd016bb02aa3260ed6ee0f00b10`
on `codex/gate2-pipeline-local`. The evaluator still uses
`tc-inspection-semantics-v1` with rule version 1. The existing v2
single-document API remains available.

## v3 API

- `POST /api/v3/inspection-assignments` takes `vendor_id`, an ordered
  `form_version_ids` array of exactly two published versions, and optional
  `expires_in_hours`. It requires `Idempotency-Key`. Reordering the pair
  under the same accepted key returns `409 IDEMPOTENCY_PAYLOAD_MISMATCH`.
- `GET /api/v3/inspection-visits` lists open assignments for the authenticated
  vendor. Each visit appears once.
- `GET /api/v3/inspection-visits/{visit_id}/package` accepts
  `owner_client_id`, `assignment_id`, `generation`, and repeated
  `client_capability` query parameters. It returns two ordered
  `documents` entries, each with `ordinal` and `package`. The caller
  must support the combined capabilities of both documents.
- Reserve, original upload, and finalize use the v3 visit prefix and retain
  the capture DTOs. The reservation and receipt are bound to the exact
  document instance, repeat item, field, and slot.
- `POST /api/v3/inspection-visits/{visit_id}/submit` takes visit-level
  `profile`, `owner_client_id`, `assignment_id`, `generation`,
  `expected_revision`, and `submit_key`. The `documents` array follows
  issued order. Each entry carries `document_instance_id`, `rule_version`,
  retained `answers`, and `evidence`.
- Validation checks both pinned packages before any submission is sealed.
  Success is HTTP `201` with one submission ID and two ordered document
  revisions. An exact retry after package closure returns the same result
  with `replayed: true`. The digest covers the original request bytes.
  A whitespace-only change under the same accepted key returns
  `409 IDEMPOTENCY_PAYLOAD_MISMATCH`.

## Local verification

- Migration `030_multi_document_seal` upgraded, downgraded, and re-upgraded
  in disposable PostgreSQL. The seal guard rejected missing and misordered
  documents and accepted a complete ordered pair.
- The v2 HTTP regression passed after the shared seal writer changed.
- `test_pipeline_multi_document.py` exercised publication, assignment,
  discovery, package loading, capture, wrong-document rejection with zero
  submission writes, one atomic seal with two revisions, and exact replay.
- Direct capture checks denied other-tenant and unassigned same-tenant
  vendors. The original reservation, receipt, and evidence counts stayed
  unchanged.
- The local web page created both single- and two-document assignments.
  The browser recovered a dropped v3 acknowledgement after reload and
  sign-in. PostgreSQL showed one saved attempt, one visit, and the two
  requested form versions in order.
- The normal web bundle was byte-identical to the pre-change baseline.

## Remaining acceptance

Privileged authoring and lifecycle corrections require separate scope and
acceptance checks. Regular Android integration and hosted acceptance are
deferred. The signed Play upgrade remains a separate Gate 1 item. The
industry inspection research workstream remains parked pending approval.

## Local correction and report acceptance

Final tested backend and local web SHA:
`e284a110112ea39a0581376917f9f89306bfeffa`.

- Migration `031` added immutable, tenant- and owner-scoped correction issuance.
  Migration `032` preserved existing issuance rows and replay results, backfilled
  current-attempt slots, and added immutable owner decisions and retirement records.
- The local owner flow can issue a linked follow-up, reject and replace an attempt,
  and explicitly accept a sealed follow-up. Only acceptance changes the effective
  result. The original and all follow-up seals and their evidence remain readable.
- Local PostgreSQL tests covered issuance contention, rollback, eligibility races,
  submit versus replacement, storage admission, and restricted-role issuance,
  rejection, replacement after rejection, acceptance, and replay.
- The owner report defaults to the effective seal. An explicit `submission_id`
  selects the original or a linked sealed follow-up. The browser verified all three
  views, their issued document order, and clearing the report on sign-out.
- The browser recovered a lost issuance acknowledgement with the same route, body,
  and key. Decision replay was verified at the API. The normal web build matched
  the pre-change baseline byte for byte.

The final sweep ran v2 transport, evidence, authoring, submission and replay,
and the v3 publication-to-correction-and-report regression. Local report directory:
`/home/lynksavvy/tc-pipeline-8003/gate2-v3-final-sweep.B70StY`. The concurrency,
storage, runtime and browser checks were separate runs.

## Deferred work after local acceptance

Regular Android integration, v3 Android acceptance, hosted acceptance, and the
signed Play upgrade remain separate. The local owner page has no revoke action.
Browser lost-decision acknowledgement and expired-visit fencing under restricted
runtime credentials were not part of the final acceptance run. The report provides
sealed values and evidence references. PDF, email and photo delivery are outside
this slice. Privileged authoring remains a separate roadmap item. The industry
inspection research is parked pending explicit approval.
