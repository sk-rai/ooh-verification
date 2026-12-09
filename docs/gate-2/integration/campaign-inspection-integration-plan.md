# Optional campaign inspections

## Agreed behavior

Campaigns continue to organize vendors, dates, locations, photos, videos and
GPS activity. Inspection work is enabled by explicit assignment within a
campaign. A client may publish forms without assigning any to a campaign.
A media-only campaign, including a CorrExPerts-style workflow, has no form
requirement for capture, upload or campaign completion.

| Work | Issue | Completion |
|---|---|---|
| Media only | Existing campaign vendor assignment | Existing media and campaign behavior |
| One form | One v2 inspection visit | One draft and sealed submission |
| Forms completed separately | Separate v2 visits under the same campaign | One draft and seal per visit. Intended order can be conveyed to the vendor. |
| Two forms completed together | One v3 visit with two published versions pinned in order | Separate editable document drafts with one atomic seal |

An enforced prerequisite between independent visits is a later feature.
The current v3 profile supports exactly two documents. Published versions
remain immutable. An issued visit keeps its original forms and order after a
template is revised.

## Accepted baseline

The current campaign web workflow creates and assigns campaigns to vendors.
Campaign photos and videos use existing media paths and their respective
verification rules. The Gate 2 local owner page issues published v2/v3 forms
and shows history, corrections and selected/effective reports. Inspection
visits have their own assignment and workflow pins. Campaign linkage is new.

Local Android v2/v3 acceptance covered normal discovery, offline drafts,
pending photo recovery and exact submission replay. The two-document live
checkpoint was Android `8292183` against backend
`1181510f3f7bbde242fa4e8057efadfe09220388`. See the
[localhost acceptance checkpoint](multi-document-checkpoint.md) and
[v3 wire contract](android-v3-wire-contract.md).

## Proposed implementation sequence

1. **Backend contract and lifecycle.** Propose an additive, optional campaign
   link at inspection issuance. Validate tenant and owner scope, campaign
   membership and vendor eligibility in the issuance transaction. Pin campaign
   and location/site context where the work requires a specific site. Bind the
   campaign and ordered form versions to the issuance idempotency request.
   Existing inspections remain discoverable under their existing rules.
   Define whether a correction follow-up inherits campaign and site context.
2. **Owner web flow.** On Campaign Details, let owners select an eligible
   campaign vendor and published versions. Use distinct choices for issuing
   separate visits and issuing one ordered two-form visit. Show who is assigned,
   which version was issued, status, and links to existing sealed review.
   Preserve campaign creation and existing media navigation with zero forms.
3. **Android flow.** Surface explicitly linked visits from Campaign Details
   and reuse the accepted inspection renderer, cache, evidence queue and retry.
   Use stable tenant, vendor, visit and assignment-generation keys. Preserve
   discovery for standalone inspections and retry availability after a sealed
   visit leaves live discovery. Older campaign clients should continue to
   load campaigns and upload media through their existing routes.
4. **Evidence policy follow-up.** Keep campaign media verification unchanged
   in the first slice. Gate 2 continues to verify original bytes, signing key
   eligibility and exact document/item/field/slot binding. If a pilot requires
   an inspection original to satisfy campaign checks too, specify how one
   original receives both results, which campaign policy and location version
   apply, and whether pending or flagged evidence may satisfy a required slot.
   Validate photo and video behavior independently. Video form slots are deferred.

## Reconciliation of independent reviews

**REVISE, pending approval of the following contract.** Both reviews support
optional campaign inspections and one v2 visit as the first slice. The ChatGPT
review evaluated the documents. The Codex review inspected source. Neither
establishes campaign-linked acceptance or the oldest compatible Android build.

| Topic | Source finding and proposed disposition |
|---|---|
| Membership identity | `CampaignVendorAssignment.assignment_id` is already a UUID per occurrence. Both removal endpoints hard-delete the row. Reuse that UUID and store an immutable historical link scoped to campaign, tenant, owner and vendor. Avoid a cascading reference to the live membership. A separate membership generation or a wholesale soft-delete migration is unnecessary for this slice. |
| Ongoing access | Require current exact campaign membership and current inspection assignment for linked discovery, direct package access, capture, submission and vendor replay. Discovery can filter, but write routes must recheck. Re-add produces a new occurrence and cannot restore the old visit. Existing owner history remains accessible under its own authorization. |
| Dates | Require an active campaign window at issuance and cap the immutable visit expiry at the campaign end as read at issuance. Use the server clock and preserve the existing expiry comparison, which rejects after the deadline. Later campaign date edits apply to newly issued visits. An early stop needs explicit revocation or membership removal. A new revoke UI is a separate product decision. |
| Replay and uploads | Preserve submit ordering: authorize current access, look for a committed exact replay, then check the open-visit deadline before any new work. Time expiry permits authorized acknowledgement recovery for a committed submit. Removal, revocation, generation mismatch or access loss denies vendor recovery. New finalization after the existing reservation deadline remains blocked even for previously admitted bytes. Preserve existing capture replay semantics and hold local work on access loss. |
| First release shape | Issue one visit to one vendor with one key. Include the campaign, exact membership, selected form and relevant site/deadline inputs in the issuance request identity. Show linked status in Campaign Details. Keep Home and Campaign Details on the same cached visit. A representative older APK must retain its media workflow. Review vendor capability before issuance where the work is expected. |
| Historical context and corrections | Retain the original campaign reference and any site context actually selected. Expose that context in the linked review when available. Defer linked correction issuance until inheritance and authorization are agreed. Preserve standalone corrections and existing reports. |
| Evidence policy | Keep campaign media verification and Gate 2 receipt checks independent. Linking grants no campaign verification status and no eligibility for campaign-gallery items as inspection evidence. Defer dual verification, video slots, offline grace, bulk issuance and enforced prerequisites. |

