# Gate 2 correction decisions and replacement

Stage 1 implementation baseline: `22986ceb0167cefbfbb7da51fd93a401b60bc92f`.
Scope is the disposable local API and, after acceptance, the local owner page.

## Records and invariants

- Keep every issuance link and stored issuance response immutable. Give each
  attempt its own identity, using the unique follow-up visit ID. Preserve
  correction issuance key uniqueness within tenant and owner.
- Add one source-level slot per original submission. It points to the current
  attempt. Database constraints must ensure the pointed-to attempt belongs
  to the same source, tenant, and owner. Backfill a slot for each Stage 1 link
  before changing source uniqueness on the attempt table.
- Store one immutable terminal decision per follow-up. The decision must
  reference that follow-up's exact sealed submission and record the owner,
  database timestamp, outcome, and rejection reason where applicable.
  Enforce at most one acceptance per original submission in PostgreSQL.
- Preserve the existing per-visit historical read and original submission
  replay. Compute the effective submission from the accepted decision.
  Before acceptance, the original remains effective.

## Transaction boundaries

- Serialize owner issuance, replacement, and decisions on the source slot.
  Serialize the initial creation of the slot as well. Existing issuance
  key replay must remain scoped to the authenticated owner and exact source.
- Replacement also takes the old follow-up visit lock used by submission.
  Use a consistent order when both vendor and visit locks are needed:
  acquire vendor locks before the visit lock, following the existing visit
  authorization path. Vendor submission does not acquire the source slot.
- After obtaining the old visit lock, re-read committed submission and
  lifecycle state. If submission sealed first, replacement is blocked until
  the owner rejects that seal. If replacement wins on a terminal unsealed
  visit, establish a durable fence against later acceptance before issuing
  fresh IDs. Do not rely on wall-clock expiry alone as the fence.
- Commit the fence, new package, new immutable issuance link, and slot
  advance together. A failure rolls all of them back. Preserve exact replay
  of any earlier successful issuance even after the slot advances.
- A sealed current attempt can be accepted or rejected. Serialize that
  decision against replacement on the same slot. An accepted attempt
  closes the source to further correction issuance. A rejected seal stays
  readable and becomes eligible for replacement.
- Use a distinct decision idempotency scope. Identical retries return the
  recorded decision, including after a rejected attempt is replaced.
  Changed requests under the same key conflict. A second terminal decision
  cannot overwrite the first.

## Retirement fence and slot advancement

For an expired, unsealed current attempt, take the old visit row lock and
re-read its seal, revocation, and expiry using database time. Set `revoked_at`
in the replacement transaction only if the visit is still expired, unsealed,
and unrevoked. Local PostgreSQL confirmed that this transition succeeds and
that the visit guard prevents clearing it. Use the existing fence for an
already revoked attempt. A rejected sealed visit remains immutable.

Record the previous attempt's terminal cause as `expired`, `revoked`, or
`rejected` with the slot advancement. For an expired attempt, capture the
cause before setting the fence so history continues to show `expired`.
Preserve the old attempt and its original replay response.

Use tenant and owner authorization, then the source-slot lock. When issuance
needs vendor eligibility and the previous visit lock, take the vendor and
qualifying association locks before locking the previous visit. Recheck the
previous attempt under that lock before fencing it and advancing the slot.
Vendor submission retains its existing vendor-to-visit order and never
takes a correction slot lock.

Enforce that an accepted or undecided sealed attempt cannot be displaced.
Only a sealed current follow-up can receive a decision. History lists all
attempts in deterministic order, with the effective result derived from
the immutable acceptance decision in the same read.

The original-upload handler reauthorizes after reading the request body
and commits before calling storage. Test the storage admission boundary
during replacement. At minimum, retired attempts must be unable to
finalize new evidence or seal. Any bytes admitted before retirement must
remain bound to the retired reservation and follow existing cleanup rules.

## Acceptance

- Upgrade a database with Stage 1 rows. Existing links, reasons, timestamps,
  and successful issuance replay results survive.
- Exercise expiry, revocation, rejection, and replacement. Prove a retired
  attempt cannot seal or contribute evidence to the new attempt.
- In separate PostgreSQL sessions, exercise both orderings of submit versus
  replacement, and race acceptance against rejection and replacement.
- Verify one unresolved current attempt and at most one accepted correction
  per source, immutable attribution, and no partial writes after a failure.
- Verify decision replay and issuance replay after slot advancement.
- Verify the original remains effective until explicit acceptance. After
  acceptance, both seals are independently readable and original submission
  replay still returns the original result.
- Run existing v2, v3, history, and Stage 1 correction regressions before
  exposing owner correction actions in the local browser.
