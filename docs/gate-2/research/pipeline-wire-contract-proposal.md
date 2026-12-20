# Gate 2 pipeline wire contract proposal

**Status — Approved wire design.** Semantic baseline: d4c05233be9e64addb20e7b62f60d8d5012e6750. Android offline checkpoint: ef41c55 (reported). Gate 1 transport reference: 3a1a9b714b8ab0418f5d70693b97e6ae6e331b7f. The routes below specify the proposed first slice. A tested Gate 2 backend SHA is pending.

## Live IDs and evaluator adapter

Use lowercase, hyphenated UUID text for persisted UUID identities: tenant, owner, visit, assignment, document, form version, repeat item, client capture, reservation, receipt, evidence, key, submission and document revision. This applies to package.repeat_items and the keys of answers.items. Keep package.vendor_id as the canonical authenticated vendor code, such as PL8002. It must match [A-Za-z0-9][A-Za-z0-9_-]{0,63} in full and is case-sensitive. Resolve it from the authenticated vendor record, never from a request-supplied alias. Pin that exact value for the assignment and its receipts, with no normalization or rename in place. A replacement assignment uses a new generation and retains the old receipt scope. This slice uses no vendor UUID. Field, slot and capability IDs retain the frozen case-sensitive ASCII grammar.

At the evaluator boundary, prefix each UUID-backed identifier with u_ and reverse that mapping by schema position when constructing HTTP diagnostics and results. Transform item keys and target references as well as identity values. Never transform a user answer or derive identity from labels or display order. A vendor code that already meets the grammar passes through. The package.repeat_items list is authoritative for evaluation and sealed projection. Test digit-leading and letter-leading UUIDs and a display reorder while preserving stored order and receipt identity.

Every Gate 2 generation is an integer in 1..9007199254740991 inclusive across package, query, capture, submit and response fields, including fields inherited from the Gate 1 DTOs. Apply the narrower Gate 2 validation before authorization or persistence of request values. Reject non-integers and out-of-range query or body values with 422 INVALID_REQUEST. Reject incompatible stored generations before serving a package, reserving or finalizing evidence, or accepting a submission. Never coerce, truncate or round them. Test 9007199254740991 and 9007199254740992 at the HTTP boundary.

## Load

GET /api/v2/inspection-visits/{visit_id}/package?owner_client_id={owner}&assignment_id={assignment}&generation=1&client_capability=repeat-same-item&client_capability=conditional-photo&client_capability=fixed-scale-decimal

Use a vendor bearer token and X-Tenant-ID. Apply current account and assignment access before serving the package. client_capability is repeated. An omitted list is empty. Ignore unknown well-formed capability IDs and reject duplicate or malformed values with 422 INVALID_REQUEST. Report missing IDs in package declaration order:

    HTTP 409
    {"detail":{"code":"UNSUPPORTED_CAPABILITY","missing_capabilities":["conditional-photo","fixed-scale-decimal"]}}

HTTP 200 envelope: profile (string), revision (nonnegative integer), expires_at (RFC 3339 UTC timestamp), package (object). Package has the frozen pipeline shape with live IDs mapped as above. The complete sanitized semantic example is .package from the hash-verified pipeline fixture. There are no cases or expected outputs in the HTTP package. Android checks profile, package.rule_version and package.required_capabilities before rendering. A capability rejection leaves the draft intact.

## Capture

Use Gate 2 versioned routes on the same backend. Reuse the Gate 1 capture DTO fields and storage implementation at the reference SHA. Gate 1 routes remain scoped to Gate 1 visits. Gate 2 routes accept Gate 2 targets. This routing separation is proposed for implementation.

| Operation | Route relative to /api/v2/inspection-visits/{visit_id} | Request | Success |
| --- | --- | --- | --- |
| Reserve | POST /capture-reservations | InspectionCaptureRequest JSON | 201 fresh, 200 replay. InspectionCaptureReservation. |
| Upload original | PUT /capture-reservations/{reservation_id}/original | Raw application/octet-stream; owner_client_id, assignment_id and generation query parameters | 200. InspectionOriginalStored. |
| Finalize | POST /capture-reservations/{reservation_id}/finalize | InspectionCaptureFinalize JSON | 201 fresh, 200 replay. InspectionCaptureResult. |

The exact DTO source is backend/app/schemas/inspection_capture.py at 3a1a9b714b8ab0418f5d70693b97e6ae6e331b7f. Reserve carries owner_client_id, assignment_id, generation, document_instance_id, field_id, slot_id, repeat_item_id, client_capture_id, upload_key, digest (lowercase SHA-256 hex), and byte_length. Gate 2 requires a repeat_item_id for this item-scoped slot. Finalize adds key_id and signature. Reservation returns the request fields plus reservation_id, visit_id, tenant_id, vendor_id, deadline, replayed and code. Original upload returns code, reservation_id and received_at. Finalize adds receipt_id, evidence_id, received_at, eligible and nullable eligibility_reason to the reservation shape, with code CAPTURE_ACCEPTED. Use the existing signing and exact finalization replay contract. Gate 2 transport uses the detail object defined below.

