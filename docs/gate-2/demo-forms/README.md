# Admin demo forms

## Research basis

The earlier industry inspection research (6 December) prioritizes elevator annual maintenance and service verification, then facility/fire rounds. Its source inventory and commercial roadmap are retained in the workspace under `docs/gate-2/research/industry-inspection/`. Public source material established workflow themes; redistribution rights for issuer internal templates were not established.

- [Liftinstituut inspection application forms](https://www.liftinstituut.nl/aanvraagformulieren-keuringen/) distinguishes initial inspections, modifications and other equipment categories. These are application documents, rather than authenticated complete internal inspection checklists.
- [TÜV SÜD lift maintenance checklist](https://www.tuvsud.com/en-sg/knowledge-hub/articles/lift-inspection-checklist), June 2023, provides maintenance topics organized around entrances, car, equipment and pit.
- [TÜV SÜD escalators and moving walkways](https://www.tuvsud.com/en-gb/industries/real-estate/inspection-services/escalators-moving-walkways-inspections) describes mechanical, electrical and safety examination themes.
- [Hong Kong EMSD maintenance sample forms](https://bestpractice.emsd.gov.hk/en/lift-and-escalator-installations/useful-forms) provides public lift and escalator maintenance guidance, including clearance observations.

The three TrustCapture templates use independently written prompts. They illustrate customer-defined service record and evidence policies and convey no regulatory or certification decision. No issuer logos, official forms or proprietary certification materials are bundled.

## Catalogue

| Template | Observations | Evidence policy |
|---|---|---|
| Elevator AMC door service | Car entrance, landing entrance | Photo required only on FAIL |
| Lift handover threshold review | Two entrance thresholds | Photo required on PASS or FAIL |
| Escalator step-skirt service | Left and right observation points | Photo optional on PASS, required on FAIL |

Each JSON packet has the demonstration context, public references, and a `draft` object shaped exactly for `POST /api/v2/inspection-form-drafts`. The PDF displays the same fields, conditions, evidence policies and observation descriptions. PDFs are printable demonstration counterparts; submit validation and photo admission are handled by the application.

All three drafts pass the existing server authoring validator. The current v2 issuance routine allocates two repeat-item UUIDs and supports the reviewed `result`/`photo` target. The presentation descriptions and demo asset IDs live in the packet, not in the issued rule contract. The Android renderer displays numbered observations. Android execution of the additional photo-policy variants still requires acceptance. A full customer-specific, multi-section checklist, measured acceptance thresholds, and durable asset IDs require further product work.

## Admin access

The standard backend includes these authenticated endpoints independently of the linked v2 feature flag:

- `GET /api/admin/demo-forms`
- `GET /api/admin/demo-forms/{demo_id}/json`
- `GET /api/admin/demo-forms/{demo_id}/pdf`

The admin dashboard's **Demo inspection forms** section downloads both formats using the existing admin bearer token. Public, vendor and ordinary owner sessions are denied. Files are static synthetic assets from `backend/app/demo_forms/`; listing and downloads require no form or customer table writes.

## Reproduce and verify

Run `python docs/gate-2/demo-forms/generate_pdfs.py` with ReportLab installed to regenerate the printable PDFs. From the repository root, run `PYTHONPATH="$PWD/backend:$PWD/docs/gate-2/integration" python3 -B docs/gate-2/demo-forms/verify.py` for the local authentication, route and draft checks.

## Production acceptance — closed 20 December 2026

The API and static web deployments succeeded at commit `dd9d39850c57ab8acd3698fdfcb71842fd100006` on `codex/gate2-demo-form-library`.

- Production API deployment started at 14:31:43 IST and static web deployment at 14:34:55 IST. Both became Live. The production schema remains at `034_evidence_upload_attempt`.
- `/health` and Android version 19 version-check returned HTTP 200. Campaign media upload and GPS routes remain registered, with linked v2 and v3 disabled.
- All three admin GET endpoints appeared in production OpenAPI with authentication. Anonymous catalogue, JSON and PDF requests returned HTTP 403.
- The founder signed in to the production Super Admin dashboard, opened the demo library, and successfully downloaded all three JSON/PDF pairs. The screenshots showed the three cards and buttons correctly displayed.
- SHA-256 comparison of the six downloaded files against their pinned repository assets returned an exact match for every file. The founder also confirmed the rendered PDFs and displayed forms.

This closes the admin-only demonstration catalogue milestone. The original release supports two-observation v2 draft examples with conditional photo rules; customer-facing issuance and additional Android photo-policy variants remain acceptance work. Dependency remediation is also tracked separately: the Dec 20 runtime-only npm audit reported 22 findings (3 critical, 11 high, 8 moderate); no dependency update was made during the demo rollout.

## Next release work

1. Completed: deploy and exercise the admin-only library separately from customer-facing linked v2.
2. Expose a production owner form-builder workflow through the authenticated regular dashboard. Reuse the validated draft/publish contract, resolve the actual owner's tenant context, and remove the development-only campaign tab restriction for an approved pilot.
3. Coordinate Android version 20 on the existing two-observation contract. Test one synthetic linked AMC visit end-to-end, including offline evidence and exact retry, then exercise the different photo policies. Preserve media-only behavior.
4. Extend observation labels/identity, section and component count, typed field rendering, template preview, portable sealed reports, and customer-approved acceptance criteria based on pilot feedback. Keep statutory certification workflows and v3 activation separate.
