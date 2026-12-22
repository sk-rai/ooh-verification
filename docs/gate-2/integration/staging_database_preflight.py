import asyncio
import os
import subprocess
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlsplit

import asyncpg

async def main():
    url = os.environ["STAGING_MIGRATION_DATABASE_URL"]
    url = url.replace("postgresql+asyncpg://", "postgresql://", 1)

    parsed = urlsplit(url)

    assert parsed.hostname == "dpg-dce14e8u01pc73c0gndg-a"
    assert parsed.path == "/tc_gate2_acceptance"
    assert parsed.username == "tc_gate2_acceptance_user"

    conn = await asyncpg.connect(url, timeout=20)

    try:
        async with conn.transaction(readonly=True):
            record = await conn.fetchrow("""
                SELECT current_database(), current_user,
                       version_num
                FROM alembic_version
            """)

            print(dict(record), flush=True)

            rows = await conn.fetch("""
                SELECT c.relname,
                       pg_get_userbyid(c.relowner) AS owner,
                       pg_has_role(
                           current_user, c.relowner, 'USAGE'
                       ) AS owner_authority
                FROM pg_class c
                JOIN pg_namespace n ON n.oid = c.relnamespace
                WHERE n.nspname = 'public'
                  AND c.relname IN (
                      'alembic_version',
                      'inspection_correction_link',
                      'inspection_campaign_link',
                      'inspection_correction_slot',
                      'inspection_correction_decision',
                      'inspection_correction_retirement',
                      'task_queue',
                      'campaign_vendor_assignments',
                      'vendor_client_associations'
                  )
                ORDER BY c.relname
            """)

            for row in rows:
                print(dict(row), flush=True)

            runtime = await conn.fetchrow("""
                SELECT rolname, rolcanlogin, rolsuper, rolbypassrls
                FROM pg_roles
                WHERE rolname = 'tc_gate2_runtime'
            """)

            assert runtime is not None
            print(dict(runtime), flush=True)

        assert len(rows) == 9
        assert all(row["owner_authority"] for row in rows)

        print("PASS staging internal connectivity", flush=True)
        print("PASS migration-owner authority", flush=True)
        print("PASS READ-ONLY STAGING PREFLIGHT", flush=True)

        if os.getenv("STAGING_MIGRATION_APPLY") == "true":
            await migrate_staging(conn, url)


    finally:
        await conn.close()

GRANTS = 'BEGIN;\n\nGRANT SELECT, INSERT\nON inspection_correction_link,\n   inspection_correction_decision,\n   inspection_correction_retirement,\n   inspection_correction_slot\nTO "tc_gate2_runtime";\n\nGRANT UPDATE (current_follow_up_visit_id)\nON inspection_correction_slot\nTO "tc_gate2_runtime";\n\nGRANT UPDATE (status)\nON vendor_client_associations\nTO "tc_gate2_runtime";\n\nGRANT INSERT, DELETE\nON campaign_vendor_assignments\nTO "tc_gate2_runtime";\n\nGRANT SELECT, INSERT, UPDATE\nON task_queue\nTO "tc_gate2_runtime";\n\nCOMMIT;\n'


async def migrate_staging(conn, url):
    revision = await conn.fetchval(
        "SELECT version_num FROM alembic_version"
    )

    assert revision in (
        "034_evidence_upload_attempt",
        "035_correction_campaign_scope",
    )

    if revision == "034_evidence_upload_attempt":
        env = os.environ.copy()
        env["DATABASE_URL"] = url.replace(
            "postgresql://", "postgresql+asyncpg://", 1
        )

        subprocess.run(
            ["alembic", "upgrade", "035_correction_campaign_scope"],
            cwd="/app",
            env=env,
            check=True
        )

    assert await conn.fetchval(
        "SELECT version_num FROM alembic_version"
    ) == "035_correction_campaign_scope"

    print("PASS staging migration 035", flush=True)

    await conn.execute(GRANTS)
    await conn.execute("BEGIN;\n\nGRANT INSERT ON clients TO tc_gate2_runtime;\n\nGRANT SELECT, INSERT\nON subscriptions\nTO tc_gate2_runtime;\n\nGRANT UPDATE (\n    photos_used,\n    vendors_used,\n    campaigns_used,\n    storage_used_mb,\n    updated_at\n)\nON subscriptions\nTO tc_gate2_runtime;\n\nGRANT INSERT\nON campaigns, location_profiles, vendors,\n   vendor_client_associations\nTO tc_gate2_runtime;\n\nGRANT SELECT, INSERT\nON page_views\nTO tc_gate2_runtime;\n\nDO $$\nDECLARE\n    sequence_name text;\nBEGIN\n    sequence_name := pg_get_serial_sequence('public.page_views', 'id');\n\n    IF sequence_name IS NOT NULL THEN\n        EXECUTE format(\n            'GRANT USAGE ON SEQUENCE %s TO tc_gate2_runtime',\n            sequence_name\n        );\n    END IF;\nEND;\n$$;\n\nCOMMIT;\n")
    print("PASS staging onboarding grants applied", flush=True)

    print("PASS scoped runtime grants applied", flush=True)

    async with conn.transaction(readonly=True):
        result = await conn.fetchrow("""
            SELECT
                has_table_privilege(
                    'tc_gate2_runtime', 'task_queue', 'SELECT'
                ) AS queue_select,
                has_table_privilege(
                    'tc_gate2_runtime', 'task_queue', 'INSERT'
                ) AS queue_insert,
                has_table_privilege(
                    'tc_gate2_runtime', 'task_queue', 'UPDATE'
                ) AS queue_update,
                has_table_privilege(
                    'tc_gate2_runtime', 'inspection_correction_link',
                    'INSERT'
                ) AS correction_issue,
                has_table_privilege(
                    'tc_gate2_runtime', 'inspection_correction_decision',
                    'INSERT'
                ) AS correction_review,
                has_table_privilege(
                    'tc_gate2_runtime', 'inspection_correction_decision',
                    'UPDATE'
                ) AS can_overwrite_decision,
                has_table_privilege(
                    'tc_gate2_runtime', 'inspection_correction_decision',
                    'DELETE'
                ) AS can_delete_decision
        """)

        print(dict(result), flush=True)

        assert all(result[key] for key in (
            "queue_select",
            "queue_insert",
            "queue_update",
            "correction_issue",
            "correction_review",
        ))

        assert not result["can_overwrite_decision"]
        assert not result["can_delete_decision"]

        triggers = await conn.fetchval("""
            SELECT count(*)
            FROM pg_trigger
            WHERE tgname IN (
                'correction_campaign_scope_guard',
                'late_correction_campaign_link_guard'
            )
            AND tgenabled IN ('O', 'A')
            AND NOT tgisinternal
        """)

        assert triggers == 2

    print("PASS both correction scope guards enabled", flush=True)
    print("PASS STAGING MIGRATION AND RUNTIME GRANTS", flush=True)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200 if self.path == "/health" else 404)
        self.end_headers()

asyncio.run(main())

HTTPServer(
    ("0.0.0.0", int(os.getenv("PORT", "8000"))),
    Handler
).serve_forever()