Pin a capture target for result → photo on each issued item. A receipt establishes the exact target and integrity. The server determines slot applicability at submission time. Submissions carry every offered reference with repeat_item_id, field_id, slot_id and evidence_id. Resolve receipts and verify tenant, vendor, visit, issued item, exact field and slot, document, assignment generation, key eligibility and digest. Every offered reference participates in identity-conflict detection, including hidden slots. An exact, nonconflicting reference on an inactive slot produces no sealed binding.

### Adapt offered evidence references

Resolve the offered repeat_item_id and slot_id against the pinned package. For each resolved receipt, set for_repeat_item_id and for_slot_id from the offered target, and take every recorded scope, target, receipt_id, evidence_id and eligibility value from server records. Check the offered field_id against the slot's declared parent before treating the candidate as an exact match. A valid slot with the wrong offered field is a target mismatch even if the recorded receipt has the correct field.

Keep original offered references in the draft. Deduplicate identical offered references for evaluation only. Compare all distinct candidates for receipt_id or evidence_id reuse, including inactive and unresolved claims, wrong offered fields, and unresolved evidence IDs. Use an evidence ID for identity checking even if it has no matching receipt. Null receipt IDs are never considered equal for identity checking. Multiple distinct eligible exact candidates for one active slot also conflict. An invalid candidate never satisfies a slot.

The HTTP adapter must retain wrong-field and unresolved-evidence candidates for conflict detection and slot satisfaction. Do not drop them or synthesize a receipt. The frozen evaluator cannot express these two wire-only failure states directly. Integrate the adapter's decisions into the same evidence evaluation phase so candidates rejected at the HTTP boundary cannot suppress the missing-required diagnostic. Apply the frozen ordering and deduplication to the combined diagnostics.

- Unknown item or slot claim: EVIDENCE_TARGET_MISMATCH with document_instance_id, repeat_item_id, field_id and slot_id all null. Include the resolved receipt_id if present.
- Known claim with conflicting identity: EVIDENCE_CONFLICT, ahead of other candidate errors. Use the pinned document_instance_id, offered repeat_item_id and slot_id, null field_id, and the resolved receipt_id if present.
- Known claim with no receipt: EVIDENCE_TARGET_MISMATCH at the offered slot with receipt_id null. A known claim with a wrong offered field or wrong recorded target uses the same diagnostic shape with the resolved receipt_id.
- An exact active candidate with an ineligible receipt uses EVIDENCE_INELIGIBLE. An exact, nonconflicting reference on an inactive slot produces no binding or eligibility diagnostic.
- After candidate diagnostics, report REQUIRED_EVIDENCE_MISSING at each required active slot with no valid binding. Both field_id and receipt_id are null for that diagnostic.

## Submit

POST /api/v2/inspection-visits/{visit_id}/submit with the same auth headers and application/json encoded as UTF-8. The request requires profile, rule_version, owner_client_id, assignment_id, generation, document_instance_id, expected_revision, submit_key, answers and evidence. Use the frozen answers.document and answers.items shape and the evidence reference shape above. Use expected_revision from package load. The request carries retained answers; the server independently evaluates the pinned package and seals its own projection. Preserve decimal strings verbatim.

Example case: A is PASS with 2.50 mm. B is FAIL with 3.75 mm and severity minor. Only B requires result → photo. If B changes to NA with an explanation, 3.75 and minor stay in the Android draft. The sealed B item contains only result and explanation, with no photo binding.

Missing required photo example using symbolic fixture IDs for readability:

    HTTP 422
    {"detail":{"code":"SUBMISSION_VALIDATION_FAILED","configuration_errors":[],"errors":[{"code":"REQUIRED_EVIDENCE_MISSING","document_instance_id":"pipeline-document","repeat_item_id":"pipe-b","field_id":null,"slot_id":"photo","receipt_id":null}]}}

Both arrays are required for semantic 422. Preserve frozen ordering and explicit null IDs, and translate persisted IDs back to wire UUIDs. Malformed UTF-8 or malformed JSON returns HTTP 400 with detail.code INVALID_JSON. Structurally invalid but parseable requests, including invalid UUIDs, return HTTP 422 with detail.code INVALID_REQUEST. These envelopes contain a code and no semantic error arrays. Reject duplicate JSON object keys as INVALID_JSON.

Success is HTTP 201 with required fields: code (VISIT_SUBMITTED), submission_id, visit_id, assignment_id (UUID strings), generation (positive integer), accepted_revision (positive integer), submitted_at (RFC 3339 UTC timestamp), manifest_digest (lowercase SHA-256 hex), documents (a required array containing exactly one object with document_instance_id and revision_id UUID strings and digest as lowercase SHA-256 hex), and replayed (Boolean).

