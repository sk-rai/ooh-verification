# Owner configurable-form pilot

The authenticated owner workflow uses the three existing demo templates. A template becomes a tenant-owned draft, an immutable published form version, then a campaign-linked inspection issued to an existing eligible vendor membership. Each assignment has one document and two observations. V2 controls the result, fixed-scale measurement, severity and conditional photo rules. The descriptive sample observation labels are shown in the owner template selection. Android v2 uses its issued observation order.

## Production pilot deployment

The existing schema revision is `034_evidence_upload_attempt`. This change needs no schema migration. Retain the existing production database URL, storage configuration, startup command and Dockerfile settings. Deploy the reviewed branch `codex/gate2-owner-pilot` to the existing production API with auto-deploy off. Configure these four API environment values together before deployment.

| Variable | Value |
| --- | --- |
| `GATE2_LINKED_V2_ENABLED` | `true` |
| `GATE2_PILOT_OWNER_EMAIL` | `rai_sk@yahoo.com` |
| `GATE2_PILOT_VENDOR_ID` | `9BIZMV` |
| `GATE2_PILOT_CAMPAIGN_ID` | `3e0eb45b-2534-4724-8a5a-6e6e7bc6ada6` |

Deploy the same branch to the existing web frontend with `VITE_GATE2_CAMPAIGN_INSPECTIONS=true`. Keep its current API origin, build and publishing settings. The owner UI discovers permission through the authenticated API. The approved campaign and account are scoped by the backend. V3 stays disabled.

Verify `/health` and the registered v2 routes, then sign in as the approved owner. Open **Campaigns**, **Test Verification** (`CAM-2026-LETA`), then **Inspections**. Check the campaign is active and the vendor membership for `9BIZMV` is eligible. The recorded campaign expiry was December 20, 2026 at 23:59 IST. Extend the approved test campaign if needed before issuing.

Select **Manage forms**, choose a demo template, save a draft, then publish its revision. Select the vendor and published form and click **Issue inspection**. Repeat for a second form if required. Record the returned visit and published version IDs through the owner campaign listing. No production inspection should be issued before the approved user performs this step.

After Android submits, refresh the campaign Inspections tab. Select **View completed inspection** to inspect the sealed answers, evidence binding, original photo and manifest digest. Download the report JSON for exact read-back. The existing admin sample PDFs remain available. A customer-facing completed PDF export is a follow-up.

Verify database state through a read-only query scoped to the issued visit IDs, tenant, owner, campaign and vendor. Check one sealed submission per visit, accepted revision, immutable campaign link and exact evidence binding. Verify the original photo can be retrieved through the authenticated report endpoint. Keep the Android pilot internal until owner and Android acceptance complete.

For rollback, set `GATE2_LINKED_V2_ENABLED=false` on the API and `VITE_GATE2_CAMPAIGN_INSPECTIONS=false` on the web service and redeploy. Preserve the additive database schema and any sealed records.

## Local verification

The isolated PostgreSQL 18 synthetic rehearsal at revision 034 successfully ran all three demo draft and publish requests, issued each as a linked v2 inspection, confirmed identical vendor Home and campaign discovery, read an existing sealed submission and checked its exact evidence binding with a synthetic storage adapter. Missing evidence, open report and outside-pilot campaign requests were rejected. The owner profile returned its tenant ID. The hosted Android and production owner checks remain to be completed.
