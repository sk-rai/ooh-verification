# Gate 2 assignment discovery

## Android-facing contract

GET /api/v2/inspection-visits with the vendor bearer token and X-Tenant-ID for the authenticated vendor's tenant. Optional query fields are limit (default 20, range 1–50) and after_visit_id (canonical lowercase UUID). The response is an object with assignments (array) and next_after_visit_id (UUID or explicit null). Each array item has visit_id, owner_client_id, assignment_id, document_instance_id and form_version_id (UUIDs), generation and revision (integers), and expires_at (UTC RFC 3339 string). Sort by visit ID ascending. Pass next_after_visit_id to fetch the next page. An empty assignments array is a normal result.

The list contains sealed-package, open, unexpired and current single-document Gate 2 visits for this vendor and tenant. The package GET with the selected visit IDs and capabilities remains authoritative. A visit can expire or close after discovery. Saved submission retries use the persisted attempt identity independently of this list. The list excludes submitted visits, including visits whose response Android lost.

All v2 routes now reject a resolved request tenant that differs from the authenticated vendor's tenant with HTTP 403 and detail.code TENANT_SCOPE_MISMATCH. The package, capture, submission, and replay schemas are otherwise unchanged. Frozen fixture bytes and rule semantics are unchanged.

See sanitized-assignment-captures.jsonl for actual status and JSON bodies captured from the FastAPI ASGI integration test backed by disposable PostgreSQL. The integration test uses fresh synthetic visits and validates scoped discovery, cursor filtering, wrong-tenant rejection, removal after submission, and successful exact replay after removal.

## Local run

Use a migrated disposable PostgreSQL database and filesystem storage. The integration harness expects trustcapture_gate2_test on loopback PostgreSQL port 55482. Start the API on an available local port such as 8004 to keep the earlier port 8003 Android fixture server intact.

```bash
repo=/home/lynksavvy/projects/trustcapture/.gate2-pipeline-worktree
lab=/home/lynksavvy/tc-pipeline-8003
cd "$lab"
env -i HOME="$HOME" PATH="$PATH" \
  PYTHONPATH="$repo/docs/gate-2/integration:$repo/backend" \
  DATABASE_URL=postgresql+asyncpg://tc_lab@127.0.0.1:55482/trustcapture_gate2_test \
  JWT_SECRET_KEY="$(python3 -c 'import secrets; print(secrets.token_hex(32))')" \
  AWS_EC2_METADATA_DISABLED=true INSPECTION_ORIGINAL_BACKEND=filesystem \
  INSPECTION_FILESYSTEM_ROOT="$lab/originals" PYTHONDONTWRITEBYTECODE=1 \
  python3 -B -m uvicorn pipeline_api:app --host 127.0.0.1 --port 8004
```

Seed a fresh open synthetic vendor and pinned workflow through the disposable fixture setup before Android testing. The automated fixture in test_pipeline_api.py uses a synthetic pre-enrolled key and completes its own visit. An emulator fixture needs a separate open visit with a vendor that can enroll through OTP and no pre-enrolled key. Preserve the existing sealed Android visits.

## Remaining scope

For the later local authoring and multi-document results, see the [Gate 2 two-document checkpoint](multi-document-checkpoint.md).

The route supplies identifiers for assignment selection. Form authoring and tenant-scoped draft publishing and assignment creation remain separate backend work. Android still needs normal navigation, durable editable drafts, and outbox integration. Multi-document submissions, privileged authoring, lifecycle corrections, and production deployment are outside this checkpoint.
