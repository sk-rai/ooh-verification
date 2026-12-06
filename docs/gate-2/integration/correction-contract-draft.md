# Gate 2 attributed correction contract

Baseline `04ac6ea558e2551b7b497cf16a67edd3564c4343`.
Scope is the disposable local Gate 2 API and owner web page.
Stage 1 is the issuance checkpoint. Stage 2 is required before enabling
owner-facing correction actions.

## Stage 1 — Issue a linked follow-up

`POST /api/v3/inspection-visits/{visit_id}/corrections` requires
`Idempotency-Key`, `source_submission_id`, and a reason. Trim the reason
before validation and replay comparison. The trimmed reason must contain
1–1,000 characters.

Use the existing Gate 2 client identity and active-tenant checks. Match
the route visit and body submission in one tenant- and owner-scoped lookup.
The source must be a sealed v3 two-document submission and must be an
original visit. Return a scoped 404 for a foreign or mismatched source.
Vendor credentials cannot issue a correction. The reason is owner-only.

Derive the vendor from the source submission's exact assignment-history
row. For new issuance, lock and recheck vendor eligibility under the active
tenant. When eligibility depends on an association, lock the qualifying
association row and verify the ordering against its withdrawal path.
Use the existing assignment policy and a 168-hour expiry measured from
the database clock. A vendor who is no longer assignable cannot receive a
new follow-up. Post-issuance access follows the existing visit rules.

Copy the source's pinned requirements, form versions, document order,
issued repeat-item membership, and capture-target structure. Generate fresh
visit, assignment, document instance, and capture-target IDs. Start at
generation 1 and revision 0. The vendor supplies fresh answers.

Persist the source submission and exact source visit, follow-up visit,
tenant, owner, initiating client account, normalized reason, and issue time
as an immutable link. Enforce source and follow-up scope through composite
foreign keys. Enforce one direct follow-up per original source at this
checkpoint and unique follow-up membership. The provisioning helper must
allow the package, link, and issuance result to commit together.

### Issuance replay and concurrency

Scope the issuance key to tenant, owner, and the correction operation.
Bind it to the route visit, source submission, and normalized reason.
After current owner and source authorization, check the stored attempt
before vendor eligibility or follow-up state. An identical retry returns
the original issued IDs even after expiry, revocation, or sealing.
A changed request under the same key returns
`409 IDEMPOTENCY_PAYLOAD_MISMATCH`. A different key for a source that
already has a follow-up returns `409 CORRECTION_ALREADY_ISSUED`.
A concurrent loser or late failure leaves no visit, package, link, or
successful attempt record.

### Capture, submission, and review

Reuse v3 capture, atomic submission, and exact-byte submission replay.
Evidence must qualify on the follow-up's own visit, assignment generation,
document, repeat item, field, and slot. Original evidence references stay
available in the original owner review. Original receipts cannot satisfy
a follow-up target. This slice does not add photo-byte access or vendor
access to original evidence.

Keep the original seal and its replay result unchanged. Keep the existing
per-visit historical response stable. A separate owner-scoped correction
read shows the linked follow-up and distinguishes pending, expired,
revoked, and sealed awaiting decision. Derive these statuses from the
linked visit, its seal, and database time. The original remains effective
throughout Stage 1.

## Stage 2 — Owner decision and terminal-attempt replacement

Record owner acceptance or rejection separately from the follow-up seal.
Attribute each terminal decision to the authorized client account and the
database timestamp. Rejection requires a reason. Exact decision retries
return the original result and conflicting terminal decisions fail.
Only a sealed and owner-accepted follow-up becomes effective. Preserve
the original and every follow-up seal as separately readable history.

Allow a new attempt after an expired or revoked unsealed follow-up, or
after rejection of a sealed follow-up. A sealed follow-up awaiting a
decision blocks replacement. An accepted correction closes the source.
Keep all issuance records and their original replay results.

Before replacing the Stage 1 source uniqueness rule, implement a
source-level lock and database-backed invariants for at most one
unresolved attempt and at most one accepted correction per source.
Serialize replacement against submission on the previous visit and
fence that visit from future acceptance before provisioning a replacement.
Use a fresh key and fresh assignment identities. Pin the lock order and
test both transaction orderings before enabling the owner web actions.

## Acceptance

### Stage 1

- Deny wrong-owner, cross-tenant, vendor, mismatched route/body, unsealed,
  v2, and correction-of-correction sources with zero writes.
- Exercise vendor deactivation and association withdrawal versus issuance
  in both PostgreSQL transaction orderings. An authorized replay of an
  already committed issuance still returns the original result.
- Same-key concurrent issuance and a lost response recover one result.
  Changed content conflicts. Distinct keys racing on one source create
  one follow-up. An injected late failure rolls back all issuance writes.
- Verify exact pins and fresh identities after republishing. Offer an
  original receipt with the same vendor, form, and repeat-item IDs and
  confirm rejection with zero submission writes. Fresh exact-target
  evidence seals the two issued documents once.
- Verify scoped history, immutable linkage, original digests and original
  replay. Rerun the existing v2 and v3 regressions.

### Stage 2

- Exercise expiry, revocation, rejection, and replacement. Prove old
  attempts cannot seal after replacement or supply evidence to it.
- Prove concurrent submit, replace, accept, and reject operations cannot
  produce contradictory outcomes or multiple effective corrections.
- Verify exact decision and issuance retries, both seals in history, and
  the effective result before and after owner acceptance.
- Verify owner browser actions and sign-out clearing on fresh fixtures.

Selected-document corrections, alternate vendors, correction chains,
multi-level approval, Android integration, hosted work, and regulatory
certification remain outside this contract.
