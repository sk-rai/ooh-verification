# Local Gate 2 published-form workflow

This disposable slice provides owner-scoped draft creation and optimistic editing,
immutable publication, and assignment creation to an active same-tenant vendor
owned by or actively associated with the client. It uses the existing Gate 1
publication and package seals. The draft can remain incomplete. Publish validates
the supported form profile before storing the compiled version. The first slice
uses one document, two ordered items and a result → photo slot. The published
version owns the repeat IDs. Each evidence target is scoped to its unique
visit, assignment, generation and document.

Write routes require a client bearer token and the matching X-Tenant-ID.

| Route | JSON body | Success |
| --- | --- | --- |
| POST /api/v2/inspection-form-drafts | title, rules | 201, draft_id, revision |
| PUT /api/v2/inspection-form-drafts/{draft_id} | title, rules, expected_revision | 200, draft_id, revision |
| POST /api/v2/inspection-form-drafts/{draft_id}/publish | expected_revision | 201, draft_id, draft_revision, form_version_id |
| POST /api/v2/inspection-assignments | form_version_id, vendor_id, optional expires_in_hours | 201, visit_id, assignment_id, document_instance_id, form_version_id, generation, revision, expires_at |

Rules are the fields, slots, rule_version and required_capabilities from the frozen
package. The server supplies persisted identities. Re-publication of the same
draft revision returns FORM_DRAFT_ALREADY_PUBLISHED. An out-of-date edit or publish
returns FORM_DRAFT_REVISION_CONFLICT with current_revision. Owner-scope misses
return 404. Persisted form versions and their publication links are immutable.

The Android discovery, package, capture, submission and replay contracts are
unchanged. An existing assignment remains pinned after a newer publication.
The local test publishes v2 with an additional severity option and confirms that
v1 assignment package bytes at the JSON level remain unchanged. Direct SQL update
of the v1 form definition is rejected by the database.

## Local startup and a fresh Android fixture

1. Use the dedicated migrated database trustcapture_gate2_test on local PostgreSQL
   port 55482. Apply form_authoring.sql once with psql and ON_ERROR_STOP enabled.
   It was already applied to the existing WSL lab database during testing.
2. Start the app with the command in [assignment discovery](assignment-discovery.md).
   Keep the previous 8003 fixture server intact and use local port 8004. If OTP
   storage has not been set up in a new lab database, create it with the lab SQL
   below before attempting mobile sign-in.
3. Seed an open Android assignment with the command below. It uses the authoring
   HTTP handlers in-process, then verifies vendor package load. It prints synthetic
   login and assignment details. Its test bearer tokens are kept in memory.
4. Android selects the assignment via discovery or uses the printed IDs. Forward
   8004 on the emulator. Use the existing OTP and inspection-device endpoints.

```bash
repo=/home/lynksavvy/projects/trustcapture/.gate2-pipeline-worktree
lab=/home/lynksavvy/tc-pipeline-8003
cd "$lab"
env -i HOME="$HOME" PATH="$PATH" \
  PYTHONPATH="$repo/docs/gate-2/integration:$repo/backend" \
  DATABASE_URL=postgresql+asyncpg://tc_lab@127.0.0.1:55482/trustcapture_gate2_test \
  AWS_EC2_METADATA_DISABLED=true PYTHONDONTWRITEBYTECODE=1 \
  python3 -B "$repo/docs/gate-2/integration/test_pipeline_authoring.py" --seed-android
```

For a newly created disposable database only, the OTP bootstrap is:

```sql
CREATE TABLE IF NOT EXISTS otp_codes (
    phone_number varchar(20) PRIMARY KEY,
    otp varchar(6) NOT NULL,
    expires_at timestamp NOT NULL,
    attempts integer NOT NULL DEFAULT 0
);
```

Retrieve the unexpired OTP privately for the printed synthetic phone from
trustcapture_gate2_test on port 55482. Existing fixtures and sealed submissions
are outside the authoring writes. Web admin UI, multi-document publishing,
corrections and hosted acceptance remain separate work.
