# Campaign media upload retries

POST /api/evidence/upload accepts an optional Idempotency-Key header.
Use a stable key per local capture, including captures migrated from app version
1.5.0. Valid keys are 1–128 ASCII characters, starting with a letter or digit,
and may contain periods, underscores, colons and hyphens.

The key is scoped to the authenticated tenant and vendor. Send identical media
bytes and MIME type and retain the form field values across attempts. The field
values for sensor_data and gps_track are fingerprinted as submitted, so retain
their original JSON text. Multipart boundaries and filenames may change.
Campaign ID and code may be interchanged when they resolve to the same campaign.

A committed replay returns HTTP 201, the original response body, and
Idempotency-Replayed: true. A changed payload returns HTTP 409 with
EVIDENCE_UPLOAD_KEY_PAYLOAD_MISMATCH. An invalid key returns HTTP 400.
A replay whose evidence has been deleted returns HTTP 410. Requests without the
header continue to create media using the existing contract.

Apply Alembic 034_evidence_upload_attempt before enabling a backend that accepts
the header. Apply evidence-upload-runtime-grants.sql with the restricted serving
role as the runtime_role psql variable. No existing evidence rows are backfilled.

The short initial transaction stores the fingerprint and allocates a media ID.
The next transaction locks the claim through provider upload and persists the
evidence, GPS track and acknowledgement together. A retry after rollback reuses
the same provider object ID and payload. The provider adapters must retain their
stable object naming. Keep persisted claims for the supported retry lifetime.
Migration downgrade refuses a populated table to preserve that contract.
