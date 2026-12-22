# Gate 3A completed inspection PDF checkpoint

## Scope

Completed PDF reporting for existing campaign-linked v2 inspections.

- Generated from authoritative sealed submission records.
- Includes measurements, results, severity, photographic evidence,
  receipt identities and integrity information.
- Preserves issued observation order.
- Includes page numbering.
- Rejects unavailable, corrupted or unreadable evidence.
- Requires authenticated campaign owner authorization.

## Verification

- Local backend candidate build passed.
- Sealed-record PDF generation passed.
- Original-byte SHA-256 verification passed.
- Visual layout review passed.
- Two distinct photographs rendered in their correct observation order.
- Unauthorized PDF access denied.
- Missing or corrupt evidence returned an explicit error.
- Actual browser PDF download returned HTTP 200.
- Browser failure message and retry behavior passed.
- Three persistent renderer regression tests passed.
- Authenticated staging Cloudinary retrieval returned HTTP 200.
- Local PDF candidate retrieved the actual hosted synthetic original
  and generated the completed report successfully.
- Backend PDF feature enabled and disabled states passed.
- Frontend production build passed.

## Independent feature controls

Backend: GATE3_PDF_EXPORT_ENABLED
Frontend: VITE_GATE3_PDF_EXPORT_ENABLED

Both default to disabled. Production v3 remains disabled.

## Remaining deployment acceptance

Deploy the candidate to the separate staging API and frontend,
verify the hosted browser workflow, then review production promotion.

Production deployment is frozen for the prospective customer demonstration.

## Hosted staging acceptance — December 22, 2026

- Staging deployment succeeded at e070f18.
- Authenticated existing sealed report returned HTTP 200.
- Completed PDF download returned HTTP 200.
- Both observation measurements and severity matched the original seal.
- The sole inspection photograph was embedded correctly.
- Submission ID and manifest digest matched the accepted record.
- Final word-wrapping refinement passed local sealed-record retrieval
  and all three persistent PDF regression tests.

Production PDF activation remains pending.
