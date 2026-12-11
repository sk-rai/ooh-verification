# Gate 2 Render acceptance package

Build from this directory using `Dockerfile.gate2` and the repository root
as the Docker build context. Render supplies `PORT`. The container starts
Uvicorn directly.

For a fresh isolated database, the operator applies Alembic through
`033_inspection_campaign_link`, then applies the following SQL files in order
with `psql -X -v ON_ERROR_STOP=1`. Each file handles its own transaction.

1. `docs/gate-2/integration/form_authoring.sql`
2. `docs/gate-2/integration/assignment_idempotency.sql`
3. `staging/otp_codes.sql`
4. `staging/runtime-grants.sql`, with `-v target_db=<database>` and
   `-v runtime_role=<precreated-restricted-login>`

The grant file combines the privileges exercised by the linked-inspection
and campaign-media rehearsals. GPS tracking sync and cleanup workers are
outside those grant checks.

Configure the API with the restricted runtime `DATABASE_URL`. Keep the
migration login separate. Set a staging-only application signing secret
before starting the service. Supply the restricted `gate2-staging`
Cloudinary credentials through Render secrets.

Required storage settings:

- `CLOUDINARY_CLOUD_NAME`, `CLOUDINARY_API_KEY`, `CLOUDINARY_API_SECRET`
- `INSPECTION_CLOUDINARY_CLOUD`, `INSPECTION_CLOUDINARY_KEY`,
  `INSPECTION_CLOUDINARY_SECRET`
- `TC_CAMPAIGN_MEDIA_PREFIX=trustcapture-gate2-staging/campaign`
- `INSPECTION_ORIGINAL_BACKEND=cloudinary`
- `INSPECTION_CLOUDINARY_FOLDER=trustcapture-gate2-staging/inspection`

Set the health check to `/health`. Keep auto-deploy off for acceptance.
