# Gate 2 v3 wire contract for Android

Local tested backend `1181510f3f7bbde242fa4e8057efadfe09220388`. The API version
is `/api/v3`. The published semantics profile remains
`tc-inspection-semantics-v1`, with `rule_version: 1` for each document. Exactly
two ordered, pinned document instances are supported in this slice.

Use the confirmed vendor session and `X-Tenant-ID` from the v2 auth handoff.
Apply the same account scope to cache, photo queue and submission retry. There
is no tenant ID in the discovery envelope. Check the tenant and vendor in each
issued package against the session before saving it.

| Operation | Contract |
|---|---|
| `GET /api/v3/inspection-visits` | `assignments` and `next_after_visit_id`. Rows contain `visit_id`, `owner_client_id`, `assignment_id`, `generation`, `revision` and `expires_at`. Use `after_visit_id` for the next page. |
| `GET /api/v3/inspection-visits/{visit_id}/package` | Query `owner_client_id`, `assignment_id`, `generation` and repeated `client_capability`. Response contains `profile`, `revision`, `expires_at` and `documents: [{ordinal, package}, …]` in issued order. Advertise the union of required capabilities. This fixture uses `repeat-same-item`, `conditional-photo` and `fixed-scale-decimal`. Each package carries `document_instance_id`, `form_version_id`, `repeat_items`, `fields`, `slots` and scoped visit identity. |
| Capture | Use the v3 visit prefix with `POST /capture-reservations`, `PUT /capture-reservations/{reservation_id}/original` and `POST /capture-reservations/{reservation_id}/finalize`. The reserve/finalize body names the exact document, item, field and slot, in addition to visit assignment scope. Original upload uses assignment scope in the query and original bytes as the body. Finalize returns `evidence_id` and `receipt_id`. |
| `POST /api/v3/inspection-visits/{visit_id}/submit` | Top level `profile`, `owner_client_id`, `assignment_id`, `generation`, `expected_revision`, `submit_key`, `documents`. Each document has `document_instance_id`, `rule_version`, `answers: {document, items}`, and `evidence`. `items` is keyed by issued item UUID. Each evidence offer contains `repeat_item_id`, `field_id`, `slot_id`, `evidence_id`. Use the issued document order. Measurements preserve decimal strings, units and scale. |

Submit returns HTTP 201 with a single `submission_id`, `accepted_revision`,
`manifest_digest`, and the ordered document revision acknowledgements. The
server seals both documents atomically. Persist the exact UTF-8 JSON bytes,
the v3 route, account, visit, assignment generation and submit key before
dispatch. `replayed` is false for initial acceptance and true for exact replay.
After closure, package load returns `409 VISIT_ALREADY_SUBMITTED`. An exact
retry still returns HTTP 201 with the same submission and ordered revisions.
Changed bytes under the same key, including whitespace, return
`409 IDEMPOTENCY_PAYLOAD_MISMATCH`.

The sanitized trace from the exact-checkpoint regression records discovery,
both packages, a successful capture on Document 1 → Observation 2 → `result`
→ `photo`, a wrong-document rejection, and both 201 acknowledgements. It
includes the reconstructed submit byte string verified against the stored
SHA-256. Document 2 has no accepted photo. The trace is a sealed example;
issue a new open visit for emulator acceptance.

- Trace `/home/lynksavvy/tc-pipeline-8003/android-v3-contract.olkDKm/v3-wire-fixture.json`
- Regression `/home/lynksavvy/tc-pipeline-8003/android-v3-contract.olkDKm/check.txt`
- Wire models in [pipeline_transport.py](pipeline_transport.py), capture
  request schemas in [inspection_capture.py](../../../backend/app/schemas/inspection_capture.py),
  and routes in [pipeline_api.py](pipeline_api.py).