The [success response schema](pipeline-submit-success.schema.json) applies to both initial acceptance and replay. Sanitized initial response:

    {"code":"VISIT_SUBMITTED","submission_id":"10000000-0000-4000-8000-000000000001","visit_id":"10000000-0000-4000-8000-000000000002","assignment_id":"10000000-0000-4000-8000-000000000003","generation":1,"accepted_revision":1,"submitted_at":"2026-12-04T12:00:00Z","manifest_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","documents":[{"document_instance_id":"10000000-0000-4000-8000-000000000004","revision_id":"10000000-0000-4000-8000-000000000005","digest":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}],"replayed":false}

Sanitized response for replay of the original bytes:

    {"code":"VISIT_SUBMITTED","submission_id":"10000000-0000-4000-8000-000000000001","visit_id":"10000000-0000-4000-8000-000000000002","assignment_id":"10000000-0000-4000-8000-000000000003","generation":1,"accepted_revision":1,"submitted_at":"2026-12-04T12:00:00Z","manifest_digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","documents":[{"document_instance_id":"10000000-0000-4000-8000-000000000004","revision_id":"10000000-0000-4000-8000-000000000005","digest":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}],"replayed":true}

Example sealed read-back using symbolic IDs. This is a database verification artifact rather than an additional public route:

    {"submission_id":"synthetic-submission","accepted_revision":1,"sealed":true,"items":[{"repeat_item_id":"pipe-a","answers":{"result":"PASS","measurement":{"value":"2.50","scale":2,"unit":"mm"}}},{"repeat_item_id":"pipe-b","answers":{"result":"FAIL","measurement":{"value":"3.75","scale":2,"unit":"mm"},"severity":"minor"}}],"evidence":[{"repeat_item_id":"pipe-b","field_id":"result","slot_id":"photo","receipt_id":"synthetic-receipt-b","evidence_id":"synthetic-evidence-b"}]}

The acceptance read-back checks exactly one sealed row, its pinned document revision and digest, ordered values, and exact item-two evidence membership. The abbreviated example shows the fields to verify.

## Replay and conflicts

Persist the exact UTF-8 request bytes, including submit_key, before the first send. The server hashes those exact body bytes using SHA-256 before parsing or reserialization. Hash the representation received by the handler and disallow non-identity Content-Encoding for this route. Whitespace, property order and line endings are part of the digest. Store the digest with the sealed result. A saved attempt is scoped to the authenticated tenant and vendor, visit, assignment and generation. Authenticate and check current access before replay lookup, then check for the stored sealed result before requiring the visit to be open. The same key and digest return HTTP 201 with the original result and replayed=true. Replay is available after sign-in even if package GET returns 409 VISIT_ALREADY_SUBMITTED.

Use detail.code consistently for 409. Return IDEMPOTENCY_PAYLOAD_MISMATCH for an accepted key with a different digest, VISIT_REVISION_CONFLICT with required integer detail.current_revision for a new attempt with a stale revision on an open visit, VISIT_ALREADY_SUBMITTED for a new key on a submitted visit, and ASSIGNMENT_GENERATION_STALE for stale assignment generation. Timeout, transport failure or unreadable acknowledgement keeps the original attempt pending. A definitive validation rejection keeps the draft editable and permits a corrected request with a new key.

## Joint review and backend acceptance

The identifier limits, receipt claim adaptation, and byte-exact digest rule are pinned in this contract. After implementation publish the tested backend SHA and sanitized HTTP captures for package load, missing photo, wrong item, success, exact replay after package 409, changed payload and stale revision. Also test capability rejection, UUID normalization, PASS/FAIL/N/A transitions, decimal boundaries and the sealed projection. Signed Play upgrade acceptance remains separate.

### Required HTTP regression cases

| Case | Expected |
| --- | --- |
| Unknown evidence ID offered to required B photo | B EVIDENCE_TARGET_MISMATCH with receipt_id null, then B REQUIRED_EVIDENCE_MISSING. |
| Valid B photo slot with wrong offered field and a resolved receipt | B EVIDENCE_TARGET_MISMATCH with the resolved receipt ID, then B REQUIRED_EVIDENCE_MISSING. |
| Same evidence and receipt offered for hidden A photo and required B photo, in either input order | A EVIDENCE_CONFLICT, then B EVIDENCE_CONFLICT, then B REQUIRED_EVIDENCE_MISSING in pinned A/B order. No accepted binding. |
| Accepted submit key with only JSON whitespace changed | HTTP 409 IDEMPOTENCY_PAYLOAD_MISMATCH. Replay original bytes afterward and expect HTTP 201, replayed=true, identical sealed IDs and revision, and one sealed row. |

For the three evidence cases, assert HTTP 422, the full diagnostic objects in order, no sealed submission, and no revision change. Exercise an unmatched item or slot separately to verify null target fields and unmatched ordering.