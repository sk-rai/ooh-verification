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

## Local PDF follow-up

The local owner report can download a PDF for the selected two-document seal.
The PDF preserves pinned document order, exact measurements, and evidence
placement. A disposable regression verified the original, waiting, accepted,
and rejected views, denied access outside the owner scope, and returned an error
without a partial PDF when evidence integrity could not be verified. Browser
downloads of the original and effective records passed. The normal web bundle
matched the pre-change baseline byte for byte. Regression log:
`/home/lynksavvy/tc-pipeline-8003/inspection-pdf.FUoeg3/check.txt`.

## Android v2 localhost acceptance

PASS as reported by the Android operator on 7 December 2026. Android used
`codex/gate2-android-offline-preview` at `d047e11` plus uncommitted changes.
The disposable backend on port 8003 was
`1181510f3f7bbde242fa4e8057efadfe09220388`.

- Regular Home → Inspections discovered and opened a published v2 form.
  Force-stop, airplane mode and removal of the localhost tunnel preserved an
  editable draft and pending Observation 2 photo. An offline edit survived a
  second restart. Reconnecting synced the photo and exact replay recovered the
  original acknowledgement after a lost success response.
- Read-only database and replay checks verified one seal for visit
  `2f4f40e4-0f5b-493e-9c34-64c3fe7248ca`, submission
  `624cfdf8-f2e2-4537-84ba-688482acd4e7`, revision 1. The ordered answers are
  PASS `2.50 mm` and FAIL `3.75 mm` with severity `minor`. The only photo is
  bound to Observation 2, `result` → `photo`. The submit key and request SHA-256
  matched the Android values.
- The same-install isolation test used a separate pending submission. The
  alternate vendor saw neither the saved inspection nor its retry entry, and
  Android sent no retry for the first account. Inspection unit regressions and
  the pending-submission instrumentation test passed as reported. No Room
  migration was added.

## Android v3 two-document localhost acceptance

**PASS on 8 December 2026.** Android checkpoint `8292183` was reported clean on
`codex/gate2-android-v3-local`, based on v2 baseline `1dec678`. The live run used
disposable backend `1181510f3f7bbde242fa4e8057efadfe09220388` on port 8003.
Android notes are in `docs/gate-2/android-offline-preview.md` at `8292183`.

- The regular vendor flow discovered and opened both documents in issued order.
  Both drafts and the pending photo survived an offline force-stop and cold
  launch. After reconnecting, one photo synced and the first submit sealed both
  documents at revision 1.
- Android deliberately dropped the first HTTP 201. After a cold launch the
  sealed visit was absent from live discovery and the saved retry remained
  available. Android sent the exact saved request and received HTTP 201 with
  `replayed=true`.
- Read-only backend checks before and after replay found one sealed submission
  for visit `1358c057-d754-4d55-b355-87aeac52e393`. Submission
  `5294a775-9a22-4df1-a8e4-d625a9965e27` remained at revision 1. Request SHA-256
  `bcfe86f56f24b0cddf9a29c34fa5c164c0dd9fdc16e8f35364cec377a875dc2d` and manifest
  digest `d35ff937db9e41e205c47a99ed844739fdecdd127c16c180d2be5d899dddd307`
  matched the initial seal.
- Ordered document revisions remained `83d49a2d-d6ea-4e79-9ac5-83096ef9be6e`
  and `973aa704-cc28-420b-9eda-689de4a4f83a`. The sole photo binding remained on
  Document 1 → Observation 2 → `result` → `photo`. Document 2 had no evidence
  bindings.
- The Android document-switching fix passed targeted regressions as reported.
  The specific Room-write failure case remains unverified on the emulator.

See the [v3 Android wire contract](android-v3-wire-contract.md).
The local owner page supports ordered issuance, historical review, correction
decisions and effective/pinned report selection. The PDF follow-up above is a
separately tested uncommitted local patch.

## Campaign integration proposal

The agreed model keeps inspection forms optional per campaign. One form can
be issued as a v2 visit, independent work can use separate visits, and two
forms that must be submitted together use one ordered v3 visit. See the
[campaign inspection integration plan](campaign-inspection-integration-plan.md)
for the proposal under review.

## Deferred work after local acceptance

Hosted staging, release acceptance and the signed Play upgrade remain deferred.
The local owner page has no revoke action.
Browser lost-decision acknowledgement and expired-visit fencing under restricted
runtime credentials were not part of the final acceptance run. Report email and
standalone photo delivery remain deferred. Privileged authoring is a separate
roadmap item. The subsequently approved industry research is recorded in the
main checkout.