### Candidate transaction design for review

Use an optional immutable link keyed by visit, with the issued campaign and
membership occurrence IDs and scoped context. Keep existing campaign deletion
and historical retention behavior explicit. Verify campaign and membership
identity together during issuance and lock the live occurrence through commit.
Preserve the existing tenant → vendor → visit lock order for vendor operations.
Evaluate taking a shared lock on the exact membership after the visit lock,
with deletion taking a conflicting lock on that row. Inventory both removal
routes and any cascade or bulk path before finalizing the order. Use the same
check at storage admission and finalization, including the existing recheck
after storage I/O. Confirm both transaction orders in disposable PostgreSQL
under restricted runtime credentials. This is a candidate design, with no
schema or API changes authorized by this review.

Source references: [membership model](../../../backend/app/models/campaign_vendor_assignment.py),
[assignment removal](../../../backend/app/api/assignments.py),
[campaign removal](../../../backend/app/api/campaigns.py),
[inspection authorization](../../../backend/app/core/inspection_authz.py),
[capture finalization](../../../backend/app/services/inspection_capture.py),
and [submit replay](pipeline_api.py).

## First local acceptance slice

Use a synthetic media-only campaign and a campaign with two vendors and one
published v2 visit. Compare media verification and tracking to the existing
baseline. Verify campaign membership, wrong-owner and wrong-tenant denial and
issuance retry. On Android, open the linked visit, capture evidence and recover
an editable draft offline. Drop the first success response and verify that the
original seal is recovered exactly once. Exercise expiry and vendor removal
while work is queued according to the agreed lifecycle rules. Check both
removal orderings versus evidence admission/finalization and submission,
including removal during storage I/O. Show that re-add cannot revive queued
work, a committed submit can replay after time expiry, and an uncommitted
request cannot use replay to bypass it. Cover cross-vendor direct routes,
changed issuance scope under the same key, account switching, original
history after removal, and evidence substitution across the two media paths.
Run a representative older APK against campaign photo, video, tracking and
completion paths. The emulator Room-write failure check remains open. Treat
it as an Android acceptance case rather than a prerequisite to reviewing
the backend contract.

Once that path passes, test two independent visits and one ordered v3 visit.
Prove separate completion for independent visits and atomic completion for
the v3 pair. Preserve the accepted document order, photo scope, replay results,
and existing sealed fixtures. Hosted staging and release work remain separate.

## Local backend rehearsal checkpoint

The optional linked v2 backend slice passed disposable PostgreSQL rehearsal
at migration `033_inspection_campaign_link`. Existing v2 and v3 standalone
regressions passed and all 59 pre-existing seals in the regression snapshot
were preserved. The port 8003 acceptance server remains on its earlier
snapshot.

- The migration passed upgrade, empty-link downgrade, re-upgrade, and
  populated downgrade refusal. The immutable link retained the original
  membership occurrence after removal and re-add.
- Linked v2 issuance passed expiry capping, exact retry, changed-scope
  conflict, discovery, and access denial after membership replacement.
- Both campaign removal HTTP handlers serialized with issuance and submit
  in both transaction orders. Removal-first produced no link or seal.
  Issuance-first preserved historical linkage. Submit-first preserved the
  original seal and denied vendor replay after removal.
- Both capture finalization orderings passed. Removal during storage I/O
  prevented a receipt. Finalization-first preserved one eligible receipt
  and denied retry after removal.
- Date expiry allowed exact acknowledgement recovery for a committed
  submission and blocked a first submission. A fresh linked visit could
  no longer be issued after the campaign window closed.
- A dedicated restricted runtime role completed linked issuance, package
  load, capture, submit, replay and HTTP removal. The seal, receipt and
  link remained intact. The temporary role was removed.

Local evidence paths:

- `/tmp/tc-campaign-033-standalone.J6XasG/standalone.log`
- `/tmp/tc-campaign-submit-race.aTXRl0/check.txt`
- `/tmp/tc-campaign-issue-race.i62VzB/check.txt`
- `/tmp/tc-campaign-033-runtime.o0mUqe/check.txt`

Owner Campaign Details, Android campaign navigation, older-client media
compatibility and hosted acceptance remain separate checks.

## Local owner web rehearsal checkpoint

The development-gated Campaign Details Inspections tab passed TypeScript and
browser checks against the `033` rehearsal copy. Overview, Vendors and Photos
did not request inspection data. The media-only campaign showed no assigned
inspections. The owner endpoint denied a same-tenant wrong owner, another
tenant and the vendor. The browser showed both submitted history and an
unfinished visit whose membership was removed.

Single-form issuance used the selected published form and exact membership.
The first POST committed, and the browser deliberately dropped the response.
A reload in the same tab restored the saved attempt. Retry used the same URL,
idempotency key and request body, recovered the original acknowledgement, and
cleared the pending attempt. The database showed one linked visit and one
issuance record at revision 0.

- Owner read API `/tmp/tc-campaign-033-owner-read.E5WVYd/check.txt`
- Browser read rehearsal `/tmp/tc-campaign-web-read.E2mzm3`
- Browser issuance and retry rehearsal `/tmp/tc-campaign-web-issue.GXglB1`

Campaign-linked Android navigation, media upload and older-APK compatibility,
and hosted acceptance remain separate. The browser retry was tested across a
reload in the same tab.
