# Gate 2 linked v2 production release closure

## Release

- Android: 1.6.0, version code 20
- Published: December 21, 2026, 15:07 IST (09:37 UTC)
- Production backend: 4ea7def2c2735fbae682e9dfab30b69a612a1702
- Production database: 034_evidence_upload_attempt
- Linked v2 general availability: enabled
- V3: disabled in production

## Acceptance results

- Elevator AMC door service: HTTP 201, one sealed submission,
  one finalized conditional photo.
- Lift handover threshold review: HTTP 201, one sealed submission,
  two distinct finalized photos.
- Completed webapp reports and photographic evidence verified.
- Cross-tenant and same-tenant customer isolation passed.
- Unauthorized inspection issuance rejected.
- Production general availability configuration verified.
- Physical-device installation passed.
- Physical-device authentication, campaign discovery and
  inspection screen access passed.

## Production acceptance records

Campaign: CAM-2026-LETA
Vendor: 9BIZMV

Elevator AMC submission:
a7e8ba6f-6361-47ec-a85e-8099ceac838d

Lift handover submission:
3ca4c514-54cf-49a7-a1eb-bc42a6f26a7b

Both submissions accepted at revision 1.

## Outstanding verification

Physical-device in-place update from the preceding production
version remains unverified. Keep this item open until confirmed.

## Next development milestone

Review Gate 3 requirements and prepare backend, webapp and Android
implementation and staged acceptance.

Keep v3 disabled in production throughout development and testing.
