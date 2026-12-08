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

## Decisions to review before implementation

- Choose the campaign and campaign-vendor association identifiers to link,
  including behavior if a vendor is removed and later reassigned. Preserve
  historical references when campaigns or associations are archived.
- Define how campaign dates, visit expiry, reassignment and removal affect
  new work, queued uploads, and finalization. Preserve current-access checks
  and decide explicitly how each case affects exact acknowledgement recovery.
- Decide whether vendor selection and one or more independent visit issuances
  use individual confirmations or an idempotent batch with explicit partial
  results. A combined two-form visit must remain atomic.
- Decide how older Android versions indicate campaign-linked inspection work
  and how the newer app avoids showing the same visit twice across entry points.
- Define whether the owner report displays campaign context and how that context
  stays readable after archival or correction.

## First local acceptance slice

Use a synthetic media-only campaign and a campaign with two vendors and one
published v2 visit. Compare media verification and tracking to the existing
baseline. Verify campaign membership, wrong-owner and wrong-tenant denial and
issuance retry. On Android, open the linked visit, capture evidence and recover
an editable draft offline. Drop the first success response and verify that the
original seal is recovered exactly once. Exercise expiry and vendor removal
while work is queued according to the agreed lifecycle rules.

Once that path passes, test two independent visits and one ordered v3 visit.
Prove separate completion for independent visits and atomic completion for
the v3 pair. Preserve the accepted document order, photo scope, replay results,
and existing sealed fixtures. Hosted staging and release work remain separate.
