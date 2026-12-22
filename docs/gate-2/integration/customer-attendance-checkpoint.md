# Customer attendance and reporting checkpoint

## Scope and evidence

- Report export parity and vendor/date filters for reports, site visits, maps, tracking and campaign analytics were accepted and committed in e609584.
- The historical November–December Corrxperts reports were delivered separately. Their account data remains outside source control.
- Permanent attendance reporting uses authorized roster associations, historical media, GPS samples and sealed inspections; includes zero-record vendors, IST day attribution, distinct site matching and daily/monthly/site CSV, PDF and GeoJSON.
- GPS synchronization groups new samples by UTC collection date, preserves released Android response fields and deduplicates retries against historical upload-date tracks.
- Vendor activity synchronization accepts app openings and customer-specific duty starts/ends with immutable event IDs, timestamp validation and exact replay. Customer lookup and active campaign selection support the Android implementation.
- Absence of a recorded event is unknown app activity. No-record days need review against schedules, leave and pending offline uploads. Duty events are vendor-declared and observed GPS span is not paid duty time.

## Local acceptance

- Attendance backend, cross-customer and cross-tenant isolation, report downloads and consolidated PDF sections: PASS.
- GPS collection-date grouping, concurrent retries, legacy replay, Android self-read and invalid-batch atomicity: PASS.
- Additive migration 035_vendor_activity_events, activity replay, customer-specific duty, access isolation and active campaign picker: PASS.
- Web production build with four prerendered routes: PASS.
- Browser attendance acceptance including app-opening status, duty start/end, daily/monthly/site CSV, PDF, GeoJSON and empty-period behavior: PASS.
- Latest isolated event test: tc_attendance_e8787841. Browser artifacts: /tmp/tc-attendance-browser-x1n34674.

## Deployment and integration

Production is on the Gate 2 line. This reporting branch descends from revision 034_evidence_upload_attempt. Gate 3 has its own additive revision 035_correction_campaign_scope; reconciliation requires an Alembic merge revision with both 035 revision IDs as parents before deploying a combined candidate to the existing Gate 3 staging database. The restricted runtime role needs SELECT and INSERT on vendor_activity_events; the migration owner applies the grants in staging/attendance-runtime-grants.sql.

Android API contract:

- POST /api/tracks/activity/sync accepts {events:[{event_id,event_type,occurred_at,client_id}]}. Event IDs are device-generated UUIDs. Event type is app_open, duty_start or duty_end. occurred_at requires an explicit offset or UTC. app_open uses null client_id; duty events use an eligible customer UUID. The response returns accepted_event_ids. Persist event IDs and original timestamps until acknowledged.
- GET /api/tracks/activity/customers returns eligible customer IDs and company names for duty selection.
- GET /api/vendors/me/campaigns defaults to current active non-expired campaigns. active_only=false explicitly retrieves assigned history. Existing offline work retains its stored campaign and assignment identifiers.
- POST /api/tracks/sync retains existing acknowledgement fields and adds tracks, a list of affected UTC-date rows.

Hosted and Android acceptance remain pending. Production release requires a separate decision following staging verification.

## Combined staging candidate

Both revision-035 branches upgraded to 036_merge_gate3_attendance on disposable databases. Attendance events, active campaign selection, linked correction lifecycle, concurrent corrections, direct cross-membership database guards and the combined production web build passed. Hosted migration uses the staging-only maintenance entrypoint and verifies restricted event and correction permissions.
