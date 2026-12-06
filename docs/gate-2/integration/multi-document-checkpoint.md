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
